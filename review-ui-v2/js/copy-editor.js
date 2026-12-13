import { writeNew } from './copy-files.js';
import { mediaURL } from './api.js';
import { button, node } from './dom.js';
import { route } from './state.js';

let active;
// Only adjustment numbers travel to the next photo, never its pixels or file handle.
let copiedTone;
export function closeEditor() { active?.close(); }

const tone = {
  light: 100, contrast: 100, color: 100, hue: 0, warmth: 0,
  highlights: 0, shadows: 0, black: 0, temperature: 0, tint: 0, vibrance: 0, vignette: 0,
};
const defaults = {
  ...tone, turn: 0, mirror: false, crop: 'original', zoom: 100, x: 0, y: 0,
};

// Work in strips so a full-size export does not need another full RGBA canvas.
function finishTone(ctx, state) {
  const { shadows, highlights, black, temperature, tint, vibrance, vignette } = state;
  if (!(shadows || highlights || black || temperature || tint || vibrance || vignette)) return;
  const { width, height } = ctx.canvas;
  const curve = Float32Array.from({ length: 256 }, (_, i) => {
    const l = i / 255;
    const mid = 4 * l * (1 - l);
    return mid * ((1 - l) ** 2 * shadows + l ** 2 * highlights) - black * 0.55 * (1 - l) ** 4;
  });
  const radial = Float32Array.from({ length: width }, (_, x) => ((2 * x + 1) / width - 1) ** 2);
  for (let y = 0; y < height; y += 128) {
    const strip = ctx.getImageData(0, y, width, Math.min(128, height - y));
    const p = strip.data;
    for (let row = 0; row < strip.height; row++) {
      const dy = ((2 * (row + y) + 1) / height - 1) ** 2;
      for (let x = 0, i = row * width * 4; x < width; x++, i += 4) {
        if (!p[i + 3]) continue;
        const r = p[i], g = p[i + 1], b = p[i + 2];
        const l = (54 * r + 183 * g + 19 * b + 128) >> 8;
        const sat = vibrance * 0.01 * (1 - (Math.max(r, g, b) - Math.min(r, g, b)) / 255);
        const gain = 1 - vignette * 0.002 * (radial[x] + dy) ** 2;
        const lift = curve[l];
        p[i] = (r + lift + (r - l) * sat + temperature * 0.32 + tint * 0.1) * gain;
        p[i + 1] = (g + lift + (g - l) * sat - tint * 0.25) * gain;
        p[i + 2] = (b + lift + (b - l) * sat - temperature * 0.32 + tint * 0.1) * gain;
      }
    }
    ctx.putImageData(strip, 0, y);
  }
}

function autoTone(image, state) {
  const sample = node('canvas');
  draw(sample, image, { ...state, ...tone }, 256);
  const pixels = sample.getContext('2d').getImageData(0, 0, sample.width, sample.height).data;
  const histogram = new Uint32Array(256);
  let count = 0;
  for (let i = 0; i < pixels.length; i += 4) {
    if (pixels[i + 3] < 128) continue;
    histogram[(54 * pixels[i] + 183 * pixels[i + 1] + 19 * pixels[i + 2]) >> 8]++;
    count++;
  }
  if (!count) return tone;
  function percentile(q) {
    let remaining = count * q;
    return histogram.findIndex(n => (remaining -= n) <= 0);
  }
  const low = percentile(0.05), high = percentile(0.95);
  return { ...tone, light: 100 + Math.round((124 - percentile(0.5)) * 0.1),
    contrast: high - low < 165 ? 108 : 100, shadows: low < 45 ? 22 : 6,
    highlights: high > 220 ? -18 : 0, vibrance: 14 };
}

