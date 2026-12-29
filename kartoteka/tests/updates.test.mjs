import test from 'node:test';
import assert from 'node:assert/strict';
import {autoIntervalLabel, ratingLabel, updateLabel} from '../static/updates.mjs';

test('Сбор статей, чтение свойств, общий запуск и кэш различаются', () => {
  assert.equal(ratingLabel({state: 'opened'}), '—');
  assert.equal(ratingLabel({state: 'opened', cached: true}), 'Из кэша');
  assert.equal(ratingLabel({state: 'shared'}), 'Общий запуск');
  assert.equal(ratingLabel({state: 'running'}), 'Сбор статей');
  assert.equal(ratingLabel({state: 'running', readAt: 123}), 'Чтение ВД');
  assert.equal(ratingLabel({state: 'failed', readAt: 123}), 'Ошибка');
});

test('Интервал автообновления показывается в днях и часах без нулевых частей', () => {
  assert.equal(autoIntervalLabel(156 * 3600), '6д 12ч');
  assert.equal(autoIntervalLabel(168 * 3600), '7д');
  assert.equal(autoIntervalLabel(12 * 3600), '12ч');
  assert.equal(autoIntervalLabel(null), 'При обращении');
});

test('Ручное обновление доступно после последней минуты ожидания', () => {
  assert.equal(updateLabel(86400), 'Доступно через 24ч00м');
  assert.equal(updateLabel(23 * 3600 + 42 * 60), 'Доступно через 23ч42м');
  assert.equal(updateLabel(59), 'Доступно через 0ч01м');
  assert.equal(updateLabel(0), 'Обновить');
  assert.equal(updateLabel(-1), 'Обновить');
});
