from django.contrib.auth.decorators import permission_required
import os
import io
import re
from datetime import date, datetime
from xml.sax.saxutils import escape
from django.shortcuts import render, get_object_or_404, redirect
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum, Avg
from django.db.models.functions import Coalesce
from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.conf import settings
from django.core import signing

from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable, KeepTogether
from reportlab.lib.units import inch

from .formacion import cambiar_formacion, comprobar_avance, fin_de_formacion
from .registro import registrar_persona, siguiente_codigo
from .forms import PersonaForm
from .models import CambioFormacion, Persona, CompetenciaMatriz, MatriculaMatrizDocente
from apps.catalogos.models import Facultad
from apps.core.consultas import contar, sumar
from apps.core.filtros import filtros_por_id
from apps.core.paginacion import paginar
from apps.capacitaciones.models import Capacitacion, Participacion, EncuestaSatisfaccion

@permission_required('personas.view_persona', raise_exception=True)
def lista_personas(request):
    """
    Padrón general de participantes con acumulador histórico de horas y metas anuales.
    """
    query = request.GET.get('q', '')
    tipo_filtro = request.GET.get('tipo', '')
    # Un id mal formado se ignora (lista sin ese filtro) en lugar de provocar un 500.
    ids, parametros = filtros_por_id(request, facultad=Facultad)
    facultad_filtro = ids['facultad']

    # Subconsultas por fila en lugar de Count/Sum con JOIN + GROUP BY sobre todo el padrón:
    # PostgreSQL solo las calcula para las 25 personas de la página (apps/core/consultas.py).
    acreditadas = Participacion.acreditadas()
    vigentes = ~Q(estado_asistencia='Cancelado')
    personas = Persona.objects.select_related('facultad').annotate(
        total_cursos=contar(Participacion, 'persona'),
        total_aprobados=contar(Participacion, 'persona', acreditadas),
        total_horas_acumuladas=sumar(Participacion, 'persona', 'horas_acreditadas', acreditadas),
        # Horas hechas aunque todavía no se aprueben; una acreditación histórica no tiene
        # horas completadas registradas y cuenta con sus horas acreditadas.
        total_horas_hechas=sumar(Participacion, 'persona', Coalesce('horas_completadas', 'horas_acreditadas'), vigentes),
        total_finalizadas=contar(Participacion, 'persona', vigentes, Q(capacitacion__estado='Finalizada')),
    ).order_by('apellidos', 'nombres', 'id')  # orden estable: el id desempata homónimos

    if query:
        personas = personas.filter(
            Q(nombres__icontains=query) |
            Q(apellidos__icontains=query) |
            Q(codigo_empleado__icontains=query) |
            Q(documento_identidad__icontains=query)
        )
    if tipo_filtro:
        personas = personas.filter(tipo_personal=tipo_filtro)
    if facultad_filtro:
        personas = personas.filter(facultad_id=facultad_filtro)
    terminaron = request.GET.get('estado') == 'terminaron'
    personas = personas.filter(activo=not terminaron)

    facultades = Facultad.objects.filter(activo=True)

    pagina = paginar(request, personas, parametros=parametros)

    context = {
        'personas': pagina.object_list,
        'page_obj': pagina,
        'facultades': facultades,
        'query': query,
        'tipo_filtro': tipo_filtro,
        'terminaron': terminaron,
        'tipos_personal': Persona.TIPO_PERSONAL,
        'facultad_filtro': facultad_filtro,
    }
    return render(request, 'personas/lista.html', context)


def permisos_trayectoria(user):
    """(ver participaciones, ver avance en la Matriz) de una persona, además de view_persona."""
    return (user.has_perm('capacitaciones.view_participacion'),
            user.has_perm('personas.view_matriculamatrizdocente'))


TIPOS_DOCENTE = ('Docente', 'Ambos')
MIN_LETRAS_BUSQUEDA = 2
MAX_RESULTADOS_BUSQUEDA = 20


