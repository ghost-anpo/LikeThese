import { bindContextMenu } from './context-menu.js';
import { api, cancel, latest, mediaURL, thumbnail, url } from './api.js';
import { $, button, node, run, toast } from './dom.js';
import { navigate, prefs, route, types } from './state.js';

let payload;
let coverQueue = Promise.resolve();
const covers = new Map();
const requestedCovers = new Set();

function open(values) {
  navigate({ view: 'gallery', ...values }, { clean: true, fromLobby: true });
}

function image(source) {
  const element = node('img');
  element.src = source;
  element.alt = '';
  element.loading = 'lazy';
  return element;
}

function tiles(id, entries) {
  $(id).replaceChildren(...entries.map((entry) => {
    const tile = button('', () => open(entry.scope), 'album-tile');
    bindContextMenu(tile, () => [['进入画布', () => open(entry.scope)]]);
    if (entry.coverSha256 && (!entry.coverSensitive || !prefs.shield)) tile.append(image(thumbnail(entry.coverSha256)));
    const caption = node('span', 'album-meta');
    caption.append(node('strong', entry.place ? 'location-name' : '', entry.name));
    if (entry.count != null) caption.append(node('span', '', entry.count + ' 项'));
    tile.append(caption);
    return tile;
  }));
}

const placeholder = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="3"/><path d="M5 20a7 7 0 0 1 14 0"/></svg>';

function personCard(person) {
  const card = node('article', 'person-card');
  const enter = () => open({ person: String(person.id), title: person.name });
  const face = button('', enter, 'person-open');
  const avatar = node('span', 'person-avatar');
  const protectedFace = prefs.shield && person.coverSensitive;
  if (!protectedFace && (person.coverUrl || person.coverSha256)) {
    const photo = image(person.coverUrl ? mediaURL(person.coverUrl) : thumbnail(person.coverSha256));
    photo.classList.toggle('person-photo', !person.coverUrl);
    photo.addEventListener('error', () => {
      if (person.coverSha256 && person.coverUrl && !photo.classList.contains('person-photo')) {
        photo.classList.add('person-photo');
        photo.src = thumbnail(person.coverSha256);
      } else avatar.innerHTML = placeholder;
    });
    avatar.append(photo);
  } else avatar.innerHTML = placeholder;
  face.append(avatar, node('strong', 'person-name', person.name), node('span', 'work-muted', person.photoCount + ' 张照片'));
  const actions = node('span', 'person-actions');
  const menuActions = [['进入画布', enter]];
  let saving = false;
  function add(label, action, values) {
    const update = async () => {
      if (saving) return;
      const body = values();
      if (!body) return;
      saving = true;
      for (const actionButton of actions.children) actionButton.disabled = true;
      try {
        const saved = await api('/api/people/' + person.id + '/' + action, { method: 'POST', body });
        Object.assign(person, saved);
        if (route.view === 'people') renderPeople(payload?.clusters || []);
      } finally {
        saving = false;
        for (const actionButton of actions.children) actionButton.disabled = false;
      }
    };
    menuActions.push([label, update]);
    actions.append(button(label, () => run(update), 'cap-btn'));
  }
  if (person.isHidden) add('恢复显示', 'hide', () => ({ hidden: false }));
  else {
    add(person.isPinned ? '取消置顶' : '置顶', 'pin', () => ({ pinned: !person.isPinned }));
    add('重命名', 'rename', () => {
      const name = prompt('人物名称', person.name)?.trim();
      return name && name !== person.name ? { name } : null;
    });
    add('隐藏', 'hide', () => ({ hidden: true }));
  }
  bindContextMenu(card, () => menuActions);
  card.append(face, actions);
  return card;
}

function renderPeople(people) {
  const pinned = people.filter((person) => person.isPinned && !person.isHidden);
  const other = people.filter((person) => !person.isPinned && !person.isHidden);
  const hidden = people.filter((person) => person.isHidden);
  $('people-grid').replaceChildren(...pinned.map(personCard));
  if (!pinned.length) $('people-grid').append(node('p', 'work-muted', '暂无置顶人物'));
  $('people-other-title').textContent = '未标记人物 · ' + other.length;
  $('people-hidden-title').textContent = '已隐藏人物 · ' + hidden.length;
  $('people-other').replaceChildren(...other.map(personCard));
  $('people-hidden').replaceChildren(...hidden.map(personCard));
}

function paintCover(tile, cover) {
  if (!cover?.coverSha256 || tile.querySelector('img')) return;
  const photo = image(thumbnail(cover.coverSha256));
  photo.addEventListener('error', () => { photo.remove(); tile.classList.remove('has-cover'); });
  tile.prepend(photo);
  tile.classList.add('has-cover');
}

const coverObserver = new IntersectionObserver((entries) => {
  for (const { isIntersecting, target } of entries) {
    if (!isIntersecting) continue;
    coverObserver.unobserve(target);
    const id = target.dataset.collection;
    if (requestedCovers.has(id)) continue;
    requestedCovers.add(id);
    coverQueue = coverQueue.then(async () => {
      if (route.view !== 'albums' || !document.querySelector('[data-collection="' + id + '"]')) return;
      const result = await api('/api/smart-collections/' + id + '/cover');
      covers.set(id, result);
      const tile = document.querySelector('[data-collection="' + id + '"]');
      if (tile) paintCover(tile, result);
    }).catch(() => { /* Keep the styled text tile when semantic search is unavailable. */ })
      .finally(() => requestedCovers.delete(id));
  }
}, { root: $('canvas-wrap'), rootMargin: '120px' });

