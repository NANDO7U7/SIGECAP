"""Tarea 8b: presupuesto de proyecto como monto (hallazgo M y decisiones D12/D13).

Sin puede_ver_montos el presupuesto no se consulta (SQL capturado) ni se envía; modificarlo
exige puede_editar_montos además del permiso del catálogo.
"""
import json
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group, Permission, User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.capacitaciones.models import Capacitacion
from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad

PRESUPUESTO = Decimal('7777.77')
CIFRAS = ('7,777.77', '7777.77', '7777,77', '7.777,77')

# El Coordinador no edita capacitaciones desde la 8d: se añade para probar a quien edita sin ver montos.
EDITAR = ('capacitaciones.change_capacitacion',)


def usuario(nombre, *grupos, staff=False, permisos=()):
    user = User.objects.create_user(nombre, is_staff=staff)
    for grupo in grupos:
        user.groups.add(Group.objects.get(name=grupo))
    for permiso in permisos:
        app, codename = permiso.split('.')
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
    return User.objects.get(pk=user.pk)  # sin caché de permisos


class PresupuestoProyectoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.proyecto = Proyecto.objects.create(codigo='PRY-8B', nombre='Proyecto 8b', presupuesto_asignado=PRESUPUESTO)
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.proveedor = Proveedor.objects.create(nombre='No especificado')
        cls.cap = Capacitacion.objects.create(
            codigo='CAP-8B-1', nombre='Curso 8b', area_formacion=cls.area, tipo_modalidad=cls.modalidad,
            proyecto=cls.proyecto, proveedor=cls.proveedor, horas_duracion=8,
            fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))
        cls.coord = usuario('m_coord', 'Coordinador de capacitación', permisos=EDITAR)
        cls.coord_staff = usuario('m_coord_staff', 'Coordinador de capacitación', staff=True, permisos=EDITAR)
        cls.staff_catalogo = usuario('m_staff_cat', staff=True, permisos=(
            'catalogos.view_proyecto', 'catalogos.add_proyecto', 'catalogos.change_proyecto'))
        cls.financiero = usuario('m_fin', 'Coordinador de capacitación', 'Consulta financiera', staff=True,
                                 permisos=EDITAR)
        cls.admin = usuario('m_admin', 'Administrador', staff=True)
        cls.superusuario = User.objects.create_superuser('m_super')

    def capturar(self, user, url):
        self.client.force_login(user)
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        sql = '\n'.join(q['sql'] for q in ctx.captured_queries)
        if response['Content-Type'].startswith('text/html'):
            return response.content.decode(), sql
        # Excel: las cifras viajarían como números en las celdas; basta con el SQL y las celdas.
        import io, openpyxl
        libro = openpyxl.load_workbook(io.BytesIO(response.content), read_only=True)
        celdas = ' '.join(str(v) for hoja in libro for fila in hoja.iter_rows(values_only=True) for v in fila)
        return celdas, sql

    def urls_con_proyecto(self):
        return [
            reverse('core:panel_administracion') + '?tab=catalogos&subtab=proyectos',
            reverse('catalogos:administracion'),
            reverse('capacitaciones:sistema_gestion'),
            reverse('capacitaciones:detalle', args=[self.cap.pk]),
            reverse('capacitaciones:editar', args=[self.cap.pk]),
            reverse('capacitaciones:crear'),
            reverse('capacitaciones:duplicar', args=[self.cap.pk]),
            reverse('capacitaciones:exportar_excel_pif') + '?anio=todos',
            reverse('admin:catalogos_proyecto_changelist'),
            reverse('admin:catalogos_proyecto_change', args=[self.proyecto.pk]),
            reverse('admin:catalogos_proyecto_add'),
        ]

    def test_sin_permiso_de_montos_el_presupuesto_no_se_consulta_ni_se_envia(self):
        for user in (self.coord_staff, self.staff_catalogo):
            for url in self.urls_con_proyecto():
                if url.startswith('/capacitaciones/') and user is self.staff_catalogo:
                    continue  # sin permisos de capacitaciones (403 esperado, cubierto en otras pruebas)
                if 'admin/' in url and 'add' in url and user is self.coord_staff:
                    continue  # el coordinador no puede crear proyectos en Django Admin
                with self.subTest(user=user.username, url=url):
                    contenido, sql = self.capturar(user, url)
                    self.assertNotIn('presupuesto_asignado', sql)
                    for cifra in CIFRAS:
                        self.assertNotIn(cifra, contenido)

    def test_coordinador_sin_staff_tampoco_consulta_el_presupuesto(self):
        for url in self.urls_con_proyecto()[2:8]:
            with self.subTest(url=url):
                _, sql = self.capturar(self.coord, url)
                self.assertNotIn('presupuesto_asignado', sql)

    def test_con_permiso_de_montos_el_presupuesto_se_muestra(self):
        for user in (self.financiero, self.admin, self.superusuario):
            for url in (self.urls_con_proyecto()[0], self.urls_con_proyecto()[8]):
                with self.subTest(user=user.username, url=url):
                    contenido, _ = self.capturar(user, url)
                    self.assertTrue(any(cifra in contenido for cifra in CIFRAS), url)

    def test_consulta_financiera_ve_pero_no_edita_el_presupuesto(self):
        contenido, _ = self.capturar(self.financiero, self.urls_con_proyecto()[0])
        self.assertNotIn('name="presupuesto_asignado"', contenido)
        contenido, _ = self.capturar(self.financiero, reverse('admin:catalogos_proyecto_change', args=[self.proyecto.pk]))
        self.assertNotIn('name="presupuesto_asignado"', contenido)  # de solo lectura
        self.assertTrue(any(cifra in contenido for cifra in CIFRAS))

    def test_modificar_presupuesto_exige_permiso_de_escritura_de_costos(self):
        url = reverse('core:catalogo_crud', args=['proyecto', 'editar'])
        for user in (self.staff_catalogo, self.financiero):
            self.client.force_login(user)
            datos = {'id': self.proyecto.pk, 'codigo': 'PRY-8B', 'nombre': 'Proyecto 8b', 'presupuesto_asignado': '1'}
            if user is self.financiero:
                continue  # no tiene change_proyecto: el catálogo ya lo rechaza
            self.assertEqual(self.client.post(url, datos).status_code, 403)
        crear = reverse('core:catalogo_crud', args=['proyecto', 'crear'])
        self.client.force_login(self.staff_catalogo)
        self.assertEqual(self.client.post(crear, {'codigo': 'PRY-X', 'nombre': 'X', 'presupuesto_asignado': '5'}).status_code, 403)
        self.assertFalse(Proyecto.objects.filter(codigo='PRY-X').exists())
        self.proyecto.refresh_from_db()
        self.assertEqual(self.proyecto.presupuesto_asignado, PRESUPUESTO)

    def test_editar_proyecto_sin_presupuesto_conserva_la_cifra(self):
        self.client.force_login(self.staff_catalogo)
        self.client.post(reverse('core:catalogo_crud', args=['proyecto', 'editar']),
                         {'id': self.proyecto.pk, 'codigo': 'PRY-8B', 'nombre': 'Renombrado', 'activo': 'on'})
        self.proyecto.refresh_from_db()
        self.assertEqual((self.proyecto.nombre, self.proyecto.presupuesto_asignado), ('Renombrado', PRESUPUESTO))
        self.client.post(reverse('core:catalogo_crud', args=['proyecto', 'crear']), {'codigo': 'PRY-Y', 'nombre': 'Y'})
        # D13-B: sin presupuesto es «no registrado» (NULL), no un cero real.
        self.assertIsNone(Proyecto.objects.get(codigo='PRY-Y').presupuesto_asignado)

    def test_admin_django_sin_montos_conserva_el_presupuesto_al_guardar(self):
        self.client.force_login(self.coord_staff)
        url = reverse('admin:catalogos_proyecto_change', args=[self.proyecto.pk])
        # El Coordinador solo tiene view_proyecto: no puede guardar.
        self.assertEqual(self.client.post(url, {'codigo': 'PRY-8B', 'nombre': 'Z'}).status_code, 403)
        delegado = usuario('m_delegado', staff=True, permisos=('catalogos.view_proyecto', 'catalogos.change_proyecto'))
        self.client.force_login(delegado)
        self.client.post(url, {'codigo': 'PRY-8B', 'nombre': 'Cambiado', 'presupuesto_asignado': '1', 'activo': 'on'})
        self.proyecto.refresh_from_db()
        self.assertEqual((self.proyecto.nombre, self.proyecto.presupuesto_asignado), ('Cambiado', PRESUPUESTO))

    def test_presupuesto_invalido_se_rechaza_sin_cambios(self):
        self.client.force_login(self.admin)
        url = reverse('core:catalogo_crud', args=['proyecto', 'editar'])
        for valor in ('abc', '-1', '1.239', 'NaN', 'Infinity', '1e20'):
            with self.subTest(valor=valor):
                self.client.post(url, {'id': self.proyecto.pk, 'codigo': 'PRY-8B', 'nombre': 'P', 'presupuesto_asignado': valor})
                self.proyecto.refresh_from_db()
                self.assertEqual(self.proyecto.presupuesto_asignado, PRESUPUESTO)
        self.client.post(url, {'id': self.proyecto.pk, 'codigo': 'PRY-8B', 'nombre': 'P', 'presupuesto_asignado': '1500.50'})
        self.proyecto.refresh_from_db()
        self.assertEqual(self.proyecto.presupuesto_asignado, Decimal('1500.50'))


class SinPresupuestosFicticiosTests(TestCase):
    def test_sin_proyectos_no_se_inventan_presupuestos(self):
        admin = User.objects.create_superuser('m_ficticio')
        self.client.force_login(admin)
        response = self.client.get(reverse('capacitaciones:sistema_gestion'))
        self.assertEqual(json.loads(response.context['proyectos_json']), {})
        for cifra in ('2500.0', '1500.0'):
            self.assertNotIn(cifra, response.context['proyectos_json'])
