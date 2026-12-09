from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.capacitaciones.models import Capacitacion
from apps.catalogos.models import AreaFormacion, TipoModalidad
from apps.personas.models import Persona

from .codigos import (
    previsualizar_codigo_capacitacion,
    siguiente_codigo_capacitacion,
    siguiente_codigo_persona,
)
from .models import ContadorCodigo


class CodigosServicioTests(TestCase):
    """Pruebas del servicio centralizado de códigos basado en ContadorCodigo."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('admin_core_codigos')
        cls.area = AreaFormacion.objects.create(codigo='CORE-AREA', nombre='Área Core Códigos')
        cls.modalidad = TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual')

    def setUp(self):
        self.client.force_login(self.admin)

    def _crear_curso(self, codigo, fecha=date(2026, 6, 1)):
        return Capacitacion.objects.create(
            codigo=codigo,
            nombre=f'Curso {codigo}',
            area_formacion=self.area,
            tipo_modalidad=self.modalidad,
            fecha_inicio=fecha,
            fecha_fin=fecha,
        )

    def test_codigos_correlativos_por_anio_y_reinicio_al_cambiar_anio(self):
        self.assertEqual(siguiente_codigo_capacitacion(2026), 'CAP-2026-001')
        self.assertEqual(siguiente_codigo_capacitacion(2026), 'CAP-2026-002')
        self.assertEqual(siguiente_codigo_capacitacion(2027), 'CAP-2027-001')
        self.assertEqual(siguiente_codigo_capacitacion(2027), 'CAP-2027-002')
        self.assertEqual(siguiente_codigo_capacitacion(2026), 'CAP-2026-003')

        self.assertEqual(siguiente_codigo_persona(), 'DOC-0001')
        self.assertEqual(siguiente_codigo_persona(), 'DOC-0002')
        self.assertEqual(siguiente_codigo_persona(), 'DOC-0003')

        self.assertEqual(ContadorCodigo.objects.get(prefijo='CAP', anio=2026).ultimo_valor, 3)
        self.assertEqual(ContadorCodigo.objects.get(prefijo='CAP', anio=2027).ultimo_valor, 2)
        self.assertEqual(ContadorCodigo.objects.get(prefijo='DOC', anio=0).ultimo_valor, 3)

    def test_borrar_registro_y_crear_otro_no_choca(self):
        c1 = self._crear_curso(siguiente_codigo_capacitacion(2026))
        c2 = self._crear_curso(siguiente_codigo_capacitacion(2026))
        c3 = self._crear_curso(siguiente_codigo_capacitacion(2026))

        c2.delete()
        c3.delete()

        nuevo_codigo = siguiente_codigo_capacitacion(2026)
        self.assertEqual(nuevo_codigo, 'CAP-2026-004')
        c4 = self._crear_curso(nuevo_codigo)
        self.assertTrue(Capacitacion.objects.filter(pk=c1.pk).exists())
        self.assertTrue(Capacitacion.objects.filter(pk=c4.pk).exists())

        p1 = Persona.objects.create(codigo_empleado=siguiente_codigo_persona(), nombres='Ana', apellidos='Uno')
        p2 = Persona.objects.create(codigo_empleado=siguiente_codigo_persona(), nombres='Luis', apellidos='Dos')
        p2.delete()

        nuevo_doc = siguiente_codigo_persona()
        self.assertEqual(nuevo_doc, 'DOC-0003')
        p3 = Persona.objects.create(codigo_empleado=nuevo_doc, nombres='Sofía', apellidos='Tres')
        self.assertTrue(Persona.objects.filter(pk=p1.pk).exists())
        self.assertTrue(Persona.objects.filter(pk=p3.pk).exists())

    def test_previsualizar_y_formulario_crear_no_consumen_contador(self):
        anio_actual = timezone.now().year
        c1 = self._crear_curso(siguiente_codigo_capacitacion(anio_actual), fecha=date(anio_actual, 5, 1))
        valor_inicial = ContadorCodigo.objects.get(prefijo='CAP', anio=anio_actual).ultimo_valor
        self.assertEqual(valor_inicial, 1)

        esperado = f'CAP-{anio_actual}-002'
        self.assertEqual(previsualizar_codigo_capacitacion(anio_actual), esperado)
        self.assertEqual(previsualizar_codigo_capacitacion(anio_actual), esperado)

        for _ in range(3):
            resp_crear = self.client.get(reverse('capacitaciones:crear'))
            self.assertEqual(resp_crear.status_code, 200)
            self.assertEqual(resp_crear.context['next_code'], esperado)

            resp_dup = self.client.get(reverse('capacitaciones:duplicar', args=[c1.pk]))
            self.assertEqual(resp_dup.status_code, 200)
            self.assertEqual(resp_dup.context['nuevo_codigo'], esperado)

        self.assertEqual(
            ContadorCodigo.objects.get(prefijo='CAP', anio=anio_actual).ultimo_valor,
            1,
        )

    def test_servicio_bloquea_con_select_for_update_en_transaction_atomic(self):
        original_select = ContadorCodigo.objects.select_for_update
        llamadas = []

        def spy_select_for_update(*args, **kwargs):
            llamadas.append(connection.in_atomic_block)
            return original_select(*args, **kwargs)

        with patch.object(ContadorCodigo.objects, 'select_for_update', side_effect=spy_select_for_update):
            codigo = siguiente_codigo_capacitacion(2026)

        self.assertEqual(codigo, 'CAP-2026-001')
        self.assertEqual(llamadas, [True])


class MigracionContadoresTests(TransactionTestCase):
    """Comprueba que la migración 0004 inicializa contadores usando el máximo y no count()."""

    def test_migracion_datos_inicializa_con_maximo_y_no_con_count(self):
        executor = MigrationExecutor(connection)
        destino_final = executor.loader.graph.leaf_nodes()
        estado_previo = [
            node for node in destino_final if node[0] != 'core'
        ] + [('core', '0003_contadorcodigo')]

        try:
            executor.migrate(estado_previo)
            old_apps = executor.loader.project_state(estado_previo).apps
            Area = old_apps.get_model('catalogos', 'AreaFormacion')
            Tipo = old_apps.get_model('catalogos', 'TipoModalidad')
            Cap = old_apps.get_model('capacitaciones', 'Capacitacion')
            Pers = old_apps.get_model('personas', 'Persona')
            Contador = old_apps.get_model('core', 'ContadorCodigo')

            area = Area.objects.create(codigo='MIG-A', nombre='Área Migración')
            tipo = Tipo.objects.create(tipo='Curso', modalidad='Virtual')

            # Solo 2 cursos en 2025 pero máximo 7; solo 2 cursos en 2026 pero máximo 12.
            for cod, anio in (
                ('CAP-2025-002', 2025),
                ('CAP-2025-007', 2025),
                ('CAP-2026-001', 2026),
                ('CAP-2026-012', 2026),
                ('MANUAL-999', 2026),
            ):
                Cap.objects.create(
                    codigo=cod,
                    nombre=f'Curso {cod}',
                    area_formacion=area,
                    tipo_modalidad=tipo,
                    fecha_inicio=date(anio, 3, 1),
                    fecha_fin=date(anio, 3, 2),
                )

            # Solo 2 registros DOC- pero máximo 25 (e ignora EMP-0099).
            for emp in ('DOC-0003', 'DOC-0025', 'EMP-0099'):
                Pers.objects.create(codigo_empleado=emp, nombres='Test', apellidos=emp)

            Contador.objects.all().delete()

            executor = MigrationExecutor(connection)
            executor.migrate(destino_final)

            new_apps = executor.loader.project_state(destino_final).apps
            ContadorDespues = new_apps.get_model('core', 'ContadorCodigo')

            self.assertEqual(ContadorDespues.objects.get(prefijo='CAP', anio=2025).ultimo_valor, 7)
            self.assertEqual(ContadorDespues.objects.get(prefijo='CAP', anio=2026).ultimo_valor, 12)
            self.assertEqual(ContadorDespues.objects.get(prefijo='DOC', anio=0).ultimo_valor, 25)

            self.assertEqual(siguiente_codigo_capacitacion(2025), 'CAP-2025-008')
            self.assertEqual(siguiente_codigo_capacitacion(2026), 'CAP-2026-013')
            self.assertEqual(siguiente_codigo_persona(), 'DOC-0026')
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(destino_final)


class ConcurrenciaContadorCodigosTests(TransactionTestCase):
    """Pruebas multihilo verificando ausencia de colisiones concurrentes."""

    def test_dos_hilos_simultaneos_capacitacion_no_chocan(self):
        barrera = Barrier(2)

        def generar_con_barrera(_):
            close_old_connections()
            try:
                barrera.wait(timeout=10)
                return siguiente_codigo_capacitacion(2026)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            resultados = list(executor.map(generar_con_barrera, range(2)))

        self.assertEqual(set(resultados), {'CAP-2026-001', 'CAP-2026-002'})
        self.assertEqual(ContadorCodigo.objects.get(prefijo='CAP', anio=2026).ultimo_valor, 2)

    def test_dos_hilos_simultaneos_persona_no_chocan(self):
        barrera = Barrier(2)

        def generar_con_barrera(_):
            close_old_connections()
            try:
                barrera.wait(timeout=10)
                return siguiente_codigo_persona()
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            resultados = list(executor.map(generar_con_barrera, range(2)))

        self.assertEqual(set(resultados), {'DOC-0001', 'DOC-0002'})
        self.assertEqual(ContadorCodigo.objects.get(prefijo='DOC', anio=0).ultimo_valor, 2)
