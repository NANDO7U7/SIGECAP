"""Tarea 8b: decisiones complementarias aprobadas por Fernando.

- D4: excepción de importes históricos superiores al límite cuando permanecen intactos.
- D13-A: un evento sin proyecto no se imputa a IGA004 ni a ningún otro proyecto.
- D13-B: el PIF y el Excel crean proyectos sin presupuesto registrado (NULL), no con 2000 ni con cero.
"""
import io
import json
from datetime import date
from decimal import Decimal
from unittest import skipUnless

import openpyxl
from django.contrib.auth.models import Group, Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad
from apps.core.fabricas_pruebas import permitir_editar_capacitaciones
from apps.costos.admin import GastoCapacitacionForm, PresupuestoAnualForm
from apps.costos.models import GastoCapacitacion, PresupuestoAnual

from . import tests_8b_presupuesto as consola
from .entrada_pif import CAMPOS_MONTOS_ENTRADA_PIF
from .models import Capacitacion
from .tests_excel_pif import CONTENT_TYPE_XLSX, fila_registro, libro_registro

HISTORICO = Decimal('1500000.00')
CEROS = {campo: '0' for campo in CAMPOS_MONTOS_ENTRADA_PIF}


def foto_gastos(cap):
    """Estado completo de los gastos, para comprobar que nada cambia."""
    return sorted(GastoCapacitacion.objects.filter(capacitacion=cap).values_list(
        'pk', 'rubro', 'monto_planificado', 'monto_ejecutado', 'estado', 'descripcion'))


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.proveedor = Proveedor.objects.create(nombre='No especificado')
        cls.iga004 = Proyecto.objects.create(codigo='IGA004', nombre='Proyecto real IGA004',
                                             presupuesto_asignado=Decimal('10000.00'))
        cls.otro = Proyecto.objects.create(codigo='PRY-B', nombre='Otro', presupuesto_asignado=Decimal('2000.00'))
        cls.admin = User.objects.create_user('c_admin')
        cls.admin.groups.add(Group.objects.get(name='Administrador'))
        cls.coord = User.objects.create_user('c_coord')
        cls.coord.groups.add(Group.objects.get(name='Coordinador de capacitación'))
        permitir_editar_capacitaciones(cls.coord)

    def setUp(self):
        self.client.raise_request_exception = False

    def nueva_cap(self, nombre='Original', proyecto=None, codigo=None):
        return Capacitacion.objects.create(
            codigo=codigo or f'CAP-C-{Capacitacion.objects.count() + 1:03d}', nombre=nombre,
            area_formacion=self.area, tipo_modalidad=self.modalidad, proveedor=self.proveedor,
            proyecto=proyecto, horas_duracion=8, fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))

    def gasto(self, cap, rubro, monto, planificado=None, estado='Ejecutado', descripcion=None):
        return GastoCapacitacion.objects.create(
            capacitacion=cap, rubro=rubro, monto_planificado=monto if planificado is None else planificado,
            monto_ejecutado=monto, estado=estado, descripcion=descripcion)

    def guardar(self, extra, cap=None, user=None, nombre='Cambiado'):
        self.client.force_login(user or self.admin)
        payload = {'nombre_evento': nombre, **extra}
        if cap is not None:
            payload['id'] = str(cap.pk)
        return self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps(payload),
                                content_type='application/json')

    def importar(self, *filas, user=None):
        self.client.force_login(user or self.admin)
        archivo = SimpleUploadedFile('p.xlsx', libro_registro(list(filas)), content_type=CONTENT_TYPE_XLSX)
        return self.client.post(reverse('capacitaciones:importar_excel_pif'), {'excel_file': archivo})


