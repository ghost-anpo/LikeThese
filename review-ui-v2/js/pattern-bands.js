import { button, node, run } from './dom.js';

const boundary = (percent) => Math.fround(percent / 100);

// Scores and cutoffs are float32. Never round a near miss up to the cutoff.
export function matchPercent(score) {
  let tenths = Math.floor(score * 1000);
  if (score >= Math.fround((tenths + 1) / 1000)) tenths++;
  return tenths / 10 + '%';
}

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

export function createBandReview({ loadCards, makeCard, syncCardPrivacy, current, markBatch }) {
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
  const summary = node('span', 'work-muted');
  const jump = button('跳到分界线', () => {
    divider.style.scrollMarginTop = (root.parentElement.querySelector('.pattern-match-bar').offsetHeight + 12) + 'px';
    divider.scrollIntoView({ block: 'start' });
  });
  jump.hidden = true;
  const controls = node('div', 'pattern-band-controls');
  controls.append(field, jump, summary);
  root.append(controls, list);
  let scores = [];
  let excluded = new Set();
  let floor = 40;
  let threshold;
  let groups = [];
  let renderVersion = 0;
  let needsRender = true;

  function placeDivider() {
    divider.remove();
    jump.hidden = true;
    summary.textContent = '';
    if (threshold === undefined || !groups.some(({ shown }) => shown.length)) return;
    const cutoff = Math.round(threshold * 100);
    if (floor > cutoff) {
      summary.textContent = '分数下限高于相册阈值，调低下限可查看分界线。';
      return;
    }
    jump.hidden = false;
    divider.textContent = cutoff + '% 以上归入这个相册';
    const minimum = Math.fround(threshold);
    let above = 0;
    let total = 0;
    for (const { entries } of groups) {
      total += entries.length;
      if (entries.at(-1)[1] >= minimum) above += entries.length;
      else if (entries[0][1] >= minimum) above += entries.findIndex(([, score]) => score < minimum);
    }
    summary.textContent = '当前范围内未标注 · 已达阈值 ' + above.toLocaleString() + ' 张 · 阈值以下 ' +
      (total - above).toLocaleString() + ' 张';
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
    syncCardPrivacy(fragment);
    group.grid.replaceChildren(fragment);
  }

  function sectionFor(band, version) {
    const section = node('section', 'pattern-band');
    section.dataset.low = band.low;
    const bar = node('header', 'pattern-band-heading');
    const range = band.low === band.high ? band.high + '%' : band.low + '–' + band.high + '%';
    const title = node('h3', '', range + ' · ' + band.entries.length.toLocaleString() + ' 张');
    const grid = node('div', 'pattern-grid');
    const group = { section, grid, entries: band.entries, shown: [], cards: new Map(), sample: evenSamples(band.entries) };
    bar.append(title);
    if (band.entries.length > 6) {
      let expanded = false;
      let remaining = band.entries.filter((entry) => !group.sample.includes(entry));
      const another = button('换一批', () => run(async () => {
        another.disabled = toggle.disabled = true;
        try {
          const pool = remaining.length ? remaining : band.entries;
          const entries = evenSamples(pool);
          const missing = entries.map(([sha]) => sha).filter((sha) => !group.cards.has(sha));
          const cards = missing.length ? await loadCards(missing) : new Map();
          if (version !== renderVersion || !current()) return;
          remaining = pool.filter((entry) => !entries.includes(entry));
          another.textContent = remaining.length ? '换一批' : '回到首批';
          group.sample = entries;
          showCards(group, entries, cards);
          placeDivider();
        } finally {
          another.disabled = toggle.disabled = false;
        }
      }));
      const toggle = button('查看全部', () => run(async () => {
        another.disabled = toggle.disabled = true;
        try {
          const entries = expanded ? group.sample : band.entries;
          let cards = new Map();
          if (!expanded) {
            const missing = entries.map(([sha]) => sha).filter((sha) => !group.cards.has(sha));
            cards = await loadCards(missing);
          }
          if (version !== renderVersion || !current()) return;
          expanded = !expanded;
          another.hidden = expanded;
          showCards(group, entries, cards);
          toggle.textContent = expanded ? '收起' : '查看全部';
          toggle.setAttribute('aria-expanded', String(expanded));
          placeDivider();
        } finally {
          another.disabled = toggle.disabled = false;
        }
      }));
      toggle.setAttribute('aria-expanded', 'false');
      bar.append(another, toggle);
    }
    if (markBatch) {
      for (const [label, text] of [['positive', '本批为正例'], ['negative', '本批为负例']]) {
        bar.append(button(text, () => run(() => markBatch(label, group.shown.map(([sha]) => sha)))));
      }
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
    jumpToThreshold() {
      if (!jump.hidden) jump.click();
      else root.scrollIntoView({ block: 'center' });
    },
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
