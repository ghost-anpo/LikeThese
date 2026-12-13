import { api, mediaURL, url } from './api.js';
import { button, fileName, node, protectedItem, run, toast } from './dom.js';
import { changes, prefs, route } from './state.js';

const LEVELS = [
  { label: '稳妥', limit: 0.01, note: '其余图片的分数最多变 1%' },
  { label: '适中', limit: 0.03, note: '其余图片的分数最多变 3%' },
  { label: '大胆', limit: 0.05, note: '其余图片的分数最多变 5%' },
];

let dialog;

export function closePrune() {
  if (dialog?.open) dialog.close();
  dialog = undefined;
}

changes.addEventListener('preferences', event => {
  if (event.detail === 'shield') closePrune();
});

function thumb(template, sha, samples) {
  const frame = node('span', 'prune-thumb');
  const item = samples.get(sha);
  if (!item) {
    frame.append(node('small', '', '已隐藏'));
    return frame;
  }
  const image = node('img');
  image.alt = '';
  image.loading = 'lazy';
  image.src = mediaURL('/api/patterns/' + template.id + '/samples/' + sha + '.jpg', { rating: route.rating });
  image.classList.toggle('sensitive-thumb', protectedItem(item));
  frame.append(image);
  return frame;
}

export function openPrune(template, onChanged) {
  closePrune();
  const panel = dialog = document.body.appendChild(node('dialog', 'maintenance-dialog prune-dialog'));
  panel.addEventListener('close', () => panel.remove(), { once: true });
  const context = { rating: route.rating, shield: prefs.shield };
  let level = LEVELS[1];
  let version = 0;
  const levels = node('div', 'prune-levels');
  levels.setAttribute('role', 'group');
  levels.setAttribute('aria-label', '精简幅度');
  const note = node('small', 'prune-note');
  const result = node('section', 'prune-result');
  const confirm = button('', () => run(apply), 'cap-btn primary');
  const footer = node('footer', 'work-actions prune-footer');
  footer.append(button('取消', () => panel.close(), 'cap-btn'), confirm);
  let plan;
  let samples = new Map();
  const chosen = new Set();

  for (const entry of LEVELS) {
    const control = button(entry.label, () => {
      if (entry === level) return;
      level = entry;
      run(load);
    }, 'cap-btn');
    control.dataset.limit = entry.limit;
    levels.append(control);
  }

  function syncConfirm() {
    confirm.textContent = '去掉 ' + chosen.size + ' 张';
    confirm.disabled = !chosen.size;
    confirm.hidden = !plan?.removable.length;
    const left = result.querySelector('.prune-left');
    if (left) left.textContent = '去掉后，' + template.name + ' 的正例从 ' + plan.positives + ' 张变为 ' +
      (plan.positives - chosen.size) + ' 张。';
  }

  function render() {
    const rows = plan.removable;
    if (!rows.length) {
      result.replaceChildren(node('p', '', '当前可见的例图中，' + (level === LEVELS[2] ?
        '没有可以去掉的。' : '这一档没有可以去掉的，可以试试更大胆的一档。')));
      syncConfirm();
      return;
    }
    const others = plan.group.slice(1).map(({ name }) => name);
    const summary = node('p', '', plan.group.map(({ name, matches }) => name + ' ' + matches.toLocaleString() + ' 项')
      .join(' · ') + (others.length ? '，去掉前后都一样' : '，去掉前后一样'));
    const list = node('div', 'prune-list');
    for (const pair of rows) {
      const row = node('label', 'prune-row');
      const check = node('input');
      check.type = 'checkbox';
      check.checked = chosen.has(pair.sha256);
      check.addEventListener('change', () => {
        if (check.checked) chosen.add(pair.sha256);
        else chosen.delete(pair.sha256);
        syncConfirm();
      });
      const removed = fileName(samples.get(pair.sha256));
      const kept = ' ' + fileName(samples.get(pair.keep)) + ' ';
      const text = node('span', 'prune-text');
      text.append(node('strong', '', removed),
        '和保留的' + kept + (pair.similarity >= .95 ? '几乎一样' : '很像'),
        node('small', '', '相似 ' + Math.round(pair.similarity * 100) + '%'));
      row.append(check, thumb(template, pair.sha256, samples), node('span', 'prune-equal', '≈'),
        thumb(template, pair.keep, samples), text);
      list.append(row);
    }
    result.replaceChildren(node('h3', '', '可以去掉 ' + rows.length + ' 张正例，匹配结果不变'), summary, list,
      node('p', 'prune-left'));
    syncConfirm();
  }

  async function load() {
    const current = ++version;
    for (const control of levels.children) {
      control.setAttribute('aria-pressed', String(Number(control.dataset.limit) === level.limit));
    }
    note.textContent = level.note;
    plan = null;
    confirm.hidden = true;
    result.replaceChildren(node('p', 'prune-working', '正在比较 ' + template.positiveShas.length + ' 张正例，大约要几秒…'));
    const [next, listed] = await Promise.all([
      api('/api/patterns/' + template.id + '/prune-plan', { method: 'POST', body: { ...context, maxChange: level.limit } }),
      samples.size ? null : api(url('/api/patterns/' + template.id + '/samples', { rating: route.rating })),
    ]);
    if (current !== version || !panel.open) return;
    if (listed) samples = new Map(listed.items.map((item) => [item.sha256, item]));
    const visible = sha => samples.has(sha) && !(prefs.shield && protectedItem(samples.get(sha)));
    plan = { ...next, removable: next.removable.filter(pair => visible(pair.sha256) && visible(pair.keep)) };
    chosen.clear();
    for (const pair of plan.removable) chosen.add(pair.sha256);
    render();
  }

  async function apply() {
    confirm.disabled = true;
    const { removalId } = await api('/api/patterns/' + template.id + '/prune', {
      method: 'POST', body: { ...context, sha256s: [...chosen] },
    });
    const count = chosen.size;
    panel.close();
    await onChanged();
    toast('已去掉 ' + count + ' 张例图', { label: '撤回', operation: () => restorePruned(template, removalId, onChanged) });
  }

  panel.replaceChildren(node('h2', '', '精简「' + template.name + '」的例图'),
    node('p', '', '去掉和别的例图几乎一样的正例，匹配结果保持不变，空出名额给更有用的例图。'),
    levels, note, result, footer);
  panel.showModal();
  run(load);
}

export async function restorePruned(template, removalId, onChanged) {
  await api('/api/patterns/' + template.id + '/prune-restore', { method: 'POST', body: { removalId } });
  await onChanged();
  toast('例图已恢复');
}
