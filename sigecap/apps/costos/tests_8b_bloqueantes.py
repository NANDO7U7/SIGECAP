"""Tarea 8b: regresiones de los hallazgos bloqueantes H1, H2 y H3 de la auditoría de 20257fc.

H1: guardar en la Consola PIF no pierde gastos que el usuario no cambió.
H2: revertir core/0006 solo retira los permisos que esa migración añadió.
H3: Django Admin no consulta el presupuesto del proyecto sin permiso de montos.
"""
import importlib
import json
import os
import shutil
import subprocess
from datetime import date
from decimal import Decimal

from django.apps import apps as global_apps
from django.contrib.auth.models import Group, Permission, User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.capacitaciones.entrada_pif import CAMPOS_MONTOS_ENTRADA_PIF
from apps.capacitaciones.models import Capacitacion
from apps.capacitaciones.tests_8b_presupuesto import extraer_funcion
from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad

from .models import GastoCapacitacion, PresupuestoAnual

migracion_0006 = importlib.import_module('apps.core.migrations.0006_coordinador_eliminar_evidencia_alta_matricula')

HONORARIOS = 'Inscripción / Honorarios'
MATERIALES = 'Materiales y Didácticos'
COORDINADOR = 'Coordinador de capacitación'


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.proveedor = Proveedor.objects.create(nombre='No especificado')
        cls.proyecto = Proyecto.objects.create(codigo='IGA004', nombre='Proyecto',
                                               presupuesto_asignado=Decimal('7654321.09'))
        cls.admin = User.objects.create_user('b_admin')
        cls.admin.groups.add(Group.objects.get(name='Administrador'))

    def setUp(self):
        self.cap = Capacitacion.objects.create(
            codigo='CAP-8B-B', nombre='Original', area_formacion=self.area, tipo_modalidad=self.modalidad,
            proveedor=self.proveedor, proyecto=self.proyecto, horas_duracion=8,
            fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))


