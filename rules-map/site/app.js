(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const data = window.RULESMAP;
  if (!data || !window.d3) {
    $('panel').textContent = 'Не удалось загрузить данные. Проверьте файлы data/pages.js и vendor/d3.min.js.';
    return;
  }
  const pages = data.pages;
  const byId = new Map(pages.map(p => [p.id, p]));
  // Если промежуточная страница отсутствует, взять ближайшую существующую в том же пространстве.
  const byTitle = new Map(pages.map(p => [p.ns + ':' + p.title, p]));
  const parents = new Map();
  for (const p of pages) {
    let title = p.title;
    while (title.lastIndexOf('/') > 0) {
      title = title.slice(0,title.lastIndexOf('/'));
      const ancestor = byTitle.get(p.ns + ':' + title);
      if (ancestor) {
        parents.set(p,ancestor);
        break;
      }
    }
  }
  const parent = p => parents.get(p);
  function branchRoot(p) {
    while (parent(p) && (!state.hideOld || active(parent(p)))) p = parent(p);
    return p;
  }
  const family = main => available.filter(item => branchRoot(item) === main);
  const palette = ['#3366cc','#008872','#db8515','#9154b2','#1b90c1','#c3638b',
    '#748d24','#cd6032','#5864ae','#138997','#a97a27','#b44474','#637488'];
  const colors = new Map(data.topics.map((t,i) => [t,palette[i]]));
  const color = p => colors.get(p.topic);
  const rings = {
    outdated: ['Устарело','Нужно обновить'],
    closed: ['Отклонено','Историческая','Отменено'],
    pending: ['В разработке','Обсуждается'],
  };
  const ring = p => Object.keys(rings).find(key => rings[key].includes(p.status)) || '';
  const oldStatuses = new Set([...rings.outdated,'Отменено']);
  const inactiveStatuses = new Set([...rings.outdated,...rings.closed]);
  const active = p => !inactiveStatuses.has(p.status);
  const isSubpage = p => parents.has(p);
  const exclusionKeys = ['hideOld','hideSubpages'];
  const oldFilters = new Set(['old','outdated','closed',...inactiveStatuses]);
  const names = { topic:'Темы', kind:'Типы страниц', status:'Статусы', created:'Год создания', modified:'Год изменения' };
  const fields = ['q','topic','kind','status','age','year'];
  const isDate = key => key === 'created' || key === 'modified';
  const botsOnly = 'Только боты';
  const pageDate = (p,key) => key === 'created' ? p.created : p.modified;
  const groupName = (p,key) => isDate(key) ? (pageDate(p,key)?.slice(0,4) || botsOnly) : p[key];
  function compareDates(a,b,newest = true) {
    const x = pageDate(a,state.by), y = pageDate(b,state.by);
    if (!x || !y) return Number(!!y)-Number(!!x);
    return newest ? y.localeCompare(x) : x.localeCompare(y);
  }
  const months = ['Январь','Февраль','Март','Апрель','Май','Июнь','Июль','Август','Сентябрь','Октябрь','Ноябрь','Декабрь'];
  const norm = s => s.replaceAll('_',' ').trim().toLowerCase().replaceAll('ё','е')
    .replace(/^(вп|википедия|wp|wikipedia)\s*:\s*/,'').replace(/^про\s*:\s*/,'проект:');
  const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
  const fmt = n => n.toLocaleString('ru-RU');
  const date = str => str ? str.split('-').reverse().join('.') : '—';
  const external = (url, label, cls = '') => `<a href="${esc(url)}" target="_blank" rel="noopener" class="${cls}">${esc(label)}</a>`;
  const wiki = title => 'https://ru.wikipedia.org/wiki/' + encodeURIComponent(title.replaceAll(' ','_')).replaceAll('%3A',':').replaceAll('%2F','/');
  const swatch = col => `<i class="swatch" style="--color:${col}"></i>`;
  const badge = p => `<span class="tag ${ring(p) || (p.status === 'Принято' ? 'ok' : '')}">${esc(p.status)}</span>`;
  const type = p => `<span class="tag">${esc(p.kind)}</span>`;
  const fullTitle = p => p.ns === 104 ? p.title : 'Википедия:' + p.title;
  const selection = createSelection(data,fullTitle);
  function pagePath(p) {
    const shortcuts = p.aliases.filter(a => !a.includes(' ') && (a === a.toUpperCase() || p.ns === 104))
      .slice(0,4).map(s => s.startsWith('ПРО:') ? s : 'ВП:' + s);
    return `<div class="page-path">
      <div class="path-topic">${swatch(color(p))}${esc(p.topic)}</div>
      <div class="path-sub">${esc(p.sub)}</div>
      ${shortcuts.length ? `<ul class="shortcuts" aria-label="Сокращения">
        ${shortcuts.map(s => `<li>${esc(s)}</li>`).join('')}</ul>` : ''}
    </div>`;
  }
  const alphabetical = new Intl.Collator('ru',{ numeric:true }).compare;
  const compare = (a,b) => alphabetical(a.title,b.title);
  const popular = (a,b) => b.links-a.links || compare(a,b);
  const text = new Map(pages.map(p => [p.id, [p.title,p.summary,...p.aliases].map(norm).join(' ')]));
  const projectKind = 'Соглашение проекта';
  const disambig = 'Страница значений';
  const kinds = ['Правило','Руководство','Проект правила',projectKind,'Соглашение','Консенсусное эссе','Эссе','Справка','Информация',disambig,'Другие страницы'];
  const statuses = ['Принято','В разработке','Обсуждается','Устарело','Нужно обновить','Отменено','Отклонено','Историческая','Без отметки'];
  const allowed = {topic:data.topics, kind:kinds, status:statuses};
  const fixedColors = ['#3366cc','#02856c','#bc7617','#007d87','#8d60b1','#c15c38','#178aa7','#b44474','#5273a5','#637488','#8191a4'];
  const statusColors = ['#07866c','#36c','#a87c1c','#c7392e','#bf6b27','#892b28','#ab5f26','#786495','#8494a6'];
  const groupColor = (by,name) => isDate(by) ? (by === 'created' ? '#3366cc' : '#008872') : by === 'topic' ? colors.get(name) :
    (by === 'kind' ? fixedColors : statusColors)[allowed[by].indexOf(name)];
  let state, available, matches, groups, previous, timer;
  const chart = createMap({
    color, ring, choose, openGroup, groupName, isDate, parent,
    layoutGroups: (source,by) => grouped(source,by).map(g => ({
      ...g, items:g.items.sort((a,b) => alphabetical(a.sub,b.sub) || compare(a,b)),
    })),
    preview: p => `<b>${esc(p.title)}</b>
      <div class="preview-tags">${type(p)}${badge(p)}</div>
      <small>Создание · ${date(p.created)}<br>Правка без ботов · ${date(p.modified)}</small>
      <span class="clamp">${esc(p.summary)}</span>`,
    note: (p,lines) => `<b>${esc(p.title)}</b>` +
      (lines > 3 ? `<span style="-webkit-line-clamp:${lines-3}">${esc(p.summary || p.kind)}</span>` : ''),
  });

  function resolveExclusions(s) {
    if (s.hideSubpages) {
      s.branch = null;
      if (isSubpage(byId.get(s.page))) s.page = null;
    }
    if (!s.hideOld) return;
    if (oldFilters.has(s.status)) s.status = '';
    if (s.by === 'status' && inactiveStatuses.has(s.group)) s.group = '';
    if (inactiveStatuses.has(byId.get(s.page)?.status)) s.page = null;
    if (inactiveStatuses.has(byId.get(s.branch)?.status)) s.branch = null;
  }

  function navigate(change, replace = false) {
    clearTimeout(timer);
    const next = { ...state, ...change };
    if (!change.branch && !Object.hasOwn(change,'hideOld')) next.branch = null;
    if (next.by !== state.by && !Object.hasOwn(change,'year')) next.year = '';
    resolveExclusions(next);
    const hash = new URLSearchParams();
    for (const [k,v] of Object.entries(next)) {
      if (!v || (k === 'by' && v === 'topic') || (k === 'view' && v === 'map') || (k === 'sort' && v === 'alpha')) continue;
      hash.set(k,v);
    }
    const url = location.href.split('#')[0] + (hash.size ? '#' + hash : '');
    if (url !== location.href) history[replace ? 'replaceState' : 'pushState'](null,'',url);
    render();
  }

  function readState() {
    const hash = new URLSearchParams(location.hash.slice(1));
    const s = {
      by: Object.hasOwn(names,hash.get('by')) ? hash.get('by') : 'topic',
      view: ['map','list','stats'].includes(hash.get('view')) ? hash.get('view') : 'map',
      sort: ['recent','old','links'].includes(hash.get('sort')) ? hash.get('sort') : 'alpha',
      hideOld: hash.get('hideOld') === '1' ? '1' : '',
      hideSubpages: hash.get('hideSubpages') === '1' ? '1' : '',
      page: Number(hash.get('page')) || null, group: hash.get('group') || '',
      branch: Number(hash.get('branch')) || null,
    };
    if (s.branch) s.by = 'topic';
    const year = $('year');
    year.parentElement.hidden = !isDate(s.by);
    if (isDate(s.by) && year.dataset.by !== s.by) {
      year.dataset.by = s.by;
      $('yearLabel').textContent = names[s.by];
      year.length = 1;
      for (const g of grouped(pages,s.by)) year.add(new Option(g.name,g.name));
    }
    for (const key of fields) {
      if (key === 'year' && !isDate(s.by)) { s.year = ''; continue; }
      const value = hash.get(key) || '';
      s[key] = key === 'q' || Array.from($(key).options).some(o => o.value === value) ? value : '';
    }
    resolveExclusions(s);
    for (const key of fields) {
      if ($(key).value !== s[key]) $(key).value = s[key];
      $(key).classList.toggle('active', !!s[key]);
    }
    return s;
  }

  function updateExclusionControls() {
    for (const key of exclusionKeys) $(key).checked = !!state[key];
    const hide = !!state.hideOld;
    $('legendOutdated').hidden = hide;
    $('legendClosed').hidden = hide;
    for (const option of $('status').options) {
      option.hidden = option.disabled = hide && oldFilters.has(option.value);
    }
  }

  function selectPages() {
    const q = norm(state.q);
    const exact = q ? pages.filter(p => norm(p.title) === q || p.aliases.some(a => norm(a) === q)) : [];
    const exactSearch = /^(вп|википедия|wp|wikipedia|проект|про)\s*:/i.test(state.q.trim()) && exact.length;
    const year = +data.date.slice(0,4);
    const cutoff = (year - (state.age === 'recent' ? 1 : Number(state.age))) + data.date.slice(4);
    const found = available.filter(p => {
      if (state.year && groupName(p,state.by) !== state.year) return false;
      if (state.topic === 'documents' ? p.kind === disambig : state.topic && p.topic !== state.topic) return false;
      if (state.kind === 'agreements') {
        if (p.ns !== 104 && !p.evidence.includes('Соглашения тематических разделов')) return false;
      } else if (state.kind && p.kind !== state.kind) return false;
      if (Object.hasOwn(rings,state.status)) {
        if (ring(p) !== state.status) return false;
      } else if (state.status && (state.status === 'old' ? !oldStatuses.has(p.status) : p.status !== state.status)) return false;
      if (state.age && (!p.modified || (state.age === 'recent' ? p.modified < cutoff : p.modified >= cutoff))) return false;
      if (exactSearch) return exact.includes(p);
      return !q || text.get(p.id).includes(q);
    });
    found.sort((a,b) => Number(exact.includes(b)) - Number(exact.includes(a)) || popular(a,b));
    return found;
  }

  function grouped(list, key) {
    const result = d3.groups(list, p => groupName(p,key)).map(([name,items]) => ({ name, items }));
    return result.sort(isDate(key) ? (a,b) => (Number(b.name) || 0)-(Number(a.name) || 0) :
      (a,b) => b.items.length-a.items.length || alphabetical(a.name,b.name));
  }

  function sectionsFor(list) {
    if (!isDate(state.by)) return grouped(list,state.by === 'topic' ? 'sub' : 'topic');
    return d3.groups(list, p => Number(pageDate(p,state.by)?.slice(5,7)) || 0).sort(([a],[b]) => b-a)
      .map(([month,items]) => ({ name:months[month-1] || 'Нет правок без ботов', items }));
  }

  function choose(id) {
    if (!matches.some(p => p.id === id)) {
      navigate({ ...cleared(), page:id, view:'map' });
    } else {
      navigate({ page:id, view:'map' });
    }
  }
  function openGroup(name) {
    if (groups.some(g => g.name === name)) navigate({ group:name, page:null });
    else {
      const p = matches.find(p => p.sub === name);
      if (p) navigate({ group:p.topic, page:null });
    }
  }
  function setPanelOpen(open) {
    $('panel').hidden = !open;
    $('showPanel').hidden = open;
  }
  function dismissPanel() {
    if (state.page || state.group || state.branch) {
      navigate(state.page ? {page:null} : {group:''});
    } else {
      setPanelOpen(false);
    }
  }
  const panelActive = () => state.view === 'map' && !$('panel').hidden && !document.querySelector('dialog[open]');
  function cleared() { return { q:'', topic:'', kind:'', status:'', age:'', year:'', group:'', page:null }; }

  function rows(list, detailed = false) {
    return list.map(p => `<button class="row" data-id="${p.id}">
      ${swatch(color(p))}<span>${esc(p.title)}<small class="clamp">${esc(detailed ? (p.summary || p.sub) : p.kind + ' · ' + p.status)}</small></span>
      ${detailed ? '<span class="row-meta">' + type(p) + badge(p) + '<time title="' +
        (state.by === 'created' ? 'Дата создания' : 'Последняя правка без ботов') + '">' +
        date(pageDate(p,state.by)) + '</time></span>' : '<span class="arrow">›</span>'}</button>`).join('');
  }

  function exportList() {
    const records = [['Страница','Тема','Подтема','Тип','Статус','Основание','Последняя правка без ботов',
      'Входящие ссылки','Версия без ботов','Дата создания','Последняя правка с ботами','Версия в снимке']];
    const version = rev => rev ? 'https://ru.wikipedia.org/w/index.php?oldid=' + rev : '';
    for (const p of matches) {
      records.push([fullTitle(p), p.topic, p.sub, p.kind, p.status, p.evidence.join(' · '),
        p.modified || '', p.links, version(p.modifiedRev), p.created, p.date, version(p.rev)]);
    }
    const cell = value => '"' + String(value).replaceAll('"','""') + '"';
    const csv = records.map(row => row.map(cell).join(';')).join('\r\n');
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob(['\uFEFF',csv], { type:'text/csv;charset=utf-8' }));
    link.download = 'rulesmap-' + data.date + '.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href),1000);
  }

  function pageHeading(p, back) {
    const project = p.ns === 104;
    const title = project ? p.title.replace(/^Проект:/,'') : p.title;
    return `<div class="page-heading">
      <button class="text-btn back" data-back>← ${esc(back)}</button>
      <span class="namespace${project ? ' project' : ''}" title="Пространство имён">
        <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M1 5 8 1.5 15 5 8 8.5Z M1 8 8 11.5 15 8 M1 11 8 14.5 15 11"/>
        </svg>${project ? 'Проект' : 'Википедия'}</span>
    </div><h2 title="${esc(fullTitle(p))}">${esc(title).replaceAll('/','/<wbr>')}</h2>`;
  }

  function sourceLinks(evidence) {
    if (!evidence.length) return '';
    const categories = [], templates = [];
    for (const name of evidence) {
      if (name.startsWith('Шаблон:')) templates.push(external(wiki(name),name.slice('Шаблон:'.length)));
      else categories.push(external(wiki('Категория:Википедия:' + name),name));
    }
    const row = (links,single,plural) => links.length ?
      `<div>${links.length === 1 ? single : plural} · ${links.join(' · ')}</div>` : '';
    return `<div class="meta sources">${row(categories,'Категория','Категории')}${row(templates,'Шаблон','Шаблоны')}</div>`;
  }

  function details(p, similar) {
    const main = branchRoot(p);
    const members = family(main);
    const page = wiki(fullTitle(p));
    const talk = p.ns === 104 ? p.title.replace(/^Проект:/,'Обсуждение проекта:') : 'Обсуждение Википедии:' + p.title;
    const base = 'https://ru.wikipedia.org/w/index.php?';
    return `${pageHeading(p,state.group || 'К обзору')}
      ${type(p)}${badge(p)}
      ${members.length > 1 ? `<button class="branch-link" data-branch="${main.id}">Показать ветку · ${members.length} стр.</button>` : ''}
      ${p.kind === disambig ? '<p>Здесь собраны разные значения одного названия. Полный список можно посмотреть в Википедии.</p>' : ''}
      ${p.ns === 104 ? '<div class="meta">' + external(wiki(p.title.split('/')[0]),p.title.split('/')[0]) + ' · Тематическое соглашение</div>' : ''}
      ${p.evidence.includes('Шаблон:Внимание') ? '<p>В начале страницы прямо указано, что соглашение устарело.</p>' : ''}
      ${p.status === 'Нужно обновить' ? '<p>Пометка об устаревшей информации может относиться к отдельному разделу.</p>' : ''}
      ${pagePath(p)}
      ${p.summary && p.kind !== disambig ? '<p class="summary">' + esc(p.summary) + '</p>' : ''}
      <div class="actions">${external(page,'Читать в Википедии ↗','primary')}
      ${external(wiki(talk),'Обсуждение')}</div>
      <div class="meta">Дата создания · ${date(p.created)}<br>
      <div class="edit-date"><span tabindex="0" aria-describedby="editHint">Последняя правка</span> · ${p.modifiedRev ? external(base + 'oldid=' + p.modifiedRev,date(p.modified)) : 'нет'} · ${external(base + 'curid=' + p.id + '&action=history','История')}
        <span id="editHint" role="tooltip">Правки действующих и бывших ботов не учитываются.</span>
      </div>
      ${p.modifiedRev !== p.rev ? 'Последняя правка бота · ' + external(base + 'oldid=' + p.rev,date(p.date)) + '<br>' : ''}
      ${p.kind === disambig ? '' : 'Ссылаются на страницу · ' + fmt(p.links) + ' из выборки'}</div>
      ${sourceLinks(p.evidence)}
      ${similar.length ? '<h3>' + (p.kind === disambig ? 'Варианты на карте' : 'Похожие страницы') + '</h3>' + rows(similar) : ''}`;
  }

  function panel(page, group, similar) {
    let html;
    if (page) html = details(page, similar);
    else if (group) {
      html = `<button class="text-btn back" data-back>← Все группы</button>
        <div class="panel-title"><h2>${esc(group.name)}</h2><small>${group.items.length}</small></div>
        <button class="text-btn" data-only="${esc(group.name)}">Оставить только эту группу</button>`;
      const sort = isDate(state.by) ? compareDates : popular;
      for (const section of sectionsFor(group.items)) html += `<h3>${esc(section.name)} · ${section.items.length}</h3>${rows(section.items.sort(sort))}`;
    } else if (state.kind === projectKind && matches.length) {
      html = `<h2>Соглашения проектов · ${matches.length}</h2>
        <p>Рекомендации отдельных тематических проектов. Для каждого документа указан источник отметки.</p>`;
      const projects = d3.groups([...matches].sort(compare), p => p.title.split('/')[0]);
      for (const [name,items] of projects) html += `<h3>${esc(name)}</h3>${rows(items)}`;
    } else if (state.q || matches.length <= 30) {
      html = `<h2>Результаты · ${fmt(matches.length)}</h2>` +
        (matches.length ? rows(matches) : '<p>Измените запрос или сбросьте фильтры.</p>');
    } else {
      const accepted = available.filter(p => p.status === 'Принято').length;
      const outdated = available.filter(p => oldStatuses.has(p.status)).length;
      const projects = available.filter(p => p.ns === 104).length;
      html = `<div class="panel-title"><h2>${names[state.by]}</h2><small>${fmt(matches.length)} стр.</small></div>
        <p>Выберите группу для просмотра или нажмите на точку, чтобы открыть карточку страницы.</p>
        <div class="quick">
          <button data-quick="Принято"><b>${accepted}</b>Правила и руководства</button>
          <button data-quick="old" ${state.hideOld ? 'hidden' : ''}><b>${outdated}</b>Устаревшие и отменённые</button>
        </div>
        <button class="project-link" data-projects>Соглашения проектов <b>${projects}</b></button>
        ${groups.map(g => `<button class="row" data-group="${esc(g.name)}">
          ${swatch(groupColor(state.by,g.name))}<span>${esc(g.name)}</span><span class="number">${fmt(g.items.length)}</span>
          <span class="arrow">›</span></button>`).join('')}
        ${state.by !== 'topic' ? '<p class="meta">Цвет точек обозначает тему страницы.</p>' : ''}
        <h3>Чаще всего упоминаются</h3>${rows(matches.slice(0,10))}`;
    }
    $('panel').innerHTML = html;
    if (page) selection.card($('panel'),page);
    $('panel').scrollTop = 0;
  }

  function listCard(group, sort, opened) {
    const subgroups = sectionsFor(group.items);
    const blocks = subgroups.map(sub => {
      const key = esc(group.name + '/' + sub.name);
      const expand = opened.has(key) || matches.length <= 12;
      return `<details data-section="${key}" ${expand ? 'open' : ''}>
        <summary>${esc(sub.name)} <small>(${fmt(sub.items.length)})</small></summary>
        ${rows(sub.items.sort(sort),true)}</details>`;
    });
    return `<article class="list-card" style="--accent:${groupColor(state.by,group.name)}">
      <div class="panel-title"><h2>${esc(group.name)}</h2><b>${fmt(group.items.length)}</b></div>
      ${blocks.join('')}</article>`;
  }

  function sheet() {
    const stats = state.view === 'stats';
    const opened = new Set(Array.from($('sheet').querySelectorAll('details[open]'),el => el.dataset.section));
    const scrollTop = previous?.sort !== state.sort ? $('sheet').scrollTop : 0;
    let html = `<div class="panel-title"><h2>${stats ? 'Сводка' : 'Список страниц'} · ${fmt(matches.length)}</h2>`;
    if (stats) {
      html += '</div><p>Выберите строку, чтобы открыть соответствующие страницы.</p><div class="stats">';
      for (const key of Object.keys(names)) {
        const sets = grouped(matches,key);
        const max = d3.max(sets, g => g.items.length);
        html += '<section><h3>' + names[key] + '</h3>';
        for (const g of sets) html += `<button class="bar" data-key="${key}" data-only="${esc(g.name)}">
          <span>${esc(g.name)}</span><i><u style="width:${100*g.items.length/max}%;--color:${groupColor(key,g.name)}"></u></i>
          <b>${fmt(g.items.length)}</b></button>`;
        html += '</section>';
      }
      html += '</div>';
    } else {
      html += `<div class="list-tools"><button id="expand" class="text-btn" ${matches.length ? '' : 'disabled'}>Раскрыть всё</button>
        <button id="export" ${matches.length ? '' : 'disabled'}>Скачать CSV</button>
        <select id="sort" aria-label="Сортировка в группах"><option value="alpha">По алфавиту</option>
        <option value="links">По числу ссылок</option><option value="recent">Сначала новые ${state.by === 'created' ? 'страницы' : 'правки'}</option>
        <option value="old">Сначала старые ${state.by === 'created' ? 'страницы' : 'правки'}</option></select></div></div>`;
      const sort = {alpha:compare, links:popular, recent:compareDates, old:(a,b) => compareDates(a,b,false)}[state.sort];
      html += '<div class="list-grid">' + groups.map(g => listCard(g,sort,opened)).join('') + '</div>';
    }
    if (!matches.length) html += '<p>Совпадений нет. <button class="text-btn" data-clear>Сбросить фильтры</button></p>';
    $('sheet').innerHTML = '<div>' + html + '</div>';
    $('sheet').scrollTop = scrollTop;
    if ($('sort')) {
      const sections = [...$('sheet').querySelectorAll('details')];
      const expanded = () => sections.length && sections.every(el => el.open);
      const updateToggle = () => { $('expand').textContent = expanded() ? 'Свернуть всё' : 'Раскрыть всё'; };
      for (const el of sections) el.ontoggle = () => { if (el.isConnected) updateToggle(); };
      $('expand').onclick = () => {
        const open = !expanded();
        for (const el of sections) el.open = open;
        updateToggle();
      };
      updateToggle();
      $('export').onclick = exportList;
      $('sort').value = state.sort;
      $('sort').onchange = e => navigate({sort:e.target.value});
    }
  }

  function showBranch(main, items) {
    const children = p => items.filter(i => parent(i) === p).sort(compare);
    const rowsFor = (p,depth) => `<button class="row" data-id="${p.id}" style="padding-left:${5+depth*15}px">
      <i class="swatch ${ring(p)}" style="--color:${color(p)}"></i>
      <span>${esc(p.title)}<small>${depth ? esc(p.status) : 'Основная страница'}</small></span><span class="arrow">›</span></button>` +
      children(p).map(n=>rowsFor(n,depth+1)).join('');
    $('panel').innerHTML = `${pageHeading(main,'К обзору')}
      <p>${items.length > 12 ? 'Наведите на точку или название в списке, чтобы увидеть связь с родительской страницей.' :
        'Тонкие линии соединяют страницу с её подстраницами.'}</p>
      <h3>Страницы ветки · ${items.length}</h3>
      <div class="branch-rows">${rowsFor(main,0)}</div>`;
    for (const row of $('panel').querySelectorAll('[data-id]')) {
      row.onpointerenter = row.onfocus = () => chart.highlight(+row.dataset.id);
      row.onpointerleave = row.onblur = () => chart.highlight(null);
    }
    $('panel').scrollTop = 0;
  }
  function render() {
    previous = state;
    state = readState();
    const exclusionsChanged = exclusionKeys.some(key => previous?.[key] !== state[key]);
    if (exclusionsChanged) {
      available = pages.filter(p => (!state.hideOld || active(p)) && (!state.hideSubpages || !isSubpage(p)));
    }
    updateExclusionControls();
    matches = selectPages();
    groups = grouped(matches,state.by);
    const inMap = state.view === 'map';
    $('mapView').hidden = !inMap;
    $('sheet').hidden = inMap;
    $('clear').hidden = !state.hideOld && !state.hideSubpages && !fields.some(k => state[k]);
    $('empty').hidden = !!matches.length;
    $('count').textContent = fmt(matches.length) + ' из ' + fmt(pages.length);
    document.querySelectorAll('[data-by]').forEach(b => b.setAttribute('aria-pressed', b.dataset.by === state.by && state.view !== 'stats'));
    document.querySelectorAll('[data-view]').forEach(b => b.setAttribute('aria-pressed', b.dataset.view === state.view));
    if (!inMap) { sheet(); return; }
    setPanelOpen(true);
    const page = matches.find(p => p.id === state.page);
    const branch = byId.get(state.branch);
    const main = branch && branchRoot(branch);
    const items = main && family(main);
    if (items?.length > 1) {
      chart.render(available,items,state.by,null,null,previous?.view === 'map',main);
      chart.focus(items.map(p=>p.id));
      showBranch(main,items);
      return;
    }
    const group = groups.find(g => g.name === state.group);
    // Связи карточки видны и за пределами результатов поиска. Скрытые страницы исключены из available.
    const similar = page ? page.similar.map(id => byId.get(id)).filter(p => available.includes(p)) : [];
    chart.render(available,matches.concat(similar),state.by,page,group?.name,previous?.view === 'map');
    if (page) chart.focus([page.id, ...similar.map(p => p.id)]);
    else if (group) chart.focus(group.items.map(p => p.id));
    else if (previous?.branch || previous?.page || previous?.group || previous?.by !== state.by || exclusionsChanged) chart.reset();
    panel(page,group,similar);
  }

  for (const [key, values] of Object.entries(allowed)) {
    if (key === 'topic') $(key).add(new Option('Без страниц значений','documents'));
    if (key === 'status') {
      $(key).add(new Option('Устаревшие и отменённые','old'));
      for (const [value,labels] of Object.entries(rings)) $(key).add(new Option(labels.join(' / '),value));
    }
    if (key === 'kind') $(key).add(new Option('Все тематические соглашения','agreements'));
    for (const name of values) $(key).add(new Option(name,name));
  }
  for (const key of fields) {
    $(key).addEventListener(key === 'q' ? 'input' : 'change', () => {
      clearTimeout(timer);
      const apply = () => navigate({ [key]:$(key).value, q:$('q').value, page:null, group:'' },key === 'q');
      if (key === 'q') timer = setTimeout(apply,130);
      else apply();
    });
  }
  for (const key of exclusionKeys) {
    $(key).onchange = e => navigate({ [key]:e.target.checked ? '1' : '', q:$('q').value });
  }
  $('q').onkeydown = e => {
    if (e.key === 'Enter') {
      navigate({ q:$('q').value, page:null, group:'' },true);
      if (matches.length) choose(matches[0].id);
    }
  };
  $('showPanel').onclick = () => {
    setPanelOpen(true);
    $('panel').focus({preventScroll:true});
  };
  document.addEventListener('keydown',e => {
    if (e.key !== 'Escape' || e.defaultPrevented || e.isComposing || !panelActive()) return;
    // После Enter в поле поиска сохранить запрос при выходе из карточки.
    e.preventDefault();
    if (e.repeat) return;
    const inPanel = $('panel').contains(document.activeElement);
    dismissPanel();
    if ($('panel').hidden) $('showPanel').focus({preventScroll:true});
    else if (inPanel) $('panel').focus({preventScroll:true});
  });
  document.addEventListener('click',e => {
    if (e.defaultPrevented) return;
    if (panelActive() && e.target.matches('#map, #canvas, #mapView, header, #filters, footer, main, body')) {
      dismissPanel();
      return;
    }
    const b = e.target.closest('button');
    if (!b) return;
    const d = b.dataset;
    if (d.branch) navigate({...cleared(),view:'map',by:'topic',branch:+d.branch});
    if (d.by) navigate({by:d.by,view:state.view === 'stats' ? 'map' : state.view,group:'',page:null});
    if (d.view) navigate({view:d.view,group:'',page:null});
    if (d.group) openGroup(d.group);
    if (d.id) choose(Number(d.id));
    if (d.quick) navigate({...cleared(),status:d.quick});
    if ('projects' in d) navigate({...cleared(),kind:projectKind,by:'topic'});
    if (d.only) {
      const key = d.key || state.by;
      const filter = isDate(key) ? {by:key,year:d.only} : {[key]:d.only};
      navigate({...filter, view:d.key ? 'list' : 'map', group:'',page:null});
    }
    if ('back' in d) dismissPanel();
    if ('clear' in d || b.id === 'clear') navigate({...cleared(),hideOld:'',hideSubpages:''});
    if ('info' in d || b.id === 'info') $('about').showModal();
  });
  document.querySelector('.brand').onclick = e => { e.preventDefault(); navigate({...cleared(),hideOld:'',hideSubpages:'',view:'map',by:'topic'}); chart.reset(); };
  window.addEventListener('hashchange',render);
  $('date').textContent = date(data.date);
  $('method').textContent = 'Из ' + fmt(data.wikipedia) + ' страниц пространства «Википедия» без перенаправлений отобрано ' +
    fmt(pages.length-data.projects) + '. Дополнительно включены соглашения из пространства «Проект» (' + data.projects +
    '). Для массовых веток порог составляет ' + data.limit + ' подстраниц. Исключены следующие страницы.';
  $('excluded').innerHTML = Object.entries(data.excluded).map(([k,v]) => `<div><span>${esc(k)}</span><b>${fmt(v)}</b></div>`).join('');
  setupExclusions({data, wiki, norm, fmt, months, selection});
  render();
})();
