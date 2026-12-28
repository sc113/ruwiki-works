'use strict';

// Элементы управления появляются только после проверки общей сессии на сервере.
function createSelection(data, fullTitle) {
  const api = '/rules-map/api/selection';
  const excludedIds = new Map();
  const pending = new Set();
  const errors = new Map();
  let admin;

  function button(text, title, action) {
    const node = document.createElement('button');
    node.type = 'button';
    node.textContent = text;
    node.title = title;
    node.onclick = action;
    return node;
  }

  async function save(id, title, mode) {
    if (pending.has(id)) return;
    pending.add(id);
    errors.delete(id);
    update(id);
    try {
      const body = new URLSearchParams({csrf:admin.csrf, page:id, title, mode});
      const response = await fetch(api,{method:'POST', body, cache:'no-store', credentials:'same-origin'});
      if (!response.ok) {
        errors.set(id,response.status === 409 ? 'Снимок обновился. Обновите страницу.' :
          'Не сохранено. Проверьте вход и обновите страницу.');
        return;
      }
      const result = await response.json();
      if (result.page !== id || result.mode !== mode) throw Error();
      admin.choices[id] = mode;
    } catch {
      errors.set(id,'Не удалось подтвердить сохранение. Обновите страницу.');
    } finally {
      pending.delete(id);
      update(id);
    }
  }

  function update(id) {
    for (const box of document.querySelectorAll('[data-selection="' + id + '"]')) box.redraw();
  }

  function controls(id, title, included) {
    const box = document.createElement('div');
    box.className = 'selection-actions';
    box.dataset.selection = id;
    box.setAttribute('aria-live','polite');
    box.redraw = () => {
      box.replaceChildren();
      const mode = admin.choices[id] || 'auto';
      const target = included ? 'exclude' : 'include';
      const busy = pending.has(id);
      const changed = mode === target;
      if (busy) box.textContent = 'Сохранение…';
      else {
        if (!changed) {
          const label = included ? 'Исключить' : 'На карту';
          const action = button(label,label + ' · ' + title,() => save(id,title,target));
          action.setAttribute('aria-label',label + ' · ' + title);
          box.append(action);
        }
        if (mode !== 'auto') {
          const status = document.createElement('small');
          status.textContent = changed ? (included ? 'Будет исключена' : 'Будет добавлена') : 'Вручную';
          const reset = button('Авто','Вернуть автоматический отбор',() => save(id,title,'auto'));
          reset.className = 'text-btn';
          reset.setAttribute('aria-label','Вернуть автоматический отбор · ' + title);
          box.append(status,reset);
        }
      }
      if (errors.has(id)) {
        const warning = document.createElement('small');
        warning.className = 'selection-error';
        warning.textContent = errors.get(id);
        box.append(warning);
      }
    };
    box.redraw();
    return box;
  }

  function card(panel,page) {
    if (!admin || panel.querySelector('.selection-actions')) return;
    const actions = panel.querySelector('.actions');
    if (!actions) return;
    const area = document.createElement('div');
    area.className = 'selection-card';
    const when = document.createElement('small');
    when.textContent = admin.when;
    area.append(controls(page.id,fullTitle(page),true),when);
    actions.after(area);
  }

  function excluded(link) {
    if (!admin) return;
    const id = excludedIds.get(link.title);
    if (!id || link.closest('.selection-row')) return;
    const row = document.createElement('div');
    row.className = 'selection-row';
    link.replaceWith(row);
    row.append(link,controls(id,link.title,false));
  }

  function activate(info) {
    if (!info.admin) return;
    admin = info;
    for (const branches of Object.values(data.exclusionIndex)) {
      for (const {root,tails,ids} of branches) {
        if (ids) tails.forEach((tail,i) => excludedIds.set(root+tail,ids[i]));
      }
    }
    const panel = document.getElementById('panel');
    const page = data.pages.find(p => p.id === Number(new URLSearchParams(location.hash.slice(1)).get('page')));
    if (page) card(panel,page);
    const note = document.createElement('p');
    note.className = 'selection-note';
    note.textContent = 'Решения сохраняются сразу. ' + info.when + '. «Авто» возвращает обычный отбор.';
    document.querySelector('.excluded-search').before(note);
    document.querySelectorAll('.excluded-link').forEach(excluded);
    const settings = document.createElement('a');
    settings.href = info.settings;
    settings.textContent = 'Настройки и задания';
    const logout = document.createElement('form');
    logout.method = 'post';
    logout.action = '/logout';
    const token = document.createElement('input');
    token.type = 'hidden';
    token.name = 'csrf';
    token.value = info.csrf;
    const exit = document.createElement('button');
    exit.className = 'text-btn';
    exit.textContent = 'Выйти';
    exit.title = 'Выйти из Ruwiki Works и карты';
    logout.append(token,exit);
    document.querySelector('footer .credit').before(settings, logout);
  }

  if (/^https?:$/.test(location.protocol) && /^\/rules-map\/?$/.test(location.pathname)) {
    const catalog = document.createElement('a');
    catalog.href = '/';
    catalog.textContent = 'ruwiki works';
    document.querySelector('footer .credit').prepend(catalog);
    fetch(api,{cache:'no-store',credentials:'same-origin'})
      .then(response => response.ok ? response.json() : {admin:false})
      .then(activate).catch(() => {});
  }
  return {card,excluded};
}
