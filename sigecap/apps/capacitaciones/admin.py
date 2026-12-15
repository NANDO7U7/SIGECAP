from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db import transaction

from apps.core.admin_edicion import BloqueoEdicionAdmin
from apps.core.admin_proyectos import ProyectoSinMontosAdmin

from .forms import EvidenciaAdminForm
from .models import Capacitacion, Participacion, Evidencia, EncuestaSatisfaccion, bloquear_capacitacion
from .reglas import (
    DEPENDIENTES_CAPACITACION, MENSAJE_HISTORIAL, ConHistorial, comprobar_eliminacion, inscripciones_vigentes,
    validar_cambio_proyecto,
)

REVISION_FIELDS = ('horas_completadas', 'horas_acreditadas', 'estado_revision', 'revision_por', 'revision_en')


class ParticipacionSinAcreditacionAdmin:
    readonly_fields = REVISION_FIELDS

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if db_field.name == 'estado_asistencia':
            kwargs['choices'] = [choice for choice in db_field.choices if choice[0] != 'Aprobó']
        return super().formfield_for_choice_field(db_field, request, **kwargs)

    def has_delete_permission(self, request, obj=None):
        return False


class ParticipacionInline(ParticipacionSinAcreditacionAdmin, admin.TabularInline):
    model = Participacion
    extra = 1
    autocomplete_fields = ['persona']

    def has_change_permission(self, request, obj=None):
        return False

class EvidenciaInline(admin.TabularInline):
    model = Evidencia
    form = EvidenciaAdminForm
    fields = ('tipo_evidencia', 'archivo', 'descripcion')
    extra = 1


class EncuestaSatisfaccionForm(forms.ModelForm):
    """D14: encuesta anónima o de una inscripción vigente. Las ya guardadas se pueden corregir."""

    class Meta:
        model = EncuestaSatisfaccion
        fields = '__all__'

    def clean(self):
        datos = super().clean()
        participante = self.cleaned_data.get('participante')
        capacitacion = self.cleaned_data.get('capacitacion')
        cambia = self.instance._state.adding or {'capacitacion', 'participante'} & set(self.changed_data)
        if participante and capacitacion and cambia:
            if not capacitacion._state.adding:
                bloquear_capacitacion(capacitacion.pk)  # la retirada espera a que se guarde la encuesta
            if not inscripciones_vigentes(capacitacion).filter(persona=participante).exists():
                self.add_error('participante', 'El participante no tiene una inscripción vigente en la capacitación.')
        return datos


class EncuestaSatisfaccionInline(admin.TabularInline):
    model = EncuestaSatisfaccion
    form = EncuestaSatisfaccionForm
    extra = 0
    readonly_fields = ['puntaje_general', 'created_at']


class CapacitacionAdminForm(forms.ModelForm):
    """Aplica al proyecto la misma regla que la web y la Consola PIF."""
    usuario = None  # lo asigna CapacitacionAdmin.get_form

    class Meta:
        model = Capacitacion
        fields = '__all__'
        # El registro de asistencia por QR se quitó (PR #9): marcarlo no habilitaría nada. La columna
        # sigue en la base; quitarla sería otra migración, con pérdida de datos.
        exclude = ('asistencia_qr_habilitada',)

    def clean(self):
        datos = super().clean()
        if not self.instance._state.adding and 'proyecto' in self.cleaned_data:
            proyecto = self.cleaned_data['proyecto']
            try:
                validar_cambio_proyecto(bloquear_capacitacion(self.instance.pk),
                                        proyecto.pk if proyecto else None, self.usuario)
            except forms.ValidationError as error:
                self.add_error('proyecto', error)
        return datos


