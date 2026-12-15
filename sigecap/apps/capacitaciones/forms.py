from datetime import time
from pathlib import Path

from django import forms
from django.db import transaction
from django.db.models import Q

from apps.catalogos.models import AreaFormacion, Facultad, Proveedor, Proyecto, TipoModalidad
from apps.core.codigos import anio_desde_fecha, siguiente_codigo_capacitacion

from . import horario
from .models import Capacitacion, Evidencia

MAX_EVIDENCIA_BYTES = 10 * 1024 * 1024  # 10 MB
MENSAJE_ERROR_NUMERICO = 'Las horas y el cupo deben ser números enteros.'
CAMPOS_HORARIO = ('hora_inicio', 'frecuencia', 'horas_por_sesion')

# Mapeo de extensión permitida -> (prefijo binario esperado, MIME verificado en servidor)
FIRMAS_EVIDENCIA = {
    '.pdf': (b'%PDF-', 'application/pdf'),
    '.png': (b'\x89PNG\r\n\x1a\n', 'image/png'),
    '.jpg': (b'\xff\xd8\xff', 'image/jpeg'),
    '.jpeg': (b'\xff\xd8\xff', 'image/jpeg'),
}


def primer_mensaje_error(form):
    """Devuelve el primer mensaje de validación del formulario para alertas generales."""
    for errores in form.errors.values():
        if errores:
            return str(errores[0])
    return 'Revise los datos ingresados.'


