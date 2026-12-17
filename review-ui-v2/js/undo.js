import { toast } from './dom.js';

// Reserve the position before the request. Late responses cannot reorder user actions.
// Never guess a previous action from a different session or a partial history list.
const stack = [];
let running = false;

export function beginAction(label) {
  const entry = { label };
  stack.push(entry);
  if (stack.length > 30) stack.shift();
  return entry;
}

export function cancelAction(entry) {
  const index = stack.indexOf(entry);
  if (index >= 0) stack.splice(index, 1);
}

export function stopUndo(label) {
  stack.length = 0;
  beginAction(label);
}

export async function undoLast(expected) {
  if (running) return;
  const entry = stack.at(-1);
  if (expected && entry !== expected) return toast('之后还有其他操作，请在操作历史中核对');
  if (!entry) return toast('本页没有可撤回的操作，可查看操作历史');
  if (!entry.undo) return toast(entry.label);
  running = true;
  try {
    await entry.undo();
    cancelAction(entry);
  } finally {
    running = false;
  }
}

export function undoButton(entry) {
  return { label: '撤回', operation: () => undoLast(entry) };
}
