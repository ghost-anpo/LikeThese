import { $ } from './dom.js';
import { navigate, route } from './state.js';

const wheel = $('spectrum-wheel');
const wedge = $('spectrum-wedge');
const marker = $('spectrum-marker');
const center = $('spectrum-center');
const width = $('spectrum-width');
const purity = $('spectrum-purity');
const type = $('spectrum-type');
const sort = $('spectrum-sort');
const labels = { hue: '选择色相', achromatic: '黑白灰', rainbow: '彩虹墙' };
let settings;
let timer;

function point(angle, radius) {
  const radians = (angle - 90) * Math.PI / 180;
  return [80 + Math.cos(radians) * radius, 80 + Math.sin(radians) * radius];
}

function arc(end, radius, reverse = false) {
  return 'A ' + radius + ' ' + radius + ' 0 0 ' + Number(!reverse) + ' ' + point(end, radius).join(' ');
}

function sector(start, end, outer = 75, inner = 41) {
  return 'M ' + point(start, outer).join(' ') + ' ' + arc(end, outer)
    + ' L ' + point(end, inner).join(' ') + ' ' + arc(start, inner, true) + ' Z';
}

function paint() {
  const { spectrumMode: mode, hue, tolerance, minPurity, spectrumType, spectrumSort } = settings;
  const focusedHue = mode === 'hue';
  wheel.dataset.mode = mode;
  wheel.setAttribute('aria-valuenow', hue);
  wheel.setAttribute('aria-valuetext', focusedHue ? hue + '°' : labels[mode]);
  wedge.setAttribute('d', focusedHue ? sector(hue - tolerance, hue + tolerance) : '');
  const [x, y] = point(hue, 58);
  marker.setAttribute('cx', x);
  marker.setAttribute('cy', y);
  center.textContent = focusedHue ? hue + '°' : labels[mode];
  center.setAttribute('aria-label', mode === 'achromatic' ? '切换到彩虹墙' : '切换到黑白灰');
  center.title = center.getAttribute('aria-label');
  center.style.setProperty('--tone', focusedHue ? 'oklch(68% .16 ' + hue + ')' : 'var(--text-dim)');
  width.value = tolerance;
  purity.value = minPurity;
  type.value = spectrumType;
  sort.value = spectrumSort;
  $('spectrum-width-label').textContent = '±' + tolerance + '°';
  $('spectrum-purity-label').textContent = minPurity + '%';
}

function update(values, delay = 0) {
  Object.assign(settings, values);
  paint();
  clearTimeout(timer);
  timer = setTimeout(() => {
    if (route.view === 'spectrum' && Object.keys(settings).some((key) => settings[key] !== route[key])) {
      navigate(settings, { replace: true });
    }
  }, delay);
}

function pickHue(hue, options = {}) {
  const sort = settings.spectrumMode === 'rainbow' && settings.spectrumSort === 'hue' ? 'match' : settings.spectrumSort;
  update({ ...options, hue: (hue + 360) % 360, spectrumMode: 'hue', spectrumSort: sort }, 180);
}

function pickPointer(event) {
  const rect = wheel.getBoundingClientRect();
  const x = event.clientX - rect.left - rect.width / 2;
  const y = event.clientY - rect.top - rect.height / 2;
  if (Math.hypot(x, y) < 3) return;
  pickHue(Math.round(Math.atan2(x, -y) * 180 / Math.PI));
}

export function initSpectrum() {
  const bands = document.createDocumentFragment();
  for (let hue = 0; hue < 360; hue += 2) {
    const band = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    band.setAttribute('d', sector(hue, hue + 3, 69, 47));
    band.style.fill = 'oklch(72% .155 ' + hue + ')';
    bands.append(band);
  }
  $('spectrum-bands').append(bands);
  wheel.addEventListener('pointerdown', (event) => {
    if (!event.isPrimary || event.button !== 0) return;
    wheel.setPointerCapture(event.pointerId);
    pickPointer(event);
  });
  wheel.addEventListener('pointermove', (event) => {
    if (wheel.hasPointerCapture(event.pointerId)) pickPointer(event);
  });
  wheel.addEventListener('keydown', (event) => {
    const direction = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[event.key];
    if (!direction && event.key !== 'Home' && event.key !== 'End') return;
    event.preventDefault();
    pickHue(event.key === 'Home' ? 0 : event.key === 'End' ? 359
      : settings.hue + direction * (event.shiftKey ? 10 : 1));
  });
  center.addEventListener('click', () => {
    const rainbow = settings.spectrumMode === 'achromatic';
    update({ spectrumMode: rainbow ? 'rainbow' : 'achromatic', spectrumSort: rainbow ? 'hue' : settings.spectrumSort });
  });
  width.addEventListener('input', () => pickHue(settings.hue, { tolerance: Number(width.value) }));
  purity.addEventListener('input', () => update({ minPurity: Number(purity.value) }, 180));
  type.addEventListener('change', () => update({ spectrumType: type.value }));
  sort.addEventListener('change', () => update({ spectrumSort: sort.value }));
  $('spectrum-index-task').addEventListener('click', () =>
    navigate({ view: 'tasks', task: 'color-spectrum' }, { clean: true }));
}

export function syncSpectrumRoute() {
  clearTimeout(timer);
  const active = route.view === 'spectrum';
  const controls = $('spectrum-controls');
  if (active && controls.hidden && !$('sidebar').classList.contains('compact')) $('explore-nav').open = true;
  controls.hidden = !active;
  if (!active) return;
  const { spectrumMode, hue, tolerance, minPurity, spectrumType, spectrumSort } = route;
  settings = { spectrumMode, hue, tolerance, minPurity, spectrumType, spectrumSort };
  paint();
}

export function spectrumParams() {
  return {
    rating: route.rating, mode: route.spectrumMode, hue: route.hue, tolerance: route.tolerance,
    minPurity: route.minPurity / 100, type: route.spectrumType, sort: route.spectrumSort
  };
}

export function spectrumProgress(result) {
  const status = $('spectrum-progress');
  status.textContent = result ? '已索引 ' + result.indexedCount.toLocaleString() + ' / '
    + result.libraryTotal.toLocaleString() + ' 张 · ' + result.total.toLocaleString() + ' 张符合' : '';
  $('spectrum-index-task').hidden = !result || result.indexedCount >= result.libraryTotal;
}
