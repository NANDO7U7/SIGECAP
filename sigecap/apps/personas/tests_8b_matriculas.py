"""Tarea 8b: matrículas de la Matriz Docente (hallazgo F y decisión D8).

Alta con add_matriculamatrizdocente, actualización con change_; validación de entradas
y redirección solo interna.
"""
import json
import os
import re
import shutil
import subprocess
from unittest import mock

from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase
from django.urls import reverse

from .models import CompetenciaMatriz, MatriculaMatrizDocente, Persona


def usuario(nombre, *codenames):
    user = User.objects.create_user(nombre)
    for codename in codenames:
        user.user_permissions.add(Permission.objects.get(content_type__app_label='personas', codename=codename))
    return user


class MatriculaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.persona = Persona.objects.create(codigo_empleado='MAT-1', nombres='Doc', apellidos='Ente')
        cls.comp = CompetenciaMatriz.objects.create(codigo='C-8B', nombre='Competencia 8b')
        cls.solo_change = usuario('mt_change', 'change_matriculamatrizdocente')
        cls.solo_add = usuario('mt_add', 'add_matriculamatrizdocente')
        cls.ambos = usuario('mt_ambos', 'add_matriculamatrizdocente', 'change_matriculamatrizdocente')
        cls.coord = User.objects.create_user('mt_coord')
        cls.coord.groups.add(Group.objects.get(name='Coordinador de capacitación'))
        cls.url = reverse('personas:matricular_docente_matriz')

    def setUp(self):
        self.client.raise_request_exception = False

    def matricular(self, user, **extra):
        self.client.force_login(user)
        datos = {'persona_id': self.persona.pk, 'competencia_id': self.comp.pk, 'estado': 'Aprobado'}
        datos.update(extra)
        return self.client.post(self.url, datos)

    def test_alta_exige_permiso_de_alta(self):
        self.assertEqual(self.matricular(self.solo_change).status_code, 403)
        self.assertFalse(MatriculaMatrizDocente.objects.exists())
        self.assertEqual(self.matricular(self.solo_add).status_code, 302)
        self.assertEqual(MatriculaMatrizDocente.objects.get().estado, 'Aprobado')

    def test_actualizacion_exige_permiso_de_modificacion(self):
        MatriculaMatrizDocente.objects.create(persona=self.persona, competencia=self.comp, estado='Pendiente')
        self.assertEqual(self.matricular(self.solo_add).status_code, 403)
        self.assertEqual(MatriculaMatrizDocente.objects.get().estado, 'Pendiente')
        self.assertEqual(self.matricular(self.solo_change).status_code, 302)
        self.assertEqual(MatriculaMatrizDocente.objects.get().estado, 'Aprobado')

    def test_coordinador_conserva_el_flujo_de_alta_y_actualizacion(self):
        self.assertEqual(self.matricular(self.coord).status_code, 302)
        self.assertEqual(self.matricular(self.coord, estado='En Curso').status_code, 302)
        self.assertEqual(MatriculaMatrizDocente.objects.get().estado, 'En Curso')

    def test_cambiar_el_estado_no_borra_lo_que_el_formulario_no_envia(self):
        MatriculaMatrizDocente.objects.create(
            persona=self.persona, competencia=self.comp, estado='En Curso',
            nombre_curso_especialidad='Curso previo', observaciones='Nota previa')
        self.matricular(self.coord)
        mat = MatriculaMatrizDocente.objects.get()
        self.assertEqual((mat.estado, mat.nombre_curso_especialidad, mat.observaciones),
                         ('Aprobado', 'Curso previo', 'Nota previa'))
        self.matricular(self.coord, nombre_curso_especialidad='')  # vaciarlo a propósito sí se guarda
        mat.refresh_from_db()
        self.assertEqual((mat.nombre_curso_especialidad, mat.observaciones), ('', 'Nota previa'))

    def test_guardar_solo_el_estado_conserva_lo_que_otra_persona_corrigio(self):
        MatriculaMatrizDocente.objects.create(
            persona=self.persona, competencia=self.comp, estado='En Curso', fecha_completado='2026-05-02',
            nombre_curso_especialidad='Línea uno\nLínea dos')
        # Dos formularios abiertos a la vez: uno corrige la especialidad y el otro, solo el estado.
        self.matricular(self.coord, nombre_curso_especialidad='Corregida', fecha_completado='2026-06-01')
        self.matricular(self.coord, estado='Pendiente')
        mat = MatriculaMatrizDocente.objects.get()
        self.assertEqual((mat.estado, str(mat.fecha_completado), mat.nombre_curso_especialidad),
                         ('Pendiente', '2026-06-01', 'Corregida'))

    def test_corregir_la_especialidad_conserva_sus_lineas(self):
        MatriculaMatrizDocente.objects.create(
            persona=self.persona, competencia=self.comp, nombre_curso_especialidad='Curso de Datos\nNivel 1')
        self.coord.refresh_from_db()
        self.client.force_login(self.coord)
        html = self.client.get(reverse('personas:matriz_docente')).content.decode()
        self.assertIn('data-especialidad="Curso de Datos\nNivel 1"', html)
        campo = re.search(r'<textarea[^>]* id="modal_especialidad"[^>]*>', html)  # un <input> uniría las líneas
        self.assertIsNotNone(campo)
        self.assertNotIn('maxlength', campo.group())  # el navegador recortaría en silencio lo pegado
        self.matricular(self.coord, nombre_curso_especialidad='Curso de Datos\r\nNivel 2')
        self.assertEqual(MatriculaMatrizDocente.objects.get().nombre_curso_especialidad, 'Curso de Datos\nNivel 2')
        # El máximo cuenta cada salto como un carácter; si sobra texto se rechaza sin tocar lo guardado.
        self.matricular(self.coord, nombre_curso_especialidad='x' * 200 + '\r\n' + 'y' * 49)
        self.assertEqual(len(MatriculaMatrizDocente.objects.get().nombre_curso_especialidad), 250)
        self.matricular(self.coord, nombre_curso_especialidad='z' * 251)
        self.assertTrue(MatriculaMatrizDocente.objects.get().nombre_curso_especialidad.startswith('x'))

    def test_el_formulario_envia_solo_lo_que_cambio(self):
        if shutil.which('node') is None:
            if os.environ.get('SIGECAP_EXIGIR_NODE') == '1':
                self.fail('Falta node: esta prueba ejecuta el JavaScript de la Matriz.')
            self.skipTest('node no está disponible')
        self.coord.refresh_from_db()
        self.client.force_login(self.coord)
        html = self.client.get(reverse('personas:matriz_docente')).content.decode()
        self.assertIn('onsubmit="enviarSoloCambios()"', html)
        inicio = html.rindex('<script>', 0, html.index('function abrirModalMatricula(')) + len('<script>')
        funciones = html[inicio:html.index('</script>', inicio)]
        programa = '''
            const campos = {};
            for (const id of ['modalMatricula', 'modal_persona_id', 'modal_competencia_id', 'modal_estado',
                              'modal_fecha'])
                campos[id] = {value: '', dataset: {}, style: {}, options: []};
            // Como un <textarea>: normaliza los saltos de línea al leer el valor.
            let texto = '';
            campos.modal_especialidad = {dataset: {}, get value() { return texto; },
                                         set value(v) { texto = v.replace(/\\r\\n?/g, '\\n'); }};
            let celda = {dataset: {estado: 'En Curso', fecha: '2026-05-02', especialidad: 'uno\\r\\ndos'}};
            globalThis.window = {addEventListener() {}};
            globalThis.document = {getElementById: id => campos[id], querySelector: () => celda};
            %s
            const enviados = () => { enviarSoloCambios();
                return ['estado', 'fecha', 'especialidad'].filter(c => !campos['modal_' + c].disabled).join(); };
            const casos = [];
            abrirModalMatricula('p', 'c'); campos.modal_estado.value = 'Aprobado'; casos.push(enviados());
            abrirModalMatricula('p', 'c'); campos.modal_especialidad.value = ''; casos.push(enviados());
            celda = null;
            abrirModalMatricula('p', 'd'); casos.push(enviados());
            abrirModalMatricula('p', 'd'); campos.modal_fecha.value = '2026-01-01'; casos.push(enviados());
            console.log(JSON.stringify(casos));
        ''' % funciones
        resultado = subprocess.run(['node', '-'], input=programa, capture_output=True, text=True,
                                   encoding='utf-8', timeout=30)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        self.assertEqual(json.loads(resultado.stdout), ['estado', 'especialidad', '', 'fecha'])

    def test_sin_permisos_403(self):
        self.client.force_login(User.objects.create_user('mt_nadie'))
        self.assertEqual(self.client.post(self.url, {}).status_code, 403)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_carrera_en_el_alta_no_crea_sin_permiso_de_alta(self):
        """Si otro proceso crea la matrícula entre la consulta y el alta, se trata como actualización."""
        MatriculaMatrizDocente.objects.create(persona=self.persona, competencia=self.comp, estado='Pendiente')
        original = MatriculaMatrizDocente.objects.select_for_update
        llamadas = []

        def select_for_update(*args, **kwargs):
            llamadas.append(1)
            if len(llamadas) == 1:  # la primera consulta no ve la fila creada «en paralelo»
                return MatriculaMatrizDocente.objects.none()
            return original(*args, **kwargs)

        with mock.patch.object(MatriculaMatrizDocente.objects, 'select_for_update', side_effect=select_for_update):
            self.assertEqual(self.matricular(self.solo_add).status_code, 403)
        self.assertEqual(MatriculaMatrizDocente.objects.get().estado, 'Pendiente')
        llamadas.clear()
        with mock.patch.object(MatriculaMatrizDocente.objects, 'select_for_update', side_effect=select_for_update):
            self.assertEqual(self.matricular(self.ambos).status_code, 302)
        self.assertEqual(MatriculaMatrizDocente.objects.count(), 1)
        self.assertEqual(MatriculaMatrizDocente.objects.get().estado, 'Aprobado')

    def test_entradas_no_validas_no_producen_500_ni_cambios(self):
        casos = (
            {'persona_id': 'no-uuid'}, {'competencia_id': 'xx'},
            {'persona_id': '00000000-0000-0000-0000-000000000000'},
            {'estado': 'Inventado'}, {'fecha_completado': '2026-99-99'}, {'fecha_completado': 'mañana'},
            {'nombre_curso_especialidad': 'x' * 251}, {'persona_id': ''},
        )
        for extra in casos:
            with self.subTest(extra=extra):
                self.assertEqual(self.matricular(self.ambos, **extra).status_code, 302)
        self.assertFalse(MatriculaMatrizDocente.objects.exists())

    def test_redireccion_solo_interna(self):
        self.client.force_login(self.ambos)
        matriz = reverse('personas:matriz_docente')
        datos = {'persona_id': self.persona.pk, 'competencia_id': self.comp.pk}
        externas = ('https://evil.example/phish', '//evil.example', 'javascript:alert(1)',
                    'http://evil.example', '\\\\evil.example', 'https:///evil.example', 'mailto:x@evil.example',
                    'data:text/html,x', ' https://evil.example')
        for referer in externas:
            with self.subTest(referer=referer):
                self.assertRedirects(self.client.post(self.url, datos, HTTP_REFERER=referer), matriz,
                                     fetch_redirect_response=False)
                self.assertRedirects(self.client.post(self.url, {**datos, 'next': referer}), matriz,
                                     fetch_redirect_response=False)
        self.assertRedirects(self.client.post(self.url, datos), matriz, fetch_redirect_response=False)
        interna = reverse('personas:ficha', args=[self.persona.pk])
        self.assertRedirects(self.client.post(self.url, datos, HTTP_REFERER=f'http://testserver{interna}'),
                             f'http://testserver{interna}', fetch_redirect_response=False)
        self.assertRedirects(self.client.post(self.url, {**datos, 'next': interna}), interna,
                             fetch_redirect_response=False)

    def test_en_https_no_acepta_retorno_http(self):
        self.client.force_login(self.ambos)
        datos = {'persona_id': self.persona.pk, 'competencia_id': self.comp.pk}
        response = self.client.post(self.url, datos, HTTP_REFERER='http://testserver/personas/', secure=True)
        self.assertRedirects(response, reverse('personas:matriz_docente'), fetch_redirect_response=False)