class CapacitacionForm(forms.ModelForm):
    """Valida datos académicos y organizativos de Capacitacion; excluye codigo para asignarlo al guardar."""

    class Meta:
        model = Capacitacion
        fields = (
            'nombre',
            'descripcion',
            'area_formacion',
            'tipo_modalidad',
            'proveedor',
            'proyecto',
            'horas_duracion',
            'fecha_inicio',
            'fecha_fin',
            'hora_inicio',
            'frecuencia',
            'horas_por_sesion',
            'estado',
            'lugar_o_enlace',
            'cupo_maximo',
            'facultades',
        )
        error_messages = {
            'hora_inicio': {'invalid': 'Ingrese una hora de inicio válida, por ejemplo 08:00.'},
            'frecuencia': {'invalid_choice': 'La frecuencia debe ser semanal o diaria.'},
            'horas_por_sesion': {'invalid': 'Las horas por sesión deben ser un número entero.'},
            'nombre': {'required': 'El nombre de la capacitación es obligatorio.'},
            'area_formacion': {'required': 'Debe seleccionar un área de formación.'},
            'tipo_modalidad': {'required': 'Debe seleccionar un tipo y modalidad.'},
            'horas_duracion': {
                'required': 'Indique la duración en horas.',
                'invalid': MENSAJE_ERROR_NUMERICO,
            },
            'cupo_maximo': {
                'required': 'Indique el cupo máximo.',
                'invalid': MENSAJE_ERROR_NUMERICO,
            },
            'fecha_inicio': {
                'required': 'La fecha de inicio es obligatoria.',
                'invalid': 'Ingrese una fecha de inicio válida.',
            },
            'fecha_fin': {
                'required': 'La fecha de finalización es obligatoria.',
                'invalid': 'Ingrese una fecha de finalización válida.',
            },
            'estado': {
                'required': 'Seleccione el estado de la capacitación.',
                'invalid_choice': 'El estado seleccionado no es válido.',
            },
        }

    def __init__(self, data=None, *args, **kwargs):
        instance = kwargs.get('instance')
        if data is not None:
            data = self._aplicar_valores_por_defecto(data, instance)
        super().__init__(data, *args, **kwargs)
        self._configurar_catalogos(instance)
        self._configurar_horario(instance)

    def _configurar_horario(self, instance):
        """Con horario, la fecha de fin no se escribe: se calcula con la última sesión.

        El horario se usa cuando el formulario lo envía (campo frecuencia). Los envíos que no lo
        traen, como los de otras pantallas o integraciones, siguen pidiendo la fecha de fin.

        Una capacitación guardada sin horario (las históricas) lo tiene opcional: no se le pone uno
        de antemano y, si se deja vacío, conserva su fecha de fin. Así corregir otro dato no
        recalcula sus fechas. Si guardó un horario a medias (p. ej. solo la frecuencia), se muestra
        vacío con la opción «Sin horario» marcada: elegirla deja el horario vacío aunque quede algún
        campo escrito.
        """
        existente = instance is not None and not instance._state.adding
        self.horario_opcional = existente and not instance.tiene_horario
        if 'frecuencia' not in self.fields:
            self.usa_horario = False
            return
        if self.is_bound:
            self.usa_horario = 'usa_horario' in self.data or 'frecuencia' in self.data
            if self.horario_opcional and not self.data.get('frecuencia') and (
                    'frecuencia' in self.data  # «Sin horario» elegido
                    or not any(self.data.get(campo) for campo in CAMPOS_HORARIO)):
                self.usa_horario = False
        else:
            self.usa_horario = not self.horario_opcional
            if self.horario_opcional:
                for campo in CAMPOS_HORARIO:  # lo que guardó a medias no se muestra
                    self.initial[campo] = '' if campo == 'frecuencia' else None
        if not self.usa_horario:
            return
        self.fields['fecha_fin'].required = False
        if not self.is_bound and not existente:
            horas = int(self.initial.get('horas_duracion') or 8)
            for campo, valor in (
                ('hora_inicio', time(8, 0)),
                ('frecuencia', horario.SEMANAL),
                ('horas_por_sesion', min(horas, 8)),
            ):
                if self.initial.get(campo) in (None, ''):
                    self.initial[campo] = valor

    def _aplicar_valores_por_defecto(self, data, instance):
        data = data.copy()
        campos = set(self._meta.fields)
        existente = instance is not None and not instance._state.adding
        if 'estado' in campos and 'estado' not in data:
            data['estado'] = instance.estado if existente else 'Planificada'
        if 'cupo_maximo' in campos and ('cupo_maximo' not in data or data.get('cupo_maximo') == ''):
            data['cupo_maximo'] = instance.cupo_maximo if existente else 30
        if 'horas_duracion' in campos and 'horas_duracion' not in data:
            data['horas_duracion'] = instance.horas_duracion if existente else 1
        return data

    def _configurar_catalogos(self, instance):
        existente = instance is not None and not instance._state.adding
        for campo, modelo in (
            ('area_formacion', AreaFormacion),
            ('tipo_modalidad', TipoModalidad),
            ('proveedor', Proveedor),
            ('proyecto', Proyecto),
        ):
            if campo not in self.fields:
                continue
            filtro = Q(activo=True)
            actual_id = getattr(instance, f'{campo}_id', None) if existente else None
            if actual_id:
                filtro |= Q(pk=actual_id)
            self.fields[campo].queryset = modelo.objects.filter(filtro)
        if 'facultades' in self.fields:
            filtro = Q(activo=True)
            if existente:
                filtro |= Q(capacitaciones_dirigidas=instance)
            self.fields['facultades'].queryset = Facultad.objects.filter(filtro).distinct()

    def clean_nombre(self):
        nombre = (self.cleaned_data.get('nombre') or '').strip()
        if not nombre:
            raise forms.ValidationError('El nombre de la capacitación es obligatorio.')
        return nombre

    def clean_descripcion(self):
        descripcion = (self.cleaned_data.get('descripcion') or '').strip()
        return descripcion or None

    def clean_lugar_o_enlace(self):
        lugar = (self.cleaned_data.get('lugar_o_enlace') or '').strip()
        return lugar or None

    def clean_horas_duracion(self):
        horas = self.cleaned_data.get('horas_duracion')
        if horas is not None and horas < 1:
            raise forms.ValidationError('La duración debe ser de al menos 1 hora.')
        return horas

    def clean_cupo_maximo(self):
        cupo = self.cleaned_data.get('cupo_maximo')
        if cupo is not None and cupo < 1:
            raise forms.ValidationError('El cupo máximo debe ser de al menos 1 participante.')
        return cupo

    def clean(self):
        cleaned_data = super().clean()
        fecha_inicio = cleaned_data.get('fecha_inicio')
        fecha_fin = cleaned_data.get('fecha_fin')
        if getattr(self, 'usa_horario', False):
            self._clean_horario(cleaned_data)
            return cleaned_data
        if getattr(self, 'horario_opcional', False):
            # Sin horario: se borra también lo que hubiera a medias, para que no quede incompleto.
            cleaned_data.update(hora_inicio=None, frecuencia='', horas_por_sesion=None)
        if fecha_inicio and fecha_fin and fecha_fin < fecha_inicio:
            self.add_error(
                'fecha_fin',
                'La fecha de finalización no puede ser anterior a la fecha de inicio.',
            )
        return cleaned_data

    def _clean_horario(self, cleaned_data):
        hora = cleaned_data.get('hora_inicio')
        frecuencia = cleaned_data.get('frecuencia')
        por_sesion = cleaned_data.get('horas_por_sesion')
        horas = cleaned_data.get('horas_duracion')
        if hora is None and 'hora_inicio' not in self.errors:
            self.add_error('hora_inicio', 'Indique la hora de inicio.')
        if not frecuencia and 'frecuencia' not in self.errors:
            self.add_error('frecuencia', 'Elija si las sesiones son semanales o diarias.')
        if por_sesion is None:
            if 'horas_por_sesion' not in self.errors:
                self.add_error('horas_por_sesion', 'Indique cuántas horas dura cada sesión.')
        elif not 1 <= por_sesion <= horario.MAX_HORAS_POR_SESION:
            self.add_error(
                'horas_por_sesion',
                f'Cada sesión debe durar entre 1 y {horario.MAX_HORAS_POR_SESION} horas.',
            )
            por_sesion = None
        if horas and por_sesion:
            por_sesion = horario.horas_sesion(horas, por_sesion)
            cleaned_data['horas_por_sesion'] = por_sesion
            if hora is not None and horario.pasa_de_medianoche(hora, por_sesion):
                self.add_error('horas_por_sesion', 'La sesión terminaría después de la medianoche.')
        fecha_inicio = cleaned_data.get('fecha_inicio')
        if fecha_inicio and horas and por_sesion and frecuencia:
            fin = horario.fecha_fin(fecha_inicio, horas, por_sesion, frecuencia)
            cleaned_data['fecha_fin'] = fin
            self.instance.fecha_fin = fin
        elif not cleaned_data.get('fecha_fin') and 'fecha_fin' not in self.errors:
            # Sin datos suficientes no hay fecha de fin; los otros errores ya explican qué falta.
            cleaned_data['fecha_fin'] = fecha_inicio

    def save(self, commit=True, codigo=None):
        if not self.instance._state.adding:
            if codigo is not None:
                self.instance.codigo = codigo
            return super().save(commit=commit)

        if not commit:
            cap = super().save(commit=False)
            if codigo is not None:
                cap.codigo = codigo
            return cap

        datos = {
            'nombre': self.instance.nombre,
            'descripcion': self.instance.descripcion,
            'area_formacion_id': self.instance.area_formacion_id,
            'tipo_modalidad_id': self.instance.tipo_modalidad_id,
            'proveedor_id': self.instance.proveedor_id,
            'proyecto_id': self.instance.proyecto_id,
            'horas_duracion': self.instance.horas_duracion,
            'fecha_inicio': self.instance.fecha_inicio,
            'fecha_fin': self.instance.fecha_fin,
            'hora_inicio': self.instance.hora_inicio,
            'frecuencia': self.instance.frecuencia,
            'horas_por_sesion': self.instance.horas_por_sesion,
            'estado': self.instance.estado,
            'lugar_o_enlace': self.instance.lugar_o_enlace,
            'cupo_maximo': self.instance.cupo_maximo,
        }
        with transaction.atomic():
            codigo_final = codigo or siguiente_codigo_capacitacion(
                anio_desde_fecha(self.instance.fecha_inicio)
            )
            cap = Capacitacion.objects.create(codigo=codigo_final, **datos)
            self.instance = cap
            if 'facultades' in self.cleaned_data:
                cap.facultades.set(self.cleaned_data['facultades'])
        return cap