class ExcepcionHistoricaPifTests(Base):
    """D4: el importe histórico se conserva solo intacto, en el mismo registro y rubro."""

    def setUp(self):
        super().setUp()
        self.cap = self.nueva_cap(proyecto=self.iga004)
        # Planificado distinto del ejecutado: la consola reenvía el ejecutado; el registro no
        # debe reconstruirse (perdería el planificado, el estado y su identidad).
        self.historico = self.gasto(self.cap, 'Inscripción / Honorarios', HISTORICO,
                                    planificado=Decimal('1600000.00'),
                                    descripcion='Contrato 2019')
        self.gasto(self.cap, 'Materiales y Didácticos', Decimal('50.00'))

    def intacto(self, antes, nombre='Original', proyecto=None):
        self.assertEqual(foto_gastos(self.cap), antes)
        self.cap.refresh_from_db()
        self.assertEqual(self.cap.nombre, nombre)
        self.assertEqual(self.cap.proyecto_id, (proyecto or self.iga004).pk)

    def test_1_editar_el_nombre_sin_montos_conserva_el_historico(self):
        antes = foto_gastos(self.cap)
        for user in (self.coord, self.admin):
            with self.subTest(user=user.username):
                self.assertEqual(self.guardar({'codigo_proyecto': 'IGA004'}, self.cap, user, 'Renombrado').status_code, 200)
                self.intacto(antes, 'Renombrado')

    def test_2_reenviar_los_seis_montos_con_el_historico_intacto(self):
        response = self.guardar({**CEROS, 'codigo_proyecto': 'IGA004', 'inv_honorarios': '1500000.00',
                                 'inv_materiales': '75.00'}, self.cap, nombre='Renombrado')
        self.assertEqual(response.status_code, 200, response.content)
        historico = GastoCapacitacion.objects.get(pk=self.historico.pk)  # mismo registro, sin reconstruir
        self.assertEqual((historico.monto_planificado, historico.monto_ejecutado, historico.descripcion),
                         (Decimal('1600000.00'), HISTORICO, 'Contrato 2019'))
        self.assertEqual(self.cap.gastos.filter(rubro='Inscripción / Honorarios').count(), 1)  # sin duplicar
        self.assertEqual(self.cap.gastos.get(rubro='Materiales y Didácticos').monto_ejecutado, Decimal('75.00'))
        self.assertEqual(self.cap.gastos.count(), 2)

    def test_3_modificar_el_historico_a_un_valor_permitido(self):
        response = self.guardar({**CEROS, 'codigo_proyecto': 'IGA004', 'inv_honorarios': '900000.00',
                                 'inv_materiales': '50.00'}, self.cap)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            sorted(self.cap.gastos.values_list('rubro', 'monto_planificado', 'monto_ejecutado')),
            [('Inscripción / Honorarios', Decimal('1600000.00'), Decimal('900000.00')),
             ('Materiales y Didácticos', Decimal('50.00'), Decimal('50.00'))])
        self.historico.refresh_from_db()  # el mismo registro, sin reconstruir
        self.assertEqual(self.historico.monto_ejecutado, Decimal('900000.00'))

    def test_4_a_9_rechazos_conservan_todo(self):
        otra = self.nueva_cap('Otra', proyecto=self.iga004)
        casos = {
            'incrementar': ({'inv_honorarios': '1500000.01'}, self.cap),
            'otro_valor_sobre_el_limite': ({'inv_honorarios': '1200000.00'}, self.cap),
            'trasladar_a_otro_rubro': ({'inv_materiales': '1500000.00'}, self.cap),
            'trasladar_al_costo_publicado': ({'costo_publicado': '1500000.00'}, self.cap),
            'duplicar_en_dos_rubros': ({'inv_honorarios': '1500000.00', 'gastos_transporte': '1500000.00'}, self.cap),
            'copiar_a_otra_capacitacion': ({'inv_honorarios': '1500000.00'}, otra),
            'registro_nuevo': ({'inv_honorarios': '1500000.00'}, None),
        }
        antes, antes_otra = foto_gastos(self.cap), foto_gastos(otra)
        total = Capacitacion.objects.count()
        for nombre, (extra, cap) in casos.items():
            with self.subTest(caso=nombre):
                response = self.guardar({**CEROS, 'codigo_proyecto': 'IGA004', **extra}, cap)
                self.assertEqual(response.status_code, 400, response.content)
                self.intacto(antes)
                self.assertEqual(foto_gastos(otra), antes_otra)
                self.assertEqual(Capacitacion.objects.count(), total)

    def test_asignar_a_otro_proyecto_se_rechaza(self):
        antes = foto_gastos(self.cap)
        for extra in ({'codigo_proyecto': 'PRY-B'}, {'codigo_proyecto': ''},
                      {**CEROS, 'codigo_proyecto': 'PRY-B', 'inv_honorarios': '1500000.00'}):
            for user in (self.admin, self.coord):
                if user is self.coord and 'inv_honorarios' in extra:
                    continue
                with self.subTest(extra=extra, user=user.username):
                    self.assertEqual(self.guardar(extra, self.cap, user).status_code, 400)
                    self.intacto(antes)

    def test_8_sin_autorizacion_financiera_403(self):
        antes = foto_gastos(self.cap)
        financiero = User.objects.create_user('c_fin')
        for grupo in ('Coordinador de capacitación', 'Consulta financiera'):
            financiero.groups.add(Group.objects.get(name=grupo))
        permitir_editar_capacitaciones(financiero)
        for user in (self.coord, financiero):
            with self.subTest(user=user.username):
                response = self.guardar({**CEROS, 'codigo_proyecto': 'IGA004', 'inv_honorarios': '1500000.00'},
                                        self.cap, user)
                self.assertEqual(response.status_code, 403)
                self.intacto(antes)

    def test_rubro_ambiguo_con_varios_gastos_no_admite_la_excepcion(self):
        self.gasto(self.cap, 'Inscripción / Honorarios', Decimal('10.00'))
        antes = foto_gastos(self.cap)
        response = self.guardar({**CEROS, 'codigo_proyecto': 'IGA004', 'inv_honorarios': '1500000.00'}, self.cap)
        self.assertEqual(response.status_code, 400)
        self.intacto(antes)

    @skipUnless(connection.features.has_select_for_update, 'SQLite no emite SELECT ... FOR UPDATE')
    def test_la_comparacion_bloquea_la_capacitacion_y_sus_gastos(self):
        with CaptureQueriesContext(connection) as ctx:
            self.guardar({**CEROS, 'codigo_proyecto': 'IGA004', 'inv_honorarios': '1500000.00'}, self.cap)
        bloqueos = [q['sql'] for q in ctx.captured_queries if 'FOR UPDATE' in q['sql']]
        self.assertTrue(any('gastos' in sql for sql in bloqueos), bloqueos)


