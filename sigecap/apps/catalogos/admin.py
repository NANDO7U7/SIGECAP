from django import forms
from django.contrib import admin
from django.db import transaction

from apps.core.admin_edicion import BloqueoEdicionAdmin
from apps.core.money import format_usd
from apps.core.montos import monto_guardado, validar_monto
from apps.core.permissions import CAMPOS_MONTO_PROYECTO, proyectos_sin_montos, puede_editar_montos, puede_ver_montos

from .codigos_proyecto import esperar_turno_de_alta, validar_codigo_nuevo
from .facultades import validar_nombre_nuevo
from .models import Facultad, AreaFormacion, TipoModalidad, Proyecto, Proveedor

class FacultadForm(forms.ModelForm):
    class Meta:
        model = Facultad
        fields = '__all__'

    def clean_nombre(self):
        nombre = self.cleaned_data['nombre']
        if 'nombre' in self.changed_data:  # una repetida anterior se puede seguir editando
            validar_nombre_nuevo(nombre, self.instance.pk)
        return nombre


@admin.register(Facultad)
class FacultadAdmin(admin.ModelAdmin):
    form = FacultadForm

    def get_object(self, request, object_id, from_field=None):
        if (request.method == 'POST' and transaction.get_connection().in_atomic_block
                and self.has_change_permission(request)):
            esperar_turno_de_alta()  # se compara con el nombre vigente
        return super().get_object(request, object_id, from_field)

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

    def clean_codigo(self):
        codigo = self.cleaned_data['codigo']
        if 'codigo' in self.changed_data:  # una colisión anterior se puede seguir editando
            validar_codigo_nuevo(codigo, self.instance.pk)
        return codigo

    def clean_presupuesto_asignado(self):
        valor = self.cleaned_data.get('presupuesto_asignado')
        if valor is None:
            return None  # vacío = no registrado; no es lo mismo que cero (D13-B)
        return validar_monto(valor, etiqueta='El presupuesto asignado',
                             actual=monto_guardado(self, 'presupuesto_asignado'))


@admin.register(Proyecto)
class ProyectoAdmin(BloqueoEdicionAdmin, admin.ModelAdmin):
    """El presupuesto es un monto: sin puede_ver_montos ni se consulta ni se muestra, y
    solo quien puede editar montos lo modifica (si no, queda de solo lectura o excluido)."""
    form = ProyectoForm
    list_display = ('codigo', 'nombre', 'fuente_financiamiento', 'presupuesto_asignado_usd', 'activo')
    list_filter = ('fuente_financiamiento', 'activo')
    search_fields = ('codigo', 'nombre', 'fuente_financiamiento')

    def get_object(self, request, object_id, from_field=None):
        if request.method == 'POST' and transaction.get_connection().in_atomic_block:
            esperar_turno_de_alta()  # antes que la fila del proyecto
        return super().get_object(request, object_id, from_field)

    def get_queryset(self, request):
        return proyectos_sin_montos(super().get_queryset(request), request.user)

    def lookup_allowed(self, lookup, value, request):
        # Filtrar por el presupuesto en la URL permitiría deducirlo sin verlo.
        if not puede_ver_montos(request.user) and set(lookup.split('__')) & set(CAMPOS_MONTO_PROYECTO):
            return False
        return super().lookup_allowed(lookup, value, request)

    def get_list_display(self, request):
        columnas = super().get_list_display(request)
        if puede_ver_montos(request.user):
            return columnas
        return tuple(c for c in columnas if c != 'presupuesto_asignado_usd')

    def get_exclude(self, request, obj=None):
        excluidos = tuple(super().get_exclude(request, obj) or ())
        if puede_ver_montos(request.user):
            return excluidos
        return excluidos + CAMPOS_MONTO_PROYECTO

    def get_readonly_fields(self, request, obj=None):
        campos = tuple(super().get_readonly_fields(request, obj))
        if puede_ver_montos(request.user) and not puede_editar_montos(request.user):
            return campos + CAMPOS_MONTO_PROYECTO
        return campos

    @admin.display(description='Presupuesto Asignado (USD)', ordering='presupuesto_asignado')
    def presupuesto_asignado_usd(self, obj):
        return 'No registrado' if obj.presupuesto_asignado is None else format_usd(obj.presupuesto_asignado)

@admin.register(Proveedor)
class ProveedorAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'tipo', 'pais', 'contacto_nombre', 'contacto_email', 'activo')
    list_filter = ('tipo', 'pais', 'activo')
    search_fields = ('nombre', 'contacto_nombre', 'contacto_email')
