const normalizedTitle = value => value.normalize('NFC').replaceAll('_', ' ').trim()
  .replace(/^(шаблон|template|ш)\s*:\s*/i, '').replace(/\s+/g, ' ')
  .toLocaleLowerCase('ru');
const titleKey = value => normalizedTitle(value).replaceAll('ё', 'е');

export function matchingTitles(titles, value, limit = 8) {
  const query = titleKey(value);
  if (!query) return [];
  const matches = [];
  for (const title of titles) {
    const key = titleKey(title);
    const index = key.indexOf(query);
    if (index < 0) continue;
    const rank = key === query ? 0 : index === 0 ? 1 : key[index - 1] === ' ' ? 2 : 3;
    matches.push({title, rank});
  }
  return matches.sort((a, b) => a.rank - b.rank).slice(0, limit).map(item => item.title);
}

export function exactTitle(titles, value) {
  const key = titleKey(value);
  const matches = titles.filter(title => titleKey(title) === key);
  return matches.find(title => normalizedTitle(title) === normalizedTitle(value)) ??
    (matches.length === 1 ? matches[0] : undefined);
}

export function attachAutocomplete(input, list, status, popup, form, load, autoSubmitEnabled = () => true, search) {
  let catalog;
  let loading;
  let revision = 0;
  let matches = [];
  let active = -1;
  let autoSubmit;

  function showStatus(message) {
    status.textContent = message;
    status.hidden = !message;
    popup.hidden = !message && !matches.length;
  }

  function select(index) {
    active = index;
    Array.from(list.children).forEach((option, position) => option.setAttribute('aria-selected', String(position === index)));
    if (index < 0) input.removeAttribute('aria-activedescendant');
    else {
      input.setAttribute('aria-activedescendant', list.children[index].id);
      list.children[index].scrollIntoView({block: 'nearest'});
    }
  }

  function show(titles) {
    matches = titles;
    list.replaceChildren(...titles.map((title, index) => {
      const option = document.createElement('li');
      option.role = 'option';
      option.id = `${list.id}-${index}`;
      option.dataset.index = index;
      option.textContent = title;
      return option;
    }));
    input.setAttribute('aria-expanded', String(titles.length > 0));
    select(-1);
    showStatus('');
  }

  function close() {
    clearTimeout(autoSubmit);
    revision++;
    show([]);
  }

  async function refresh(event) {
    clearTimeout(autoSubmit);
    const version = ++revision;
    const value = input.value;
    show([]);
    if (!titleKey(value)) return;
    if (!catalog) {
      showStatus('Загружаем список карточек…');
      loading ??= load().then(titles => { catalog = titles; }).finally(() => { loading = null; });
      try {
        await loading;
      } catch {
        if (version === revision) showStatus('Подсказки временно недоступны');
        return;
      }
    }
    if (version !== revision) return;
    let results = matchingTitles(catalog, value);
    show(results);
    const prefix = normalizedTitle(value);
    if (search && prefix.length >= 3 && results.length < 8 && !exactTitle(results, value)) {
      await new Promise(resolve => setTimeout(resolve, 270));
      if (version !== revision || active >= 0) return;
      try {
        const extra = await search(prefix);
        if (version !== revision || active >= 0) return;
        results = matchingTitles([...new Set([...results, ...extra])], value);
        show(results);
      } catch {
        if (version !== revision) return;
        if (!results.length) showStatus('Поиск в Википедии временно недоступен');
        return;
      }
    }
    if (!results.length) showStatus('Совпадений нет');
    const exact = event.type === 'input' && autoSubmitEnabled() ? exactTitle(results, value) : undefined;
    if (exact) {
      autoSubmit = setTimeout(() => {
        if (version === revision && input.value === value && active < 0) submitTitle(exact);
      }, 350);
    }
  }

  function submitTitle(title) {
    input.value = title;
    close();
    form.requestSubmit();
  }

  input.addEventListener('input', event => { if (!event.isComposing) void refresh(event); });
  input.addEventListener('focus', refresh);
  input.addEventListener('blur', close);
  form.addEventListener('submit', close);
  list.addEventListener('mousedown', event => event.preventDefault());
  list.addEventListener('click', event => {
    const option = event.target.closest('[role=option]');
    if (option) submitTitle(matches[Number(option.dataset.index)]);
  });
  input.addEventListener('keydown', event => {
    if (event.isComposing) return;
    if (event.key === 'Escape' && !popup.hidden) {
      event.preventDefault();
      close();
    } else if (matches.length && ['ArrowDown', 'ArrowUp'].includes(event.key)) {
      event.preventDefault();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      const start = active < 0 ? (step === 1 ? -1 : 0) : active;
      select((start + step + matches.length) % matches.length);
    } else if (event.key === 'Enter' && active >= 0) {
      event.preventDefault();
      submitTitle(matches[active]);
    }
  });
}