class ExcepcionHistoricaAdminTests(Base):
    def test_gasto_historico_no_cambia_de_capacitacion_ni_de_rubro(self):
        cap, otra = self.nueva_cap(), self.nueva_cap('Otra')
        gasto = self.gasto(cap, 'Otro', HISTORICO, estado='Planificado')
        datos = {'capacitacion': cap.pk, 'rubro': 'Otro', 'estado': 'Planificado',
                 'descripcion': 'Costo Publicado Institucional',
                 'monto_planificado': '1500000.00', 'monto_ejecutado': '1500000.00'}
        self.assertTrue(GastoCapacitacionForm(data={**datos, 'estado': 'Ejecutado'}, instance=gasto).is_valid())
        for cambio in ({'capacitacion': otra.pk}, {'rubro': 'Materiales y Didácticos'}):
            with self.subTest(cambio=cambio):
                self.assertFalse(GastoCapacitacionForm(data={**datos, **cambio}, instance=gasto).is_valid())
        # Bajar el importe al límite sí permite moverlo: ya no es un histórico sobre el límite.
        self.assertTrue(GastoCapacitacionForm(
            data={**datos, 'capacitacion': otra.pk, 'monto_planificado': '1000000.00',
                  'monto_ejecutado': '1000000.00'}, instance=gasto).is_valid())

    def test_presupuesto_anual_historico_no_cambia_de_proyecto_ni_de_anio(self):
        anual = PresupuestoAnual.objects.create(anio=2024, monto_total_asignado=HISTORICO, proyecto=self.iga004)
        datos = {'anio': 2024, 'proyecto': self.iga004.pk, 'monto_total_asignado': '1500000.00'}
        self.assertTrue(PresupuestoAnualForm(data={**datos, 'observaciones': 'Nota'}, instance=anual).is_valid())
        for cambio in ({'proyecto': self.otro.pk}, {'proyecto': ''}, {'anio': 2025}):
            with self.subTest(cambio=cambio):
                self.assertFalse(PresupuestoAnualForm(data={**datos, **cambio}, instance=anual).is_valid())


