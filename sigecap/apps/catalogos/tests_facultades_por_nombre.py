"""Cada facultad del Excel, de la Consola PIF y de la Matriz se reconoce por su nombre completo."""
import tempfile
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook

from apps.capacitaciones.models import Capacitacion
from apps.capacitaciones.services.excel_pif import ENCABEZADOS_REGISTRO
from apps.personas.models import Persona

from .facultades import buscar_facultad, obtener_facultad
from .models import Facultad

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
                          docente('Ciencias de la Salud', 'Paz Ruiz Ana'), docente(UGB['FDRI'], 'Sol Vega Luis'))
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / 'matriz.xlsx'
            ruta.write_bytes(contenido)
            call_command('import_matriz_excel', file=str(ruta), stdout=StringIO())
        self.assertEqual(dict(Persona.objects.values_list('nombres', 'facultad__codigo')), {'Ana': 'FCS', 'Luis': 'FDRI'})
        self.assertEqual(Facultad.objects.count(), len(UGB))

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
        sin_tilde = Facultad.objects.create(codigo='T1', nombre='Facultad de Tecnologia', activo=False)
        con_tilde = Facultad.objects.create(codigo='T2', nombre='Facultad de Tecnología')
        self.assertEqual(buscar_facultad('SAL'), sal)
        self.assertEqual(buscar_facultad('Facultad de Tecnologia'), sin_tilde)
        self.assertEqual(buscar_facultad('Facultad de Tecnología'), con_tilde)
        with self.assertRaises(ValidationError):
            buscar_facultad('sal')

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

    def test_importar_muchas_filas_busca_cada_facultad_una_vez(self):
        self.cargar_ugb()
        with patch('apps.capacitaciones.services.excel_pif.obtener_facultad', wraps=obtener_facultad) as buscar:
            filas = [fila(f'Evento {n}', f"{UGB['FCT']}\n{UGB['FDRI']}") for n in range(20)]
            self.assertEqual(self.importar(*filas).status_code, 200)
        self.assertEqual(buscar.call_count, 2)

    def test_alta_vuelve_a_buscar_despues_de_esperar_el_turno(self):
        # Otro proceso confirma la misma facultad mientras este espera.
        creadas = []
        otra = lambda: creadas.append(Facultad.objects.create(codigo='FPS', nombre='Facultad de Prueba Sintética'))
        with patch('apps.catalogos.facultades.esperar_turno_de_alta', side_effect=otra):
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
