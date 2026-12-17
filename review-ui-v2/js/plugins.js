import { api } from './api.js';
import { setAutomatic } from './background.js';
import { $, button, node, run, toast } from './dom.js';

export function copyText(label, text) {
  return button(label, async () => {
    try {
      await navigator.clipboard.writeText(text);
      toast('已复制');
    } catch {
      toast('未获得剪贴板权限，请手动选择文字复制');
    }
  }, 'cap-btn');
}

export function installHelp(plugin, environment) {
  const details = node('details', 'install-help');
  const windows = environment.platform === 'win32';
  const launcher = windows ? '.\\start.cmd' : 'bash start.command';
  const command = launcher + ' plugin install ' + plugin.id;
  details.append(node('summary', '', '安装方法'));
  if (!/^[a-z0-9][a-z0-9_-]*$/i.test(plugin.id)) {
    details.append(node('p', '', '请参照此插件的本地安装说明。'));
    return details;
  }
  if (plugin.gated) {
    const link = node('a', '', '在模型页同意许可');
    link.href = plugin.licenseUrl;
    link.target = '_blank';
    link.rel = 'noreferrer';
    details.append(link, node('p', '', '需要登录时，按安装提示在' + (windows ? ' WSL Ubuntu ' : '终端') + '中登录，再重跑安装命令。'));
  }
  details.append(node('p', '', windows ? '在项目目录打开 PowerShell。需要 WSL Ubuntu。' : '在项目目录打开终端。'),
    node('code', '', command), copyText('复制安装命令', command), copyText('只复制预演命令', command + ' --dry-run'));
  if (environment.requiresWsl) {
    details.append(node('p', '', '等待任务结束，依次运行以下命令以启用识别。'),
      node('code', '', '.\\start.cmd stop'), node('code', '', '.\\start.cmd --wsl-workers'));
  }
  details.append(node('p', '', '安装约 20 秒后刷新页面，在「设置 → 分析插件」确认已启用。'));
  return details;
}

export function initPlugins(refreshCurrent) {
  const settings = $('models-settings');
  const container = $('model-groups');
  let environment;
  let groups = [];
  let automatic;
  let saving = false;

  async function save(group, ids) {
    saving = true;
    container.inert = true;
    try {
      const result = await api('/api/plugins/active', {
        method: 'POST', body: { capability: group.capability, ids }
      });
      for (const plugin of group.plugins) plugin.active = result.ids.includes(plugin.id);
      await refreshCurrent(group.capability);
    } finally {
      saving = false;
      container.inert = false;
      render();
    }
  }

  function render() {
    container.replaceChildren();
    for (const group of groups) {
      const rating = group.capability === 'rating';
      const selectable = rating || group.plugins.length > 1;
      const selected = group.plugins.filter((plugin) => plugin.active).map((plugin) => plugin.id);
      const section = node('section', 'setting-row');
      section.append(node('h4', 'setting-label', group.name));
      for (const plugin of group.plugins) {
        const row = node(selectable ? 'label' : 'div', 'setting-toggle');
        const title = node('span', '', plugin.name);
        if (plugin.recommended) title.append(' ', node('small', 'badge-pill', '推荐'));
        const state = node('span', '', plugin.installed ? '已装好' : '没装');
        row.append(title, state);
        if (selectable) {
          const input = node('input');
          input.type = rating ? 'checkbox' : 'radio';
          input.name = group.capability;
          input.checked = plugin.active;
          input.disabled = (!plugin.installed && !plugin.active) || (rating && plugin.active && selected.length === 1);
          input.addEventListener('change', () => {
            const ids = !rating ? [plugin.id] : input.checked ? [...selected, plugin.id]
              : selected.filter((id) => id !== plugin.id);
            run(() => save(group, ids));
          });
          row.append(input);
        }
        section.append(row);
        if (!plugin.installed) section.append(installHelp(plugin, environment));
      }
      if (rating) section.append(node('p', 'setting-note', '勾了几个，就取其中最严的判断。'));
      if (selected.length) {
        const label = node('label', 'setting-toggle');
        const control = node('input');
        control.type = 'checkbox';
        control.checked = automatic[group.capability];
        control.addEventListener('change', () => run(async () => {
          control.disabled = true;
          try {
            automatic = (await setAutomatic(group.capability, control.checked)).settings;
          } catch (error) {
            control.checked = !control.checked;
            throw error;
          } finally {
            control.disabled = false;
          }
        }));
        label.append(node('span', '', group.capability === 'faces' ? '自动检测人脸并聚类' : '参与自动整理'), control);
        section.append(label);
      }
      container.append(section);
    }
  }

  const load = async () => {
    if (!settings.open || saving) return;
    const [result, organizer] = await Promise.all([api('/api/plugins'), api('/api/organize')]);
    if (saving) return;
    automatic = organizer.settings;
    environment = result;
    groups = result.groups;
    render();
  };
  settings.addEventListener('toggle', () => run(load));
  $('open-settings').addEventListener('click', () => run(load));
}
