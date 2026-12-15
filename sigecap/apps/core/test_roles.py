"""Grupos de roles (migración core/0005) y acceso por rol a las vistas de consulta."""
import re
import importlib
from datetime import date
from html import unescape

from django.apps import apps as global_apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from apps.capacitaciones.models import Capacitacion
from apps.catalogos.models import AreaFormacion, TipoModalidad
from apps.core.models import PermisoAgregadoMigracion

roles = importlib.import_module('apps.core.migrations.0005_grupos_roles')
# Tarea 8b (D6 y D8): 0006 añade dos permisos al Coordinador sobre la lista de 0005.
roles_8b = importlib.import_module('apps.core.migrations.0006_coordinador_eliminar_evidencia_alta_matricula')
# Tarea 8d: 0008 retira tres permisos al Coordinador.
roles_8d = importlib.import_module('apps.core.migrations.0008_coordinador_sin_editar_capacitaciones')
RETIRADOS_8D = {f'capacitaciones.{codename}' for codename in roles_8d.PERMISOS_RETIRADOS}
# 0009 elimina el rol Registro de asistencia.
roles_0009 = importlib.import_module('apps.core.migrations.0009_eliminar_rol_registro_asistencia')

ADMIN = 'Administrador'
COORDINADOR = 'Coordinador de capacitación'
REGISTRO = 'Registro de asistencia'
CONSULTA = 'Consulta'
FINANCIERA = 'Consulta financiera'
# Roles que quedan después de 0009.
ROLES_ACTUALES = {nombre: permisos for nombre, permisos in roles.ROLES.items() if nombre != REGISTRO}


def permisos_de(nombre_grupo):
    return {
        f'{p.content_type.app_label}.{p.codename}'
        for p in Group.objects.get(name=nombre_grupo).permissions.select_related('content_type')
    }


class MigracionGruposTests(TestCase):
    """La migración ya se aplicó al crear la base de pruebas; aquí se verifica su resultado."""

    def test_quedan_cuatro_grupos_sin_registro_de_asistencia(self):
        self.assertEqual(set(Group.objects.values_list('name', flat=True)) & set(roles.ROLES), set(ROLES_ACTUALES))
        self.assertFalse(Group.objects.filter(name=REGISTRO).exists())

    def test_permisos_de_cada_rol(self):
        for nombre, esperados in ROLES_ACTUALES.items():
            if esperados is not None:
                if nombre == COORDINADOR:
                    esperados = {*esperados, *roles_8b.PERMISOS_AGREGADOS} - RETIRADOS_8D
                with self.subTest(rol=nombre):
                    self.assertEqual(permisos_de(nombre), set(esperados))

    def test_ajustes_aprobados_de_la_matriz(self):
        coordinador = permisos_de(COORDINADOR)
        self.assertIn('capacitaciones.aprobar_horas', coordinador)
        self.assertNotIn('capacitaciones.delete_capacitacion', coordinador)
        # Solo Administrador y Consulta financiera ven montos.
        for nombre in (COORDINADOR, CONSULTA):
            with self.subTest(rol=nombre):
                self.assertFalse({p for p in permisos_de(nombre) if p.startswith('costos.')})
        self.assertEqual(permisos_de(FINANCIERA), {'costos.view_gastocapacitacion', 'costos.view_presupuestoanual'})

    def test_administrador_tiene_todo_lo_de_las_apps_y_la_bitacora(self):
        admin = permisos_de(ADMIN)
        esperados = {
            f'{p.content_type.app_label}.{p.codename}'
            for p in Permission.objects.filter(content_type__app_label__in=roles.APPS_ADMINISTRADOR)
        }
        self.assertEqual(admin, esperados | {'core.view_auditlog'})
        self.assertIn('capacitaciones.delete_capacitacion', admin)

    def test_es_idempotente_y_normaliza_grupos_alterados(self):
        consulta = Group.objects.get(name=CONSULTA)
        consulta.permissions.add(Permission.objects.get(codename='delete_capacitacion'))
        roles.crear_grupos(global_apps, None)
        roles.crear_grupos(global_apps, None)
        self.assertEqual(Group.objects.filter(name__in=roles.ROLES).count(), len(roles.ROLES))
        self.assertEqual(permisos_de(CONSULTA), set(roles.CONSULTA))

    def test_es_reversible_sin_tocar_otros_grupos(self):
        Group.objects.create(name='Grupo ajeno')
        roles.eliminar_grupos(global_apps, None)
        self.assertFalse(Group.objects.filter(name__in=roles.ROLES).exists())
        self.assertTrue(Group.objects.filter(name='Grupo ajeno').exists())
        roles.crear_grupos(global_apps, None)
        self.assertEqual(permisos_de(REGISTRO), set(roles.REGISTRO_ASISTENCIA))