class SinProyectoTests(Base):
    """D13-A: la ausencia de proyecto es explícita y no se imputa a IGA004."""

    def test_serializacion_sin_codigo_de_respaldo(self):
        sin, con = self.nueva_cap('Sin proyecto'), self.nueva_cap('Con IGA004', proyecto=self.iga004)
        self.client.force_login(self.admin)
        response = self.client.get(reverse('capacitaciones:sistema_gestion'), {'anio': 'todos'})
        caps = {c['nombre_evento']: c['codigo_proyecto'] for c in json.loads(response.context['capacitaciones_json'])}
        self.assertEqual(caps, {sin.nombre: '', con.nombre: 'IGA004'})

    def test_pif_sin_codigo_no_asigna_proyecto(self):
        for extra in ({}, {'codigo_proyecto': ''}, {'codigo_proyecto': '   '}):
            with self.subTest(extra=extra):
                response = self.guardar(extra, nombre='Nuevo sin proyecto')
                self.assertEqual(response.status_code, 200, response.content)
                cap = Capacitacion.objects.get(pk=response.json()['data']['id'])
                self.assertIsNone(cap.proyecto_id)
                self.assertEqual(response.json()['data']['codigo_proyecto'], '')
                # Editarla sin código conserva la ausencia de proyecto.
                self.assertEqual(self.guardar(extra, cap, nombre='Editado').status_code, 200)
                cap.refresh_from_db()
                self.assertIsNone(cap.proyecto_id)

    def test_pif_con_iga004_real_lo_asigna(self):
        response = self.guardar({'codigo_proyecto': 'iga004'}, nombre='Con IGA004')
        self.assertEqual(Capacitacion.objects.get(pk=response.json()['data']['id']).proyecto, self.iga004)

    def test_excel_sin_codigo_no_asigna_proyecto(self):
        response = self.importar(fila_registro('Sin proyecto', col13='', col16=700),
                                 fila_registro('Con IGA004', col13='IGA004', col16=1500))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(Capacitacion.objects.get(nombre='Sin proyecto').proyecto_id)
        self.assertEqual(Capacitacion.objects.get(nombre='Con IGA004').proyecto, self.iga004)

    def test_exportacion_deja_vacio_el_codigo(self):
        self.nueva_cap('Sin proyecto')
        self.client.force_login(self.admin)
        libro = openpyxl.load_workbook(io.BytesIO(self.client.get(
            reverse('capacitaciones:exportar_excel_pif'), {'anio': 'todos'}).content))
        self.assertIn(libro['Registro'].cell(row=2, column=14).value, (None, ''))

    def consola(self, user=None):
        self.client.force_login(user or self.admin)
        response = self.client.get(reverse('capacitaciones:sistema_gestion'), {'anio': 'todos'})
        caps = json.loads(response.context['capacitaciones_json'])
        proyectos = json.loads(response.context['proyectos_json'])
        return response.content.decode(), caps, proyectos

    def render(self, user=None, puede_ver=True):
        html, caps, proyectos = self.consola(user)
        salida = consola.PresupuestoConsolaTests.ejecutar_render(self, html, caps, proyectos, puede_ver)
        return salida, consola.PresupuestoConsolaTests.tarjetas(salida['presupuestoProyectosContainer'])

    def test_ejemplo_de_regresion_iga004(self):
        """IGA004 10000; evento IGA004 1500; evento sin proyecto 700 (datos del encargo)."""
        self.gasto(self.nueva_cap('Con IGA004', proyecto=self.iga004), 'Inscripción / Honorarios', Decimal('1500.00'))
        self.gasto(self.nueva_cap('Sin proyecto'), 'Inscripción / Honorarios', Decimal('700.00'))
        salida, tarjetas = self.render()
        iga = tarjetas['IGA004']
        self.assertIn('Monto aprobado: $10,000.00', iga)
        self.assertIn('Invertido: $1,500.00 (15%)', iga)
        self.assertIn('Disponible: $8,500.00', iga)
        sin = tarjetas['Sin proyecto asignado']
        self.assertIn('Invertido: $700.00<', sin)
        self.assertIn('Monto aprobado: no registrado', sin)
        self.assertNotIn('Disponible', sin)
        self.assertIn('$2,200.00', salida['rubrosFinancierosGrid'])  # total general de ambos eventos
        self.assertIn('$2,200.00', salida['presupuestoAreasContainer'])

    def test_proyecto_con_codigo_sin_codigo_no_absorbe_eventos_sin_proyecto(self):
        falso = Proyecto.objects.create(codigo='SIN-CODIGO', nombre='Proyecto real', presupuesto_asignado=Decimal('100'))
        self.gasto(self.nueva_cap('Real', proyecto=falso), 'Inscripción / Honorarios', Decimal('10.00'))
        self.gasto(self.nueva_cap('Sin proyecto'), 'Inscripción / Honorarios', Decimal('700.00'))
        _, tarjetas = self.render()
        self.assertIn('Invertido: $10.00 (10%)', tarjetas['SIN-CODIGO'])
        self.assertIn('Disponible: $90.00', tarjetas['SIN-CODIGO'])
        self.assertIn('Invertido: $700.00<', tarjetas['Sin proyecto asignado'])

    def test_iga004_inactivo_y_evento_sin_proyecto(self):
        Proyecto.objects.filter(pk=self.iga004.pk).update(activo=False)
        self.gasto(self.nueva_cap('Con IGA004', proyecto=self.iga004), 'Inscripción / Honorarios', Decimal('1500.00'))
        self.gasto(self.nueva_cap('Sin proyecto'), 'Inscripción / Honorarios', Decimal('700.00'))
        _, tarjetas = self.render()
        self.assertIn('(inactivo)', tarjetas['IGA004'])
        self.assertIn('Disponible: $8,500.00', tarjetas['IGA004'])
        self.assertIn('Invertido: $700.00<', tarjetas['Sin proyecto asignado'])

    def test_sin_autorizacion_financiera_no_hay_montos(self):
        self.gasto(self.nueva_cap('Sin proyecto'), 'Inscripción / Honorarios', Decimal('700.00'))
        html, caps, proyectos = self.consola(self.coord)
        self.assertEqual(proyectos, {})
        self.assertNotIn('total_invertido', caps[0])
        salida = consola.PresupuestoConsolaTests.ejecutar_render(self, html, caps, proyectos, False)
        self.assertEqual(set(salida.values()), {''})


