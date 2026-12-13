from django import forms
from django.contrib import admin

from apps.core.admin_edicion import BloqueoEdicionAdmin, SoloConMontosAdmin
from apps.core.admin_proyectos import FiltroProyecto, ProyectoSinMontosAdmin
from apps.core.money import format_usd
from apps.core.montos import historico_sin_traslado, monto_guardado, validar_monto
from apps.core.permissions import puede_editar_montos

from .models import PresupuestoAnual, GastoCapacitacion
from .totales import DESCRIPCION_COSTO_PUBLICADO, es_copia_del_costo_publicado


class PresupuestoAnualForm(forms.ModelForm):
    class Meta:
        model = PresupuestoAnual
        fields = '__all__'
        labels = {'monto_total_asignado': 'Monto Total Asignado (USD)'}

    def clean_monto_total_asignado(self):
        return validar_monto(self.cleaned_data['monto_total_asignado'], etiqueta='El monto asignado',
                             actual=monto_guardado(self, 'monto_total_asignado'))

    def clean(self):
        datos = super().clean()
        historico_sin_traslado(self, ('monto_total_asignado',), ('anio', 'proyecto'))
        return datos


class GastoCapacitacionForm(forms.ModelForm):
    class Meta:
        model = GastoCapacitacion
        fields = '__all__'
        labels = {
            'monto_planificado': 'Monto Planificado (USD)',
            'monto_ejecutado': 'Monto Ejecutado (USD)',
        }

    def clean_monto_planificado(self):
        return validar_monto(self.cleaned_data['monto_planificado'], etiqueta='El monto planificado',
                             actual=monto_guardado(self, 'monto_planificado'))

    def clean_monto_ejecutado(self):
        return validar_monto(self.cleaned_data['monto_ejecutado'], etiqueta='El monto ejecutado',
                             actual=monto_guardado(self, 'monto_ejecutado'))

    def clean(self):
        datos = super().clean()
        historico_sin_traslado(self, ('monto_planificado', 'monto_ejecutado'), ('capacitacion', 'rubro'))
        campos = ('rubro', 'monto_planificado', 'monto_ejecutado', 'estado', 'numero_comprobante', 'descripcion')
        if all(campo in self.cleaned_data for campo in campos):
            gasto = GastoCapacitacion(**{campo: self.cleaned_data[campo] for campo in campos})
            if gasto.monto_ejecutado and not (gasto.descripcion or '').strip() and es_copia_del_costo_publicado(gasto):
                self.add_error('descripcion', 'Este gasto se confundiría con el costo publicado y no se sumaría. Si '
                                              'ya se pagó, use el estado Ejecutado o describa el gasto; si es el '
                                              f'costo publicado, escriba «{DESCRIPCION_COSTO_PUBLICADO}».')
        return datos


@admin.register(PresupuestoAnual)
class PresupuestoAnualAdmin(SoloConMontosAdmin, BloqueoEdicionAdmin, ProyectoSinMontosAdmin, admin.ModelAdmin):
    """Como el presupuesto de un proyecto: verlo exige puede_ver_montos y escribirlo, puede_editar_montos."""
    form = PresupuestoAnualForm
    list_display = ('anio', 'monto_asignado_usd', 'proyecto', 'created_at')
    list_filter = ('anio', ('proyecto', FiltroProyecto))

    def has_add_permission(self, request):
        return puede_editar_montos(request.user) and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return puede_editar_montos(request.user) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return puede_editar_montos(request.user) and super().has_delete_permission(request, obj)

    @admin.display(description='Monto Total Asignado (USD)', ordering='monto_total_asignado')
    def monto_asignado_usd(self, obj):
        return format_usd(obj.monto_total_asignado)


@admin.register(GastoCapacitacion)
class GastoCapacitacionAdmin(SoloConMontosAdmin, BloqueoEdicionAdmin, admin.ModelAdmin):
    form = GastoCapacitacionForm
    list_display = ('capacitacion', 'rubro', 'monto_planificado_usd', 'monto_ejecutado_usd', 'estado', 'numero_comprobante')
    list_filter = ('rubro', 'estado', 'capacitacion__area_formacion')
    search_fields = ('capacitacion__codigo', 'capacitacion__nombre', 'numero_comprobante', 'descripcion')
    autocomplete_fields = ['capacitacion']

    @admin.display(description='Monto Planificado (USD)', ordering='monto_planificado')
    def monto_planificado_usd(self, obj):
        return format_usd(obj.monto_planificado)

    @admin.display(description='Monto Ejecutado (USD)', ordering='monto_ejecutado')
    def monto_ejecutado_usd(self, obj):
        return format_usd(obj.monto_ejecutado)
