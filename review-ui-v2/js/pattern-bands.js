import { button, node, run } from './dom.js';

const boundary = (percent) => Math.fround(percent / 100);

export function scoreBands(scores, floor, excluded) {
  const bands = [];
  for (let high = 100; high > floor || !bands.length; high -= 5) {
    bands.push({ high, low: Math.max(high - 5, floor), entries: [] });
  }
  let index = 0;
  for (const entry of scores) {
    const [sha, score] = entry;
    if (score < boundary(floor)) break;
    if (excluded.has(sha)) continue;
    while (index + 1 < bands.length && score < boundary(bands[index].low)) index++;
    bands[index].entries.push(entry);
  }
  return bands;
}

export function evenSamples(entries) {
  if (entries.length <= 6) return entries.slice();
  return Array.from({ length: 6 }, (_, index) => entries[Math.round(index * (entries.length - 1) / 5)]);
}

export function createBandReview({ loadCards, makeCard, current }) {
  const root = node('section', 'pattern-band-review');
  root.hidden = true;
  const limit = node('input');
  limit.type = 'number';
  limit.min = '0';
  limit.max = '100';
  limit.step = '1';
  limit.value = '40';
  const field = node('label', 'pattern-band-floor');
  field.append('分数下限 ', limit, '%');
  const list = node('div', 'pattern-bands');
  const divider = node('div', 'pattern-band-divider');
  root.append(field, list);
  let scores = [];
  let excluded = new Set();
  let floor = 40;
  let threshold;
  let groups = [];
  let renderVersion = 0;
  let needsRender = true;

  function placeDivider() {
    divider.remove();
    if (threshold === undefined || !groups.some(({ shown }) => shown.length)) return;
    divider.textContent = Math.round(threshold * 100) + '% 以上归入这个模板';
    const minimum = Math.fround(threshold);
    for (const group of groups) {
      const below = group.shown.find(([, score]) => score < minimum);
      if (below) {
        group.grid.insertBefore(divider, group.cards.get(below[0]));
        return;
      }
    }
    list.append(divider);
  }

  function showCards(group, entries, cards) {
    const fragment = document.createDocumentFragment();
    group.shown = [];
    for (const entry of entries) {
      const [sha, score] = entry;
      if (!group.cards.has(sha) && cards.has(sha)) {
        group.cards.set(sha, makeCard({ ...cards.get(sha), score }));
      }
      const card = group.cards.get(sha);
      if (card) {
        fragment.append(card);
        group.shown.push(entry);
      }
    }
    group.grid.replaceChildren(fragment);
  }

  function sectionFor(band, version) {
    const section = node('section', 'pattern-band');
    section.dataset.low = band.low;
    const bar = node('header', 'pattern-band-heading');
    const range = band.low === band.high ? band.high + '%' : band.low + '–' + band.high + '%';
    const title = node('h3', '', range + ' · ' + band.entries.length.toLocaleString() + ' 张');
    const grid = node('div', 'pattern-grid');
    const group = { section, grid, shown: [], cards: new Map(), sample: evenSamples(band.entries) };
    bar.append(title);
    if (band.entries.length > 6) {
      let expanded = false;
      const toggle = button('查看全部', () => run(async () => {
        toggle.disabled = true;
        try {
          const entries = expanded ? group.sample : band.entries;
          let cards = new Map();
          if (!expanded) {
            const missing = entries.map(([sha]) => sha).filter((sha) => !group.cards.has(sha));
            cards = await loadCards(missing);
          }
          if (version !== renderVersion || !current()) return;
          expanded = !expanded;
          showCards(group, entries, cards);
          toggle.textContent = expanded ? '收起' : '查看全部';
          toggle.setAttribute('aria-expanded', String(expanded));
          placeDivider();
        } finally {
          toggle.disabled = false;
        }
      }));
      toggle.setAttribute('aria-expanded', 'false');
      bar.append(toggle);
    }
    section.append(bar, grid);
    return group;
  }

  async function render() {
    const version = ++renderVersion;
    const next = scoreBands(scores, floor, excluded).filter(({ entries }) => entries.length)
      .map((band) => sectionFor(band, version));
    const shas = next.flatMap(({ sample }) => sample.map(([sha]) => sha));
    const cards = await loadCards(shas);
    if (version !== renderVersion || !current()) return;
    for (const group of next) showCards(group, group.sample, cards);
    groups = next;
    list.replaceChildren(...(groups.length ? groups.map(({ section }) => section) :
      [node('p', 'work-muted', floor + '% 以上除了例图没有别的图，可以把分数下限调低。')]));
    needsRender = false;
    placeDivider();
  }

  limit.addEventListener('change', () => {
    if (!limit.checkValidity() || limit.value === '') {
      limit.value = String(floor);
      return;
    }
    floor = limit.valueAsNumber;
    run(render);
  });

  return {
    root,
    async show(visible) {
      root.hidden = !visible;
      if (visible && needsRender) await render();
      else if (visible) placeDivider();
    },
    async reset(next, omitted) {
      scores = next;
      excluded = omitted;
      needsRender = true;
      renderVersion++;
      if (!root.hidden) await render();
    },
    setThreshold(value) {
      threshold = value;
      if (!root.hidden) placeDivider();
    },
  };
}
