import { bindContextMenu } from './context-menu.js';
import { api, cancel, latest, mediaURL, thumbnail, url } from './api.js';
import { $, button, node, run, toast } from './dom.js';
import { collectionParams, navigate, prefs, route, types } from './state.js';

let payload;
let coverSession;
const covers = new Map();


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
    bindContextMenu(tile, () => [['在图库中查看', () => open(entry.scope)]]);
    if (entry.coverSha256 && (!entry.coverSensitive || !prefs.shield)) tile.append(image(thumbnail(entry.coverSha256)));
    const caption = node('span', 'album-meta');
    caption.append(node('strong', '', entry.place && prefs.shield ? '地点已遮挡' : entry.name));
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
  const menuActions = [['在图库中查看', enter]];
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

function requestCovers(ids) {
  const session = coverSession;
  if (!session) return;
  const missing = ids.filter(id => !covers.has(id) && !session.pending.has(id));
  for (const id of missing) session.pending.add(id);
  for (let start = 0; start < missing.length; start += 32) {
    const batch = missing.slice(start, start + 32);
    const fetchBatch = async (ids, cached) => {
      const results = await api(url('/api/smart-collections/covers', { ids: ids.join(','), cached }),
        { signal: session.controller.signal });
      if (session !== coverSession) return;
      for (const [id, cover] of Object.entries(results)) {
        covers.set(id, cover);
        const tile = $('lobby-smart').querySelector('[data-collection="' + id + '"]');
        if (tile) paintCover(tile, cover);
      }
      if (cached) {
        const rest = ids.filter(id => !results[id]);
        if (rest.length) await fetchBatch(rest, 0);
      }
    };
    fetchBatch(batch, 1).catch(() => { /* Albums stay accessible by name when the index is offline. */ })
      .finally(() => batch.forEach(id => session.pending.delete(id)));
  }
}

const coverObserver = new IntersectionObserver(entries => {
  const ids = [];
  for (const { isIntersecting, target } of entries) {
    if (!isIntersecting || !target.isConnected) continue;
    coverObserver.unobserve(target);
    ids.push(target.dataset.collection);
  }
  requestCovers(ids);
}, { root: $('canvas-wrap'), rootMargin: '120px' });

// Keep only intent in the browser. Responses belong to the server cache,
// which checks data_version again on navigation.
const lobbyScope = () => {
  const params = new URLSearchParams(location.search);
  return JSON.stringify([params.get('library'), params.get('sub'), route.rating]);
};
let warmedLobby;
export function prepareLobby() {
  const scope = lobbyScope();
  const eligible = () => warmedLobby !== scope && !document.hidden && route.view === 'gallery' &&
    route.rating === 'safe' && scope === lobbyScope() && $('library-trigger').dataset.empty !== 'true';
  if (!eligible()) return;
  setTimeout(async () => {
    if (!eligible()) return;
    warmedLobby = scope;
    try {
      await api(url('/api/albums', { rating: route.rating }));
      if (document.hidden || scope !== lobbyScope() || route.view !== 'gallery') return;
      const { collections } = await api('/api/smart-collections');
      const first = collections.find(item => !item.patternMode);
      if (first && !document.hidden && scope === lobbyScope() && route.view === 'gallery') {
        await warmCollection(first.id);
      }
    } catch { if (warmedLobby === scope) warmedLobby = undefined; }
  }, 900);
}

const warming = new Set();
async function warmCollection(id) {
  const key = lobbyScope() + ':' + id;
  if (warming.has(key) || warming.size >= 2 || (prefs.justified && prefs.fit !== 'cover')) return;
  warming.add(key);
  try {
    await api(url('/api/gallery/overview', collectionParams(String(id))));
  } catch { /* Navigation reports persistent errors. */ }
  finally { warming.delete(key); }
}

function warmOnHover(tile, id) {
  let timer;
  tile.addEventListener('pointerenter', event => {
    if (event.pointerType === 'mouse') timer = setTimeout(() => {
      if (tile.isConnected) warmCollection(id);
    }, 95);
  });
  tile.addEventListener('pointerleave', () => clearTimeout(timer));
}

