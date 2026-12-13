import { node } from './dom.js';

export const stamp = value => value.replace(/^(\d{4})-0?(\d+)$/, '$1年$2月');

function cell(index, box, offset) {
  return {
    x: index % box.columns * (box.tileWidth + box.gap),
    y: Math.floor(index / box.columns) * box.rowHeight - offset,
    w: box.tileWidth, h: box.tileHeight
  };
}

// Animate one composited surface and one locator. Keep hit testing in stage coordinates.
export function zoomGuide(stage, surface) {
  const guide = node('div', 'zoom-guide');
  const ring = node('div', 'zoom-target');
  const label = node('div', 'zoom-date');
  guide.setAttribute('aria-hidden', 'true');
  guide.append(ring, label);
  stage.append(guide);
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let motion, travel, timer, holding = false;

  function stopMotion() {
    motion?.cancel();
    travel?.cancel();
  }

  function hide() {
    clearTimeout(timer);
    stopMotion();
    holding = false;
    guide.classList.remove('visible');
  }

  function release() {
    holding = false;
    clearTimeout(timer);
    timer = setTimeout(hide, 600);
  }

  function show(index, month, box, offset, x, y, held, previous, edge) {
    clearTimeout(timer);
    holding = held;
    const target = cell(index, box, offset);
    const prefix = edge === 'first' ? '顶部 · ' : edge === 'last' ? '底部 · ' : '';
    const text = prefix + (stamp(month || '') || '日期未知');
    if (label.textContent !== text) label.textContent = text;
    if (previous?.toolbar) {
      x = target.x + target.w / 2;
      y = target.y + target.h / 2;
    }
    const left = x + 16, top = y - 16;
    label.style.left = left + 'px';
    label.style.top = top + 'px';
    label.style.transform = 'translate(' + (left + 168 > stage.clientWidth ? 'calc(-100% - 32px)' : '0') +
      ', ' + (top < 40 ? '32px' : '-100%') + ')';
    ring.style.left = target.x + 'px';
    ring.style.top = target.y + 'px';
    ring.style.width = target.w + 'px';
    ring.style.height = target.h + 'px';
    guide.classList.add('visible');
    stopMotion();
    if (previous && !reduced.matches) {
      const from = cell(index, previous.box, previous.offset);
      const timing = { duration: 130, easing: 'cubic-bezier(.2,.75,.25,1)' };
      surface.style.transformOrigin = x + 'px ' + y + 'px';
      const scale = Math.max(.96, Math.min(1.04, from.w / target.w));
      motion = surface.animate([{ transform: 'scale(' + scale + ')' }, { transform: 'none' }], timing);
      if (!edge) travel = ring.animate([
        { transform: `translate(${from.x - target.x}px,${from.y - target.y}px) scale(${from.w / target.w},${from.h / target.h})` },
        { transform: 'none' }
      ], timing);
    }
    if (!holding) release();
  }

  return { show, hide, release, stopMotion, held: () => holding,
    visible: () => guide.classList.contains('visible') };
}