class AccesoPorRolTests(TestCase):
    """Cada vista de consulta, para cada rol: 200 permitido, 403 sin permiso, 302 a login anónimo."""

    # vista -> roles que pueden abrirla
    MATRIZ = {
        'core:dashboard': {ADMIN, COORDINADOR, CONSULTA},
        'capacitaciones:lista': {ADMIN, COORDINADOR, CONSULTA},
        'capacitaciones:lista_clasica': {ADMIN, COORDINADOR, CONSULTA},
        'capacitaciones:calendario': {ADMIN, COORDINADOR, CONSULTA},
        'capacitaciones:detalle': {ADMIN, COORDINADOR, CONSULTA},
    }
    CON_PK = {'capacitaciones:detalle'}

    @classmethod
    def setUpTestData(cls):
        cls.cap = Capacitacion.objects.create(
            codigo='CAP-ROL-1', nombre='Curso roles',
            area_formacion=AreaFormacion.objects.create(codigo='A-ROL', nombre='Área roles'),
            tipo_modalidad=TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual'),
            fecha_inicio=date(2026, 3, 2), fecha_fin=date(2026, 3, 3),
        )
        User = get_user_model()
        cls.usuarios = {}
        for indice, nombre in enumerate(ROLES_ACTUALES):
            usuario = User.objects.create_user(f'rol_{indice}')
            usuario.groups.add(Group.objects.get(name=nombre))
            cls.usuarios[nombre] = usuario
        cls.usuarios['Sin grupo'] = User.objects.create_user('sin_grupo')

    def url(self, nombre):
        return reverse(nombre, args=[self.cap.pk] if nombre in self.CON_PK else [])

    def test_matriz_de_acceso(self):
        for vista, permitidos in self.MATRIZ.items():
            for rol, usuario in self.usuarios.items():
                with self.subTest(vista=vista, rol=rol):
                    self.client.force_login(usuario)
                    esperado = 200 if rol in permitidos else 403
                    self.assertEqual(self.client.get(self.url(vista)).status_code, esperado)

    def test_anonimo_redirige_a_login(self):
        for vista in self.MATRIZ:
            with self.subTest(vista=vista):
                url = self.url(vista)
                self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}",
                                     fetch_redirect_response=False)

    def test_un_grupo_financiero_suelto_no_abre_las_vistas_de_capacitacion(self):
        self.client.force_login(self.usuarios[FINANCIERA])
        self.assertEqual(self.client.get(reverse('costos:dashboard')).status_code, 200)
        self.assertEqual(self.client.get(reverse('core:dashboard')).status_code, 403)

    def test_roles_combinables(self):
        usuario = self.usuarios[CONSULTA]
        usuario.groups.add(Group.objects.get(name=FINANCIERA))
        self.client.force_login(usuario)
        self.assertEqual(self.client.get(reverse('costos:dashboard')).status_code, 200)
        self.assertEqual(self.client.get(reverse('core:dashboard')).status_code, 200)


