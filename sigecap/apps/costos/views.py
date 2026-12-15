from django.contrib.auth.decorators import permission_required
from django.shortcuts import render
from django.db.models import Sum
from .models import PresupuestoAnual, GastoCapacitacion
from apps.capacitaciones.models import Capacitacion

@permission_required('costos.view_gastocapacitacion', raise_exception=True)
def dashboard_costos(request):
    """
    Control de Costos y Presupuesto de Formaciones (Inspirado en Prototipo Google Stitch).
    Calcula Presupuesto Asignado vs. Ejecutado y comparativa por rubros.
    """
    total_presupuesto = PresupuestoAnual.objects.aggregate(total=Sum('monto_total_asignado'))['total'] or 0
    total_planificado = GastoCapacitacion.objects.aggregate(total=Sum('monto_planificado'))['total'] or 0
    total_ejecutado = GastoCapacitacion.objects.filter(estado='Ejecutado').aggregate(total=Sum('monto_ejecutado'))['total'] or 0
    saldo_disponible = total_presupuesto - total_ejecutado

    # Gastos Recientes
    gastos = GastoCapacitacion.objects.select_related('capacitacion').order_by('-created_at')[:15]

    # Desglose por Rubros
    rubros_summary = GastoCapacitacion.objects.values('rubro').annotate(
        total_ejecutado=Sum('monto_ejecutado'),
        total_planificado=Sum('monto_planificado')
    ).order_by('-total_ejecutado')

    # Barras del diseño sencillo: cada ancho sale del valor mayor de su lista.
    rubros_summary = list(rubros_summary)
    mayor_rubro = max([r['total_ejecutado'] or 0 for r in rubros_summary] + [0])
    for r in rubros_summary:
        r['ancho'] = _ancho(r['total_ejecutado'], mayor_rubro)
    por_capacitacion = list(
        GastoCapacitacion.objects.filter(estado='Ejecutado')
        .values('capacitacion_id', 'capacitacion__codigo', 'capacitacion__nombre')
        .annotate(total=Sum('monto_ejecutado'))
        .order_by('-total', 'capacitacion__nombre')[:10]
    )
    mayor_cap = max([c['total'] or 0 for c in por_capacitacion] + [0])
    for c in por_capacitacion:
        c['ancho'] = _ancho(c['total'], mayor_cap)
    pct_usado = _ancho(total_ejecutado, total_presupuesto)

    context = {
        'por_capacitacion': por_capacitacion,
        'pct_usado': pct_usado,
        'excedido': saldo_disponible < 0,
        'total_presupuesto': total_presupuesto,
        'total_planificado': total_planificado,
        'total_ejecutado': total_ejecutado,
        'saldo_disponible': saldo_disponible,
        'gastos': gastos,
        'rubros_summary': rubros_summary,
    }
    return render(request, 'costos/presupuesto.html', context)


def _ancho(valor, mayor):
    """Porcentaje entero de 0 a 100 de una barra; sin valor mayor positivo, la barra queda vacía."""
    if not valor or not mayor or mayor <= 0 or valor <= 0:
        return 0
    return min(100, round(valor * 100 / mayor))
