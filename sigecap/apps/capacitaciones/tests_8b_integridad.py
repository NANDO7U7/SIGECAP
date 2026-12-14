"""Tarea 8b, hallazgos H4 a H8 de la primera auditoría: una misma regla en todas las vías.

H4 cambio de proyecto y bloqueo de filas; H5 permisos en Django Admin; H6 códigos de proyecto;
H7 participante de una encuesta; H8 tipos, escala y longitudes de las entradas.
"""
from datetime import date
from decimal import Decimal
from unittest import skipUnless

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.models import ProtectedError
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad
from apps.core.montos import validar_monto
from apps.costos.models import GastoCapacitacion, PresupuestoAnual
from apps.personas.models import Persona

from .models import Capacitacion, EncuestaSatisfaccion, Evidencia, Participacion
from .tests_excel_pif import fila_registro, libro_registro

HISTORICO = Decimal('1500000.00')
RUBRO = 'Inscripción / Honorarios'
CAP = [f'capacitaciones.{a}_capacitacion' for a in ('view', 'add', 'change')]
GASTO = [f'costos.{a}_gastocapacitacion' for a in ('view', 'add', 'change', 'delete')]


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.proveedor = Proveedor.objects.create(nombre='No especificado')
        cls.proyecto = Proyecto.objects.create(codigo='IGA004', nombre='Proyecto', presupuesto_asignado=100)
        cls.otro = Proyecto.objects.create(codigo='FOR002', nombre='Otro')
        cls.admin = User.objects.create_superuser('i_admin')

    def setUp(self):
        self.client.raise_request_exception = False
        self.cap = self.nueva_cap()

    def nueva_cap(self, codigo='CAP-8B-I', **extra):
        datos = {'nombre': 'Original', 'area_formacion': self.area, 'tipo_modalidad': self.modalidad,
                 'proyecto': self.proyecto, 'proveedor': self.proveedor, 'horas_duracion': 8,
                 'estado': 'Finalizada', 'fecha_inicio': date(2026, 3, 1), 'fecha_fin': date(2026, 3, 1)}
        return Capacitacion.objects.create(codigo=codigo, **{**datos, **extra})

    def usuario(self, nombre, *permisos):
        user = User.objects.create_user(nombre, is_staff=True)
        for permiso in permisos:
            app, codename = permiso.split('.')
            user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
        return user

    def gasto(self, importe=10, **extra):
        return GastoCapacitacion.objects.create(
            capacitacion=self.cap, rubro=RUBRO, monto_planificado=importe, monto_ejecutado=importe,
            estado='Ejecutado', **extra)

    def persona(self, codigo, estado=None):
        persona = Persona.objects.create(codigo_empleado=codigo, nombres=codigo, apellidos='Prueba')
        if estado:
            Participacion.objects.create(capacitacion=self.cap, persona=persona, estado_asistencia=estado)
        return persona

    def formulario_cap(self, proyecto, **extra):
        return {'nombre': 'Editada', 'area_formacion': self.area.pk, 'tipo_modalidad': self.modalidad.pk,
                'proveedor': self.proveedor.pk, 'proyecto': proyecto.pk if proyecto else '', 'horas_duracion': 8,
                'fecha_inicio': '2026-03-01', 'fecha_fin': '2026-03-01', 'estado': 'Finalizada',
                'lugar_o_enlace': '', 'cupo_maximo': 30, **extra}

    def editar_web(self, user, proyecto):
        self.client.force_login(user)
        return self.client.post(reverse('capacitaciones:editar', args=[self.cap.pk]), self.formulario_cap(proyecto))

    def editar_admin(self, user, proyecto, **extra):
        self.client.force_login(user)
        grupos = {f'{p}-{c}': 0 for p in ('participaciones', 'evidencias', 'encuestas')
                  for c in ('TOTAL_FORMS', 'INITIAL_FORMS')}
        return self.client.post(reverse('admin:capacitaciones_capacitacion_change', args=[self.cap.pk]), {
            **self.formulario_cap(proyecto), 'codigo': self.cap.codigo, 'descripcion': '', 'observaciones': '',
            **grupos, **extra})

    def guardar_pif(self, user=None, **datos):
        self.client.force_login(user or self.admin)
        return self.client.post(reverse('capacitaciones:guardar_pif'), {'nombre_evento': 'Por PIF', **datos},
                                content_type='application/json')

    def importar(self, *filas):
        self.client.force_login(self.admin)
        return self.client.post(reverse('capacitaciones:importar_excel_pif'),
                                {'excel_file': SimpleUploadedFile('pif.xlsx', libro_registro(filas))})