class GastosNoModificadosTests(Base):
    """H1: solo cambia el rubro cuyo importe cambia; lo demás conserva su fila completa."""

    def gasto(self, rubro, planificado, ejecutado, **extra):
        return GastoCapacitacion.objects.create(
            capacitacion=self.cap, rubro=rubro, monto_planificado=Decimal(planificado),
            monto_ejecutado=Decimal(ejecutado), **{'estado': 'Ejecutado', **extra})

    def foto(self):
        return {g['id']: g for g in self.cap.gastos.values()}

    def evento(self):
        """El evento tal como lo recibe la consola."""
        self.client.force_login(self.admin)
        response = self.client.get(reverse('capacitaciones:sistema_gestion'), {'anio': 'todos'})
        return next(c for c in json.loads(response.context['capacitaciones_json']) if c['id'] == str(self.cap.pk))

    def guardar(self, nombre='Renombrado', **cambios):
        """Reenvía los seis montos que muestra la consola, con los cambios indicados."""
        evento = self.evento()
        payload = {'id': evento['id'], 'nombre_evento': nombre, 'codigo_proyecto': evento['codigo_proyecto'],
                   **{campo: evento[campo] for campo in CAMPOS_MONTOS_ENTRADA_PIF}, **cambios}
        return self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps(payload),
                                content_type='application/json')

    def assertGuardadoSinTocarGastos(self, antes):
        response = self.guardar()
        self.assertEqual(response.status_code, 200, response.content)
        self.cap.refresh_from_db()
        self.assertEqual(self.cap.nombre, 'Renombrado')
        self.assertEqual(self.foto(), antes)

    def test_renombrar_conserva_dos_gastos_del_mismo_rubro(self):
        self.gasto(HONORARIOS, '1500000.00', '31.00', descripcion='Contrato A', numero_comprobante='F-1')
        self.gasto(HONORARIOS, '1700000.00', '45.00', descripcion='Contrato B', estado='Comprometido')
        self.assertGuardadoSinTocarGastos(self.foto())

    def test_renombrar_conserva_rubros_repetidos_sobre_el_limite(self):
        self.gasto(HONORARIOS, '1500000.00', '1500000.00')
        self.gasto(HONORARIOS, '1200000.00', '1200000.00')
        self.assertGuardadoSinTocarGastos(self.foto())

    def test_renombrar_conserva_el_planificado_historico_con_ejecutado_bajo(self):
        self.gasto(HONORARIOS, '1500000.00', '900000.00', descripcion='Contrato 2019')
        self.assertGuardadoSinTocarGastos(self.foto())

    def test_renombrar_conserva_un_gasto_planificado_sin_ejecutar(self):
        self.gasto(MATERIALES, '300.00', '0.00', estado='Comprometido')
        self.assertGuardadoSinTocarGastos(self.foto())

    def test_renombrar_conserva_rubros_que_la_consola_no_muestra(self):
        self.gasto('Certificación', '80.00', '75.00')
        self.gasto('Alquiler de Espacio / Plataforma', '60.00', '60.00')
        self.assertGuardadoSinTocarGastos(self.foto())

    def test_renombrar_conserva_varios_gastos_en_otro(self):
        self.gasto('Otro', '100.00', '90.00', descripcion='Costo Publicado Institucional')
        self.gasto('Otro', '20.00', '20.00', descripcion='Imprevisto')
        self.assertGuardadoSinTocarGastos(self.foto())

    def test_cambiar_un_rubro_no_toca_los_demas(self):
        fijo = self.gasto(HONORARIOS, '1500000.00', '31.00')
        self.gasto(HONORARIOS, '10.00', '10.00')
        oculto = self.gasto('Certificación', '80.00', '75.00')
        material = self.gasto(MATERIALES, '50.00', '50.00', descripcion='Libros', numero_comprobante='F-9')
        antes = self.foto()
        response = self.guardar(inv_materiales='62.50')
        self.assertEqual(response.status_code, 200, response.content)
        despues = self.foto()
        self.assertEqual(set(despues), set(antes))
        for gasto in (fijo, oculto):
            self.assertEqual(despues[gasto.pk], antes[gasto.pk])
        # Misma fila: cambian los importes (eran iguales), no el comprobante ni la descripción.
        self.assertEqual(despues[material.pk], {**antes[material.pk], 'monto_planificado': Decimal('62.50'),
                                                'monto_ejecutado': Decimal('62.50')})

    def test_cambiar_el_ejecutado_conserva_un_planificado_distinto(self):
        gasto = self.gasto(HONORARIOS, '1500000.00', '900000.00')
        self.assertEqual(self.guardar(inv_honorarios='950000.00').status_code, 200)
        gasto.refresh_from_db()
        self.assertEqual((gasto.monto_planificado, gasto.monto_ejecutado),
                         (Decimal('1500000.00'), Decimal('950000.00')))

    def test_poner_en_cero_conserva_un_planificado_distinto(self):
        gasto = self.gasto(HONORARIOS, '1500000.00', '900000.00')
        simple = self.gasto(MATERIALES, '50.00', '50.00')
        self.assertEqual(self.guardar(inv_honorarios=0, inv_materiales=0).status_code, 200)
        gasto.refresh_from_db()
        self.assertEqual((gasto.monto_planificado, gasto.monto_ejecutado), (Decimal('1500000.00'), Decimal('0.00')))
        self.assertFalse(GastoCapacitacion.objects.filter(pk=simple.pk).exists())  # cero = sin rubro

    def test_ejecutar_un_gasto_planificado_actualiza_su_fila(self):
        gasto = self.gasto(MATERIALES, '300.00', '0.00', estado='Planificado')
        self.assertEqual(self.guardar(inv_materiales='280.00').status_code, 200)
        gasto.refresh_from_db()
        self.assertEqual((gasto.monto_planificado, gasto.monto_ejecutado, gasto.estado),
                         (Decimal('300.00'), Decimal('280.00'), 'Ejecutado'))

    def test_cambiar_un_rubro_con_varios_gastos_se_rechaza_sin_cambios(self):
        self.gasto(HONORARIOS, '40.00', '40.00')
        self.gasto(HONORARIOS, '10.00', '10.00')
        antes = self.foto()
        for valor in ('60.00', 0, '40.00'):
            with self.subTest(valor=valor):
                response = self.guardar(inv_honorarios=valor)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn('varios gastos', response.json()['message'])
                self.cap.refresh_from_db()
                self.assertEqual(self.cap.nombre, 'Original')
                self.assertEqual(self.foto(), antes)

    def test_la_consola_suma_los_rubros_repetidos_y_los_que_no_muestra(self):
        self.gasto(HONORARIOS, '40.00', '40.10')
        self.gasto(HONORARIOS, '10.00', '10.20')
        self.gasto('Certificación', '80.00', '75.00')
        evento = self.evento()
        self.assertEqual(evento['inv_honorarios'], 50.3)
        self.assertEqual(evento['total_invertido'], 125.3)

    def test_la_consola_solo_envia_montos_si_cambian(self):
        self.evento()
        html = self.client.get(reverse('capacitaciones:sistema_gestion')).content.decode()
        if shutil.which('node') is None:
            if os.environ.get('SIGECAP_EXIGIR_NODE') == '1':
                self.fail('SIGECAP_EXIGIR_NODE=1 y Node.js no está disponible.')
            self.skipTest('Node.js no está disponible.')
        funciones = '\n'.join(extraer_funcion(html, nombre) for nombre in ('leerMontosFormulario', 'montosParaEnviar'))
        programa = """
            const campos = {};
            const document = { getElementById: id => (campos[id] ||= { value: "0" }) };
            FUNCIONES
            const iniciales = leerMontosFormulario();
            const salida = { alta: montosParaEnviar(null), igual: montosParaEnviar(iniciales) };
            document.getElementById("fInvMat").value = "0.00";
            salida.mismoValor = montosParaEnviar(iniciales);
            document.getElementById("fInvMat").value = "12.50";
            salida.cambiado = montosParaEnviar(iniciales);
            process.stdout.write(JSON.stringify(salida));
        """.replace('FUNCIONES', funciones)
        resultado = subprocess.run(['node', '-'], input=programa, capture_output=True, text=True,
                                   encoding='utf-8', timeout=60)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        salida = json.loads(resultado.stdout)
        ceros = dict.fromkeys(CAMPOS_MONTOS_ENTRADA_PIF, 0)
        self.assertEqual(salida, {'alta': ceros, 'igual': {}, 'mismoValor': {},
                                  'cambiado': {**ceros, 'inv_materiales': 12.5}})