def buscar_docentes_portal(texto):
    """Docentes (también los que terminaron la formación) que coinciden con cada palabra.

    Cada palabra debe aparecer en nombres, apellidos o código. Devuelve como mucho
    MAX_RESULTADOS_BUSQUEDA y si hay más, para pedir que se escriba más.
    """
    palabras = texto.split()
    if len(texto) < MIN_LETRAS_BUSQUEDA or not palabras:
        return [], False
    consulta = Persona.objects.filter(tipo_personal__in=TIPOS_DOCENTE).select_related('facultad')
    for palabra in palabras[:6]:
        consulta = consulta.filter(Q(nombres__icontains=palabra) | Q(apellidos__icontains=palabra)
                                   | Q(codigo_empleado__icontains=palabra))
    encontradas = list(consulta.order_by('apellidos', 'nombres')[:MAX_RESULTADOS_BUSQUEDA + 1])
    return encontradas[:MAX_RESULTADOS_BUSQUEDA], len(encontradas) > MAX_RESULTADOS_BUSQUEDA


@permission_required('personas.view_persona', raise_exception=True)
def portal_docente_view(request):
    """
    Portal del Docente / 'Mi Trayectoria'.
    Línea de tiempo con horas acumuladas, metas anuales, diplomas y retroalimentación.
    """
    # El padrón puede tener cientos de personas: en vez de una lista con todas, se busca por texto.
    busqueda = request.GET.get('buscar', '').strip()[:100]
    resultados, hay_mas = buscar_docentes_portal(busqueda)

    persona_id = request.GET.get('docente')
    if persona_id:
        docente = get_object_or_404(Persona.objects.select_related('facultad'), pk=persona_id)
    elif busqueda:
        # Se abre directo el código exacto, o la única coincidencia de un nombre. Con ninguna o
        # varias no se abre a nadie: mostrar al primero del padrón haría creer que es el docente
        # buscado (y su constancia). Un texto con números que no es un código exacto tampoco:
        # «DOC-1000» no debe abrir «DOC-10000» solo porque es la única que lo contiene.
        exacto = (Persona.objects.filter(tipo_personal__in=TIPOS_DOCENTE, codigo_empleado__iexact=busqueda)
                  .select_related('facultad').first())
        parece_codigo = any(caracter.isdigit() for caracter in busqueda)
        docente = exacto or (resultados[0] if len(resultados) == 1 and not parece_codigo else None)
    else:
        docente = (Persona.objects.filter(tipo_personal__in=TIPOS_DOCENTE).select_related('facultad').first()
                   or Persona.objects.first())

    # Ver al docente (view_persona) no basta para ver sus capacitaciones, notas y horas ni su avance
    # en la Matriz: cada módulo tiene su permiso y sin él esos datos ni se consultan.
    ver_participaciones, ver_matriz = permisos_trayectoria(request.user)

    # Línea de tiempo cronológica de participaciones
    participaciones_timeline = []
    if docente and ver_participaciones:
        participaciones_timeline = Participacion.objects.select_related(
            'capacitacion', 'capacitacion__area_formacion', 'capacitacion__tipo_modalidad', 'capacitacion__proveedor'
        ).filter(persona=docente).order_by('-capacitacion__fecha_inicio')

    # Identificar capacitaciones que ya aprobó pero que no ha respondido encuesta de satisfacción
    encuestas_respondidas_ids = (EncuestaSatisfaccion.objects.filter(participante=docente).values_list('capacitacion_id', flat=True)
                                 if docente and ver_participaciones else [])

    # Progreso de meta anual (se calcula con sus participaciones)
    horas_anio = docente.horas_anio_actual if docente and ver_participaciones else 0
    meta_anual = docente.meta_horas_anuales if docente else 40
    pct_meta = docente.porcentaje_meta_anual if docente and ver_participaciones else 0
    horas_faltantes = max(0, meta_anual - horas_anio)

    # Matrículas de la matriz docente
    matriculas_matriz = (MatriculaMatrizDocente.objects.select_related('competencia').filter(persona=docente).order_by('competencia__orden')
                         if docente and ver_matriz else [])

    context = {
        'ver_participaciones': ver_participaciones,
        'docente': docente,
        'busqueda': busqueda,
        'resultados': resultados,
        'hay_mas': hay_mas,
        'timeline': participaciones_timeline,
        'encuestas_respondidas_ids': list(encuestas_respondidas_ids),
        'horas_anio': horas_anio,
        'meta_anual': meta_anual,
        'pct_meta': pct_meta,
        'horas_faltantes': horas_faltantes,
        'matriculas_matriz': matriculas_matriz,
    }
    return render(request, 'personas/portal_docente.html', context)


