import {applyWikidataSelections, codeCorrection, compareParameterNames, parameterTypes, planNewFields, resolved, serialize, serviceOrder, tableRows, tdCorrection, text, updateParameter,
  wikidataBlock, withoutPatrolPosition, writeText} from './draft.mjs';
import {attachAutocomplete} from './autocomplete.mjs';
import {attachLandingGradient} from './landing-gradient.mjs';
import {attachUpdates, setCooldown} from './updates.mjs';

const $ = id => document.getElementById(id);
const {root, csrf} = document.documentElement.dataset;
const syncLandingGradient = attachLandingGradient($('landing-shader'));
const el = (tag, content = '', css = '') => {
  const node = document.createElement(tag);
  if (content) node.textContent = content;
  if (css) node.className = css;
  return node;
};
const emptyValue = () => el('span', '–', 'empty-value');
const link = (label, href, css = '') => {
  const node = el('a', label, css);
  node.href = href;
  if (href.startsWith('https://')) {
    node.target = '_blank';
    node.rel = 'noopener noreferrer';
  }
  return node;
};
const wd = id => `https://www.wikidata.org/wiki/Property:${id}`;
const wiki = title => 'https://ru.wikipedia.org/wiki/' + encodeURIComponent(title.replaceAll(' ', '_'));
const amount = new Intl.NumberFormat('ru');
const fraction = new Intl.NumberFormat('ru', {style: 'percent', maximumFractionDigits: 1});
const revisionDate = new Intl.DateTimeFormat('ru', {dateStyle: 'medium'});
const countDate = new Intl.DateTimeFormat('ru', {dateStyle: 'medium', timeStyle: 'short'});
const alphabetic = new Intl.Collator('ru');
const pluralRules = new Intl.PluralRules('ru');
const count = n => amount.format(n);
const RANKING_PREVIEW = 50;
const SHORT_COLUMN_LABELS = {
  name: 'Пар.', alias: 'Али.', code: 'Поле', heading: 'Заг.', property: 'ВД', issue: 'TD',
  description: 'Опис.', descriptions: 'Описание', example: 'Прим.', type: 'Тип',
  number: 'Ном.', label: 'Ярл.', count: 'Эл.', share: 'Доля', action: 'Нов.', externalLinks: 'ВС',
};
const RANK_GROUPS = ['main-properties', 'external-properties', 'media-ratings'];
const INACTIVE_EXTERNAL_LINKS = new Set(['P646', 'P2671', 'P3417']);
const EXCLUDED_NEW_FIELDS = new Set([
  'P443', 'P5008', 'P6104', 'P935', 'P948', 'P1343',
  // Topics, lists, category structure and tracking categories
  'P301', 'P910', 'P971', 'P1753', 'P1754', 'P2875', 'P3709', 'P3713', 'P3734',
  'P4224', 'P4329', 'P6186', 'P7084', 'P9926', 'P14387', 'P15041',
  // Categories for places, people, works and organizations
  'P1200', 'P1464', 'P1465', 'P1740', 'P1791', 'P1792', 'P2517', 'P3876', 'P4195',
  'P5996', 'P6112', 'P6365', 'P10280', 'P12686', 'P12687', 'P14122',
  // Commons and media categories
  'P2033', 'P7561', 'P7782', 'P7861', 'P7867', 'P8464', 'P8596', 'P8933', 'P8989',
  // Wikimedia templates
  'P1423', 'P1424', 'P1472', 'P2667', 'P3858',
]);
const RANK_COLUMNS = [
  ['Номер', 'number', true, 'rank-number'],
  ['Ярлык ВД', 'label', true, 'rank-label-cell'],
  ['Заголовок в карточке', 'heading'],
  ['Поле в коде', 'code', false, 'rank-code-header'],
  ['Элементы', 'count', true, 'numeric'],
  ['Доля', 'share', true, 'numeric'],
  ['Новый параметр', 'action', true, 'rank-new-cell'],
];
const EXTERNAL_COLUMNS = [
  ...RANK_COLUMNS.slice(0, 2),
  ['Внешние ссылки', 'externalLinks', true, 'rank-external'],
  ...RANK_COLUMNS.slice(2).filter(([, key]) => key !== 'action'),
];
const ACTIONS = ['new', 'expand'];
const WORKFLOWS = [...ACTIONS, 'repair'];
const CFUP_HELP = 'Check for unknown parameters — модуль проверки имён параметров при включении шаблона.';

const state = {generation: 0, info: null, card: null, td: null, draft: null, undo: [], rating: null, edit: null,
  columns: new Map(), rankingColumns: new Map(), suggestions: new Map(), workflow: ACTIONS[0], fullMode: false,
  rankingDescriptions: false, codeChanges: [], codeUndo: [],
  allMainProperties: false, ratingLoading: false, ratingChecked: false, newFields: new Map(), newFieldProperty: null};
const wideTables = new Set();
const widthKey = 'kartoteka-wide-tables';
try {
  const saved = (localStorage.getItem(widthKey) ?? '').split(',');
  for (const mode of WORKFLOWS) if (saved.includes(mode)) wideTables.add(mode);
} catch {
  // Width can still be changed within the current tab.
}
let cardLoad;
let picker;
let newFieldChoices = [];
let newFieldBefore = null;
let newFieldBeforeDraft = null;
let popularLoading = false;
let popularTimer;
let popularTitles;
let popularLimit = 15;
let catalogRequest;
let inclusionLinks;
const popularBadges = new Map();
const cachedCounts = new Map();
let unsupportedTitles = new Set();
let failedTitles = new Set();

function message(id, label = '', error = false) {
  const node = $(id);
  node.hidden = !label;
  node.textContent = label;
  node.classList.toggle('error', error);
}

function attachTooltips() {
  const tooltip = $('ui-tooltip');
  let anchor;
  let timer;

  function hide() {
    clearTimeout(timer);
    if (anchor) {
      const descriptions = (anchor.getAttribute('aria-describedby') ?? '').split(' ').filter(id => id && id !== tooltip.id);
      if (descriptions.length) anchor.setAttribute('aria-describedby', descriptions.join(' '));
      else anchor.removeAttribute('aria-describedby');
    }
    anchor = undefined;
    tooltip.hidden = true;
  }

  function schedule(target, delay) {
    if (target === anchor && !tooltip.hidden) {
      clearTimeout(timer);
      return;
    }
    hide();
    timer = setTimeout(() => {
      if (!target.isConnected || !target.dataset.tooltip) return;
      (target.closest('dialog[open]') ?? document.body).append(tooltip);
      anchor = target;
      tooltip.textContent = target.dataset.tooltip;
      if (target.getAttribute('aria-label') !== tooltip.textContent) {
        const existing = target.getAttribute('aria-describedby');
        target.setAttribute('aria-describedby', existing ? existing + ' ' + tooltip.id : tooltip.id);
      }
      tooltip.hidden = false;
      const rect = target.getBoundingClientRect();
      const center = (rect.left + rect.right) / 2;
      const left = Math.max(8, Math.min(center - tooltip.offsetWidth / 2, window.innerWidth - tooltip.offsetWidth - 8));
      const above = rect.top >= tooltip.offsetHeight + 16;
      tooltip.classList.toggle('below', !above);
      tooltip.style.left = left + 'px';
      tooltip.style.top = (above ? rect.top - tooltip.offsetHeight - 8 : rect.bottom + 8) + 'px';
      tooltip.style.setProperty('--tip-arrow', (center - left) + 'px');
    }, delay);
  }

  document.addEventListener('pointerover', event => {
    if (event.pointerType === 'touch') return;
    if (tooltip.contains(event.target)) clearTimeout(timer);
    else {
      const target = event.target.closest('[data-tooltip]');
      if (target?.dataset.tooltip && !target.contains(event.relatedTarget)) schedule(target, 260);
    }
  });
  document.addEventListener('pointerout', event => {
    const from = tooltip.contains(event.target) ? tooltip : event.target.closest('[data-tooltip]');
    if (!from || from.contains(event.relatedTarget) || tooltip.contains(event.relatedTarget) || anchor?.contains(event.relatedTarget)) return;
    clearTimeout(timer);
    if (anchor && document.activeElement !== anchor) timer = setTimeout(hide, 140);
  });
  document.addEventListener('focusin', event => {
    const target = event.target.closest('[data-tooltip]');
    if (target?.dataset.tooltip && event.target.matches(':focus-visible')) schedule(target, 80);
  });
  document.addEventListener('focusout', event => { if (anchor?.contains(event.target)) hide(); });
  document.addEventListener('pointerdown', hide);
  document.addEventListener('click', event => {
    const badge = event.target.closest('.property-condition');
    if (badge) schedule(badge, 0);
  });
  document.addEventListener('scroll', () => { if (anchor) hide(); }, true);
  document.addEventListener('keydown', event => { if (event.key === 'Escape') hide(); });
  window.addEventListener('resize', hide);
}