class CambioDeProyectoTests(Base):
    """H4: la regla del cambio de proyecto es la misma en la web, Django Admin y la consola."""

    def comprobar(self, user, proyecto, permitido):
        for via in (self.editar_web, self.editar_admin):
            with self.subTest(via=via.__name__, proyecto=proyecto):
                Capacitacion.objects.filter(pk=self.cap.pk).update(nombre='Original', proyecto=self.proyecto)
                response = via(user, proyecto)
                self.assertEqual(response.status_code, 302 if permitido else 200)
                self.cap.refresh_from_db()
                esperado = ('Editada', proyecto) if permitido else ('Original', self.proyecto)
                self.assertEqual((self.cap.nombre, self.cap.proyecto), esperado)

    def test_un_historico_sobre_el_limite_no_cambia_de_proyecto(self):
        self.gasto(HISTORICO)
        self.comprobar(self.admin, self.otro, False)
        self.comprobar(self.admin, None, False)
        self.comprobar(self.admin, self.proyecto, True)

    def test_con_gastos_normales_y_permiso_si_cambia(self):
        self.gasto()
        self.comprobar(self.admin, self.otro, True)

    def test_sin_permiso_de_montos_no_cambia_si_hay_gastos(self):
        user = self.usuario('i_coord', *CAP)
        self.comprobar(user, self.otro, True)
        self.gasto()
        self.comprobar(user, self.otro, False)
        self.comprobar(user, self.proyecto, True)

    def test_un_proyecto_en_uso_no_se_elimina(self):
        self.client.force_login(self.admin)
        PresupuestoAnual.objects.create(anio=2026, monto_total_asignado=5, proyecto=self.otro)
        for proyecto in (self.proyecto, self.otro):
            for url, datos in (
                (reverse('core:catalogo_crud', args=['proyecto', 'eliminar']), {'id': proyecto.pk}),
                (reverse('admin:catalogos_proyecto_delete', args=[proyecto.pk]), {'post': 'yes'}),
                (reverse('admin:catalogos_proyecto_changelist'),
                 {'action': 'delete_selected', '_selected_action': proyecto.pk, 'post': 'yes'}),
            ):
                with self.subTest(proyecto=proyecto.codigo, url=url):
                    self.assertLess(self.client.post(url, datos).status_code, 500)
                    self.assertTrue(Proyecto.objects.filter(pk=proyecto.pk).exists())
            with self.assertRaises(ProtectedError):
                proyecto.delete()
        libre = Proyecto.objects.create(codigo='LIBRE', nombre='Sin uso')
        self.client.post(reverse('core:catalogo_crud', args=['proyecto', 'eliminar']), {'id': libre.pk})
        self.assertFalse(Proyecto.objects.filter(pk=libre.pk).exists())

    @skipUnless(connection.features.has_select_for_update, 'La base no admite SELECT FOR UPDATE')
    def test_las_ediciones_con_montos_bloquean_la_fila(self):
        gasto = self.gasto()
        anual = PresupuestoAnual.objects.create(anio=2026, monto_total_asignado=5)
        self.client.force_login(self.admin)
        for tabla, url, datos in (
            ('gastos_capacitaciones', reverse('admin:costos_gastocapacitacion_change', args=[gasto.pk]), {}),
            ('presupuestos_anuales', reverse('admin:costos_presupuestoanual_change', args=[anual.pk]), {}),
            ('proyectos', reverse('admin:catalogos_proyecto_change', args=[self.proyecto.pk]), {}),
            ('proyectos', reverse('core:catalogo_crud', args=['proyecto', 'editar']), {'id': self.proyecto.pk}),
            ('capacitaciones', reverse('capacitaciones:editar', args=[self.cap.pk]), self.formulario_cap(self.otro)),
        ):
            with self.subTest(url=url), CaptureQueriesContext(connection) as ctx:
                self.client.post(url, datos)
                self.assertTrue(any('FOR UPDATE' in q['sql'] and f'FROM "{tabla}"' in q['sql']
                                    for q in ctx.captured_queries))


