"""Tarea 8b: regresiones de los hallazgos importantes de la auditoría de 70432d5.

Totales de la consola, el modal y el Excel; rubro «Otro»; estado de los gastos; y lecturas o
filtros del presupuesto del proyecto sin permiso de montos.
"""
import json
import os
import shutil
import subprocess
from datetime import date
from decimal import Decimal
from io import BytesIO

from django.contrib.auth.models import Permission, User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from openpyxl import load_workbook

from apps.capacitaciones.entrada_pif import CAMPOS_MONTOS_ENTRADA_PIF
from apps.capacitaciones.models import Capacitacion
from apps.capacitaciones.tests_8b_presupuesto import extraer_funcion
from apps.capacitaciones.views import RUBROS_PIF
from apps.catalogos.models import AreaFormacion, Proyecto, TipoModalidad

from .models import PresupuestoAnual
from .tests_8b_bloqueantes import HONORARIOS, MATERIALES, Base, BaseGastos

CERTIFICACION = 'Certificación'
COLUMNA_TOTAL_EXCEL = 22


class BaseConsola(BaseGastos):
    def guardar(self, **cambios):
        """Edición con datos vigentes, tal como la envía la consola."""
        evento = self.evento()
        originales = {campo: evento[campo] for campo in CAMPOS_MONTOS_ENTRADA_PIF}
        payload = {'id': evento['id'], 'nombre_evento': 'Renombrado', 'codigo_proyecto': 'IGA004',
                   **originales, **cambios, 'montos_originales': originales}
        return self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps(payload),
                                content_type='application/json')

    def importes(self, gasto):
        gasto.refresh_from_db()
        return gasto.monto_planificado, gasto.monto_ejecutado, gasto.estado