class DuplicarCapacitacionForm(CapacitacionForm):
    """Formulario para clonar una capacitación conservando el resto de parámetros de la original.

    También pide el horario (hora, horas por sesión y frecuencia), que llega lleno con el de la
    original; con horario, la fecha de fin se calcula. Las horas en total se copian de la original.
    """

    class Meta(CapacitacionForm.Meta):
        fields = ('nombre', 'fecha_inicio', 'fecha_fin', 'hora_inicio', 'frecuencia', 'horas_por_sesion')

    def _clean_horario(self, cleaned_data):
        cleaned_data.setdefault('horas_duracion', self.instance.horas_duracion)
        super()._clean_horario(cleaned_data)


class EvidenciaForm(forms.ModelForm):
    """Valida tipo, extensión, tamaño máximo y firma binaria real de evidencias."""

    class Meta:
        model = Evidencia
        fields = ('tipo_evidencia', 'archivo', 'descripcion')
        error_messages = {
            'archivo': {
                'required': 'Debes adjuntar un archivo válido (.pdf, .png, .jpg o .jpeg).',
            },
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mime_verificado = None

    def clean_archivo(self):
        archivo = self.cleaned_data.get('archivo')
        if not archivo:
            raise forms.ValidationError('Debes adjuntar un archivo válido (.pdf, .png, .jpg o .jpeg).')
        if archivo.size <= 0:
            raise forms.ValidationError('El archivo adjunto está vacío.')
        if archivo.size > MAX_EVIDENCIA_BYTES:
            raise forms.ValidationError('El archivo supera el tamaño máximo permitido (10 MB).')

        ext = Path(archivo.name).suffix.lower()
        if ext not in FIRMAS_EVIDENCIA:
            raise forms.ValidationError(
                'Extensión no permitida. Solo se aceptan archivos .pdf, .png, .jpg o .jpeg.'
            )

        firma_esperada, mime_real = FIRMAS_EVIDENCIA[ext]
        archivo.seek(0)
        cabecera = archivo.read(len(firma_esperada))
        archivo.seek(0)
        if not cabecera.startswith(firma_esperada):
            raise forms.ValidationError(
                'El contenido del archivo no corresponde a una firma válida para su extensión.'
            )

        self.mime_verificado = mime_real
        return archivo


class EvidenciaAdminForm(EvidenciaForm):
    """Django Admin: los mismos controles que la web; nombre, tamaño y tipo salen del archivo."""

    class Meta(EvidenciaForm.Meta):
        fields = ('capacitacion', *EvidenciaForm.Meta.fields)

    def clean_archivo(self):
        if 'archivo' not in self.changed_data:
            return self.cleaned_data.get('archivo')  # se conserva el que ya estaba
        archivo = super().clean_archivo()
        self.instance.nombre_original = Path(archivo.name).name[:255]
        self.instance.tamano_bytes = archivo.size
        self.instance.mime_type = self.mime_verificado
        return archivo
