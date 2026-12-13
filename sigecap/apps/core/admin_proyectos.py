"""Django Admin de modelos con clave foránea a Proyecto: el presupuesto es un monto.

Sin puede_ver_montos, la columna no se consulta en el selector, el detalle, el listado, el
filtro ni la validación. Con permiso, todo funciona como en el Admin estándar.
"""
from django.contrib import admin

from .permissions import proyectos_sin_montos, puede_ver_montos


class ProyectoSinMontosAdmin:
    """Mixin de ModelAdmin para modelos con el campo `proyecto`."""

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if puede_ver_montos(request.user):
            return queryset
        # Un select_related propio desactiva el automático del listado: se incluyen sus relaciones.
        relaciones = [campo.name for campo in self.opts.fields
                      if campo.many_to_one and campo.name in self.list_display]
        return proyectos_sin_montos(queryset.select_related('proyecto', *relaciones), request.user, 'proyecto__')

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        campo = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == 'proyecto' and campo is not None:
            campo.queryset = proyectos_sin_montos(campo.queryset, request.user)
        return campo


class FiltroProyecto(admin.RelatedFieldListFilter):
    """Filtro lateral por proyecto, con las mismas opciones que el estándar."""

    def field_choices(self, field, request, model_admin):
        proyectos = field.remote_field.model._default_manager.order_by(
            *self.field_admin_ordering(field, request, model_admin))
        return [(p.pk, str(p)) for p in proyectos_sin_montos(proyectos, request.user)]