class SinPresupuestoFicticioTests(Base):
    """D13-B: un código desconocido crea el proyecto con presupuesto no registrado (NULL)."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.staff = User.objects.create_user('c_staff', is_staff=True)
        cls.staff.groups.add(Group.objects.get(name='Administrador'))
        # Puede crear proyectos, pero no ver ni editar montos.
        cls.catalogo = User.objects.create_user('c_catalogo', is_staff=True)
        cls.catalogo.groups.add(Group.objects.get(name='Coordinador de capacitación'))
        cls.catalogo.user_permissions.add(Permission.objects.get(codename='add_proyecto'))

    def foto_proyectos(self):
        return list(Proyecto.objects.order_by('codigo').values_list('pk', 'codigo', 'nombre', 'presupuesto_asignado',
                                                                    'activo'))

    def selects_con_presupuesto(self, accion):
        with CaptureQueriesContext(connection) as ctx:
            response = accion()
        return response, [q['sql'] for q in ctx.captured_queries
                          if q['sql'].startswith('SELECT') and 'presupuesto_asignado' in q['sql']]

    def test_pif_crea_el_proyecto_sin_presupuesto(self):
        antes = self.foto_proyectos()
        for n, user in enumerate((self.staff, self.catalogo)):
            with self.subTest(user=user.username):
                codigo = f'NUEVO-{n}'
                response, selects = self.selects_con_presupuesto(
                    lambda: self.guardar({'codigo_proyecto': codigo.lower()}, user=user, nombre=codigo))
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(selects, [])  # el presupuesto no se consulta al resolver el proyecto
                proyecto = Proyecto.objects.get(codigo=codigo)
                self.assertIsNone(proyecto.presupuesto_asignado)
                self.assertEqual(proyecto.nombre, f'Proyecto {codigo}')
                self.assertEqual(Capacitacion.objects.get(nombre=codigo).proyecto, proyecto)
                # Volver a usarlo no lo duplica.
                self.assertEqual(self.guardar({'codigo_proyecto': codigo}, user=self.coord).status_code, 200)
                self.assertEqual(Proyecto.objects.filter(codigo=codigo).count(), 1)
        self.assertEqual([p for p in self.foto_proyectos() if not p[1].startswith('NUEVO')], antes)

    def test_pif_con_montos_no_asigna_presupuesto(self):
        response = self.guardar({**CEROS, 'codigo_proyecto': 'NUEVO-M', 'inv_honorarios': '300'}, user=self.staff)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(Proyecto.objects.get(codigo='NUEVO-M').presupuesto_asignado)

    def test_sin_permiso_de_catalogo_403_sin_cambios(self):
        antes, cap = self.foto_proyectos(), self.nueva_cap(proyecto=self.iga004)
        # c_admin tiene add_proyecto pero no es staff; c_coord no tiene add_proyecto.
        for user in (self.admin, self.coord):
            for destino in (None, cap):
                with self.subTest(user=user.username, edicion=destino is not None):
                    response = self.guardar({'codigo_proyecto': 'NUEVO-X'}, destino, user)
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(self.foto_proyectos(), antes)
                    self.assertEqual(Capacitacion.objects.count(), 1)
                    cap.refresh_from_db()
                    self.assertEqual((cap.nombre, cap.proyecto), ('Original', self.iga004))
        response = self.importar(fila_registro('Valida', col13='IGA004'), fila_registro('Otra', col13='NUEVO-X'))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.foto_proyectos(), antes)
        self.assertEqual(Capacitacion.objects.count(), 1)

    def test_excel_crea_el_proyecto_sin_presupuesto(self):
        antes = self.foto_proyectos()
        response = self.importar(fila_registro('A', col13='NUEVO-E', col16=10), fila_registro('B', col13='NUEVO-E'),
                                 user=self.staff)
        self.assertEqual(response.status_code, 200, response.content)
        proyecto = Proyecto.objects.get(codigo='NUEVO-E')
        self.assertIsNone(proyecto.presupuesto_asignado)
        self.assertEqual(proyecto.capacitaciones.count(), 2)
        self.assertEqual([p for p in self.foto_proyectos() if p[1] != 'NUEVO-E'], antes)

    def test_error_posterior_revierte_el_proyecto_nuevo(self):
        antes = self.foto_proyectos()
        malas = {'monto': fila_registro('Mala', col16='1000000.01'), 'codigo': fila_registro('Mala', col13='X' * 51)}
        for nombre, mala in malas.items():
            with self.subTest(excel=nombre):
                response = self.importar(fila_registro('A', col13='NUEVO-R'), mala, user=self.staff)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(self.foto_proyectos(), antes)
                self.assertFalse(Capacitacion.objects.exists())
        # PIF: cambiar de proyecto con un histórico sobre el límite se rechaza tras resolverlo.
        cap = self.nueva_cap(proyecto=self.iga004)
        self.gasto(cap, 'Otro', HISTORICO)
        self.assertEqual(self.guardar({'codigo_proyecto': 'NUEVO-R'}, cap, self.staff).status_code, 400)
        self.assertEqual(self.foto_proyectos(), antes)

    def test_consola_distingue_no_registrado_de_cero_real(self):
        Proyecto.objects.create(codigo='PRY-CERO', nombre='Cero', presupuesto_asignado=Decimal('0.00'))
        self.assertEqual(self.guardar({**CEROS, 'codigo_proyecto': 'NUEVO-C', 'inv_honorarios': '300'},
                                      user=self.staff).status_code, 200)
        self.client.force_login(self.staff)
        response = self.client.get(reverse('capacitaciones:sistema_gestion'), {'anio': 'todos'})
        proyectos = json.loads(response.context['proyectos_json'])
        self.assertIsNone(proyectos['NUEVO-C']['aprobado'])
        self.assertEqual(proyectos['PRY-CERO']['aprobado'], 0.0)
        salida = consola.PresupuestoConsolaTests.ejecutar_render(
            self, response.content.decode(), json.loads(response.context['capacitaciones_json']), proyectos, True)
        tarjetas = consola.PresupuestoConsolaTests.tarjetas(salida['presupuestoProyectosContainer'])
        nuevo = tarjetas['NUEVO-C']
        self.assertIn('Monto aprobado: no registrado', nuevo)
        self.assertIn('Invertido: $300.00<', nuevo)
        for ausente in ('Disponible', '%', 'NaN', 'null', '$0.00'):
            self.assertNotIn(ausente, nuevo)
        self.assertIn('Monto aprobado: $0.00', tarjetas['PRY-CERO'])
        self.assertIn('Disponible: $0.00', tarjetas['PRY-CERO'])

    def test_proyectos_existentes_se_conservan(self):
        # PRY-B tiene 2000 desde su alta: un importe legítimo que no se toca.
        antes, cap = self.foto_proyectos(), self.nueva_cap(proyecto=self.otro)
        self.assertEqual(self.guardar({'codigo_proyecto': 'PRY-B'}, cap).status_code, 200)
        self.assertEqual(self.importar(fila_registro('Excel', col13='PRY-B')).status_code, 200)
        self.assertEqual(self.foto_proyectos(), antes)
