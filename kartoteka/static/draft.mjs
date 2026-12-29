const servicePositions = new Map([['from', 1], ['nocat', 2], ['nocoord', 3]]);

export const serviceOrder = name => servicePositions.get(name) ?? 0;

export const parameterTypes = {
  unknown: 'Неизвестный', string: 'Строка', line: 'Строка без переносов', content: 'Содержимое',
  'unbalanced-wikitext': 'Неуравновешенный вики-текст', number: 'Число', boolean: 'Логическое',
  date: 'Дата', url: 'URL', 'wiki-page-name': 'Название страницы', 'wiki-file-name': 'Имя файла',
  'wiki-template-name': 'Название шаблона', 'wiki-user-name': 'Имя участника',
};

export function order(data) {
  return [...new Set([...(data.paramOrder ?? []), ...Object.keys(data.params)])]
    .filter(name => Object.hasOwn(data.params, name)).sort((a, b) => serviceOrder(a) - serviceOrder(b));
}

export function text(value) {
  if (typeof value === 'string') return value;
  return value?.ru ?? value?.en ?? Object.values(value ?? {})[0] ?? '';
}

export function resolved(data, name, seen = new Set()) {
  const param = Object.hasOwn(data.params, name) ? data.params[name] : {};
  if (!param.inherits || seen.has(name)) return param;
  return {...resolved(data, param.inherits, new Set([...seen, name])), ...param};
}

export function writeText(param, key, value, initial, inherited = '') {
  if (value === initial) return;
  const old = param[key];
  if (old && typeof old === 'object') {
    param[key] = {...old, ru: value};
  } else if (value || inherited) {
    param[key] = value;
  } else {
    delete param[key];
  }
}

function remapValues(value, oldName, newName) {
  if (Array.isArray(value)) {
    const remaining = value.map(entry => remapValues(entry, oldName, newName)).filter(entry => entry !== null);
    return remaining.length ? remaining : null;
  }
  return value === oldName ? newName : value;
}

export function updateParameter(data, oldName, newName, param) {
  const result = structuredClone(data);
  const entries = order(data).filter(name => name !== oldName).map(name => [name, result.params[name]]);
  if (newName !== null) {
    const index = oldName !== null ? order(data).indexOf(oldName) : entries.length;
    entries.splice(index, 0, [newName, param]);
  }
  const ordered = entries.sort(([a], [b]) => serviceOrder(a) - serviceOrder(b));
  result.params = Object.fromEntries(ordered);
  if (data.paramOrder || oldName !== newName) result.paramOrder = ordered.map(([name]) => name);

  if (oldName !== null && oldName !== newName) {
    for (const [name, definition] of ordered) {
      if (definition.inherits !== oldName) continue;
      if (newName !== null) definition.inherits = newName;
      else {
        // Materialize inherited values before removing their source.
        const effective = {...resolved(data, name), ...definition};
        delete effective.inherits;
        result.params[name] = effective;
      }
    }
    if (Array.isArray(result.sets)) {
      result.sets = result.sets.map(set => ({...set, params: remapValues(set.params, oldName, newName)})).filter(set => set.params?.length);
    }
    for (const uses of Object.values(result.maps ?? {})) {
      for (const [slot, value] of Object.entries(uses)) {
        const next = remapValues(value, oldName, newName);
        if (next === null) delete uses[slot];
        else uses[slot] = next;
      }
    }
  }
  return result;
}

export function serialize(data, original) {
  if (original && [Object.keys(data.params), data.paramOrder ?? []].every(names =>
    names.every((name, index) => !index || serviceOrder(names[index - 1]) <= serviceOrder(name)))) return original;
  const names = order(data);
  const ordered = {...data, params: Object.fromEntries(names.map(name => [name, data.params[name]]))};
  if (data.paramOrder) ordered.paramOrder = names;
  return '<templatedata>\n' + JSON.stringify(ordered, null, '\t').replaceAll('<', '\\u003c') + '\n</templatedata>';
}

