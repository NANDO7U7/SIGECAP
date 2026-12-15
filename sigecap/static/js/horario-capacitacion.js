// Resumen en vivo del horario en el formulario de capacitaciones.
// Repite las reglas de apps/capacitaciones/horario.py: la fecha que se guarda la calcula el servidor.
(function () {
    'use strict';

    var resumen = document.getElementById('resumen-horario');
    if (!resumen) return;
    var form = resumen.closest('form');
    var campo = function (id) { return document.getElementById(id); };

    function cuenta(n, uno, varios) { return n + ' ' + (n === 1 ? uno : varios); }

    function sesiones(inicio, horas, porSesion, frecuencia) {
        var n = Math.max(1, Math.ceil(horas / porSesion));
        var fechas = [new Date(inicio.getTime())];
        var dia = new Date(inicio.getTime());
        while (fechas.length < Math.min(n, 1000)) {
            dia.setDate(dia.getDate() + (frecuencia === 'Semanal' ? 7 : 1));
            if (frecuencia !== 'Semanal' && (dia.getDay() === 0 || dia.getDay() === 6)) continue;
            fechas.push(new Date(dia.getTime()));
        }
        return fechas;
    }

    function horaFin(hora, horas) {
        var partes = hora.split(':').map(Number);
        var minutos = partes[0] * 60 + partes[1] + horas * 60;
        if (minutos > 1440) return null;
        return Math.floor(minutos / 60) + ':' + String(minutos % 60).padStart(2, '0');
    }

    function actualizar() {
        var fecha = campo('fecha_inicio').value;
        var hora = campo('hora_inicio').value;
        var horas = parseInt(campo('horas_duracion').value, 10);
        var porSesion = parseInt(campo('horas_por_sesion').value, 10);
        var marcada = form.querySelector('input[name="frecuencia"]:checked');
        // Capacitación guardada sin horario: con el horario vacío se conserva su fecha de fin.
        // También con «Sin horario» marcado, aunque quede algún campo escrito.
        if (resumen.dataset.sinHorario && ((marcada && marcada.value === '')
                || (!hora && !campo('horas_por_sesion').value && !marcada))) {
            resumen.textContent = resumen.dataset.sinHorario;
            return;
        }
        if (!fecha || !/^\d{1,2}:\d{2}/.test(hora) || !(horas >= 1) || !(porSesion >= 1 && porSesion <= 12) || !marcada || !marcada.value) {
            resumen.textContent = 'Completa la fecha de inicio, la hora, las horas y la frecuencia para ver cuándo termina.';
            return;
        }
        var frecuencia = marcada.value;
        var hs = Math.min(porSesion, horas);
        var fin = horaFin(hora.slice(0, 5), hs);
        if (!fin) {
            resumen.textContent = 'La sesión terminaría después de la medianoche. Reduce las horas por sesión o adelanta la hora de inicio.';
            return;
        }
        var lista = sesiones(new Date(fecha + 'T12:00:00'), horas, hs, frecuencia);
        var n = lista.length;
        var ultima = horas - hs * (n - 1);
        var texto = cuenta(n, 'sesión', 'sesiones');
        if (n > 1) texto += frecuencia === 'Semanal' ? ' semanales' : ' diarias';
        if (n > 1 && ultima !== hs) {
            texto += ' (' + (n - 1) + ' de ' + cuenta(hs, 'hora', 'horas') + ' y la última de ' + cuenta(ultima, 'hora', 'horas') + ')';
        } else {
            texto += ' de ' + cuenta(hs, 'hora', 'horas');
        }
        var horaInicio = hora.slice(0, 5).replace(/^0(\d)/, '$1');
        var termina = lista[n - 1].toLocaleDateString('es-SV', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
        resumen.innerHTML = '';
        var fuerte = document.createElement('strong');
        fuerte.textContent = 'Termina el ' + termina + '.';
        resumen.appendChild(fuerte);
        resumen.appendChild(document.createTextNode(' ' + texto + ', de ' + horaInicio + ' a ' + fin + '.'));
    }

    ['fecha_inicio', 'hora_inicio', 'horas_duracion', 'horas_por_sesion'].forEach(function (id) {
        var el = campo(id);
        if (el) el.addEventListener('input', actualizar);
    });
    form.querySelectorAll('input[name="frecuencia"]').forEach(function (el) {
        el.addEventListener('change', actualizar);
    });
    actualizar();
}());
