// The transparent layer uses the last painted grid's pixel boundaries.
// Pointer edits never enter the thumbnail loader or rebuild the photo grid.
export function selectionLayer(canvas, cards, options) {
  const overlay = document.createElement('canvas');
  overlay.className = 'grid-selection';
  overlay.setAttribute('aria-hidden', 'true');
  const ctx = overlay.getContext('2d');
  let view;
  let mode;

  function syncCard(i, card) {
    const picked = options.selected.has(view.data.shas[i]);
    card.classList.toggle('selected', picked);
    if (options.selecting()) card.setAttribute('aria-pressed', String(picked));
    else card.removeAttribute('aria-pressed');
  }

  function paint(i, erase) {
    const { data, columns, lefts, rowTop, gap, pad, radius } = view;
    const col = i % columns, row = Math.floor(i / columns);
    const x = lefts[col], y = rowTop(row);
    const w = lefts[col + 1] - gap - x, h = rowTop(row + 1) - gap - y;
    if (erase) ctx.clearRect(x, y, w, h);
    if (!options.selected.has(data.shas[i])) return;
    if (!pad) {
      ctx.fillStyle = 'rgba(0,76,178,.66)';
      ctx.fillRect(x, y, w, h);
      return;
    }
    ctx.fillStyle = '#409cff';
    if (radius) {
      ctx.beginPath();
      ctx.roundRect(x, y, w, h, radius);
      ctx.fill();
    } else ctx.fillRect(x, y, w, h);
    const innerW = w - 2 * pad, innerH = h - 2 * pad;
    // Never sample beyond the viewport at the first and last partially visible rows.
    if (y >= 0 && y + h <= canvas.height) {
      ctx.drawImage(canvas, x, y, w, h, x + pad, y + pad, innerW, innerH);
    } else ctx.clearRect(x + pad, y + pad, innerW, innerH);
    ctx.fillStyle = 'rgba(0,0,0,.16)';
    ctx.fillRect(x + pad, y + pad, innerW, innerH);
  }

  function refresh(changed) {
    if (!view) return;
    const { start, end, data } = view;
    if (options.selected.size) {
      if (overlay.width !== canvas.width) overlay.width = canvas.width;
      if (overlay.height !== canvas.height) overlay.height = canvas.height;
    } else if (overlay.width) {
      overlay.width = overlay.height = 0;
    }
    if (changed) {
      for (const sha of changed) {
        const i = data.index.get(sha);
        if (i == null || i < start || i >= end) continue;
        paint(i, true);
        if (cards.has(i)) syncCard(i, cards.get(i));
      }
    } else {
      ctx.clearRect(0, 0, overlay.width, overlay.height);
      if (options.selected.size) {
        for (let i = start; i < end; i++) paint(i, false);
      }
    }
    if (!changed || mode !== options.selecting()) {
      mode = options.selecting();
      for (const [i, card] of cards) syncCard(i, card);
    }
  }

  function reset(next) {
    view = next;
    if (!view) {
      overlay.width = overlay.height = 0;
      return;
    }
    refresh();
  }

  function refreshCopies(indices) {
    if (!view.pad || !options.selected.size) return;
    for (const i of indices) {
      if (options.selected.has(view.data.shas[i])) paint(i, true);
    }
  }

  return { overlay, reset, refresh, refreshCopies };
}
