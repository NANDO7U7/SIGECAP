"""Dashboard y Registrar docente con el diseño sencillo de la maqueta."""
from django.test import TestCase
from django.urls import reverse

from apps.personas.models import CompetenciaMatriz, MatriculaMatrizDocente

from . import test_dashboard


class Base(TestCase):
    # Mismos datos de prueba que el Dashboard, sin repetir sus pruebas.
    setUp, area, course, person = test_dashboard.DashboardTests.setUp, test_dashboard.DashboardTests.area, test_dashboard.DashboardTests.course, test_dashboard.DashboardTests.person


class DashboardSencilloTests(Base):
    def test_barras_por_mes_y_por_area_salen_del_valor_mayor(self):
        grande = self.area('GRANDE', 'Área grande')
        chica = self.area('CHICA', 'Área chica')
        for codigo in ('A1', 'A2'):
            self.course(codigo, area_formacion=grande, mes=3)
        self.course('B1', area_formacion=chica, mes=5)
        response = self.client.get('/')
        meses = response.context['meses']
        self.assertEqual((meses[2]['formaciones'], meses[2]['alto_f'], meses[4]['alto_f'], meses[0]['alto_f']),
                         (2, 100, 50, 0))
        self.assertEqual([(a['nombre'], a['total'], a['ancho']) for a in response.context['areas_barras']],
                         [('Área grande', 2, 100), ('Área chica', 1, 50)])
        html = response.content.decode()
        for fragmento in ('class="cifras"', 'Actividad por mes', 'data-ver-serie="participaciones"',
                          'Capacitaciones por área', 'class="lista-filas"', 'Ver como tabla'):
            self.assertIn(fragmento, html)
        self.assertNotIn('kpi-card', html)


class MatrizSencillaTests(Base):
    def test_celdas_con_etiquetas_de_color_y_avance(self):
        from django.contrib.auth import get_user_model
        admin = get_user_model().objects.create_superuser('matriz_admin')
        self.client.force_login(admin)
        persona = self.person()
        aprobada = CompetenciaMatriz.objects.create(codigo='C1', nombre='Competencia uno', categoria='Cat')
        CompetenciaMatriz.objects.create(codigo='C2', nombre='Competencia dos', categoria='Cat')
        MatriculaMatrizDocente.objects.create(persona=persona, competencia=aprobada, estado='Aprobado')
        html = self.client.get(reverse('personas:matriz_docente')).content.decode()
        self.assertIn('class="etiqueta c-verde"', html)
        self.assertIn('class="celda celda-vacia"', html)
        self.assertIn('50 %', html)
        self.assertIn('class="ventana"', html)
        self.assertNotIn('badge-finalizada', html)


class CalendarioSencilloTests(Base):
    def test_datos_del_calendario_van_escapados_y_con_lo_que_pide_la_lista(self):
        self.course('CAL1', mes=3)
        cap = self.course('CAL2', mes=4)
        cap.nombre = 'Curso </script><script>alert(1)</script>'
        cap.save()
        response = self.client.get(reverse('capacitaciones:calendario'))
        html = response.content.decode()
        self.assertNotIn('</script><script>alert(1)</script>', html)
        self.assertIn('<script id="calendario-eventos" type="application/json">', html)
        evento = next(e for e in response.context['eventos'] if e['id'] == str(cap.pk))
        self.assertEqual((evento['extendedProps']['nombre'], evento['extendedProps']['inicio']),
                         (cap.nombre, cap.fecha_inicio.isoformat()))
        for fragmento in ('data-este-mes', 'class="card filtros"', 'id="modalEvento" class="ventana"', 'Este mes'):
            self.assertIn(fragmento, html)
        # Quien solo consulta no ve el botón de duplicar.
        self.assertNotIn('modalBtnDuplicar', html)