class PermisosAdminTests(Base):
    """H5: Django Admin aplica las mismas condiciones que la aplicación."""

    def estado(self, user, nombre, *args, datos=None):
        self.client.force_login(user)
        url = reverse(f'admin:{nombre}', args=args)
        return (self.client.get(url) if datos is None else self.client.post(url, datos)).status_code

    def test_eliminar_evidencias_exige_tambien_cambiar_la_capacitacion(self):
        evidencia = Evidencia.objects.create(capacitacion=self.cap, nombre_original='a.pdf', archivo='a.pdf')
        permisos = ['capacitaciones.view_evidencia', 'capacitaciones.delete_evidencia']
        borrar = ('capacitaciones_evidencia_delete', evidencia.pk)
        solo = self.usuario('i_evid', *permisos)
        self.assertEqual(self.estado(solo, *borrar, datos={'post': 'yes'}), 403)
        self.estado(solo, 'capacitaciones_evidencia_changelist',
                    datos={'action': 'delete_selected', '_selected_action': evidencia.pk, 'post': 'yes'})
        self.assertTrue(Evidencia.objects.exists())
        completo = self.usuario('i_evid2', *permisos, 'capacitaciones.change_capacitacion')
        self.assertEqual(self.estado(completo, *borrar, datos={'post': 'yes'}), 302)
        self.assertFalse(Evidencia.objects.exists())

    def test_eliminar_capacitacion_en_admin_sigue_la_regla_d9(self):
        dependientes = ['costos.delete_gastocapacitacion', 'capacitaciones.delete_evidencia']
        base = ['capacitaciones.view_capacitacion', 'capacitaciones.delete_capacitacion']
        completo, parcial = self.usuario('i_d9', *base, *dependientes), self.usuario('i_d9b', *base, dependientes[0])
        for masiva in (False, True):
            self.gasto()
            Evidencia.objects.create(capacitacion=self.cap, nombre_original='a.pdf', archivo='a.pdf')
            ruta, datos = ((('capacitaciones_capacitacion_changelist',),
                            {'action': 'delete_selected', '_selected_action': self.cap.pk, 'post': 'yes'})
                           if masiva else (('capacitaciones_capacitacion_delete', self.cap.pk), {'post': 'yes'}))
            with self.subTest(masiva=masiva):
                self.assertLess(self.estado(parcial, *ruta, datos=datos), 500)
                self.assertTrue(Capacitacion.objects.filter(pk=self.cap.pk).exists())
                self.assertEqual(self.estado(completo, *ruta, datos=datos), 302)
                self.assertFalse(Capacitacion.objects.filter(pk=self.cap.pk).exists())
            self.cap = self.nueva_cap()

    def test_los_gastos_no_se_ven_ni_se_escriben_sin_permiso_de_lectura(self):
        gasto = self.gasto()
        sin_ver = self.usuario('i_gasto', *GASTO[1:])
        for ruta in (('costos_gastocapacitacion_changelist',), ('costos_gastocapacitacion_add',),
                     ('costos_gastocapacitacion_change', gasto.pk), ('costos_gastocapacitacion_delete', gasto.pk)):
            with self.subTest(ruta=ruta):
                self.assertEqual(self.estado(sin_ver, *ruta), 403)
                self.assertEqual(self.estado(self.admin, *ruta), 200)

    def test_el_presupuesto_anual_sigue_los_permisos_de_montos(self):
        anual = PresupuestoAnual.objects.create(anio=2026, monto_total_asignado=5)
        propios = [f'costos.{a}_presupuestoanual' for a in ('view', 'add', 'change', 'delete')]
        listado, alta = ('costos_presupuestoanual_changelist',), ('costos_presupuestoanual_add',)
        detalle, baja = (('costos_presupuestoanual_' + a, anual.pk) for a in ('change', 'delete'))
        for nombre, extra, estados in (('i_pa1', [], (403, 403, 403, 403)), ('i_pa2', GASTO[:1], (200, 403, 200, 403)),
                                       ('i_pa3', GASTO, (200, 200, 200, 200))):
            user = self.usuario(nombre, *propios, *extra)
            with self.subTest(extra=extra):
                self.assertEqual(tuple(self.estado(user, *r) for r in (listado, alta, detalle, baja)), estados)
        lector = User.objects.get(username='i_pa2')
        self.assertEqual(self.estado(lector, *detalle, datos={'anio': 2026, 'monto_total_asignado': 9}), 403)


