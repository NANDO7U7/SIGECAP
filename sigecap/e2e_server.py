"""Start an isolated browser-test server. Never opens the application database."""
import os

os.environ['DJANGO_SETTINGS_MODULE'] = 'sigecap.e2e_settings'

import django
django.setup()

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command

assert settings.DATABASES['default']['NAME'] == 'file:sigecap-browser-tests?mode=memory&cache=shared'
passwords = {role: os.environ[f'SIGECAP_E2E_{role}_PASSWORD'] for role in ('ADMIN', 'PIF', 'COORD', 'CONSULTA')}
call_command('migrate', verbosity=0, interactive=False)
User = get_user_model()
User.objects.create_superuser('admin', password=passwords['ADMIN'])
pif = User.objects.create_user('ugb_pif', password=passwords['PIF'], is_staff=True)
pif.user_permissions.set(Permission.objects.filter(content_type__app_label__in=['capacitaciones', 'catalogos', 'personas']))
for username, role in (('coordinador', 'COORD'), ('consulta', 'CONSULTA')):
    user = User.objects.create_user(username, password=passwords[role])
    user.user_permissions.set(Permission.objects.filter(codename__startswith='view_'))
from apps.catalogos.models import AreaFormacion, Proyecto, TipoModalidad
from apps.capacitaciones.models import Capacitacion, Participacion
from apps.personas.models import Persona

area = AreaFormacion.objects.create(codigo='E2E', nombre='Especialidad')
taller = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
projects = [Proyecto.objects.create(codigo=code, nombre=f'Proyecto de pruebas {code}')
            for code in ('IGA004', 'IGA005', 'FOR002')]
course = Capacitacion.objects.create(
    codigo='E2E-001', nombre='Evento aislado de pruebas',
    area_formacion=area, tipo_modalidad=taller, proyecto=projects[0], estado='Finalizada',
    fecha_inicio='2026-01-01', fecha_fin='2026-01-01', horas_duracion=20,
)
Capacitacion.objects.create(
    codigo='E2E-002', nombre='Curso complementario de pruebas',
    area_formacion=area, tipo_modalidad=TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual'),
    estado='Planificada', fecha_inicio='2026-01-02', fecha_fin='2026-01-02',
)
Participacion.objects.create(capacitacion=course, persona=Persona.objects.create(
    codigo_empleado='E2E-ASIST', nombres='Participante', apellidos='Sintético',
))
call_command('runserver', '127.0.0.1:8091', use_reloader=False)
