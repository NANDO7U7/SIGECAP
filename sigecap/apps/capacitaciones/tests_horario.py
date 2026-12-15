"""Horario de las capacitaciones: sesiones, fecha de fin calculada, formulario, calendario y ficha."""
import json
from datetime import date, time

from django.contrib.auth.models import Permission, User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, TipoModalidad

from . import horario
from .forms import CapacitacionForm, DuplicarCapacitacionForm
from .models import Capacitacion


class SesionesTests(SimpleTestCase):
    def test_semanal_cada_siete_dias(self):
        # 20 horas de 8 en 8: tres sesiones, la última de 4.
        self.assertEqual(
            horario.sesiones(date(2026, 3, 2), 20, 8, horario.SEMANAL),
            [date(2026, 3, 2), date(2026, 3, 9), date(2026, 3, 16)],
        )

    def test_diaria_salta_fin_de_semana(self):
        # Empieza el jueves 5 de marzo de 2026: jueves, viernes, lunes y martes.
        self.assertEqual(
            horario.sesiones(date(2026, 3, 5), 16, 4, horario.DIARIA),
            [date(2026, 3, 5), date(2026, 3, 6), date(2026, 3, 9), date(2026, 3, 10)],
        )

    def test_sesion_no_dura_mas_que_las_horas_totales(self):
        self.assertEqual(horario.sesiones(date(2026, 3, 2), 3, 8, horario.DIARIA), [date(2026, 3, 2)])
        self.assertEqual(horario.horas_sesion(3, 8), 3)

    def test_texto(self):
        self.assertEqual(
            horario.texto(20, 8, horario.DIARIA, time(8, 0)),
            '3 sesiones diarias (2 de 8 horas y la última de 4 horas), de 8:00 a 16:00',
        )
        self.assertEqual(horario.texto(8, 4, horario.SEMANAL, time(13, 30)),
                         '2 sesiones semanales de 4 horas, de 13:30 a 17:30')
        self.assertEqual(horario.texto(2, 4, horario.SEMANAL, time(9, 0)), '1 sesión de 2 horas, de 9:00 a 11:00')

    def test_medianoche(self):
        self.assertTrue(horario.pasa_de_medianoche(time(20, 0), 5))
        self.assertFalse(horario.pasa_de_medianoche(time(20, 0), 4))


class HorarioBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='HOR-A', nombre='Área Horario')
        cls.modalidad = TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual Horario')
        cls.usuario = User.objects.create_user('horario_admin')
        cls.usuario.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='capacitaciones',
            codename__in=['add_capacitacion', 'change_capacitacion', 'view_capacitacion'],
        ))
        cls.lectora = User.objects.create_user('horario_lectora')
        cls.lectora.user_permissions.add(Permission.objects.get(codename='view_capacitacion'))

    def datos(self, **extra):
        datos = {
            'usa_horario': '1',
            'nombre': 'Microsoft Excel',
            'area_formacion': str(self.area.pk),
            'tipo_modalidad': str(self.modalidad.pk),
            'horas_duracion': '20',
            'fecha_inicio': '2026-03-02',
            'hora_inicio': '08:00',
            'frecuencia': horario.SEMANAL,
            'horas_por_sesion': '8',
            'estado': 'Planificada',
            'cupo_maximo': '30',
        }
        datos.update(extra)
        return {k: v for k, v in datos.items() if v is not None}

    def capacitacion(self, codigo='CAP-HOR-1', **extra):
        datos = dict(
            codigo=codigo, nombre='Curso con horario', area_formacion=self.area,
            tipo_modalidad=self.modalidad, horas_duracion=20,
            fecha_inicio=date(2026, 3, 5), fecha_fin=date(2026, 3, 9),
            hora_inicio=time(8, 0), frecuencia=horario.DIARIA, horas_por_sesion=8,
        )
        datos.update(extra)
        return Capacitacion.objects.create(**datos)