class PortalSencilloTests(Base):
    def test_portal_con_avance_lista_y_competencias(self):
        from django.contrib.auth import get_user_model
        from apps.capacitaciones.models import Participacion
        self.client.force_login(get_user_model().objects.create_superuser('portal_admin'))
        persona = self.person()
        Participacion.objects.create(persona=persona, capacitacion=self.course('PORT1'))
        competencia = CompetenciaMatriz.objects.create(codigo='C1', nombre='Competencia uno', categoria='Cat')
        MatriculaMatrizDocente.objects.create(persona=persona, competencia=competencia, estado='En Curso')
        html = self.client.get(reverse('personas:portal_docente'), {'docente': persona.pk}).content.decode()
        for fragmento in ('class="pila"', 'horas este año', 'Le faltan', 'Sus capacitaciones', 'PORT1',
                          'Responder la encuesta', 'Avance en las competencias del PIF', 'En curso',
                          'Datos personales e institucionales', 'Descargar constancia'):
            self.assertIn(fragmento, html)
        self.assertNotIn('badge-', html)


class CostosSencillosTests(Base):
    def test_barras_por_capacitacion_y_saldo_excedido(self):
        from decimal import Decimal
        from django.contrib.auth import get_user_model
        from apps.catalogos.models import Proyecto
        from apps.costos.models import GastoCapacitacion, PresupuestoAnual
        self.client.force_login(get_user_model().objects.create_superuser('costos_admin'))
        proyecto = Proyecto.objects.create(codigo='P1', nombre='Proyecto')
        PresupuestoAnual.objects.create(anio=2026, proyecto=proyecto, monto_total_asignado=Decimal('100'))
        cara, barata = self.course('CARA'), self.course('BARATA')
        GastoCapacitacion.objects.create(capacitacion=cara, rubro='Inscripción / Honorarios',
                                         monto_ejecutado=Decimal('120'), estado='Ejecutado')
        GastoCapacitacion.objects.create(capacitacion=barata, rubro='Materiales y Didácticos',
                                         monto_ejecutado=Decimal('30'), estado='Ejecutado')
        response = self.client.get(reverse('costos:dashboard'))
        self.assertEqual([(c['capacitacion__codigo'], c['ancho']) for c in response.context['por_capacitacion']],
                         [('CARA', 100), ('BARATA', 25)])
        self.assertEqual(response.context['pct_usado'], 100)
        html = response.content.decode()
        for fragmento in ('class="cifras"', 'Excedido', '-$50.00', 'En qué se usa', 'Por tipo de gasto',
                          'Gastos registrados'):
            self.assertIn(fragmento, html)
        self.assertNotIn('kpi-card', html)


class PanelSencilloTests(Base):
    def test_secciones_con_etiquetas_visibles_y_ventanas(self):
        from django.contrib.auth import get_user_model
        self.client.force_login(get_user_model().objects.create_superuser('panel_admin'))
        self.area('AR1', 'Área visible')
        html = self.client.get(reverse('core:panel_administracion'), {'tab': 'catalogos', 'subtab': 'areas'}).content.decode()
        for fragmento in ('class="opciones"', 'aria-current="page">Listas del sistema', 'Área visible',
                          '<label for="nueva-area-nombre">', 'class="ventana"', 'class="ventana-caja"'):
            self.assertIn(fragmento, html)
        for viejo in ('data-table', 'admin-tab-btn', 'placeholder="Nombre del Área'):
            self.assertNotIn(viejo, html)
        for tab in ('usuarios', 'capacitaciones', 'auditoria'):
            with self.subTest(tab=tab):
                self.assertNotIn('data-table', self.client.get(reverse('core:panel_administracion'), {'tab': tab}).content.decode())