class CodigoDeProyectoTests(Base):
    """H6: un código identifica al mismo proyecto aunque cambien las mayúsculas."""

    def proyecto_de(self, response):
        self.assertEqual(response.status_code, 200, response.content)
        return Capacitacion.objects.get(pk=response.json()['data']['id']).proyecto

    def test_pif_y_excel_resuelven_el_mismo_proyecto(self):
        self.assertEqual(self.importar(fila_registro(col13='abc-1')).status_code, 200)
        creado = Proyecto.objects.get(codigo__iexact='abc-1')
        self.assertEqual(creado.codigo, 'ABC-1')
        self.assertEqual(self.proyecto_de(self.guardar_pif(codigo_proyecto='Abc-1')), creado)
        minusculas = Proyecto.objects.create(codigo='viejo1', nombre='Histórico')
        self.assertEqual(self.proyecto_de(self.guardar_pif(codigo_proyecto='VIEJO1')), minusculas)
        self.assertEqual(self.importar(fila_registro('Otra', col13='Viejo1')).status_code, 200)
        self.assertEqual(Capacitacion.objects.get(nombre='Otra').proyecto, minusculas)
        self.assertEqual(Proyecto.objects.count(), 4)

    def test_codigos_que_ya_colisionan_no_se_eligen_al_azar(self):
        mayuscula, minuscula = (Proyecto.objects.create(codigo=c, nombre=c) for c in ('DUP1', 'dup1'))
        self.assertEqual(self.proyecto_de(self.guardar_pif(codigo_proyecto='dup1')), minuscula)
        self.assertEqual(self.proyecto_de(self.guardar_pif(codigo_proyecto='DUP1')), mayuscula)
        response = self.guardar_pif(codigo_proyecto='Dup1')
        self.assertEqual(response.status_code, 400)
        self.assertIn('DUP1', response.json()['message'])
        self.assertEqual(self.importar(fila_registro(col13='Dup1')).status_code, 400)
        self.cap.proyecto = minuscula
        self.cap.save()
        self.assertEqual(self.proyecto_de(self.guardar_pif(id=str(self.cap.pk), codigo_proyecto='Dup1')), minuscula)

    def test_el_catalogo_no_admite_otro_proyecto_con_el_mismo_codigo(self):
        self.client.force_login(self.admin)
        for url in (reverse('core:catalogo_crud', args=['proyecto', 'crear']), reverse('admin:catalogos_proyecto_add')):
            with self.subTest(url=url):
                self.client.post(url, {'codigo': 'iga004', 'nombre': 'Repetido'})
                self.assertEqual(Proyecto.objects.filter(codigo__iexact='iga004').count(), 1)
        for url, extra in ((reverse('core:catalogo_crud', args=['proyecto', 'editar']), {'id': self.otro.pk}),
                           (reverse('admin:catalogos_proyecto_change', args=[self.otro.pk]), {})):
            with self.subTest(url=url):
                self.client.post(url, {'codigo': 'iga004', 'nombre': 'Repetido', 'activo': 'on', **extra})
                self.otro.refresh_from_db()
                self.assertEqual(self.otro.codigo, 'FOR002')
        # Una colisión anterior se puede seguir editando mientras no cambie el código.
        viejo = Proyecto.objects.create(codigo='iga004', nombre='Viejo')
        for indice, (url, extra) in enumerate((
                (reverse('core:catalogo_crud', args=['proyecto', 'editar']), {'id': viejo.pk}),
                (reverse('admin:catalogos_proyecto_change', args=[viejo.pk]), {}))):
            self.client.post(url, {'codigo': 'iga004', 'nombre': f'Nuevo {indice}', 'activo': 'on', **extra})
            viejo.refresh_from_db()
            self.assertEqual(viejo.nombre, f'Nuevo {indice}')

    def test_el_formulario_de_la_consola_admite_un_evento_sin_proyecto(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse('capacitaciones:sistema_gestion')).content.decode()
        campo = html[html.index('<input type="text" id="fCodigoProyecto"'):].split('/>', 1)[0]
        self.assertNotIn('required', campo)
        # El código viaja como está guardado: en mayúsculas podría señalar a otro proyecto.
        self.assertIn('getElementById("fCodigoProyecto").value.trim();', html)
        self.assertIsNone(self.proyecto_de(self.guardar_pif(id=str(self.cap.pk), codigo_proyecto='')))


