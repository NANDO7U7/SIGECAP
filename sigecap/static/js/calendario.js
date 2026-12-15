// Calendario sencillo: FullCalendar con la ventana de datos y la lista «Este mes».
(function () {
    const modal = document.getElementById('modalEvento');
    const colores = { 'Planificada': 'c-morado', 'En Curso': 'c-azul', 'Finalizada': 'c-verde', 'Cancelada': 'c-rosa' };

    window.cerrarModalEvento = function () { modal.style.display = 'none'; };
    modal.addEventListener('click', (e) => { if (e.target === modal) window.cerrarModalEvento(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') window.cerrarModalEvento(); });

    function fecha(iso) {
        const [a, m, d] = iso.split('-').map(Number);
        return new Date(a, m - 1, d).toLocaleDateString('es-SV', { day: 'numeric', month: 'long' });
    }
    function fechas(p) { return p.inicio === p.fin ? fecha(p.inicio) : `${fecha(p.inicio)} al ${fecha(p.fin)}`; }
    const poner = (id, texto) => { const el = document.getElementById(id); if (el) el.textContent = texto; };

    function abrir(id, p) {
        poner('modalEventTitulo', p.nombre);
        poner('modalEventCodigo', p.codigo + (p.horario ? ' · ' + p.horario : ''));
        poner('modalEventFechas', fechas(p));
        poner('modalEventHoras', p.horas);
        poner('modalEventInscritos', p.inscritos);
        poner('modalEventArea', p.area);
        poner('modalEventModalidad', p.modalidad);
        poner('modalEventLugar', p.lugar);
        const estado = document.getElementById('modalEventEstado');
        estado.textContent = p.estado === 'En Curso' ? 'En curso' : p.estado;
        estado.className = 'etiqueta ' + (colores[p.estado] || 'c-azul');
        document.getElementById('modalBtnDetalle').href = `/capacitaciones/${id}/`;
        document.getElementById('modalBtnQr').href = `/capacitaciones/${id}/qr-asistencia/`;
        const duplicar = document.getElementById('modalBtnDuplicar');
        if (duplicar) duplicar.href = `/capacitaciones/${id}/duplicar/`;
        modal.style.display = 'flex';
        document.getElementById('modalBtnDetalle').focus();
    }

    // Una fila por capacitación que tenga algún día dentro del mes que se ve.
    function esteMes(calendar, view) {
        const caja = document.querySelector('[data-este-mes]');
        const vistas = new Map();
        for (const ev of calendar.getEvents()) {
            const fin = ev.end || ev.start;
            if (ev.start < view.currentEnd && fin > view.currentStart && !vistas.has(ev.id)) vistas.set(ev.id, ev);
        }
        const filas = [...vistas.values()].sort((a, b) => a.extendedProps.inicio.localeCompare(b.extendedProps.inicio));
        caja.replaceChildren();
        if (!filas.length) {
            const vacio = document.createElement('p');
            vacio.className = 'fila';
            vacio.textContent = 'No hay capacitaciones en este mes.';
            caja.append(vacio);
            return;
        }
        for (const ev of filas) {
            const p = ev.extendedProps;
            const fila = document.createElement('a');
            fila.className = 'fila';
            fila.href = `/capacitaciones/${ev.id}/`;
            const texto = document.createElement('span');
            const nombre = document.createElement('strong');
            nombre.textContent = p.nombre;
            const detalle = document.createElement('small');
            detalle.textContent = `${fechas(p)} · ${p.horas} horas${p.horario ? ' · ' + p.horario : ''}`;
            texto.append(nombre, detalle);
            const etiqueta = document.createElement('span');
            etiqueta.className = 'etiqueta ' + (colores[p.estado] || 'c-azul');
            etiqueta.textContent = p.estado === 'En Curso' ? 'En curso' : p.estado;
            fila.append(texto, etiqueta);
            caja.append(fila);
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        const eventos = JSON.parse(document.getElementById('calendario-eventos').textContent);
        const angosto = window.matchMedia('(max-width: 640px)').matches;
        const calendar = new FullCalendar.Calendar(document.getElementById('calendar'), {
            initialView: angosto ? 'listMonth' : 'dayGridMonth',
            locale: 'es',
            height: 'auto',
            headerToolbar: { left: 'prev,next today', center: 'title', right: 'dayGridMonth,timeGridWeek,listMonth' },
            buttonText: { today: 'Hoy', month: 'Mes', week: 'Semana', list: 'Lista' },
            dayMaxEvents: 3,
            events: eventos,
            eventClick: function (info) {
                info.jsEvent.preventDefault();
                abrir(info.event.id, info.event.extendedProps);
            },
            datesSet: function (info) { esteMes(calendar, info.view); },
        });
        calendar.render();
        esteMes(calendar, calendar.view);
    });
})();