class FormularioHorarioTests(HorarioBase):
    def test_calcula_la_fecha_de_fin_sin_pedirla(self):
        form = CapacitacionForm(self.datos())
        self.assertTrue(form.is_valid(), form.errors)
        cap = form.save()
        self.assertEqual(cap.fecha_fin, date(2026, 3, 16))
        self.assertEqual((cap.hora_inicio, cap.frecuencia, cap.horas_por_sesion), (time(8, 0), 'Semanal', 8))

    def test_ignora_una_fecha_de_fin_enviada(self):
        form = CapacitacionForm(self.datos(fecha_fin='2030-01-01'))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['fecha_fin'], date(2026, 3, 16))

    def test_ajusta_horas_por_sesion_a_las_horas_totales(self):
        form = CapacitacionForm(self.datos(horas_duracion='3', horas_por_sesion='8'))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['horas_por_sesion'], 3)
        self.assertEqual(form.cleaned_data['fecha_fin'], date(2026, 3, 2))

    def test_campos_de_horario_obligatorios(self):
        form = CapacitacionForm(self.datos(hora_inicio='', frecuencia=None, horas_por_sesion=''))
        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors['hora_inicio'], ['Indique la hora de inicio.'])
        self.assertEqual(form.errors['frecuencia'], ['Elija si las sesiones son semanales o diarias.'])
        self.assertEqual(form.errors['horas_por_sesion'], ['Indique cuántas horas dura cada sesión.'])

    def test_rechaza_valores_fuera_de_rango(self):
        casos = [
            ({'horas_por_sesion': '13'}, 'horas_por_sesion', 'Cada sesión debe durar entre 1 y 12 horas.'),
            ({'horas_por_sesion': '0'}, 'horas_por_sesion', 'Cada sesión debe durar entre 1 y 12 horas.'),
            ({'hora_inicio': '20:00', 'horas_por_sesion': '6'}, 'horas_por_sesion',
             'La sesión terminaría después de la medianoche.'),
            ({'frecuencia': 'Mensual'}, 'frecuencia', 'La frecuencia debe ser semanal o diaria.'),
            ({'hora_inicio': '25:00'}, 'hora_inicio', 'Ingrese una hora de inicio válida, por ejemplo 08:00.'),
        ]
        for extra, campo, mensaje in casos:
            with self.subTest(extra=extra):
                form = CapacitacionForm(self.datos(**extra))
                self.assertFalse(form.is_valid())
                self.assertIn(mensaje, form.errors[campo])

    def test_envio_sin_horario_conserva_la_fecha_de_fin_manual(self):
        datos = self.datos(usa_horario=None, hora_inicio=None, frecuencia=None, horas_por_sesion=None)
        self.assertFalse(CapacitacionForm(datos).is_valid())
        form = CapacitacionForm({**datos, 'fecha_fin': '2026-03-20'})
        self.assertTrue(form.is_valid(), form.errors)
        cap = form.save()
        self.assertEqual(cap.fecha_fin, date(2026, 3, 20))
        self.assertFalse(cap.tiene_horario)
        self.assertEqual(cap.sesiones, [])

    def test_valores_iniciales(self):
        form = CapacitacionForm(initial={'horas_duracion': 20})
        self.assertEqual(form.initial['hora_inicio'], time(8, 0))
        self.assertEqual(form.initial['frecuencia'], 'Semanal')
        self.assertEqual(form.initial['horas_por_sesion'], 8)
        editar = CapacitacionForm(instance=self.capacitacion())
        self.assertEqual(editar.initial['frecuencia'], 'Diaria')

    def test_duplicar_pide_el_horario(self):
        form = DuplicarCapacitacionForm(instance=self.capacitacion())
        self.assertIn('frecuencia', form.fields)
        self.assertIn('hora_inicio', form.fields)
        self.assertFalse(form.fields['fecha_fin'].required)