function draw(canvas, image, state, maxSide = Infinity) {
  const { turn, mirror, crop, zoom, x, y, light, contrast, color, hue, warmth } = state;
  const w = image.width, h = image.height;
  const rotated = turn % 2;
  const ratio = crop === 'original' ? w / h : rotated ? 1 / Number(crop) : Number(crop);
  const sw = Math.min(w, h * ratio) * 100 / zoom;
  const sh = Math.min(h, w / ratio) * 100 / zoom;
  // Express the crop offsets in screen coordinates, even after rotation and flipping.
  const dx = mirror ? -x : x;
  const sx = (w - sw) * (100 + [dx, y, -dx, -y][turn]) / 200;
  const sy = (h - sh) * (100 + [y, -dx, -y, dx][turn]) / 200;
  const scale = Math.min(1, maxSide / Math.max(sw, sh));
  const dw = Math.max(1, Math.round(sw * scale)), dh = Math.max(1, Math.round(sh * scale));
  canvas.width = rotated ? dh : dw;
  canvas.height = rotated ? dw : dh;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('图片过大，无法生成画布。');
  ctx.translate(canvas.width / 2, canvas.height / 2);
  ctx.scale(mirror ? -1 : 1, 1);
  ctx.rotate(turn * Math.PI / 2);
  ctx.imageSmoothingQuality = 'high';
  ctx.filter = 'brightness(' + light + '%) contrast(' + contrast + '%) saturate(' + color +
    '%) hue-rotate(' + hue + 'deg) sepia(' + warmth + '%)';
  ctx.drawImage(image, sx, sy, sw, sh, -dw / 2, -dh / 2, dw, dh);
  finishTone(ctx, state);
  return [Math.max(1, Math.round(rotated ? sh : sw)), Math.max(1, Math.round(rotated ? sw : sh))];
}