export function withoutPatrolPosition(data) {
  let result = Object.hasOwn(data.params, '1') || data.paramOrder?.includes('1')
    ? updateParameter(data, '1', null)
    : data;
  for (const [name, param] of Object.entries(result.params)) {
    if (!param.aliases?.some(alias => String(alias) === '1')) continue;
    if (result === data) result = structuredClone(data);
    result.params[name].aliases = param.aliases.filter(alias => String(alias) !== '1');
  }
  return result;
}

export function wikidataBlock({edit, property}) {
  return edit.blockBefore + property.id + edit.blockAfter;
}

export function newWikidataField(anchor, number, name, heading) {
  const keys = ['метка', 'текст', 'викиданные'].map(key => key + number);
  const column = Math.max(anchor.column, ...keys.map(key => key.length + 1));
  const line = key => anchor.linePrefix + '|' + anchor.indent + key.padEnd(column) + '= ';
  const blockBefore = [line(keys[0]) + heading, line(keys[1]) + '{{{' + name + '|}}}', line(keys[2])].join(anchor.newline);
  return {at: anchor.at, prefix: anchor.newline.repeat(2) + blockBefore, suffix: '', blockBefore, blockAfter: ''};
}

export function planNewFields(anchor, rows, fields) {
  const entries = [];
  const replacements = [];
  const numbers = new Map();
  let previous = 0;
  const add = (field, number, row) => {
    const edit = newWikidataField(anchor, number, field.name, field.heading);
    if (row) {
      edit.at = row.before;
      edit.prefix = (row.inline ? anchor.newline : '') + edit.blockBefore;
      edit.suffix = anchor.newline.repeat(2);
    }
    entries.push({...field, number, edit});
  };
  const remaining = new Set(fields);
  for (const row of rows) {
    for (const field of remaining) {
      if (field.before !== row.number) continue;
      add(field, ++previous, row);
      remaining.delete(field);
    }
    const number = Math.max(row.number, previous + 1);
    if (number !== row.number) {
      numbers.set(row.number, number);
      const value = String(number);
      const length = String(row.number).length;
      for (const [at, spaces] of row.keys) {
        const trim = Math.min(value.length - length, Math.max(0, spaces - 1));
        replacements.push([at, value, at + length + trim]);
      }
    }
    previous = number;
  }
  previous = Math.max(previous, anchor.nextNumber - 1);
  for (const field of remaining) add(field, ++previous);
  return {entries, numbers, replacements};
}

export function applyWikidataSelections(source, selections, replacements = []) {
  if (!selections.size && !replacements.length) return source;
  // Offsets from Python count Unicode code points.
  const characters = Array.from(source);
  const chunks = [];
  let cursor = 0;
  const inserts = [...selections.values()].flatMap(({edit, property}) =>
    [...(edit.padding ?? []), [edit.at, edit.prefix + property.id + edit.suffix]]);
  inserts.push(...replacements);
  inserts.sort(([a], [b]) => a - b);
  for (const [at, value, end = at] of inserts) {
    chunks.push(characters.slice(cursor, at).join(''), value);
    cursor = end;
  }
  chunks.push(characters.slice(cursor).join(''));
  return chunks.join('');
}

export function compareParameterNames(inputs, data) {
  const keys = Object.keys(data.params);
  const aliases = keys.flatMap(name => (resolved(data, name).aliases ?? []).map(String));
  const names = new Set([...keys, ...aliases]);
  const code = new Set(inputs);
  const missing = inputs.filter(name => !names.has(name));
  const extra = [...names].filter(name => !code.has(name));
  const repeats = keys.length + aliases.length - names.size;
  return {entries: keys.length, aliases: aliases.length, missing, extra, repeats,
    matches: !missing.length && !extra.length && !repeats};
}