class VistasHorarioTests(HorarioBase):
    def test_duplicar_copia_el_horario(self):
        original = self.capacitacion()
        self.client.force_login(self.usuario)
        url = reverse('capacitaciones:duplicar', args=[original.pk])
        pagina = self.client.get(url)
        self.assertContains(pagina, 'id="resumen-horario"')
        self.assertContains(pagina, 'value="08:00"')
        self.assertContains(pagina, 'value="Diaria" checked')
        self.assertContains(pagina, 'js/horario-capacitacion.js')
        self.assertNotContains(pagina, 'name="fecha_fin"')
        respuesta = self.client.post(url, {
            'usa_horario': '1', 'nombre': 'Curso con horario (copia)',
            'fecha_inicio': '2026-04-06', 'hora_inicio': '09:00',
            'frecuencia': horario.SEMANAL, 'horas_por_sesion': '4',
        })
        self.assertEqual(respuesta.status_code, 302)
        copia = Capacitacion.objects.get(nombre='Curso con horario (copia)')
        self.assertEqual(copia.hora_inicio, time(9, 0))
        self.assertEqual(copia.frecuencia, horario.SEMANAL)
        self.assertEqual(copia.horas_por_sesion, 4)
        self.assertEqual(copia.horas_duracion, 20)
        # 20 horas de 4 en 4, una vez por semana desde el lunes 6 de abril: 5 sesiones.
        self.assertEqual(copia.fecha_fin, date(2026, 5, 4))

    def test_crear_desde_la_pantalla(self):
        self.client.force_login(self.usuario)
        pagina = self.client.get(reverse('capacitaciones:crear'))
        self.assertContains(pagina, 'name="hora_inicio"')
        self.assertContains(pagina, 'id="resumen-horario"')
        self.assertContains(pagina, 'js/horario-capacitacion.js')
        self.assertNotContains(pagina, 'name="fecha_fin"')
        respuesta = self.client.post(reverse('capacitaciones:crear'), self.datos(frecuencia=horario.DIARIA))
        cap = Capacitacion.objects.get(nombre='Microsoft Excel')
        self.assertRedirects(respuesta, reverse('capacitaciones:detalle', args=[cap.pk]), fetch_redirect_response=False)
        self.assertEqual(cap.fecha_fin, date(2026, 3, 4))  # lunes, martes y miércoles

    def test_editar_recalcula_la_fecha_de_fin(self):
        cap = self.capacitacion()
        self.client.force_login(self.usuario)
        datos = self.datos(nombre=cap.nombre, fecha_inicio='2026-03-05', horas_por_sesion='4',
                           frecuencia=horario.DIARIA)
        respuesta = self.client.post(reverse('capacitaciones:editar', args=[cap.pk]), datos)
        self.assertEqual(respuesta.status_code, 302)
        cap.refresh_from_db()
        # 20 horas de 4 en 4 desde el jueves 5: jueves, viernes, lunes, martes y miércoles.
        self.assertEqual(cap.fecha_fin, date(2026, 3, 11))
        self.assertEqual(cap.horas_por_sesion, 4)

    def historica(self):
        """Capacitación guardada antes del horario: 8 horas repartidas del lunes al miércoles."""
        return self.capacitacion(
            codigo='CAP-HOR-HIST', nombre='Curso histórico', horas_duracion=8,
            fecha_inicio=date(2025, 3, 3), fecha_fin=date(2025, 3, 5),
            hora_inicio=None, frecuencia='', horas_por_sesion=None,
        )

    def datos_historica(self, **extra):
        # Lo que envía el navegador con el horario vacío (la frecuencia no marcada no se envía).
        campos = dict(nombre='Curso histórico corregido', horas_duracion='8', fecha_inicio='2025-03-03',
                      fecha_fin='2025-03-05', hora_inicio='', frecuencia=None, horas_por_sesion='')
        return self.datos(**{**campos, **extra})

    def test_editar_una_historica_sin_horario_no_le_pone_uno(self):
        """Auditoría PR #9: antes se precargaba 08:00 semanal y al guardar se movía la fecha de fin."""
        cap = self.historica()
        form = CapacitacionForm(instance=cap)
        self.assertTrue(form.horario_opcional)
        self.assertEqual((form.initial['hora_inicio'], form.initial['frecuencia'], form.initial['horas_por_sesion']),
                         (None, '', None))
        self.client.force_login(self.usuario)
        pagina = self.client.get(reverse('capacitaciones:editar', args=[cap.pk]))
        self.assertContains(pagina, 'name="fecha_fin" value="2025-03-05"')
        self.assertContains(pagina, 'id="hora_inicio" name="hora_inicio" step="300" value=""')
        self.assertNotContains(pagina, 'name="horas_por_sesion" required')
        self.assertNotContains(pagina, 'value="Semanal" checked')
        self.assertNotContains(pagina, 'value="Diaria" checked')

        respuesta = self.client.post(reverse('capacitaciones:editar', args=[cap.pk]), self.datos_historica())

        self.assertEqual(respuesta.status_code, 302)
        cap.refresh_from_db()
        self.assertEqual(cap.nombre, 'Curso histórico corregido')
        self.assertEqual((cap.fecha_inicio, cap.fecha_fin), (date(2025, 3, 3), date(2025, 3, 5)))
        self.assertFalse(cap.tiene_horario)

    def test_editar_una_historica_puede_agregarle_horario(self):
        cap = self.historica()
        self.client.force_login(self.usuario)
        datos = self.datos_historica()
        datos.update(hora_inicio='08:00', frecuencia=horario.DIARIA, horas_por_sesion='4')
        respuesta = self.client.post(reverse('capacitaciones:editar', args=[cap.pk]), datos)
        self.assertEqual(respuesta.status_code, 302)
        cap.refresh_from_db()
        self.assertTrue(cap.tiene_horario)
        self.assertEqual(cap.fecha_fin, date(2025, 3, 4))  # 8 horas de 4 en 4: lunes y martes

    def test_una_historica_con_solo_la_frecuencia_se_edita_sin_horario(self):
        """Auditoría de las correcciones: con solo «Semanal» guardado no dejaba guardar otro dato."""
        cap = self.historica()
        type(cap).objects.filter(pk=cap.pk).update(frecuencia=horario.SEMANAL, hora_inicio=time(8, 0))
        cap.refresh_from_db()
        self.assertFalse(cap.tiene_horario)
        self.client.force_login(self.usuario)
        pagina = self.client.get(reverse('capacitaciones:editar', args=[cap.pk]))
        self.assertNotContains(pagina, 'value="Semanal" checked')
        self.assertContains(pagina, '<input type="radio" name="frecuencia" value="" checked>')
        self.assertContains(pagina, 'id="hora_inicio" name="hora_inicio" step="300" value=""')

        # Lo que envía el navegador con «Sin horario» marcado (aunque quede una hora escrita).
        respuesta = self.client.post(reverse('capacitaciones:editar', args=[cap.pk]),
                                     self.datos_historica(frecuencia='', hora_inicio='09:00'))
        self.assertEqual(respuesta.status_code, 302)
        cap.refresh_from_db()
        self.assertEqual(cap.nombre, 'Curso histórico corregido')
        self.assertEqual(cap.fecha_fin, date(2025, 3, 5))
        self.assertEqual((cap.hora_inicio, cap.frecuencia, cap.horas_por_sesion), (None, '', None))

    def test_editar_una_historica_con_horario_a_medias_lo_pide_completo(self):
        cap = self.historica()
        self.client.force_login(self.usuario)
        respuesta = self.client.post(reverse('capacitaciones:editar', args=[cap.pk]),
                                     self.datos_historica(hora_inicio='08:00'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn('Indique cuántas horas dura cada sesión.', respuesta.context['form'].errors['horas_por_sesion'])
        cap.refresh_from_db()
        self.assertEqual(cap.fecha_fin, date(2025, 3, 5))

    def test_ficha_muestra_el_horario(self):
        cap = self.capacitacion()
        self.client.force_login(self.lectora)
        respuesta = self.client.get(reverse('capacitaciones:detalle', args=[cap.pk]))
        self.assertContains(respuesta, '3 sesiones diarias (2 de 8 horas y la última de 4 horas), de 8:00 a 16:00')

    def test_calendario_marca_cada_sesion(self):
        cap = self.capacitacion()
        sin_horario = self.capacitacion(codigo='CAP-HOR-2', hora_inicio=None, frecuencia='', horas_por_sesion=None,
                                        fecha_inicio=date(2026, 3, 2), fecha_fin=date(2026, 3, 3))
        self.client.force_login(self.lectora)
        respuesta = self.client.get(reverse('capacitaciones:calendario'))
        self.assertEqual(respuesta.context['total_eventos'], 2)
        eventos = json.loads(respuesta.context['eventos_json'])
        sesiones = [e for e in eventos if e['id'] == str(cap.pk)]
        self.assertEqual(
            [(e['start'], e['end']) for e in sesiones],
            [('2026-03-05T08:00:00', '2026-03-05T16:00:00'),
             ('2026-03-06T08:00:00', '2026-03-06T16:00:00'),
             ('2026-03-09T08:00:00', '2026-03-09T12:00:00')],
        )
        self.assertTrue(all(e['groupId'] == str(cap.pk) for e in sesiones))
        bloque = [e for e in eventos if e['id'] == str(sin_horario.pk)]
        self.assertEqual([(e['start'], e['end']) for e in bloque], [('2026-03-02', '2026-03-04')])

    def test_permisos_sin_cambios(self):
        url = reverse('capacitaciones:crear')
        self.assertEqual(self.client.post(url, self.datos()).status_code, 302)  # anónimo: al login
        self.client.force_login(self.lectora)
        self.assertEqual(self.client.post(url, self.datos()).status_code, 403)
        self.assertFalse(Capacitacion.objects.filter(nombre='Microsoft Excel').exists())
