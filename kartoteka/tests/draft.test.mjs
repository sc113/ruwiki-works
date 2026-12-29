import assert from 'node:assert/strict';
import test from 'node:test';
import {applyWikidataSelections, codeCorrection, compareParameterNames, newWikidataField, planNewFields, serialize, tableRows, tdCorrection, updateParameter, wikidataBlock, withoutPatrolPosition, writeText} from '../static/draft.mjs';

test('parallel condition aliases stay in the code and share one TD row', () => {
  const inputs = ['дистанционное', 'is_ranged'];
  const card = {inputs, rows: inputs.map((name, i) => ({
    name, conditionOnly: true, conditionPeers: [inputs[1 - i]], aliases: [], fields: [], properties: [],
  }))};
  const data = {params: {дистанционное: {type: 'boolean', aliases: ['is_ranged']}}};
  const rows = tableRows(card, data, data);
  assert.equal(rows.length, 1);
  assert.deepEqual(rows[0].issues, []);
  assert.deepEqual(rows[0].codeAliases, ['is_ranged']);
  const separate = {params: {дистанционное: {}, is_ranged: {}}};
  assert.equal(tableRows(card, separate, data).length, 2);
});

test('TD and source fixes keep distinct spellings and the original draft intact', () => {
  const card = {inputs: ['полёт', 'first flight'], rows: [
    {name: 'полёт', aliases: ['first flight'], editableChain: true, fields: [], properties: []},
  ]};
  const data = {params: {полёт: {aliases: ['first_flight'], type: 'string'}}};
  const [row] = tableRows(card, data, data);
  let next = data;
  for (const [, , reason, , names] of row.issues) {
    assert.deepEqual(codeCorrection(card, row, reason, names), ['полёт', 'first flight', 'first_flight']);
    next = tdCorrection(next, row, reason, names);
  }
  assert.deepEqual(next.params.полёт, {type: 'string', aliases: ['first flight']});
  assert.deepEqual(data.params.полёт.aliases, ['first_flight']);
  assert.deepEqual(tableRows(card, next, data)[0].issues, []);
});

test('wrong order can be corrected on either side without losing metadata', () => {
  const card = {inputs: ['A', 'B'], rows: [{name: 'A', aliases: ['B'], editableChain: true}]};
  const data = {params: {B: {aliases: ['A'], label: 'Label'}}, paramOrder: ['B']};
  const [row] = tableRows(card, data, data);
  assert.deepEqual(codeCorrection(card, row, 'reversed-order'), ['B', 'A']);
  const next = tdCorrection(data, row, 'reversed-order');
  assert.deepEqual(next, {params: {A: {aliases: ['B'], label: 'Label'}}, paramOrder: ['A']});
});

test('only simple boolean conditions offer separate checks', () => {
  const flag = {name: 'флаг', aliases: ['flag'], conditionOnly: true, editableChain: true, fields: [], properties: []};
  const card = {inputs: ['флаг', 'flag'], rows: [flag]};
  const data = {params: {флаг: {type: 'boolean', aliases: ['flag']}}};
  const [row] = tableRows(card, data, data);
  assert.equal(row.issues[0][2], 'nested-condition');
  assert.deepEqual(codeCorrection(card, row, 'nested-condition'), ['флаг', 'flag']);
  flag.editableChain = false;
  assert.deepEqual(tableRows(card, data, data)[0].issues, []);
});

test('adding a missing TD record leaves aliases already claimed elsewhere alone', () => {
  const data = {params: {x: {aliases: ['taken']}}};
  const result = tdCorrection(data, {name: 'y', aliases: ['free', 'taken']}, 'missing-param');
  assert.deepEqual(result.params, {x: {aliases: ['taken']}, y: {aliases: ['free']}});
});

test('splitting a TD alias keeps the original parameter description', () => {
  const data = {params: {x: {description: 'Текст', aliases: ['other', 'y']}}};
  const result = tdCorrection(data, {name: 'x'}, 'independent', ['y']);
  assert.deepEqual(result.params, {x: {description: 'Текст', aliases: ['other']}, y: {}});
});

