const references = [
  ['properties', 'Свойства Викиданных', 'Названия, описания, алиасы и типы свойств на русском и английском языках'],
  ['external', 'Шаблон «Внешние ссылки»', 'Свойства из модуля External links/data'],
];
const catalog = [
  ['catalog', 'Каталог карточек', 'Названия для поиска и список самых используемых шаблонов'],
  ['checks', 'Проверка шаблонов', 'Наличие и разбор «Карточки» у популярных шаблонов'],
  ['counts', 'Счётчики включений', 'Число статей у каждого шаблона в списке самых используемых'],
];
const selected = [
  ['inclusions', 'Включения карточки', 'Прямые включения и счётчики перенаправлений'],
  ['rating', 'Рейтинг свойств', 'Сканирование статей и подсчёт свойств связанных элементов Викиданных'],
];
const date = new Intl.DateTimeFormat('ru', {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
const fullDate = new Intl.DateTimeFormat('ru', {dateStyle: 'medium', timeStyle: 'short'});
const now = () => Date.now() / 1000;
function nextHint(stamp) {
  return 'Можно обновить ' + fullDate.format(new Date(stamp * 1000));
}

export function setCooldown(button, nextAt) {
  clearTimeout(button.unlockTimer);
  button.unlockTimer = undefined;
  button.dataset.defaultHint ??= button.dataset.tooltip;
  button.disabled = nextAt > now();
  button.dataset.tooltip = button.disabled ? nextHint(nextAt) : button.dataset.defaultHint;
  if (button.disabled) button.unlockTimer = setTimeout(() => setCooldown(button, nextAt), (nextAt - now()) * 1000 + 100);
}

export function autoIntervalLabel(seconds) {
  if (!seconds) return 'При обращении';
  const days = Math.floor(seconds / 86400);
  const hours = (seconds % 86400) / 3600;
  return [days && days + 'д', hours && hours + 'ч'].filter(Boolean).join(' ');
}

export function updateLabel(seconds) {
  if (seconds <= 0) return 'Обновить';
  const total = Math.ceil(seconds / 60);
  const hours = Math.floor(total / 60);
  const minutes = total % 60;
  return 'Доступно через ' + hours + 'ч' + String(minutes).padStart(2, '0') + 'м';
}

export function ratingLabel(entry) {
  const states = {
    opened: entry.cached ? 'Из кэша' : '—', shared: 'Общий запуск', queued: 'В очереди',
    running: entry.readAt ? 'Чтение ВД' : 'Сбор статей', done: 'Готов',
    failed: 'Ошибка', interrupted: 'Прервано',
  };
  return states[entry.state] ?? '—';
}

function attachStatistics(dialog, api, el, refreshData) {
  const get = id => document.getElementById(id);
  const tabs = [get('datasets-tab'), get('statistics-tab')];
  const panel = get('statistics');
  const summary = get('statistics-summary');
  const table = panel.querySelector('.activity-table');
  const rows = get('statistics-rows');
  const message = get('statistics-message');
  const pages = get('statistics-pages');
  const prev = get('statistics-prev');
  const next = get('statistics-next');
  const reload = get('statistics-refresh');
  const clock = new Intl.DateTimeFormat('ru', {
    timeZone: 'Europe/Moscow', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
  });
  let version = 0;
  let offset = 0;
  let size = 0;

  function timestamp(value) {
    const time = el('time', clock.format(value * 1000));
    time.dateTime = new Date(value * 1000).toISOString();
    return time;
  }

  function renderRow(entry) {
    const row = el('tr');
    const requested = el('td');
    requested.append(timestamp(entry.requestedAt));
    const name = el('td');
    const link = el('a', entry.title);
    link.href = document.documentElement.dataset.root + '?' + new URLSearchParams({template: entry.title});
    link.target = '_blank';
    link.rel = 'noopener';
    name.append(link);
    const read = el('td', entry.readAt ? 'Да' : 'Нет', entry.readAt ? 'read-wd' : 'muted');
    if (entry.readAt) read.append(timestamp(entry.readAt));
    const rating = el('td', ratingLabel(entry));
    rating.dataset.state = entry.state;
    const expiry = el('td');
    expiry.append(entry.expiresAt ? timestamp(entry.expiresAt) : '—');
    row.append(requested, name, read, rating, expiry);
    return row;
  }

  function clear() {
    ++version;
    summary.replaceChildren();
    rows.replaceChildren();
    message.textContent = '';
    table.hidden = pages.hidden = true;
  }

  async function load(start) {
    const id = ++version;
    reload.disabled = prev.disabled = next.disabled = true;
    message.textContent = 'Загружаем статистику…';
    try {
      const data = await api('/api/statistics?offset=' + start);
      if (id !== version) return;
      if (start && !data.rows.length) return load(0);
      offset = start;
      size = data.pageSize;
      message.textContent = data.total ? '' : 'За последние сутки запросов ещё нет.';
      summary.replaceChildren(...[['Запросов', data.total], ['Карточек', data.cards],
        ['Из кэша', data.hits], ['Чтений ВД', data.reads]].map(([label, count]) => {
        const item = el('div', label);
        item.append(el('strong', count.toLocaleString('ru')));
        return item;
      }));
      rows.replaceChildren(...data.rows.map(renderRow));
      table.hidden = !data.rows.length;
      table.scrollTop = 0;
      pages.hidden = data.total <= size;
      get('statistics-range').textContent = `${offset + 1}–${offset + data.rows.length} из ${data.total}`;
      prev.disabled = offset === 0;
      next.disabled = offset + size >= data.total;
    } catch (error) {
      if (id !== version) return;
      clear();
      message.textContent = error.message;
    } finally {
      if (id === version || table.hidden) reload.disabled = false;
    }
  }

  function select(index) {
    tabs.forEach((tab, i) => {
      tab.tabIndex = i === index ? 0 : -1;
      tab.setAttribute('aria-selected', String(i === index));
      get(tab.getAttribute('aria-controls')).hidden = i !== index;
    });
    clear();
    if (index) void load(0);
    else if (dialog.open) void refreshData();
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => select(index));
    tab.addEventListener('keydown', event => {
      const target = {ArrowLeft: 1 - index, ArrowRight: 1 - index, Home: 0, End: 1}[event.key];
      if (target === undefined) return;
      event.preventDefault();
      tabs[target].focus();
      select(target);
    });
  });
  reload.addEventListener('click', () => load(0));
  prev.addEventListener('click', () => load(Math.max(0, offset - size)));
  next.addEventListener('click', () => load(offset + size));
  dialog.addEventListener('close', () => select(0));
}