// A diagnostic carries the affected names separately from its localized text.
export function tdCorrection(data, row, reason, names = []) {
  const key = row.tdName ?? row.name;
  const [alias] = names;
  const aliases = (resolved(data, key).aliases ?? []).map(String);
  const patch = (next, newKey = key) => {
    const param = {...data.params[key], aliases: next};
    if (!next.length && !param.inherits) delete param.aliases;
    return updateParameter(data, key, newKey, param);
  };
  const without = aliases.filter(value => value !== alias);
  switch (reason) {
    case 'unknown-name':
      return updateParameter(data, key, null);
    case 'missing-param': {
      const taken = new Set(order(data).flatMap(name => [name, ...(resolved(data, name).aliases ?? []).map(String)]));
      const free = row.aliases.filter(alias => !taken.has(alias));
      return updateParameter(data, null, key, free.length ? {aliases: free} : {});
    }
    case 'unknown-alias':
      return patch(without);
    case 'duplicate':
      return patch(alias !== key && !Object.hasOwn(data.params, alias) && aliases.length - without.length > 1
        ? [...new Set(aliases)] : without);
    case 'independent':
      return updateParameter(patch(without), null, alias, {});
    case 'missing-aliases':
      return patch([...aliases, ...names]);
    case 'reversed-order':
    case 'primary': {
      const owner = row.codeOwner;
      if (!owner || Object.hasOwn(data.params, owner)) return null;
      return patch([key, ...aliases.filter(name => name !== owner)], owner);
    }
    default:
      return null;
  }
}

export function codeCorrection(card, row, reason, names = []) {
  const code = card.rows.find(item => item.name === row.name);
  if (!code?.editableChain || card.uncertain) return null;
  const chain = [code.name, ...code.aliases];
  if (reason === 'nested-condition') return chain;
  if (reason === 'reversed-order' && chain.includes(row.tdName)) {
    return [row.tdName, ...chain.filter(name => name !== row.tdName)];
  }
  // Keep both spellings when a code alias and a TD alias differ by spaces.
  const alias = reason === 'unknown-alias' ? names[0] : reason === 'missing-aliases'
    ? row.aliases.find(value => !card.inputs.includes(value) && names.some(name =>
      name.replaceAll('_', ' ') === value.replaceAll('_', ' '))) : null;
  if (!alias || alias.trim() !== alias || /[|{}<>\[\]\x00-\x1f]/.test(alias) || card.inputs.includes(alias)) return null;
  return [...chain, alias];
}