test('compares code names against TemplateData entries and aliases, including equal totals with different names', () => {
  const inputs = ['имя', 'Название', '1'];
  const data = {params: {имя: {aliases: ['Название', 1]}}};
  assert.deepEqual(compareParameterNames(inputs, data), {
    entries: 1, aliases: 2, missing: [], extra: [], repeats: 0, matches: true,
  });
  data.params.имя.aliases[0] = 'название';
  assert.deepEqual(compareParameterNames(inputs, data), {
    entries: 1, aliases: 2, missing: ['Название'], extra: ['название'], repeats: 0, matches: false,
  });
  data.params.имя.aliases = ['Название', 1, 'Название'];
  assert.deepEqual(compareParameterNames(inputs, data), {
    entries: 1, aliases: 3, missing: [], extra: [], repeats: 1, matches: false,
  });
});

test('removes only the patrol position from the TemplateData draft', () => {
  const source = {
    params: {'1': {description: 'Описание'}, '2': {inherits: '1', aliases: ['1', 'запасной']}},
    paramOrder: ['1', '2'],
    sets: [{label: 'Поля', params: ['1', '2']}],
    maps: {example: {slot: ['2', '1']}},
  };
  const clean = withoutPatrolPosition(source);
  assert.deepEqual(clean, {
    params: {'2': {description: 'Описание', aliases: ['запасной']}},
    paramOrder: ['2'],
    sets: [{label: 'Поля', params: ['2']}],
    maps: {example: {slot: ['2']}},
  });
  assert.deepEqual(source.paramOrder, ['1', '2']);
  assert.equal(withoutPatrolPosition(clean), clean);
});

test('exports one field or the entire source with all selected properties', () => {
  const first = '|метка1 = Имя\n|текст1 = {{{имя|}}}';
  const second = '|текст2 = {{{дата|}}}\n|викиданные2 = ';
  const prefix = '📝 {{Карточка\n';
  const source = prefix + first + '\n\n' + second + '\n}}<noinclude>Документация</noinclude>';
  const selection = new Map([
    [2, {edit: {at: Array.from(prefix + first + '\n\n' + second).length, prefix: '', suffix: ''},
      property: {id: 'P571'}}],
    [1, {edit: {at: Array.from(prefix + first).length, prefix: '\n|викиданные1 = ', suffix: '',
      blockBefore: first + '\n|викиданные1 = ', blockAfter: ''}, property: {id: 'P1476'}}],
  ]);
  assert.equal(wikidataBlock(selection.get(1)), first + '\n|викиданные1 = P1476');
  assert.equal(applyWikidataSelections(source, selection),
    prefix + first + '\n|викиданные1 = P1476\n\n' + second + 'P571\n}}<noinclude>Документация</noinclude>');
  assert.equal(applyWikidataSelections(source, new Map()), source);
});

test('rename updates parameter references and preserves translated text and formatting', () => {
  const data = {
    params: {from: {}, x: {description: {ru: 'Было', en: 'Keep'}}, y: {inherits: 'x'}},
    format: 'block', paramOrder: ['from', 'x', 'y'],
    sets: [{label: 'Set', params: ['x', 'y']}], maps: {consumer: {record: [['x', 'y'], 'x']}},
  };
  const param = structuredClone(data.params.x);
  writeText(param, 'description', 'Стало </templatedata>', 'Было');
  const edited = updateParameter(data, 'x', 'z', param);
  assert.equal(edited.params.y.inherits, 'z');
  assert.deepEqual(edited.paramOrder, ['z', 'y', 'from']);
  assert.deepEqual(Object.keys(edited.params), edited.paramOrder);
  assert.deepEqual(edited.sets[0].params, ['z', 'y']);
  assert.deepEqual(edited.maps.consumer.record, [['z', 'y'], 'z']);
  assert.equal(edited.params.z.description.en, 'Keep');
  assert.equal(edited.format, 'block');
  assert.equal(serialize(edited).match(/<\/templatedata>/g).length, 1);
  assert.equal(data.params.y.inherits, 'x');
});