class ReversionPermisosCoordinadorTests(TestCase):
    """H2: las cuatro combinaciones de permisos previos del Coordinador."""

    def permisos(self, grupo):
        return {f'{p.content_type.app_label}.{p.codename}' for p in grupo.permissions.select_related('content_type')}

    def permiso(self, nombre):
        app_label, codename = nombre.split('.', 1)
        return Permission.objects.get(content_type__app_label=app_label, codename=codename)

    def test_revertir_devuelve_el_estado_previo(self):
        evidencia, matricula = migracion_0006.PERMISOS_AGREGADOS
        grupo = Group.objects.get(name=COORDINADOR)
        migracion_0006.quitar_permisos(global_apps, None)  # estado de 0005
        base = self.permisos(grupo)
        self.assertFalse({evidencia, matricula} & base)
        for previos in (set(), {evidencia}, {matricula}, {evidencia, matricula}):
            with self.subTest(previos=previos):
                for nombre in (evidencia, matricula):
                    grupo.permissions.remove(self.permiso(nombre))
                grupo.permissions.add(*(self.permiso(nombre) for nombre in previos))
                for _ in range(2):  # aplicar, revertir y repetir el ciclo
                    migracion_0006.agregar_permisos(global_apps, None)
                    migracion_0006.agregar_permisos(global_apps, None)  # idempotente
                    self.assertEqual(self.permisos(grupo), base | {evidencia, matricula})
                    migracion_0006.quitar_permisos(global_apps, None)
                    self.assertEqual(self.permisos(grupo), base | previos)

    def test_sin_registro_de_procedencia_no_se_retira_nada(self):
        # Bases que aplicaron la primera versión de 0006: no consta qué añadió.
        grupo = Group.objects.get(name=COORDINADOR)
        antes = self.permisos(grupo)
        global_apps.get_model('core', 'PermisoAgregadoMigracion').objects.all().delete()
        with self.assertLogs('apps.core.migraciones', 'WARNING'):
            migracion_0006.quitar_permisos(global_apps, None)
        self.assertEqual(self.permisos(grupo), antes)


