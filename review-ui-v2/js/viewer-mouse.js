import { bindRightWheel } from './context-menu.js';
import { $ } from './dom.js';
import { prefs, setPreference } from './state.js';

export function bindViewerMouse(media, { move, zoom, photo, currentKey }) {
  const dialog = $('viewer');
  const slider = $('viewer-transparency');
  const pick = $('viewer-pick');

  function showBackground() {
    const value = slider.valueAsNumber;
    dialog.style.setProperty('--viewer-shade', (100 - value) / 100);
    dialog.classList.toggle('show-through', value > 0);
    $('viewer-transparency-value').textContent = value + '%';
    slider.setAttribute('aria-valuetext', value ? value + '%' : '不透明');
  }
  slider.value = prefs.viewerTransparency;
  showBackground();
  slider.addEventListener('input', showBackground);
  slider.addEventListener('change', () => setPreference('viewerTransparency', slider.valueAsNumber));

  // A click synthesized after dragging from the image onto the backdrop can
  // target the common parent. Require a stationary press on exposed gallery.
  const exposed = () => slider.valueAsNumber > 0 && !media.classList.contains('comparing');
  let backgroundPress;
  media.addEventListener('pointerdown', event => {
    backgroundPress = event.button === 0 && event.target === media && exposed()
      ? { x: event.clientX, y: event.clientY, key: currentKey() } : null;
  });
  media.addEventListener('pointermove', event => {
    if (backgroundPress && Math.hypot(event.clientX - backgroundPress.x, event.clientY - backgroundPress.y) >= 4) {
      backgroundPress = null;
    }
  });
  media.addEventListener('pointercancel', () => { backgroundPress = null; });
  media.addEventListener('click', event => {
    const press = backgroundPress;
    backgroundPress = null;
    if (press && event.target === media && event.button === 0 && exposed() &&
        Math.hypot(event.clientX - press.x, event.clientY - press.y) < 4 && press.key === currentKey()) $('viewer-close').click();
  });

  media.addEventListener('mousedown', event => {
    if (event.button !== 1 || !photo() || pick.hidden) return;
    event.preventDefault();
    pick.click();
  });

  let distance = 0;
  let lastWheel = -Infinity;
  let lastTurn = -Infinity;
  bindRightWheel(media, photo, event => {
    distance = 0;
    zoom.wheel(event);
  });
  media.addEventListener('wheel', event => {
    if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey ||
        !photo() || media.classList.contains('panning')) return;
    const delta = event.deltaY || (event.shiftKey && event.deltaX);
    if (!delta || (!event.shiftKey && Math.abs(event.deltaX) > Math.abs(delta))) return;
    event.preventDefault();
    const now = event.timeStamp;
    const pixels = delta * (event.deltaMode === 1 ? 40 : event.deltaMode === 2 ? media.clientHeight : 1);
    if (now - lastWheel > 150 || pixels * distance < 0) distance = 0;
    lastWheel = now;
    distance += pixels;
    // One detent normally arrives in one event. Group smaller high-resolution
    // deltas, without letting a long scroll tail skip a run of photos.
    if (Math.abs(pixels) < 36 && now - lastTurn < 160) { distance = 0; return; }
    if (Math.abs(distance) < 36) return;
    lastTurn = now;
    move(Math.sign(distance));
    distance = 0;
  }, { passive: false });
  dialog.addEventListener('close', () => {
    backgroundPress = null;
    distance = 0;
    lastWheel = lastTurn = -Infinity;
  });
}