class MenuPorPermisosTests(TestCase):
    """base.html solo muestra enlaces que la vista destino permitiría abrir."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        # Los permisos del rol Registro de asistencia, ya eliminado: ve capacitaciones y nada más.
        cls.registro = User.objects.create_user('menu_registro')
        cls.registro.user_permissions.set(roles._permisos(Permission, roles.REGISTRO_ASISTENCIA))
        cls.admin = User.objects.create_user('menu_admin', is_staff=True)
        cls.admin.groups.add(Group.objects.get(name=ADMIN))

    PAGINAS = ('core:inicio', 'core:mas', 'core:dashboard')

    def enlaces(self, usuario):
        """Enlaces del menú, del inicio por tareas y de «Más»."""
        self.client.force_login(usuario)
        html = ''.join(self.client.get(reverse(pagina)).content.decode() for pagina in self.PAGINAS)
        return {unescape(enlace) for enlace in re.findall(r'href="(/[^"#]*)"', html)}

    def test_registro_ve_solo_lo_suyo(self):
        enlaces = self.enlaces(self.registro)
        self.assertIn(reverse('capacitaciones:calendario'), enlaces)
        for oculto in ('personas:lista', 'personas:portal_docente', 'personas:matriz_docente',
                       'costos:dashboard', 'catalogos:administracion', 'core:panel_administracion',
                       'capacitaciones:crear'):
            with self.subTest(enlace=oculto):
                self.assertNotIn(reverse(oculto), enlaces)

    def test_administrador_con_staff_ve_todo(self):
        enlaces = self.enlaces(self.admin)
        for visible in ('personas:lista', 'personas:matriz_docente', 'costos:dashboard',
                        'catalogos:administracion', 'core:panel_administracion', 'capacitaciones:crear'):
            with self.subTest(enlace=visible):
                self.assertIn(reverse(visible), enlaces)

    def test_ningun_enlace_lleva_a_una_pagina_prohibida(self):
        User = get_user_model()
        usuarios = [User.objects.create_user('menu_sin_grupo'), User.objects.create_superuser('menu_super'), self.admin]
        for indice, rol in enumerate(ROLES_ACTUALES):
            usuario = User.objects.create_user(f'menu_{indice}')
            usuario.groups.add(Group.objects.get(name=rol))
            usuarios.append(usuario)
        for usuario in usuarios:
            for enlace in self.enlaces(usuario) if usuario.has_perm('capacitaciones.view_capacitacion') else ():
                if not enlace.startswith('/static/'):
                    with self.subTest(usuario=usuario.username, enlace=enlace):
                        self.assertEqual(self.client.get(enlace).status_code, 200)


class MigracionPermisosCoordinador8bTests(TestCase):
    """core/0006: añade delete_evidencia y add_matriculamatrizdocente al Coordinador (D6, D8)."""

    def test_reversion_y_reaplicacion_solo_tocan_los_dos_permisos(self):
        roles_8d.devolver_permisos(global_apps, None)  # estado de 0007
        ajeno = Group.objects.create(name='Grupo ajeno 8b')
        ajeno.permissions.add(Permission.objects.get(codename='delete_evidencia'))
        antes = {nombre: permisos_de(nombre) for nombre in ROLES_ACTUALES}
        roles_8b.quitar_permisos(global_apps, None)
        self.assertEqual(permisos_de(COORDINADOR), set(roles.COORDINADOR))
        for nombre in set(ROLES_ACTUALES) - {COORDINADOR}:
            self.assertEqual(permisos_de(nombre), antes[nombre])
        self.assertEqual(permisos_de('Grupo ajeno 8b'), {'capacitaciones.delete_evidencia'})
        roles_8b.agregar_permisos(global_apps, None)
        roles_8b.agregar_permisos(global_apps, None)  # idempotente, sin duplicados
        self.assertEqual({nombre: permisos_de(nombre) for nombre in ROLES_ACTUALES}, antes)
        self.assertEqual(Group.objects.get(name=COORDINADOR).permissions.filter(codename='delete_evidencia').count(), 1)

    def test_sin_grupo_no_lo_crea(self):
        Group.objects.filter(name=COORDINADOR).delete()
        roles_8b.agregar_permisos(global_apps, None)
        roles_8b.quitar_permisos(global_apps, None)
        self.assertFalse(Group.objects.filter(name=COORDINADOR).exists())


class MigracionEliminarRegistroAsistenciaTests(TestCase):
    """core/0009: borra el rol Registro de asistencia; la vuelta atrás lo recrea con sus usuarios."""

    def test_eliminar_y_revertir_conserva_a_quien_lo_tenia(self):
        User = get_user_model()
        roles_0009.recrear_rol(global_apps, None)  # estado de 0008
        grupo = Group.objects.get(name=REGISTRO)
        con_rol = User.objects.create_user('tenia_registro')
        con_rol.groups.add(grupo, Group.objects.get(name=CONSULTA))
        sin_rol = User.objects.create_user('sin_registro')
        sin_rol.groups.add(Group.objects.get(name=CONSULTA))

        roles_0009.eliminar_rol(global_apps, None)
        self.assertFalse(Group.objects.filter(name=REGISTRO).exists())
        self.assertEqual(set(con_rol.groups.values_list('name', flat=True)), {CONSULTA})
        self.assertEqual(set(ROLES_ACTUALES) - set(Group.objects.values_list('name', flat=True)), set())
        roles_0009.eliminar_rol(global_apps, None)  # sin el grupo no hace nada

        roles_0009.recrear_rol(global_apps, None)
        self.assertEqual(permisos_de(REGISTRO), set(roles.REGISTRO_ASISTENCIA))
        self.assertEqual(list(Group.objects.get(name=REGISTRO).user_set.all()), [con_rol])
        self.assertFalse(sin_rol.groups.filter(name=REGISTRO).exists())

    def test_revertir_conserva_los_permisos_ajustados_a_mano(self):
        """Auditoría PR #9–#14, hallazgo 7: la vuelta atrás devolvía la lista de fábrica de 0005."""
        roles_0009.recrear_rol(global_apps, None)  # estado de 0008
        grupo = Group.objects.get(name=REGISTRO)
        quitado = grupo.permissions.first()
        agregado = Permission.objects.get(codename='view_persona')
        grupo.permissions.remove(quitado)
        grupo.permissions.add(agregado)
        ajustados = permisos_de(REGISTRO)
        self.assertNotEqual(ajustados, set(roles.REGISTRO_ASISTENCIA))

        roles_0009.eliminar_rol(global_apps, None)
        roles_0009.recrear_rol(global_apps, None)
        self.assertEqual(permisos_de(REGISTRO), ajustados)
        self.assertFalse(PermisoAgregadoMigracion.objects.filter(migracion=roles_0009.PERMISOS).exists())

    def test_un_grupo_sin_permisos_vuelve_sin_permisos(self):
        roles_0009.recrear_rol(global_apps, None)
        Group.objects.get(name=REGISTRO).permissions.clear()
        roles_0009.eliminar_rol(global_apps, None)
        roles_0009.recrear_rol(global_apps, None)
        self.assertEqual(permisos_de(REGISTRO), set())

    def test_sin_permisos_guardados_usa_la_lista_de_0005(self):
        """Bases que aplicaron 0009 antes de que guardara los permisos."""
        roles_0009.recrear_rol(global_apps, None)
        roles_0009.eliminar_rol(global_apps, None)
        PermisoAgregadoMigracion.objects.filter(migracion=roles_0009.PERMISOS).delete()
        roles_0009.recrear_rol(global_apps, None)
        self.assertEqual(permisos_de(REGISTRO), set(roles.REGISTRO_ASISTENCIA))
