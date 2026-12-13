export function imageZoom(stage, label, fitButton, actualButton) {
  let picture;
  let scale = 1;
  let x = 0;
  let y = 0;
  let fitted = true;
  let drag;
  let originalSide = 0;
  let pendingView;

  function dimensions() {
    const width = picture.naturalWidth;
    const height = picture.naturalHeight;
    const factor = Math.max(1, originalSide / Math.max(width, height));
    return [width * factor, height * factor];
  }

  function fitScale() {
    const width = stage.clientWidth;
    const height = stage.clientHeight;
    if (!picture?.naturalWidth || !width || !height) return 1;
    const [imageWidth, imageHeight] = dimensions();
    return Math.min(width / imageWidth, height / imageHeight, 1);
  }

  function paint() {
    if (!picture?.naturalWidth) {
      label.textContent = '';
      fitButton.hidden = actualButton.hidden = true;
      return;
    }
    if (pendingView) {
      const [w, h] = dimensions();
      fitted = false;
      scale = Math.min(8, fitScale() * pendingView.factor);
      x = pendingView.x * w * scale;
      y = pendingView.y * h * scale;
      pendingView = undefined;
    }
    if (fitted) scale = fitScale();
    const [width, height] = dimensions();
    const horizontal = Math.max(0, (width * scale - stage.clientWidth) / 2);
    const vertical = Math.max(0, (height * scale - stage.clientHeight) / 2);
    x = Math.min(horizontal, Math.max(-horizontal, x));
    y = Math.min(vertical, Math.max(-vertical, y));
    picture.style.width = width + 'px';
    picture.style.height = height + 'px';
    picture.style.transform = 'translate(-50%, -50%) translate(' + x + 'px, ' + y + 'px) scale(' + scale + ')';
    picture.classList.toggle('zoomed', Boolean(horizontal || vertical));
    label.textContent = Math.round(scale * 100) + '%';
    fitButton.hidden = actualButton.hidden = false;
    fitButton.setAttribute('aria-pressed', String(fitted));
    actualButton.setAttribute('aria-pressed', String(!fitted && Math.abs(scale - 1) < 0.001));
  }

  function fit() {
    fitted = true;
    x = y = 0;
    paint();
  }

  function actual() {
    fitted = false;
    scale = 1;
    x = y = 0;
    paint();
  }

  function wheel(event) {
    if (!picture?.naturalWidth || event.ctrlKey || !event.deltaY) return;
    event.preventDefault();
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? stage.clientHeight : 1;
    const delta = Math.min(150, Math.max(-150, event.deltaY * unit));
    const rect = stage.getBoundingClientRect();
    const pointX = event.clientX - rect.left - rect.width / 2;
    const pointY = event.clientY - rect.top - rect.height / 2;
    rescale(scale * Math.exp(-delta / 300), pointX, pointY);
  }

  function rescale(value, pointX = 0, pointY = 0) {
    if (!picture?.naturalWidth) return;
    pendingView = undefined;
    const previous = scale;
    const next = Math.min(8, Math.max(fitScale(), value));
    fitted = next <= fitScale();
    scale = next;
    x = pointX - (pointX - x) * next / previous;
    y = pointY - (pointY - y) * next / previous;
    paint();
  }

  function pointerDown(event) {
    if (event.target !== picture || event.button !== 0 || !picture.classList.contains('zoomed')) return;
    drag = { id: event.pointerId, x: event.clientX - x, y: event.clientY - y,
      startX: event.clientX, startY: event.clientY };
  }

  function pointerMove(event) {
    if (drag?.id !== event.pointerId) return;
    if (!stage.hasPointerCapture(event.pointerId)) {
      if (Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 4) return;
      stage.setPointerCapture(event.pointerId);
      stage.classList.add('panning');
    }
    x = event.clientX - drag.x;
    y = event.clientY - drag.y;
    paint();
  }

  function clearDrag() {
    drag = null;
    stage.classList.remove('panning');
  }

  stage.addEventListener('wheel', wheel, { passive: false });
  stage.addEventListener('dblclick', (event) => {
    if (event.target !== picture || !picture.naturalWidth) return;
    if (!fitted) return fit();
    const rect = stage.getBoundingClientRect();
    rescale(scale < 1 ? 1 : 2, event.clientX - rect.left - rect.width / 2,
      event.clientY - rect.top - rect.height / 2);
  });
  stage.addEventListener('pointerdown', pointerDown);
  stage.addEventListener('pointermove', pointerMove);
  stage.addEventListener('pointerup', clearDrag);
  stage.addEventListener('pointercancel', clearDrag);
  stage.addEventListener('lostpointercapture', clearDrag);
  fitButton.addEventListener('click', fit);
  actualButton.addEventListener('click', actual);
  new ResizeObserver(paint).observe(stage);

  function bindPicture(element) {
    picture = element;
    if (element) {
      element.draggable = false;
      element.classList.add('viewer-zoomable');
      element.addEventListener('load', () => { if (picture === element) paint(); });
    }
    paint();
  }

  return {
    fit, actual, step: factor => rescale(scale * factor),
    isFitted: () => fitted,
    snapshot() {
      if (pendingView) return pendingView;
      if (fitted || !picture?.naturalWidth) return;
      const [w, h] = dimensions();
      return { x: x / (w * scale), y: y / (h * scale), factor: scale / fitScale() };
    },
    set(element, fullSide = 0, view) {
      pendingView = view;
      clearDrag();
      originalSide = fullSide;
      fitted = true;
      x = y = 0;
      bindPicture(element);
    },
    updateSize(fullSide) {
      pendingView = this.snapshot();
      originalSide = fullSide;
      paint();
    },
    replace(element) {
      pendingView = this.snapshot();
      originalSide = 0;
      bindPicture(element);
    }
  };
}


export function comparisonPlacement(width, height, viewWidth, viewHeight, zoom, centerX, centerY) {
  const scale = Math.min(viewWidth / width, viewHeight / height, 1) * zoom;
  const scaledWidth = width * scale;
  const scaledHeight = height * scale;
  const limitX = Math.max(0, (scaledWidth - viewWidth) / 2);
  const limitY = Math.max(0, (scaledHeight - viewHeight) / 2);
  return {
    width: scaledWidth, height: scaledHeight,
    x: Math.max(-limitX, Math.min(limitX, centerX * scaledWidth)),
    y: Math.max(-limitY, Math.min(limitY, centerY * scaledHeight))
  };
}
