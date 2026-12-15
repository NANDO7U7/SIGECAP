"""Auditoría de los PR #9 a #14, lote 2: «Terminó la formación» en Django Admin y al revertir 0005.

- Django Admin cambiaba el avance en la Matriz de un docente suspendido, que la Matriz web rechaza.
- Revertir personas/0005 borraba el historial de salidas pero dejaba a esas personas inactivas.
"""
from django.contrib import admin
from django.contrib.auth.models import User
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import RequestFactory, TestCase, TransactionTestCase
from django.urls import reverse

from apps.core.fabricas_pruebas import crear_catalogos, crear_persona

from .admin import MatriculaMatrizForm, MatriculaMatrizInline
from .formacion import cambiar_formacion
from .models import CambioFormacion, CompetenciaMatriz, MatriculaMatrizDocente, Persona

FIN, REGRESO = CambioFormacion.FIN, CambioFormacion.REGRESO


class AvanceDeSuspendidosEnAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.superusuario = User.objects.create_superuser('admin_matriz', password='Clave-de-prueba-2026')
        cls.competencia = CompetenciaMatriz.objects.create(codigo='ADM-COMP', nombre='Competencia admin',
                                                           categoria='Formación Integral')
        cls.suspendida = crear_persona(cls.catalogos)
        cls.activa = crear_persona(cls.catalogos)
        cls.matricula = MatriculaMatrizDocente.objects.create(
            persona=cls.suspendida, competencia=cls.competencia, estado='En Curso')
        cambiar_formacion(cls.suspendida.pk, FIN, cls.superusuario)
        cls.suspendida.refresh_from_db()

    def datos(self, **extra):
        datos = {'persona': str(self.suspendida.pk), 'competencia': str(self.competencia.pk), 'estado': 'En Curso',
                 'fecha_completado': '', 'nombre_curso_especialidad': '', 'observaciones': ''}
        datos.update(extra)
        return datos

    def test_la_pagina_de_matriculas_no_cambia_el_avance_de_un_suspendido(self):
        self.client.force_login(self.superusuario)
        url = reverse('admin:personas_matriculamatrizdocente_change', args=[self.matricula.pk])
        response = self.client.post(url, self.datos(estado='Aprobado'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'terminó la formación')
        self.matricula.refresh_from_db()
        self.assertEqual(self.matricula.estado, 'En Curso')

    def test_no_se_crea_ni_se_pasa_la_matricula_a_un_suspendido(self):
        otra = CompetenciaMatriz.objects.create(codigo='ADM-COMP-2', nombre='Otra', categoria='Formación Integral')
        nueva = MatriculaMatrizForm(self.datos(competencia=str(otra.pk), estado='Aprobado'))
        self.assertFalse(nueva.is_valid())
        de_activa = MatriculaMatrizDocente.objects.create(persona=self.activa, competencia=otra)
        mover = MatriculaMatrizForm(self.datos(competencia=str(otra.pk)), instance=de_activa)
        self.assertFalse(mover.is_valid())

    def test_tampoco_se_saca_la_matricula_de_un_suspendido(self):
        form = MatriculaMatrizForm(self.datos(persona=str(self.activa.pk)), instance=self.matricula)
        self.assertFalse(form.is_valid())
        self.assertIn('terminó la formación', str(form.non_field_errors()))

    def test_un_docente_activo_se_sigue_editando(self):
        otra = CompetenciaMatriz.objects.create(codigo='ADM-COMP-3', nombre='Activa', categoria='Formación Integral')
        form = MatriculaMatrizForm(self.datos(persona=str(self.activa.pk), competencia=str(otra.pk),
                                              estado='Aprobado'))
        self.assertTrue(form.is_valid(), form.errors)

    def formset(self, **fila):
        request = RequestFactory().get('/')
        request.user = self.superusuario
        FormSet = MatriculaMatrizInline(Persona, admin.site).get_formset(request, self.suspendida)
        prefijo = FormSet.get_default_prefix()
        datos = {f'{prefijo}-TOTAL_FORMS': '1', f'{prefijo}-INITIAL_FORMS': '1',
                 f'{prefijo}-MIN_NUM_FORMS': '0', f'{prefijo}-MAX_NUM_FORMS': '1000'}
        valores = {'id': str(self.matricula.pk), 'persona': str(self.suspendida.pk),
                   'competencia': str(self.competencia.pk), 'estado': 'En Curso', **fila}
        datos.update({f'{prefijo}-0-{campo}': valor for campo, valor in valores.items()})
        return FormSet(datos, instance=self.suspendida)

    def test_el_inline_de_la_ficha_bloquea_el_cambio_pero_no_la_fila_sin_tocar(self):
        self.assertTrue(self.formset().is_valid())  # se pueden seguir editando sus otros datos
        cambiada = self.formset(estado='Aprobado')
        self.assertFalse(cambiada.is_valid())
        self.assertIn('terminó la formación', str(cambiada.errors))

    # Auditoría de las correcciones: borrar también cambia el avance, y Django no valida las filas
    # marcadas para borrar ni la página de borrado.

    def test_el_inline_no_borra_la_matricula_de_un_suspendido(self):
        borrar = self.formset(DELETE='on')
        self.assertFalse(borrar.is_valid())
        self.assertIn('terminó la formación', str(borrar.non_form_errors()))
        self.assertTrue(MatriculaMatrizDocente.objects.filter(pk=self.matricula.pk).exists())

    def test_la_pagina_de_borrado_no_borra_la_matricula_de_un_suspendido(self):
        self.client.force_login(self.superusuario)
        url = reverse('admin:personas_matriculamatrizdocente_delete', args=[self.matricula.pk])
        self.assertEqual(self.client.post(url, {'post': 'yes'}).status_code, 403)
        self.assertTrue(MatriculaMatrizDocente.objects.filter(pk=self.matricula.pk).exists())

    def test_el_borrado_masivo_que_incluye_un_suspendido_no_borra_nada(self):
        de_activa = MatriculaMatrizDocente.objects.create(persona=self.activa, competencia=self.competencia)
        self.client.force_login(self.superusuario)
        response = self.client.post(reverse('admin:personas_matriculamatrizdocente_changelist'), {
            'action': 'delete_selected', 'post': 'yes',
            '_selected_action': [str(self.matricula.pk), str(de_activa.pk)]})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(MatriculaMatrizDocente.objects.filter(pk__in=[self.matricula.pk, de_activa.pk]).count(), 2)

    def test_la_matricula_de_un_activo_se_sigue_borrando(self):
        de_activa = MatriculaMatrizDocente.objects.create(persona=self.activa, competencia=self.competencia)
        self.client.force_login(self.superusuario)
        url = reverse('admin:personas_matriculamatrizdocente_delete', args=[de_activa.pk])
        self.assertEqual(self.client.post(url, {'post': 'yes'}).status_code, 302)
        self.assertFalse(MatriculaMatrizDocente.objects.filter(pk=de_activa.pk).exists())


class RevertirHistorialDeFormacionTests(TransactionTestCase):
    def test_revertir_0005_reactiva_a_quien_quedo_suspendido(self):
        catalogos = crear_catalogos()
        suspendida, regreso, inactiva_antes = (crear_persona(catalogos) for _ in range(3))
        cambiar_formacion(suspendida.pk, FIN, None)
        cambiar_formacion(regreso.pk, FIN, None)
        cambiar_formacion(regreso.pk, REGRESO, None)
        Persona.objects.filter(pk=inactiva_antes.pk).update(activo=False)  # inactiva sin usar la función

        executor = MigrationExecutor(connection)
        ultimas = executor.loader.graph.leaf_nodes()
        try:
            executor.migrate([('personas', '0004_competenciamatriz_comp_activo_orden_idx_and_more')])
            activos = dict(Persona.objects.values_list('pk', 'activo'))
        finally:
            MigrationExecutor(connection).migrate(ultimas)

        self.assertEqual((activos[suspendida.pk], activos[regreso.pk], activos[inactiva_antes.pk]),
                         (True, True, False))

    def test_revertir_solo_0006_no_reactiva_a_nadie(self):
        """Auditoría de las correcciones: volver a 0005 reactivaba aunque el historial siguiera."""
        suspendida = crear_persona(crear_catalogos())
        cambiar_formacion(suspendida.pk, FIN, None)

        executor = MigrationExecutor(connection)
        ultimas = executor.loader.graph.leaf_nodes()
        try:
            executor.migrate([('personas', '0005_cambio_formacion')])
            en_0005 = Persona.objects.get(pk=suspendida.pk).activo
        finally:
            MigrationExecutor(connection).migrate(ultimas)

        self.assertFalse(en_0005)
        suspendida.refresh_from_db()
        self.assertFalse(suspendida.activo)
        self.assertEqual(suspendida.cambios_formacion.first().tipo, FIN)