class AdminSinPresupuestoTests(Base):
    """H3: ni el formulario, ni el detalle de solo lectura, ni los listados leen el presupuesto."""

    COLUMNA = 'presupuesto_asignado'

    def usuario(self, nombre, *permisos):
        user = User.objects.create_user(nombre, is_staff=True)
        for permiso in permisos:
            app_label, codename = permiso.split('.', 1)
            user.user_permissions.add(Permission.objects.get(content_type__app_label=app_label, codename=codename))
        return user

    def abrir(self, user, url, datos=None):
        self.client.force_login(user)
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.post(url, datos) if datos is not None else self.client.get(url)
        return response, [q['sql'] for q in ctx.captured_queries if self.COLUMNA in q['sql']]

    def rutas(self):
        anual = PresupuestoAnual.objects.create(anio=2026, monto_total_asignado=100, proyecto=self.proyecto)
        return [
            reverse('admin:capacitaciones_capacitacion_changelist'),
            reverse('admin:capacitaciones_capacitacion_add'),
            reverse('admin:capacitaciones_capacitacion_change', args=[self.cap.pk]),
            reverse('admin:costos_presupuestoanual_changelist'),
            reverse('admin:costos_presupuestoanual_add'),
            reverse('admin:costos_presupuestoanual_change', args=[anual.pk]),
        ]

    def test_sin_permiso_de_montos_no_se_consulta(self):
        editor = self.usuario(
            'b_editor', *(f'capacitaciones.{a}_capacitacion' for a in ('view', 'add', 'change')),
            *(f'costos.{a}_presupuestoanual' for a in ('view', 'add', 'change')), 'catalogos.view_proyecto')
        for url in self.rutas():
            with self.subTest(url=url):
                response, consultas = self.abrir(editor, url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(consultas, [])
                if 'changelist' not in url:
                    self.assertNotContains(response, '7654321')

    def test_detalle_de_solo_lectura_no_lo_consulta(self):
        lector = self.usuario('b_lector', 'capacitaciones.view_capacitacion', 'costos.view_presupuestoanual')
        for url in self.rutas():
            if url.endswith('/add/'):
                continue
            with self.subTest(url=url):
                response, consultas = self.abrir(lector, url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'IGA004' if 'presupuestoanual' in url or 'change/' in url else 'CAP-8B-B')
                self.assertEqual(consultas, [])

    def test_guardar_valida_el_proyecto_sin_consultarlo(self):
        editor = self.usuario('b_guardar', *(f'costos.{a}_presupuestoanual' for a in ('view', 'add', 'change')))
        response, consultas = self.abrir(editor, reverse('admin:costos_presupuestoanual_add'), {
            'anio': 2027, 'monto_total_asignado': '50.00', 'proyecto': str(self.proyecto.pk), 'observaciones': ''})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PresupuestoAnual.objects.get(anio=2027).proyecto_id, self.proyecto.pk)
        self.assertEqual(consultas, [])

    def test_con_permiso_de_montos_el_selector_sigue_completo(self):
        financiero = self.usuario('b_financiero', 'capacitaciones.view_capacitacion',
                                  'capacitaciones.change_capacitacion', 'costos.view_gastocapacitacion')
        response, _ = self.abrir(financiero, reverse('admin:capacitaciones_capacitacion_change', args=[self.cap.pk]))
        self.assertContains(response, 'IGA004 - Proyecto')

    def test_filtro_por_proyecto_sigue_funcionando(self):
        otro = Proyecto.objects.create(codigo='PRY-Z', nombre='Otro')
        self.rutas()
        PresupuestoAnual.objects.create(anio=2030, monto_total_asignado=1, proyecto=otro)
        lector = self.usuario('b_filtro', 'costos.view_presupuestoanual')
        response, consultas = self.abrir(
            lector, reverse('admin:costos_presupuestoanual_changelist') + f'?proyecto__id__exact={otro.pk}')
        self.assertEqual([p.anio for p in response.context['cl'].result_list], [2030])
        self.assertContains(response, 'PRY-Z - Otro')
        self.assertEqual(consultas, [])