async function api(path, options) {
  let response;
  if (csrf && options?.method === 'POST') {
    options = {...options, headers: {...options.headers, 'X-CSRF-Token': csrf}};
  }
  try {
    response = await fetch(root + path, options);
  } catch {
    throw new Error('Сервер «Картотеки» недоступен. Проверьте, что приложение запущено, и повторите запрос.');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error(data?.error || 'Сервер не ответил. Попробуйте ещё раз.');
  return data;
}

function showCatalogTotal(total) {
  if (Number.isInteger(total)) message('catalog-total', 'Карточек в каталоге · ' + count(total));
}

function loadCatalog() {
  catalogRequest ??= api('/api/catalog').then(({titles, catalogCount}) => {
    showCatalogTotal(catalogCount);
    return titles;
  }).catch(error => {
    catalogRequest = null;
    throw error;
  });
  return catalogRequest;
}

async function loadPopular(force = false) {
  clearTimeout(popularTimer);
  if (!$('popular').open || popularLoading) return;
  popularLoading = true;
  $('popular-refresh').disabled = true;
  const forced = force;
  let nextAt;
  if (force || !popularTitles) message('popular-status', force ? 'Обновляем список…' : 'Загружаем список…');
  const lastChecked = $('popular-checked').dateTime;
  try {
    do {
      const data = await api('/api/popular', force ? {method: 'POST'} : undefined);
      nextAt = data.nextAt;
      showCatalogTotal(data.catalogCount);
      force = false;
      const changed = popularTitles?.length !== data.titles.length ||
        popularTitles.some((title, index) => title !== data.titles[index]);
      popularTitles = data.titles;
      unsupportedTitles = new Set(data.unsupported);
      failedTitles = new Set(data.parseFailed);
      cachedCounts.clear();
      for (const [title, stored] of Object.entries(data.counts)) cachedCounts.set(title, stored);
      if (changed) {
        const focusTitle = document.activeElement?.closest('.popular-card')?.dataset.title;
        $('popular-lists').replaceChildren();
        popularBadges.clear();
        $('popular-footer').hidden = true;
        showMorePopular();
        if (focusTitle) {
          const button = popularBadges.get(focusTitle)?.parentElement;
          (button && !button.parentElement.hidden ? button : $('popular').querySelector('summary')).focus({preventScroll: true});
        }
      } else updatePopularList();
      const stamp = $('popular-checked');
      const date = new Date(data.checkedAt * 1000);
      stamp.hidden = !data.checkedAt;
      if (data.checkedAt) {
        stamp.dateTime = date.toISOString();
        stamp.textContent = `Сводка · ${revisionDate.format(date)}`;
        stamp.dataset.tooltip = `Список проверен ${countDate.format(date)}. Порядок задаёт сводка MediaWiki, дополнительные места берём из последнего результата Quarry № 111756. Дата подсчёта статей указана у каждой карточки.`;
      }
      if (forced && lastChecked && !data.refreshing && stamp.dateTime === lastChecked) {
        message('popular-status', 'Не удалось обновить сводку. Показан сохранённый список.', true);
        break;
      }
      message('popular-status', popularTitles.length ? '' : data.refreshing ? 'Проверяем карточки…' : 'В сводке пока нет карточек.');
      if (!data.refreshing || !$('popular').open) break;
      // Background counts can take several minutes after a catalog refresh.
      if (csrf && !data.catalogRefreshing) {
        popularTimer = setTimeout(() => loadPopular(), 2000);
        break;
      }
      await new Promise(resolve => setTimeout(resolve, 2000));
    } while ($('popular').open);
  } catch (error) {
    message('popular-status', error.message, true);
  } finally {
    popularLoading = false;
    setCooldown($('popular-refresh'), nextAt);
  }
}

function unsuitablePopular(title) {
  return unsupportedTitles.has(title) || failedTitles.has(title);
}

function updatePopularList() {
  if (!popularTitles?.length) return;
  const filter = $('popular-filter');
  const hideUnsuitablePopular = !filter.checked;
  let end = 0;
  let matches = 0;
  while (end < popularTitles.length && matches < popularLimit) {
    if (!hideUnsuitablePopular || !unsuitablePopular(popularTitles[end])) matches++;
    end++;
  }
  if (hideUnsuitablePopular && !popularTitles.slice(end).some(title => !unsuitablePopular(title))) {
    end = popularTitles.length;
  }
  appendPopularItems(end);
  const list = $('popular-lists').firstElementChild;
  let visible = 0;
  for (const [title, badge] of popularBadges) {
    const button = badge.parentElement;
    const item = button.parentElement;
    const failed = failedTitles.has(title);
    const unsupported = unsuitablePopular(title);
    const note = failed ? 'Вызов «Карточки» найден, но код не удалось разобрать'
      : unsupported ? 'В последней проверенной версии не найден вызов «Карточки»' : '';
    const losingFocus = hideUnsuitablePopular && unsupported && button === document.activeElement;
    item.hidden = hideUnsuitablePopular && unsupported;
    if (losingFocus) filter.focus({preventScroll: true});
    if (!item.hidden) button.querySelector('.popular-rank').textContent = String(++visible);
    button.classList.toggle('unsupported', unsupported);
    button.classList.toggle('parse-failed', failed);
    button.dataset.tooltip = note;
    button.querySelector('.popular-note').textContent = note;
    const stored = cachedCounts.get(title);
    badge.hidden = !stored;
    if (!stored) continue;
    const date = countDate.format(stored.checkedAt * 1000);
    badge.textContent = count(stored.articles);
    badge.dataset.tooltip = `Статей · ${date}`;
  }
  list.style.setProperty('--popular-rows-wide', Math.max(1, Math.ceil(visible / 3)));
  list.style.setProperty('--popular-rows-medium', Math.max(1, Math.ceil(visible / 2)));
  const remaining = popularTitles.slice(popularBadges.size).filter(title => !hideUnsuitablePopular || !unsuitablePopular(title)).length;
  const more = $('popular-more');
  more.hidden = !remaining;
  if (remaining) more.textContent = `Показать ещё ${Math.min(15, remaining)}`;
  if (more.hidden && visible < popularBadges.size) $('popular-filter-control').hidden = false;
  $('popular-footer').hidden = more.hidden && $('popular-filter-control').hidden;
}

function updatePopularFilter() {
  const control = $('popular-filter-control');
  const before = control.getBoundingClientRect().bottom;
  const showAll = $('popular-filter').checked;
  popularLimit = [...popularBadges.keys()].filter(title => showAll || !unsuitablePopular(title)).length;
  updatePopularList();
  window.scrollBy({top: control.getBoundingClientRect().bottom - before, behavior: 'instant'});
}

function appendPopularItems(end) {
  const items = popularTitles.slice(popularBadges.size, end);
  if (!items.length) return;
  const container = $('popular-lists');
  const list = container.firstElementChild ?? container.appendChild(el('ol', '', 'popular-list'));
  list.setAttribute('role', 'list');
  list.setAttribute('aria-label', 'Места в рейтинге');
  items.forEach(title => {
    const rank = el('span', '', 'popular-rank');
    const articles = el('span', '', 'popular-count');
    articles.hidden = true;
    popularBadges.set(title, articles);
    const button = el('button', '', 'popular-card');
    button.type = 'button';
    button.dataset.title = title;
    const note = el('span', '', 'sr-only popular-note');
    button.append(rank, el('span', title, 'popular-title'), note, articles);
    button.addEventListener('click', () => {
      $('popular').open = false;
      $('popular').querySelector('summary').focus();
      $('title').value = title;
      $('search-form').requestSubmit();
    });
    const item = el('li');
    item.append(button);
    list.append(item);
  });
}

function showMorePopular(event) {
  const start = popularBadges.size;
  const more = $('popular-more');
  const previousBottom = event ? more.getBoundingClientRect().bottom : 0;
  const container = $('popular-lists');
  if (event) {
    $('popular-filter-control').hidden = false;
    popularLimit += 15;
  }
  const animate = !matchMedia('(prefers-reduced-motion: reduce)').matches;
  const previous = new Map();
  if (animate) {
    for (const item of container.firstElementChild?.children ?? []) {
      if (!item.hidden) previous.set(item, item.getBoundingClientRect());
      for (const animation of item.getAnimations()) animation.cancel();
    }
  }
  updatePopularList();
  const list = container.firstElementChild;
  if (!list) return;
  if (animate) {
    [...list.children].filter(item => !item.hidden).forEach((item, index) => {
      const before = previous.get(item);
      if (before) {
        const after = item.getBoundingClientRect();
        const x = before.left - after.left;
        const y = before.top - after.top;
        if (x || y) {
          item.animate([{transform: `translate(${x}px, ${y}px)`}, {transform: 'none'}],
            {duration: 320, easing: 'ease-in-out'});
        }
      } else {
        item.animate([{opacity: 0, transform: 'translateY(5px)'}, {opacity: 1, transform: 'none'}],
          {duration: 180, delay: (start ? 100 : 0) + (index - previous.size) * 9, easing: 'ease-out', fill: 'backwards'});
      }
    });
  }
  if (event) {
    const target = more.hidden ? $('popular-filter') : more;
    target.focus({preventScroll: true});
    const desiredBottom = Math.min(previousBottom, window.innerHeight - 16);
    const offset = more.hidden ? $('popular-filter-control') : more;
    const distance = offset.getBoundingClientRect().bottom - desiredBottom;
    if (distance > 0) window.scrollBy({top: distance, behavior: animate ? 'smooth' : 'instant'});
  }
}

function forCard(path, signal) {
  const query = new URLSearchParams({title: state.info.title, revision: state.info.revision});
  return api(`/api/${path}?${query}`, {signal});
}

function cancelCardLoad() {
  if (!cardLoad) return;
  cardLoad.controller.abort();
  cardLoad = undefined;
  $('search-form').removeAttribute('aria-busy');
  message('search-message');
  if (!state.card) message('load-message');
  if (state.card?.supported && !state.td) message('td-message');
}

function setDraftOpen(kind, open) {
  const button = $(kind + '-nav');
  $(kind + '-workspace').hidden = !open;
  button.setAttribute('aria-expanded', String(open));
  button.querySelector('span').textContent = (open ? 'Свернуть ' : 'Раскрыть ') + (kind === 'td' ? 'TD' : 'код');
  button.dataset.tooltip = kind === 'td' ? 'Рабочая версия TemplateData' : 'Код шаблона с выбранными правками';
}

function closeDrafts() {
  for (const kind of ['source', 'td']) {
    setDraftOpen(kind, false);
    $(kind + '-nav').classList.remove('is-edited');
    $(kind + '-nav').disabled = true;
    $(kind + '-text').textContent = '';
    message(kind + '-copy-message');
  }
}

function clearRanking() {
  newFieldChoices = [];
  for (const id of RANK_GROUPS) $(id + '-rows').replaceChildren();
}

function selectCard(info) {
  ++state.generation;
  clearRanking();
  Object.assign(state, {info, card: null, td: null, draft: null, undo: [], rating: null, codeChanges: [], codeUndo: [],
    columns: new Map(), suggestions: new Map(), ratingLoading: false, ratingChecked: false, newFields: new Map(), newFieldProperty: null});
  if ($('property-picker').open) $('property-picker').close();
  if ($('new-field-dialog').open) $('new-field-dialog').close();
  renderSuggestionDraft();
  renderNewFields();
  $('repair-tab').hidden = $('analysis-toolbar').hidden = $('analysis').hidden = true;
  $('popular').open = false;
  $('parameter-grid').open = true;
  $('manual-fields').hidden = true;
  const titleLink = $('selection-link');
  titleLink.textContent = info.title;
  titleLink.href = info.url;
  $('documentation-link').hidden = true;
  $('selection-meta').dateTime = info.modified;
  $('selection-meta').textContent = `Изменён ${countDate.format(new Date(info.modified))}`;
  const redirects = $('redirects');
  redirects.hidden = !info.redirects.length;
  const inclusions = new Map([[info.title, $('selection-inclusions')]]);
  const redirectIcon = el('span', '↪', 'redirects-label');
  redirectIcon.tabIndex = 0;
  redirectIcon.setAttribute('role', 'img');
  redirectIcon.setAttribute('aria-label', 'Перенаправления');
  redirectIcon.dataset.tooltip = 'Перенаправления';
  redirects.replaceChildren(redirectIcon, ...info.redirects.map(name => {
    const item = el('span', '', 'redirect-item');
    const counter = el('a', '', 'inclusion-count');
    inclusions.set(name, counter);
    item.append(link(name.replace(/^Шаблон:/, ''), wiki(name) + '?redirect=no'), counter);
    return item;
  }));
  inclusionLinks = inclusions;
  void loadInclusions(inclusions);
  closeDrafts();
  $('cfup').open = $('example-check').open = false;
  clearSnippetStatus();
  for (const id of ['td-message', 'scan-message', 'parameter-copy-message', 'source-copy-message',
    'new-fields-copy-message', 'load-message']) message(id);
  $('selection').hidden = false;
}

function inclusionLabel(value) {
  const noun = {one: 'включение', few: 'включения'}[pluralRules.select(value)] ?? 'включений';
  return `${count(value)} ${noun}`;
}

async function loadInclusions(inclusions, refresh = false) {
  const generation = state.generation;
  const mainCounter = $('selection-inclusions');
  const totalCounter = $('selection-total-inclusions');
  const totalTooltip = 'Прямые включения и включения через перенаправления';
  totalCounter.textContent = 'Всего …';
  totalCounter.dataset.tooltip = totalTooltip;
  for (const [name, counter] of inclusions) {
    counter.textContent = '(…)';
    counter.href = 'https://ru.wikipedia.org/w/index.php?' + new URLSearchParams({
      title: 'Special:WhatLinksHere/' + name, namespace: 0, hidelinks: 1, hideredirs: 1,
    });
    counter.target = '_blank';
    counter.rel = 'noopener noreferrer';
    counter.dataset.tooltip = 'Прямые включения в статьях · ' + name;
    counter.setAttribute('aria-label', counter.dataset.tooltip);
  }
  for (const [name, counter] of inclusions) {
    if (generation !== state.generation) break;
    try {
      const data = await api('/api/template/inclusions?' + new URLSearchParams({title: name}),
        refresh ? {method: 'POST'} : undefined);
      if (generation !== state.generation) break;
      const articles = count(data.articles);
      counter.textContent = `(${articles})`;
      if (counter === mainCounter) {
        totalCounter.textContent = Number.isInteger(data.total) ? `Всего ${inclusionLabel(data.total)}` : 'Всего —';
        if (data.stale) totalCounter.dataset.tooltip += ' · сохранённый счётчик';
      }
      counter.dataset.tooltip = 'Прямые включения в статьях · ' + name + (data.stale ? ' · сохранённый счётчик' : '');
      counter.setAttribute('aria-label', counter.dataset.tooltip + ' · ' + articles);
    } catch {
      if (generation !== state.generation) break;
      counter.textContent = '(—)';
      if (counter === mainCounter) totalCounter.textContent = 'Всего —';
    }
  }
}

function findCard(event) {
  event.preventDefault();
  const title = $('title').value.trim();
  if (!title) return;
  leaveLanding();
  void loadCard(title);
}

function leaveLanding() {
  if (!document.body.classList.contains('landing')) return;
  const hero = document.querySelector('.search-card');
  const before = hero.getBoundingClientRect();
  document.body.classList.remove('landing');
  syncLandingGradient();
  window.scrollTo(0, 0);
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const after = hero.getBoundingClientRect();
  const movement = `translate(${before.left - after.left}px, ${before.top - after.top}px) scale(${before.width / after.width}, ${before.height / after.height})`;
  hero.animate([{transform: movement, transformOrigin: 'top left'}, {transform: 'none', transformOrigin: 'top left'}],
    {duration: 540, easing: 'cubic-bezier(.2,.7,.25,1)'});
}

function saveLocation(method) {
  if (!state.info) return;
  const url = new URL(location.href);
  const title = state.info.title.replace(/^Шаблон:/, '');
  if (url.searchParams.get('template') !== title || url.searchParams.get('tab') !== state.workflow) url.hash = '';
  url.searchParams.set('template', title);
  url.searchParams.set('tab', state.workflow);
  if (state.fullMode) url.searchParams.set('view', 'editor');
  else url.searchParams.delete('view');
  if (url.href !== location.href) history[method](null, '', url);
}

function restoreLocation() {
  const params = new URLSearchParams(location.search);
  const title = params.get('template')?.trim() ?? '';
  document.body.classList.toggle('landing', !title);
  syncLandingGradient();
  const tab = params.get('tab');
  const full = params.get('view') === 'editor';
  const view = {workflow: WORKFLOWS.includes(tab) ? tab : full ? 'repair' : ACTIONS[0], full};
  cancelCardLoad();
  $('title').value = title;
  if (title) {
    void loadCard(title, view);
    return;
  }
  if (!state.info) return;
  ++state.generation;
  state.info = state.card = state.rating = null;
  clearRanking();
  for (const id of ['selection', 'analysis-toolbar', 'analysis']) $(id).hidden = true;
  closeDrafts();
  setWorkflow(ACTIONS[0], {updateUrl: false});
  setFullMode(false, {updateUrl: false});
}

async function loadCard(title, view) {
  if (!title || cardLoad?.title === title) return;
  cancelCardLoad();
  const controller = new AbortController();
  const {signal} = controller;
  cardLoad = {title, controller};
  $('search-form').setAttribute('aria-busy', 'true');
  message('search-message', 'Проверяем название на рувики…');
  let errorTarget = 'search-message';
  try {
    const info = await api('/api/template?' + new URLSearchParams({title}), {signal});
    if (signal.aborted) return;
    message('search-message');
    const sameVersion = state.info?.pageid === info.pageid && state.info.revision === info.revision;
    const needsCode = !sameVersion || !state.card;
    if (needsCode) selectCard(info);
    else state.info.requestId = info.requestId;
    if (view) {
      setFullMode(view.full, {updateUrl: false});
      setWorkflow(view.workflow, {updateUrl: false});
    }
    if (needsCode || view) saveLocation(view ? 'replaceState' : 'pushState');
    if (needsCode) {
      errorTarget = 'load-message';
      await loadCode(signal);
    }
    if (!signal.aborted && state.card?.supported && !state.td) {
      errorTarget = 'td-message';
      await loadTD(signal);
    }
    if (!signal.aborted && !needsCode && !state.codeChanges.length && state.card?.supported && state.card.propertyLabelsUnavailable) {
      const card = await forCard('card', signal);
      if (!signal.aborted && !card.propertyLabelsUnavailable) {
        state.card = card;
        message('load-message');
        renderParameters();
      }
    }
  } catch (error) {
    if (!signal.aborted) {
      message(errorTarget, error.message, true);
      if (errorTarget === 'td-message') renderParameters();
    }
  } finally {
    if (cardLoad?.controller === controller) {
      cardLoad = undefined;
      $('search-form').removeAttribute('aria-busy');
    }
  }
}

async function loadCode(signal) {
  message('load-message', 'Разбираем код карточки…');
  const card = await forCard('card', signal);
  if (signal.aborted) return;
  state.card = card;
  for (const rawName of [state.info.title, ...state.info.redirects]) {
    const name = rawName.replace(/^Шаблон:/, '');
    unsupportedTitles.delete(name);
    failedTitles.delete(name);
    if (card.analysisFailed) failedTitles.add(name);
    else if (!card.supported) unsupportedTitles.add(name);
  }
  updatePopularList();
  renderSource();
  $('source-nav').disabled = false;
  $('repair-tab').hidden = $('analysis-toolbar').hidden = !card.supported;
  if (!card.supported) {
    message('load-message', card.analysisFailed ? 'Вызов «Карточки» найден, но его разметку не удалось разобрать.' :
      'В коде не найден вызов «Карточки». Доступен исходный вики-текст.');
    return;
  }
  message('load-message', card.propertyLabelsUnavailable ? 'Викиданные временно недоступны. Свойства показаны по номеру.' : '');
  $('ranking-meta').replaceChildren();
  $('ranking-body').hidden = true;
  $('scan').disabled = false;
  $('scan').textContent = 'Сканировать статьи';
  $('scan').hidden = false;
  $('rescan').hidden = true;
  $('rescan').disabled = false;
  const longestId = Math.max(0, ...card.rows.flatMap(row => row.properties.map(prop => prop.id.length)));
  $('parameter-table').style.setProperty('--property-id-width', longestId + 'ch');
  $('parameter-search').value = $('property-search').value = '';
  for (const id of ['issues-only', 'changes-only', 'hide-identifiers', 'only-candidates']) $(id).checked = false;
  state.rankingDescriptions = false;
  $('analysis').hidden = false;
  renderParameters();
  renderCFUP();
  if (state.workflow === 'new') void loadCachedRating();
  renderNewFields();
}

async function loadTD(signal) {
  message('td-message', 'Загружаем TemplateData…');
  const td = await forCard('templatedata', signal);
  if (signal.aborted) return;
  if (state.card.patrolOnlyPosition) {
    const data = withoutPatrolPosition(td.data);
    if (data !== td.data) {
      td.data = data;
      delete td.wikitext;
    }
    if (td.publishedExample) {
      const names = td.publishedExample.names.filter(name => name !== '1');
      td.publishedExample.names = names;
      td.exampleParameterCount = names.length;
    }
  }
  state.td = td;
  state.draft = structuredClone(td.data);
  $('td-nav').disabled = false;
  const docLink = $('documentation-link');
  docLink.href = wiki(td.title);
  docLink.dataset.tooltip = td.title;
  docLink.hidden = false;
  if (picker?.generation === state.generation && $('pick-query').value === picker.defaultQuery) {
    const {row, headings} = picker.choices[picker.index];
    const updated = tableRows(state.card, state.draft, td.data).find(candidate => candidate.name === row.name) ?? row;
    $('pick-query').value = picker.defaultQuery = defaultPickerQuery(updated, headings);
    if (picker.mode === 'free') void searchPicker();
  }
  message('td-message', td.new ? 'TemplateData отсутствует. Подготовлена заготовка по коду карточки.' : '');
  renderParameters();
}

function propertyLinks(cell, properties, labels) {
  const byProperty = new Map();
  for (const info of properties) {
    if (!byProperty.has(info.id)) byProperty.set(info.id, []);
    byProperty.get(info.id).push(info);
  }
  for (const [id, bindings] of byProperty) {
    const item = link('', wd(id), 'property-link');
    item.append(el('span', id, 'property-id'));
    if (labels[id]) item.append(el('span', labels[id]));
    item.dataset.tooltip = [...new Set(bindings.map(info =>
      [info.field, info.via, info.selector, info.conditional ? 'условно' : ''].filter(Boolean).join(' · ')))].join('\n');
    cell.append(item);
    if (bindings.every(info => info.conditional)) {
      const badge = el('button', 'условно', 'property-condition');
      badge.type = 'button';
      badge.dataset.tooltip = `Шаблон использует свойство ${id} только при выполнении условия в коде.`;
      cell.append(badge);
    }
  }
  if (!properties.length) cell.append(emptyValue());
}

function cardHeading(caption, {numberSwitch, genderSwitch} = {}) {
  const content = caption || emptyValue();
  if (!numberSwitch && !genderSwitch) return content;
  const heading = el('span', '', 'info-outline heading-switch');
  const hints = [];
  if (numberSwitch) {
    heading.classList.add('number-switch-heading');
    hints.push('Wikidata plural switch выбирает форму заголовка по числу значений поля.');
  }
  if (genderSwitch) {
    heading.classList.add('gender-switch-heading');
    hints.push('Wikidata gender switch выбирает форму заголовка по полу.');
  }
  heading.append(content);
  heading.tabIndex = 0;
  heading.dataset.tooltip = hints.join('\n');
  return heading;
}

function descriptionCell(row) {
  const {definition} = row;
  const cell = el('div', '', 'parameter-description');
  const label = text(definition?.label);
  const description = text(definition?.description);
  const defaultValue = text(definition?.default);
  if (label && label !== row.name) {
    const caption = el('span', 'TD: ' + label, 'info-outline td-caption');
    caption.tabIndex = 0;
    caption.dataset.tooltip = 'Подпись параметра в TemplateData';
    cell.append(caption);
  }
  if (description) cell.append(el('p', description, 'parameter-prose'));
  if (defaultValue) cell.append(el('p', 'По умолчанию · ' + defaultValue, 'muted'));
  if (!cell.childElementCount) cell.append(emptyValue());
  return cell;
}

function visibleColumns(plan, preferences) {
  return new Set(plan.filter(([, key, initial = true]) => preferences?.get(key) ?? initial).map(([, key]) => key));
}

function columnButton(label, key, expanded, controls, compact = false) {
  const button = el('button', '', 'column-toggle');
  button.type = 'button';
  button.dataset.toggleColumn = key;
  button.dataset.tooltip = compact
    ? `${expanded ? 'Скрыть' : 'Показать'} описания свойств`
    : `${expanded ? 'Свернуть' : 'Показать'} столбец «${label}»`;
  button.setAttribute('aria-label', button.dataset.tooltip);
  button.setAttribute('aria-expanded', String(expanded));
  button.setAttribute('aria-controls', controls);
  const caption = expanded ? label : SHORT_COLUMN_LABELS[key];
  if (!expanded || !compact) {
    const title = el('span', caption);
    title.setAttribute('aria-hidden', 'true');
    button.append(title);
  }
  const mark = el('span', '', 'column-toggle-mark');
  mark.setAttribute('aria-hidden', 'true');
  button.append(mark);
  return button;
}

function buildColumnHeader(plan, visible, controls, widthTarget) {
  const row = el('tr');
  const leading = el('span', '', 'column-markers');
  let markers = leading;
  let line;
  for (const [label, key, , className] of plan) {
    const expanded = visible.has(key);
    if (!expanded) {
      markers.append(columnButton(label, key, false, controls));
      continue;
    }
    const cell = el('th', '', className);
    cell.dataset.column = key;
    cell.scope = 'col';
    cell.setAttribute('aria-label', label);
    line = el('div', '', 'column-header-line');
    if (!row.childElementCount) line.append(leading);
    if (key === 'actions') {
      line.append(el('span', label, 'sr-only'));
    } else {
      markers = el('span', '', 'column-markers column-markers-after');
      line.append(columnButton(label, key, true, controls), markers);
    }
    cell.append(line);
    row.append(cell);
  }
  if (!line) {
    const cell = el('th');
    cell.setAttribute('aria-label', 'Скрытые столбцы');
    line = el('div', '', 'column-header-line');
    line.append(leading);
    cell.append(line);
    row.append(cell);
  }
  const widthButton = $('table-width-template').content.firstElementChild.cloneNode(true);
  widthButton.setAttribute('aria-controls', widthTarget);
  line.append(widthButton);
  return row;
}

function parameterGroups(shown, firstTdColumn) {
  const groups = el('tr', '', 'parameter-groups');
  const codeCount = firstTdColumn < 0 ? shown.size : firstTdColumn;
  const tdCount = shown.size - codeCount;
  for (const [label, size, className] of [['Код', codeCount, 'code-group'], ['TemplateData', tdCount, 'td-column']]) {
    if (!size) continue;
    const cell = el('th', '', className);
    cell.scope = 'colgroup';
    cell.colSpan = size;
    if (className === 'td-column' && size === 1 && shown.has('actions')) cell.setAttribute('aria-label', label);
    else cell.append(el('span', label));
    groups.append(cell);
  }
  return groups;
}

function markTemplateDataColumns(row, firstColumn) {
  if (firstColumn < 0) return;
  for (const cell of Array.from(row.cells).slice(firstColumn)) cell.classList.add('td-column');
}

function toggleColumn(button, preferences, header, render) {
  const key = button.dataset.toggleColumn;
  preferences.set(key, button.getAttribute('aria-expanded') !== 'true');
  render();
  header.querySelector(`[data-toggle-column="${key}"]`).focus({preventScroll: true});
}

function renderStats(target, entries) {
  const stats = el('ul', '', 'stats');
  for (const [label, value, tooltip] of entries) {
    const stat = el('li', '', 'stat');
    stat.dataset.tooltip = tooltip;
    const form = Array.isArray(label) ? label[({one: 0, few: 1})[pluralRules.select(value)] ?? 2] : label;
    stat.append(el('strong', count(value)), el('span', form));
    stats.append(stat);
  }
  $(target).replaceChildren(stats);
}

function renderTableWidth(panel) {
  const isWide = wideTables.has(panel.id === 'ranking-body' ? 'new' : state.workflow);
  panel.classList.toggle('is-wide', isWide);
  const label = isWide ? 'Сузить таблицу' : 'Расширить таблицу';
  for (const button of panel.querySelectorAll('[data-table-width]')) {
    button.setAttribute('aria-pressed', String(isWide));
    button.setAttribute('aria-label', label);
    button.dataset.tooltip = label;
  }
}

const diagnosticCopy = {
  'unknown-name': ['Нет в коде', 'Сверьте написание и регистр. Исправьте или удалите лишнюю запись в TemplateData. Если параметр нужен, добавьте его в код карточки.'],
  'unknown-alias': ['Алиас не найден', 'Исправьте или удалите алиас в TemplateData. Если карточка должна принимать это имя, вложите его в основной параметр в коде.'],
  primary: ['Другое основное имя', 'Укажите в TemplateData основное имя из кода, а второе имя перенесите в алиасы. Или поставьте имя из TemplateData первым в цепочке подстановок в коде.'],
  'reversed-order': ['Очерёдность алиасов', 'Поменяйте местами основное имя и алиас в TemplateData или измените порядок вложения в коде. Внешний параметр имеет приоритет.'],
  duplicate: ['Повтор имени', 'В TemplateData оставьте имя только в одной записи — как основное имя или как алиас.'],
  independent: ['Поле в алиасах', 'Если это разные поля, уберите имя из алиасов в TemplateData и создайте для него отдельную запись.',
    'Если это два имени одного поля, вложите алиас в основной параметр в коде карточки.'],
  'other-chain': ['Чужой алиас', 'В TemplateData перенесите алиас к параметру, указанному в коде. Или исправьте вложение в коде, если в TemplateData связь указана верно.'],
  'missing-aliases': ['Нет алиасов в TD', 'Добавьте эти имена в алиасы в TemplateData. Если они обозначают разные поля, разделите вложенные параметры в коде и опишите каждый отдельно.'],
  'missing-param': ['Нет в TD', 'Добавьте параметр в TemplateData. Если это другое имя существующего поля, вложите его в основной параметр в коде и укажите как алиас в TemplateData.'],
  'nested-condition': ['Вложенное условие', 'В #if можно проверить каждое имя отдельно.'],
  separate: ['Отдельно в TD', 'Отдельную запись можно оставить для ручной очистки в визуальном редакторе. Если поля должны принимать значения независимо, разделите их в коде.'],
};

function comparisonHint(codeCount, {entries, aliases, matches, missing, extra, repeats}) {
  const tdCount = entries + aliases;
  const lines = [`Код (${count(codeCount)}) ${matches ? '=' : '≠'} TemplateData (${count(tdCount)})`];
  if (matches) lines.push('Все имена параметров совпадают.');
  else if (codeCount === tdCount) lines.push('Количество совпадает, состав имён различается.');
  for (const [label, names] of [['Нет в TemplateData', missing], ['Нет в коде', extra]]) {
    if (names.length) lines.push(`${label} · ${names.slice(0, 4).join(', ')}${names.length > 4 ? '…' : ''}`);
  }
  if (repeats) lines.push(`Повторы в TemplateData · ${count(repeats)}`);
  return lines.join('\n');
}

function statisticNumber(amount, hint) {
  const number = el('span', count(amount));
  number.dataset.tooltip = hint;
  number.setAttribute('aria-label', hint + ' · ' + count(amount));
  number.tabIndex = 0;
  return number;
}

function renderParameterStatistics(meta, comparison) {
  const {card, td} = state;
  const calls = card.cfup.calls;
  const cfupCount = new Set(calls.flatMap(call => call.known.filter(name => !name.includes('{{')))).size;
  const pending = $('td-message').classList.contains('error') ? 'не удалось проверить' : 'загружается…';
  const example = td?.exampleParameterCount;
  const list = el('ul', '', 'parameter-statistics-list');
  for (const [amount, source, status, tooltip] of [
    [card.inputs.length, 'Параметры в коде', null, 'Имена параметров в коде карточки, включая алиасы.'],
    [comparison ? comparison.entries + comparison.aliases : null, 'TemplateData',
      td ? 'отсутствует' : pending, 'Список параметров и алиасов в TemplateData.'],
    [calls.length ? cfupCount : null, 'Проверка неизвестных', 'не подключена',
      CFUP_HELP + ' Считаются уникальные имена, явно перечисленные в вызовах модуля.'],
    [example, 'Пример', example === null ? 'отсутствует' : td ? 'не проверен' : pending,
      'Количество имён в опубликованном «Примере с именами параметров».'],
  ]) {
    const item = el('li');
    const label = el('span', source);
    item.append(label);
    if (source === 'TemplateData' && comparison) {
      const {entries, aliases, matches} = comparison;
      item.className = 'td-statistic';
      label.dataset.tooltip = tooltip;
      const value = el('strong');
      const parts = el('span', '', 'td-breakdown');
      parts.append('(', statisticNumber(entries, 'Основные записи TemplateData'), ' + ',
        statisticNumber(aliases, 'Алиасы в TemplateData'), ')');
      value.append(statisticNumber(amount, 'Всего имён с учётом алиасов'), ' ', parts);
      const sign = el('span', '', 'name-comparison');
      sign.classList.toggle('mismatch', !matches);
      sign.setAttribute('role', 'img');
      sign.setAttribute('aria-label', matches ? 'Имена совпадают' : 'Имена расходятся');
      sign.dataset.tooltip = comparisonHint(card.inputs.length, comparison);
      sign.tabIndex = 0;
      item.append(value, sign);
    } else {
      item.append(amount == null ? el('span', status, 'source-status') : el('strong', count(amount)));
      item.dataset.tooltip = tooltip;
      item.tabIndex = 0;
    }
    list.append(item);
  }
  meta.append(list);
}

function reviewKey(tone, reason) {
  return tone === 'gray' ? (reason === 'unknown-alias' ? 'check-alias' : 'check-name') : reason;
}

const reviewLabels = {
  'td-comparison': 'Состав TemplateData',
  'check-alias': 'Сверить алиас',
  'check-name': 'Сверить имя',
  cfup: 'Проверка неизвестных',
  'example-check': 'Пример с именами',
};

function renderReviewSummary(meta, issueRows, separateAliases, sourceNotes, exampleDifferences, comparison) {
  const button = $('repair-tab');
  const status = $('review-status');
  if (!issueRows) {
    button.dataset.tone = 'pending';
    status.textContent = $('td-message').classList.contains('error') ? 'ошибка загрузки' : '…';
  } else {
    const problems = new Map();
    const warnings = new Map();
    for (const row of issueRows) {
      for (const [tone, , reason] of row.issues) {
        const types = tone === 'gray' || tone === 'note' ? warnings : problems;
        const key = reviewKey(tone, reason);
        types.set(key, (types.get(key) ?? 0) + 1);
      }
    }
    // A missing, extra or repeated name usually already has a row-level error.
    const nameErrors = ['missing-param', 'missing-aliases', 'unknown-name', 'unknown-alias', 'duplicate'];
    if (comparison && !comparison.matches && !nameErrors.some(key => problems.has(key))) {
      problems.set('td-comparison', 1);
    }
    if (separateAliases) warnings.set('separate', separateAliases);
    const cfup = cfupDifferences(state.card.cfup.calls);
    if (cfup) problems.set('cfup', cfup);
    if (exampleDifferences) problems.set('example-check', exampleDifferences);
    const total = [...problems.values()].reduce((sum, amount) => sum + amount, 0);
    const noun = {one: 'проблема', few: 'проблемы'}[pluralRules.select(total)] ?? 'проблем';
    const result = total ? `${count(total)} ${noun}` : state.td.new ? 'нет TD' : '✓ Проблем нет';
    if (status.textContent !== result) status.textContent = result;
    button.dataset.tone = total || state.td.new ? 'issue' : 'ok';
    if (state.workflow === 'repair') renderReviewGroups(meta, problems, warnings);
  }
  if (sourceNotes.length) {
    const details = el('details', '', 'parameter-diagnostic');
    details.append(el('summary', 'Ограничения разбора', 'review-limit'));
    const note = el('div', '', 'diagnostic-body');
    note.append(...sourceNotes.map(value => el('p', value)));
    details.append(note);
    meta.append(details);
  }
}

function renderReviewGroups(meta, problems, warnings) {
  const groups = el('div', '', 'review-groups');
  for (const [label, tone, types] of [['Проблем', 'issue', problems], ['Предупреждений', 'warning', warnings]]) {
    const group = el('section', '', 'review-group');
    group.dataset.tone = tone;
    const heading = el('h3', label, 'review-group-title');
    const list = el('div', '', 'review-reasons');
    let subtotal = 0;
    for (const [key, amount] of types) {
      const button = el('button', '', 'review-jump');
      button.type = 'button';
      button.append(el('span', reviewLabels[key] ?? diagnosticCopy[key][0]), el('span', count(amount)));
      button.addEventListener('click', () => highlightReview(key, button));
      list.append(button);
      subtotal += amount;
    }
    heading.append(el('span', subtotal ? count(subtotal) : 'нет', subtotal ? 'review-group-count' : 'review-group-count is-empty'));
    group.append(heading);
    if (types.size) group.append(list);
    groups.append(group);
  }
  meta.append(groups);
}

let highlightTimer;
function highlightReview(key, button) {
  clearTimeout(highlightTimer);
  const clear = () => $('parameters').querySelectorAll('.review-highlight').forEach(node => node.classList.remove('review-highlight'));
  clear();
  const panel = key === 'cfup' || key === 'example-check' ? $(key) : null;
  const matches = panel ? [panel] : [...$('parameter-body').querySelectorAll(`tr[data-reasons~="${key}"]`)];
  if (panel) panel.open = true;
  const target = panel?.querySelector('summary') ?? matches[0]?.querySelector(`[data-reason="${key}"] summary`) ?? matches[0];
  const focus = key === 'td-comparison' ? $('parameters-meta').querySelector('.td-statistic') : target ?? $('clear-parameter-filters');
  for (const node of [button, ...matches, focus]) node.classList.add('review-highlight');
  const box = focus.getBoundingClientRect();
  if (box.top < $('analysis-toolbar').getBoundingClientRect().bottom || box.bottom > innerHeight ||
      box.right > innerWidth || box.left < 0) {
    focus.scrollIntoView({block: 'center', inline: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
  }
  highlightTimer = setTimeout(clear, 3500);
}

function useCodeDraft(card, changes) {
  const targets = new Map(card.rows.filter(row => row.wikidataTarget)
    .map(row => [row.wikidataTarget.number, row.wikidataTarget]));
  for (const [number, entry] of state.suggestions) {
    state.suggestions.set(number, {...entry, ...targets.get(number)});
  }
  state.card = card;
  state.codeChanges = changes;
  message('source-copy-message');
  renderSource();
  renderCFUP();
  renderParameters();
  renderSuggestionDraft();
  renderNewFields();
  renderRanking();
}

async function fixCode(name, names, button) {
  const {card, info, draft, codeChanges} = state;
  const changes = codeChanges.slice();
  const index = changes.findIndex(change => change.names[0] === name);
  if (index < 0) changes.push({name, names});
  else changes[index] = {...changes[index], names: [...new Set([...names, ...changes[index].names])]};
  const params = new URLSearchParams({title: info.title, revision: info.revision});
  button.disabled = true;
  try {
    const updated = await api('/api/card/aliases?' + params, {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify(changes)});
    if (card !== state.card || draft !== state.draft) return;
    if ((state.newFields.size && !updated.newFieldAnchor) || [...state.suggestions.keys()].some(number =>
      !updated.rows.some(row => row.wikidataTarget?.number === number))) {
      throw new Error('Правка затрагивает выбранные поля Викиданных. Проверьте код вручную.');
    }
    state.codeUndo.push({card, changes: codeChanges});
    useCodeDraft({...updated, propertyLabels: card.propertyLabels}, changes);
  } catch (error) {
    if (card === state.card) {
      button.disabled = false;
      button.closest('.diagnostic-body')?.append(el('p', error.message, 'error'));
    }
  }
}

function parameterDiagnostic(row, tone, description, reason, example, names) {
  const [label, ...advice] = diagnosticCopy[reason];
  const details = el('details', '', 'parameter-diagnostic');
  details.dataset.reason = reviewKey(tone, reason);
  details.append(el('summary', tone === 'gray' ? 'Проверить вручную' : label,
    'diagnostic ' + (tone === 'note' ? 'alias-note' : 'issue-' + tone)));
  const body = el('div', '', 'diagnostic-body');
  body.append(el('p', description));
  if (tone === 'gray') {
    body.append(el('p', 'Проверьте имя в исходнике и в модуле, который получает параметры карточки.'));
  } else {
    const conditional = row.conditionOnly || (reason === 'independent' && !example);
    if (conditional && reason === 'reversed-order') {
      body.append(el('p', 'Можно изменить основное имя в TemplateData или проверять оба имени отдельно в #if.'));
    } else if (conditional && ['unknown-alias', 'independent'].includes(reason)) {
      body.append(el('p', 'Сверьте имена в TemplateData. Для логического условия проверяйте каждое имя отдельно.'));
    } else {
      for (const paragraph of advice) body.append(el('p', paragraph));
    }
    if (example) body.append(el('code', example, 'diagnostic-example'));
    const controls = el('div', '', 'diagnostic-actions');
    const manual = reason === 'separate' || reason === 'other-chain';
    const td = el('button', manual ? 'Изменить в TD' : 'Исправить в TD', 'secondary');
    td.type = 'button';
    td.dataset.tooltip = {
      'unknown-name': 'Убрать запись из заготовки TemplateData',
      'unknown-alias': 'Убрать алиас из заготовки TemplateData',
      'missing-aliases': 'Добавить недостающие алиасы в TemplateData',
      'missing-param': 'Создать запись в TemplateData',
      independent: 'Перенести алиас в отдельную запись TemplateData',
      duplicate: 'Убрать повтор из этой записи',
      'reversed-order': 'Сделать основным имя из кода',
      primary: 'Сделать основным имя из кода',
    }[reason] ?? 'Открыть запись в редакторе TemplateData';
    td.addEventListener('click', () => {
      if (reason === 'unknown-name' && !confirm(`Убрать запись «${row.name}» из заготовки TemplateData?`)) return;
      const next = !manual && tdCorrection(state.draft, row, reason, names);
      if (next) applyDraft(next);
      else editParameter(row);
    });
    if (reason !== 'nested-condition') controls.append(td);
    const chain = codeCorrection(state.card, row, reason, names);
    if (chain) {
      const code = el('button', 'Исправить в коде', 'secondary');
      code.type = 'button';
      code.dataset.tooltip = row.conditionOnly ? 'Проверять имена в #if по отдельности · ' + chain.join(', ')
        : reason === 'reversed-order' ? `Поставить «${chain[0]}» первым в коде`
        : `Добавить «${chain.at(-1)}» в код, сохранив существующие имена`;
      code.addEventListener('click', () => fixCode(row.name, chain, code));
      controls.append(code);
    }
    body.append(controls);
  }
  details.append(body);
  return details;
}

function renderSupplementaryFields(rows, coordinates, expanding) {
  const unbound = expanding ? rows.filter(row => row.name && !row.separateAliasOf &&
    !serviceOrder(row.name) && !row.wikidataTarget && !row.properties.length && !coordinates.includes(row.name)) : [];
  const headings = [];
  const images = [];
  const entries = [];
  for (const row of unbound) {
    if (row.headingOption) headings.push(row.name);
    else if (row.imageOption) images.push(row.name);
    else entries.push(row);
  }
  const ignored = headings.length + images.length + coordinates.length;
  const options = $('ignored-options');
  options.hidden = !ignored;
  if (options.hidden) options.open = false;
  $('ignored-options-count').textContent = count(ignored);
  for (const [id, names] of [['heading-options', headings], ['coordinate-options', coordinates], ['image-options', images]]) {
    $(id).hidden = !names.length;
    $(id + '-list').replaceChildren(...names.map(name => el('li', name)));
  }

  const details = $('manual-fields');
  const reveal = details.hidden;
  details.hidden = !entries.length;
  $('supplementary-fields').hidden = details.hidden && options.hidden;
  if (!entries.length) details.open = false;
  else if (reveal) details.open = true;
  $('manual-fields-count').textContent = count(entries.length);
  const choices = entries.map(row => ({row, headings: row.fields.map(field => field.heading).filter(Boolean)}));
  $('manual-fields-list').replaceChildren(...entries.map((row, index) => {
    const item = el('li');
    const button = el('button', '', 'manual-field-pick');
    button.append(el('span', row.name, 'manual-field-name'));
    button.dataset.tooltip = 'Подобрать и скопировать P-номер для ручной вставки';
    button.type = 'button';
    button.setAttribute('aria-label', `Подбор свойства ВД вручную для «${row.name}»`);
    button.addEventListener('click', () => openPicker(choices, index));
    item.append(button);
    return item;
  }));
  return {manual: entries.length, ignored};
}

function renderConnections(meta, available, manual, ignored) {
  $('parameter-title-text').append(el('span', count(available + manual + ignored), 'rank-count'));
  $('available-count').textContent = count(available);
  const links = el('div', '', 'connection-links');
  for (const [id, label, amount] of [
    ['parameter-grid', 'Подбор свойств', available],
    ['manual-fields', 'Ручная проверка', manual],
    ['ignored-options', 'Исключения', ignored],
  ]) {
    const button = el('button', label);
    button.type = 'button';
    button.disabled = !amount;
    button.dataset.tooltip = amount ? 'Перейти к разделу «' + label + '»' : 'В этом разделе нет полей';
    button.prepend(el('strong', count(amount)));
    button.setAttribute('aria-controls', id);
    button.addEventListener('click', () => {
      const section = $(id);
      section.open = true;
      section.querySelector('summary').focus({preventScroll: true});
      section.scrollIntoView({block: 'start'});
    });
    links.append(button);
  }
  meta.append(links);
}

function renderParameters() {
  const card = state.card;
  if (!card?.supported) return;
  const draft = state.draft;
  if (draft) {
    $('td-text').textContent = serialize(draft, state.undo.length ? undefined : state.td.wikitext);
    $('td-version').textContent = state.undo.length ? 'TemplateData · с правками' : state.td.new ? 'Заготовка TemplateData' : 'TemplateData';
    $('undo-td').hidden = !state.undo.length;
    $('td-nav').classList.toggle('is-edited', Boolean(state.undo.length));
  }
  const expanding = state.workflow === 'expand';
  const full = expanding || state.fullMode;
  const editable = Boolean(draft && state.fullMode && !expanding);
  const data = tableRows(card, draft, state.td?.data);
  const issueRows = data.filter(row => row.issues.length);
  const comparison = draft && !state.td.new ? compareParameterNames(card.inputs, draft) : null;
  const exampleDifferences = renderExampleCheck();
  const meta = $('parameters-meta');
  meta.replaceChildren();
  if (state.workflow === 'new') {
    renderReviewSummary(meta, draft ? issueRows : null, 0, [], exampleDifferences, comparison);
    return;
  }
  const reviewRows = data.filter(row => row.issues.length || row.separateAliasOf);
  const separateAliases = reviewRows.filter(row => row.separateAliasOf).length;
  const available = data.filter(row => row.wikidataTarget);
  const inputs = new Set(card.inputs);
  const {manual, ignored} = renderSupplementaryFields(data.filter(row => inputs.has(row.name)),
    expanding ? card.coordinateOptions : [], expanding);
  const query = full ? $('parameter-search').value.trim().toLocaleLowerCase('ru') : '';
  const labels = card.propertyLabels ?? {};
  const rowsForMode = expanding ? available : !full ? reviewRows : $('issues-only').checked && editable ? issueRows : data;
  const visibleRows = rowsForMode.filter(row => {
    if (editable && $('changes-only').checked && !row.changed) return false;
    if (!query) return true;
    const chosen = state.suggestions.get(row.wikidataTarget?.number)?.property;
    return [row.name, ...row.aliases, ...(row.codeAliases ?? []), ...row.fields.flatMap(field => [field.slot, field.heading]),
      ...row.properties.flatMap(prop => [prop.id, labels[prop.id]]), chosen?.id, chosen?.label,
      row.numberSwitch ? 'plural switch ед. мн. ч.' : '', row.genderSwitch ? 'gender switch пол' : '', text(row.definition?.description),
      text(row.definition?.label), text(row.definition?.example)].join(' ').toLocaleLowerCase('ru').includes(query);
  });
  $('parameter-title-text').textContent = expanding ? 'Поля без привязки' : 'Статистика параметров';
  for (const id of ['parameter-actions', 'cfup', 'example-check']) $(id).hidden = expanding;
  const showTable = expanding ? available.length > 0 : full || reviewRows.length > 0;
  $('parameter-search').placeholder = expanding ? 'Найти поле или P-свойство' : 'Найти параметр, описание или P-свойство';
  $('parameter-tools').hidden = !showTable || !full;
  $('parameter-table-wrap').hidden = !showTable;
  $('parameter-search-box').hidden = !full;
  $('parameter-filters').hidden = !editable;
  $('clear-parameter-filters').hidden = !query && !(editable && ($('issues-only').checked || $('changes-only').checked));
  $('undo-last').hidden = !editable || !state.undo.length;
  $('snippet-td').disabled = !draft;
  const showAliases = visibleRows.some(row => row.aliases.length || row.codeAliases?.length);
  const plan = [['Параметр', 'name']];
  if (showAliases) plan.push(['Алиасы', 'alias']);
  plan.push(['Поле в коде', 'code', false], ['Заголовок в карточке', 'heading'], ['Викиданные', 'property']);
  if (!expanding && (!full || reviewRows.length || data.some(row => row.changed))) {
    plan.push(['Сверка с TD', 'issue']);
  }
  if (draft) plan.push(['Описание', 'description', full], ['Примеры', 'example', false]);
  if (draft && !expanding) plan.push(['Тип', 'type', false]);
  const cols = $('parameter-cols');
  cols.replaceChildren();
  const shown = visibleColumns(plan, state.columns);
  if (editable && shown.size) {
    plan.push(['Редактирование', 'actions', true, 'parameter-actions']);
    shown.add('actions');
  }
  const firstTdColumn = [...shown].findIndex(key => ['issue', 'description', 'example', 'type', 'actions'].includes(key));
  const hasDescription = visibleRows.some(row => text(row.definition?.description) || text(row.definition?.default) ||
    (text(row.definition?.label) && text(row.definition?.label) !== row.name));
  const hasExamples = visibleRows.some(row => text(row.definition?.example));
  for (const key of shown) {
    const col = el('col');
    col.dataset.column = key;
    if ((key === 'description' && !hasDescription) || (key === 'example' && !hasExamples)) col.className = 'empty-column';
    cols.append(col);
  }
  $('parameter-table').classList.toggle('parameter-overview', !full);
  const header = buildColumnHeader(plan, shown, 'parameter-body', 'parameter-table');
  markTemplateDataColumns(header, firstTdColumn);
  $('parameter-head').replaceChildren(header);
  if (shown.size) $('parameter-head').prepend(parameterGroups(shown, firstTdColumn));
  if (expanding) {
    renderConnections(meta, available.length, manual, ignored);
  } else {
    renderParameterStatistics(meta, comparison);
  }
  renderReviewSummary(meta, draft ? issueRows : null, separateAliases, card.cfup.sourceNotes ?? [], exampleDifferences, comparison);
  const rows = document.createDocumentFragment();
  const pickChoices = expanding ? visibleRows.map(row => ({
    row, headings: [...new Set(row.fields.map(field => field.heading).filter(Boolean))],
  })) : [];
  for (const row of shown.size ? visibleRows : []) {
    const properties = row.properties.map(prop => prop.id);
    const number = row.wikidataTarget?.number;
    const chosen = state.suggestions.get(number);
    const headings = [...new Set(row.fields.map(field => field.heading).filter(Boolean))];
    const slots = [...new Set(row.fields.map(field => field.slot))];
    const aliases = [...new Set([...(row.codeAliases ?? row.aliases), ...row.aliases])];
    const tr = el('tr', '', row.changed && !expanding ? 'edited-row' : '');
    tr.dataset.properties = properties.join(' ');
    const name = el('td');
    if (row.name !== null) {
      const parameter = el('code', row.name, 'parameter-name');
      name.append(parameter);
      if (row.tdName && row.tdName !== row.name) parameter.dataset.tooltip = `Основное имя в TemplateData: «${row.tdName}»`;
      if (row.definition?.required) {
        parameter.classList.add('parameter-required');
        parameter.dataset.tooltip = [parameter.dataset.tooltip, 'Обязательный параметр'].filter(Boolean).join(' · ');
        name.append(el('span', 'Обязательный параметр', 'sr-only'));
      }
    } else name.append(emptyValue());
    const diagnostics = el('div', '', 'row-diagnostics');
    if (!expanding) {
      for (const issue of row.issues) diagnostics.append(parameterDiagnostic(row, ...issue));
      if (row.separateAliasOf) {
        diagnostics.append(parameterDiagnostic(row, 'note', `В TemplateData это отдельная запись, а в коде — алиас «${row.separateAliasOf}».`, 'separate'));
      }
      if (diagnostics.childElementCount) tr.dataset.reasons = [...diagnostics.children].map(node => node.dataset.reason).join(' ');
      if (row.changed) diagnostics.append(el('span', 'Изменено', 'diagnostic status-edited'));
    }
    const aliasCell = el('td');
    if (aliases.length) {
      const list = el('div', '', 'alias-list');
      for (const alias of aliases) {
        if (list.childElementCount) list.append(', ');
        const code = el('code', alias);
        if (row.codeAliases && !row.codeAliases.includes(alias)) {
          code.classList.add('from-td');
          code.dataset.tooltip = 'Из TemplateData';
        }
        list.append(code);
      }
      aliasCell.append(list);
    } else aliasCell.append(emptyValue());
    if (shown.has('name')) tr.append(name);
    if (shown.has('alias')) tr.append(aliasCell);
    if (shown.has('code')) {
      const cell = el('td');
      cell.append(slots.length ? el('code', slots.join(' · ')) : emptyValue());
      tr.append(cell);
    }
    const heading = el('td', '', 'parameter-caption');
    if (row.conditionOnly) {
      const marker = el('span', 'Условие', 'muted');
      marker.dataset.tooltip = 'Параметр используется только в условиях и не имеет собственного заголовка';
      heading.append(marker);
    } else heading.append(cardHeading(headings.join(' · '), row));
    if (shown.has('heading')) tr.append(heading);
    const cell = el('td', '', 'property-cell');
    if (expanding && row.wikidataTarget) {
      const button = el('button', '', 'pick-field' + (chosen ? ' is-chosen' : ''));
      button.type = 'button';
      button.dataset.pickField = String(number);
      button.dataset.tooltip = chosen ? 'Изменить свойство в заготовке' : 'Выбрать свойство и подготовить код привязки';
      button.textContent = chosen ? `${chosen.property.id} · в заготовке` : 'Подобрать';
      button.setAttribute('aria-label', `Подбор свойства ВД для «${row.name}»${chosen ? ` · выбрано ${chosen.property.id}` : ''}`);
      button.addEventListener('click', () => openPicker(pickChoices, visibleRows.indexOf(row)));
      cell.append(button);
    } else if (chosen) {
      cell.append(link(chosen.property.id + ' · в заготовке', wd(chosen.property.id), 'property-id'));
    } else propertyLinks(cell, row.properties, labels);
    if (chosen) {
      const reset = el('button', 'Сбросить', 'row-action pick-reset');
      reset.type = 'button';
      reset.setAttribute('aria-label', `Сбросить ${chosen.property.id} для «${row.name}»`);
      reset.addEventListener('click', () => {
        if (!state.suggestions.delete(number)) return;
        renderSource();
        renderParameters();
        message('source-copy-message');
        message('parameter-copy-message', `Убрано из заготовки · ${chosen.property.id}`);
        ($('parameter-body').querySelector(`[data-pick-field="${number}"]`) ??
          $(expanding || state.fullMode ? 'parameter-search' : 'analysis-mode')).focus({preventScroll: true});
      });
      cell.append(reset);
    }
    if (shown.has('property')) tr.append(cell);
    if (shown.has('issue')) {
      const issue = el('td', '', 'parameter-issues');
      issue.append(diagnostics);
      tr.append(issue);
    }
    if (shown.has('description')) {
      const description = el('td');
      description.append(descriptionCell(row));
      tr.append(description);
    }
    if (shown.has('example')) {
      const exampleCell = el('td');
      const example = text(row.definition?.example);
      exampleCell.append(example ? el('div', example, 'parameter-example') : emptyValue());
      tr.append(exampleCell);
    }
    if (shown.has('type')) {
      const type = row.definition?.type ?? 'unknown';
      const typeCell = el('td', row.definition ? parameterTypes[type] ?? type : '', 'parameter-type');
      if (!row.definition) typeCell.append(emptyValue());
      tr.append(typeCell);
    }
    if (shown.has('actions')) {
      const actions = el('td', '', 'parameter-actions');
      if (row.name !== null) {
        const edit = el('button', '', 'parameter-edit');
        edit.type = 'button';
        edit.dataset.tooltip = `${row.missing ? 'Добавить' : 'Править'} ${row.name}`;
        edit.setAttribute('aria-label', edit.dataset.tooltip);
        const icon = el('span', '', row.missing ? 'add-icon' : 'edit-icon');
        icon.setAttribute('aria-hidden', 'true');
        edit.append(icon);
        edit.addEventListener('click', () => editParameter(row));
        actions.append(edit);
      }
      tr.append(actions);
    }
    markTemplateDataColumns(tr, firstTdColumn);
    rows.append(tr);
  }
  $('parameter-empty').hidden = !full || (expanding && !available.length) || visibleRows.length > 0;
  $('parameter-grid').hidden = $('parameter-tools').hidden && $('parameter-table-wrap').hidden && $('parameter-empty').hidden;
  $('parameter-body').replaceChildren(rows);
  renderTableWidth($('parameter-grid'));
  renderSuggestionDraft();
}

function suggestionLine(edit, property) {
  return edit.blockBefore.split('\n').at(-1) + property.id;
}

function draftEntries() {
  return [...state.suggestions].sort(([a], [b]) => a - b);
}

function renderSource() {
  const plan = state.newFields.size ? planNewFields(state.card.newFieldAnchor, state.card.newFieldRows ?? [], state.newFields.values()) : null;
  const sourceEdits = new Map([...state.suggestions].map(([number, entry]) => {
    const next = plan?.numbers.get(number);
    if (!next) return [number, entry];
    const prefix = entry.edit.prefix.replace(new RegExp(`викиданные${number}( *)(?==)`), (_, spaces) =>
      'викиданные' + next + spaces.slice(Math.min(String(next).length - String(number).length, Math.max(0, spaces.length - 1))));
    return [number, {...entry, edit: {...entry.edit, prefix}}];
  }));
  for (const entry of plan?.entries ?? []) sourceEdits.set(entry.property.id, entry);
  $('source-text').textContent = applyWikidataSelections(state.card.source.text, sourceEdits, plan?.replacements);
  const size = sourceEdits.size;
  $('undo-code').hidden = !state.codeUndo.length;
  $('source-nav').classList.toggle('is-edited', Boolean(size || state.codeChanges.length));
  $('source-version').textContent = [state.codeChanges.length ? 'Код с правками' : '', size ? 'Выбрано свойств: ' + count(size) : '']
    .filter(Boolean).join(' · ') || 'Исходный вики-текст';
}

function renderSuggestionDraft() {
  $('wikidata-draft').hidden = state.workflow !== 'expand' || !state.suggestions.size;
  $('wikidata-draft-lines').replaceChildren(...draftEntries().map(([number, entry]) => {
    const line = el('li');
    const copy = el('button', 'Копировать блок', 'row-action copy-field-block');
    copy.type = 'button';
    copy.setAttribute('aria-label', 'Копировать блок поля «' + entry.name + '»');
    copy.addEventListener('click', () => copyFieldBlock(number, 'parameter-copy-message'));
    line.append(el('code', suggestionLine(entry.edit, entry.property)),
      el('span', entry.name + (entry.replace ? ' · заменить пустое объявление' : ''), 'muted'), copy);
    return line;
  }));
}

function renderChoicePosition(prefix, index, names) {
  $(prefix + '-position').textContent = names.length > 1 ? `${index + 1} из ${names.length}` : '';
  for (const [direction, offset] of [['prev', -1], ['next', 1]]) {
    const button = $(prefix + '-' + direction);
    const name = names[index + offset];
    button.disabled = !name;
    button.dataset.tooltip = name || '';
  }
}

function defaultPickerQuery(row, headings) {
  const draft = state.draft;
  const name = row.tdName ?? row.name;
  const definition = draft && Object.hasOwn(draft.params, name) ? resolved(draft, name) : row.definition;
  return (text(definition?.description) || headings[0] || row.name).slice(0, 500);
}

function openPicker(choices, index) {
  const {row, headings} = choices[index];
  const number = row.wikidataTarget?.number;
  const terms = [...new Set([row.name, ...headings.flatMap(title => title.split(' / ')), text(row.definition?.label),
    ...(row.codeAliases ?? row.aliases)])].filter(Boolean).slice(0, 12).map(term => term.slice(0, 500));
  const confirmed = state.suggestions.get(number)?.property;
  picker?.request?.abort();
  const mode = picker?.mode ?? 'names';
  picker = {row, terms, choices, index, generation: state.generation, confirmed, selected: confirmed};
  $('property-picker-title').textContent = row.name;
  const heading = headings.join(' · ');
  $('property-picker-heading').textContent = heading;
  $('property-picker-heading').hidden = !heading || heading.toLocaleLowerCase('ru') === row.name.toLocaleLowerCase('ru');
  const field = $('property-picker-field');
  field.textContent = row.fields.map(item => item.slot).join(', ');
  field.hidden = !field.textContent;
  renderChoicePosition('pick', index, choices.map(choice => choice.row.name));
  $('pick-query').value = picker.defaultQuery = defaultPickerQuery(row, headings);
  if (!$('property-picker').open) $('property-picker').showModal();
  renderPickerSelection();
  setPickerMode(mode, false);
}

function setPickerMode(mode, focusSearch = true) {
  picker.mode = mode;
  const free = mode === 'free';
  $('pick-names').setAttribute('aria-pressed', String(!free));
  $('pick-free').setAttribute('aria-pressed', String(free));
  $('pick-search').hidden = !free;
  if (free && focusSearch) $('pick-query').focus();
  void searchPicker();
}

function propertyMatchDetail(property, items) {
  const detail = el('span', '', 'pick-option-detail');
  const source = {id: 'P-номер', label: 'Ярлык', alias: 'Алиас', description: 'Описание'};
  const badge = el('span', source[property.match], 'pick-match');
  badge.dataset.match = property.match;
  const words = property.matchedWords?.join(', ');
  const alternate = property.match === 'alias' || (property.match === 'label' && property.matched !== property.label);
  const match = alternate ? property.matched : words;
  badge.dataset.tooltip = {id: 'Точное совпадение P-номера', label: 'Совпадение по ярлыку свойства',
    alias: 'Совпадение по алиасу свойства', description: 'Совпадение по описанию свойства'}[property.match];
  if (alternate && words) badge.dataset.tooltip += ' · ' + words;
  detail.append(badge);
  if (match) detail.append(el('span', match, 'pick-term'));
  if (items !== undefined) {
    const sample = el('span', 'В выборке ', 'pick-sample');
    sample.dataset.tooltip = 'Число элементов Викиданных с этим свойством среди статей с карточкой';
    sample.append(el('b', count(items)));
    detail.append(sample);
  }
  return detail;
}

async function searchPicker() {
  const current = picker;
  current.request?.abort();
  const controller = new AbortController();
  current.request = controller;
  const {mode} = current;
  const terms = mode === 'free' ? [$('pick-query').value.trim()].filter(Boolean) : current.terms;
  const results = $('pick-results');
  results.replaceChildren();
  if (!terms.length) {
    message('pick-status', 'Введите слова для поиска.');
    return;
  }
  message('pick-status', 'Ищем свойства…');
  try {
    const data = await api('/api/properties/search', {method: 'POST', signal: controller.signal,
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify({mode, terms})});
    if (controller.signal.aborted || picker !== current) return;
    const ranked = new Map((state.rating?.properties ?? []).map(prop => [prop.id, prop.items]));
    results.replaceChildren(...data.properties.map(property => {
      const item = el('li');
      const option = el('button', '', 'pick-option');
      option.type = 'button';
      option.dataset.property = property.id;
      option.append(el('strong', property.label || property.id));
      if (property.description) option.append(el('span', property.description, 'pick-description'));
      option.append(propertyMatchDetail(property, ranked.get(property.id)));
      option.addEventListener('click', () => {
        picker.selected = property;
        renderPickerSelection();
      });
      item.append(option, link(property.id, wd(property.id), 'property-id'));
      return item;
    }));
    renderPickerSelection();
    const noMatches = mode === 'names' ? 'По имени и заголовку совпадений нет. Попробуйте свободный поиск.' : 'Совпадений не найдено.';
    message('pick-status', data.properties.length ? '' : noMatches);
  } catch (error) {
    if (!controller.signal.aborted && picker === current) message('pick-status', error.message, true);
  }
}

function confirmProperty() {
  if (!picker?.selected || picker.generation !== state.generation) return;
  const {name, wikidataTarget} = picker.row;
  const property = picker.selected;
  if (!wikidataTarget) {
    void copyExport('Свойство Викиданных', name, property.id, 'pick-status');
    return;
  }
  const {number, replace, edit} = wikidataTarget;
  if ([...state.newFields.values()].some(entry => entry.property.id === property.id)) {
    message('pick-status', 'Это свойство уже выбрано для нового параметра.', true);
    return;
  }
  state.suggestions.set(number, {name, replace, edit, property});
  message('source-copy-message');
  message('parameter-copy-message', `Добавлено в заготовку · ${property.id}`);
  renderSource();
  $('property-picker').close();
}

function renderNewFields() {
  const fields = $('new-field-list');
  $('new-fields-panel').hidden = !state.newFields.size && (!state.card?.supported || Boolean(state.card.newFieldAnchor));
  fields.hidden = !state.newFields.size;
  $('copy-new-source').hidden = !state.newFields.size;
  $('new-fields-status').textContent = state.card && !state.card.newFieldAnchor
    ? 'Для этого шаблона не удалось определить место вставки нового поля.'
    : '';
  if (state.newFields.size) $('new-fields-status').textContent = `Новых параметров в заготовке · ${count(state.newFields.size)}`;
  const plan = state.newFields.size ? planNewFields(state.card.newFieldAnchor, state.card.newFieldRows ?? [], state.newFields.values()) : null;
  fields.replaceChildren(...(plan?.entries ?? []).map(entry => {
    const item = el('li', '', 'new-field-entry');
    const names = el('div');
    names.append(el('strong', `№ ${entry.number} · ${entry.heading}`), el('code', entry.name, 'new-field-name'));
    const actions = el('div', '', 'new-field-actions');
    const copy = el('button', 'Копировать блок', 'row-action');
    copy.type = 'button';
    if (plan.numbers.size && entry.before !== null) copy.dataset.tooltip = 'Сдвиг соседних номеров учитывается в полном коде';
    copy.addEventListener('click', () => copyExport('Блок нового поля', entry.name, wikidataBlock(entry), 'new-fields-copy-message'));
    const remove = el('button', 'Убрать', 'row-action');
    remove.type = 'button';
    remove.setAttribute('aria-label', 'Убрать новый параметр ' + entry.name);
    remove.addEventListener('click', () => {
      state.newFields.delete(entry.property.id);
      renderSource();
      renderNewFields();
      renderRanking();
      $(state.newFields.size ? 'new-fields-title' : 'ranking-title').focus();
      message('new-fields-copy-message', 'Убрано из заготовки · ' + entry.property.id);
    });
    actions.append(copy, remove);
    item.append(link(entry.property.id, wd(entry.property.id), 'property-id'), names, actions);
    return item;
  }));
}

function fieldsWithNewEntry(entry) {
  const fields = [...state.newFields.values()];
  const index = fields.findIndex(field => field.property.id === newFieldBeforeDraft);
  fields.splice(index === -1 ? fields.length : index, 0, entry);
  return fields;
}

function renderNewFieldPlacement(reveal = false) {
  const {newFieldAnchor: anchor, newFieldRows: rows = []} = state.card;
  const list = $('new-field-preview');
  const scroll = list.scrollTop;
  const property = state.newFieldProperty;
  const label = $('new-field-heading').value.trim() || $('new-field-name').value.trim() || property.id;
  const current = {property, name: $('new-field-name').value.trim(), heading: label, before: newFieldBefore};
  const {entries, numbers} = planNewFields(anchor, rows, fieldsWithNewEntry(current));
  const candidate = entries.find(entry => entry.property === property);
  $('new-field-placement-note').textContent = `Строка № ${candidate.number}` +
    (numbers.size ? ` · Сдвиг номеров: ${count(numbers.size)} · Учтён в полном коде` : '');
  const fragment = document.createDocumentFragment();
  const add = (title, number, before, draft) => {
    const row = el('li');
    row.dataset.insertBefore = before ?? '';
    if (draft === candidate) {
      row.className = 'new-field-current';
      row.draggable = true;
      row.append(el('span', '⠿', 'new-field-grip'));
      row.firstChild.setAttribute('aria-hidden', 'true');
    } else if (draft) row.dataset.beforeDraft = draft.property.id;
    if (number !== null) row.append(el('span', String(number), 'new-field-preview-number'));
    row.append(el('span', title));
    fragment.append(row);
  };
  for (const row of rows) {
    for (const draft of entries.filter(entry => entry.before === row.number)) add(draft.heading, draft.number, row.number, draft);
    add(row.label, numbers.get(row.number) ?? row.number, row.number);
  }
  for (const draft of entries.filter(entry => entry.before === null)) add(draft.heading, draft.number, null, draft);
  add('В конец карточки', null, null);
  list.replaceChildren(fragment);
  const marker = list.querySelector('.new-field-current');
  list.scrollTop = reveal ? marker.offsetTop - list.clientHeight / 2 : scroll;
}

function chooseNewFieldPlacement(value, beforeDraft = null, reveal = true) {
  newFieldBefore = value === '' ? null : Number(value);
  newFieldBeforeDraft = beforeDraft;
  $('new-field-insert').value = value;
  renderNewFieldPlacement(reveal);
}

function openNewField(property) {
  state.newFieldProperty = property;
  const label = property.label || '';
  $('new-field-title').textContent = label || property.id;
  $('new-field-property').textContent = property.id;
  $('new-field-property').href = wd(property.id);
  renderChoicePosition('new-field', newFieldChoices.indexOf(property), newFieldChoices.map(choice => choice.label || choice.id));
  $('new-field-name').value = label;
  $('new-field-heading').value = label.charAt(0).toLocaleUpperCase('ru') + label.slice(1);
  message('new-field-error');
  if (!$('new-field-dialog').open) {
    newFieldBefore = newFieldBeforeDraft = null;
    $('new-field-insert').replaceChildren(new Option('В конец карточки', ''),
      ...(state.card.newFieldRows ?? []).map(row => new Option(`Перед № ${row.number} · ${row.label}`, row.number)));
    $('new-field-dialog').showModal();
    $('new-field-name').focus();
  }
  renderNewFieldPlacement(true);
}

function addNewField(event) {
  event.preventDefault();
  const property = state.newFieldProperty;
  const anchor = state.card?.newFieldAnchor;
  if (!property || !anchor) return;
  const name = $('new-field-name').value.trim().replace(/\s+/g, ' ');
  const heading = $('new-field-heading').value.trim().replace(/\s+/g, ' ');
  if (!name || !heading || /[|{}<>\[\]=]/.test(name + heading)) {
    message('new-field-error', 'Введите имя и заголовок обычным текстом.', true);
    return;
  }
  const nameKey = value => value.replace(/[_\s]+/g, ' ').toLocaleLowerCase('ru');
  if ([...state.card.inputs, ...[...state.newFields.values()].map(entry => entry.name)].some(value => nameKey(value) === nameKey(name))) {
    message('new-field-error', 'Параметр с таким именем уже есть.', true);
    return;
  }
  const fields = fieldsWithNewEntry({name, heading, property, before: newFieldBefore});
  state.newFields = new Map(fields.map(entry => [entry.property.id, entry]));
  $('new-field-dialog').close();
  renderSource();
  renderNewFields();
  renderRanking();
  $('new-fields-title').focus();
  message('new-fields-copy-message', 'Добавлено в заготовку · ' + property.id);
}

function renderPickerSelection() {
  const {selected, confirmed} = picker;
  const target = picker.row.wikidataTarget;
  const changed = selected?.id !== confirmed?.id;
  $('pick-preview-label').textContent = selected ? [selected.id, selected.label].filter(Boolean).join(' · ') : '';
  $('pick-preview-line').hidden = !selected || !target;
  $('pick-preview-line').textContent = selected && target ? suggestionLine(target.edit, selected) : '';
  $('pick-confirm').disabled = !selected || !changed;
  $('pick-confirm').textContent = !target ? 'Копировать P-номер' : confirmed ? 'Сохранить выбор' : 'Добавить в заготовку';
  for (const option of $('pick-results').querySelectorAll('[data-property]')) {
    option.setAttribute('aria-pressed', String(selected?.id === option.dataset.property));
  }
}

function checkedParameterList(names, marks = [], duplicates = []) {
  const list = el('p', '', 'cfup-list');
  const repeats = new Map();
  for (const name of duplicates) repeats.set(name, (repeats.get(name) ?? 0) + 1);
  for (const name of names) {
    const item = el('span', '', 'cfup-item');
    const pipe = el('span', list.childElementCount ? ' | ' : '| ', 'cfup-pipe');
    pipe.setAttribute('aria-hidden', 'true');
    const code = el('code', name);
    const mark = marks.find(([values]) => values.has(name));
    if (mark) {
      const [, css, tooltip] = mark;
      code.classList.add(css);
      code.dataset.tooltip = tooltip;
      code.setAttribute('aria-description', tooltip);
    }
    item.append(pipe, code);
    list.append(item);
    // Keep both the extra name and its separator out of clipboard text and HTML.
    for (let remaining = repeats.get(name) ?? 0; remaining > 0; remaining--) {
      const repeat = el('span', '', 'cfup-item cfup-repeat');
      repeat.setAttribute('aria-hidden', 'true');
      repeat.dataset.tooltip = 'Повтор в списке модуля. При копировании пропускается.';
      const copy = el('code', '', 'cfup-duplicate');
      copy.dataset.name = name;
      repeat.append(copy);
      list.append(repeat);
    }
  }
  return list;
}

function appendParameterCheck(section, names, marks, duplicates = []) {
  const legend = el('div', '', 'cfup-legend');
  for (const [values, css, , label] of marks) {
    if (values.size) legend.append(el('span', `${count(values.size)} ${label}`, css));
  }
  if (duplicates.length) {
    const noun = {one: 'повтор', few: 'повтора'}[pluralRules.select(duplicates.length)] ?? 'повторов';
    legend.append(el('span', `${count(duplicates.length)} ${noun}`, 'cfup-duplicate'));
  }
  if (legend.childElementCount) section.append(legend);
  if (names.length) section.append(checkedParameterList(names, marks, duplicates));
}

function renderExampleCheck() {
  const {card, td} = state;
  if (!card?.supported) return;
  const panel = $('example-check');
  const status = $('example-check-status');
  const expected = new Set(card.exampleNames);
  const published = td?.publishedExample;
  const names = new Set(published?.names);
  const inputs = new Set(card.inputs);
  const excluded = card.exampleExclude.filter(name => inputs.has(name));
  const missing = new Set(published !== undefined && !published?.dynamic ? [...expected].filter(name => !names.has(name)) : []);
  const extra = new Set();
  const unverified = new Set();
  for (const name of names) {
    if (expected.has(name)) continue;
    const target = card.uncertain && !inputs.has(name) && !card.exampleExclude.includes(name) ? unverified : extra;
    target.add(name);
  }
  const differences = missing.size + extra.size;
  const needsReview = Boolean(published?.dynamic || unverified.size);
  status.textContent = published === undefined
    ? td || $('td-message').classList.contains('error') ? 'Не удалось проверить' : 'Загружается…'
    : published === null ? 'Пример отсутствует в документации'
      : differences ? `Расхождения · ${count(differences)}` : needsReview ? 'Требуется сверка' : 'Проблем нет';
  status.classList.toggle('check-ok', Boolean(published && !differences && !needsReview));
  status.classList.toggle('needs-check', published === null || differences > 0 || needsReview);
  $('snippet-example').disabled = !card.example;
  const reported = published ? differences : 0;
  if (!panel.open) return reported;

  const body = $('example-check-body');
  body.replaceChildren();
  $('example-check-note').textContent = published === undefined
    ? 'Ниже имена для заготовки по коду карточки.'
    : published === null ? 'В документации нет шаблона. Ниже приведён список параметров для шаблона.'
      : published.dynamic ? 'Часть имён в примере вычисляется. Проверьте их вручную.'
        : unverified.size ? 'Часть имён из примера не удалось сверить с кодом карточки.'
          : 'Имена из документации сверены с основными параметрами карточки.';
  const marks = [
    [missing, 'cfup-missing', 'Добавить в пример', 'добавить'],
    [extra, 'cfup-extra', 'Убрать из примера', 'убрать'],
    [unverified, 'cfup-review', 'Требуется сверка', 'уточнить'],
  ];
  const comparable = [...new Set([...expected, ...names])].filter(name => !excluded.includes(name));
  appendParameterCheck(body, comparable, marks);
  if (excluded.length) {
    const section = el('section', '', 'example-exclusions');
    section.append(el('h3', 'Не включаются в пример'),
      checkedParameterList(excluded, [[extra, 'cfup-extra', 'Убрать из примера']]));
    body.append(section);
  }
  return reported;
}

function cfupDifferences(calls) {
  return calls.reduce((total, call) => total + call.missing.length + call.extra.length + call.duplicates.length, 0);
}

function renderCFUP() {
  if (!state.card?.supported) return;
  const {calls, expected, snippet, sourceNotes = []} = state.card.cfup;
  const body = $('cfup-body');
  const summary = $('cfup-summary');
  const differences = cfupDifferences(calls);
  const uncertain = calls.some(call => call.uncertain);
  const clean = calls.length > 0 && !differences && !uncertain;
  summary.classList.toggle('check-ok', clean);
  summary.classList.toggle('needs-check', Boolean(differences || uncertain));
  summary.textContent = !calls.length ? 'Проверка не подключена' : differences ? 'Расхождения · ' + count(differences) :
    uncertain ? 'Требуется сверка' : sourceNotes.length ? 'Явных расхождений нет' : 'Проблем нет';
  $('copy-cfup').disabled = !snippet;
  body.replaceChildren();
  if (!$('cfup').open) return;
  $('cfup-list-note').textContent = !calls.length
    ? 'Вызов модуля не найден. Ниже список параметров из кода карточки для его подключения.'
    : clean ? 'Ниже весь список допустимых параметров для модуля.'
      : 'Ниже список параметров для модуля с отметками сверки с кодом карточки.';
  for (const note of sourceNotes) body.append(el('p', note, 'muted cfup-note'));
  const checks = calls.length ? calls : [{known: [], missing: expected, extra: [], duplicates: [], settings: {}}];
  checks.forEach((call, index) => {
    const section = el('div', '', 'cfup-call');
    body.append(section);
    if (calls.length > 1) section.append(el('h3', `Вызов ${index + 1}`));
    for (const note of call.notes ?? []) section.append(el('p', note, 'muted cfup-note'));
    const missing = new Set(call.missing);
    const extra = new Set(call.extra);
    const unverified = new Set(call.unverified);
    const names = [...new Set([...call.known, ...missing, ...extra, ...unverified])]
      .sort((a, b) => serviceOrder(a) - serviceOrder(b) || Number(extra.has(a)) - Number(extra.has(b)) || alphabetic.compare(a, b));
    if (names.length) {
      appendParameterCheck(section, names, [
        [extra, 'cfup-extra', 'Лишний параметр', 'убрать'],
        [missing, 'cfup-missing', 'Не хватает в списке модуля', 'добавить'],
        [unverified, 'cfup-review', 'Требуется сверка', 'уточнить'],
      ], call.duplicates);
    } else if (calls.length) {
      section.append(el('p', call.uncertain ? 'Подтверждённых расхождений нет.' : 'Расхождений нет.', 'muted'));
    }
    if (Object.keys(call.settings).length) {
      const block = el('section', '', 'cfup-settings');
      const settings = el('dl');
      for (const [key, value] of Object.entries(call.settings)) {
        settings.append(el('dt', key), el('dd', value || '—'));
      }
      block.append(el('h3', 'Настройки модуля'), settings);
      section.append(block);
    }
  });
}

function editParameter(row) {
  const current = row.definition ?? {};
  const tdName = row.tdName ?? row.name;
  state.edit = {row, current, tdName};
  $('edit-name').value = tdName;
  $('edit-label').value = text(current.label);
  $('edit-label-wrap').hidden = !current.label;
  $('edit-aliases').value = (current.aliases ?? row.aliases).join('\n');
  $('edit-description').value = text(current.description);
  const type = current.type ?? 'unknown';
  const types = Object.hasOwn(parameterTypes, type) ? parameterTypes : {...parameterTypes, [type]: type};
  $('edit-type').replaceChildren(...Object.entries(types).map(([key, title]) => {
    const option = el('option', title);
    option.value = key;
    return option;
  }));
  $('edit-type').value = type;
  for (const key of ['required', 'suggested', 'deprecated']) $(`edit-${key}`).checked = Boolean(current[key]);
  $('edit-example').textContent = current.example ? 'Пример · ' + text(current.example) : '';
  $('edit-example').hidden = !current.example;
  $('delete-parameter').hidden = !!row.missing;
  $('edit-heading').textContent = row.missing ? 'Добавить параметр' : `Править «${tdName}»`;
  message('edit-error');
  $('editor').showModal();
}

function applyDraft(next) {
  message('td-copy-message');
  state.undo.push(state.draft);
  state.draft = next;
  $('editor').close();
  renderParameters();
}

function saveParameter(event) {
  event.preventDefault();
  const {row, current, tdName} = state.edit;
  const name = $('edit-name').value.trim();
  if (!name || /[|{}\[\]<>\r\n]/.test(name)) {
    message('edit-error', 'Введите имя параметра без вики-разметки.', true);
    return;
  }
  if ((name !== tdName || row.missing) && Object.hasOwn(state.draft.params, name)) {
    message('edit-error', 'В TemplateData уже есть запись с этим именем.', true);
    return;
  }
  const original = row.missing ? null : tdName;
  const param = original === null ? {} : structuredClone(state.draft.params[original]);
  const aliases = [...new Set($('edit-aliases').value.split('\n').map(alias => alias.trim()).filter(Boolean))];
  if (state.card.patrolOnlyPosition && (name === '1' || aliases.includes('1'))) {
    message('edit-error', 'Параметр «1» используется только в «Общих проверках» и исключён из TemplateData.', true);
    return;
  }
  const inherited = param.inherits ? resolved(state.draft, param.inherits) : {};
  if (row.missing || JSON.stringify(aliases) !== JSON.stringify((current.aliases ?? []).map(String))) {
    if (aliases.length || inherited.aliases?.length) param.aliases = aliases;
    else delete param.aliases;
  }
  for (const key of ['description', 'label']) {
    writeText(param, key, $(`edit-${key}`).value.trim(), text(current[key]), text(inherited[key]));
  }
  const type = $('edit-type').value;
  if (type !== (current.type ?? 'unknown')) param.type = type;
  for (const key of ['required', 'suggested', 'deprecated']) {
    const checked = $(`edit-${key}`).checked;
    if (checked !== Boolean(current[key])) {
      if (checked || inherited[key]) param[key] = checked;
      else delete param[key];
    }
  }
  if (row.missing && name === 'nocat') {
    param.type ??= 'boolean';
    param.autovalue = '1';
  }
  if (original === name && JSON.stringify(param) === JSON.stringify(state.draft.params[name])) {
    $('editor').close();
    return;
  }
  applyDraft(updateParameter(state.draft, original, name, param));
}

async function copySnippet() {
  try {
    await navigator.clipboard.writeText($('snippet-text').value);
    $('clipboard-message').textContent = 'Скопировано';
  } catch {
    $('snippet-text').select();
    $('clipboard-message').textContent = 'Текст выделен для копирования';
  }
}

let copyTimer;
function clearSnippetStatus() {
  clearTimeout(copyTimer);
  $('doc-snippets').querySelector('.is-copied')?.classList.remove('is-copied');
  $('snippet-status').textContent = '';
}

async function snippet(kind, button) {
  const td = state.td;
  const entries = {
    td: ['TemplateData', td ? (td.new ? 'Вставить на странице ' : 'Заменить блок на странице ') + td.title : '',
      td ? $('td-text').textContent : ''],
    cfup: ['Check for unknown parameters', 'Вставить в список допустимых имён вызова модуля', state.card.cfup.snippet],
    example: ['Пример с именами параметров', 'Вставить в раздел «Использование»', state.card.example],
  };
  if (await copyExport(...entries[kind])) {
    clearSnippetStatus();
    $('snippet-status').textContent = 'Скопировано · ' + entries[kind][0];
    button.classList.add('is-copied');
    copyTimer = setTimeout(clearSnippetStatus, 1800);
  }
}

function copyFieldBlock(number, notice) {
  const entry = state.suggestions.get(number);
  if (entry) return copyExport('Блок поля «' + entry.name + '»', 'Заменить блок поля «текст' + number + '»',
    wikidataBlock(entry), notice);
}

function copyFullSource(notice) {
  if (!state.card?.source) return;
  return copyExport('Код шаблона', state.card.source.title, $('source-text').textContent, notice);
}

async function copyExport(title, target, snippetText, notice) {
  if (!snippetText) return;
  const generation = state.generation;
  try {
    await navigator.clipboard.writeText(snippetText);
    if (generation !== state.generation) return;
    if (notice) message(notice, `Скопировано · ${title}`);
    return true;
  } catch {
    if (generation !== state.generation) return;
    $('snippet-title').textContent = title;
    $('snippet-target').textContent = target;
    $('snippet-text').value = snippetText;
    $('clipboard-message').textContent = 'Текст выделен для копирования';
    $('snippet-dialog').showModal();
    $('snippet-text').select();
  }
}

function showRating({result, checkedAt}) {
  state.rating = result;
  state.allMainProperties = false;
  state.rankingColumns.clear();
  for (const id of RANK_GROUPS) {
    $(id).open = id === 'main-properties';
  }
  $('ranking-body').hidden = false;
  $('scan').hidden = true;
  $('rescan').hidden = false;
  renderStats('ranking-meta', [
    [['статья', 'статьи', 'статей'], result.articles, 'Статьи с этой карточкой, включая её перенаправления'],
    [['уникальный QID', 'уникальных QID', 'уникальных QID'], result.items, 'Разные элементы Викиданных, по которым рассчитаны доли свойств'],
    ['без QID', result.withoutItem, 'Статьи без связанного элемента Викиданных не участвуют в расчёте долей'],
  ]);
  if (checkedAt) {
    const date = new Date(checkedAt * 1000);
    const stamp = el('time', `Рейтинг от ${countDate.format(date)}`, 'rating-date muted');
    stamp.dateTime = date.toISOString();
    $('ranking-meta').append(stamp);
  }
  message('scan-message', result.labelsUnavailable ? 'Рейтинг готов. Часть названий свойств временно недоступна.'
    : result.sources.length ? '' : 'У найденных статей нет связанных элементов Викиданных.');
  renderRanking();
}

async function loadCachedRating() {
  if (!state.card?.supported || state.ratingChecked || state.ratingLoading) return;
  state.ratingChecked = true;
  const generation = state.generation;
  try {
    const params = new URLSearchParams({title: state.info.title, revision: state.info.revision});
    const data = await api('/api/rating?' + params, {headers: {'X-Card-Request': state.info.requestId}});
    if (generation !== state.generation || state.ratingLoading || state.rating) return;
    if (data.result) showRating(data);
    if (data.resumable) showResume();
  } catch {
    // An unavailable cache lookup leaves scanning available.
  }
}

function showResume() {
  $('scan').hidden = false;
  $('scan').textContent = 'Продолжить сканирование';
}

async function scanArticles(force = false) {
  if (state.ratingLoading) return;
  const generation = state.generation;
  state.ratingLoading = state.ratingChecked = true;
  $('scan').disabled = $('rescan').disabled = true;
  message('scan-message', 'Запускаем сканирование…');
  try {
    const start = await api('/api/scan', {method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Card-Request': state.info.requestId},
      body: JSON.stringify({title: state.info.title, revision: state.info.revision, force})});
    if (generation !== state.generation) return;
    if (start.result) {
      showRating(start);
      return;
    }
    while (generation === state.generation) {
      const job = await api('/api/scan/' + start.id);
      if (generation !== state.generation) break;
      if (job.state === 'failed') {
        if (job.resumable) showResume();
        throw new Error(job.error + (job.resumable ? ' Прогресс сохранён.' : ''));
      }
      if (job.state === 'done') {
        showRating(job);
        break;
      }
      const progress = job.progress;
      const articles = count(progress.articles ?? 0);
      const articleProgress = progress.total == null ? `найдено ${articles}` : `${articles} / ${count(progress.total)}`;
      const stages = {queued: 'В очереди…', articles: `Собираем статьи · ${articleProgress}`,
        properties: `Считаем свойства · пакет ${progress.batch} из ${progress.batches} · обработано ${count(progress.completed)} из ${count(progress.items)} элементов`,
        claims: `Читаем свойства напрямую из Викиданных · ${count(progress.completed)} из ${count(progress.items)} элементов`,
        labels: `Загружаем названия свойств · ${count(progress.completed)} из ${count(progress.properties)}`};
      message('scan-message', stages[progress.stage] ?? 'Сканирование…');
      await new Promise(resolve => setTimeout(resolve, 900));
    }
  } catch (error) {
    if (generation === state.generation) message('scan-message', error.message, true);
  } finally {
    if (generation === state.generation) {
      state.ratingLoading = false;
      $('scan').disabled = false;
      $('rescan').disabled = false;
    }
  }
}

let externalLinks;
let checkingExternal = false;
let externalError = '';

function renderExternalLinks({countsOnly = false} = {}) {
  const cells = $('external-properties-rows').querySelectorAll('[data-external-id]');
  let found = 0;
  let eligible = 0;
  for (const cell of cells) {
    const visible = !cell.parentElement.hidden;
    if (INACTIVE_EXTERNAL_LINKS.has(cell.dataset.externalId)) {
      if (countsOnly) continue;
      cell.textContent = 'Н/д';
      cell.dataset.tooltip = 'Исключено из сверки с шаблоном «Внешние ссылки»';
      continue;
    }
    const groups = externalLinks?.properties[cell.dataset.externalId];
    if (visible) {
      eligible++;
      if (groups) found++;
    }
    if (countsOnly) continue;
    cell.classList.toggle('rank-bound', Boolean(groups));
    cell.textContent = groups ? 'Есть' : externalLinks ? 'Нет' : checkingExternal ? '…' : '—';
    cell.dataset.tooltip = groups ? 'Шаблон «Внешние ссылки» · ' + groups.join(' · ')
      : externalLinks ? 'Свойство не найдено в данных шаблона «Внешние ссылки»' : '';
  }
  const status = $('external-status');
  status.replaceChildren();
  if (externalLinks) {
    const stamp = link(countDate.format(new Date(externalLinks.checkedAt * 1000)),
      'https://ru.wikipedia.org/w/index.php?oldid=' + externalLinks.revision);
    stamp.dataset.tooltip = 'Открыть проверенную версию модуля с данными шаблона «Внешние ссылки»';
    if (eligible) {
      const total = el('span', 'Найдено ' + count(found) + ' из ' + count(eligible));
      total.dataset.tooltip = 'Среди отфильтрованных идентификаторов. Исключены ' + [...INACTIVE_EXTERNAL_LINKS].join(', ');
      status.append(total, ' · ');
    }
    status.append(stamp);
  }
  const note = checkingExternal ? 'Проверяем…' : externalError;
  if (note) status.append((externalLinks ? ' · ' : '') + note);
  setCooldown($('refresh-external'), externalLinks?.nextAt);
  if (checkingExternal) $('refresh-external').disabled = true;
}

async function checkExternalLinks(force = false) {
  if (checkingExternal) return;
  checkingExternal = true;
  externalError = '';
  renderExternalLinks();
  try {
    externalLinks = await api('/api/external-links', {method: force ? 'POST' : 'GET'});
    while (externalLinks.refreshing) {
      renderExternalLinks();
      await new Promise(resolve => setTimeout(resolve, 1000));
      externalLinks = await api('/api/external-links');
    }
    if (externalLinks.failed) externalError = 'Обновление не удалось, показаны сохранённые данные.';
  } catch (error) {
    externalError = error.message;
  } finally {
    checkingExternal = false;
    renderExternalLinks();
  }
}

function rankRow(prop, binding, drafted, external) {
  const number = el('td');
  number.append(link(prop.id, wd(prop.id), 'property-id'));
  const showDescriptions = state.rankingDescriptions;
  const name = el('td', '', 'rank-name');
  name.append(prop.label ? el(showDescriptions ? 'strong' : 'span', prop.label) : emptyValue());
  if (showDescriptions && prop.description) name.append(el('p', prop.description, 'muted rank-description'));
  const share = prop.items / state.rating.items;
  const percentage = el('td', fraction.format(share), 'numeric');
  const meter = el('meter', '', 'share-meter');
  meter.value = share;
  meter.setAttribute('aria-hidden', 'true');
  percentage.dataset.tooltip = count(prop.items) + ' из ' + count(state.rating.items) + ' элементов Викиданных содержат это свойство';
  percentage.append(meter);
  const heading = el('td', '', 'rank-heading');
  heading.append(cardHeading(binding?.headings.size ? [...binding.headings].join(' · ') : '', binding));
  if (binding?.fields.size && !binding.headings.size) {
    heading.dataset.tooltip = [...binding.fields].some(field => /^текст\d*$/.test(field))
      ? 'В коде нет читаемой метки для этого поля' : 'Поле карточки без отдельной метки';
  }
  const fields = el('td', '', 'rank-fields');
  if (binding?.fields.size) {
    const target = el('button', '', 'row-action');
    target.type = 'button';
    const slots = [...binding.fields].join(', ');
    target.append(el('code', slots));
    target.dataset.tooltip = binding.names.size ? `Параметры: ${[...binding.names].join(', ')}` : 'Показать подключение в таблице параметров';
    target.addEventListener('click', () => {
      $('parameter-search').value = prop.id;
      $('issues-only').checked = $('changes-only').checked = false;
      setWorkflow('repair', {keepSearch: true});
      setFullMode(true);
      $('parameters').scrollIntoView({behavior: 'smooth'});
    });
    fields.append(target);
  } else fields.append(emptyValue());
  const row = el('tr', '', binding ? 'linked' : '');
  row.dataset.pid = prop.id;
  const maintenance = EXCLUDED_NEW_FIELDS.has(prop.id);
  if (maintenance || (external && INACTIVE_EXTERNAL_LINKS.has(prop.id))) row.classList.add('rank-inactive');
  row.append(number, name);
  if (external) {
    const status = el('td', '', 'rank-external');
    status.dataset.externalId = prop.id;
    row.append(status);
  }
  row.append(heading, fields, el('td', count(prop.items), 'numeric'), percentage);
  if (external) return row;
  const action = el('td', '', 'rank-new-cell');
  if (binding || drafted) {
    action.dataset.tooltip = binding ? 'Свойство уже используется в коде карточки' : 'Свойство выбрано для нового поля';
    action.append(el('span', binding ? 'Подключено' : 'В заготовке', binding ? 'rank-bound' : 'rank-drafted'));
  } else if (maintenance) {
    action.textContent = 'Н/д';
    action.dataset.tooltip = 'Свойство исключено из подбора новых полей';
  } else {
    const button = el('button', '', 'secondary rank-add-field');
    button.append(el('span', 'Добавить поле'));
    button.type = 'button';
    button.disabled = !state.card.newFieldAnchor;
    button.dataset.tooltip = button.disabled ? 'В коде не найдено место для нового поля'
      : 'Задать имя, заголовок и место нового поля в заготовке';
    button.setAttribute('aria-label', 'Добавить поле для ' + prop.id + (prop.label ? ' · ' + prop.label : ''));
    button.addEventListener('click', () => openNewField(prop));
    action.append(button);
  }
  row.append(action);
  return row;
}

function renderRankingColumns(id) {
  const section = $(id);
  const columns = id === 'external-properties' ? EXTERNAL_COLUMNS : RANK_COLUMNS;
  const visible = visibleColumns(columns, state.rankingColumns.get(id));
  section.classList.toggle('rank-code-open', visible.has('code'));
  section.classList.toggle('rank-columns-reduced', columns.some(([, key]) => key !== 'code' && !visible.has(key)));
  const body = $(id + '-rows');
  const header = buildColumnHeader(columns, visible, body.id, 'ranking-body');
  if (visible.has('label')) {
    const markers = header.querySelector('[data-column=label] .column-markers-after');
    markers.prepend(columnButton('Описания', 'descriptions', state.rankingDescriptions, body.id, true));
  }
  section.querySelector('thead').replaceChildren(header);
  body.hidden = !visible.size;
  for (const [index, [, key]] of columns.entries()) {
    for (const row of body.rows) row.cells[index].hidden = !visible.has(key);
  }
}

function filterRankRows(body, properties) {
  const ids = new Set(properties.map(prop => prop.id));
  const rows = Array.from(body.rows);
  // A wider search or a different top 50 may require rows that have not been built yet.
  if (rows.filter(row => ids.has(row.dataset.pid)).length !== ids.size) return false;
  for (const row of rows) {
    const hidden = !ids.has(row.dataset.pid);
    if (row.hidden !== hidden) row.hidden = hidden;
  }
  return true;
}

function renderRanking({filterOnly = false} = {}) {
  if (!state.rating || state.workflow !== 'new') return;
  const connected = new Map();
  for (const row of state.card.rows) {
    for (const {id, field, heading, numberSwitch, genderSwitch} of row.properties) {
      const binding = connected.get(id) ?? {fields: new Set(), headings: new Set(), names: new Set()};
      if (field) binding.fields.add(field);
      if (heading) binding.headings.add(heading);
      if (numberSwitch) binding.numberSwitch = true;
      if (genderSwitch) binding.genderSwitch = true;
      if (row.name !== null) binding.names.add(row.name);
      connected.set(id, binding);
    }
  }
  const query = $('property-search').value.trim().toLocaleLowerCase('ru');
  const drafted = new Set([...state.suggestions.values(), ...state.newFields.values()].map(entry => entry.property.id));
  const isCandidate = ({id}) => !connected.has(id) && !drafted.has(id) && !EXCLUDED_NEW_FIELDS.has(id);
  const hideIdentifiers = $('hide-identifiers').checked;
  const onlyCandidates = $('only-candidates').checked;
  const main = [];
  const ratings = [];
  const external = [];
  for (const prop of state.rating.properties) {
    const identifier = prop.type === 'external-id';
    if ((onlyCandidates && !isCandidate(prop)) || (hideIdentifiers && identifier)) continue;
    if (query && !`${prop.id} ${prop.label ?? ''} ${prop.description ?? ''}`.toLocaleLowerCase('ru').includes(query)) continue;
    if (prop.mediaRating) ratings.push(prop);
    else if (identifier) external.push(prop);
    else main.push(prop);
  }
  const limit = state.allMainProperties ? main.length : RANKING_PREVIEW;
  newFieldChoices = [];
  for (const [id, properties, displayed] of [
    ['main-properties', main, main.slice(0, limit)], ['external-properties', external, external],
    ['media-ratings', ratings, ratings],
  ]) {
    const details = $(id);
    details.hidden = !properties.length;
    $(`${id}-count`).textContent = count(properties.length);
    if (!details.open) {
      $(id + '-rows').replaceChildren();
      continue;
    }
    const isExternal = id === 'external-properties';
    if (!isExternal) newFieldChoices.push(...displayed.filter(isCandidate));
    const body = $(id + '-rows');
    if (filterOnly && filterRankRows(body, displayed)) {
      if (isExternal) renderExternalLinks({countsOnly: true});
      continue;
    }
    body.replaceChildren(...displayed.map(prop => rankRow(prop, connected.get(prop.id), drafted.has(prop.id), isExternal)));
    if (isExternal) renderExternalLinks();
    renderRankingColumns(id);
  }
  renderTableWidth($('ranking-body'));
  $('ranking-empty').hidden = main.length + ratings.length + external.length > 0;
  $('ranking-more').hidden = main.length <= RANKING_PREVIEW;
  const expand = $('show-all-properties');
  expand.setAttribute('aria-expanded', String(state.allMainProperties));
  expand.textContent = state.allMainProperties ? 'Свернуть до 50' : `Развернуть все ${count(main.length)}`;
}

function setWorkflow(workflow, {keepSearch = false, updateUrl = true} = {}) {
  if (state.workflow === workflow) return;
  state.workflow = workflow;
  if (!keepSearch) $('parameter-search').value = '';
  if (workflow === 'repair') $('parameter-grid').open = true;
  if (workflow !== 'new') $(workflow + '-workspace').append($('parameters'));
  for (const mode of WORKFLOWS) {
    const active = mode === workflow;
    const tab = $(mode + '-tab');
    tab.setAttribute('aria-pressed', String(active));
    $(mode + '-workspace').hidden = !active;
  }
  if (workflow === 'new') {
    void loadCachedRating();
    renderNewFields();
    renderRanking();
  } else renderParameters();
  if (updateUrl) saveLocation('pushState');
}

function setFullMode(active, {updateUrl = true} = {}) {
  state.fullMode = active;
  const toggle = $('analysis-mode');
  toggle.classList.toggle('is-full', active);
  toggle.textContent = active ? 'К расхождениям' : 'Показать все параметры';
  renderParameters();
  if (updateUrl) saveLocation('replaceState');
}

$('search-form').addEventListener('submit', findCard);
$('title').addEventListener('input', cancelCardLoad);
attachUpdates({
  api, el,
  context: () => ({title: state.info?.title, supported: state.card?.supported, scanning: state.ratingLoading}),
  scan: () => scanArticles(true),
  inclusions: () => loadInclusions(inclusionLinks, true),
  async onUpdated(key, status) {
    if (key === 'catalog') {
      setCooldown($('popular-refresh'), status.nextAt);
      const {titles, catalogCount} = await api('/api/catalog');
      const catalog = await loadCatalog();
      catalog.splice(0, catalog.length, ...titles);
      showCatalogTotal(catalogCount);
    }
    if (['catalog', 'counts', 'checks'].includes(key)) await loadPopular();
    if (key === 'external') {
      setCooldown($('refresh-external'), status.nextAt);
      if ($('external-properties').open) await checkExternalLinks();
    }
    if (key === 'properties' && state.card?.supported) {
      const generation = state.generation;
      const [card, rating] = await Promise.all([forCard('card'), state.rating ? forCard('rating') : null]);
      if (state.generation !== generation) return;
      state.card.propertyLabels = card.propertyLabels;
      if (rating?.result && state.rating) {
        state.rating.properties = rating.result.properties;
        renderRanking();
      }
      if (state.workflow !== 'new') renderParameters();
    }
  },
});
attachAutocomplete($('title'), $('title-suggestions'), $('title-suggestion-status'), $('title-suggestion-popup'),
  $('search-form'), loadCatalog, () => !document.body.classList.contains('landing'),
  async prefix => (await api('/api/catalog?' + new URLSearchParams({prefix}))).titles);
void loadCatalog().catch(() => {});
$('popular').addEventListener('toggle', () => loadPopular());
$('popular-refresh').addEventListener('click', () => {
  $('popular').open = true;
  void loadPopular(true);
});
$('popular-more').addEventListener('click', showMorePopular);
$('popular-filter').addEventListener('change', updatePopularFilter);
$('analysis-mode').addEventListener('click', () => setFullMode(!state.fullMode));
$('cfup').addEventListener('toggle', renderCFUP);
$('example-check').addEventListener('toggle', renderExampleCheck);
$('repair-tab').addEventListener('click', () => {
  setWorkflow('repair');
  if (!$('source-workspace').hidden || $('parameters').getBoundingClientRect().top > innerHeight * .7) {
    $('parameters').scrollIntoView();
  }
});
for (const [index, mode] of ACTIONS.entries()) {
  const tab = $(mode + '-tab');
  tab.addEventListener('click', () => setWorkflow(mode));
  tab.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const shift = event.key === 'ArrowRight' ? 1 : -1;
    const next = event.key === 'Home' ? ACTIONS[0] : event.key === 'End' ? ACTIONS.at(-1) :
      ACTIONS[(index + shift + ACTIONS.length) % ACTIONS.length];
    setWorkflow(next);
    $(next + '-tab').focus();
  });
}
$('parameter-head').addEventListener('click', event => {
  const button = event.target.closest('[data-toggle-column]');
  if (button) toggleColumn(button, state.columns, $('parameter-head'), renderParameters);
});
$('analysis').addEventListener('click', event => {
  const button = event.target.closest('[data-table-width]');
  if (!button) return;
  if (wideTables.has(state.workflow)) wideTables.delete(state.workflow);
  else wideTables.add(state.workflow);
  renderTableWidth(button.closest('.table-panel'));
  try {
    localStorage.setItem(widthKey, [...wideTables].join(','));
  } catch {
    // The current view does not depend on persistent storage.
  }
});
$('scan').addEventListener('click', event => scanArticles(event.ctrlKey || event.metaKey));
$('rescan').addEventListener('click', () => scanArticles(true));
$('new-field-form').addEventListener('submit', addNewField);
$('new-field-insert').addEventListener('change', event => chooseNewFieldPlacement(event.target.value));
for (const id of ['new-field-name', 'new-field-heading']) {
  $(id).addEventListener('input', () => renderNewFieldPlacement());
}
const placementList = $('new-field-preview');
placementList.addEventListener('dragstart', event => {
  if (!event.target.closest('.new-field-current')) return;
  event.dataTransfer.setData('text/plain', 'new-field');
  event.dataTransfer.effectAllowed = 'move';
  placementList.classList.add('is-dragging');
});
placementList.addEventListener('dragover', event => {
  const row = event.target.closest('[data-insert-before]:not(.new-field-current)');
  if (!row || !placementList.classList.contains('is-dragging')) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = 'move';
  placementList.querySelector('.is-drop-target')?.classList.remove('is-drop-target');
  row.classList.add('is-drop-target');
});
placementList.addEventListener('drop', event => {
  const row = event.target.closest('[data-insert-before]:not(.new-field-current)');
  if (!row || !placementList.classList.contains('is-dragging')) return;
  event.preventDefault();
  placementList.classList.remove('is-dragging');
  chooseNewFieldPlacement(row.dataset.insertBefore, row.dataset.beforeDraft ?? null);
});
placementList.addEventListener('dragend', () => {
  placementList.classList.remove('is-dragging');
  placementList.querySelector('.is-drop-target')?.classList.remove('is-drop-target');
});
placementList.addEventListener('click', event => {
  const row = event.target.closest('[data-insert-before]:not(.new-field-current)');
  if (row) chooseNewFieldPlacement(row.dataset.insertBefore, row.dataset.beforeDraft ?? null);
});
$('copy-new-source').addEventListener('click', () => copyFullSource('new-fields-copy-message'));
$('refresh-external').addEventListener('click', () => checkExternalLinks(true));
$('external-properties').addEventListener('toggle', () => {
  if ($('external-properties').open) void checkExternalLinks();
});
for (const id of RANK_GROUPS) {
  $(id).addEventListener('toggle', renderRanking);
  const header = $(id).querySelector('thead');
  header.addEventListener('click', event => {
    const button = event.target.closest('[data-toggle-column]');
    if (!button) return;
    if (button.dataset.toggleColumn === 'descriptions') {
      state.rankingDescriptions = !state.rankingDescriptions;
      renderRanking();
      header.querySelector('[data-toggle-column=descriptions]').focus({preventScroll: true});
      return;
    }
    const preferences = state.rankingColumns.get(id) ?? new Map();
    state.rankingColumns.set(id, preferences);
    toggleColumn(button, preferences, header, () => {
      renderRankingColumns(id);
      renderTableWidth($('ranking-body'));
    });
  });
}
$('show-all-properties').addEventListener('click', () => {
  state.allMainProperties = !state.allMainProperties;
  renderRanking();
});
for (const [id, kind] of [['snippet-td', 'td'], ['copy-cfup', 'cfup'], ['snippet-example', 'example']]) {
  const button = $(id);
  button.addEventListener('click', () => snippet(kind, button));
}
$('snippet-wikidata').addEventListener('click', () => copyFullSource('parameter-copy-message'));
$('copy-source-code').addEventListener('click', () => copyFullSource('source-copy-message'));
for (const kind of ['source', 'td']) {
  $(kind + '-nav').addEventListener('click', () => setDraftOpen(kind, $(kind + '-workspace').hidden));
}
$('copy-td-code').addEventListener('click', () =>
  copyExport('TemplateData', state.td.title, $('td-text').textContent, 'td-copy-message'));
$('undo-td').addEventListener('click', () => $('undo-last').click());
$('undo-code').addEventListener('click', () => {
  const previous = state.codeUndo.pop();
  useCodeDraft(previous.card, previous.changes);
});
$('pick-names').addEventListener('click', () => setPickerMode('names'));
$('pick-free').addEventListener('click', () => setPickerMode('free'));
for (const [direction, offset] of [['prev', -1], ['next', 1]]) {
  $('pick-' + direction).addEventListener('click', () => openPicker(picker.choices, picker.index + offset));
  $('new-field-' + direction).addEventListener('click', () => {
    openNewField(newFieldChoices[newFieldChoices.indexOf(state.newFieldProperty) + offset]);
  });
}
$('pick-search').addEventListener('submit', event => {
  event.preventDefault();
  void searchPicker();
});
$('pick-confirm').addEventListener('click', confirmProperty);
$('property-picker').addEventListener('close', () => {
  const current = picker;
  picker = undefined;
  current?.request?.abort();
  if (current?.generation === state.generation) {
    renderParameters();
    const number = current.row.wikidataTarget?.number;
    const button = number === undefined ? $('manual-fields-list').querySelectorAll('button')[current.index]
      : $('parameter-body').querySelector(`[data-pick-field="${number}"]`);
    button?.focus({preventScroll: true});
  }
});
$('copy-snippet').addEventListener('click', copySnippet);
$('edit-form').addEventListener('submit', saveParameter);
$('delete-parameter').addEventListener('click', () => applyDraft(updateParameter(state.draft, state.edit.tdName, null)));
$('undo-last').addEventListener('click', () => {
  message('td-copy-message');
  state.draft = state.undo.pop();
  renderParameters();
});
for (const id of ['parameter-search', 'issues-only', 'changes-only']) $(id).addEventListener('input', renderParameters);
$('clear-parameter-filters').addEventListener('click', () => {
  $('parameter-search').value = '';
  $('issues-only').checked = $('changes-only').checked = false;
  renderParameters();
  $('parameter-search').focus();
});
for (const id of ['property-search', 'only-candidates', 'hide-identifiers']) {
  $(id).addEventListener('input', () => renderRanking({filterOnly: true}));
}
for (const button of document.querySelectorAll('[data-close]')) button.addEventListener('click', () => $(button.dataset.close).close());
window.addEventListener('popstate', restoreLocation);
const analysisToolbar = $('analysis-toolbar');
new ResizeObserver(([entry]) => {
  analysisToolbar.parentElement.style.setProperty('--analysis-toolbar-height', `${entry.borderBoxSize[0].blockSize}px`);
}).observe(analysisToolbar);
attachTooltips();
restoreLocation();
