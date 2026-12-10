export const $ = (id) => document.getElementById(id);

export function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text != null) element.textContent = text;
  return element;
}

export function button(text, action, className = 'cap-btn') {
  const element = node('button', className, text);
  element.type = 'button';
  element.addEventListener('click', action);
  return element;
}

export function toggle(selector, key, active) {
  document.querySelectorAll(selector).forEach((element) => {
    const selected = element.dataset[key] === active;
    element.classList.toggle('active', selected);
    element.setAttribute('aria-pressed', String(selected));
  });
}

export function fileName(item) {
  return (item.name || item.paths?.[0] || item.relativePath || '').split('/').at(-1);
}

export function ocrClue(item) {
  return Boolean(item.ocrPrivacy ?? (item.projection?.sources?.ocrPrivacy?.length ||
    item.projection?.sources?.ocrPrivacyClues?.length));
}

export function protectedItem(item) {
  const rating = item.visualRating || item.rating;
  if (rating) return rating !== 'safe' || ocrClue(item);
  const manual = item.manualPrivacy;
  return ocrClue(item) || ['nsfw', 'private_self'].includes(manual) ||
    (!manual && (item.projection?.projectedSensitivity === 'adult' || item.model?.sensitivity === 'adult'));
}

const toastTimers = new WeakMap();
export function toast(message, action) {
  const target = $($('viewer')?.open ? 'viewer-toast' : 'toast');
  target.textContent = message;
  if (action) target.append(button(action.label, () => run(action.operation), 'toast-action'));
  target.classList.add('show');
  clearTimeout(toastTimers.get(target));
  toastTimers.set(target, setTimeout(() => {
    target.classList.remove('show');
    target.replaceChildren();
  }, action ? 10000 : 2800));
}

export async function run(operation) {
  try { return await operation(); } catch (error) { toast(error.message); }
}