class ParticipanteDeEncuestaTests(Base):
    """H7: responde quien tiene una inscripción vigente, en la web y en Django Admin."""

    def setUp(self):
        super().setUp()
        self.inscrito = self.persona('E-1', 'Inscrito')
        self.cancelado = self.persona('E-2', 'Cancelado')
        self.ajeno = self.persona('E-3')
        self.client.force_login(self.admin)

    PUNTAJES = {c: 4 for c in ('claridad_facilitador', 'dominio_tema', 'utilidad_practica', 'materiales_recursos')}

    def test_web(self):
        for persona, total in ((self.cancelado, 0), (self.ajeno, 0), (self.inscrito, 1)):
            with self.subTest(persona=persona.codigo_empleado):
                self.client.post(reverse('capacitaciones:encuesta', args=[self.cap.pk]),
                                 {**self.PUNTAJES, 'participante_id': persona.pk})
                self.assertEqual(EncuestaSatisfaccion.objects.count(), total)

    def test_admin_directo(self):
        url = reverse('admin:capacitaciones_encuestasatisfaccion_add')
        for participante, total in ((self.cancelado.pk, 0), (self.ajeno.pk, 0), (self.inscrito.pk, 1), ('', 2)):
            with self.subTest(participante=participante):
                self.client.post(url, {**self.PUNTAJES, 'capacitacion': self.cap.pk, 'participante': participante})
                self.assertEqual(EncuestaSatisfaccion.objects.count(), total)

    def test_admin_en_la_capacitacion(self):
        for participante, total in ((self.cancelado.pk, 0), (self.ajeno.pk, 0), (self.inscrito.pk, 1)):
            with self.subTest(participante=participante):
                self.editar_admin(self.admin, self.proyecto, **{
                    'encuestas-TOTAL_FORMS': 1, 'encuestas-0-participante': participante,
                    'encuestas-0-capacitacion': self.cap.pk,
                    **{f'encuestas-0-{c}': v for c, v in self.PUNTAJES.items()}})
                self.assertEqual(EncuestaSatisfaccion.objects.count(), total)

    def test_una_encuesta_anterior_se_puede_corregir_tras_cancelar_la_inscripcion(self):
        encuesta = EncuestaSatisfaccion.objects.create(capacitacion=self.cap, participante=self.cancelado)
        url = reverse('admin:capacitaciones_encuestasatisfaccion_change', args=[encuesta.pk])
        datos = {**self.PUNTAJES, 'capacitacion': self.cap.pk, 'participante': self.cancelado.pk}
        self.assertEqual(self.client.post(url, {**datos, 'aspectos_mejora': 'Corregido'}).status_code, 302)
        otra = self.nueva_cap('CAP-8B-J')
        self.assertEqual(self.client.post(url, {**datos, 'capacitacion': otra.pk}).status_code, 200)
        encuesta.refresh_from_db()
        self.assertEqual((encuesta.capacitacion, encuesta.aspectos_mejora), (self.cap, 'Corregido'))