export function editCopy(item, valid) {
  if (active) return;
  const dialog = active = node('dialog', 'copy-editor');
  dialog.setAttribute('aria-label', '复制并编辑');
  const controller = new AbortController();
  const stage = node('div', 'copy-stage');
  const preview = node('canvas');
  const panel = node('section', 'copy-panel');
  const message = node('p', 'work-muted');
  message.setAttribute('role', 'status');
  const close = button('关闭', () => dialog.close());
  const heading = node('header');
  heading.append(node('strong', '', '副本精修'), close);
  const start = button('选择文件夹并复制', () => busy(() => duplicate(true)));
  start.hidden = !window.showDirectoryPicker;
  const temporary = button('创建临时副本', () => busy(() => duplicate(false)));
  message.textContent = (start.hidden ? '' : '选择图库外的文件夹保存初始副本，或使用临时副本。') +
    '临时副本只在本次编辑中保留，请在关闭前下载精修结果。';
  const controls = node('div', 'copy-controls');
  controls.hidden = true;
  const note = node('p', 'work-muted', '原图保持不变。静态副本去除拍摄信息，画面中的文字仍可见。实况和动画只取静态画面，精修输出为 SDR。');
  panel.append(heading, message, start, temporary, controls, note);
  stage.append(preview);
  preview.hidden = true;
  dialog.append(stage, panel);
  const intro = node('div', 'copy-intro', '副本建立后在这里预览');
  stage.append(intro);
  let image, folder, frame, busyNow = false;
  let state = { ...defaults };
  let history = [state], index = 0;
  const inputs = new Map();
  const dimensions = node('small', 'work-muted');
  const undo = button('撤销', () => restore(index - 1));
  const redo = button('重做', () => restore(index + 1));
  const original = button('对比原图', () => {
    original.setAttribute('aria-pressed', String(original.getAttribute('aria-pressed') !== 'true'));
    repaint();
  });
  const reset = button('重置', () => apply(defaults));
  const mirror = button('水平翻转', () => apply({ mirror: !state.mirror }));
  const save = button('另存精修 PNG', () => busy(exportImage));
  function row(...children) {
    const line = node('div', 'work-actions');
    line.append(...children);
    controls.append(line);
  }
  row(undo, redo, reset, original);
  row(button('左转', () => apply({ turn: (state.turn + 3) % 4 })),
    button('右转', () => apply({ turn: (state.turn + 1) % 4 })), mirror);
  const crop = node('select');
  crop.setAttribute('aria-label', '裁剪比例');
  for (const [title, value] of [['原比例', 'original'], ['正方形', 1], ['横幅 16∶9', 16/9],
    ['竖屏 9∶16', 9/16], ['横幅 4∶3', 4/3], ['竖幅 3∶4', 3/4]]) crop.add(new Option(title, value));
  crop.onchange = () => apply({ crop: crop.value, x: 0, y: 0 });
  row(crop, dimensions);
  row(button('自动增强', () => apply(autoTone(image, state))), button('重置调色', () => apply(tone)));
  for (const [key, title, min, max] of [
    ['zoom', '裁剪放大', 100, 300], ['x', '左右取景', -100, 100], ['y', '上下取景', -100, 100],
    ['light', '亮度', 20, 180], ['contrast', '对比度', 0, 200], ['color', '饱和度', 0, 200],
    ['shadows', '阴影', -100, 100], ['highlights', '高光', -100, 100], ['black', '黑点', -100, 100],
    ['temperature', '色温', -100, 100], ['tint', '色调', -100, 100], ['vibrance', '自然饱和度', -100, 100],
    ['vignette', '暗角', 0, 100], ['hue', '色相', -180, 180], ['warmth', '怀旧', 0, 100],
  ]) {
    const label = node('label', '', title);
    const input = node('input'), output = node('output');
    input.type = 'range';
    input.min = min;
    input.max = max;
    input.oninput = () => {
      original.setAttribute('aria-pressed', 'false');
      state = { ...state, [key]: input.valueAsNumber };
      output.textContent = input.value;
      repaint();
    };
    input.onchange = () => apply({});
    input.ondblclick = () => apply({ [key]: defaults[key] });
    label.append(input, output);
    controls.append(label);
    inputs.set(key, { input, output });
  }
  row(button('黑白', () => apply({ color: 0, warmth: 0 })), button('鲜明', () => apply({ contrast: 112, color: 122, warmth: 0 })),
    button('暖调', () => apply({ warmth: 24, color: 112 })));
  const paste = button('粘贴调色', () => apply(copiedTone));
  paste.disabled = !copiedTone;
  row(button('复制调色', () => {
    copiedTone = Object.fromEntries(Object.keys(tone).map(key => [key, state[key]]));
    paste.disabled = false;
    message.textContent = '调色参数已复制，可在本页的下一张副本上粘贴。';
  }), paste);
  const split = node('input');
  split.type = 'range';
  split.min = 0;
  split.max = 100;
  split.value = 0;
  split.setAttribute('aria-label', '左侧显示未调色副本的比例');
  split.oninput = () => {
    original.setAttribute('aria-pressed', 'false');
    repaint();
  };
  const footer = node('footer');
  footer.append(node('span', 'work-muted', '滑动对比 · 左侧未调色'), split, save);
  controls.append(node('small', 'work-muted', '放大后可拖动画面取景。双击滑杆可重置单项。'), footer);

  let drag;
  preview.addEventListener('pointerdown', event => {
    if (busyNow || drag || event.button !== 0 || original.getAttribute('aria-pressed') === 'true') return;
    const w = state.turn % 2 ? image.height : image.width;
    const h = state.turn % 2 ? image.width : image.height;
    const ratio = state.crop === 'original' ? w / h : Number(state.crop);
    const sw = Math.min(w, h * ratio) * 100 / state.zoom;
    const sh = Math.min(h, w / ratio) * 100 / state.zoom;
    const scale = Math.min(preview.clientWidth / sw, preview.clientHeight / sh);
    if (w - sw < 1 && h - sh < 1) return;
    drag = { id: event.pointerId, left: event.clientX, top: event.clientY,
      dx: (w - sw) * scale, dy: (h - sh) * scale, from: state };
    preview.setPointerCapture(event.pointerId);
  });
  preview.addEventListener('pointermove', event => {
    if (event.pointerId !== drag?.id) return;
    const offset = (start, delta, span) => span < 1 ? start :
      Math.max(-100, Math.min(100, Math.round(start - delta * 200 / span)));
    const x = offset(drag.from.x, event.clientX - drag.left, drag.dx);
    const y = offset(drag.from.y, event.clientY - drag.top, drag.dy);
    state = { ...state, x, y };
    for (const key of ['x', 'y']) {
      const { input, output } = inputs.get(key);
      input.value = output.textContent = state[key];
    }
    repaint();
  });
  preview.addEventListener('lostpointercapture', event => {
    if (event.pointerId !== drag?.id) return;
    if (state.x !== drag.from.x || state.y !== drag.from.y) apply({});
    drag = undefined;
  });

  function repaint() {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      const compare = original.getAttribute('aria-pressed') === 'true';
      dimensions.textContent = draw(preview, image, compare ? defaults : state, 1600).join(' × ');
      if (!compare && split.valueAsNumber) {
        const before = node('canvas');
        draw(before, image, { ...state, ...tone }, 1600);
        const ctx = preview.getContext('2d');
        const edge = Math.round(preview.width * split.valueAsNumber / 100);
        ctx.resetTransform();
        ctx.filter = 'none';
        ctx.clearRect(0, 0, edge, preview.height);
        ctx.drawImage(before, 0, 0, edge, preview.height, 0, 0, edge, preview.height);
        ctx.fillStyle = 'white';
        ctx.fillRect(edge, 0, 2, preview.height);
        before.width = before.height = 0;
      }
      original.textContent = compare ? '返回精修' : '对比原图';
      preview.classList.toggle('pannable', !compare && (state.zoom > 100 || state.crop !== 'original'));
      save.disabled = compare;
    });
  }
  function restore(to) {
    state = history[index = to];
    original.setAttribute('aria-pressed', 'false');
    undo.disabled = index === 0;
    redo.disabled = index === history.length - 1;
    mirror.setAttribute('aria-pressed', String(state.mirror));
    crop.value = state.crop;
    for (const [key, { input, output }] of inputs) input.value = output.textContent = state[key];
    repaint();
  }
  function apply(change) {
    history = history.slice(0, index + 1);
    history.push({ ...state, ...change });
    restore(history.length - 1);
  }
  async function busy(fn) {
    if (busyNow || drag) return;
    busyNow = true;
    controls.inert = temporary.disabled = start.disabled = true;
    try { await fn(); }
    catch (error) {
      if (!dialog.open) return;
      if (error.name === 'AbortError') message.textContent = '已取消。可以重新选择文件夹，或使用临时副本。';
      else if (error.name === 'NotAllowedError' || error.name === 'SecurityError') {
        if (image) {
          folder = null;
          save.textContent = '下载精修 PNG';
        }
        message.textContent = image ? '没有写入权限。调整已保留，可以下载精修 PNG。' :
          '无法写入该目录。可选择其他文件夹，或使用临时副本后下载。';
      } else message.textContent = error.message || '未能保存副本。';
    } finally {
      controls.inert = temporary.disabled = start.disabled = busyNow = false;
    }
  }
  function check() {
    if (!dialog.open || !valid()) throw new DOMException('已关闭', 'AbortError');
  }
  async function duplicate(persistent) {
    const root = persistent && await window.showDirectoryPicker({ id: 'photo-copies', mode: 'readwrite' });
    check();
    message.textContent = '正在建立静态副本…';
    const response = await fetch(mediaURL('/sanitized/' + item.sha256, { rating: route.rating }),
      { signal: controller.signal, cache: 'no-store' });
    if (!response.ok) throw new Error('无法读取原图，请确认文件仍在原位置。');
    const blob = await response.blob();
    check();
    folder = root && await root.getDirectoryHandle('照片副本-' + item.sha256.slice(0, 8) + '-' + crypto.randomUUID().slice(0, 8), { create: true });
    check();
    const file = folder ? await writeNew(folder, '初始副本.png', blob)
      : new File([blob], '初始副本.png', { type: 'image/png' });
    check();
    const bitmap = await createImageBitmap(file);
    if (!dialog.open || !valid()) { bitmap.close(); return; }
    image = bitmap;
    message.textContent = folder ? '初始副本已保存到 ' + folder.name : '临时副本已建立，关闭前请下载精修结果。';
    if (!folder) save.textContent = '下载精修 PNG';
    start.hidden = temporary.hidden = intro.hidden = true;
    controls.hidden = preview.hidden = false;
    restore(0);
    crop.focus();
  }
  async function exportImage() {
    check();
    if (original.getAttribute('aria-pressed') === 'true') return;
    message.textContent = '正在按裁剪尺寸保存…';
    const canvas = node('canvas');
    draw(canvas, image, state);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
    canvas.width = canvas.height = 0;
    if (!blob) throw new Error('图片过大，未保存精修结果。');
    check();
    const name = '精修-' + crypto.randomUUID().slice(0, 8) + '.png';
    if (!folder) {
      const link = node('a');
      const url = URL.createObjectURL(blob);
      link.href = url;
      link.download = name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      message.textContent = '已请求下载 ' + name + '，请在浏览器中确认保存。';
      return;
    }
    const file = await writeNew(folder, name, blob);
    message.textContent = '已保存到 ' + folder.name + ' / ' + file.name;
  }
  dialog.addEventListener('keydown', event => {
    event.stopPropagation();
    if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    if (!['z', 'y', 's'].includes(key)) return;
    event.preventDefault();
    if (!image || busyNow || drag || event.repeat) return;
    if (key === 's') save.click();
    else if (key === 'y' || event.shiftKey) redo.click();
    else undo.click();
  });
  dialog.addEventListener('close', () => {
    controller.abort();
    cancelAnimationFrame(frame);
    image?.close();
    dialog.remove();
    active = null;
  }, { once: true });
  document.body.append(dialog);
  dialog.showModal();
  (start.hidden ? temporary : start).focus();
}