function renderCollections(collections) {
  coverObserver.disconnect();
  $('lobby-smart').replaceChildren(...collections.map((entry) => {
    const wrap = node('article', 'smart-card');
    const enter = () => open({ collection: String(entry.id), title: entry.name });
    const tile = button('', enter, 'smart-tile');
    const inspect = () => navigate({ view: 'patterns' }, { clean: true, combination: entry.combination });
    bindContextMenu(tile, () => entry.combination
      ? [['在图库中查看', enter], ['查看组合条件', inspect]] : [['在图库中查看', enter]]);
    tile.dataset.collection = entry.id;
    if (!entry.patternMode) warmOnHover(tile, entry.id);
    tile.append(node('strong', '', entry.name));
    if (covers.has(String(entry.id))) paintCover(tile, covers.get(String(entry.id)));
    else coverObserver.observe(tile);
    const remove = button('删除', () => run(async () => {
      if (!confirm('删除智能相册「' + entry.name + '」？')) return;
      await api('/api/smart-collections/' + entry.id, { method: 'DELETE' });
      covers.delete(String(entry.id));
      if (route.view === 'albums') {
        payload.collections = payload.collections.filter((item) => item.id !== entry.id);
        renderCollections(payload.collections);
      }
    }), 'cap-btn smart-remove');
    wrap.append(tile, remove);
    const review = button('纠错记录', () => {
      const panel = node('dialog', 'maintenance-dialog correction-dialog');
      const close = () => panel.close();
      const show = (corrections, label) => {
        close();
        open({ collection: String(entry.id), corrections, title: entry.name + ' · ' + label });
      };
      panel.append(node('h2', '', entry.name), node('p', '', '选择一组图片查看。勾选后可通过「智能相册」恢复自动匹配。'),
        button('手动收录', () => show('include', '手动收录')),
        button('已排除', () => show('exclude', '已排除')), button('关闭', close));
      panel.addEventListener('close', () => panel.remove(), { once: true });
      document.body.append(panel);
      panel.showModal();
    }, 'cap-btn smart-review');
    wrap.append(review);
    if (entry.combination) wrap.append(button('查看条件', inspect, 'cap-btn smart-inspect'));
    return wrap;
  }));
}

export function initLobby() {
  // Warm only the first screen, reusing the server's revision-scoped cache.
  const nav = document.querySelector('[data-view="albums"]');
  let timer;
  nav.addEventListener('pointerenter', event => {
    if (event.pointerType !== 'mouse' || route.view === 'albums') return;
    timer = setTimeout(() => {
      if (route.view !== 'albums') api(url('/api/albums', { rating: route.rating })).catch(() => {});
    }, 90);
  });
  nav.addEventListener('pointerleave', () => clearTimeout(timer));
  const dialog = $('smart-dialog');
  const form = $('smart-form');
  $('smart-create').addEventListener('click', () => { form.reset(); dialog.showModal(); });
  $('smart-cancel').addEventListener('click', () => dialog.close());
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const name = $('smart-name').value.trim();
    const queryText = $('smart-query').value.trim();
    if (!name || !queryText) return toast('请填写相册名称和画面描述');
    const submit = form.querySelector('[type="submit"]');
    submit.disabled = true;
    run(async () => {
      try {
        const { collection } = await api('/api/smart-collections', { method: 'POST', body: { name, queryText } });
        dialog.close();
        if (route.view === 'albums' && payload) {
          payload.collections = [...payload.collections.filter((item) => item.id !== collection.id), collection];
          covers.delete(String(collection.id));
          renderCollections(payload.collections);
        }
      } finally { submit.disabled = false; }
    });
  });
}

function render(privacyOnly = false) {
  if (!payload) return;
  if (payload.clusters) return renderPeople(payload.clusters);
  if (payload.categories) renderCategories(payload.categories);
  if (!privacyOnly) renderCollections(payload.collections);
  if (payload.places) renderPlaces(payload.places);
  if (payload.events) renderEvents(payload.events);
}