def texto_pdf(valor):
    """Escapa un dato dinámico para el mini-marcado XML de los Paragraph de ReportLab."""
    return escape(str(valor))


def nombre_archivo_seguro(texto):
    """Reduce un texto a caracteres seguros para la cabecera Content-Disposition."""
    return re.sub(r'[^\w.-]+', '_', str(texto)).strip('_') or 'docente'


@permission_required(['personas.view_persona', 'capacitaciones.view_participacion'], raise_exception=True)
def descargar_constancia_pdf(request, pk):
    """
    Genera y descarga en formato PDF oficial la Constancia de Trayectoria Formativa
    utilizando ReportLab con diseño institucional universitario y firmas de acreditación.
    """
    persona = get_object_or_404(Persona.objects.select_related('facultad'), pk=pk)
    participaciones = Participacion.objects.select_related(
        'capacitacion', 'capacitacion__area_formacion', 'capacitacion__tipo_modalidad'
    ).filter(Participacion.acreditadas(), persona=persona).order_by('capacitacion__fecha_inicio')

    total_horas = participaciones.aggregate(total=Sum('horas_acreditadas'))['total'] or 0
    promedio_notas = participaciones.aggregate(avg=Avg('calificacion'))['avg'] or 0

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40
    )

    styles = getSampleStyleSheet()
    
    # Estilos tipográficos personalizados
    title_style = ParagraphStyle(
        'UniversityTitle',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=13,
        leading=16,
        alignment=1, # Center
        textColor=colors.HexColor('#00236f')
    )
    subtitle_style = ParagraphStyle(
        'SubTitle',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9,
        leading=12,
        alignment=1,
        textColor=colors.HexColor('#475569')
    )
    doc_header_style = ParagraphStyle(
        'DocHeader',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=12,
        leading=15,
        alignment=1,
        textColor=colors.HexColor('#0051d5'),
        spaceAfter=12
    )
    body_style = ParagraphStyle(
        'BodyTextCustom',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9.5,
        leading=14,
        textColor=colors.HexColor('#1e293b'),
        alignment=4 # Justified
    )
    table_cell_style = ParagraphStyle(
        'TableCell',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=8,
        leading=10,
        textColor=colors.HexColor('#0f172a')
    )
    table_header_style = ParagraphStyle(
        'TableHeader',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=8,
        leading=10,
        textColor=colors.white,
        alignment=1
    )

    elements = []

    # Encabezado Institucional
    elements.append(Paragraph("UNIVERSIDAD NACIONAL AUTÓNOMA / INSTITUCIÓN DE EDUCACIÓN SUPERIOR", title_style))
    elements.append(Paragraph("DIRECCIÓN DE TALENTO HUMANO • UNIDAD DE DESARROLLO Y CAPACITACIÓN DOCENTE", subtitle_style))
    elements.append(Paragraph("SISTEMA INSTITUCIONAL DE GESTIÓN DE CAPACITACIONES (SIGECAP)", subtitle_style))
    elements.append(Spacer(1, 8))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor('#00236f'), spaceAfter=14))

    # Título del Documento
    elements.append(Paragraph("CONSTANCIA OFICIAL DE TRAYECTORIA FORMATIVA Y DESARROLLO DOCENTE", doc_header_style))
    
    # Texto Legal: todo dato de la base se escapa; solo las etiquetas <b> son marcado fijo.
    # .upper() antes de escapar: al revés convertiría "&amp;" en la entidad inválida "&AMP;".
    texto_constancia = f"""
    La Dirección de Talento Humano y la Unidad de Capacitación Docente de la Institución Universitaria,
    por medio de la presente <b>HACE CONSTAR</b> que el(la) profesional <b>{texto_pdf(persona.nombre_completo.upper())}</b>,
    identificado(a) con Código de Empleado <b>{texto_pdf(persona.codigo_empleado)}</b>
    {f' y Documento de Identidad <b>{texto_pdf(persona.documento_identidad)}</b>' if persona.documento_identidad else ''},
    adscrito(a) a la <b>{texto_pdf(persona.facultad.nombre if persona.facultad else "Unidad Académica Central")}</b>
    en calidad de <b>{texto_pdf(persona.tipo_personal)} ({texto_pdf(persona.tipo_contrato)})</b>, ha cursado y aprobado satisfactoriamente
    los siguientes programas de formación, actualización pedagógica, científica y tecnológica:
    """
    elements.append(Paragraph(texto_constancia, body_style))
    elements.append(Spacer(1, 14))

    # Tabla de Cursos Acreditados
    table_data = [[
        Paragraph("<b>N°</b>", table_header_style),
        Paragraph("<b>Código</b>", table_header_style),
        Paragraph("<b>Nombre de la Formación</b>", table_header_style),
        Paragraph("<b>Área / Eje</b>", table_header_style),
        Paragraph("<b>Período / Fecha</b>", table_header_style),
        Paragraph("<b>Horas y aprobación</b>", table_header_style),
        Paragraph("<b>Calificación</b>", table_header_style),
    ]]

    for idx, part in enumerate(participaciones, start=1):
        cap = part.capacitacion
        calif_str = f"{part.calificacion:.1f}" if part.calificacion else "Aprobado"
        fecha_str = f"{cap.fecha_inicio.strftime('%d/%m/%Y')} al {cap.fecha_fin.strftime('%d/%m/%Y')}"
        
        table_data.append([
            Paragraph(str(idx), table_cell_style),
            Paragraph(f"<b>{texto_pdf(cap.codigo)}</b>", table_cell_style),
            Paragraph(
                f"<b>{texto_pdf(cap.nombre)}</b><br/><font color='#64748b'>"
                f"{texto_pdf(cap.tipo_modalidad.tipo)} ({texto_pdf(cap.tipo_modalidad.modalidad)})</font>",
                table_cell_style,
            ),
            Paragraph(texto_pdf(cap.area_formacion.nombre), table_cell_style),
            Paragraph(texto_pdf(fecha_str), table_cell_style),
            Paragraph(
                f'{texto_pdf(cap.horas_duracion)} programadas<br/>'
                f'{texto_pdf(part.horas_completadas if part.horas_completadas is not None else "Sin registrar")} completadas<br/>'
                f'<b>{texto_pdf(part.horas_reconocidas)} acreditadas</b><br/>{texto_pdf(part.estado_horas)}',
                table_cell_style,
            ),
            Paragraph(texto_pdf(calif_str), table_cell_style),
        ])

    if not participaciones:
        table_data.append([
            Paragraph("1", table_cell_style),
            Paragraph("-", table_cell_style),
            Paragraph("Sin capacitaciones con horas acreditadas a la fecha", table_cell_style),
            Paragraph("-", table_cell_style),
            Paragraph("-", table_cell_style),
            Paragraph("0", table_cell_style),
            Paragraph("-", table_cell_style),
        ])

    col_widths = [20, 50, 140, 85, 85, 105, 45]
    t = Table(table_data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#00236f')),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    elements.append(t)
    elements.append(Spacer(1, 14))

    # Resumen Consolidado
    summary_text = f"""
    <b>RESUMEN CONSOLIDADO:</b> Total de Cursos Aprobados: <b>{participaciones.count()}</b> | 
    Total de Horas Académicas Acreditadas: <b>{total_horas} Horas</b> 
    {f'| Promedio General de Calificaciones: <b>{promedio_notas:.1f} / 100</b>' if promedio_notas > 0 else ''}.
    """
    elements.append(Paragraph(summary_text, body_style))
    elements.append(Spacer(1, 10))

    # Párrafo de Cierre y Emisión
    hoy = timezone.now()
    meses = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']
    fecha_emision = f"Dado en la sede universitaria central, a los {hoy.day} días del mes de {meses[hoy.month - 1]} del año {hoy.year}."
    elements.append(Paragraph(fecha_emision, body_style))
    elements.append(Spacer(1, 30))

    # Firmas de Autoridad Universitaria
    firmas_data = [
        [
            Paragraph("________________________________________<br/><b>Lic. Carlos Valenzuela</b><br/>Coordinador de Capacitación Docente", ParagraphStyle('Firma1', parent=styles['Normal'], alignment=1, fontSize=8)),
            Paragraph("________________________________________<br/><b>MSc. Roberto Mendoza</b><br/>Director de Talento Humano", ParagraphStyle('Firma2', parent=styles['Normal'], alignment=1, fontSize=8))
        ]
    ]
    firmas_table = Table(firmas_data, colWidths=[260, 260])
    firmas_table.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    elements.append(KeepTogether([firmas_table]))

    # Pie de Página con Token de Verificación
    elements.append(Spacer(1, 20))
    token_str = f"Código de Verificación Digital: SIGECAP-EXP-{persona.id.hex[:12].upper()} • Generado el {hoy.strftime('%Y-%m-%d %H:%M')}"
    elements.append(Paragraph(f"<font color='#94a3b8' size='7'>{token_str}</font>", ParagraphStyle('Token', parent=styles['Normal'], alignment=1)))

    doc.build(elements)
    buffer.seek(0)

    filename = (
        f"Constancia_Formativa_{nombre_archivo_seguro(persona.codigo_empleado)}_"
        f"{nombre_archivo_seguro(persona.apellidos)}.pdf"
    )
    response = HttpResponse(buffer, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@permission_required('personas.add_persona', raise_exception=True)
def crear_persona(request):
    """
    Formulario de registro para dar de alta a un nuevo docente o colaborador administrativo.
    """

    form = PersonaForm()
    automatico = True
    if request.method == 'POST':
        data = request.POST.copy()
        codigo = data.get('codigo_empleado', '').strip()
        modo = data.get('modo_codigo')
        automatico = modo == 'automatico' or (modo is None and not codigo)
        firma_invalida = False
        if modo != 'manual' and data.get('codigo_sugerido'):
            try:
                sugerido = signing.loads(
                    data['codigo_sugerido'], salt='personas.codigo',
                    max_age=getattr(settings, 'PERSONAS_CODIGO_MAX_AGE', 1800),
                )
                automatico = codigo == sugerido or (automatico and not codigo)
            except signing.BadSignature:
                firma_invalida = modo == 'automatico'
        elif modo == 'automatico':
            firma_invalida = True
        if firma_invalida:
            form = PersonaForm(data)
            form.is_valid()
            form.add_error(None, 'La sugerencia de código venció o no es válida. Revise los datos y vuelva a guardar.')
        else:
            form, persona = registrar_persona(data, automatico)
            if persona is not None:
                messages.success(request, f"Docente/Colaborador '{persona.nombre_completo}' registrado exitosamente.")
                return redirect('personas:ficha', pk=persona.id)

    facultades = Facultad.objects.filter(activo=True)
    tipos_personal = Persona.TIPO_PERSONAL
    tipos_contrato = Persona.TIPO_CONTRATO
    grados_academicos = Persona.GRADO_ACADEMICO
    sexos = Persona.SEXO
    next_code = siguiente_codigo() if request.method != 'POST' else form['codigo_empleado'].value()

    form.initial['codigo_empleado'] = next_code
    if request.method != 'POST':
        # Se eligen a propósito: un valor puesto de antemano se guardaba sin que nadie lo revisara.
        form.initial['grado_academico'] = form.initial['sexo'] = ''

    context = {
        'form': form,
        'facultades': facultades,
        'tipos_personal': tipos_personal,
        'tipos_contrato': tipos_contrato,
        'grados_academicos': grados_academicos,
        'sexos': sexos,
        'next_code': next_code,
        'modo_codigo': 'automatico' if automatico else 'manual',
        'codigo_sugerido': signing.dumps(
            form['codigo_empleado'].value() if automatico else next_code,
            salt='personas.codigo',
        ) if automatico else '',
        'accion': 'Registrar',
    }
    return render(request, 'personas/crear_editar.html', context)


@permission_required('personas.change_persona', raise_exception=True)
def editar_persona(request, pk):
    """
    Formulario para editar la información de un docente o colaborador existente.
    """
    persona = get_object_or_404(Persona, pk=pk)


    form = PersonaForm(instance=persona)
    if request.method == 'POST':
        form = PersonaForm(request.POST, instance=persona)
        if form.is_valid():
            try:
                with transaction.atomic():
                    form.save()
            except IntegrityError:
                form.add_error(None, 'No se pudo guardar: existe un conflicto con otro registro. Revise el código, documento y correo e intente nuevamente.')
            else:
                messages.success(request, f"Datos de '{persona.nombre_completo}' actualizados exitosamente.")
                return redirect('personas:ficha', pk=persona.id)

    facultades = Facultad.objects.filter(activo=True)
    tipos_personal = Persona.TIPO_PERSONAL
    tipos_contrato = Persona.TIPO_CONTRATO
    grados_academicos = Persona.GRADO_ACADEMICO
    sexos = Persona.SEXO

    context = {
        'form': form,
        'persona': persona,
        'facultades': facultades,
        'tipos_personal': tipos_personal,
        'tipos_contrato': tipos_contrato,
        'grados_academicos': grados_academicos,
        'sexos': sexos,
        'accion': 'Editar',
    }
    return render(request, 'personas/crear_editar.html', context)


@permission_required('personas.view_persona', raise_exception=True)
def ficha_persona(request, pk):
    """
    Ficha de Participante (Historial Acumulativo Personal).
    """
    persona = get_object_or_404(
        Persona.objects.select_related('facultad'),
        pk=pk
    )

    # Como en el portal: sin el permiso de cada módulo, sus datos ni se consultan.
    ver_participaciones, ver_matriz = permisos_trayectoria(request.user)
    participaciones = Participacion.objects.none()
    total_horas = total_aprobados = total_en_curso = 0
    if ver_participaciones:
        participaciones = Participacion.objects.select_related(
            'capacitacion', 'capacitacion__area_formacion', 'capacitacion__tipo_modalidad'
        ).filter(persona=persona).order_by('-capacitacion__fecha_inicio')

        acreditadas = participaciones.filter(Participacion.acreditadas())
        total_horas = acreditadas.aggregate(
            total=Sum('horas_acreditadas')
        )['total'] or 0

        total_aprobados = acreditadas.count()
        total_en_curso = participaciones.filter(estado_asistencia='Inscrito').count()
    matriculas_matriz = (MatriculaMatrizDocente.objects.select_related('competencia').filter(persona=persona).order_by('competencia__orden')
                         if ver_matriz else [])

    context = {
        'persona': persona,
        'ver_participaciones': ver_participaciones,
        'participaciones': participaciones,
        'matriculas_matriz': matriculas_matriz,
        'total_horas': total_horas,
        'total_aprobados': total_aprobados,
        'total_en_curso': total_en_curso,
        'cambios_formacion': persona.cambios_formacion.select_related('usuario'),
        'fin_formacion': fin_de_formacion(persona),
        # Suspender es una baja: exige el permiso de eliminar, que tiene el Administrador y no el Coordinador.
        'puede_cambiar_formacion': request.user.has_perm('personas.delete_persona'),
    }
    return render(request, 'personas/ficha.html', context)


@require_POST
@permission_required('personas.delete_persona', raise_exception=True)
def cambiar_formacion_view(request, pk):
    """Marca que la persona terminó la formación (queda suspendida) o que regresó."""
    from apps.core.views import registrar_log

    persona = get_object_or_404(Persona, pk=pk)
    tipo = request.POST.get('tipo')
    if tipo not in (CambioFormacion.FIN, CambioFormacion.REGRESO):
        messages.error(request, 'No se pudo guardar el cambio. Inténtalo de nuevo.')
        return redirect('personas:ficha', pk=pk)
    termina = tipo == CambioFormacion.FIN
    if cambiar_formacion(persona.pk, tipo, request.user):
        registrar_log(request, 'UPDATE', 'personas', pk, {'nombre': persona.nombre_completo, 'formacion': tipo})
        messages.success(request, f'{persona.nombre_completo} quedó suspendido. Su historial se conserva.' if termina
                         else f'{persona.nombre_completo} vuelve a estar activo.')
    else:
        messages.error(request, f'{persona.nombre_completo} ya estaba {"suspendido" if termina else "activo"}.')
    return redirect('personas:ficha', pk=pk)


@permission_required('personas.view_matriculamatrizdocente', raise_exception=True)
def matriz_docente_view(request):
    """
    Vista de la Matriz de Seguimiento y Matrícula del Plan Integral Docente.
    """
    facultad_filtro = filtros_por_id(request, facultad=Facultad)[0]['facultad']
    contrato_filtro = request.GET.get('contrato', '')
    query = request.GET.get('q', '')

    docentes = Persona.objects.filter(activo=True, tipo_personal__in=['Docente', 'Ambos']).select_related('facultad')

    if query:
        docentes = docentes.filter(
            Q(nombres__icontains=query) |
            Q(apellidos__icontains=query) |
            Q(codigo_empleado__icontains=query)
        )
    if facultad_filtro:
        docentes = docentes.filter(facultad_id=facultad_filtro)
    if contrato_filtro:
        docentes = docentes.filter(tipo_contrato=contrato_filtro)
    # Los filtros no tocan participaciones: anotar después da el mismo resultado y deja una
    # subconsulta de ids sin agregados para limitar las matrículas.
    ids_docentes = docentes.order_by().values('pk')
    docentes = docentes.annotate(
        horas_acreditadas_anio=Sum('participaciones__horas_acreditadas', filter=(
            Participacion.acreditadas('participaciones__')
            & Q(participaciones__capacitacion__fecha_inicio__year=timezone.now().year)
        ), default=0),
    )

    competencias = CompetenciaMatriz.objects.filter(activo=True).order_by('orden')
    # Solo las matrículas de los docentes listados y de competencias activas (antes: todas).
    matriculas = MatriculaMatrizDocente.objects.select_related('competencia').filter(
        persona__in=ids_docentes, competencia__activo=True,
    )
    matriculas_map = {(m.persona_id, m.competencia_id): m for m in matriculas}

    matriz_filas = []
    for doc in docentes:
        celdas = []
        aprobados_count = 0
        en_curso_count = 0
        for comp in competencias:
            mat = matriculas_map.get((doc.id, comp.id))
            if mat:
                if mat.estado == 'Aprobado':
                    aprobados_count += 1
                elif mat.estado == 'En Curso':
                    en_curso_count += 1
            celdas.append({
                'competencia': comp,
                'matricula': mat,
            })
        
        pct_avance = int((aprobados_count / len(competencias) * 100)) if competencias.exists() else 0
        matriz_filas.append({
            'docente': doc,
            'celdas': celdas,
            'aprobados': aprobados_count,
            'en_curso': en_curso_count,
            'pct_avance': pct_avance,
        })

    facultades = Facultad.objects.filter(activo=True)

    context = {
        'matriz_filas': matriz_filas,
        'competencias': competencias,
        'facultades': facultades,
        'facultad_filtro': facultad_filtro,
        'contrato_filtro': contrato_filtro,
        'query': query,
        'total_docentes': docentes.count(),
        'total_competencias': competencias.count(),
        # Alta y modificación son permisos distintos (D8): cada celda exige el suyo.
        'puede_matricular': request.user.has_perm('personas.add_matriculamatrizdocente'),
        'puede_cambiar_matricula': request.user.has_perm('personas.change_matriculamatrizdocente'),
    }
    return render(request, 'personas/matriz_docente.html', context)


def destino_interno(request, candidato, respaldo):
    """URL de retorno solo si es del propio sitio; si no, el respaldo (evita open redirect)."""
    if candidato and url_has_allowed_host_and_scheme(
        candidato, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        return candidato
    return reverse(respaldo)


ESTADOS_MATRICULA = {clave for clave, _ in MatriculaMatrizDocente.ESTADOS}


def _datos_matricula(post):
    """Valida el POST de la matrícula. Devuelve (persona, competencia, cambios) o lanza ValidationError."""
    persona_id = post.get('persona_id')
    competencia_id = post.get('competencia_id')
    if not persona_id or not competencia_id:
        raise ValidationError('Seleccione el docente y la competencia.')
    try:
        persona = Persona.objects.filter(pk=persona_id).first()
        competencia = CompetenciaMatriz.objects.filter(pk=competencia_id).first()
    except ValidationError:  # identificador mal formado
        persona = competencia = None
    if persona is None or competencia is None:
        raise ValidationError('El docente o la competencia no existen.')
    comprobar_avance(persona)
    # Un campo que el formulario no envía no se toca (en un alta queda el valor del modelo): la
    # Matriz manda solo lo que el usuario cambió, y así no pisa lo que otra persona corrigió.
    cambios = {}
    if 'estado' in post:
        cambios['estado'] = post['estado']
        if cambios['estado'] not in ESTADOS_MATRICULA:
            raise ValidationError('El estado de la matrícula no es válido.')
    if 'fecha_completado' in post:
        fecha = post['fecha_completado'].strip()
        try:
            cambios['fecha_completado'] = date.fromisoformat(fecha) if fecha else None
        except ValueError:
            raise ValidationError('La fecha de finalización no es válida (AAAA-MM-DD).') from None
    if 'nombre_curso_especialidad' in post:
        # El navegador envía los saltos de línea como \r\n: contarían doble para el máximo.
        cambios['nombre_curso_especialidad'] = post['nombre_curso_especialidad'].replace('\r\n', '\n').strip()
        largo = MatriculaMatrizDocente._meta.get_field('nombre_curso_especialidad').max_length
        if len(cambios['nombre_curso_especialidad']) > largo:
            raise ValidationError(f'El nombre del curso admite como máximo {largo} caracteres.')
    if 'observaciones' in post:
        cambios['observaciones'] = post['observaciones']
    return persona, competencia, cambios


def _guardar_matricula(user, persona, competencia, defaults):
    """Alta con add_matriculamatrizdocente; actualización con change_ (D8).

    La fila existente se bloquea. Si otro proceso crea la matrícula entre la consulta y el
    alta, la restricción única lo detecta y la operación pasa a ser una actualización, que
    exige el permiso de modificación: un usuario sin permiso de alta nunca crea una matrícula.
    """
    with transaction.atomic():
        mat = MatriculaMatrizDocente.objects.select_for_update().filter(
            persona=persona, competencia=competencia).first()
        if mat is None:
            if not user.has_perm('personas.add_matriculamatrizdocente'):
                raise PermissionDenied
            try:
                with transaction.atomic():
                    return MatriculaMatrizDocente.objects.create(
                        persona=persona, competencia=competencia, **defaults)
            except IntegrityError:
                mat = MatriculaMatrizDocente.objects.select_for_update().get(
                    persona=persona, competencia=competencia)
        if not user.has_perm('personas.change_matriculamatrizdocente'):
            raise PermissionDenied
        for campo, valor in defaults.items():
            setattr(mat, campo, valor)
        mat.save()
        return mat


def matricular_docente_matriz(request):
    """
    Registra o actualiza el estado de un docente en una competencia específica de la Matriz.
    """
    if not (request.user.has_perm('personas.add_matriculamatrizdocente')
            or request.user.has_perm('personas.change_matriculamatrizdocente')):
        raise PermissionDenied
    destino = destino_interno(
        request, request.POST.get('next') or request.META.get('HTTP_REFERER'), 'personas:matriz_docente',
    )

    if request.method == 'POST':
        try:
            persona, competencia, defaults = _datos_matricula(request.POST)
            mat = _guardar_matricula(request.user, persona, competencia, defaults)
        except ValidationError as error:
            messages.error(request, ' '.join(error.messages))
        else:
            messages.success(request, f"Matrícula actualizada para {persona.nombre_completo}: {competencia.nombre} [{mat.estado}].")

    return redirect(destino)
