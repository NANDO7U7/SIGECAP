"""Datos de prueba para los listados y la Consola PIF (rendimiento y paginación)."""
from datetime import date, timedelta
from decimal import Decimal
from itertools import count

from django.contrib.auth.models import Permission, User
from django.utils import timezone

from apps.capacitaciones.models import Capacitacion, Evidencia, Participacion
from apps.catalogos.models import AreaFormacion, Facultad, Proveedor, Proyecto, TipoModalidad
from apps.costos.models import GastoCapacitacion
from apps.personas.models import Persona

_secuencia = count(1)


def usuario_con_permisos(username, *permisos):
    """Usuario sin is_staff ni superusuario, con solo los permisos indicados ('app.codename')."""
    usuario = User.objects.create_user(username)
    for permiso in permisos:
        app_label, codename = permiso.split('.')
        usuario.user_permissions.add(
            Permission.objects.get(content_type__app_label=app_label, codename=codename))
    return usuario


def permitir_editar_capacitaciones(usuario):
    """Desde la Tarea 8d el Coordinador no edita capacitaciones guardadas: para probar a alguien que
    edita sin permiso de montos se añade a su usuario este permiso."""
    usuario.user_permissions.add(Permission.objects.get(codename='change_capacitacion'))


def crear_catalogos():
    n = next(_secuencia)
    return {
        'area': AreaFormacion.objects.create(codigo=f'AR-{n}', nombre=f'Área prueba {n}'),
        'modalidad': TipoModalidad.objects.create(tipo='Curso', modalidad=f'Virtual {n}'),
        'proveedor': Proveedor.objects.create(nombre=f'Proveedor prueba {n}'),
        'proyecto': Proyecto.objects.create(codigo=f'PR-{n}', nombre=f'Proyecto {n}',
                                            presupuesto_asignado=Decimal('5000')),
        'facultad': Facultad.objects.create(codigo=f'FA-{n}', nombre=f'Facultad prueba {n}'),
    }


def crear_persona(catalogos, **extra):
    n = next(_secuencia)
    datos = {
        'codigo_empleado': f'EMP-{n:05d}', 'nombres': f'Nombre{n}', 'apellidos': f'Apellido{n:05d}',
        'facultad': catalogos['facultad'], 'cargo_actual': 'Docente',
    }
    datos.update(extra)
    return Persona.objects.create(**datos)


def crear_capacitaciones(total, catalogos, *, anio=None, estado='Finalizada', con_relaciones=True,
                         nombre='Capacitación'):
    """Crea `total` capacitaciones con facultad, participante, evidencia y gasto.

    Con con_relaciones=True cada capacitación tiene todo lo que leen las plantillas y el
    serializador, para que un N+1 se note en el número de consultas.
    """
    anio = anio or timezone.localdate().year  # la Consola PIF muestra por defecto el año actual
    creadas = []
    for i in range(total):
        n = next(_secuencia)
        inicio = date(anio, 1, 1) + timedelta(days=i % 360)
        cap = Capacitacion.objects.create(
            codigo=f'T-{anio}-{n:05d}', nombre=f'{nombre} {n:05d}',
            tipo_modalidad=catalogos['modalidad'], area_formacion=catalogos['area'],
            proyecto=catalogos['proyecto'], proveedor=catalogos['proveedor'],
            horas_duracion=8, estado=estado, fecha_inicio=inicio, fecha_fin=inicio,
        )
        if con_relaciones:
            cap.facultades.add(catalogos['facultad'])
            Participacion.objects.create(capacitacion=cap, persona=crear_persona(catalogos))
            Evidencia.objects.create(capacitacion=cap, tipo_evidencia='Otro',
                                     nombre_original='acta.pdf', archivo=f'evidencias/acta-{n}.pdf')
            GastoCapacitacion.objects.create(capacitacion=cap, rubro='Materiales y Didácticos',
                                             monto_planificado=Decimal('10'),
                                             monto_ejecutado=Decimal('10'), estado='Ejecutado')
        creadas.append(cap)
    return creadas