test('stages a new field with aligned assignments before the card footer', () => {
  const existing = '{{Карточка\r\n  | текст9 = {{{имя|}}}';
  const footer = '\r\n  | внизу = Подвал\r\n}}';
  const anchor = {at: existing.length, newline: '\r\n', linePrefix: '  ', indent: ' ', column: 8};
  const entry = {edit: newWikidataField(anchor, 10, 'жанр', 'Жанр'), property: {id: 'P136'}};
  const block = wikidataBlock(entry);
  assert.equal(block, [
    '  | метка10      = Жанр',
    '  | текст10      = {{{жанр|}}}',
    '  | викиданные10 = P136',
  ].join('\r\n'));
  assert.equal(applyWikidataSelections(existing + footer, new Map([[10, entry]])), existing + '\r\n\r\n' + block + footer);
});

test('inserts fields at the chosen row and shifts only colliding numbers', () => {
  const source = '{{Карточка\n|текст8 = 8\n|метка9  = Девять\n|текст9  = Значение\n|заголовок10 = Секция\n|текст12 = 12\n|внизу3 = Подвал\n}}';
  const index = key => source.indexOf(key);
  const digit = (key, n) => index(key) + key.length - String(n).length;
  const anchor = {at: index('\n|внизу3'), nextNumber: 13, newline: '\n', linePrefix: '', indent: '', column: 13};
  const rows = [
    {number: 8, before: index('|текст8'), keys: [[digit('|текст8', 8), 1]]},
    {number: 9, before: index('|метка9'), keys: [[digit('|метка9', 9), 2], [digit('|текст9', 9), 2]]},
    {number: 10, before: index('|заголовок10'), keys: [[digit('|заголовок10', 10), 1]]},
    {number: 12, before: index('|текст12'), keys: [[digit('|текст12', 12), 1]]},
  ];
  const field = {name: 'новое', heading: 'Новое', property: {id: 'P31'}, before: 9};
  const plan = planNewFields(anchor, rows, [field]);
  assert.equal(plan.entries[0].number, 9);
  assert.deepEqual([...plan.numbers], [[9, 10], [10, 11]]);
  const output = applyWikidataSelections(source, new Map([['P31', plan.entries[0]]]), plan.replacements);
  assert.match(output, /\|викиданные9 += P31\n\n\|метка10 = Девять\n\|текст10 = Значение\n\|заголовок11 = Секция\n\|текст12 = 12\n\|внизу3 = Подвал/);
});

test('reports distinct fields documented as aliases and identifies edits', () => {
  const card = {inputs: ['масса', 'вес'], rows: ['масса', 'вес'].map(name => ({name, aliases: [], fields: [], properties: []}))};
  const data = {params: {вес: {aliases: ['масса']}, нет: {}}};
  const rows = tableRows(card, data, data);
  assert.deepEqual(rows.map(row => row.name), ['масса', 'вес', 'нет']);
  assert.deepEqual(rows[0].issues, []);
  assert.equal(rows[1].issues[0][0], 'orange');
  assert.equal(rows[2].issues[0][0], 'red');
  const edited = updateParameter(data, 'вес', 'вес', {description: 'Описание'});
  const checked = tableRows(card, edited, data).find(row => row.name === 'вес');
  assert.equal(checked.changed, true);
  assert.deepEqual(checked.issues, []);
});

test('keeps code aliases and row order when loading documentation', () => {
  const card = {inputs: ['Имя', 'Название', 'Масса'], rows: [
    {name: 'Имя', aliases: ['Название'], fields: [], properties: []},
    {name: 'Масса', aliases: [], fields: [], properties: [{id: 'P2067'}]},
  ]};
  const data = {params: {Масса: {type: 'number'}, Имя: {description: 'Имя на русском'}}, paramOrder: ['Масса', 'Имя']};
  const rows = tableRows(card, data, data);
  assert.deepEqual(rows.map(row => row.name), ['Имя', 'Масса']);
  assert.deepEqual(rows[0].codeAliases, ['Название']);
  assert.deepEqual(rows[0].aliases, []);
  assert.deepEqual(rows[1].properties, [{id: 'P2067'}]);
});