class EntradasNoValidasTests(Base):
    """H8: un tipo, una escala o una longitud no válidos responden 400 sin cambios."""

    def test_monto_con_tres_decimales_se_rechaza(self):
        for valor in ('1.230', Decimal('1.230'), '0.000', '1000.000'):
            with self.subTest(valor=valor), self.assertRaises(ValidationError):
                validar_monto(valor)
        for valor in ('1.23', '1.2', 1.0, '1e2', Decimal('100')):
            validar_monto(valor)

    def test_pif_rechaza_horas_y_asistentes_de_tipo_incorrecto(self):
        casos = [('horas_totales', v) for v in ('abc', 'NaN', 'Infinity', True, [8], {'a': 1})]
        casos += [('asistentes', v) for v in ('no es json', '{"nombre": "Ana"}', 5, True, {'nombre': 'Ana'}, ['Ana'])]
        casos += [(c, 'a\x00b') for c in ('nombre_evento', 'comentarios', 'codigo_proyecto', 'unidades')]
        for campo, valor in casos:
            with self.subTest(campo=campo, valor=valor):
                response = self.guardar_pif(id=str(self.cap.pk), **{campo: valor})
                self.assertEqual(response.status_code, 400, response.content)
                self.cap.refresh_from_db()
                self.assertEqual(self.cap.nombre, 'Original')

    def test_pif_conserva_los_formatos_validos_de_horas(self):
        for valor, horas in ((None, 8), ('', 8), ('12', 12), (12.0, 12), (0, 1), (5000, 1000)):
            with self.subTest(valor=valor):
                Capacitacion.objects.filter(pk=self.cap.pk).update(horas_duracion=8)
                response = self.guardar_pif(id=str(self.cap.pk), horas_totales=valor, asistentes=None)
                self.assertEqual(response.status_code, 200, response.content)
                self.cap.refresh_from_db()
                self.assertEqual(self.cap.horas_duracion, horas)

    def test_excel_indica_la_fila_y_la_columna_del_dato_no_valido(self):
        largo = 'x' * 300
        casos = [(0, largo), (1, largo), (2, largo), (3, largo), (4, largo), (5, 'x' * 251), (6, largo), (10, largo),
                 (10, 'Ana ' + largo), (11, largo), (12, largo), (14, largo), (9, 'ocho'), (9, -3), (9, 1e12)]
        antes = (Capacitacion.objects.count(), TipoModalidad.objects.count(), Proveedor.objects.count())
        for columna, valor in casos:
            with self.subTest(columna=columna, valor=str(valor)[:10]):
                fila = fila_registro('Mala')
                fila[10] = 'Ana Prueba'
                fila[columna] = valor
                response = self.importar(fila_registro('Buena'), fila)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(f'Fila 3, columna {columna + 1}:', response.json()['message'])
                self.assertEqual(antes, (Capacitacion.objects.count(), TipoModalidad.objects.count(),
                                         Proveedor.objects.count()))

    def test_excel_conserva_las_horas_validas(self):
        for indice, (valor, horas) in enumerate((('', 8), (None, 8), (0, 8), ('12', 12), (2.5, 2), (0.5, 1))):
            with self.subTest(valor=valor):
                response = self.importar(fila_registro(f'Horas {indice}', col9=valor))
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(Capacitacion.objects.get(nombre=f'Horas {indice}').horas_duracion, horas)
