"""Tarea 8b, D13-B: presupuesto de proyecto no registrado (NULL) frente a cero real (0.00)."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group, Permission, User
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from .admin import ProyectoForm
from .models import Proyecto


class MigracionPresupuestoNoRegistradoTests(TransactionTestCase):
    """catalogos/0002: ningún importe histórico cambia al aplicar, revertir ni reaplicar."""

    ANTES = [('catalogos', '0001_initial')]
    DESPUES = [('catalogos', '0002_proyecto_presupuesto_no_registrado')]
    # Ceros, 2000 y un importe superior al límite D4: se conservan sin clasificarlos.
    HISTORICOS = {'H-CERO': Decimal('0.00'), 'H-2000': Decimal('2000.00'), 'H-CENT': Decimal('7777.77'),
                  'H-MAX': Decimal('999999999999.99')}

    def migrar(self, destino):
        executor = MigrationExecutor(connection)
        executor.migrate(destino)
        return executor.loader.project_state(destino).apps.get_model('catalogos', 'Proyecto')

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    @staticmethod
    def foto(modelo):
        return {fila['codigo']: fila for fila in modelo.objects.values()}

    @staticmethod
    def modelo_aplicado(app_label, nombre):
        """Modelo con el esquema de las migraciones aplicadas en este momento.

        Revertir catalogos también revierte las migraciones de capacitaciones que dependen de ella:
        el modelo actual podría tener columnas que la tabla aún no tiene.
        """
        loader = MigrationExecutor(connection).loader
        return loader.project_state(list(loader.applied_migrations)).apps.get_model(app_label, nombre)

    def test_aplicar_revertir_y_reaplicar(self):
        from apps.core.fabricas_pruebas import crear_catalogos
        catalogos = crear_catalogos()

        previo = self.migrar(self.ANTES)
        for n, (codigo, importe) in enumerate(self.HISTORICOS.items()):
            previo.objects.create(codigo=codigo, nombre=f'Histórico {n}', presupuesto_asignado=importe,
                                  fuente_financiamiento='Fondo' if n else None, activo=bool(n))

        def vincular(codigo, proyecto_id):
            Capacitacion = self.modelo_aplicado('capacitaciones', 'Capacitacion')
            return Capacitacion.objects.create(
                codigo=codigo, nombre=codigo, area_formacion_id=catalogos['area'].pk,
                tipo_modalidad_id=catalogos['modalidad'].pk, proyecto_id=proyecto_id, horas_duracion=8,
                fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))

        cap = vincular('CAP-MIG-1', previo.objects.get(codigo='H-2000').pk)
        historicos = self.foto(previo)

        nuevo = self.migrar(self.DESPUES)
        self.assertEqual(self.foto(nuevo), historicos)  # todas las columnas, también los ceros
        # Con una capacitación vinculada: la reversión actualiza y altera la tabla en una transacción.
        vincular('CAP-MIG-2', nuevo.objects.create(codigo='N-NULO', nombre='Sin presupuesto').pk)
        self.assertIsNone(nuevo.objects.get(codigo='N-NULO').presupuesto_asignado)

        with self.assertLogs('apps.catalogos.migraciones', 'WARNING') as registro:
            revertido = self.migrar(self.ANTES)
        self.assertIn('1 proyecto(s): N-NULO', registro.output[0])
        fotos = self.foto(revertido)
        self.assertEqual(fotos.pop('N-NULO')['presupuesto_asignado'], Decimal('0.00'))
        self.assertEqual(fotos, historicos)

        reaplicado = self.foto(self.migrar(self.DESPUES))
        self.assertEqual(reaplicado.pop('N-NULO')['presupuesto_asignado'], Decimal('0.00'))  # no se adivina
        self.assertEqual(reaplicado, historicos)
        cap.refresh_from_db()
        self.assertEqual(cap.proyecto.codigo, 'H-2000')

    def test_revertir_sin_nulos_no_escribe_ni_registra(self):
        Proyecto.objects.create(codigo='P', nombre='P', presupuesto_asignado=Decimal('10.00'))
        with self.assertNoLogs('apps.catalogos.migraciones', 'WARNING'):
            revertido = self.migrar(self.ANTES)
        self.assertEqual(revertido.objects.get(codigo='P').presupuesto_asignado, Decimal('10.00'))


class PresupuestoNoRegistradoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.nulo = Proyecto.objects.create(codigo='PRY-NULO', nombre='Nulo')
        cls.cero = Proyecto.objects.create(codigo='PRY-CERO', nombre='Cero', presupuesto_asignado=Decimal('0.00'))
        cls.real = Proyecto.objects.create(codigo='PRY-REAL', nombre='Real', presupuesto_asignado=Decimal('4321.00'))
        cls.admin = User.objects.create_user('n_admin', is_staff=True)
        cls.admin.groups.add(Group.objects.get(name='Administrador'))
        cls.catalogo = User.objects.create_user('n_catalogo', is_staff=True)
        cls.catalogo.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='catalogos', codename__in=('view_proyecto', 'add_proyecto', 'change_proyecto')))

    def crud(self, accion, user, **datos):
        self.client.force_login(user)
        return self.client.post(reverse('core:catalogo_crud', args=['proyecto', accion]), {'activo': 'on', **datos})

    def presupuesto(self, codigo):
        return Proyecto.objects.get(codigo=codigo).presupuesto_asignado

    def test_alta_desde_el_panel(self):
        casos = (('A', self.admin, {}, None), ('B', self.admin, {'presupuesto_asignado': ''}, None),
                 ('C', self.admin, {'presupuesto_asignado': '0'}, Decimal('0.00')),
                 ('D', self.admin, {'presupuesto_asignado': '1500.50'}, Decimal('1500.50')),
                 ('E', self.catalogo, {}, None))
        for codigo, user, datos, esperado in casos:
            with self.subTest(codigo=codigo, user=user.username):
                self.crud('crear', user, codigo=codigo, nombre=codigo, **datos)
                self.assertEqual(self.presupuesto(codigo), esperado)
        self.assertEqual(self.crud('crear', self.catalogo, codigo='F', nombre='F',
                                   presupuesto_asignado='0').status_code, 403)
        self.assertFalse(Proyecto.objects.filter(codigo='F').exists())

    def test_edicion_desde_el_panel(self):
        def editar(proyecto, user, **datos):
            self.crud('editar', user, id=proyecto.pk, codigo=proyecto.codigo, nombre='Editado', **datos)
            return self.presupuesto(proyecto.codigo)

        self.assertIsNone(editar(self.nulo, self.admin, presupuesto_asignado=''))  # lo que reenvía el formulario
        self.assertEqual(editar(self.cero, self.admin, presupuesto_asignado='0.00'), Decimal('0.00'))
        self.assertEqual(editar(self.real, self.admin), Decimal('4321.00'))  # sin el campo se conserva
        # Sin permiso de montos, ni vacío ni ausente lo cambian.
        self.assertEqual(editar(self.real, self.catalogo), Decimal('4321.00'))
        self.assertEqual(editar(self.real, self.catalogo, presupuesto_asignado=''), Decimal('4321.00'))
        # Con permiso, vaciar el campo lo deja sin registrar y se puede volver a registrar.
        self.assertIsNone(editar(self.real, self.admin, presupuesto_asignado=''))
        self.assertEqual(editar(self.real, self.admin, presupuesto_asignado='10'), Decimal('10.00'))

    def test_edicion_sin_permiso_de_montos_no_lee_ni_escribe_el_presupuesto(self):
        with CaptureQueriesContext(connection) as ctx:
            self.crud('editar', self.catalogo, id=self.real.pk, codigo='PRY-REAL', nombre='Editado')
        self.assertFalse([q['sql'] for q in ctx.captured_queries if 'presupuesto_asignado' in q['sql']])
        self.assertEqual(Proyecto.objects.get(pk=self.real.pk).nombre, 'Editado')

    def test_el_panel_y_django_admin_muestran_no_registrado(self):
        self.client.force_login(self.admin)
        panel = self.client.get(reverse('core:panel_administracion') + '?tab=catalogos&subtab=proyectos')
        self.assertContains(panel, 'No registrado', count=1)
        self.assertContains(panel, '$0.00')
        self.assertNotContains(panel, "'None'")
        lista = self.client.get(reverse('admin:catalogos_proyecto_changelist'))
        self.assertContains(lista, 'No registrado', count=1)
        self.client.force_login(self.catalogo)
        for url in (reverse('core:panel_administracion') + '?tab=catalogos&subtab=proyectos',
                    reverse('admin:catalogos_proyecto_changelist')):
            self.assertNotContains(self.client.get(url), 'No registrado')

    def test_formulario_de_django_admin(self):
        for valor, esperado in (('', None), ('0', Decimal('0.00')), ('25.10', Decimal('25.10'))):
            with self.subTest(valor=valor):
                form = ProyectoForm(data={'codigo': 'X', 'nombre': 'X', 'presupuesto_asignado': valor})
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.cleaned_data['presupuesto_asignado'], esperado)

    def test_alta_en_django_admin_sin_permiso_de_montos(self):
        self.client.force_login(self.catalogo)
        self.client.post(reverse('admin:catalogos_proyecto_add'), {'codigo': 'PRY-ADM', 'nombre': 'Z', 'activo': 'on',
                                                                  'presupuesto_asignado': '99'})
        self.assertIsNone(self.presupuesto('PRY-ADM'))
