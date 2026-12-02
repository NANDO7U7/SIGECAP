from django import forms
from django.contrib import admin

from apps.core.money import format_usd

from .models import PresupuestoAnual, GastoCapacitacion


class PresupuestoAnualForm(forms.ModelForm):
    class Meta:
        model = PresupuestoAnual
        fields = '__all__'
        labels = {'monto_total_asignado': 'Monto Total Asignado (USD)'}


class GastoCapacitacionForm(forms.ModelForm):
    class Meta:
        model = GastoCapacitacion
        fields = '__all__'
        labels = {
            'monto_planificado': 'Monto Planificado (USD)',
            'monto_ejecutado': 'Monto Ejecutado (USD)',
        }


@admin.register(PresupuestoAnual)
class PresupuestoAnualAdmin(admin.ModelAdmin):
    form = PresupuestoAnualForm
    list_display = ('anio', 'monto_asignado_usd', 'proyecto', 'created_at')
    list_filter = ('anio', 'proyecto')

    @admin.display(description='Monto Total Asignado (USD)', ordering='monto_total_asignado')
    def monto_asignado_usd(self, obj):
        return format_usd(obj.monto_total_asignado)


@admin.register(GastoCapacitacion)
class GastoCapacitacionAdmin(admin.ModelAdmin):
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
