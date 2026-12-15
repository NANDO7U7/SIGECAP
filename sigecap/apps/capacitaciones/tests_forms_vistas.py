from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.catalogos.models import AreaFormacion, Facultad, Proveedor, Proyecto, TipoModalidad
from apps.core.codigos import previsualizar_codigo_capacitacion
from apps.core.models import ContadorCodigo
from apps.personas.models import Persona

from .forms import CapacitacionForm, DuplicarCapacitacionForm, MENSAJE_ERROR_NUMERICO
from .models import Capacitacion, Participacion


def obtener_mensajes(response):
    return [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]


class CapacitacionesVistasCaracterizacionTests(TestCase):
    """Pruebas de caracterización para crear_capacitacion, editar_capacitacion y duplicar_capacitacion."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.perm_add = Permission.objects.get(
            content_type__app_label='capacitaciones', codename='add_capacitacion'
        )
        cls.perm_change = Permission.objects.get(
            content_type__app_label='capacitaciones', codename='change_capacitacion'
        )
        cls.perm_view = Permission.objects.get(
            content_type__app_label='capacitaciones', codename='view_capacitacion'
        )

        cls.usuario_sin_permisos = User.objects.create_user('cap_sin_permisos')
        cls.usuario_creador = User.objects.create_user('cap_creador')
        cls.usuario_creador.user_permissions.add(cls.perm_view, cls.perm_add)
        cls.usuario_editor = User.objects.create_user('cap_editor')
        cls.usuario_editor.user_permissions.add(cls.perm_view, cls.perm_change)

        cls.area = AreaFormacion.objects.create(codigo='CAR-AREA', nombre='Área Caracterización')
        cls.area_alt = AreaFormacion.objects.create(codigo='CAR-AREA2', nombre='Área Alternativa')
        cls.modalidad = TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual')
        cls.modalidad_alt = TipoModalidad.objects.create(tipo='Taller', modalidad='Presencial')
        cls.proveedor = Proveedor.objects.create(nombre='Proveedor Base')
        cls.proyecto = Proyecto.objects.create(codigo='PRY-CAR', nombre='Proyecto Base')
        cls.facultad_1 = Facultad.objects.create(codigo='FAC-1', nombre='Facultad Ingeniería')
        cls.facultad_2 = Facultad.objects.create(codigo='FAC-2', nombre='Facultad Ciencias')

        cls.base = Capacitacion.objects.create(
            codigo='CAP-2026-001',
            nombre='Curso Base',
            descripcion='Descripción inicial',
            area_formacion=cls.area,
            tipo_modalidad=cls.modalidad,
            proveedor=cls.proveedor,
            proyecto=cls.proyecto,
            horas_duracion=12,
            fecha_inicio=date(2026, 4, 10),
            fecha_fin=date(2026, 4, 12),
            estado='Planificada',
            lugar_o_enlace='Aula 1',
            cupo_maximo=25,
        )
        cls.base.facultades.add(cls.facultad_1)

    def _payload_crear(self, **extra):
        datos = {
            'codigo': '',
            'nombre': 'Taller de Innovación Docente',
            'descripcion': 'Contenido práctico',
            'area_formacion': str(self.area.pk),
            'tipo_modalidad': str(self.modalidad.pk),
            'proveedor': str(self.proveedor.pk),
            'proyecto': str(self.proyecto.pk),
            'horas_duracion': '16',
            'fecha_inicio': '2026-06-01',
            'fecha_fin': '2026-06-03',
            'estado': 'Planificada',
            'lugar_o_enlace': 'Campus Central',
            'cupo_maximo': '30',
            'facultades': [str(self.facultad_1.pk), str(self.facultad_2.pk)],
        }
        datos.update(extra)
        return datos

    def _payload_editar(self, cap=None, **extra):
        cap = cap or self.base
        datos = {
            'codigo': cap.codigo,
            'nombre': cap.nombre,
            'descripcion': cap.descripcion or '',
            'area_formacion': str(cap.area_formacion_id),
            'tipo_modalidad': str(cap.tipo_modalidad_id),
            'proveedor': str(cap.proveedor_id or ''),
            'proyecto': str(cap.proyecto_id or ''),
            'horas_duracion': str(cap.horas_duracion),
            'fecha_inicio': cap.fecha_inicio.isoformat(),
            'fecha_fin': cap.fecha_fin.isoformat(),
            'estado': cap.estado,
            'lugar_o_enlace': cap.lugar_o_enlace or '',
            'cupo_maximo': str(cap.cupo_maximo),
            'facultades': [str(f.pk) for f in cap.facultades.all()],
        }
        datos.update(extra)
        return datos

    # --- Permisos y autenticación ---

    def test_anonimo_redirige_a_login_en_las_tres_vistas(self):
        rutas = [
            reverse('capacitaciones:crear'),
            reverse('capacitaciones:editar', args=[self.base.pk]),
            reverse('capacitaciones:duplicar', args=[self.base.pk]),
        ]
        for url in rutas:
            with self.subTest(url=url):
                self.assertRedirects(
                    self.client.get(url),
                    f"{reverse('login')}?next={url}",
                    fetch_redirect_response=False,
                )

    def test_permisos_403_cruzados_en_crear_editar_y_duplicar(self):
        self.client.force_login(self.usuario_sin_permisos)
        for url in (
            reverse('capacitaciones:crear'),
            reverse('capacitaciones:editar', args=[self.base.pk]),
            reverse('capacitaciones:duplicar', args=[self.base.pk]),
        ):
            with self.subTest(usuario='sin_permisos', url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, {}).status_code, 403)

        # Con solo change_capacitacion no puede crear ni duplicar
        self.client.force_login(self.usuario_editor)
        for url in (
            reverse('capacitaciones:crear'),
            reverse('capacitaciones:duplicar', args=[self.base.pk]),
        ):
            with self.subTest(usuario='solo_change', url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, {}).status_code, 403)

        # Con solo add_capacitacion no puede editar
        self.client.force_login(self.usuario_creador)
        editar_url = reverse('capacitaciones:editar', args=[self.base.pk])
        self.assertEqual(self.client.get(editar_url).status_code, 403)
        self.assertEqual(self.client.post(editar_url, {}).status_code, 403)

    # --- crear_capacitacion ---

    def test_crear_get_muestra_csrf_y_sugiere_codigo_sin_consumir_contador(self):
        self.client.force_login(self.usuario_creador)
        anio = timezone.now().year
        response = self.client.get(reverse('capacitaciones:crear'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'csrfmiddlewaretoken')
        self.assertIn('next_code', response.context)
        self.assertFalse(ContadorCodigo.objects.filter(prefijo='CAP', anio=anio).exists())

    def test_crear_valido_genera_codigo_por_anio_guarda_facultades_y_muestra_exito(self):
        self.client.force_login(self.usuario_creador)
        payload = self._payload_crear(fecha_inicio='2027-02-10', fecha_fin='2027-02-12')
        response = self.client.post(reverse('capacitaciones:crear'), payload)

        creada = Capacitacion.objects.get(nombre='Taller de Innovación Docente')
        self.assertRedirects(
            response,
            reverse('capacitaciones:detalle', args=[creada.pk]),
            fetch_redirect_response=False,
        )
        self.assertEqual(creada.codigo, 'CAP-2027-001')
        self.assertEqual(ContadorCodigo.objects.get(prefijo='CAP', anio=2027).ultimo_valor, 1)
        self.assertEqual(set(creada.facultades.values_list('pk', flat=True)), {self.facultad_1.pk, self.facultad_2.pk})
        self.assertEqual(
            obtener_mensajes(response),
            [('success', "Capacitación 'Taller de Innovación Docente' registrada exitosamente.")],
        )

    def test_crear_campos_obligatorios_y_formato_fechas_invalidos(self):
        self.client.force_login(self.usuario_creador)
        casos = [
            ('sin_nombre', lambda d: d.pop('nombre')),
            ('area_vacia', lambda d: d.update(area_formacion='')),
            ('modalidad_vacia', lambda d: d.update(tipo_modalidad='')),
            ('fecha_inicio_vacia', lambda d: d.update(fecha_inicio='')),
            ('fecha_fin_invalida', lambda d: d.update(fecha_fin='fecha-invalida')),
        ]
        for caso, mutar in casos:
            with self.subTest(caso=caso):
                datos = self._payload_crear()
                mutar(datos)
                response = self.client.post(reverse('capacitaciones:crear'), datos)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(Capacitacion.objects.count(), 1)
                msgs = obtener_mensajes(response)
                self.assertTrue(msgs and msgs[0][0] == 'error')

    def test_crear_rechaza_fecha_fin_anterior_a_inicio(self):
        self.client.force_login(self.usuario_creador)
        payload = self._payload_crear(fecha_inicio='2026-08-10', fecha_fin='2026-08-05')
        response = self.client.post(reverse('capacitaciones:crear'), payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Capacitacion.objects.count(), 1)
        self.assertIn('fecha_fin', response.context['form'].errors)
        self.assertEqual(
            obtener_mensajes(response),
            [('error', 'La fecha de finalización no puede ser anterior a la fecha de inicio.')],
        )

    def test_crear_ignora_codigo_enviado_y_usa_servicio_de_codigos(self):
        self.client.force_login(self.usuario_creador)
        payload = self._payload_crear(codigo='MANUAL-NO-USAR', fecha_inicio='2026-06-01', fecha_fin='2026-06-03')
        response = self.client.post(reverse('capacitaciones:crear'), payload)
        self.assertEqual(response.status_code, 302)
        creada = Capacitacion.objects.get(nombre='Taller de Innovación Docente')
        self.assertEqual(creada.codigo, 'CAP-2026-002')

    # --- editar_capacitacion ---

    def test_editar_get_muestra_csrf_y_datos_actuales(self):
        self.client.force_login(self.usuario_editor)
        response = self.client.get(reverse('capacitaciones:editar', args=[self.base.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'csrfmiddlewaretoken')
        self.assertEqual(response.context['capacitacion'], self.base)
        self.assertEqual(response.context['next_code'], self.base.codigo)
        self.assertEqual(response.context['facultades_seleccionadas'], [self.facultad_1.pk])

    def test_editar_valido_actualiza_campos_opcionales_y_muestra_exito(self):
        self.client.force_login(self.usuario_editor)
        payload = self._payload_editar(
            nombre='Curso Base Actualizado',
            area_formacion=str(self.area_alt.pk),
            tipo_modalidad=str(self.modalidad_alt.pk),
            proveedor='',
            proyecto='',
            horas_duracion='20',
            estado='En Curso',
            facultades=[str(self.facultad_2.pk)],
        )
        response = self.client.post(reverse('capacitaciones:editar', args=[self.base.pk]), payload)
        self.assertRedirects(
            response,
            reverse('capacitaciones:detalle', args=[self.base.pk]),
            fetch_redirect_response=False,
        )
        self.base.refresh_from_db()
        self.assertEqual(self.base.nombre, 'Curso Base Actualizado')
        self.assertEqual(self.base.area_formacion, self.area_alt)
        self.assertEqual(self.base.tipo_modalidad, self.modalidad_alt)
        self.assertIsNone(self.base.proveedor)
        self.assertIsNone(self.base.proyecto)
        self.assertEqual(self.base.horas_duracion, 20)
        self.assertEqual(self.base.estado, 'En Curso')
        self.assertEqual(list(self.base.facultades.values_list('pk', flat=True)), [self.facultad_2.pk])
        self.assertEqual(
            obtener_mensajes(response),
            [('success', "Capacitación 'Curso Base Actualizado' actualizada exitosamente.")],
        )

    def test_editar_rechaza_horas_invalidas_fechas_y_horas_menores_a_acreditadas(self):
        persona = Persona.objects.create(codigo_empleado='DOC-ED-1', nombres='Ana', apellidos='Ruiz')
        part = Participacion.objects.create(capacitacion=self.base, persona=persona)
        part.estado_asistencia = 'Aprobó'
        part.estado_revision = Participacion.Revision.APROBADO
        part.horas_completadas = 10
        part.horas_acreditadas = 10
        part.revision_en = timezone.now()
        part.revision_por = self.usuario_editor
        part.save()
        self.client.force_login(self.usuario_editor)
        editar_url = reverse('capacitaciones:editar', args=[self.base.pk])

        resp_letras = self.client.post(editar_url, self._payload_editar(horas_duracion='abc'))
        self.assertEqual(resp_letras.status_code, 200)
        self.assertEqual(obtener_mensajes(resp_letras), [('error', 'Las horas y el cupo deben ser números enteros.')])

        resp_fecha = self.client.post(editar_url, self._payload_editar(fecha_fin='no-es-fecha'))
        self.assertEqual(resp_fecha.status_code, 200)
        self.assertTrue(obtener_mensajes(resp_fecha)[0][0] == 'error')

        resp_horas = self.client.post(editar_url, self._payload_editar(horas_duracion='5'))
        self.assertEqual(resp_horas.status_code, 200)
        self.assertIn('no puede ser menor', obtener_mensajes(resp_horas)[0][1])

        self.base.refresh_from_db()
        self.assertEqual(self.base.horas_duracion, 12)

    def test_editar_rechaza_fecha_fin_anterior_a_inicio(self):
        self.client.force_login(self.usuario_editor)
        response = self.client.post(
            reverse('capacitaciones:editar', args=[self.base.pk]),
            self._payload_editar(fecha_inicio='2026-04-15', fecha_fin='2026-04-10'),
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('fecha_fin', response.context['form'].errors)
        self.base.refresh_from_db()
        self.assertEqual(self.base.fecha_fin, date(2026, 4, 12))

    def test_editar_conserva_codigo_y_permite_vaciar_facultades(self):
        self.client.force_login(self.usuario_editor)
        response = self.client.post(
            reverse('capacitaciones:editar', args=[self.base.pk]),
            self._payload_editar(codigo='CAMBIO-NO-PERMITIDO', facultades=[]),
        )
        self.assertEqual(response.status_code, 302)
        self.base.refresh_from_db()
        self.assertEqual(self.base.codigo, 'CAP-2026-001')
        self.assertEqual(list(self.base.facultades.all()), [])

    # --- duplicar_capacitacion ---

    def test_duplicar_valido_crea_copia_con_codigo_nuevo_y_no_altera_original(self):
        self.client.force_login(self.usuario_creador)
        duplicar_url = reverse('capacitaciones:duplicar', args=[self.base.pk])

        get_resp = self.client.get(duplicar_url)
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, 'csrfmiddlewaretoken')
        self.assertEqual(get_resp.context['nuevo_codigo'], previsualizar_codigo_capacitacion())

        post_resp = self.client.post(
            duplicar_url,
            {
                'codigo': '',
                'nombre': 'Curso Base (Edición II)',
                'fecha_inicio': '2026-09-01',
                'fecha_fin': '2026-09-05',
            },
        )
        copia = Capacitacion.objects.get(nombre='Curso Base (Edición II)')
        self.assertRedirects(
            post_resp,
            reverse('capacitaciones:detalle', args=[copia.pk]),
            fetch_redirect_response=False,
        )
        self.assertEqual(copia.codigo, 'CAP-2026-002')
        self.assertNotEqual(copia.pk, self.base.pk)
        self.assertEqual(copia.estado, 'Planificada')
        self.assertEqual(copia.area_formacion, self.base.area_formacion)
        self.assertEqual(copia.tipo_modalidad, self.base.tipo_modalidad)
        self.assertEqual(copia.proveedor, self.base.proveedor)
        self.assertEqual(copia.proyecto, self.base.proyecto)
        self.assertEqual(copia.horas_duracion, self.base.horas_duracion)
        self.assertEqual(copia.cupo_maximo, self.base.cupo_maximo)
        self.assertEqual(list(copia.facultades.values_list('pk', flat=True)), [self.facultad_1.pk])
        self.assertEqual(
            obtener_mensajes(post_resp),
            [('success', "¡Capacitación duplicada exitosamente! Se ha creado 'Curso Base (Edición II)'.")],
        )

    def test_duplicar_rechaza_fechas_vacias_o_mal_formadas(self):
        self.client.force_login(self.usuario_creador)
        duplicar_url = reverse('capacitaciones:duplicar', args=[self.base.pk])
        for payload in (
            {'codigo': '', 'nombre': 'Copia', 'fecha_inicio': '', 'fecha_fin': '2026-09-05'},
            {'codigo': '', 'nombre': 'Copia', 'fecha_inicio': '2026-09-01', 'fecha_fin': 'invalida'},
        ):
            with self.subTest(payload=payload):
                response = self.client.post(duplicar_url, payload)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(Capacitacion.objects.count(), 1)
                self.assertTrue(obtener_mensajes(response)[0][0] == 'error')

    def test_duplicar_rechaza_fecha_fin_anterior_a_inicio_y_nombre_vacio(self):
        self.client.force_login(self.usuario_creador)
        duplicar_url = reverse('capacitaciones:duplicar', args=[self.base.pk])

        resp_fecha = self.client.post(
            duplicar_url,
            {
                'codigo': '',
                'nombre': 'Copia Fechas Invertidas',
                'fecha_inicio': '2026-10-10',
                'fecha_fin': '2026-10-05',
            },
        )
        self.assertEqual(resp_fecha.status_code, 200)
        self.assertIn('fecha_fin', resp_fecha.context['form'].errors)
        self.assertEqual(Capacitacion.objects.count(), 1)

        resp_nombre = self.client.post(
            duplicar_url,
            {
                'codigo': '',
                'nombre': '   ',
                'fecha_inicio': '2026-10-10',
                'fecha_fin': '2026-10-12',
            },
        )
        self.assertEqual(resp_nombre.status_code, 200)
        self.assertIn('nombre', resp_nombre.context['form'].errors)
        self.assertEqual(Capacitacion.objects.count(), 1)

    def test_duplicar_ignora_codigo_enviado_y_genera_nuevo_codigo(self):
        self.client.force_login(self.usuario_creador)
        response = self.client.post(
            reverse('capacitaciones:duplicar', args=[self.base.pk]),
            {
                'codigo': 'INTENTO-CLON',
                'nombre': 'Copia Con Código Nuevo',
                'fecha_inicio': '2027-03-01',
                'fecha_fin': '2027-03-02',
            },
        )
        self.assertEqual(response.status_code, 302)
        copia = Capacitacion.objects.get(nombre='Copia Con Código Nuevo')
        self.assertEqual(copia.codigo, 'CAP-2027-001')


class CapacitacionFormUnitTests(TestCase):
    """Pruebas unitarias de validaciones y exclusión de código en CapacitacionForm."""

    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='FRM-AREA', nombre='Área Form')
        cls.area_inactiva = AreaFormacion.objects.create(
            codigo='FRM-INACT', nombre='Área Inactiva', activo=False
        )
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Presencial')

    def _datos(self, **extra):
        datos = {
            'nombre': '  Seminario Django  ',
            'descripcion': '  Descripción  ',
            'area_formacion': str(self.area.pk),
            'tipo_modalidad': str(self.modalidad.pk),
            'horas_duracion': '10',
            'fecha_inicio': '2026-07-01',
            'fecha_fin': '2026-07-05',
            'estado': 'Planificada',
            'lugar_o_enlace': '  Aula 4  ',
            'cupo_maximo': '25',
        }
        datos.update(extra)
        return datos

    def test_excluye_codigo_y_limpia_textos_y_valores_positivos(self):
        form = CapacitacionForm(data=self._datos(codigo='INTENTO-MANUAL'))
        self.assertNotIn('codigo', form.fields)
        self.assertNotIn('codigo', DuplicarCapacitacionForm().fields)
        self.assertTrue(form.is_valid(), form.errors)
        cap = form.save()
        self.assertEqual(cap.codigo, 'CAP-2026-001')
        self.assertEqual(cap.nombre, 'Seminario Django')
        self.assertEqual(cap.descripcion, 'Descripción')
        self.assertEqual(cap.lugar_o_enlace, 'Aula 4')

    def test_validaciones_de_negocio_nombre_horas_cupo_y_fechas(self):
        casos = [
            ('nombre', {'nombre': '   '}, 'obligatorio'),
            ('horas_duracion', {'horas_duracion': '0'}, 'al menos 1 hora'),
            ('horas_duracion', {'horas_duracion': 'abc'}, MENSAJE_ERROR_NUMERICO),
            ('cupo_maximo', {'cupo_maximo': '0'}, 'al menos 1 participante'),
            ('cupo_maximo', {'cupo_maximo': 'xyz'}, MENSAJE_ERROR_NUMERICO),
            ('fecha_fin', {'fecha_inicio': '2026-07-10', 'fecha_fin': '2026-07-05'}, 'no puede ser anterior'),
        ]
        for campo, override, fragmento in casos:
            with self.subTest(campo=campo, override=override):
                form = CapacitacionForm(data=self._datos(**override))
                self.assertFalse(form.is_valid())
                self.assertIn(campo, form.errors)
                self.assertIn(fragmento, ' '.join(form.errors[campo]))

    def test_catalogos_activos_en_alta_y_conserva_inactivo_propio_al_editar(self):
        form_nuevo = CapacitacionForm()
        self.assertNotIn(self.area_inactiva, form_nuevo.fields['area_formacion'].queryset)

        cap = Capacitacion.objects.create(
            codigo='CAP-EDIT-INACT',
            nombre='Histórico',
            area_formacion=self.area_inactiva,
            tipo_modalidad=self.modalidad,
            fecha_inicio=date(2026, 2, 1),
            fecha_fin=date(2026, 2, 2),
        )
        form_edicion = CapacitacionForm(instance=cap)
        self.assertIn(self.area_inactiva, form_edicion.fields['area_formacion'].queryset)
        form_edicion_post = CapacitacionForm(
            data=self._datos(area_formacion=str(self.area_inactiva.pk)),
            instance=cap,
        )
        self.assertTrue(form_edicion_post.is_valid(), form_edicion_post.errors)
        actualizada = form_edicion_post.save()
        self.assertEqual(actualizada.codigo, 'CAP-EDIT-INACT')


class PlantillasErroresCapacitacionTests(TestCase):
    """Comprueba que crear_editar.html y duplicar.html muestran form.errors junto a cada campo."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.usuario = User.objects.create_user('tpl_cap_user')
        cls.usuario.user_permissions.add(
            Permission.objects.get(content_type__app_label='capacitaciones', codename='add_capacitacion'),
            Permission.objects.get(content_type__app_label='capacitaciones', codename='change_capacitacion'),
        )
        cls.area = AreaFormacion.objects.create(codigo='TPL-A', nombre='Área Plantilla')
        cls.modalidad = TipoModalidad.objects.create(tipo='Curso', modalidad='Híbrida')
        cls.facultad = Facultad.objects.create(codigo='TPL-F', nombre='Facultad Plantilla')
        cls.base = Capacitacion.objects.create(
            codigo='CAP-TPL-1',
            nombre='Curso Plantilla',
            area_formacion=cls.area,
            tipo_modalidad=cls.modalidad,
            horas_duracion=10,
            fecha_inicio=date(2026, 5, 1),
            fecha_fin=date(2026, 5, 2),
        )

    def setUp(self):
        self.client.force_login(self.usuario)

    def test_crear_editar_muestra_errores_por_campo_y_conserva_valores(self):
        resp_crear = self.client.post(
            reverse('capacitaciones:crear'),
            {
                'nombre': 'Taller Conservado',
                'area_formacion': str(self.area.pk),
                'tipo_modalidad': str(self.modalidad.pk),
                'horas_duracion': '0',
                'fecha_inicio': '2026-06-10',
                'fecha_fin': '2026-06-05',
                'estado': 'Planificada',
                'facultades': [str(self.facultad.pk)],
            },
        )
        self.assertEqual(resp_crear.status_code, 200)
        self.assertContains(resp_crear, 'csrfmiddlewaretoken')
        self.assertContains(resp_crear, 'class="field-errors"')
        self.assertContains(resp_crear, 'La duración debe ser de al menos 1 hora.')
        self.assertContains(resp_crear, 'La fecha de finalización no puede ser anterior a la fecha de inicio.')
        self.assertContains(resp_crear, 'value="Taller Conservado"')
        self.assertContains(resp_crear, f'<input type="checkbox" name="facultades" value="{self.facultad.pk}" checked>')

        persona = Persona.objects.create(codigo_empleado='DOC-TPL-1', nombres='Luis', apellidos='Paz')
        part = Participacion.objects.create(capacitacion=self.base, persona=persona)
        part.estado_asistencia = 'Aprobó'
        part.estado_revision = Participacion.Revision.APROBADO
        part.horas_completadas = 8
        part.horas_acreditadas = 8
        part.revision_en = timezone.now()
        part.revision_por = self.usuario
        part.save()

        resp_editar = self.client.post(
            reverse('capacitaciones:editar', args=[self.base.pk]),
            {
                'nombre': 'Curso Editado',
                'area_formacion': str(self.area.pk),
                'tipo_modalidad': str(self.modalidad.pk),
                'horas_duracion': '4',
                'fecha_inicio': '2026-05-01',
                'fecha_fin': '2026-05-02',
                'estado': 'Planificada',
            },
        )
        self.assertEqual(resp_editar.status_code, 200)
        self.assertContains(resp_editar, 'La duración no puede ser menor')
        self.assertContains(resp_editar, 'value="Curso Editado"')

    def test_duplicar_muestra_errores_junto_a_campos_y_conserva_entrada(self):
        response = self.client.post(
            reverse('capacitaciones:duplicar', args=[self.base.pk]),
            {
                'nombre': 'Edición Conservada',
                'fecha_inicio': '2026-11-10',
                'fecha_fin': '2026-11-05',
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'csrfmiddlewaretoken')
        self.assertContains(response, 'class="field-errors"')
        self.assertContains(response, 'La fecha de finalización no puede ser anterior a la fecha de inicio.')
        self.assertContains(response, 'value="Edición Conservada"')
        self.assertContains(response, 'value="2026-11-10"')


