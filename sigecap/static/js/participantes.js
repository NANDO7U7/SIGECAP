(() => {
  let root = document.getElementById('participantes-panel');
  if (!root || !root.querySelector('dialog').showModal) return;
  const all = (selector) => [...root.querySelectorAll(selector)];
  const rows = () => all('[data-participant]');
  const filters = () => all('[data-filter]');
  const checks = () => all('[name="participantes"]');
  const value = (input) => input.type === 'checkbox' ? input.checked : input.value;
  const normalize = (str) => str.normalize('NFD').replace(/\p{M}/gu, '').trim().toLowerCase();
  const reviewContent = new WeakMap();
  let posting = false;
  let searchTimer = null;
  let searchRequest = 0;

  // Buscador de docentes: el servidor devuelve la lista (como mucho 20), así sirve con todo el padrón.
  async function searchTeachers() {
    const input = root.querySelector('[data-docente-search]');
    const target = root.querySelector('#pp-resultados-docentes');
    if (!input || !target) return;
    const request = ++searchRequest;
    const url = new URL(input.dataset.url, window.location.href);
    url.searchParams.set('docente', input.value.trim());
    try {
      const response = await fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' } });
      if (!response.ok) throw new Error();
      const html = await response.text();
      if (request === searchRequest) target.innerHTML = html;
    } catch {
      if (request === searchRequest) target.textContent = 'No se pudo buscar. Vuelve a intentarlo.';
    }
  }

  function notice(element, text, error = false) {
    element.textContent = text;
    element.toggleAttribute('data-error', error);
  }

  function batch() {
    const form = root.querySelector('#aprobar-lote');
    if (!form) return;
    const visible = checks().filter((input) => !input.closest('tr').hidden);
    const checked = visible.filter((input) => input.checked);
    const select = root.querySelector('[data-select-visible]');
    select.disabled = !visible.length;
    select.checked = !!visible.length && visible.length === checked.length;
    select.indeterminate = checked.length > 0 && !select.checked;
    form.hidden = !checked.length;
    form.elements.confirmar_lote.checked = false;
    const hours = checked.reduce((total, input) => total + Number(input.dataset.hours), 0);
    form.querySelector('[data-batch-summary]').textContent = checked.length + ' seleccionados · ' + hours + ' h por acreditar';
  }

  function filter(clear = false) {
    const f = Object.fromEntries(filters().map((input) => [input.dataset.filter, value(input)]));
    if (clear) checks().forEach((input) => { input.checked = false; });
    let count = 0;
    for (const row of rows()) {
      row.hidden = !(normalize(row.dataset.search).includes(normalize(f.query))
        && (!f.faculty || row.dataset.faculty === f.faculty)
        && (!f.status || row.dataset.status === f.status)
        && (!f.pending || row.dataset.pending === 'yes'));
      if (!row.hidden) count++;
    }
    root.querySelector('[data-empty]').hidden = count > 0;
    root.querySelector('[data-results]').textContent = count + (count === 1 ? ' resultado' : ' resultados');
    batch();
  }

  function enhance() {
    all('[data-enhanced]').forEach((element) => { element.hidden = false; });
    for (const trigger of all('[data-review] > summary')) {
      const content = trigger.parentElement.querySelector('[data-review-content]');
      reviewContent.set(trigger, content);
      content.remove();
      trigger.setAttribute('aria-haspopup', 'dialog');
    }
    const dialog = root.querySelector('dialog');
    dialog.addEventListener('close', () => {
      dialog.trigger?.focus();
      dialog.querySelector('[data-drawer-content]').replaceChildren();
    });
    filter();
  }

  function review(trigger) {
    const dialog = root.querySelector('dialog');
    const body = reviewContent.get(trigger).cloneNode(true);
    const title = body.querySelector('[data-review-title]');
    dialog.querySelector('h3').textContent = title.textContent;
    title.remove();
    dialog.querySelector('[data-drawer-content]').replaceChildren(body);
    notice(dialog.querySelector('[data-review-status]'), '');
    dialog.querySelectorAll('[data-resultado-form]').forEach(syncResult);
    dialog.trigger = trigger;
    dialog.showModal();
  }

  async function history(link) {
    if (link.hasAttribute('aria-busy')) return;
    link.setAttribute('aria-busy', 'true');
    const target = link.closest('[data-review-content]').querySelector('[data-history-content]');
    target.textContent = 'Cargando historial…';
    try {
      const response = await fetch(link.href);
      const html = new DOMParser().parseFromString(await response.text(), 'text/html');
      const timeline = html.querySelector('#historial-decisiones');
      if (!response.ok || !timeline) throw new Error();
      target.replaceChildren(timeline);
    } catch {
      target.textContent = 'No se pudo cargar el historial. Vuelve a intentarlo.';
    } finally {
      link.removeAttribute('aria-busy');
    }
  }

  document.addEventListener('input', ({ target }) => {
    if (!root.contains(target)) return;
    if (target.matches('[data-filter]')) filter(true);
    if (target.matches('[data-docente-search]')) {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(searchTeachers, 250);
    }
  });

  document.addEventListener('change', ({ target }) => {
    if (!root.contains(target)) return;
    if (target.matches('[data-select-visible]')) {
      checks().filter((input) => !input.closest('tr').hidden)
        .forEach((input) => { input.checked = target.checked; });
    }
    if (target.matches('[data-select-visible], [name="participantes"]')) batch();
  });

  document.addEventListener('click', (event) => {
    if (!root.contains(event.target)) return;
    const summary = event.target.closest('[data-review] > summary');
    if (summary) {
      event.preventDefault();
      review(summary);
    }
    if (event.target.closest('[data-reset]')) {
      for (const input of filters()) {
        if (input.type === 'checkbox') input.checked = false;
        else input.value = '';
      }
      filter(true);
    }
    if (event.target.closest('[data-clear-selection]')) {
      filter(true);
      root.querySelector('[data-select-visible]').focus();
    }
    if (event.target.closest('[data-close-review]')) root.querySelector('dialog').close();
    const link = event.target.closest('dialog [data-history]');
    if (link && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
      event.preventDefault();
      history(link);
    }
  });

  document.addEventListener('submit', (event) => {
    if (!root.contains(event.target) || !event.target.matches('[data-docente-search-form]')) return;
    event.preventDefault();
    clearTimeout(searchTimer);
    searchTeachers();
  });

  // En «No aprobó» y en «Pendiente» no se acreditan horas: se apaga ese campo para que quede claro.
  function syncResult(form) {
    const failed = ['no_aprobo', 'pendiente'].some(
      (value) => form.querySelector(`input[name="resultado"][value="${value}"]`)?.checked
    );
    const field = form.querySelector('[data-horas-acreditadas]');
    if (!field) return;
    field.hidden = Boolean(failed);
    field.querySelector('input').disabled = Boolean(failed);
  }

  document.addEventListener('change', (event) => {
    const form = event.target.closest('[data-resultado-form]');
    if (form && root.contains(form) && event.target.name === 'resultado') syncResult(form);
  });

  document.addEventListener('submit', async (event) => {
    const form = event.target;
    if (!root.contains(form) || !form.matches('[data-panel-post]')) return;
    event.preventDefault();
    if (posting) return;
    const button = event.submitter;
    const action = button?.value;
    const dialog = form.closest('dialog');
    const feedback = dialog?.querySelector('[data-review-status]') || root.querySelector('[data-panel-status]');
    if (form.id === 'aprobar-lote' && !checks().some((input) => input.checked && !input.closest('tr').hidden)) {
      notice(feedback, 'Selecciona participantes pendientes.', true);
      return;
    }
    const payload = new FormData(form, button);
    if (action === 'aprobar') {
      const hours = form.elements.horas_acreditadas;
      if (!button.hasAttribute('data-partial')) payload.set(hours.name, hours.defaultValue);
      else if (!(Number(hours.value) > 0 && Number(hours.value) < Number(hours.defaultValue))) {
        notice(feedback, 'Escribe un valor positivo menor que las horas completadas.', true);
        hours.focus();
        return;
      }
    }
    if (form.hasAttribute('data-withdraw') && !confirm('¿Retirar a este participante?')) return;
    if (['rechazar', 'corregir'].includes(action) && !confirm('¿Guardar esta decisión en el historial?')) return;
    const preserved = filters().map(value);
    const teacherQuery = root.querySelector('[data-docente-search]')?.value || '';
    const participant = dialog?.trigger?.closest('tr').dataset.participant;
    const buttons = [...form.elements].filter((item) => item.type === 'submit' && !item.disabled);
    posting = true;
    form.setAttribute('aria-busy', 'true');
    buttons.forEach((item) => { item.disabled = true; });
    notice(feedback, 'Guardando…');
    try {
      const response = await fetch(form.action, { method: 'POST', body: payload });
      const html = new DOMParser().parseFromString(await response.text(), 'text/html');
      const fresh = html.getElementById(root.id);
      const message = html.querySelector('[data-sigecap-message]');
      if (!response.ok || !fresh || !message) throw new Error();
      dialog?.close();
      root.replaceWith(fresh);
      root = fresh;
      enhance();
      // Tras agregar a alguien se mantiene la búsqueda, para seguir agregando sin volver a escribir.
      const teacherSearch = root.querySelector('[data-docente-search]');
      if (teacherSearch && teacherQuery) {
        teacherSearch.value = teacherQuery;
        searchTeachers();
      }
      filters().forEach((input, i) => {
        if (input.type === 'checkbox') input.checked = preserved[i];
        else if (input.tagName !== 'SELECT' || [...input.options].some((o) => o.value === preserved[i])) {
          input.value = preserved[i];
        }
      });
      filter();
      const error = message.dataset.sigecapMessage.includes('error');
      const trigger = rows().find((row) => row.dataset.participant === participant && !row.hidden)?.querySelector('summary');
      if (error && trigger) {
        review(trigger);
        notice(root.querySelector('[data-review-status]'), message.textContent.trim(), true);
      } else {
        notice(root.querySelector('[data-panel-status]'), message.textContent.trim(), error);
        (trigger || root.querySelector('h2')).focus();
      }
    } catch {
      notice(feedback, 'No se pudo confirmar el resultado. Actualiza la ficha antes de volver a intentarlo.', true);
    } finally {
      posting = false;
      buttons.forEach((item) => { item.disabled = false; });
      form.removeAttribute('aria-busy');
    }
  });

  enhance();
})();
