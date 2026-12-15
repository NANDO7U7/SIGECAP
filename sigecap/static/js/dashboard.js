// Actividad por mes: cambia entre contar capacitaciones o participantes.
document.addEventListener('DOMContentLoaded', function () {
    const tarjeta = document.querySelector('[data-actividad]');
    if (!tarjeta) return;
    tarjeta.addEventListener('click', function (evento) {
        const boton = evento.target.closest('[data-ver-serie]');
        if (!boton) return;
        const serie = boton.dataset.verSerie;
        tarjeta.dataset.serie = serie;
        for (const otro of tarjeta.querySelectorAll('[data-ver-serie]')) {
            otro.setAttribute('aria-pressed', String(otro === boton));
        }
        for (const barra of tarjeta.querySelectorAll('[data-serie-de]')) {
            barra.hidden = barra.dataset.serieDe !== serie;
        }
    });
});