@admin.register(Capacitacion)
class CapacitacionAdmin(BloqueoEdicionAdmin, ProyectoSinMontosAdmin, admin.ModelAdmin):
    form = CapacitacionAdminForm
    list_display = ('codigo', 'nombre', 'area_formacion', 'tipo_modalidad', 'estado', 'horas_duracion', 'fecha_inicio', 'fecha_fin')
    list_filter = ('estado', 'area_formacion', 'tipo_modalidad', 'fecha_inicio')
    search_fields = ('codigo', 'nombre', 'descripcion')
    filter_horizontal = ('facultades',)
    inlines = [ParticipacionInline, EvidenciaInline, EncuestaSatisfaccionInline]
    date_hierarchy = 'fecha_inicio'

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change=change, **kwargs)  # clase nueva en cada petición
        form.usuario = request.user
        return form

    def get_deleted_objects(self, objs, request):
        """En cascada rige el permiso de borrado de D9, no las condiciones del Admin de cada modelo."""
        borrados, totales, sin_permiso, protegidos = super().get_deleted_objects(objs, request)
        sin_permiso = set(sin_permiso) - {
            Capacitacion._meta.get_field(relacion).related_model._meta.verbose_name
            for relacion, permiso in DEPENDIENTES_CAPACITACION if request.user.has_perm(permiso)}
        return borrados, totales, sin_permiso, protegidos

    def _comprobar_eliminacion(self, request, pks):
        """Repite D9 con las filas bloqueadas: otra petición pudo añadir registros tras confirmar."""
        for pk in sorted(pks):
            try:
                comprobar_eliminacion(request.user, bloquear_capacitacion(pk))
            except Capacitacion.DoesNotExist:
                continue
            except ConHistorial:
                raise PermissionDenied(MENSAJE_HISTORIAL) from None

    def delete_model(self, request, obj):
        with transaction.atomic():
            self._comprobar_eliminacion(request, [obj.pk])
            super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        with transaction.atomic():
            self._comprobar_eliminacion(request, list(queryset.values_list('pk', flat=True)))
            super().delete_queryset(request, queryset)

@admin.register(Participacion)
class ParticipacionAdmin(ParticipacionSinAcreditacionAdmin, admin.ModelAdmin):
    list_display = ('persona', 'capacitacion', 'estado_asistencia', 'calificacion', 'horas_acreditadas', 'certificado_emitido')
    list_filter = ('estado_asistencia', 'certificado_emitido', 'capacitacion__area_formacion')
    search_fields = ('persona__nombres', 'persona__apellidos', 'persona__codigo_empleado', 'capacitacion__codigo', 'capacitacion__nombre')
    autocomplete_fields = ['persona', 'capacitacion']

    def get_readonly_fields(self, request, obj=None):
        if obj:
            return (*self.readonly_fields, 'persona', 'capacitacion', 'estado_asistencia')
        return self.readonly_fields

    def save_model(self, request, obj, form, change):
        if change:
            obj.save(update_fields=['calificacion', 'certificado_emitido', 'observaciones'])
        else:
            super().save_model(request, obj, form, change)

@admin.register(Evidencia)
class EvidenciaAdmin(BloqueoEdicionAdmin, admin.ModelAdmin):
    form = EvidenciaAdminForm
    readonly_fields = ('nombre_original', 'tamano_bytes', 'mime_type')
    list_display = ('nombre_original', 'tipo_evidencia', 'capacitacion', 'tamano_bytes', 'created_at')
    list_filter = ('tipo_evidencia', 'created_at')
    search_fields = ('nombre_original', 'capacitacion__codigo', 'capacitacion__nombre')

    def has_delete_permission(self, request, obj=None):
        # D6: eliminar una evidencia modifica la capacitación.
        return (request.user.has_perm('capacitaciones.change_capacitacion')
                and super().has_delete_permission(request, obj))

@admin.register(EncuestaSatisfaccion)
class EncuestaSatisfaccionAdmin(admin.ModelAdmin):
    form = EncuestaSatisfaccionForm
    list_display = ('capacitacion', 'participante', 'puntaje_general', 'claridad_facilitador', 'dominio_tema', 'utilidad_practica', 'created_at')
    list_filter = ('capacitacion__area_formacion', 'created_at')
    search_fields = ('capacitacion__codigo', 'capacitacion__nombre', 'participante__nombres', 'participante__apellidos')