class TotalesCoherentesTests(BaseConsola):
    def total_modal(self, evento):
        """Abre el modal real de edición con el JSON de la consola y devuelve su total."""
        if shutil.which('node') is None:
            if os.environ.get('SIGECAP_EXIGIR_NODE') == '1':
                self.fail('SIGECAP_EXIGIR_NODE=1 y Node.js no está disponible.')
            self.skipTest('Node.js no está disponible.')
        html = self.client.get(reverse('capacitaciones:sistema_gestion')).content.decode()
        funciones = '\n'.join(extraer_funcion(html, nombre) for nombre in (
            'leerMontosFormulario', 'recalcTotalModal', 'openCapacitacionModal'))
        programa = """
            const campos = {};
            const document = { getElementById: id => (campos[id] ||= {
              value: "0", options: [], classList: { add() {}, remove() {} }, querySelector: () => null, add() {}, reset() {},
            }) };
            class Option { constructor() { this.dataset = {}; } }
            const canEdit = () => true, canCreate = () => true, addAsistenteRow = () => {};
            const formatUsd = n => Number(n).toFixed(2);
            const capacitaciones = [EVENTO];
            let montosIniciales = null, ejecutadoSinCampo = 0;
            FUNCIONES
            openCapacitacionModal(capacitaciones[0].id);
            const edicion = campos.fTotalCalculado.textContent;
            for (const id of ["fCostoPub", "fInvHon", "fInvMat", "fViatAlim", "fGastTrans", "fGastAloj"]) campos[id].value = "0";
            openCapacitacionModal();
            process.stdout.write(JSON.stringify([edicion, campos.fTotalCalculado.textContent]));
        """.replace('EVENTO', json.dumps(evento)).replace('FUNCIONES', funciones)
        resultado = subprocess.run(['node', '-'], input=programa, capture_output=True, text=True,
                                   encoding='utf-8', timeout=60)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        edicion, alta = json.loads(resultado.stdout)
        self.assertEqual(alta, '0.00')  # un alta no arrastra los gastos del evento anterior
        return Decimal(edicion)

    def total_excel(self):
        response = self.client.get(reverse('capacitaciones:exportar_excel_pif'))
        self.assertEqual(response.status_code, 200)
        contenido = b''.join(response.streaming_content) if response.streaming else response.content
        for hoja in load_workbook(BytesIO(contenido), data_only=True):
            for fila in hoja.iter_rows(min_row=2, values_only=True):
                if 'Original' in fila:
                    return Decimal(str(fila[COLUMNA_TOTAL_EXCEL - 1]))
        self.fail('El Excel no contiene el evento.')

    def test_consola_modal_y_excel_muestran_el_mismo_total(self):
        casos = (
            ([(HONORARIOS, 100, 100), (MATERIALES, 50, 50), (CERTIFICACION, 80, 75)], 225),
            ([(HONORARIOS, '40.10', '40.10'), (HONORARIOS, '10.20', '10.20')], '50.30'),
            ([('Otro', 500, 500)], 500),                        # solo costo publicado
            ([('Otro', 500, 500), (HONORARIOS, 100, 100)], 100),  # el costo publicado no se suma
            ([('Otro', 100, 150), (HONORARIOS, 100, 100)], 250),  # «Otro» con un ejecutado propio
            ([('Otro', 100, 100), ('Otro', 0, 20)], 20),
            ([('Otro', 0, 7)], 7),
            ([('Otro', 300, 0)], 300),
            ([], 0),
        )
        for gastos, total in casos:
            with self.subTest(gastos=gastos):
                self.cap.gastos.all().delete()
                for gasto in gastos:
                    self.gasto(*gasto)
                evento = self.evento()
                total = Decimal(total)
                self.assertEqual(Decimal(str(evento['total_invertido'])), total)
                self.assertEqual(self.total_modal(evento), total)
                self.assertEqual(self.total_excel(), total)

    def test_sin_permiso_no_llega_el_ejecutado_sin_campo(self):
        self.gasto(CERTIFICACION, 80, 75)
        self.assertEqual(self.evento()['ejecutado_sin_campo'], 75)
        lector = User.objects.create_user('i_lector')
        lector.user_permissions.add(Permission.objects.get(codename='view_capacitacion'))
        self.client.force_login(lector)
        response = self.client.get(reverse('capacitaciones:sistema_gestion'), {'anio': 'todos'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('CAP-8B-B', response.context['capacitaciones_json'])
        self.assertNotIn('ejecutado_sin_campo', response.context['capacitaciones_json'])


class DashboardConReglaPifTests(BaseConsola):
    """El Dashboard suma lo mismo que la Consola PIF, incluidos los gastos cancelados."""

    def dashboard(self):
        self.client.force_login(self.admin)
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(reverse('core:dashboard'))
        self.assertEqual(response.status_code, 200)
        return response, len([q for q in ctx.captured_queries if 'gastos_capacitaciones' in q['sql']])

    def test_el_dashboard_coincide_con_la_suma_de_la_consola(self):
        otra = Capacitacion.objects.create(
            codigo='CAP-8B-C', nombre='Segunda', area_formacion=self.area, tipo_modalidad=self.modalidad,
            proveedor=self.proveedor, proyecto=self.proyecto, horas_duracion=8,
            fecha_inicio=date(2025, 3, 1), fecha_fin=date(2025, 3, 1))
        self.assertEqual(self.dashboard()[0].context['presupuesto_ejecutado'], 0)
        self.gasto('Otro', 100, 100)                          # costo publicado: no se suma
        self.gasto(HONORARIOS, 20, 20)
        self.gasto('Otro', 0, 30, estado='Comprometido')
        self.gasto('Otro', 0, 50, estado='Cancelado')
        self.gasto(CERTIFICACION, 80, '7.25', estado='Cancelado')
        for planificado in (300, 40):                          # sin nada ejecutado: costo publicado
            otra.gastos.create(rubro='Otro', monto_planificado=planificado, monto_ejecutado=planificado)
        response, consultas = self.dashboard()
        self.assertEqual(response.context['presupuesto_ejecutado'], Decimal('447.25'))
        self.assertContains(response, '$447.25')
        self.assertEqual(consultas, 1)
        self.client.force_login(self.admin)
        consola = self.client.get(reverse('capacitaciones:sistema_gestion'), {'anio': 'todos'})
        totales = [Decimal(str(c['total_invertido'])) for c in json.loads(consola.context['capacitaciones_json'])]
        self.assertEqual(sorted(totales), [Decimal('107.25'), Decimal('340')])
        self.assertEqual(sum(totales), response.context['presupuesto_ejecutado'])


class RubroOtroTests(BaseConsola):
    def test_guardar_cero_dos_veces_conserva_el_ejecutado(self):
        for estado in ('Planificado', 'Ejecutado'):
            with self.subTest(estado=estado):
                self.cap.gastos.all().delete()
                gasto = self.gasto('Otro', 100, 150, estado=estado)
                self.assertEqual(self.evento()['costo_publicado'], 100)
                for _ in range(2):
                    self.assertEqual(self.guardar(costo_publicado=0).status_code, 200)
                    self.assertEqual(self.importes(gasto), (Decimal('0.00'), Decimal('150.00'), estado))
                    evento = self.evento()
                    self.assertEqual((evento['costo_publicado'], evento['total_invertido']), (0, 150))

    def test_un_gasto_con_planificado_no_oculta_el_ejecutado_de_otro(self):
        self.gasto('Otro', 100, 100)
        self.gasto('Otro', 0, 20)
        self.gasto(HONORARIOS, 50, 50)
        evento = self.evento()
        self.assertEqual((evento['costo_publicado'], evento['total_invertido']), (100, 70))

    def test_publicar_un_costo_conserva_el_ejecutado_existente(self):
        gasto = self.gasto('Otro', 0, 20)
        for valor in (300, 20, 0):  # 20: igual que el gasto real
            with self.subTest(valor=valor):
                self.assertEqual(self.guardar(costo_publicado=valor).status_code, 200)
                self.assertEqual(self.importes(gasto), (Decimal('0.00'), Decimal('20.00'), 'Ejecutado'))
                evento = self.evento()
                self.assertEqual((evento['costo_publicado'], evento['total_invertido']), (valor, 20))
        self.assertEqual(self.cap.gastos.count(), 1)

    def test_igualar_el_costo_publicado_al_ejecutado_no_pierde_el_gasto_real(self):
        for estado in ('Planificado', 'Comprometido', 'Ejecutado'):
            with self.subTest(estado=estado):
                self.cap.gastos.all().delete()
                self.gasto(HONORARIOS, 20, 20)
                gasto = self.gasto('Otro', 100, 150, estado=estado, descripcion='Imprenta', numero_comprobante='F-7')
                for valor in (150, 180, 150, 0, 0):
                    self.assertEqual(self.guardar(costo_publicado=valor).status_code, 200)
                    self.assertEqual(self.importes(gasto), (Decimal('0.00'), Decimal('150.00'), estado))
                    self.assertEqual((gasto.descripcion, gasto.numero_comprobante), ('Imprenta', 'F-7'))
                    evento = self.evento()
                    self.assertEqual((evento['costo_publicado'], evento['total_invertido']), (valor, 170))
                self.assertEqual(self.cap.gastos.filter(rubro='Otro').count(), 1)

    def test_un_gasto_real_con_importes_iguales_no_se_cambia_desde_la_consola(self):
        for extra in ({'estado': 'Ejecutado'}, {'estado': 'Comprometido'},
                      {'estado': 'Planificado', 'numero_comprobante': 'F-8'}):
            with self.subTest(extra=extra):
                self.cap.gastos.all().delete()
                self.gasto('Otro', 150, 150, **extra)
                antes = self.foto()
                for valor in (0, 200):
                    response = self.guardar(costo_publicado=valor, inv_honorarios=20)
                    self.assertEqual(response.status_code, 400, response.content)
                    self.assertIn('administración de gastos', response.json()['message'])
                    self.assertEqual(self.foto(), antes)
                self.assertEqual(self.guardar(inv_honorarios=20).status_code, 200)  # lo demás sí se edita

    def test_costo_publicado_creado_en_la_consola_se_edita_y_se_quita(self):
        self.assertEqual(self.guardar(costo_publicado=300).status_code, 200)
        self.assertEqual(self.guardar(costo_publicado=350).status_code, 200)
        gasto = self.cap.gastos.get()
        self.assertEqual(self.importes(gasto), (Decimal('350.00'), Decimal('350.00'), 'Planificado'))
        self.assertEqual(self.guardar(costo_publicado=0).status_code, 200)
        self.assertFalse(self.cap.gastos.exists())


class OtroRealConImportesIgualesTests(TotalesCoherentesTests):
    """Un «Otro» real cuenta en el total aunque su planificado y su ejecutado coincidan."""

    test_consola_modal_y_excel_muestran_el_mismo_total = None
    test_sin_permiso_no_llega_el_ejecutado_sin_campo = None

    def test_suma_en_la_consola_el_modal_el_excel_y_el_dashboard(self):
        institucional = 'Costo publicado institucional'
        casos = (
            ({'estado': 'Planificado', 'numero_comprobante': 'F-1'}, 170),
            ({'estado': 'Planificado', 'descripcion': 'Imprenta'}, 170),
            ({'estado': 'Planificado', 'descripcion': institucional, 'numero_comprobante': 'F-1'}, 170),
            ({'estado': 'Ejecutado'}, 170), ({'estado': 'Comprometido'}, 170), ({'estado': 'Cancelado'}, 170),
            # Costo publicado: como lo guardan la consola, el Excel y los datos de ejemplo.
            ({'estado': 'Planificado'}, 20), ({'estado': 'Planificado', 'descripcion': institucional}, 20),
            ({'estado': 'Ejecutado', 'descripcion': institucional}, 20),
        )
        for extra, total in casos:
            with self.subTest(extra=extra):
                self.cap.gastos.all().delete()
                self.gasto(HONORARIOS, 20, 20)
                self.gasto('Otro', 150, 150, **extra)
                evento = self.evento()
                self.assertEqual((evento['costo_publicado'], evento['total_invertido']), (150, total))
                self.assertEqual(self.total_modal(evento), total)
                self.assertEqual(self.total_excel(), total)
                self.assertEqual(self.client.get(reverse('core:dashboard')).context['presupuesto_ejecutado'], total)


class GastosDocumentadosTests(BaseConsola):
    """La consola nunca borra un gasto con comprobante o descripción propia."""

    DOCUMENTOS = ({'numero_comprobante': 'F-1'}, {'descripcion': 'Contrato 12'})

    def assertRechazado(self, **cambios):
        antes = self.foto()
        response = self.guardar(**cambios)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('administración de gastos', response.json()['message'])
        self.assertEqual(self.foto(), antes)
        self.cap.refresh_from_db()
        self.assertEqual(self.cap.nombre, 'Original')

    def test_poner_en_cero_un_gasto_documentado_se_rechaza(self):
        campos = [(rubro, campo) for campo, rubro, _, _ in RUBROS_PIF if rubro != 'Otro']
        for documento in self.DOCUMENTOS:
            for rubro, campo in campos:
                with self.subTest(rubro=rubro, documento=documento):
                    self.cap.gastos.all().delete()
                    self.gasto(rubro, 200, 200, **documento)
                    self.assertRechazado(**{campo: 0})

    def test_corregir_el_ejecutado_y_ponerlo_en_cero_no_borra_el_gasto(self):
        for documento in self.DOCUMENTOS:
            with self.subTest(documento=documento):
                self.cap.gastos.all().delete()
                gasto = self.gasto(HONORARIOS, 200, 180, **documento)
                self.assertEqual(self.guardar(inv_honorarios=200).status_code, 200)
                Capacitacion.objects.filter(pk=self.cap.pk).update(nombre='Original')
                self.assertRechazado(inv_honorarios=0)
                self.assertEqual(self.importes(gasto), (Decimal('200.00'), Decimal('200.00'), 'Ejecutado'))

    def test_otro_documentado_no_se_borra_ni_se_altera(self):
        for documento in self.DOCUMENTOS:
            for planificado, ejecutado, valores in ((150, 150, (0, 200)), (150, 0, (0,))):
                for valor in valores:
                    with self.subTest(documento=documento, ejecutado=ejecutado, valor=valor):
                        self.cap.gastos.all().delete()
                        self.gasto('Otro', planificado, ejecutado, estado='Planificado', **documento)
                        self.assertRechazado(costo_publicado=valor)

    def test_sin_documentar_se_quita_el_costo_publicado_pero_no_un_gasto_ejecutado(self):
        for extra in ({}, {'descripcion': ''}, {'descripcion': '  ', 'numero_comprobante': ' '}):
            with self.subTest(extra=extra):
                self.cap.gastos.all().delete()
                self.gasto(HONORARIOS, 200, 200, **extra)
                self.gasto('Otro', 300, 300, estado='Planificado',
                           **{'descripcion': 'Costo publicado institucional', **extra})
                self.assertRechazado(inv_honorarios=0, costo_publicado=0)
                self.assertEqual(self.guardar(costo_publicado=0).status_code, 200)
                self.assertEqual([g.rubro for g in self.cap.gastos.all()], [HONORARIOS])
                Capacitacion.objects.filter(pk=self.cap.pk).update(nombre='Original')

    def test_un_gasto_documentado_se_corrige_y_no_impide_editar_lo_demas(self):
        gasto = self.gasto(HONORARIOS, 200, 200, numero_comprobante='F-1', descripcion='Contrato 12')
        self.assertEqual(self.guardar(inv_honorarios=210, inv_materiales=5).status_code, 200)
        self.assertEqual(self.importes(gasto), (Decimal('200.00'), Decimal('210.00'), 'Ejecutado'))
        self.assertEqual((gasto.numero_comprobante, gasto.descripcion), ('F-1', 'Contrato 12'))


class EstadoDelGastoTests(BaseConsola):
    def test_un_gasto_cancelado_no_se_modifica_desde_la_consola(self):
        for rubro, campo, planificado, ejecutado, valor in (
                (MATERIALES, 'inv_materiales', 300, 0, 280), (MATERIALES, 'inv_materiales', 50, 50, 0),
                ('Otro', 'costo_publicado', 300, 300, 0)):
            with self.subTest(rubro=rubro, valor=valor):
                self.cap.gastos.all().delete()
                self.gasto(rubro, planificado, ejecutado, estado='Cancelado')
                self.gasto(HONORARIOS, 10, 10)
                antes = self.foto()
                response = self.guardar(**{campo: valor, 'inv_honorarios': 20})
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn('cancelado', response.json()['message'])
                self.assertEqual(self.foto(), antes)
                self.cap.refresh_from_db()
                self.assertEqual(self.cap.nombre, 'Original')

    def test_un_gasto_cancelado_no_impide_editar_lo_demas(self):
        cancelado = self.gasto(MATERIALES, 300, 0, estado='Cancelado')
        self.assertEqual(self.guardar(inv_honorarios=20).status_code, 200)
        self.assertEqual(self.importes(cancelado), (Decimal('300.00'), Decimal('0.00'), 'Cancelado'))

    def test_ejecutar_un_planificado_y_volver_a_cero_se_rechaza(self):
        gasto = self.gasto(MATERIALES, 300, 0, estado='Planificado')
        self.assertEqual(self.guardar(inv_materiales=280).status_code, 200)
        self.assertEqual(self.importes(gasto), (Decimal('300.00'), Decimal('280.00'), 'Ejecutado'))
        self.assertEqual(self.guardar(inv_materiales=0).status_code, 400)
        self.assertEqual(self.importes(gasto), (Decimal('300.00'), Decimal('280.00'), 'Ejecutado'))

    def test_corregir_un_importe_no_cambia_el_estado(self):
        gasto = self.gasto(MATERIALES, 300, 280, estado='Comprometido')
        self.assertEqual(self.guardar(inv_materiales=290).status_code, 200)
        self.assertEqual(self.importes(gasto), (Decimal('300.00'), Decimal('290.00'), 'Comprometido'))


class PresupuestoSinPermisoTests(Base):
    def usuario(self, nombre, *permisos):
        user = User.objects.create_user(nombre, is_staff=True)
        for permiso in permisos:
            app_label, codename = permiso.split('.', 1)
            user.user_permissions.add(Permission.objects.get(content_type__app_label=app_label, codename=codename))
        self.client.force_login(user)
        return user

    def test_el_admin_no_filtra_por_presupuesto_sin_permiso(self):
        url = reverse('admin:catalogos_proyecto_changelist')
        self.usuario('i_catalogo', 'catalogos.view_proyecto')
        for filtro in ('presupuesto_asignado=7654321.09', 'presupuesto_asignado__gte=1',
                       'presupuesto_asignado__isnull=0', 'presupuesto_asignado__range=1,9'):
            with self.subTest(filtro=filtro):
                self.assertEqual(self.client.get(f'{url}?{filtro}').status_code, 400)
        response = self.client.get(f'{url}?activo__exact=1&q=IGA')
        self.assertContains(response, 'IGA004')
        self.usuario('i_financiero', 'catalogos.view_proyecto', 'costos.view_gastocapacitacion')
        self.assertEqual(self.client.get(f'{url}?presupuesto_asignado__gte=1').status_code, 200)

    def test_otros_admin_no_filtran_por_el_presupuesto_del_proyecto(self):
        self.usuario('i_otros', 'capacitaciones.view_capacitacion', 'costos.view_presupuestoanual')
        for nombre, estado in (('capacitaciones_capacitacion', 400), ('costos_presupuestoanual', 403)):
            with self.subTest(admin=nombre):
                url = reverse(f'admin:{nombre}_changelist') + '?proyecto__presupuesto_asignado__gte=1'
                self.assertEqual(self.client.get(url).status_code, estado)

    def test_borrar_un_proyecto_desde_el_panel_no_lee_su_presupuesto(self):
        proyecto = Proyecto.objects.create(codigo='PRY-B', nombre='Borrable', presupuesto_asignado=Decimal('98765.43'))
        self.usuario('i_borra', 'catalogos.delete_proyecto')
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.post(reverse('core:catalogo_crud', args=['proyecto', 'eliminar']),
                                        {'id': str(proyecto.pk)})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Proyecto.objects.filter(pk=proyecto.pk).exists())
        self.assertEqual([q['sql'] for q in ctx.captured_queries if 'presupuesto_asignado' in q['sql']], [])

    def test_los_listados_no_hacen_consultas_por_fila(self):
        # El listado de presupuestos anuales exige ver montos; el de capacitaciones se mide sin ellos.
        usuarios = {
            'capacitaciones_capacitacion': self.usuario('i_listado', 'capacitaciones.view_capacitacion'),
            'costos_presupuestoanual': self.usuario('i_listado2', 'costos.view_presupuestoanual',
                                                    'costos.view_gastocapacitacion'),
        }

        def consultas(nombre):
            self.client.force_login(usuarios[nombre])
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(self.client.get(reverse(f'admin:{nombre}_changelist')).status_code, 200)
            return len(ctx.captured_queries)

        nombres = ('capacitaciones_capacitacion', 'costos_presupuestoanual')
        PresupuestoAnual.objects.create(anio=2020, monto_total_asignado=1, proyecto=self.proyecto)
        antes = [consultas(nombre) for nombre in nombres]
        for n in range(8):
            area = AreaFormacion.objects.create(codigo=f'A{n}', nombre=f'Área {n}')
            proyecto = Proyecto.objects.create(codigo=f'P{n}', nombre=f'Proyecto {n}')
            modalidad = TipoModalidad.objects.create(tipo='Curso', modalidad=f'M{n}')
            Capacitacion.objects.create(
                codigo=f'CAP-L{n}', nombre=f'Evento {n}', area_formacion=area, tipo_modalidad=modalidad,
                proveedor=self.proveedor, proyecto=proyecto, horas_duracion=8,
                fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))
            PresupuestoAnual.objects.create(anio=2021 + n, monto_total_asignado=1, proyecto=proyecto)
        self.assertEqual([consultas(nombre) for nombre in nombres], antes)
