// 后台预处理: one switch in 界面设置. While on, the service slowly prepares thumbnails and 全景 tiles
// at the lowest priority, steps aside while a task runs, and stops within a second or two when off.
import { api } from './api.js';
import { $, run } from './dom.js';

const IDLE = '打开后用最低优先级慢慢做好缩略图和全景各档小图，浏览图片或运行任务时自动暂停，随时可以关。';

function describe(status) {
  if (status.state === 'stopping') return '正在停下…';
  if (!status.enabled) return IDLE;
  if (status.state === 'paused') return '正在浏览或运行任务，空闲后继续。';
  if (status.state === 'done') return '都做好了。有新图片时会接着做。';
  if (!status.total) return '正在看看还有什么要做…';
  const failed = status.failed ? `，${status.failed.toLocaleString()} 张读不了` : '';
  return `正在做${status.step}：${status.done.toLocaleString()} / ${status.total.toLocaleString()}${failed}`;
}

// 还没识别的图: counted as safe or as private until a model or the user rates them.
const UNRATED_NOTES = {
  visible: '还没分级的图当作安全显示，识别完按结果调整。',
  private: '还没分级的图当作私密：只在「全部」和「私密」里出现，展示保护会遮住，识别完按结果调整。'
};

function initUnrated() {
  const buttons = document.querySelectorAll('#unrated-seg [data-unrated]');
  const render = ({ unrated }) => {
    for (const control of buttons) {
      control.classList.toggle('active', control.dataset.unrated === unrated);
      control.setAttribute('aria-pressed', String(control.dataset.unrated === unrated));
    }
    $('unrated-note').textContent = UNRATED_NOTES[unrated];
  };
  for (const control of buttons) {
    control.addEventListener('click', () => run(async () => {
      if (control.classList.contains('active')) return;
      render(await api('/api/settings/unrated', { method: 'POST', body: { unrated: control.dataset.unrated } }));
      location.reload();
    }));
  }
  $('open-settings').addEventListener('click', () => run(async () => render(await api('/api/settings/unrated'))));
}

export function setAutomatic(key, enabled) {
  return api('/api/organize', { method: 'POST', body: { key, enabled } });
}

// Only poll while this library has pending work. Re-read the current view
// when a rating or OCR result changes which images the user may see.
export async function watchOrganizer(refresh) {
  let status = await api('/api/organize?watch=1');
  while (status.watch) {
    await new Promise(resolve => setTimeout(resolve, 5000));
    const next = await api('/api/organize?watch=1');
    if (next.privacyVersion !== status.privacyVersion) await refresh();
    status = next;
  }
}

function renderOrganizer({ settings, pending, running }) {
  const toggle = $('auto-organize');
  if (!toggle.disabled) toggle.checked = settings.enabled;
  $('organize-status').textContent = !settings.enabled ? '已切换到手动模式。'
    : running ? '正在后台整理，可在「图库状况」查看进度。'
    : pending ? '等待空闲后继续整理。' : '添加文件夹后，扫描完成就会自动安排识别。';
}

export function initBackground() {
  initUnrated();
  const badge = $('health-badge');
  async function updateBadge() {
    if (document.hidden) return;
    const { settings, watch, job } = await api('/api/organize');
    const progress = job?.progress;
    const label = job?.status === 'running'
      ? progress?.total ? Math.floor(100 * progress.current / progress.total) + '%' : '整理中'
      : !settings.enabled ? '暂停' : watch ? '等待' : job?.failed ? job.failed + ' 项'
      : job?.status === 'failed' ? '需处理' : job?.status === 'succeeded' ? '完成' : '';
    badge.hidden = !label;
    badge.textContent = label;
  }
  updateBadge().catch(() => {});
  setInterval(() => updateBadge().catch(() => {}), 5000);
  const automatic = $('auto-organize');
  automatic.addEventListener('change', () => run(async () => {
    automatic.disabled = true;
    try {
      renderOrganizer(await setAutomatic('enabled', automatic.checked));
    } catch (error) {
      automatic.checked = !automatic.checked;
      throw error;
    } finally {
      automatic.disabled = false;
    }
  }));
  const toggle = $('background-prep');
  const note = $('background-status');
  const panel = $('settings-panel');
  const render = (status) => {
    toggle.checked = status.enabled;
    note.textContent = describe(status);
    return status;
  };
  const refresh = () => Promise.all([api('/api/background').then(render), api('/api/organize').then(renderOrganizer)]);
  toggle.addEventListener('change', () => run(async () => {
    toggle.disabled = true;
    try {
      render(await api('/api/background', { method: 'POST', body: { enabled: toggle.checked } }));
    } catch (error) {
      toggle.checked = !toggle.checked;
      throw error;
    } finally {
      toggle.disabled = false;
    }
  }));
  $('open-settings').addEventListener('click', () => run(refresh));
  setInterval(() => {
    if (!panel.inert && document.visibilityState === 'visible') refresh().catch(() => {});
  }, 2000);
}
