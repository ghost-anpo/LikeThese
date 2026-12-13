import { api, cancel, latest, mediaURL, thumbnail } from './api.js';
import { button, fileName, node, protectedItem, run, toast } from './dom.js';
import { analysis, assetDate, assetSizeParts, fileModifiedDate, scoreText, videoItem } from './metadata.js';
import { prefs, route } from './state.js';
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
  root.setAttribute('aria-label', '并排对比');
  const bar = node('div', 'compare-toolbar');
  const choice = node('select');
  choice.setAttribute('aria-label', '右侧候选图');
  items.slice(1).forEach((_, index) => {
    const option = node('option', '', '候选 ' + (index + 1));
    option.value = String(index + 1);
    choice.append(option);
  });
  const activeLabel = node('span', 'compare-active');
  activeLabel.setAttribute('aria-live', 'polite');
  const zoomLabel = node('output', 'compare-zoom');
  zoomLabel.setAttribute('aria-label', '同步缩放比例');
  let factor = 1;
  let centerX = 0;
  let centerY = 0;
  let active = 0;
  let index = 1;
  let drag;
  let disposed = false;
  const cache = new Map();

  function clearDrag() {
    if (drag) drag.pane.stage.classList.remove('panning');
    drag = undefined;
  }

  function reset() {
    factor = 1;
    centerX = centerY = 0;
    paint();
  }

  function zoom(multiplier) {
    factor = Math.max(1, Math.min(10, factor * multiplier));
    if (factor === 1) centerX = centerY = 0;
    paint();
  }

  const previous = button('上一候选', () => move(-1));
  const next = button('下一候选', () => move(1));
  const shrink = button('缩小', () => zoom(1 / 1.35));
  const enlarge = button('放大', () => zoom(1.35));
  const fit = button('重置视图', reset);
  bar.append(previous, choice, next, shrink, enlarge, fit, zoomLabel, activeLabel);
  root.append(bar);
  const columns = node('div', 'compare-columns');
  root.append(columns);

  function makePane(side) {
    const label = side ? '右图' : '左图';
    const panel = node('article', 'compare-pane');
    panel.dataset.side = side ? 'right' : 'left';
    const head = node('header', 'compare-heading');
    const title = node('h3', '', side ? '右图 · 候选' : '左图 · 基准');
    const name = node('span', 'compare-name');
    head.append(title, name);
    const stage = node('div', 'compare-stage');
    stage.tabIndex = 0;
    stage.setAttribute('aria-label', label + '预览');
    const status = node('span', 'compare-message');
    stage.append(status);
    const info = node('dl', 'compare-metrics');
    const cells = ['分辨率', '体积', '拍摄时间', '修改时间', '美感', '清晰度'].map((key) => {
      const cell = node('dd');
      info.append(node('dt', '', key), cell);
      return cell;
    });
    const controls = node('div', 'compare-actions');
    controls.setAttribute('aria-label', label + '操作');
    const privacy = button('设' + label + '为私密', () => run(() => mutation('privacy', side)));
    const classify = button('改' + label + '分类', () => mutation('classify', side));
    const trash = button('移' + label + '至项目回收站', () => run(() => mutation('trash', side)));
    controls.append(privacy, classify, trash);
    panel.append(head, stage, info, controls);
    columns.append(panel);
    const pane = { label, panel, stage, status, name, cells, buttons: [privacy, classify, trash] };
    panel.addEventListener('focusin', () => activate(side));
    stage.addEventListener('dblclick', () => factor > 1 ? reset() : zoom(2));
    stage.addEventListener('wheel', (event) => {
      if (event.ctrlKey || !pane.image?.naturalWidth || !event.deltaY) return;
      event.preventDefault();
      activate(side);
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? stage.clientHeight : 1;
      const delta = Math.max(-150, Math.min(150, event.deltaY * unit));
      zoom(Math.exp(-delta / 220));
    }, { passive: false });
    stage.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      activate(side);
      if (factor === 1 || !pane.image?.naturalWidth) return;
      drag = { pane, id: event.pointerId, x: event.clientX, y: event.clientY };
      stage.setPointerCapture(event.pointerId);
      stage.classList.add('panning');
    });
    stage.addEventListener('pointermove', (event) => {
      if (drag?.pane !== pane || drag.id !== event.pointerId || !pane.image) return;
      const image = pane.image.getBoundingClientRect();
      centerX = Math.max(-.5, Math.min(.5, centerX + (event.clientX - drag.x) / image.width));
      centerY = Math.max(-.5, Math.min(.5, centerY + (event.clientY - drag.y) / image.height));
      drag.x = event.clientX;
      drag.y = event.clientY;
      paint();
    });
    for (const event of ['pointerup', 'pointercancel', 'lostpointercapture']) {
      stage.addEventListener(event, clearDrag);
    }
    return pane;
  }

  const panes = [makePane(0), makePane(1)];
  const watcher = new ResizeObserver(paint);
  panes.forEach(({ stage }) => watcher.observe(stage));

  function activate(side) {
    active = side;
    activeLabel.textContent = '快捷操作：' + panes[side].label;
    panes.forEach(({ panel }, i) => panel.classList.toggle('active', i === side));
  }

  function mutation(kind, side) {
    activate(side);
    const pane = panes[side];
    if (!pane.detail) return;
    const sha = pane.detail.sha256;
    if (kind === 'privacy') return actions.privacy([sha], 'nsfw');
    if (kind === 'classify') return actions.chooseCategory([sha], pane.label);
    return actions.trash([sha], pane.label);
  }

  function paint() {
    zoomLabel.textContent = Math.round(factor * 100) + '%';
    shrink.disabled = factor === 1;
    enlarge.disabled = factor === 10;
    fit.disabled = factor === 1;
    for (const { image, stage } of panes) {
      if (!image?.naturalWidth || !stage.clientWidth || !stage.clientHeight) continue;
      const placement = comparisonPlacement(
        image.naturalWidth, image.naturalHeight, stage.clientWidth, stage.clientHeight, factor, centerX, centerY,
      );
      image.style.width = placement.width + 'px';
      image.style.height = placement.height + 'px';
      image.style.transform = 'translate(-50%, -50%) translate(' + placement.x + 'px, ' + placement.y + 'px)';
      stage.classList.toggle('zoomed', factor > 1);
    }
  }

  function show(pane, item, message = '') {
    pane.detail = item;
    const hidden = item && prefs.shield && protectedItem(item);
    pane.name.textContent = hidden ? '已遮挡的图片' : item ? fileName(item) || '图片' : '';
    pane.status.textContent = hidden ? '隐私遮挡已启用' : message;
    const facts = item && !hidden ? values(item) : [];
    pane.cells.forEach((target, i) => { target.textContent = facts[i] || '—'; });
    pane.buttons.forEach((control) => { control.disabled = !item; });
    if (!item || hidden) {
      pane.image?.removeAttribute('src');
      pane.image?.remove();
      pane.image = undefined;
      pane.stage.classList.remove('zoomed');
      return;
    }
    if (pane.image?.dataset.sha === item.sha256) return;
    const picture = node('img', 'compare-picture');
    picture.alt = '';
    picture.draggable = false;
    picture.dataset.sha = item.sha256;
    picture.addEventListener('load', paint);
    picture.addEventListener('error', () => {
      if (pane.image === picture && picture.dataset.fallback !== '1') {
        picture.dataset.fallback = '1';
        picture.src = thumbnail(item.sha256);
      } else if (pane.image === picture) {
        picture.remove();
        pane.image = undefined;
        pane.status.textContent = '预览暂时打不开';
      }
    });
    pane.image?.remove();
    pane.image = picture;
    pane.stage.append(picture);
    picture.src = videoItem(item) ? thumbnail(item.sha256) : mediaURL('/api/preview/' + item.sha256, { tier: 'hq', rating: route.rating });
  }

  async function load(side, refresh = false) {
    const item = items[side ? index : 0];
    const pane = panes[side];
    if (refresh) {
      clearDrag();
      cache.delete(item.sha256);
    }
    const known = cache.get(item.sha256);
    if (known) {
      show(pane, known);
      return;
    }
    show(pane, undefined, '正在读取图片…');
    try {
      const detail = await latest(CHANNEL[side], (signal) => api('/api/items/' + item.sha256 + '?rating=' + route.rating, { signal }));
      if (!detail || disposed || item !== items[side ? index : 0]) return;
      const merged = { ...item, ...detail, name: undefined };
      cache.set(item.sha256, merged);
      show(pane, merged);
    } catch {
      if (!disposed && item === items[side ? index : 0]) show(pane, undefined, '这张图读不出来');
    }
  }

  function move(delta) {
    const selected = index + delta;
    if (selected < 1 || selected >= items.length) return;
    select(selected);
  }

  function select(selected) {
    clearDrag();
    index = selected;
    choice.value = String(index);
    previous.disabled = index === 1;
    next.disabled = index === items.length - 1;
    activate(1);
    cancel(CHANNEL[1]);
    load(1);
  }

  choice.addEventListener('change', () => select(Number(choice.value)));
  select(index);
  activate(0);
  load(0);
  paint();

  return {
    root,
    recloak() {
      clearDrag();
      for (const [side, pane] of panes.entries()) {
        if (pane.detail) show(pane, pane.detail);
        else if (cache.has(items[side ? index : 0].sha256)) load(side);
      }
      paint();
    },
    refresh() { return Promise.all([load(0, true), load(1, true)]); },
    shortcut(event) {
      switch (event.key.toLowerCase()) {
        case 'arrowleft': move(-1); break;
        case 'arrowright': move(1); break;
        case '+':
        case '=': zoom(1.35); break;
        case '-': zoom(1 / 1.35); break;
        case 'p': if (!event.repeat) run(() => mutation('privacy', active)); break;
        case 'c': if (!event.repeat) mutation('classify', active); break;
        default: return false;
      }
      return true;
    },
    dispose() {
      disposed = true;
      CHANNEL.forEach(cancel);
      watcher.disconnect();
      clearDrag();
      root.remove();
    }
  };
}
