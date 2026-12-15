"""Cada facultad del Excel, de la Consola PIF y de la Matriz se reconoce por su nombre completo."""
import tempfile
from io import BytesIO, StringIO
from pathlib import Path
from itertools import permutations
from unittest.mock import patch

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from openpyxl import Workbook

from apps.capacitaciones.models import Capacitacion
from apps.capacitaciones.services.excel_pif import ENCABEZADOS_REGISTRO
from apps.personas.models import Persona

from .carga import bloquear_catalogo
from .facultades import BuscadorFacultades
from .models import Facultad


def buscar_facultad(nombre):
    return BuscadorFacultades().buscar(nombre)


def obtener_facultad(nombre):
    return BuscadorFacultades().obtener(nombre)


UGB = {
    'FCT': 'Facultad de Ciencia y Tecnología', 'FCE': 'Facultad de Ciencias Empresariales',
    'FCS': 'Facultad de Ciencias de la Salud', 'FCH': 'Facultad de Ciencias y Humanidades',
    'FDRI': 'Facultad de Derecho y Relaciones Internacionales', 'FIA': 'Facultad de Ingeniería y Arquitectura',
    'UEV': 'Unidad de Educación Virtual',
}


def libro(hoja, *filas):
    wb, contenido = Workbook(), BytesIO()
    wb.active.title = hoja
    for fila in filas:
        wb.active.append(fila)
    wb.save(contenido)
    return contenido.getvalue()


def fila(nombre, unidades):
    datos = {0: 'Taller', 1: 'Proveedor', 4: 'Virtual', 5: nombre, 7: '2026-03-15', 9: 8, 12: unidades,
             14: 'Especialidad'}
    return [datos.get(columna) for columna in range(len(ENCABEZADOS_REGISTRO))]


class FacultadesPorNombreTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('admin_fac')

    def cargar_ugb(self):
        for codigo, nombre in UGB.items():
            Facultad.objects.create(codigo=codigo, nombre=nombre)

    def importar(self, *filas, user=None):
        self.client.force_login(user or self.admin)
        contenido = libro('Registro', ENCABEZADOS_REGISTRO, *filas)
        return self.client.post(reverse('capacitaciones:importar_excel_pif'),
                                {'excel_file': SimpleUploadedFile('p.xlsx', contenido)})

    def codigos(self, nombre):
        return set(Capacitacion.objects.get(nombre=nombre).facultades.values_list('codigo', flat=True))

    def test_importar_asigna_cada_facultad_del_catalogo_sin_duplicarla(self):
        self.cargar_ugb()
        response = self.importar(
            fila('Uno', UGB['FDRI']), fila('Dos', f"{UGB['FCH']}\n{UGB['FCS']} "), fila('Todas', '\n'.join(UGB.values())))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.codigos('Uno'), {'FDRI'})
        self.assertEqual(self.codigos('Dos'), {'FCH', 'FCS'})
        self.assertEqual(self.codigos('Todas'), set(UGB))
        self.assertEqual(Facultad.objects.count(), len(UGB))

    def test_importar_con_catalogo_vacio_crea_una_facultad_por_nombre(self):
        self.assertEqual(self.importar(fila('Todas', '\n'.join(UGB.values()))).status_code, 200)
        self.assertCountEqual(Facultad.objects.values_list('nombre', flat=True), UGB.values())
        self.assertEqual(Capacitacion.objects.get().facultades.count(), len(UGB))

    def test_sin_permiso_de_catalogo_no_usa_otra_facultad(self):
        Facultad.objects.create(codigo='FACU', nombre=UGB['FCT'])
        user = User.objects.create_user('importa_fac')
        user.user_permissions.add(Permission.objects.get(codename='add_capacitacion'))
        self.assertEqual(self.importar(fila('Uno', UGB['FDRI']), user=user).status_code, 403)
        self.assertFalse(Capacitacion.objects.exists())

    def test_el_nombre_completo_usa_la_corta_que_dejo_la_migracion(self):
        """Auditoría PR #13/#14: si ya estaba «Ciencias de la Salud», catalogos/0003 no da de alta
        «Facultad de Ciencias de la Salud»; el Excel la traía completa y creaba otra o fallaba."""
        corta = Facultad.objects.create(codigo='CS', nombre='Ciencias de la Salud')
        # Staff que puede crear todo menos facultades (los catálogos exigen is_staff).
        sin_alta = User.objects.create_user('importa_sin_alta', is_staff=True)
        sin_alta.user_permissions.add(*Permission.objects.filter(codename__in=[
            'add_capacitacion', 'add_proveedor', 'add_tipomodalidad', 'add_areaformacion']))
        self.assertFalse(sin_alta.has_perm('catalogos.add_facultad'))
        response = self.importar(fila('Uno', 'Facultad de Ciencias de la Salud'), user=sin_alta)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Capacitacion.objects.get(nombre='Uno').facultades.get(), corta)
        self.assertEqual(Facultad.objects.count(), 1)

    def test_la_excepcion_no_vale_para_unidad_ni_para_altas_de_la_misma_carga(self):
        Facultad.objects.create(codigo='EV', nombre='Educación Virtual')
        self.assertIsNone(buscar_facultad('Unidad de Educación Virtual'))
        response = self.importar(fila('Uno', 'Norte'), fila('Dos', 'Facultad de Norte'))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Capacitacion.objects.get(nombre='Dos').facultades.get().nombre, 'Facultad de Norte')

    def test_consola_pif_distingue_facultades_nuevas(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('capacitaciones:guardar_pif'), {
            'nombre_evento': 'Consola', 'fecha_inicio': '2026-04-02', 'unidades': f"{UGB['FCT']}\n{UGB['FDRI']}",
        }, content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertCountEqual(Capacitacion.objects.get().facultades.values_list('nombre', flat=True),
                              [UGB['FCT'], UGB['FDRI']])

    def test_matriz_distingue_facultades(self):
        self.cargar_ugb()
        vacia = [None] * 25
        docente = lambda facultad, nombre: [1, facultad, 'Hora Clase', nombre, 'Maestría', 'M', *[None] * 19]
        contenido = libro('Formación x persona D-SM', vacia, vacia,
                          docente('Ciencias de la Salud', 'Paz Ruiz Ana'), docente(UGB['FDRI'], 'Sol Vega Luis'),
                          docente('   ', 'Mar Gil Eva'), docente(None, 'Rey Paz Leo'))
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / 'matriz.xlsx'
            ruta.write_bytes(contenido)
            call_command('import_matriz_excel', file=str(ruta), stdout=StringIO())
        self.assertEqual(dict(Persona.objects.values_list('nombres', 'facultad__codigo')), {
            'Ana': 'FCS', 'Luis': 'FDRI', 'Eva': 'GENE', 'Leo': 'GENE'})
        self.assertEqual(Facultad.objects.count(), len(UGB) + 1)  # sin facultad: «General», una sola vez

    def test_busqueda(self):
        self.cargar_ugb()
        for texto, codigo in (
            ('  FACULTAD  de ciencia y TECNOLOGIA ', 'FCT'), ('fcs', 'FCS'), ('Ingeniería y Arquitectura', 'FIA'),
            ('Facultad de Ciencia', None), ('Facultad', None), ('', None), ('Facultad de Educación Virtual', None),
        ):
            with self.subTest(texto=texto):
                self.assertEqual(getattr(buscar_facultad(texto), 'codigo', None), codigo)

    def test_lo_escrito_exactamente_manda_sobre_lo_parecido(self):
        sal = Facultad.objects.create(codigo='SAL', nombre='Salud', activo=False)
        Facultad.objects.create(codigo='Sal', nombre='Salinas')
        self.assertEqual(buscar_facultad('SAL'), sal)
        Facultad.objects.create(codigo='UN', nombre='Sal')
        sin_tilde = Facultad.objects.create(codigo='T1', nombre='Facultad de Tecnologia', activo=False)
        con_tilde = Facultad.objects.create(codigo='T2', nombre='Facultad de Tecnología')
        self.assertEqual(buscar_facultad('Facultad de Tecnologia'), sin_tilde)
        self.assertEqual(buscar_facultad('Facultad de Tecnología'), con_tilde)
        self.assertEqual(buscar_facultad('Sal').codigo, 'UN')
        for ambigua in ('FACULTAD DE TECNOLOGIA', 'tecnologia', 'SAL'):
            with self.subTest(ambigua=ambigua), self.assertRaisesMessage(ValidationError, 'es ambigua'):
                buscar_facultad(ambigua)

    def test_el_codigo_de_una_no_desplaza_el_nombre_de_otra(self):
        norte = Facultad.objects.create(codigo='FN', nombre='Facultad de Norte')
        Facultad.objects.create(codigo='FACULTAD DE NORTE', nombre='Facultad de Sur', activo=False)
        Facultad.objects.create(codigo='NORTE', nombre='Facultad de Este')
        self.assertEqual(buscar_facultad('Facultad de Norte'), norte)
        self.assertEqual(buscar_facultad('facultad de norte'), norte)
        self.assertEqual(buscar_facultad('FACULTAD DE NORTE'), norte)
        for ambigua in ('NORTE', 'Norte', 'norte'):
            with self.subTest(ambigua=ambigua), self.assertRaisesMessage(ValidationError, 'es ambigua'):
                buscar_facultad(ambigua)
        self.assertContains(self.importar(fila('Uno', 'norte')), 'es ambigua', status_code=400)
        self.assertFalse(Capacitacion.objects.exists())

    def test_el_nombre_completo_manda_sobre_el_abreviado(self):
        norte = Facultad.objects.create(codigo='NORTE', nombre='Norte')
        Facultad.objects.create(codigo='FN', nombre='Facultad de Norte')
        for texto in ('Norte', 'NORTE', 'norte'):
            with self.subTest(texto=texto):
                self.assertEqual(buscar_facultad(texto), norte)

    def test_una_abreviatura_que_se_vuelve_ambigua_en_la_misma_carga_se_rechaza(self):
        Facultad.objects.create(codigo='FEC', nombre='Facultad de Educación Continua')
        corta, nueva = 'Educación Continua', 'Unidad de Educación Continua'
        # La primera alta relee el catálogo; el fallo aparecía con la segunda.
        response = self.importar(fila('Cero', 'Rectoría'), fila('Uno', corta), fila('Dos', nueva), fila('Tres', corta))
        self.assertContains(response, 'es ambigua', status_code=400)
        self.assertFalse(Capacitacion.objects.exists())
        self.assertFalse(Facultad.objects.filter(nombre=nueva).exists())

    def test_la_abreviatura_se_rechaza_aunque_vaya_antes_que_el_alta(self):
        Facultad.objects.create(codigo='FEC', nombre='Facultad de Educación Continua')
        corta, nueva = 'Educación Continua', 'Unidad de Educación Continua'
        for previas in ((), ('Rectoría',)):  # con y sin un alta anterior en la misma carga
            for orden in ((corta, nueva), (nueva, corta)):
                with self.subTest(previas=previas, orden=orden):
                    nombres = previas + orden
                    response = self.importar(*(fila(f'Evento {n}', nombre) for n, nombre in enumerate(nombres)))
                    self.assertContains(response, 'es ambigua', status_code=400)
                    self.assertFalse(Capacitacion.objects.exists())
                    self.assertEqual(Facultad.objects.count(), 1)

    def test_dos_nombres_completos_distintos_nunca_comparten_ficha(self):
        # En cualquier orden. «FEC» es también el código que recibiría la segunda.
        nombres = 'Educación Continua', 'Facultad de Educación Continua', 'Unidad de Educación Continua', 'FEC'
        for orden in permutations(nombres):
            with self.subTest(orden=orden):
                Capacitacion.objects.all().delete()
                Facultad.objects.all().delete()
                response = self.importar(*(fila(nombre, nombre) for nombre in orden))
                self.assertEqual(response.status_code, 200, response.content)
                for cap in Capacitacion.objects.all():
                    self.assertEqual(cap.facultades.get().nombre, cap.nombre)
                self.assertEqual(Facultad.objects.count(), 4)

    def test_el_codigo_de_una_y_el_nombre_corto_de_otra_es_ambiguo_en_cualquier_grafia(self):
        norte = Facultad.objects.create(codigo='N', nombre='Norte')
        Facultad.objects.create(codigo='NORTE', nombre='Unidad de Sur')
        self.assertEqual(buscar_facultad('Norte'), norte)
        for ambigua in ('NORTE', 'norte'):
            with self.subTest(ambigua=ambigua), self.assertRaisesMessage(ValidationError, 'es ambigua'):
                buscar_facultad(ambigua)

    def test_dos_grafias_de_un_nombre_que_es_codigo_de_otra_no_dependen_del_orden(self):
        sur = Facultad.objects.create(codigo='FACULTAD DE NORTE', nombre='Unidad de Sur')
        for orden in permutations(('Facultad de Norte', 'FACULTAD DE NORTE')):
            with self.subTest(orden=orden):
                Capacitacion.objects.all().delete()
                Facultad.objects.exclude(pk=sur.pk).delete()
                self.assertEqual(self.importar(*(fila(nombre, nombre) for nombre in orden)).status_code, 200)
                nueva = Facultad.objects.exclude(pk=sur.pk).get()
                self.assertEqual({c.facultades.get() for c in Capacitacion.objects.all()}, {nueva})

    def test_un_nombre_completo_no_va_a_otra_ficha_por_codigo_ni_abreviatura(self):
        Facultad.objects.create(codigo='FACULTAD DE NORTE', nombre='Unidad de Sur')
        Facultad.objects.create(codigo='FUE', nombre='Facultad de Unidad de Este')
        for nombre in ('Facultad de Norte', 'Unidad de Este'):
            with self.subTest(nombre=nombre):
                self.assertEqual(self.importar(fila(nombre, nombre)).status_code, 200)
                self.assertEqual(Capacitacion.objects.get(nombre=nombre).facultades.get().nombre, nombre)

    def test_el_nombre_literal_manda_sobre_el_que_tiene_espacios_al_final(self):
        literal = Facultad.objects.create(codigo='FACU', nombre='Facultad de Norte', activo=False)
        con_espacio = Facultad.objects.create(codigo='VIEJA', nombre='Facultad de Norte ')
        self.assertEqual(buscar_facultad('Facultad de Norte'), literal)
        self.assertEqual(buscar_facultad('Facultad de Norte '), con_espacio)
        literal.delete()
        self.assertEqual(buscar_facultad('Facultad de Norte'), con_espacio)

    def test_un_espacio_interior_distingue_dos_heredadas(self):
        doble = Facultad.objects.create(codigo='C1', nombre='Costa  Azul', activo=False)
        simple = Facultad.objects.create(codigo='C2', nombre='Costa Azul')
        self.assertEqual(self.importar(fila('Uno', doble.nombre), fila('Dos', simple.nombre)).status_code, 200)
        self.assertEqual((self.codigos('Uno'), self.codigos('Dos')), ({'C1'}, {'C2'}))
        cap = Capacitacion.objects.get(nombre='Uno')
        for elegida in (doble, simple, doble):
            cap.refresh_from_db()
            response = self.client.post(reverse('capacitaciones:guardar_pif'), {
                'id': str(cap.pk), 'nombre_evento': 'Uno', 'fecha_inicio': '2026-03-15',
                'unidades': elegida.nombre, 'version': cap.updated_at.isoformat(),
            }, content_type='application/json')
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(list(cap.facultades.all()), [elegida])
        with self.assertRaisesMessage(ValidationError, 'es ambigua'):
            buscar_facultad('costa azul')

    def test_django_admin_no_espera_el_turno_sin_permiso_de_edicion(self):
        facultad = Facultad.objects.create(codigo='FN', nombre='Facultad de Norte')
        url = reverse('admin:catalogos_facultad_change', args=[facultad.pk])
        lector = User.objects.create_user('lector_fac', is_staff=True)
        lector.user_permissions.add(Permission.objects.get(codename='view_facultad'))
        datos = {'codigo': 'FN', 'nombre': facultad.nombre, 'activo': 'on'}
        with patch('apps.catalogos.admin.esperar_turno_de_alta') as turno:
            self.client.force_login(lector)
            self.assertEqual(self.client.post(url, datos).status_code, 403)
            turno.assert_not_called()
            self.client.force_login(self.admin)
            self.assertEqual(self.client.post(url, datos).status_code, 302)
            turno.assert_called_once()

    def test_importar_un_nombre_ambiguo_se_rechaza_sin_guardar_nada(self):
        Facultad.objects.create(codigo='T1', nombre='Facultad de Tecnologia', activo=False)
        Facultad.objects.create(codigo='T2', nombre='Facultad de Tecnología')
        response = self.importar(fila('Uno', 'Facultad de Tecnología'), fila('Dos', 'tecnologia'))
        self.assertContains(response, 'es ambigua', status_code=400)
        self.assertFalse(Capacitacion.objects.exists())

    def test_consola_respeta_el_nombre_exacto_elegido(self):
        self.assertEqual(self.importar(fila('Uno', 'Facultad de Norte')).status_code, 200)
        cap = Capacitacion.objects.get()
        otra = Facultad.objects.create(codigo='N2', nombre='FACULTAD DE NORTE')
        response = self.client.post(reverse('capacitaciones:guardar_pif'), {
            'id': str(cap.pk), 'nombre_evento': 'Uno', 'fecha_inicio': '2026-03-15',
            'unidades': otra.nombre, 'version': cap.updated_at.isoformat(),
        }, content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(list(cap.facultades.all()), [otra])

    def test_el_catalogo_no_admite_un_nombre_repetido(self):
        self.cargar_ugb()
        self.client.force_login(self.admin)
        repetido = 'FACULTAD DE CIENCIA Y TECNOLOGIA'
        fcs = Facultad.objects.get(codigo='FCS')
        crud = lambda accion: reverse('core:catalogo_crud', args=['facultad', accion])
        for url, datos in (
            (crud('crear'), {'codigo': 'X', 'nombre': repetido}),
            (crud('editar'), {'id': fcs.pk, 'codigo': 'FCS', 'nombre': repetido, 'activo': 'on'}),
            (reverse('catalogos:administracion'), {'tipo_catalogo': 'facultad', 'codigo': 'X', 'nombre': repetido}),
            (reverse('admin:catalogos_facultad_add'), {'codigo': 'X', 'nombre': repetido, 'activo': 'on'}),
        ):
            with self.subTest(url=url):
                self.assertContains(self.client.post(url, datos, follow=True), 'Ya existe la facultad')
        self.assertCountEqual(Facultad.objects.values_list('nombre', flat=True), UGB.values())
        # Una repetida de antes se puede seguir editando si no cambia el nombre.
        vieja = Facultad.objects.create(codigo='FACU', nombre=UGB['FCT'])
        self.client.post(crud('editar'), {'id': vieja.pk, 'codigo': 'VIEJA', 'nombre': vieja.nombre})
        vieja.refresh_from_db()
        self.assertEqual((vieja.codigo, vieja.activo), ('VIEJA', False))

    def test_editar_el_titulo_en_la_consola_conserva_la_facultad_repetida(self):
        self.assertEqual(self.importar(fila('Uno', UGB['FCT'])).status_code, 200)
        cap = Capacitacion.objects.get()
        vieja = Facultad.objects.create(codigo='FACU', nombre=UGB['FCT'], activo=False)
        cap.facultades.set([vieja])
        response = self.client.post(reverse('capacitaciones:guardar_pif'), {
            'id': str(cap.pk), 'nombre_evento': 'Otro título', 'fecha_inicio': '2026-03-15',
            'unidades': UGB['FCT'], 'version': cap.updated_at.isoformat(),
        }, content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        cap.refresh_from_db()
        self.assertEqual((cap.nombre, list(cap.facultades.all())), ('Otro título', [vieja]))

    def lecturas(self, filas):
        with CaptureQueriesContext(connection) as consultas:
            self.assertEqual(self.importar(*filas).status_code, 200)
        return sum('FROM "facultades" ORDER BY' in q['sql'] for q in consultas)

    def test_importar_lee_el_catalogo_una_vez_y_otra_si_da_de_alta(self):
        self.cargar_ugb()
        self.assertEqual(self.lecturas([fila(f'Evento {n}', UGB['FCT']) for n in range(20)]), 1)
        self.assertEqual(self.lecturas([fila(f'Nuevo {n}', f'Facultad de Unidad{n}') for n in range(120)]), 2)
        self.assertEqual(Facultad.objects.filter(nombre__startswith='Facultad de Unidad').count(), 120)

    def test_alta_vuelve_a_leer_despues_de_bloquear_el_catalogo(self):
        # Otro proceso confirma la misma facultad mientras este espera.
        creadas = []

        def bloquear(*args):
            creadas.append(Facultad.objects.create(codigo='FPS', nombre='Facultad de Prueba Sintética'))
            bloquear_catalogo(*args)

        with patch('apps.catalogos.facultades.bloquear_catalogo', side_effect=bloquear):
            facultad = obtener_facultad('Facultad de Prueba Sintética')
        self.assertEqual([facultad], creadas)
        self.assertEqual(Facultad.objects.count(), 1)

    def test_entre_repetidas_prefiere_la_activa_y_la_del_catalogo(self):
        Facultad.objects.create(codigo='FACU', nombre=UGB['FCT'])
        Facultad.objects.create(codigo='VIEJA', nombre=UGB['FCT'], activo=False)
        oficial = Facultad.objects.create(codigo='FCT', nombre=UGB['FCT'])
        self.assertEqual(buscar_facultad(UGB['FCT']), oficial)

    def test_codigo_ocupado_por_otra_facultad_usa_el_siguiente(self):
        Facultad.objects.create(codigo='FCS', nombre='Facultad de Ciencias Sociales')
        nueva = obtener_facultad('Facultad de Ciencias de la Salud')
        self.assertEqual((nueva.codigo, nueva.nombre), ('FCS-2', 'Facultad de Ciencias de la Salud'))
        self.assertEqual(obtener_facultad('Facultad de Ciencias de la Salud'), nueva)
        self.assertEqual(obtener_facultad('Rectoría').codigo, 'RECT')
