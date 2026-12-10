const assert = require('node:assert/strict');
const test = require('node:test');

const bandsModule = import('../review-ui-v2/js/pattern-bands.js');
const entry = (sha, percent) => [sha, Math.fround(percent / 100)];

test('bands keep exact boundaries in one band and include the score floor', async () => {
  const { scoreBands } = await bandsModule;
  const scores = [entry('maximum', 100), entry('ninety', 90), entry('just-under-ninety', 89.99),
    entry('eighty-five', 85), entry('just-under-eighty-five', 84.99), entry('floor', 43), entry('below', 42.99)];
  const groups = scoreBands(scores, 43, new Set());
  assert.deepEqual(groups.find(({ low }) => low === 95).entries.map(([sha]) => sha), ['maximum']);
  assert.deepEqual(groups.find(({ low }) => low === 90).entries.map(([sha]) => sha), ['ninety']);
  assert.deepEqual(groups.find(({ low }) => low === 85).entries.map(([sha]) => sha),
    ['just-under-ninety', 'eighty-five']);
  assert.deepEqual(groups.find(({ low }) => low === 80).entries.map(([sha]) => sha), ['just-under-eighty-five']);
  assert.deepEqual(groups.at(-1).entries.map(([sha]) => sha), ['floor']);
  assert.equal(new Set(groups.flatMap(({ entries }) => entries.map(([sha]) => sha))).size, scores.length - 1);
});

test('positive and negative examples do not appear in any band', async () => {
  const { scoreBands } = await bandsModule;
  const results = [entry('positive', 100), entry('negative', 80), entry('unmarked', 65), entry('below', 39)];
  const groups = scoreBands(results, 40, new Set(['positive', 'negative']));
  assert.deepEqual(groups.flatMap(({ entries }) => entries), [results[2]]);
});

test('six samples have stable, evenly spaced ranks and retain both endpoints', async () => {
  const { evenSamples } = await bandsModule;
  const entries = Array.from({ length: 21 }, (_, index) => entry(String(index), 89 - index / 10));
  const first = evenSamples(entries);
  assert.deepEqual(first.map(([sha]) => sha), ['0', '4', '8', '12', '16', '20']);
  assert.deepEqual(evenSamples(entries), first);
  assert.deepEqual(evenSamples(entries.slice(0, 5)), entries.slice(0, 5));
  assert.deepEqual(evenSamples([]), []);
});
