import { api } from './api.js';
import { button, node, run, toast } from './dom.js';
import { assetSize } from './metadata.js';
import { route } from './state.js';
import { assetChanges } from './trash.js';
import { beginAction, undoButton } from './undo.js';

const post = (path, body) => api(path, { method: 'POST', body });

export function folderOutput(selected, move, transfer) {
  const ids = [...selected];
  if (!ids.length) return;
  const dialog = node('dialog', 'maintenance-dialog transfer-dialog');
  const heading = node('h2', '', (move ? '移动到文件夹' : '导出副本') + ' · 本次 ' + ids.length + ' 张');
  dialog.setAttribute('aria-label', heading.textContent);
  const path = node('input');
  path.placeholder = '粘贴图库外的文件夹路径，可填写新目录';
  path.autocomplete = 'off';
  const field = node('label', 'work-field');
  field.append('目标文件夹', path);
  const where = node('label', 'transfer-choice');
  const keep = node('input');
  keep.type = 'checkbox';
  where.append(keep, ' 保留来源目录');
  const controls = node('div', 'library-form');
  controls.append(field);
  if (move) {
    controls.append(where, button('移到其他图库…', () => {
      dialog.close();
      run(() => transfer({ selected: ids }));
    }, 'cap-btn'));
  }
  const description = node('p', 'work-muted', move
    ? '不添加图库。校验目标后将来源文件移入回收站。还原时保留目标文件。原文件可能含定位信息。'
    : '保留原件和来源目录，不添加图库。副本包含原文件的拍摄信息，可能含 GPS。');
  const status = node('p', 'work-muted');
  status.setAttribute('role', 'status');
  const footer = node('footer', 'work-actions transfer-footer');
  const cancel = button('取消', () => dialog.close(), 'cap-btn');
  const preview = button('预览', () => run(() => proceed(false)), 'cap-btn plan-preview');
  const submit = button('', () => run(() => proceed(true)), 'cap-btn primary');
  footer.append(preview, cancel, submit);
  dialog.append(heading, controls, description, status, footer);
  document.body.append(dialog);
  let plan, pending = false, executing = false;
  const limit = move ? 1000 : 10000;
  function reset() {
    plan = null;
    submit.hidden = true;
    preview.disabled = ids.length > limit;
    status.textContent = preview.disabled ? '本次最多处理 ' + limit + ' 张，请缩小选择范围。' : '';
  }
  reset();
  controls.addEventListener('input', reset);
  dialog.addEventListener('cancel', event => { if (executing) event.preventDefault(); });
  dialog.addEventListener('close', () => dialog.remove(), { once: true });
  path.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.isComposing && !plan) preview.click();
  });
  dialog.showModal();
  path.focus();

  async function proceed(execute) {
    if (pending || execute !== Boolean(plan) || ids.length > limit) return;
    if (!path.value.trim()) {
      status.textContent = '请填写目标文件夹';
      path.focus();
      return;
    }
    const body = { target: path.value.trim(), sha256s: ids, rating: route.rating,
      placement: keep.checked ? 'keep' : 'flat', scope: 'active' };
    pending = controls.inert = preview.disabled = submit.disabled = true;
    executing = cancel.disabled = execute;
    try {
      if (!execute) {
        status.textContent = '正在核对来源和目标…';
        plan = await post(move ? '/api/folder-move/preview' : '/api/output/plan', body);
        const ready = move ? plan.ready : plan.readyCount;
        status.textContent = move
          ? '将移动 ' + plan.contents + ' 张，共 ' + ready + ' 个文件，复用 ' + plan.reused +
            ' 个相同文件。跳过重名冲突 ' + plan.conflicts + ' 张、实况配对 ' + plan.live + ' 项。'
          : '可复制 ' + ready + ' 项（' + assetSize({ sizeBytes: plan.bytes }) + '），已有相同内容 ' +
            plan.counts.skip_identical + ' 项，冲突 ' + plan.counts.conflict + ' 项，缺失或路径不可用 ' +
            (plan.counts.missing + plan.counts.unsafe) + ' 项。';
        if (!move && plan.total < ids.length) {
          status.textContent += '另有 ' + (ids.length - plan.total) + ' 张已不在可导出范围内。';
        }
        if (!ready) { plan = null; return; }
        submit.hidden = false;
        submit.textContent = (move ? '移动 ' : '复制 ') + ready + ' 个文件';
        return;
      }
      status.textContent = move ? '正在复制、校验并移出…' : '正在复制…';
      if (!move) {
        const result = await post('/api/output/execute', { planId: plan.planId });
        status.textContent = '已复制 ' + result.copied + ' 项，跳过 ' + result.skipped +
          ' 项，拦下 ' + result.blocked + ' 项，失败 ' + result.failed + ' 项。清单 · ' + result.manifestDisplay;
        preview.hidden = submit.hidden = true;
        cancel.textContent = '关闭';
        return;
      }
      const entry = beginAction('请在回收站核对外移文件');
      const done = await post('/api/folder-move/execute', { ...body, confirm: true, planId: plan.planId });
      dialog.close();
      assetChanges.dispatchEvent(new CustomEvent('changed', { detail: { removed: done.errors.length ? null : done.removed } }));
      if (!done.errors.length && done.trashIds.length <= 1000) {
        entry.undo = async () => {
          const result = await post('/api/trash/restore', { ids: done.trashIds });
          assetChanges.dispatchEvent(new Event('changed'));
          toast('已还原 ' + result.updated + ' 个来源文件，目标文件保留' +
            (result.errors.length ? '，部分未完成，请查看回收站' : ''));
        };
      }
      toast('已移出 ' + done.updated + ' 个文件到 ' + done.target +
        (done.errors.length ? '，部分未完成，请查看回收站' : ''),
        entry.undo ? undoButton(entry) : undefined);
    } catch (error) {
      reset();
      status.textContent = error.message + (executing ? '。请核对目标文件后重新预览。' : '');
    } finally {
      pending = executing = cancel.disabled = false;
      controls.inert = preview.hidden;
      preview.disabled = Boolean(plan) || ids.length > limit;
      submit.disabled = !plan;
    }
  }
}