export function tableRows(card, data, baseline) {
  if (!data) return card.rows.map(row => ({...row, issues: []}));
  const main = new Map(card.rows.filter(row => row.name !== null).map(row => [row.name, row]));
  const aliasOwners = new Map();
  const tdNames = order(data);
  const tdAliases = new Map();
  const known = new Set(card.inputs);
  const comparable = name => name.normalize('NFC').toLocaleLowerCase('ru').replaceAll('ё', 'е');
  const spellings = new Map();
  for (const name of known) {
    const key = comparable(name);
    spellings.set(key, [...(spellings.get(key) ?? []), name]);
  }
  const unknown = (name, message, reason) => {
    const variants = spellings.get(comparable(name));
    return [card.uncertain ? 'gray' : 'red', variants ? `${message}. В коде: ${variants.join(', ')}` : message, reason, null, [name]];
  };
  for (const row of card.rows) {
    for (const alias of row.aliases) {
      aliasOwners.set(alias, aliasOwners.has(alias) && aliasOwners.get(alias) !== row.name ? null : row.name);
    }
  }
  for (const name of tdNames) {
    for (const value of resolved(data, name).aliases ?? []) {
      const alias = String(value);
      tdAliases.set(alias, [...(tdAliases.get(alias) ?? []), name]);
    }
  }
  const reversed = new Map();
  for (const [name] of main) {
    if (Object.hasOwn(data.params, name)) continue;
    const owners = [...new Set(tdAliases.get(name) ?? [])].filter(alias => !main.has(alias) && aliasOwners.get(alias) === name);
    if (owners.length === 1) reversed.set(name, owners[0]);
  }

  const records = new Map(tdNames.map(name => {
    const definition = resolved(data, name);
    const aliases = (definition.aliases ?? []).map(String);
    const owner = aliasOwners.get(name);
    const code = main.get(name) ?? main.get(owner);
    const merged = reversed.get(owner) === name;
    const rowName = merged ? owner : name;
    const separateAliasOf = !main.has(name) && owner && Object.hasOwn(data.params, owner) ? owner : null;
    const issue = [];
    if (!known.has(name)) issue.push(unknown(name, 'Имя не найдено в коде', 'unknown-name'));
    else if (merged) issue.push(['orange', `В коде первым стоит «${owner}», в TemplateData — «${name}».`, 'reversed-order']);
    else if (!separateAliasOf && !main.has(name) && owner) issue.push(['orange', `В коде основной параметр — ${owner}`, 'primary']);
    for (const alias of new Set(aliases)) {
      if (!known.has(alias)) issue.push(unknown(alias, `Алиас «${alias}» не найден в коде`, 'unknown-alias'));
      else if (alias === name || (tdAliases.get(alias)?.length ?? 0) > 1 || Object.hasOwn(data.params, alias) || aliases.filter(item => item === alias).length > 1) {
        issue.push(['orange', `Повтор имени «${alias}» в TemplateData`, 'duplicate', null, [alias]]);
      } else if (code?.conditionPeers?.includes(alias)) {
        continue;
      } else if (!(merged && alias === owner) && (main.has(alias) || !code?.aliases.includes(alias))) {
        issue.push(main.has(alias) ? ['orange', `В коде «${alias}» — самостоятельный параметр. В TemplateData он указан как алиас «${name}».`,
          'independent', code?.conditionOnly || main.get(alias).conditionOnly ? null : '{{{' + name + '|{{{' + alias + '|}}}}}}', [alias]]
          : ['orange', `«${alias}» относится к другой цепочке`, 'other-chain', null, [alias]]);
      }
    }
    const absent = (code?.aliases ?? []).filter(alias => !aliases.includes(alias) && !tdAliases.has(alias) && !Object.hasOwn(data.params, alias));
    if (absent.length) issue.push(['blue', `Алиасы из кода: ${absent.join(', ')}`, 'missing-aliases', null, absent]);
    if (!issue.length && !card.uncertain && code?.conditionOnly && code.editableChain &&
        code.name === name && definition.type === 'boolean' && code.aliases.length) {
      issue.push(['note', 'Пустое значение основного параметра мешает проверить вложенный алиас.', 'nested-condition']);
    }
    const original = Object.hasOwn(baseline.params, name) ? resolved(baseline, name) : null;
    const codeAliases = main.get(rowName)?.aliases ?? aliases.filter(alias => code?.aliases.includes(alias));
    return [name, {...code, name: rowName, tdName: name, aliases: merged ? [name, ...aliases.filter(alias => alias !== owner)] : aliases,
      codeAliases: [...new Set([...codeAliases, ...aliases.filter(alias => code?.conditionPeers?.includes(alias))])],
      codeOwner: owner, definition, issues: issue, separateAliasOf,
      fields: code?.fields ?? [], properties: code?.properties ?? [], wikidataTarget: main.get(rowName)?.wikidataTarget,
      changed: !original || JSON.stringify(definition) !== JSON.stringify(original)}];
  }));
  const rows = card.rows.filter(row => {
    const owners = tdAliases.get(row.name);
    return records.has(row.name) || owners?.length !== 1 || !row.conditionPeers?.includes(owners[0]);
  }).map(row => {
    if (row.name === null) return {...row, issues: []};
    return records.get(row.name) ?? records.get(reversed.get(row.name)) ?? {...row, missing: true, changed: Object.hasOwn(baseline.params, row.name),
      issues: tdAliases.has(row.name) ? [] : [['blue', 'Параметр есть в коде карточки, но отсутствует в TemplateData.', 'missing-param']]};
  });
  return [...rows, ...tdNames.map(name => records.get(name)).filter(row => !main.has(row.name))]
    .sort((a, b) => serviceOrder(a.name) - serviceOrder(b.name));
}