function renderCollections(collections) {
  coverObserver.disconnect();
  $('lobby-smart').replaceChildren(...collections.map((entry) => {
    const wrap = node('article', 'smart-card');
    const enter = () => open({ collection: String(entry.id), title: entry.name });
    const tile = button('', enter, 'smart-tile');
    bindContextMenu(tile, () => [['进入画布', enter]]);
    tile.dataset.collection = entry.id;
    tile.append(node('strong', '', entry.name));
    if (covers.has(String(entry.id))) paintCover(tile, covers.get(String(entry.id)));
    else coverObserver.observe(tile);
    const remove = button('删除', () => run(async () => {
      if (!confirm('删除智能主题「' + entry.name + '」？')) return;
      await api('/api/smart-collections/' + entry.id, { method: 'DELETE' });
      covers.delete(String(entry.id));
      if (route.view === 'albums') {
        payload.collections = payload.collections.filter((item) => item.id !== entry.id);
        renderCollections(payload.collections);
      }
    }), 'cap-btn smart-remove');
    wrap.append(tile, remove);
    return wrap;
  }));
}

export function initLobby() {
  const dialog = $('smart-dialog');
  const form = $('smart-form');
  $('smart-create').addEventListener('click', () => { form.reset(); dialog.showModal(); });
  $('smart-cancel').addEventListener('click', () => dialog.close());
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const name = $('smart-name').value.trim();
    const queryText = $('smart-query').value.trim();
    if (!name || !queryText) return toast('请填写主题名称和画面描述');
    const submit = form.querySelector('[type="submit"]');
    submit.disabled = true;
    run(async () => {
      try {
        const { collection } = await api('/api/smart-collections', { method: 'POST', body: { name, queryText } });
        dialog.close();
        if (route.view === 'albums' && payload) {
          payload.collections = [...payload.collections.filter((item) => item.id !== collection.id), collection];
          renderCollections(payload.collections);
        }
      } finally { submit.disabled = false; }
    });
  });
}

function render() {
  if (!payload) return;
  if (payload.clusters) return renderPeople(payload.clusters);
  const { categories, collections, places, events } = payload;
  tiles('lobby-categories', categories.map((entry) => ({
    ...entry, name: entry.label, scope: { album: entry.key, media: entry.video ? 'video' : '', title: entry.label }
  })));
  renderCollections(collections);
  tiles('lobby-places', places.map((entry) => ({
    ...entry, name: entry.locationLabel, place: true,
    scope: { placeAlbum: entry.locationLabel, title: entry.locationLabel }
  })));
  tiles('lobby-events', events.map((entry) => ({
    ...entry, name: entry.title, place: true, scope: { event: entry.id, title: entry.title }
  })));
}

export function leaveLobby() {
  cancel('lobby');
  coverObserver.disconnect();
  payload = null;
}

export async function loadLobby(position = {}) {
  leaveLobby();
  for (const id of ['lobby-categories', 'lobby-smart', 'lobby-places', 'lobby-events', 'people-grid', 'people-other', 'people-hidden']) $(id).replaceChildren();
  const { view, rating } = route;
  const get = (path, signal, scope = true) => api(url(path, scope ? { rating } : {}), { signal });
  const data = await latest('lobby', async (signal) => {
    if (view === 'people') return api(peopleURL(rating), { signal });
    const [albums, smart, places, events, videos] = await Promise.all([
      get('/api/albums', signal), get('/api/smart-collections', signal, false),
      get('/api/places', signal), get('/api/events', signal),
      api(url('/api/gallery', { rating, classification: 'all', mediaKind: 'video', limit: 1 }), { signal })
    ]);
    const all = (albums.categories || []).filter((entry) => entry.count);
    const categories = ['photo', 'screenshot', 'artwork'].flatMap((key) => all.filter((entry) => entry.key === key));
    if (videos.total) categories.push({
      key: '', label: types.video, count: videos.total, coverSha256: videos.items[0]?.sha256,
      coverSensitive: videos.items[0]?.visualRating !== 'safe' || videos.items[0]?.ocrPrivacy, video: true
    });
    categories.push(...all.filter((entry) => !categories.includes(entry)));
    return { categories, collections: smart.collections || [], places: places.places || [], events: events.events || [] };
  });
  if (!data) return;
  payload = data;
  render();
  $('canvas-wrap').scrollTop = position.scroll || 0;
}

function peopleURL(rating) {
  return url('/api/people', { rating, includeIllustrated: $('people-show-illustrated').checked ? '1' : '' });
}

$('people-show-illustrated').addEventListener('change', () => run(async () => {
  if (route.view !== 'people') return;
  const rating = route.rating;
  const result = await latest('lobby', (signal) => api(peopleURL(rating), { signal }));
  if (!result || route.view !== 'people' || route.rating !== rating) return;
  payload = result;
  render();
}));

export function syncLobbyPrivacy() {
  render();
}
