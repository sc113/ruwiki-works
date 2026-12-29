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

export function attachUpdates({api, el, context, onUpdated, scan, inclusions}) {
  const dialog = document.getElementById('updates');
  const list = document.getElementById('update-list');
  const notice = document.getElementById('update-message');
  const rows = new Map();
  const pending = new Set();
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
      if (id === request && (dialog.open || pending.size)) {
        const remaining = Object.values(data).map(item => item.nextAt - now()).filter(n => n > 0);
        const nextMinute = Math.min(60, ...remaining.map(n => n % 60 || 60));
        timer = setTimeout(() => refresh(), busy ? 1500 : nextMinute * 1000 + 100);
      }
    } catch (error) {
      if (id !== request) return;
      notice.textContent = error.message;
      notice.hidden = false;
      if (dialog.open || pending.size) timer = setTimeout(() => refresh(), 5000);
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
