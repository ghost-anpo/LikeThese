import { api, thumbnail, url } from './api.js';
import { $, button, fileName, node, protectedItem, run } from './dom.js';
import { prefs, route } from './state.js';

export const root = $('tools-workbench');
export const titles = { insights: '查重', tasks: '图库状况', output: '导出', trash: '回收站' };
export const classifications = { all: '全部内容', categorized: '已分类', uncategorized: '未分类' };
export const post = (path, body) => api(path, { method: 'POST', body });
export const action = (label, fn, className = 'cap-btn') => button(label, () => run(fn), className);
export const get = (path, params, signal) => api(url(path, params), { signal });
export const active = (holder) => root.contains(holder) && route.view in titles;
export const note = (text) => node('p', 'work-muted', text);
export const scoped = (extra = {}) => ({ rating: route.rating, ...extra });

export function field(label, control) {
  const element = node('label', 'work-field');
  element.append(node('span', '', label), control);
  return element;
}

export function select(entries, initial) {
  const control = node('select');
  for (const [value, label] of Object.entries(entries)) control.add(new Option(label, value));
  if (initial != null) control.value = initial;
  return control;
}

export function input(type, placeholder = '') {
  const control = node('input');
  control.type = type;
  control.placeholder = placeholder;
  return control;
}

export function check(label) {
  const element = node('label', 'work-check');
  const control = input('checkbox');
  element.append(control, node('span', '', label));
  return [element, control];
}

export function box(title) {
  const element = node('section', 'work-card');
  element.append(node('h3', '', title));
  return element;
}

export function line(...children) {
  const row = node('div', 'work-actions');
  row.append(...children);
  return row;
}

export function cover(item) {
  const img = node('img', 'tool-thumb');
  img.src = thumbnail(item.sha256);
  img.alt = '';
  img.loading = 'lazy';
  img.classList.toggle('sensitive-thumb', protectedItem(item));
  return img;
}

export const safeName = (item) => prefs.shield && protectedItem(item) ? '已遮挡的图片' : fileName(item) || '图片';
export const albums = (config) => ({ '': '全部相册', ...Object.fromEntries((config.albums || []).map((album) => [
  album.path || album.name, album.name || album.path
])) });

export function duration(seconds) {
  if (seconds == null || !Number.isFinite(seconds)) return '—';
  if (seconds < 60) return seconds.toFixed(1) + ' 秒';
  const minutes = Math.floor(seconds / 60);
  const remainder = Math.floor(seconds % 60);
  return minutes < 60 ? minutes + ' 分 ' + remainder + ' 秒' :
    Math.floor(minutes / 60) + ' 时 ' + (minutes % 60) + ' 分';
}
