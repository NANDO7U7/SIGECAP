"""Tarea 8b, decisión D13: la Consola PIF no inventa presupuestos de proyecto.

Se prueban el contrato del backend (proyectos_json) y la lógica real de renderPresupuesto,
extraída de la página renderizada y ejecutada con Node.js. En el CI es obligatoria
(SIGECAP_EXIGIR_NODE=1): sin Node.js falla en lugar de omitirse. En un equipo sin Node.js se
omite; Antigravity la verifica además en el navegador durante el QA.
"""
import json
import os
import re
import shutil
import subprocess
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad
from apps.costos.models import GastoCapacitacion

from .models import Capacitacion

RESPALDO_FICTICIO = re.compile(r'aprobado:\s*2000')


def extraer_funcion(html, nombre):
    """Texto de `function nombre(...) {...}` en el HTML, por equilibrio de llaves."""
    inicio = html.index(f'function {nombre}(')
    abierta = html.index('{', inicio)
    profundidad = 0
    for posicion in range(abierta, len(html)):
        if html[posicion] == '{':
            profundidad += 1
        elif html[posicion] == '}':
            profundidad -= 1
            if profundidad == 0:
                return html[inicio:posicion + 1]
    raise ValueError(nombre)


class PresupuestoConsolaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.proveedor = Proveedor.objects.create(nombre='No especificado')
        cls.positivo = Proyecto.objects.create(codigo='PRY-POS', nombre='Positivo', presupuesto_asignado=Decimal('5000'))
        cls.cero = Proyecto.objects.create(codigo='PRY-CERO', nombre='Cero', presupuesto_asignado=Decimal('0'))
        cls.inactivo = Proyecto.objects.create(codigo='PRY-INA', nombre='Inactivo', activo=False,
                                               presupuesto_asignado=Decimal('3000'))
        Proyecto.objects.create(codigo='PRY-OLD', nombre='Sin eventos', activo=False,
                                presupuesto_asignado=Decimal('9999'))
        for proyecto, gasto in ((cls.positivo, 1250), (cls.cero, 40), (cls.inactivo, 500)):
            cap = Capacitacion.objects.create(
                codigo=f'CAP-{proyecto.codigo}', nombre=proyecto.nombre, area_formacion=cls.area,
                tipo_modalidad=cls.modalidad, proveedor=cls.proveedor, proyecto=proyecto, horas_duracion=8,
                fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))
            GastoCapacitacion.objects.create(capacitacion=cap, rubro='Inscripción / Honorarios',
                                             monto_planificado=gasto, monto_ejecutado=gasto, estado='Ejecutado')
        cls.admin = User.objects.create_superuser('p_admin')
        cls.coord = User.objects.create_user('p_coord')
        cls.coord.groups.add(Group.objects.get(name='Coordinador de capacitación'))

    def consola(self, user):
        self.client.force_login(user)
        response = self.client.get(reverse('capacitaciones:sistema_gestion'), {'anio': 'todos'})
        self.assertEqual(response.status_code, 200)
        return response

    def test_sin_respaldo_ficticio_en_la_pagina(self):
        html = self.consola(self.admin).content.decode()
        self.assertIsNone(RESPALDO_FICTICIO.search(html))
        self.assertIn('aprobado: null', extraer_funcion(html, 'renderPresupuesto'))

    def test_contrato_del_backend_conserva_los_presupuestos_reales(self):
        proyectos = json.loads(self.consola(self.admin).context['proyectos_json'])
        self.assertEqual(proyectos, {
            'PRY-POS': {'nombre': 'Positivo', 'aprobado': 5000.0, 'activo': True},
            'PRY-CERO': {'nombre': 'Cero', 'aprobado': 0.0, 'activo': True},
            # Inactivo pero usado por un evento: conserva su presupuesto real.
            'PRY-INA': {'nombre': 'Inactivo', 'aprobado': 3000.0, 'activo': False},
        })

    def test_sin_autorizacion_financiera_no_se_envia_ningun_presupuesto(self):
        response = self.consola(self.coord)
        self.assertEqual(json.loads(response.context['proyectos_json']), {})
        self.assertNotIn('5000', response.context['proyectos_json'])

    def ejecutar_render(self, html, capacitaciones, proyectos, puede_ver):
        if shutil.which('node') is None:
            if os.environ.get('SIGECAP_EXIGIR_NODE') == '1':
                self.fail('SIGECAP_EXIGIR_NODE=1 y Node.js no está disponible.')
            self.skipTest('Node.js no está disponible: la lógica JavaScript se verifica en QA.')
        dinero = (Path(settings.BASE_DIR) / 'static' / 'js' / 'money.js').read_text(encoding='utf-8')
        funciones = '\n'.join(extraer_funcion(html, nombre)
                              for nombre in ('escapeHtml', 'resumenPresupuesto', 'tarjetaPresupuesto',
                                             'renderPresupuesto'))
        programa = f"""
            const contenedores = {{}};
            const document = {{ getElementById: id => (contenedores[id] ||= {{ innerHTML: "" }}) }};
            const capacitaciones = {json.dumps(capacitaciones)};
            const PROYECTOS_PRESUPUESTO = {json.dumps(proyectos)};
            function canViewCostos() {{ return {json.dumps(puede_ver)}; }}
            {dinero}
            {funciones}
            renderPresupuesto();
            process.stdout.write(JSON.stringify(Object.fromEntries(
              Object.entries(contenedores).map(([id, c]) => [id, c.innerHTML]))));
        """
        resultado = subprocess.run(['node', '-'], input=programa, capture_output=True, text=True,
                                   encoding='utf-8', timeout=60)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)  # sin errores JavaScript
        return json.loads(resultado.stdout)

    @staticmethod
    def tarjetas(html_proyectos):
        partes = re.split(r'<div class="border border-slate-200 rounded-xl p-3.5 bg-slate-50">', html_proyectos)
        return {re.search(r'<span>([^<]+)</span>', parte).group(1).split(' · ')[0]: parte for parte in partes[1:]}

    def test_logica_javascript_por_caso(self):
        html = self.consola(self.admin).content.decode()
        proyectos = {
            'PRY-POS': {'nombre': 'Positivo', 'aprobado': 5000.0, 'activo': True},
            'PRY-CERO': {'nombre': 'Cero', 'aprobado': 0.0, 'activo': True},
            'PRY-INA': {'nombre': 'Inactivo', 'aprobado': 3000.0, 'activo': False},
        }
        evento = lambda codigo, total: {'estado': 'Finalizada', 'codigo_proyecto': codigo, 'area_pif': 'Especialidad',
                                        'total_invertido': total, 'inv_honorarios': total}
        capacitaciones = [evento('PRY-POS', 1250), evento('PRY-CERO', 40), evento('PRY-INA', 500),
                          evento('PRY-NUEVO', 70), evento('', 30)]
        salida = self.ejecutar_render(html, capacitaciones, proyectos, puede_ver=True)
        todo = ' '.join(salida.values())
        for prohibido in ('NaN', 'Infinity', 'undefined', 'null', '2,000', '2000'):
            self.assertNotIn(prohibido, todo)
        tarjetas = self.tarjetas(salida['presupuestoProyectosContainer'])
        self.assertEqual(set(tarjetas), {'PRY-POS', 'PRY-CERO', 'PRY-INA', 'PRY-NUEVO', 'Sin proyecto asignado'})

        positivo = tarjetas['PRY-POS']
        self.assertIn('Monto aprobado: $5,000.00', positivo)
        self.assertIn('Disponible: $3,750.00', positivo)
        self.assertIn('Invertido: $1,250.00 (25%)', positivo)
        self.assertIn('width: 25%', positivo)

        cero = tarjetas['PRY-CERO']  # presupuesto real de cero: disponible real, sin porcentaje
        self.assertIn('Monto aprobado: $0.00', cero)
        self.assertIn('Disponible: -$40.00', cero)
        self.assertIn('Invertido: $40.00<', cero)
        self.assertNotIn('%', cero)

        inactivo = tarjetas['PRY-INA']  # inactivo con presupuesto real: no pasa a «no registrado»
        self.assertIn('Inactivo (inactivo)', inactivo)
        self.assertIn('Monto aprobado: $3,000.00', inactivo)
        self.assertIn('(17%)', inactivo)

        for codigo, nombre in (('PRY-NUEVO', 'Proyecto no registrado'), ('Sin proyecto asignado', 'Sin proyecto asignado')):
            with self.subTest(codigo=codigo):
                tarjeta = tarjetas[codigo]
                self.assertIn(nombre, tarjeta)
                self.assertIn('Monto aprobado: no registrado', tarjeta)
                self.assertNotIn('Disponible', tarjeta)
                self.assertNotIn('%', tarjeta)
        self.assertIn('Invertido: $70.00<', tarjetas['PRY-NUEVO'])
        self.assertIn('Invertido: $30.00<', tarjetas['Sin proyecto asignado'])

    def test_logica_javascript_sin_autorizacion_financiera(self):
        html = self.consola(self.coord).content.decode()
        capacitaciones = [{'estado': 'Finalizada', 'codigo_proyecto': 'PRY-POS', 'area_pif': 'Especialidad'},
                          {'estado': 'Finalizada', 'codigo_proyecto': '', 'area_pif': 'General'}]
        salida = self.ejecutar_render(html, capacitaciones, {}, puede_ver=False)
        self.assertEqual(set(salida.values()), {''})  # ni tarjetas, ni áreas, ni rubros