test('flags separate TemplateData entries for code aliases without reporting a discrepancy', () => {
  const card = {inputs: ['язык', 'язык интерфейса', 'языки интерфейса'], rows: [
    {name: 'язык', aliases: ['язык интерфейса', 'языки интерфейса'], fields: [], properties: []},
  ]};
  const data = {params: {язык: {}, 'языки интерфейса': {aliases: ['язык интерфейса'], deprecated: true}}};
  const [main, separate] = tableRows(card, data, data);
  assert.deepEqual(main.issues, []);
  assert.deepEqual(separate.issues, []);
  assert.equal(separate.separateAliasOf, 'язык');
  assert.deepEqual(separate.codeAliases, ['язык интерфейса']);
});

test('leaves service fields at the end even before editing TemplateData', () => {
  const input = {params: {nocoord: {}, from: {}, имя: {}, nocat: {}, фамилия: {}}, paramOrder: ['from', 'фамилия', 'nocat', 'имя']};
  const data = JSON.parse(serialize(input, '<templatedata>' + JSON.stringify(input) + '</templatedata>').split('\n').slice(1, -1).join('\n'));
  const tail = ['from', 'nocat', 'nocoord'];
  assert.deepEqual(Object.keys(data.params), ['фамилия', 'имя', ...tail]);
  assert.deepEqual(data.paramOrder, ['фамилия', 'имя', ...tail]);
  const inputs = Object.keys(input.params);
  const rows = inputs.map(name => ({name, aliases: [], fields: [], properties: []}));
  assert.deepEqual(tableRows({inputs, rows}, input, input).map(row => row.name), ['имя', 'фамилия', ...tail]);
});

test('matches inverse code and TemplateData names as one documented alias group', () => {
  const card = {inputs: ['Место смерти', 'место смерти'], rows: [{
    name: 'Место смерти', aliases: ['место смерти'], fields: [{slot: 'текст9', heading: 'Место смерти'}], properties: [{id: 'P20'}],
  }]};
  const data = {params: {'место смерти': {aliases: ['Место смерти'], description: 'Город'}}};
  const rows = tableRows(card, data, data);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].name, 'Место смерти');
  assert.equal(rows[0].tdName, 'место смерти');
  assert.equal(rows[0].definition.description, 'Город');
  assert.deepEqual(rows[0].aliases, ['место смерти']);
  assert.deepEqual(rows[0].issues, [['orange', 'В коде первым стоит «Место смерти», в TemplateData — «место смерти».', 'reversed-order']]);
  assert.deepEqual(rows[0].properties, [{id: 'P20'}]);
  assert.equal(tableRows(card, {params: {'место смерти': {}}}, data).length, 2);
});

test('reports an independent field listed as a TD alias once, on its owner', () => {
  const inputs = ['Другое название', 'Псевдоним'];
  const card = {inputs, rows: inputs.map(name => ({name, aliases: [], fields: [], properties: []}))};
  const data = {params: {'Другое название': {aliases: ['Псевдоним']}}};
  const [owner, field] = tableRows(card, data, data);
  assert.deepEqual(owner.issues.map(issue => issue[2]), ['independent']);
  assert.equal(owner.issues[0][3], '{{{Другое название|{{{Псевдоним|}}}}}}');
  assert.deepEqual(field.issues, []);
  assert.equal(field.missing, true);
  const removed = {params: {'Другое название': {}}};
  assert.equal(tableRows(card, removed, data)[1].issues[0][2], 'missing-param');
  const fixed = {params: {'Другое название': {}, Псевдоним: {}}};
  assert.deepEqual(tableRows(card, fixed, data).flatMap(row => row.issues), []);
});
