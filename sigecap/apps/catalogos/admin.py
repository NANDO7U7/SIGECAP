from django import forms
from django.contrib import admin

from apps.core.money import format_usd

from .models import Facultad, AreaFormacion, TipoModalidad, Proyecto, Proveedor

@admin.register(Facultad)
class FacultadAdmin(admin.ModelAdmin):
    list_display = ('codigo', 'nombre', 'activo', 'created_at')
    list_filter = ('activo',)
    search_fields = ('codigo', 'nombre', 'descripcion')
    ordering = ('codigo',)

@admin.register(AreaFormacion)
class AreaFormacionAdmin(admin.ModelAdmin):
    list_display = ('codigo', 'nombre', 'activo', 'created_at')
    list_filter = ('activo',)
    search_fields = ('codigo', 'nombre', 'descripcion')
    ordering = ('codigo',)

@admin.register(TipoModalidad)
class TipoModalidadAdmin(admin.ModelAdmin):
    list_display = ('tipo', 'modalidad', 'activo')
    list_filter = ('tipo', 'modalidad', 'activo')
    search_fields = ('tipo', 'modalidad', 'descripcion')

class ProyectoForm(forms.ModelForm):
    class Meta:
        model = Proyecto
        fields = '__all__'
        labels = {'presupuesto_asignado': 'Presupuesto Asignado (USD)'}


@admin.register(Proyecto)
class ProyectoAdmin(admin.ModelAdmin):
    form = ProyectoForm
    list_display = ('codigo', 'nombre', 'fuente_financiamiento', 'presupuesto_asignado_usd', 'activo')
    list_filter = ('fuente_financiamiento', 'activo')
    search_fields = ('codigo', 'nombre', 'fuente_financiamiento')

    @admin.display(description='Presupuesto Asignado (USD)', ordering='presupuesto_asignado')
    def presupuesto_asignado_usd(self, obj):
        return format_usd(obj.presupuesto_asignado)

@admin.register(Proveedor)
class ProveedorAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'tipo', 'pais', 'contacto_nombre', 'contacto_email', 'activo')
    list_filter = ('tipo', 'pais', 'activo')
    search_fields = ('nombre', 'contacto_nombre', 'contacto_email')