export function attachUpdates({api, el, context, onUpdated, scan, inclusions}) {
  const dialog = document.getElementById('updates');
  const list = document.getElementById('update-list');
  const notice = document.getElementById('update-message');
  const rows = new Map();
  const pending = new Set();
  const datasets = document.getElementById('datasets');
  if (document.getElementById('statistics-tab')) attachStatistics(dialog, api, el, refresh);
  let timer;
  let current;
  let request = 0;

  function group(title, definitions) {
    const section = el('section', '', 'update-group');
    section.append(el('h3', title), el('span', 'Обновлено', 'update-column'),
      el('span', 'Автообновление', 'update-column'), el('span', 'Ручное обновление кэша', 'update-column'));
    for (const [key, name, hint] of definitions) {
      const row = el('div', '', 'update-row');
      const label = el('span', name, 'update-name');
      label.dataset.tooltip = hint;
      const stamp = el('time', '…');
      const automatic = el('span', '…', 'update-auto');
      const button = el('button', 'Обновить', 'secondary');
      button.type = 'button';
      button.disabled = true;
      button.setAttribute('aria-label', 'Обновить · ' + name);
      button.addEventListener('click', () => refresh(key));
      const error = el('span', '', 'update-error');
      label.append(error);
      row.append(label, stamp, automatic, button);
      section.append(row);
      rows.set(key, {button, stamp, automatic, error});
    }
    list.append(section);
  }

  function display(key, data) {
    const {button, stamp, automatic, error} = rows.get(key);
    const remaining = data.nextAt - now();
    const busy = data.refreshing || (key === 'rating' && context().scanning);
    button.disabled = busy || data.unavailable || remaining > 0;
    button.textContent = busy ? 'Обновляем…' : updateLabel(remaining);
    button.dataset.tooltip = data.unavailable ? 'Сначала обновите каталог' : remaining > 0
      ? nextHint(data.nextAt) : key === 'rating' ? 'Заново собрать статьи и пересчитать рейтинг'
        : data.interval ? 'Интервал ручного обновления · ' + data.interval / 3600 + ' ч' : 'Обновить сейчас';
    error.textContent = data.failed && !busy ? 'Не удалось обновить' : '';
    stamp.textContent = data.checkedAt ? date.format(data.checkedAt * 1000) : 'Нет данных';
    automatic.textContent = autoIntervalLabel(data.autoInterval);
    if (data.autoInterval) {
      automatic.dataset.tooltip = data.checkedAt ? 'Следующее обновление · ' +
        fullDate.format((data.checkedAt + data.autoInterval) * 1000) : 'Обновление в фоне';
    } else {
      automatic.dataset.tooltip = key === 'rating' ? 'Пересчёт при запуске сканирования' : 'Проверка при открытии карточки';
    }
    if (data.checkedAt) {
      stamp.dateTime = new Date(data.checkedAt * 1000).toISOString();
      stamp.dataset.tooltip = (['counts', 'checks', 'inclusions'].includes(key) ? 'Самая ранняя проверка в группе · ' : '') +
        fullDate.format(data.checkedAt * 1000);
    }
  }

  async function refresh(key) {
    clearTimeout(timer);
    const id = ++request;
    const title = current.title;
    const post = key && key !== 'rating' && key !== 'inclusions';
    if (key) {
      const {button} = rows.get(key);
      button.disabled = true;
      button.textContent = 'Обновляем…';
      if (post) pending.add(key);
    }
    try {
      if (key === 'rating') await scan();
      if (key === 'inclusions') await inclusions();
      const query = title ? '?' + new URLSearchParams({title}) : '';
      const data = await api('/api/updates' + (post ? '/' + key : '') + query, {method: post ? 'POST' : 'GET'});
      if (id !== request) return;
      notice.hidden = true;
      for (const [name, status] of Object.entries(data)) {
        if (rows.has(name)) display(name, status);
        if (!status.refreshing && pending.delete(name) && !status.failed) {
          await onUpdated(name, status);
        }
      }
      const busy = context().scanning || Object.values(data).some(item => item.refreshing);
      if (id === request && ((dialog.open && !datasets.hidden) || pending.size)) {
        const remaining = Object.values(data).map(item => item.nextAt - now()).filter(n => n > 0);
        const nextMinute = Math.min(60, ...remaining.map(n => n % 60 || 60));
        timer = setTimeout(() => refresh(), busy ? 1500 : nextMinute * 1000 + 100);
      }
    } catch (error) {
      if (id !== request) return;
      notice.textContent = error.message;
      notice.hidden = false;
      if ((dialog.open && !datasets.hidden) || pending.size) timer = setTimeout(() => refresh(), 5000);
    }
  }

  document.getElementById('open-updates').addEventListener('click', () => {
    current = context();
    rows.clear();
    list.replaceChildren();
    notice.hidden = true;
    group('Справочники', references);
    group('Каталог и популярные карточки', catalog);
    if (current.title) group(current.title, current.supported ? selected : selected.slice(0, 1));
    dialog.showModal();
    void refresh();
  });
  dialog.addEventListener('close', () => { if (!pending.size) clearTimeout(timer); });
}
