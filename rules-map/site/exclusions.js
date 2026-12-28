'use strict';

// Список открывается отдельно от карты и использует тот же снимок.
function setupExclusions({data, wiki, norm, fmt, months, selection}) {
  const dialog = document.getElementById('excludedDialog');
  const input = document.getElementById('excludedQuery');
  const tree = document.getElementById('excludedTree');
  const counter = document.getElementById('excludedCount');
  const descriptions = {
    'Исключены вручную': 'Страницы, исключённые владельцем карты.',
    'Архивы': 'По названию страницы или архивной категории.',
    'Массовые подстраницы': 'В исходной ветке не менее ' + data.limit + ' подстраниц. Отдельные документы проходят отбор по категориям.',
    'Заявки, журналы и серии однотипных страниц': 'По списку веток и шаблонам названий, включая публикации прессы и пресс-релизы.',
    'Служебные страницы': 'Скрипты, заготовки, служебные названия и мягкие перенаправления.',
    'Недоступны при загрузке': 'Страницы, которые не удалось получить во время сборки.',
  };
  const total = Object.values(data.excluded).reduce((a,b) => a+b,0);
  const collator = new Intl.Collator('ru',{numeric:true});
  const short = title => title.replace(/^Википедия:/,'');
  const batchSize = 60;
  let timer;

  // Переменные меняют только подпись серии. Ссылки всегда берутся из реальных названий.
  function pattern(tail) {
    return tail
      .replace(/\/\d{1,2} (?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)(?: ((?:19|20)\d{2}))?$/i,
        (_,year) => '/{день} {месяц}' + (year ? ' {год}' : ''))
      .replace(/\/(?:январь|февраль|март|апрель|май|июнь|июль|август|сентябрь|октябрь|ноябрь|декабрь) (?:19|20)\d{2}$/i,'/{месяц} {год}')
      .replace(/\/(?:19|20)\d{2}, \d{1,2}-я неделя$/,'/{год}, {номер}-я неделя')
      .replace(/([ /])(?:19|20)\d{2}([-/])(?:0?[1-9]|1[0-2])(?:\2(\d{1,2}))?$/,
        (_,prefix,sep,day) => prefix+'{год}'+sep+'{месяц}'+(day ? sep+'{день}' : ''))
      .replace(/([ /])(?:19|20)\d{2}$/,'$1{год}')
      .replace(/(\/Архив[ /]?)\d{1,3}$/i,'$1{номер}');
  }

  function element(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function branch(label, count, fill, expand = false, hint = '') {
    const section = element('details');
    const summary = element('summary');
    const caption = element('span','excluded-name');
    for (const part of label.split(/(\{(?:год|месяц|день|номер)\})/)) {
      caption.append(part.startsWith('{') ? element('span','variable',part) : part);
    }
    if (hint) caption.append(element('small','',hint));
    summary.append(caption,element('span','excluded-number',fmt(count)));
    section.append(summary);
    const populate = () => {
      if (!section.open || section.childElementCount > 1) return;
      const body = element('div','excluded-children');
      fill(body);
      section.append(body);
    };
    section.addEventListener('toggle',populate);
    if (expand) {
      section.open = true;
      populate();
    }
    return section;
  }

  function links(container, root, tails) {
    let pos = 0;
    const more = element('button','text-btn load-more');
    function next() {
      const end = Math.min(tails.length,pos+batchSize);
      for (; pos < end; pos++) {
        const title = root+tails[pos];
        const link = element('a','excluded-link',short(title));
        link.href = wiki(title);
        link.target = '_blank';
        link.rel = 'noopener';
        link.title = title;
        container.append(link);
        selection.excluded(link);
      }
      if (pos < tails.length) {
        more.textContent = 'Показать ещё ' + fmt(Math.min(batchSize,tails.length-pos)) + ' · осталось ' + fmt(tails.length-pos);
        container.append(more);
      } else more.remove();
    }
    more.onclick = next;
    next();
  }

  function showSeries(container, root, tails) {
    if (tails.length > batchSize) {
      const years = d3.groups(tails,t => t.match(/(?:^|[ /])((?:19|20)\d{2})(?=[, /-]|$)/)?.[1]);
      if (years.length > 1 && years.every(([year]) => year)) {
        for (const [year,items] of years.sort(([a],[b]) => b-a)) {
          container.append(branch(year,items.length,body => showSeries(body,root,items)));
        }
        return;
      }
      const order = 'января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split(' ');
      const monthly = d3.groups(tails,t => order.indexOf(t.match(/^\/\d{1,2} ([а-я]+) \d{4}$/i)?.[1]));
      if (monthly.length > 1 && monthly.every(([month]) => month >= 0)) {
        for (const [month,items] of monthly.sort(([a],[b]) => a-b)) {
          container.append(branch(months[month],items.length,body => links(body,root,items.sort(collator.compare))));
        }
        return;
      }
    }
    links(container,root,tails);
  }

  function showRoot(container, root, tails) {
    const single = [];
    for (const [mask,items] of d3.groups(tails,pattern)) {
      if (items.length < 2) single.push(items[0]);
      else container.append(branch(short(root)+mask,items.length,
        body => showSeries(body,root,items)));
    }
    if (single.length <= batchSize) {
      links(container,root,single);
      return;
    }
    // В больших ветках сначала выделить общие пути, затем сгруппировать оставшиеся названия по алфавиту.
    const rest = [];
    for (const [prefix,items] of d3.groups(single,t => t.match(/^\/[^/]+(?=\/)/)?.[0])) {
      if (!prefix || items.length < 2) rest.push(...items);
      else container.append(branch(short(root)+prefix,items.length,
        body => showRoot(body,root+prefix,items.map(t => t.slice(prefix.length)))));
    }
    if (rest.length < 300) links(container,root,rest);
    else {
      const initials = d3.groups(rest,t => t[1]?.toUpperCase().match(/[А-ЯЁA-Z]/)?.[0] || 'Другие');
      initials.sort(([a],[b]) => collator.compare(a,b));
      for (const [letter,items] of initials) {
        container.append(branch(letter,items.length,body => links(body,root,items.sort(collator.compare))));
      }
    }
  }

  function showReason(container, branches, expand) {
    for (const {root,tails,group} of branches) {
      if (group) container.append(branch(group,tails.length,body => links(body,root,tails),expand));
      else if (tails.length === 1) links(container,root,tails);
      else container.append(branch(short(root),tails.length,body => showRoot(body,root,tails),expand));
    }
  }

  function draw() {
    const q = norm(input.value);
    const fragment = document.createDocumentFragment();
    let found = 0;
    for (const [reason,branches] of Object.entries(data.exclusionIndex).sort(([a],[b]) => data.excluded[b]-data.excluded[a])) {
      const matches = [];
      let count = 0;
      for (const {root,tails,group} of branches) {
        const items = !q || norm(group || root).includes(q) ? tails : tails.filter(tail => norm(root+tail).includes(q));
        if (items.length) matches.push({root,tails:items,group});
        count += items.length;
      }
      if (!count) continue;
      found += count;
      matches.sort((a,b) => Number(!!b.group)-Number(!!a.group) || collator.compare(short(a.root),short(b.root)));
      fragment.append(branch(reason,count,body => showReason(body,matches,!!q && (count <= batchSize || matches.length === 1)),
        !!q && matches.length <= 12,descriptions[reason]));
    }
    if (!found) fragment.append(element('p','no-exclusions','В списке исключений совпадений нет.'));
    counter.textContent = fmt(found) + ' из ' + fmt(total);
    tree.replaceChildren(fragment);
    tree.scrollTop = 0;
  }

  function save() {
    const hash = new URLSearchParams(location.hash.slice(1));
    if (dialog.open) hash.set('exclusions',input.value);
    else hash.delete('exclusions');
    history.replaceState(null,'',location.href.split('#')[0]+(hash.size ? '#'+hash : ''));
  }

  function show(value) {
    document.getElementById('about').close();
    input.value = value;
    draw();
    if (!dialog.open) dialog.showModal();
  }
  for (const button of document.querySelectorAll('[data-exclusions]')) {
    button.onclick = () => { show(''); save(); };
  }
  input.oninput = () => {
    clearTimeout(timer);
    timer = setTimeout(() => { draw(); save(); },130);
  };
  input.onkeydown = e => {
    if (e.key === 'Escape' && !e.isComposing) {
      e.preventDefault();
      dialog.close();
    }
  };
  dialog.addEventListener('close',() => {
    clearTimeout(timer);
    tree.replaceChildren();
    save();
  });
  function sync() {
    const value = new URLSearchParams(location.hash.slice(1)).get('exclusions');
    if (value !== null) show(value);
    else if (dialog.open) dialog.close();
  }
  window.addEventListener('hashchange',sync);
  sync();
}
