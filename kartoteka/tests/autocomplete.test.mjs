import assert from 'node:assert/strict';
import test from 'node:test';
import {exactTitle, matchingTitles} from '../static/autocomplete.mjs';

test('ranks exact and prefix matches above a match inside the title', () => {
  const titles = ['Драгоценный камень', 'Камень в культуре', 'Камень'];
  assert.deepEqual(matchingTitles(titles, 'камень'), ['Камень', 'Камень в культуре', 'Драгоценный камень']);
  assert.deepEqual(matchingTitles(titles, 'камень', 2), ['Камень', 'Камень в культуре']);
});

test('accepts namespace prefixes, underscores and ё/е while returning canonical title spelling', () => {
  const titles = ['Самолёт', 'Самолёт_исторический'];
  assert.deepEqual(matchingTitles(titles, 'Шаблон:самолет_ис'), ['Самолёт_исторический']);
  assert.deepEqual(matchingTitles(titles, 'Template:'), []);
  assert.deepEqual(matchingTitles(titles, 'несуществующая карточка'), []);
});

test('only a complete title can trigger automatic loading', () => {
  const titles = ['Персона', 'Персона мира культуры', 'Самолёт', 'Все', 'Всё'];
  assert.equal(exactTitle(titles, 'персон'), undefined);
  assert.equal(exactTitle(titles, 'Шаблон:персона'), 'Персона');
  assert.equal(exactTitle(titles, 'самолет'), 'Самолёт');
  assert.equal(exactTitle(titles, 'всё'), 'Всё');
});
