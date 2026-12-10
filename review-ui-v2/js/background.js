// 后台预处理: one switch in 界面设置. While on, the service slowly prepares thumbnails and 全景 tiles
// at the lowest priority, steps aside while a task runs, and stops within a second or two when off.
import { api } from './api.js';
import { $, run } from './dom.js';

const IDLE = '打开后用最低优先级慢慢做好缩略图和全景各档小图，有任务在跑时自动让开，随时可以关。';

function describe(status) {
  if (status.state === 'stopping') return '正在停下…';
  if (!status.enabled) return IDLE;
  if (status.state === 'paused') return '有任务在跑，先让一让，跑完接着做。';
  if (status.state === 'done') return '都做好了。有新图片时会接着做。';
  if (!status.total) return '正在看看还有什么要做…';
  const failed = status.failed ? `，${status.failed.toLocaleString()} 张读不了` : '';
  return `正在做${status.step}：${status.done.toLocaleString()} / ${status.total.toLocaleString()}${failed}`;
}

export function initBackground() {
  const toggle = $('background-prep');
  const note = $('background-status');
  const panel = $('settings-panel');
  const render = (status) => {
    toggle.checked = status.enabled;
    note.textContent = describe(status);
    return status;
  };
  const refresh = () => api('/api/background').then(render);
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
