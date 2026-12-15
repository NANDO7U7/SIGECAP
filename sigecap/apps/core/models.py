import uuid
from django.db import models
from django.contrib.auth.models import User

class AuditLog(models.Model):
    """
    Bitácora inmutable de auditoría para trazabilidad de cambios críticos.
    Cumple con lineamientos OWASP y políticas institucionales.
    """
    ACCIONES = [
        ('INSERT', 'Creación'),
        ('UPDATE', 'Modificación'),
        ('DELETE', 'Eliminación'),
        ('LOGIN', 'Inicio de Sesión'),
        ('EXPORT', 'Exportación de Datos'),
        ('IMPORT', 'Importación Masiva'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_logs')
    tabla_afectada = models.CharField(max_length=80, verbose_name='Tabla o Módulo')
    registro_id = models.CharField(max_length=100, null=True, blank=True, verbose_name='ID de Registro')
    accion = models.CharField(max_length=20, choices=ACCIONES, verbose_name='Acción Realizada')
    detalles = models.JSONField(null=True, blank=True, verbose_name='Detalle de Cambios')
    ip_origen = models.GenericIPAddressField(null=True, blank=True, verbose_name='IP Origen')
    user_agent = models.TextField(null=True, blank=True, verbose_name='Navegador / Dispositivo')
    fecha_hora = models.DateTimeField(auto_now_add=True, verbose_name='Fecha y Hora')

    class Meta:
        db_table = 'auditoria_logs'
        verbose_name = 'Registro de Auditoría'
        verbose_name_plural = 'Bitácora de Auditoría'
        ordering = ['-fecha_hora']
        indexes = [
            models.Index(fields=['tabla_afectada', 'registro_id', '-fecha_hora'], name='audit_tabla_reg_fecha_idx'),
            models.Index(fields=['-fecha_hora'], name='audit_fecha_idx'),
        ]

    def __str__(self):
        user_str = self.usuario.username if self.usuario else 'Sistema'
        return f"[{self.fecha_hora.strftime('%Y-%m-%d %H:%M')}] {user_str} - {self.accion} en {self.tabla_afectada}"


class ContadorCodigo(models.Model):
    """Contador transaccional para generación correlativa segura de códigos."""

    prefijo = models.CharField(max_length=20, verbose_name='Prefijo')
    anio = models.PositiveIntegerField(default=0, verbose_name='Año')
    ultimo_valor = models.PositiveIntegerField(default=0, verbose_name='Último Valor')

    class Meta:
        db_table = 'contadores_codigo'
        verbose_name = 'Contador de Código'
        verbose_name_plural = 'Contadores de Códigos'
        constraints = [
            models.UniqueConstraint(
                fields=['prefijo', 'anio'],
                name='contador_codigo_prefijo_anio_uniq',
            ),
        ]

    def __str__(self):
        sufijo_anio = f'-{self.anio}' if self.anio else ''
        return f'{self.prefijo}{sufijo_anio}: {self.ultimo_valor}'


class PermisoAgregadoMigracion(models.Model):
    """Permiso que una migración añadió a un grupo, para que revertirla retire solo ese.

    Guarda identificadores y no claves foráneas: borrar un grupo no debe depender de esta tabla.
    """

    migracion = models.CharField(max_length=100, verbose_name='Migración')
    grupo_id = models.BigIntegerField(verbose_name='ID del grupo')
    permiso_id = models.BigIntegerField(verbose_name='ID del permiso')

    class Meta:
        db_table = 'permisos_agregados_migracion'
        verbose_name = 'Permiso agregado por migración'
        verbose_name_plural = 'Permisos agregados por migraciones'
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=['migracion', 'grupo_id', 'permiso_id'],
                name='permiso_agregado_migracion_uniq',
            ),
        ]

    def __str__(self):
        return f'{self.migracion}: permiso {self.permiso_id} en grupo {self.grupo_id}'
