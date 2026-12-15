import logging

from django.db import IntegrityError, transaction
from django.shortcuts import render, redirect
from django.contrib import messages
from .facultades import validar_nombre_nuevo
from .models import Facultad, AreaFormacion, TipoModalidad, Proyecto, Proveedor
from django.core.exceptions import PermissionDenied, ValidationError
from apps.core.views import registrar_log
from apps.core.permissions import (
    can_view_catalogs, proyectos_sin_montos, require_administrative_permission, visible_catalog,
)

logger = logging.getLogger(__name__)


def administracion_catalogos(request):
    """
    Vista de administración de catálogos institucionales.
    Inspirado en el prototipo Google Stitch de Administración de Catálogos.
    """
    if request.method == 'POST':
        tipo_catalogo = request.POST.get('tipo_catalogo')
        model_name = {'facultad': 'facultad', 'area': 'areaformacion'}.get(tipo_catalogo)
        if not model_name:
            raise PermissionDenied
        require_administrative_permission(request.user, f'catalogos.add_{model_name}')
        
        modelo, tabla, etiqueta = {
            'facultad': (Facultad, 'facultades', 'Facultad'),
            'area': (AreaFormacion, 'areas_formacion', 'Área de Formación'),
        }[tipo_catalogo]
        codigo = request.POST.get('codigo', '').strip()
        nombre = request.POST.get('nombre', '').strip()
        descripcion = request.POST.get('descripcion', '').strip()
        if codigo and nombre:
            largo_codigo = modelo._meta.get_field('codigo').max_length
            largo_nombre = modelo._meta.get_field('nombre').max_length
            if len(codigo) > largo_codigo or len(nombre) > largo_nombre:
                messages.error(request, f'El código admite {largo_codigo} caracteres y el nombre {largo_nombre}.')
                return redirect('catalogos:administracion')
            try:
                with transaction.atomic():
                    if modelo is Facultad:
                        validar_nombre_nuevo(nombre)
                    obj = modelo.objects.create(codigo=codigo, nombre=nombre, descripcion=descripcion)
                    registrar_log(request, 'INSERT', tabla, obj.id, {'codigo': codigo, 'nombre': nombre})
            except ValidationError as error:
                messages.error(request, ' '.join(error.messages))
            except IntegrityError:
                logger.warning('Alta de catálogo %s rechazada por la base de datos.', tipo_catalogo, exc_info=True)
                messages.error(request, 'No se pudo guardar: el código o el nombre ya existe.')
            else:
                messages.success(request, f"{etiqueta} '{nombre}' creada exitosamente.")

        return redirect('catalogos:administracion')

    if not can_view_catalogs(request.user):
        raise PermissionDenied
    facultades = visible_catalog(request.user, Facultad).order_by('codigo')
    areas = visible_catalog(request.user, AreaFormacion).order_by('codigo')
    tipos_modalidad = visible_catalog(request.user, TipoModalidad).order_by('tipo', 'modalidad')
    proyectos = proyectos_sin_montos(visible_catalog(request.user, Proyecto), request.user).order_by('codigo')
    proveedores = visible_catalog(request.user, Proveedor).order_by('nombre')

    context = {
        'facultades': facultades,
        'areas': areas,
        'tipos_modalidad': tipos_modalidad,
        'proyectos': proyectos,
        'proveedores': proveedores,
    }
    return render(request, 'catalogos/administracion.html', context)
