import { cancel, latest, ratingChanges } from './api.js';
import { button, fileName, node, run } from './dom.js';
import { analysis, assetDate, assetSizeParts, fileModifiedDate, scoreText } from './metadata.js';
import { bindRightWheel } from './context-menu.js';
import { readComparison } from './compare-media.js';
import { comparisonPlacement } from './zoom.js';

const CHANNEL = ['compare-base', 'compare-candidate'];

function values(item) {
  const width = item.metadata?.width || item.width;
  const height = item.metadata?.height || item.height;
  const [size] = assetSizeParts({ ...item, width: 0, height: 0, metadata: null });
  const taken = assetDate({ ...item, mtimeNs: 0 }, true);
  const quality = analysis(item, 'aesthetic_quality')?.result || {};
  return [
    width > 0 && height > 0 ? width + '\u00d7' + height : '',
    size,
    taken?.value,
    fileModifiedDate(item),
    scoreText(quality.aestheticScore ?? item.aestheticScore, 2),
    scoreText(quality.sharpnessScore ?? item.sharpnessScore, 2)
  ];
}

export function createComparison(items, actions) {
  const root = node('section', 'comparison');
  root.setAttribute('aria-label', '并排比较');
  const bar = node('div', 'compare-toolbar');
  const activeLabel = node('span', 'compare-active');
  activeLabel.setAttribute('aria-live', 'polite');
  const zoomLabel = node('output', 'compare-zoom');
  zoomLabel.setAttribute('aria-label', '同步缩放比例');
  let factor = 1;
  let original = false;
  let centerX = 0;
  let centerY = 0;
  let active = 0;
  let index = 1;
  let drag;

  const previous = button('上一张', () => select(index - 1));
  const next = button('下一张', () => select(index + 1));
  const choice = node('input');
  choice.type = 'number';
  choice.min = '1';
  choice.max = String(items.length - 1);
  choice.setAttribute('aria-label', '右图序号');
  choice.onchange = () => select(choice.valueAsNumber);
  choice.onkeydown = event => {
    if (event.key === 'Enter') {
      select(choice.valueAsNumber);
      panes[1].stage.focus();
    }
  };
  const swap = button('交换左右', () => {
    [items[0], items[index]] = [items[index], items[0]];
    activate(1 - active);
    refresh();
  });
  swap.title = '把右图固定在左边，接着比较其他照片';
  const shrink = button('−', () => zoom(1 / 1.35), 'cap-btn viewer-icon');
  const enlarge = button('+', () => zoom(1.35), 'cap-btn viewer-icon');
  shrink.setAttribute('aria-label', '同步缩小');
  enlarge.setAttribute('aria-label', '同步放大');
  const fit = button('适应', () => reset(false));
  const actual = button('原大', () => reset(true));
  actual.title = '加载两张原图，按实际像素比较（Z）';
  fit.title = '适应窗口（0）';
  if (items.length > 2) bar.append(previous, choice, node('span', '', '/ ' + choice.max), next);
  bar.append(swap, shrink, zoomLabel, enlarge, fit, actual, activeLabel);
  const columns = node('div', 'compare-columns');
  root.append(columns);

  function clearDrag() {
    if (drag) drag.pane.stage.classList.remove('panning');
    drag = undefined;
  }

  function reset(full) {
    const changed = original !== full;
    original = full;
    factor = 1;
    centerX = centerY = 0;
    if (changed) refresh();
    else paint();
  }

  function zoom(multiplier, pane, event) {
    const nextFactor = Math.max(1, Math.min(10, factor * multiplier));
    if (nextFactor === factor) return;
    if (event) {
      const rect = pane.stage.getBoundingClientRect();
      const pointX = event.clientX - rect.left - rect.width / 2;
      const pointY = event.clientY - rect.top - rect.height / 2;
      const { width, height, x, y } = pane.placement;
      centerX = (x + pointX * (factor / nextFactor - 1)) / width;
      centerY = (y + pointY * (factor / nextFactor - 1)) / height;
    }
    factor = nextFactor;
    if (factor === 1 && !original) centerX = centerY = 0;
    paint();
  }

  function makePane(side) {
    const label = side ? '右图' : '左图';
    const panel = node('article', 'compare-pane');
    panel.dataset.side = side ? 'right' : 'left';
    const head = node('header', 'compare-heading');
    const title = node('h3', '', side ? '右图' : '左图 · 基准');
    const name = node('span', 'compare-name');
    const quality = node('span', 'compare-quality');
    head.append(title, name, quality);
    const stage = node('div', 'compare-stage');
    stage.tabIndex = 0;
    stage.setAttribute('aria-label', label + '预览');
    const status = node('span', 'compare-message');
    status.setAttribute('role', 'status');
    const retry = button('重试', () => load(side));
    retry.hidden = true;
    const notice = node('div', 'compare-notice');
    notice.append(status, retry);
    stage.append(notice);
    const info = node('dl', 'compare-metrics');
    const cells = ['分辨率', '体积', '拍摄时间', '修改时间', '美感', '清晰度'].map(key => {
      const cell = node('dd');
      info.append(node('dt', '', key), cell);
      return cell;
    });
    const controls = node('div', 'compare-actions');
    controls.setAttribute('aria-label', label + '操作');
    const pick = button('勾选', () => togglePick(side));
    pick.title = '勾选或取消' + label + '（中键）';
    const privacy = button('设为私密', () => run(() => mutation('privacy', side)));
    const classify = button('改分类', () => mutation('classify', side));
    const trash = button('移到回收站', () => run(() => mutation('trash', side)));
    for (const control of [privacy, classify, trash]) {
      control.setAttribute('aria-label', label + ' · ' + control.textContent);
    }
    controls.append(pick, classify, privacy, trash);
    panel.append(head, stage, info, controls);
    columns.append(panel);
    const pane = { label, panel, stage, status, retry, name, quality, cells, pick, buttons: [privacy, classify, trash] };
    panel.addEventListener('focusin', () => activate(side));
    panel.addEventListener('click', () => activate(side));
    stage.addEventListener('dblclick', event => {
      if (event.target !== pane.image) return;
      if (factor > 1 || original) reset(false);
      else zoom(2, pane, event);
    });
    function wheel(event) {
      if (event.ctrlKey || event.metaKey || !pane.placement || !event.deltaY) return;
      event.preventDefault();
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? stage.clientHeight : 1;
      const delta = Math.max(-150, Math.min(150, event.deltaY * unit));
      zoom(Math.exp(-delta / 220), pane, event);
    }
    bindRightWheel(stage, () => Boolean(pane.placement), wheel);
    stage.addEventListener('wheel', event => {
      if (!event.defaultPrevented) wheel(event);
    }, { passive: false });
    stage.addEventListener('mousedown', event => {
      if (event.button !== 1) return;
      event.preventDefault();
      if (!pick.hidden) togglePick(side);
    });
    stage.addEventListener('pointerdown', event => {
      if (event.button !== 0 || !pane.placement) return;
      activate(side);
      if (!stage.classList.contains('zoomed')) return;
      drag = { pane, id: event.pointerId, x: event.clientX, y: event.clientY };
      stage.setPointerCapture(event.pointerId);
      stage.classList.add('panning');
    });
    stage.addEventListener('pointermove', event => {
      if (drag?.pane !== pane || drag.id !== event.pointerId) return;
      const { width, height, x, y } = pane.placement;
      centerX = (x + event.clientX - drag.x) / width;
      centerY = (y + event.clientY - drag.y) / height;
      drag.x = event.clientX;
      drag.y = event.clientY;
      paint();
    });
    for (const event of ['pointerup', 'pointercancel', 'lostpointercapture']) stage.addEventListener(event, clearDrag);
    return pane;
  }

  const panes = [makePane(0), makePane(1)];
  const watcher = new ResizeObserver(paint);
  panes.forEach(({ stage }) => watcher.observe(stage));

  function activate(side) {
    active = side;
    activeLabel.textContent = '快捷键 · ' + panes[side].label;
    panes.forEach(({ panel }, i) => panel.classList.toggle('active', i === side));
  }

  function mutation(kind, side) {
    const pane = panes[side];
    if (!pane.detail) return;
    activate(side);
    const sha = pane.detail.sha256;
    if (kind === 'privacy') return actions.privacy([sha], 'nsfw');
    if (kind === 'classify') return actions.chooseCategory([sha], pane.label);
    return actions.trash([sha], pane.label);
  }

  function togglePick(side) {
    const item = panes[side].detail;
    if (!item) return;
    actions.viewerSelection(item.sha256, true);
  }

  function syncSelection() {
    for (const pane of panes) {
      const selection = pane.detail && actions.viewerSelection(pane.detail.sha256);
      pane.pick.hidden = !selection;
      pane.pick.textContent = selection?.picked ? '✓ 已选' : '勾选';
      pane.pick.setAttribute('aria-pressed', String(Boolean(selection?.picked)));
    }
  }

  function paint() {
    zoomLabel.textContent = (original ? '原大 ' : '适应 ') + Number(factor.toFixed(2)) + '×';
    shrink.disabled = factor === 1;
    enlarge.disabled = factor === 10;
    fit.setAttribute('aria-pressed', String(!original && factor === 1));
    actual.setAttribute('aria-pressed', String(original && factor === 1));
    for (const pane of panes) {
      const { image, stage } = pane;
      if (!image || !stage.clientWidth || !stage.clientHeight) continue;
      const box = comparisonPlacement(image.naturalWidth, image.naturalHeight,
        stage.clientWidth, stage.clientHeight, factor, centerX, centerY, pane.full);
      pane.placement = box;
      image.style.width = box.width + 'px';
      image.style.height = box.height + 'px';
      image.style.transform = 'translate(-50%, -50%) translate(' + box.x + 'px, ' + box.y + 'px)';
      stage.classList.toggle('zoomed', box.width > stage.clientWidth || box.height > stage.clientHeight);
    }
  }

  function clear(pane, message) {
    if (drag?.pane === pane) clearDrag();
    pane.image?.remove();
    pane.detail = pane.image = pane.placement = undefined;
    pane.name.textContent = pane.quality.textContent = '';
    pane.status.textContent = message;
    pane.stage.classList.remove('zoomed');
    pane.cells.forEach(cell => { cell.textContent = ''; });
    pane.buttons.forEach(control => { control.disabled = true; });
    pane.retry.hidden = pane.pick.hidden = true;
  }

  function syncMetrics() {
    // Keep both sets of labels aligned without leaving rows of missing scores.
    panes[0].cells.forEach((_, i) => {
      const hidden = !panes.some(pane => pane.cells[i].textContent);
      for (const pane of panes) {
        const cell = pane.cells[i];
        cell.hidden = cell.previousElementSibling.hidden = hidden;
      }
    });
  }

  async function load(side) {
    const pane = panes[side];
    const sha = items[side ? index : 0].sha256;
    clear(pane, original ? '正在读取原图…' : '正在读取…');
    pane.stage.setAttribute('aria-busy', 'true');
    try {
      const result = await latest(CHANNEL[side], signal => readComparison(sha, original, signal));
      if (!result) return;
      pane.stage.setAttribute('aria-busy', 'false');
      if (result.hidden) {
        syncMetrics();
        pane.status.textContent = '展示保护已遮挡这张照片';
        return;
      }
      const { item, image, quality, full } = result;
      pane.detail = item;
      pane.name.textContent = fileName(item) || '图片';
      const pixels = image.naturalWidth + '×' + image.naturalHeight;
      pane.quality.textContent = quality + ' · ' + pixels;
      pane.status.textContent = '';
      const facts = values(item);
      if (full && !facts[0]) facts[0] = pixels;
      pane.cells.forEach((cell, i) => { cell.textContent = facts[i] || ''; });
      syncMetrics();
      pane.buttons.forEach(control => { control.disabled = false; });
      pane.full = full;
      pane.image = image;
      pane.stage.append(image);
      syncSelection();
      paint();
    } catch (error) {
      clear(pane, error.status === 404 ? '当前范围内找不到这张照片'
        : original ? '原图打不开，可切回适应' : '预览暂时打不开');
      pane.stage.setAttribute('aria-busy', 'false');
      pane.retry.hidden = false;
      syncMetrics();
    }
  }

  function select(selected) {
    if (Number.isInteger(selected) && selected >= 1 && selected < items.length && selected !== index) {
      index = selected;
      load(1);
    }
    choice.value = String(index);
    previous.disabled = index === 1;
    next.disabled = index === items.length - 1;
  }

  function refresh() {
    if (document.hidden) {
      CHANNEL.forEach(cancel);
      for (const pane of panes) clear(pane, '');
      return;
    }
    paint();
    return Promise.all([load(0), load(1)]);
  }

  select(index);
  activate(0);
  ratingChanges?.addEventListener('message', refresh);
  document.addEventListener('visibilitychange', refresh);
  window.addEventListener('focus', refresh);
  return {
    root, bar, refresh, syncSelection,
    shortcut(event) {
      switch (event.key.toLowerCase()) {
        case 'arrowleft': select(index - 1); break;
        case 'arrowright': select(index + 1); break;
        case '+':
        case '=': zoom(1.35); break;
        case '-': zoom(1 / 1.35); break;
        case '0': reset(false); break;
        case 'z': reset(true); break;
        case 'p': if (!event.repeat) run(() => mutation('privacy', active)); break;
        case 'c': if (!event.repeat) mutation('classify', active); break;
        default: return false;
      }
      return true;
    },
    dispose() {
      ratingChanges?.removeEventListener('message', refresh);
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('focus', refresh);
      CHANNEL.forEach(cancel);
      watcher.disconnect();
      clearDrag();
      bar.remove();
      root.remove();
    }
  };
}
