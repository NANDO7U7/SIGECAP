"""Usuarios creados desde el panel web: cada rol recibe los grupos que le dan permisos.

Antes el formulario solo marcaba is_staff/is_superuser y no asignaba grupos, así que todos
menos el superusuario entraban sin ver nada.
"""
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from . import roles_usuario

CLAVE = 'Clave-de-prueba-roles-2026'
TAREAS = {
    'ADMIN': ['Registrar capacitación', 'Inscribir docentes', 'Subir evidencias', 'Sacar reporte'],
    'ADMINISTRADOR': ['Registrar capacitación', 'Inscribir docentes', 'Subir evidencias', 'Sacar reporte'],
    'COORDINADOR': ['Registrar capacitación', 'Inscribir docentes', 'Subir evidencias', 'Sacar reporte'],
    'CONSULTA': ['Ver capacitaciones', 'Ver docentes', 'Ver calendario', 'Sacar reporte'],
    'CONSULTA_COSTOS': ['Ver capacitaciones', 'Ver docentes', 'Ver calendario', 'Sacar reporte', 'Ver costos'],
}
GRUPOS = {
    'ADMIN': set(),
    'ADMINISTRADOR': {'Administrador'},
    'COORDINADOR': {'Coordinador de capacitación'},
    'CONSULTA': {'Consulta'},
    'CONSULTA_COSTOS': {'Consulta', 'Consulta financiera'},
}


class UsuariosDesdeElPanelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superusuario = User.objects.create_superuser('jefe', password=CLAVE)

    def setUp(self):
        self.client.force_login(self.superusuario)

    def crear(self, username, rol, **extra):
        return self.client.post(reverse('core:usuario_crud', args=['crear']), {
            'username': username, 'password': CLAVE, 'first_name': 'Maria', 'last_name': 'Gomez', 'rol': rol,
            **extra}, follow=True)

    def tareas(self, usuario):
        self.client.force_login(usuario)
        response = self.client.get(reverse('core:inicio'))
        self.assertEqual(response.status_code, 200)
        return [tarea['titulo'] for tarea in response.context['tareas']]

    def test_cada_rol_creado_desde_el_panel_ve_lo_suyo(self):
        for rol in roles_usuario.ROLES:
            with self.subTest(rol=rol):
                self.client.force_login(self.superusuario)
                self.crear(f'u_{rol.lower()}', rol)
                usuario = User.objects.get(username=f'u_{rol.lower()}')
                self.assertEqual(set(usuario.groups.values_list('name', flat=True)), GRUPOS[rol])
                self.assertEqual(usuario.is_superuser, rol == 'ADMIN')
                self.assertEqual(usuario.is_staff, rol in {'ADMIN', 'ADMINISTRADOR', 'COORDINADOR'})
                self.assertEqual(self.tareas(usuario), TAREAS[rol])
                self.assertEqual(self.client.get(reverse('capacitaciones:lista_clasica')).status_code, 200)
                self.assertEqual(self.client.get(reverse('costos:dashboard')).status_code,
                                 200 if rol in {'ADMIN', 'ADMINISTRADOR', 'CONSULTA_COSTOS'} else 403)
                self.assertEqual(usuario.has_perm('capacitaciones.add_capacitacion'),
                                 rol in {'ADMIN', 'ADMINISTRADOR', 'COORDINADOR'})

    def test_sin_rol_o_con_un_rol_viejo_no_se_crea(self):
        for rol in ('', 'UGB_PIF', 'Registro de asistencia'):
            with self.subTest(rol=rol):
                response = self.crear('sin_rol', rol)
                self.assertFalse(User.objects.filter(username='sin_rol').exists())
                self.assertContains(response, 'Elige un rol')

    def test_si_falta_el_grupo_no_queda_un_usuario_a_medias(self):
        Group.objects.filter(name='Consulta').delete()
        response = self.crear('a_medias', 'CONSULTA')
        self.assertFalse(User.objects.filter(username='a_medias').exists())
        self.assertContains(response, 'Falta el grupo Consulta')

    def test_editar_cambia_el_rol_y_conserva_otros_grupos(self):
        self.crear('cambia', 'CONSULTA_COSTOS')
        usuario = User.objects.get(username='cambia')
        ajeno = Group.objects.create(name='Grupo ajeno')
        usuario.groups.add(ajeno)
        url = reverse('core:usuario_crud', args=['editar'])
        datos = {'user_id': usuario.pk, 'first_name': 'Maria', 'last_name': 'Gomez', 'is_active': 'on'}

        self.client.post(url, {**datos, 'rol': 'COORDINADOR'})
        usuario.refresh_from_db()
        self.assertEqual(set(usuario.groups.values_list('name', flat=True)),
                         {'Coordinador de capacitación', 'Grupo ajeno'})
        self.assertTrue(usuario.is_staff)

        self.client.post(url, {**datos, 'rol': ''})  # «Dejar el rol como está»
        usuario.refresh_from_db()
        self.assertEqual(roles_usuario.rol_de(usuario), 'COORDINADOR')

        self.client.post(url, {**datos, 'rol': 'CONSULTA'})
        usuario.refresh_from_db()
        self.assertEqual(roles_usuario.rol_de(usuario), 'CONSULTA')
        self.assertFalse(usuario.is_staff)

    def test_editar_sin_cambiar_el_rol_no_toca_los_privilegios(self):
        """Auditoría PR #11: el formulario reenvía el rol preseleccionado al corregir otro dato."""
        coordinador = User.objects.create_user('coord_sin_staff', email='viejo@ugb.edu.sv')
        coordinador.groups.add(Group.objects.get(name='Coordinador de capacitación'),
                               Group.objects.get(name='Consulta financiera'))
        self.assertEqual(roles_usuario.rol_de(coordinador), 'COORDINADOR')
        self.assertFalse(coordinador.is_staff)

        self.client.post(reverse('core:usuario_crud', args=['editar']), {
            'user_id': coordinador.pk, 'email': 'nuevo@ugb.edu.sv', 'is_active': 'on', 'rol': 'COORDINADOR'})

        coordinador.refresh_from_db()
        self.assertEqual(coordinador.email, 'nuevo@ugb.edu.sv')
        self.assertFalse(coordinador.is_staff)
        self.assertFalse(coordinador.is_superuser)
        self.assertEqual(set(coordinador.groups.values_list('name', flat=True)),
                         {'Coordinador de capacitación', 'Consulta financiera'})

    def test_un_formulario_viejo_no_restaura_el_rol_que_otro_cambio(self):
        """Auditoría de las correcciones: el formulario abierto antes reenviaba el rol anterior."""
        self.crear('cambiado', 'ADMINISTRADOR')
        usuario = User.objects.get(username='cambiado')
        url = reverse('core:usuario_crud', args=['editar'])
        roles_usuario.aplicar_rol(usuario, 'CONSULTA')  # otro superusuario lo baja mientras tanto

        # Sin tocar el selector: se guarda el correo y el rol sigue siendo el nuevo.
        self.client.post(url, {'user_id': usuario.pk, 'email': 'nuevo@ugb.edu.sv', 'is_active': 'on',
                               'rol': 'ADMINISTRADOR', 'rol_original': 'ADMINISTRADOR'})
        usuario.refresh_from_db()
        self.assertEqual(usuario.email, 'nuevo@ugb.edu.sv')
        self.assertEqual(roles_usuario.rol_de(usuario), 'CONSULTA')
        self.assertFalse(usuario.is_staff)

        # Tocando el selector: no se guarda nada y se avisa.
        response = self.client.post(url, {'user_id': usuario.pk, 'email': 'otro@ugb.edu.sv', 'is_active': 'on',
                                          'rol': 'COORDINADOR', 'rol_original': 'ADMINISTRADOR'}, follow=True)
        self.assertContains(response, 'cambió mientras lo editabas')
        usuario.refresh_from_db()
        self.assertEqual(usuario.email, 'nuevo@ugb.edu.sv')
        self.assertEqual(roles_usuario.rol_de(usuario), 'CONSULTA')

        # Con el formulario al día, el cambio de rol se aplica.
        self.client.post(url, {'user_id': usuario.pk, 'is_active': 'on', 'rol': 'COORDINADOR',
                               'rol_original': 'CONSULTA'})
        usuario.refresh_from_db()
        self.assertEqual(roles_usuario.rol_de(usuario), 'COORDINADOR')

    def test_el_formulario_de_edicion_lleva_el_rol_original(self):
        html = self.client.get(reverse('core:panel_administracion') + '?tab=usuarios').content.decode()
        self.assertIn('name="rol_original" id="editUserRolOriginal"', html)
        self.assertIn("getElementById('editUserRolOriginal').value = selectorRol.value", html)

    def test_no_puede_quitarse_su_propio_superusuario(self):
        self.client.post(reverse('core:usuario_crud', args=['editar']), {
            'user_id': self.superusuario.pk, 'is_active': 'on', 'rol': 'CONSULTA'})
        self.superusuario.refresh_from_db()
        self.assertTrue(self.superusuario.is_superuser)

    def test_el_panel_muestra_el_rol_real_y_las_opciones(self):
        self.crear('con_costos', 'CONSULTA_COSTOS')
        User.objects.create_user('sin_grupo')
        html = self.client.get(reverse('core:panel_administracion') + '?tab=usuarios').content.decode()
        self.assertIn('Consulta con costos', html)
        self.assertIn('Sin rol · no ve nada', html)
        self.assertIn("'CONSULTA_COSTOS'", html)
        self.assertNotIn('UGB_PIF', html)
        for valor in roles_usuario.ROLES:
            self.assertIn(f'<option value="{valor}">', html)
