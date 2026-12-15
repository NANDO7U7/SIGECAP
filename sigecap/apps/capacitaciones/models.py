import uuid
from pathlib import Path
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connections, models, router, transaction
from django.db.models import F, Q
from django.utils import timezone
from apps.catalogos.models import Facultad, AreaFormacion, TipoModalidad, Proyecto, Proveedor
from apps.personas.formacion import comprobar_inscripcion
from apps.personas.models import Persona

from . import horario


def bloquear_capacitacion(pk, using='default'):
    """Serialize enrollment, review and duration writes inside a transaction."""
    courses = Capacitacion.objects.using(using)
    if connections[using].vendor == 'sqlite':
        courses.filter(pk=pk, pk__isnull=True).update(horas_duracion=F('horas_duracion'))
    return courses.select_for_update().get(pk=pk)

class Capacitacion(models.Model):
    """
    Registro central de eventos de capacitación formativa (talleres, cursos, diplomados, etc.)
    """
    ESTADOS = [
        ('Planificada', 'Planificada'),
        ('En Curso', 'En Curso'),
        ('Finalizada', 'Finalizada'),
        ('Cancelada', 'Cancelada'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    codigo = models.CharField(max_length=50, unique=True, verbose_name="Código del Evento (ej. CAP-2026-001)")
    nombre = models.CharField(max_length=250, verbose_name="Nombre de la Capacitación")
    descripcion = models.TextField(blank=True, null=True, verbose_name="Objetivo y Descripción")
    
    area_formacion = models.ForeignKey(
        AreaFormacion, 
        on_delete=models.RESTRICT, 
        related_name='capacitaciones',
        verbose_name="Área de Formación"
    )
    tipo_modalidad = models.ForeignKey(
        TipoModalidad, 
        on_delete=models.RESTRICT, 
        related_name='capacitaciones',
        verbose_name="Tipo y Modalidad"
    )
    proveedor = models.ForeignKey(
        Proveedor, 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True, 
        related_name='capacitaciones',
        verbose_name="Proveedor o Facilitador"
    )
    proyecto = models.ForeignKey(
        Proyecto, 
        on_delete=models.PROTECT,
        null=True, 
        blank=True, 
        related_name='capacitaciones',
        verbose_name="Proyecto / Fondo de Financiamiento"
    )

    horas_duracion = models.PositiveIntegerField(default=1, verbose_name="Horas Totales")
    fecha_inicio = models.DateField(verbose_name="Fecha de Inicio")
    fecha_fin = models.DateField(verbose_name="Fecha de Finalización")
    # Horario. Las capacitaciones anteriores no lo tienen: quedan con estos campos vacíos.
    hora_inicio = models.TimeField(null=True, blank=True, verbose_name="Hora de Inicio")
    frecuencia = models.CharField(
        max_length=10, choices=horario.FRECUENCIAS, blank=True, default='', verbose_name="Frecuencia de las Sesiones"
    )
    horas_por_sesion = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Horas por Sesión")
    estado = models.CharField(max_length=20, choices=ESTADOS, default='Planificada', verbose_name="Estado de la Capacitación")
    
    lugar_o_enlace = models.CharField(max_length=250, blank=True, null=True, verbose_name="Lugar / Plataforma Virtual")
    cupo_maximo = models.PositiveIntegerField(default=30, verbose_name="Cupo Máximo")
    
    facultades = models.ManyToManyField(
        Facultad, 
        blank=True,
        related_name='capacitaciones_dirigidas',
        verbose_name="Facultades Beneficiadas / Destinatarias"
    )

    # Sin uso: la asistencia por QR se retiró. Se conserva para no perder datos.
    asistencia_qr_habilitada = models.BooleanField(default=True, verbose_name="Registro de Asistencia por QR Habilitado")

    observaciones = models.TextField(blank=True, null=True, verbose_name="Observaciones Generales")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'capacitaciones'
        verbose_name = 'Capacitación'
        verbose_name_plural = 'Capacitaciones'
        ordering = ['-fecha_inicio']
        indexes = [
            models.Index(fields=['-fecha_inicio'], name='cap_fecha_inicio_idx'),
            models.Index(fields=['estado', '-fecha_inicio'], name='cap_estado_fecha_idx'),
        ]

    def __str__(self):
        return f"{self.codigo} - {self.nombre} ({self.estado})"

    def validar_datos_acreditaciones(self, anterior, fields=None):
        if (fields is None or 'horas_duracion' in fields) and self.horas_duracion < anterior.horas_duracion and self.participaciones.filter(
            Q(horas_completadas__gt=self.horas_duracion)
            | (Participacion.acreditadas() & Q(horas_acreditadas__gt=self.horas_duracion))
        ).exists():
            raise ValidationError('La duración no puede ser menor que las horas completadas o acreditadas de un participante.')
        if fields is None or 'fecha_inicio' in fields:
            date = self._meta.get_field('fecha_inicio').to_python(self.fecha_inicio)
            if date and date.year != anterior.fecha_inicio.year and self.participaciones.filter(Participacion.acreditadas()).exists():
                raise ValidationError('No se puede cambiar el año de una capacitación con horas acreditadas.')

    def clean(self):
        super().clean()
        if not self._state.adding and self.horas_duracion is not None:
            anterior = type(self).objects.filter(pk=self.pk).only('horas_duracion', 'fecha_inicio').first()
            if anterior is not None:
                self.validar_datos_acreditaciones(anterior)

    def save(self, *args, **kwargs):
        fields = kwargs.get('update_fields')
        if self._state.adding or (fields is not None and not {'horas_duracion', 'fecha_inicio'}.intersection(fields)):
            return super().save(*args, **kwargs)
        using = kwargs.get('using') or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            anterior = bloquear_capacitacion(self.pk, using)
            self.validar_datos_acreditaciones(anterior, fields)
            return super().save(*args, **kwargs)

    @property
    def tiene_horario(self):
        return bool(self.frecuencia and self.hora_inicio and self.horas_por_sesion and self.horas_duracion)

    @property
    def sesiones(self):
        """Fechas de cada sesión. Sin horario, la capacitación es un solo bloque y no tiene sesiones."""
        if not self.tiene_horario or not self.fecha_inicio:
            return []
        return horario.sesiones(self.fecha_inicio, self.horas_duracion, self.horas_por_sesion, self.frecuencia)

    @property
    def horario_texto(self):
        if not self.tiene_horario:
            return ''
        return horario.texto(self.horas_duracion, self.horas_por_sesion, self.frecuencia, self.hora_inicio)

    @property
    def horario_pif(self):
        """Texto de la columna «Horario» del PIF; vacío si la capacitación no tiene horario."""
        if not self.tiene_horario:
            return ''
        return horario.texto_pif(self.frecuencia, self.hora_inicio, self.horas_por_sesion, self.horas_duracion)

    def aplicar_horario_pif(self, texto):
        """Aplica el texto de la columna «Horario» del PIF. Devuelve True si describe un horario.

        Con horario, la fecha de fin pasa a ser la de la última sesión. Sin él se borran los campos
        de horario y la fecha de fin queda como la de inicio, como hacía siempre el PIF.
        """
        resultado = (horario.interpretar_texto_pif(texto, self.horas_duracion, self.fecha_inicio.weekday())
                     if self.fecha_inicio else None)
        if resultado is None:
            self.hora_inicio, self.frecuencia, self.horas_por_sesion = None, '', None
            self.fecha_fin = self.fecha_inicio
            return False
        self.hora_inicio, self.frecuencia, self.horas_por_sesion = resultado
        self.fecha_fin = horario.fecha_fin(self.fecha_inicio, self.horas_duracion, self.horas_por_sesion, self.frecuencia)
        return True

    @property
    def total_inscritos(self):
        return self.participaciones.exclude(estado_asistencia='Cancelado').count()

    @property
    def total_aprobados(self):
        return self.participaciones.filter(Participacion.acreditadas()).count()

    @property
    def total_asistencias(self):
        return self.participaciones.filter(Q(estado_asistencia__in=['Asistió', 'Aprobó']) | Participacion.acreditadas()).count()

    @property
    def tiene_evidencias_pendientes(self):
        """Verifica si un curso finalizado carece de evidencias digitales cargadas."""
        return self.estado == 'Finalizada' and self.evidencias.count() == 0

    @property
    def estado_evidencias_label(self):
        """Etiqueta descriptiva del estado de evidencias digitales."""
        count = self.evidencias.count()
        if self.estado == 'Finalizada':
            if count == 0:
                return 'Pendientes (Crítico)'
            return f'Completas ({count} archivos)'
        if count > 0:
            return f'Parciales ({count} archivos)'
        return 'En Plazo'

    @property
    def promedio_satisfaccion(self):
        """Promedio global de satisfacción de las encuestas recibidas."""
        encuestas = self.encuestas.all()
        if not encuestas.exists():
            return None
        promedios = [e.puntaje_general for e in encuestas]
        return round(sum(promedios) / len(promedios), 1)


class Participacion(models.Model):
    """
    Inscripción, asistencia y evaluación de un participante en una capacitación específica.
    """
    ESTADO_ASISTENCIA = [
        ('Inscrito', 'Inscrito'),
        ('Asistió', 'Asistió'),
        ('Aprobó', 'Aprobó'),
        ('No Completó', 'No Completó / Reprobó'),
        ('Cancelado', 'Cancelado'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    capacitacion = models.ForeignKey(Capacitacion, on_delete=models.PROTECT, related_name='participaciones')
    persona = models.ForeignKey(Persona, on_delete=models.RESTRICT, related_name='participaciones')
    
    estado_asistencia = models.CharField(
        max_length=25, 
        choices=ESTADO_ASISTENCIA, 
        default='Inscrito', 
        verbose_name="Estado de Participación"
    )
    calificacion = models.DecimalField(
        max_digits=5, 
        decimal_places=2, 
        null=True, 
        blank=True, 
        verbose_name="Calificación Final (0-100)"
    )
    horas_acreditadas = models.PositiveIntegerField(
        null=True, 
        blank=True, 
        default=0,
        verbose_name="Horas Acreditadas"
    )

    def clean(self):
        super().clean()
        if self._state.adding and self.persona_id and self.capacitacion_id:
            comprobar_inscripcion(self.persona, self.capacitacion)

    class Revision(models.TextChoices):
        INSCRITO = 'inscrito', 'Inscrito'
        PENDIENTE = 'pendiente', 'Pendiente de aprobación'
        APROBADO = 'aprobado', 'Aprobado'
        RECHAZADO = 'rechazado', 'Rechazado'

    estado_revision = models.CharField(max_length=12, choices=Revision, null=True, blank=True, default=Revision.INSCRITO)
    horas_completadas = models.PositiveIntegerField(null=True, blank=True)
    revision_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    revision_en = models.DateTimeField(null=True, blank=True)
    certificado_emitido = models.BooleanField(default=False, verbose_name="Certificado Emitido")
    fecha_inscripcion = models.DateTimeField(auto_now_add=True)
    observaciones = models.TextField(blank=True, null=True, verbose_name="Comentarios / Observaciones")

    class Meta:
        db_table = 'participaciones'
        verbose_name = 'Participación / Inscripción'
        verbose_name_plural = 'Participaciones e Inscripciones'
        unique_together = ('capacitacion', 'persona')
        ordering = ['persona__apellidos', 'persona__nombres']
        permissions = [('aprobar_horas', 'Puede revisar y aprobar horas de formación')]
        indexes = [
            models.Index(fields=['estado_revision'], name='part_estado_rev_idx'),
            models.Index(fields=['estado_asistencia'], name='part_estado_asist_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(estado_revision__isnull=True)
                | Q(estado_revision__in=['inscrito', 'pendiente', 'rechazado'], horas_acreditadas__isnull=False, horas_acreditadas=0)
                | Q(estado_revision='aprobado', horas_completadas__isnull=False, horas_acreditadas__isnull=False,
                    horas_acreditadas__gt=0, horas_acreditadas__lte=F('horas_completadas'), revision_en__isnull=False),
                name='participacion_horas_revision_validas',
            ),
        ]

    def __str__(self):
        return f"{self.persona.nombre_completo} en {self.capacitacion.codigo} [{self.estado_asistencia}]"

    @classmethod
    def acreditadas(cls, prefix=''):
        return Q(**{f'{prefix}horas_acreditadas__gt': 0}) & (
            Q(**{f'{prefix}estado_revision': cls.Revision.APROBADO})
            | Q(**{f'{prefix}estado_revision__isnull': True, f'{prefix}estado_asistencia': 'Aprobó'})
        )

    @property
    def acreditacion_historica(self):
        return self.estado_revision is None and self.estado_asistencia == 'Aprobó'

    @property
    def horas_reconocidas(self):
        if self.acreditacion_historica or self.estado_revision == self.Revision.APROBADO:
            return self.horas_acreditadas or 0
        return 0

    @property
    def estado_horas(self):
        if self.acreditacion_historica:
            return 'Acreditación histórica'
        if self.estado_asistencia == 'Cancelado':
            return 'Retirado'
        if self.estado_revision in (None, self.Revision.INSCRITO):
            return 'En formación' if self.estado_asistencia == 'Asistió' else 'Inscrito'
        return self.get_estado_revision_display()

    @property
    def puede_retirarse(self):
        return self.estado_asistencia != 'Cancelado' and self.estado_revision == self.Revision.INSCRITO and not self.revision_en

    @property
    def version_revision(self):
        return self.revision_en.isoformat() if self.revision_en else ''

    def save(self, *args, **kwargs):
        if self._state.adding and (
            self.estado_revision != self.Revision.INSCRITO
            or self.horas_acreditadas != 0 or self.horas_completadas is not None
            or self.revision_en is not None or self.revision_por_id is not None
        ):
            raise ValidationError('Una inscripción nueva comienza sin horas acreditadas ni revisión.')
        return super().save(*args, **kwargs)


def ruta_archivo_evidencia(instance, filename):
    """Genera una ruta aleatoria con UUIDv4 preservando solo extensiones permitidas."""
    ext = Path(filename).suffix.lower()
    if ext not in {'.pdf', '.png', '.jpg', '.jpeg'}:
        ext = ''
    fecha = timezone.now()
    return f'evidencias/{fecha:%Y}/{fecha:%m}/{uuid.uuid4()}{ext}'


class Evidencia(models.Model):
    """
    Archivos y respaldos documentales digitales de la capacitación.
    """
    TIPOS_EVIDENCIA = [
        ('Lista de Asistencia', 'Lista de Asistencia Firmada'),
        ('Fotografías', 'Fotografías del Evento'),
        ('Informe Final', 'Informe Final de Resultados'),
        ('Temario / Sílabo', 'Temario / Plan de Curso'),
        ('Certificados Emitidos', 'Copia de Certificados'),
        ('Facturas / Recibos', 'Comprobantes Financieros'),
        ('Otro', 'Otro Documento'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    capacitacion = models.ForeignKey(Capacitacion, on_delete=models.CASCADE, related_name='evidencias')
    tipo_evidencia = models.CharField(max_length=50, choices=TIPOS_EVIDENCIA, verbose_name="Tipo de Evidencia")
    archivo = models.FileField(upload_to=ruta_archivo_evidencia, verbose_name="Archivo Digital")
    nombre_original = models.CharField(max_length=255, verbose_name="Nombre Original del Archivo")
    tamano_bytes = models.BigIntegerField(default=0, verbose_name="Tamaño en Bytes")
    mime_type = models.CharField(max_length=100, blank=True, null=True, verbose_name="Tipo MIME")
    descripcion = models.TextField(blank=True, null=True, verbose_name="Descripción o Nota")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'evidencias'
        verbose_name = 'Evidencia Digital'
        verbose_name_plural = 'Evidencias y Documentos de Respaldo'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['capacitacion', '-created_at'], name='evid_cap_created_idx'),
        ]

    def __str__(self):
        return f"{self.tipo_evidencia} - {self.nombre_original} ({self.capacitacion.codigo})"


class EncuestaSatisfaccion(models.Model):
    """
    Encuesta de satisfacción y retroalimentación institucional respondida por los participantes.
    """
    PUNTAJES = [
        (5, '5 - Excelente / Totalmente de acuerdo'),
        (4, '4 - Muy Bueno / De acuerdo'),
        (3, '3 - Bueno / Neutral'),
        (2, '2 - Regular / En desacuerdo'),
        (1, '1 - Deficiente / Totalmente en desacuerdo'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    capacitacion = models.ForeignKey(Capacitacion, on_delete=models.CASCADE, related_name='encuestas', verbose_name="Capacitación")
    participante = models.ForeignKey(Persona, on_delete=models.SET_NULL, null=True, blank=True, related_name='encuestas_respondidas', verbose_name="Participante (Opcional)")
    
    claridad_facilitador = models.PositiveSmallIntegerField(choices=PUNTAJES, default=5, verbose_name="Claridad y Metodología del Facilitador")
    dominio_tema = models.PositiveSmallIntegerField(choices=PUNTAJES, default=5, verbose_name="Dominio del Tema por el Instructor")
    utilidad_practica = models.PositiveSmallIntegerField(choices=PUNTAJES, default=5, verbose_name="Aplicabilidad y Utilidad en su Labor")
    materiales_recursos = models.PositiveSmallIntegerField(choices=PUNTAJES, default=5, verbose_name="Calidad de Materiales y Plataforma")
    
    aspectos_positivos = models.TextField(blank=True, null=True, verbose_name="¿Qué aspectos destaca positivamente de esta formación?")
    aspectos_mejora = models.TextField(blank=True, null=True, verbose_name="¿Qué aspectos sugiere mejorar para futuros eventos?")
    
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Fecha de Respuesta")

    class Meta:
        db_table = 'encuestas_satisfaccion'
        verbose_name = 'Encuesta de Satisfacción'
        verbose_name_plural = 'Encuestas de Satisfacción'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['capacitacion', '-created_at'], name='enc_cap_created_idx'),
        ]

    @property
    def puntaje_general(self):
        """Calcula el promedio general de los 4 criterios (escala 1 a 5)."""
        return round((self.claridad_facilitador + self.dominio_tema + self.utilidad_practica + self.materiales_recursos) / 4.0, 2)

    @property
    def porcentaje_satisfaccion(self):
        """Porcentaje de satisfacción (0% - 100%)."""
        return int((self.puntaje_general / 5.0) * 100)

    def __str__(self):
        return f"Encuesta {self.capacitacion.codigo} - Promedio: {self.puntaje_general}/5.0"