class PifEnFilasTests(Base):
    """Las pestañas Capacitaciones y Por docente del PIF se dibujan en filas, con los datos escapados."""

    def ejecutar(self, html, codigo):
        import json, shutil, subprocess
        from pathlib import Path
        from django.conf import settings
        from apps.capacitaciones.tests_8b_presupuesto import extraer_funcion
        if shutil.which('node') is None:
            self.skipTest('Node.js no está disponible.')
        dinero = (Path(settings.BASE_DIR) / 'static' / 'js' / 'money.js').read_text(encoding='utf-8')
        funciones = '\n'.join(extraer_funcion(html, n) for n in (
            'escapeHtml', 'fechaCorta', 'getFilteredCapacitaciones', 'renderCapacitaciones', 'renderParticipantes'))
        capacitaciones = [{
            'id': 'abc', 'nombre_evento': 'Curso <b>uno</b>', 'estado': 'Finalizada', 'fecha_inicio': '2024-12-16',
            'horario': '8:00 AM a 12:00 PM', 'horas_totales': 24, 'tipo': 'Taller', 'modalidad': 'Virtual',
            'unidades': ['Facultad de Ciencia'], 'codigo_proyecto': 'IGA004', 'area_pif': 'Especialidad',
            'codigo': 'CAP-1', 'total_invertido': 10, 'costo_publicado': 5, 'eliminable': False,
            'asistentes': [{'persona_id': 'p1', 'nombre': 'Ana', 'puesto': 'Docente', 'horas_acreditadas': 24}],
        }]
        programa = f"""
            const nodos = {{}};
            const elemento = id => (nodos[id] ||= {{ innerHTML: "", value: "", textContent: "", hijos: [],
                appendChild(h) {{ this.hijos.push(h.innerHTML); }} }});
            const document = {{ getElementById: elemento, createElement: () => ({{ setAttribute() {{}}, innerHTML: "" }}) }};
            const capacitaciones = {json.dumps(capacitaciones)};
            function canEdit() {{ return true; }} function canDelete() {{ return true; }}
            {dinero}
            {funciones}
            {codigo}
            process.stdout.write(JSON.stringify(nodos));
        """
        resultado = subprocess.run(['node', '-'], input=programa, capture_output=True, text=True,
                                   encoding='utf-8', timeout=60)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        return json.loads(resultado.stdout)

    def test_capacitaciones_y_docentes_en_filas(self):
        from django.contrib.auth import get_user_model
        self.client.force_login(get_user_model().objects.create_superuser('pif_filas'))
        html = self.client.get(reverse('capacitaciones:sistema_gestion')).content.decode()
        self.assertIn('id="capacitacionesTableBody" class="lista-filas pif-filas"', html)
        self.assertNotIn('pif-tabla', html)
        nodos = self.ejecutar(html, 'renderCapacitaciones(); renderParticipantes();')
        fila = nodos['capacitacionesTableBody']['hijos'][0]
        self.assertIn('Curso &lt;b&gt;uno&lt;/b&gt;', fila)
        for fragmento in ('pif-fila-datos', '24 h', 'IGA004', 'etiqueta c-verde', '1 participante', 'Editar'):
            self.assertIn(fragmento, fila)
        docente = nodos['participantesTableBody']['hijos'][0]
        self.assertIn('24 h acreditadas', docente)
        self.assertIn('de 24 h programadas', docente)


class CatalogosSencillosTests(Base):
    def test_listas_en_filas_y_altas_con_etiqueta(self):
        from django.contrib.auth import get_user_model
        from apps.catalogos.models import Facultad
        Facultad.objects.create(codigo='FX', nombre='Facultad dormida', activo=False)
        self.area('AR9', 'Área de catálogo')
        self.client.force_login(get_user_model().objects.create_superuser('cat_admin'))
        html = self.client.get(reverse('catalogos:administracion')).content.decode()
        for fragmento in ('class="opciones"', 'href="#cat-facultades"', 'Área de catálogo',
                          'Facultad dormida', 'class="etiqueta c-rosa">Inactiva', 'Agregar facultad',
                          'Agregar área', 'name="tipo_catalogo" value="facultad"', 'name="tipo_catalogo" value="area"'):
            self.assertIn(fragmento, html)
        for viejo in ('data-table', 'badge-finalizada', 'style="'):
            self.assertNotIn(viejo, html.split('<main')[-1] if '<main' in html else html)

    def test_lector_ve_las_listas_sin_formularios_de_alta(self):
        from django.contrib.auth import get_user_model
        from django.contrib.auth.models import Permission
        lector = get_user_model().objects.create_user('cat_lector', is_staff=True)
        lector.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='catalogos', codename__startswith='view_'))
        self.area('AR8', 'Área para leer')
        self.client.force_login(lector)
        response = self.client.get(reverse('catalogos:administracion'))
        self.assertContains(response, 'Área para leer')
        self.assertNotContains(response, 'Agregar área')
        self.assertNotContains(response, 'name="tipo_catalogo"')
