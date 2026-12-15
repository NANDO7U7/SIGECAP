"""Mixins de Django Admin para montos: bloqueo de la fila editada y permisos."""
from django.db import transaction

from .permissions import puede_ver_montos


class BloqueoEdicionAdmin:
    """Al guardar, bloquea la fila y la vuelve a leer: lo que valida el formulario (por ejemplo, un
    importe histórico) no puede cambiar hasta que termina la transacción del Admin."""

    def get_object(self, request, object_id, from_field=None):
        obj = super().get_object(request, object_id, from_field)
        if obj is None or request.method != 'POST' or not transaction.get_connection().in_atomic_block:
            return obj
        self.model._base_manager.select_for_update().filter(pk=obj.pk).values_list('pk').first()
        return super().get_object(request, object_id, from_field)


class SoloConMontosAdmin:
    """Modelos que son montos: sin puede_ver_montos no se listan, abren ni escriben.

    Django concede la lectura a quien tiene el permiso de modificar; aquí no basta. Tampoco se
    consulta la fila: el Admin la lee antes de responder 403.
    """

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return queryset if puede_ver_montos(request.user) else queryset.none()

    def has_view_permission(self, request, obj=None):
        return puede_ver_montos(request.user) and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        return puede_ver_montos(request.user) and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return puede_ver_montos(request.user) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return puede_ver_montos(request.user) and super().has_delete_permission(request, obj)