function renderCategories(categories) {
  if (payload?.video) {
    categories = [...categories];
    categories.splice(3, 0, payload.video);
  }
  tiles('lobby-categories', categories.map((entry) => ({
    ...entry, name: entry.label, scope: { album: entry.key, media: entry.video ? 'video' : '', title: entry.label }
  })));
}

function renderPlaces(places) {
  tiles('lobby-places', places.map((entry) => ({
    ...entry, name: entry.locationLabel, place: true,
    scope: { placeAlbum: entry.locationLabel, title: entry.locationLabel }
  })));
}

function renderEvents(events) {
  tiles('lobby-events', events.map((entry) => ({
    ...entry, name: entry.title, place: true, scope: { event: entry.id, title: entry.title }
  })));
}

export function leaveLobby() {
  cancel('lobby');
  coverSession?.controller.abort();
  coverSession = null;
  coverObserver.disconnect();
  payload = null;
}

export async function loadLobby(position = {}) {
  leaveLobby();
  for (const id of ['lobby-categories', 'lobby-smart', 'lobby-places', 'lobby-events', 'people-grid', 'people-other', 'people-hidden']) $(id).replaceChildren();
  covers.clear();
  const { view, rating } = route;
  const get = (path, signal, scope = true) => api(url(path, scope ? { rating } : {}), { signal });
  $('canvas-wrap').scrollTop = 0;
  const data = await latest('lobby', async (signal) => {
    if (view === 'people') return api(peopleURL(rating), { signal });
    coverSession = { controller: new AbortController(), pending: new Set() };
    const current = { collections: [] };
    payload = current;
    // Each section can paint as soon as its own data arrives.
    async function section(id, request, paint) {
      const container = $('lobby-' + id);
      container.replaceChildren(...Array.from({ length: id === 'categories' ? 8 : 6 },
        () => node('div', 'album-tile album-pending')));
      try {
        const result = await request;
        if (!signal.aborted && payload === current) paint(result);
      } catch (error) {
        if (!signal.aborted && payload === current) container.replaceChildren(node('p', '', error.message));
      }
    }
    await Promise.all([
      section('smart', get('/api/smart-collections', signal, false), ({ collections }) => {
        current.collections = collections;
        requestCovers(collections.slice(0, 16).map(item => String(item.id)));
        renderCollections(collections);
        const first = collections.find(item => !item.patternMode);
        if (first && rating === 'safe') setTimeout(() => {
          if (!document.hidden && payload === current && route.rating === rating &&
              !$('lobby-smart').querySelector('.smart-tile:hover')) warmCollection(first.id);
        }, 350);
      }),
      section('categories', get('/api/albums', signal), (albums) => {
        const all = (albums.categories || []).filter((entry) => entry.count);
        const categories = ['photo', 'screenshot', 'artwork'].flatMap((key) => all.filter((entry) => entry.key === key));
        categories.push(...all.filter((entry) => !categories.includes(entry)));
        current.categories = categories;
        renderCategories(categories);
      }),
      api(url('/api/gallery', { rating, classification: 'all', mediaKind: 'video', limit: 1 }), { signal }).then(videos => {
        if (!signal.aborted && payload === current && videos.total) {
          current.video = {
          key: '', label: types.video, count: videos.total, coverSha256: videos.items[0]?.sha256,
          coverSensitive: videos.items[0]?.visualRating !== 'safe' || videos.items[0]?.ocrPrivacy, video: true
          };
          if (current.categories) renderCategories(current.categories);
        }
      }).catch(() => { /* Other categories remain usable. */ }),
      section('places', get('/api/places', signal), ({ places }) => {
        current.places = places;
        renderPlaces(places);
      }),
      section('events', get('/api/events', signal), ({ events }) => {
        current.events = events;
        renderEvents(events);
      })
    ]);
    return current;
  });
  if (!data) return;
  if (view === 'people') {
    payload = data;
    render();
  }
  if (!position.scroll) return;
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
  render(true);
}
