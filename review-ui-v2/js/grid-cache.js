// Only decoded pixels count toward this budget. Keep visible entries out of
// the eviction queues until the next full paint, including pending repaints.
const BUDGET = 256 * 1024 * 1024;
const RECENT_SHEETS = 16;
const MISS_LIMIT = 4096;

function oldest(queue) {
  return queue.values().next().value;
}

export function gridCache() {
  const sheets = new Map(), thumbs = new Map();
  const tiles = { m: new Map(), l: new Map() };
  const tiers = [sheets, tiles.m, tiles.l, thumbs];
  const visible = new Set(), cold = new Set(), recent = new Set(), small = new Set();
  const misses = new Map(tiers.map(cache => [cache, new Map()]));
  let bytes = 0, evictions = 0, frame = 0;

  // A failed download delays retries. An eviction delays only speculative
  // requests, so a full cache doesn't reload the same warm range every draw.
  function remember(cache, key, failed) {
    const history = misses.get(cache);
    history.set(key, { failed, time: performance.now() });
    if (history.size > MISS_LIMIT) history.delete(history.keys().next().value);
  }

  function fail({ cache, key, entry }) {
    if (cache.get(key) !== entry || entry.bitmap) return;
    cache.delete(key);
    remember(cache, key, true);
  }

  function acquire(cache, key, prefetch) {
    let entry = cache.get(key);
    if (!entry) {
      const history = misses.get(cache);
      const miss = history.get(key);
      if (miss) {
        const retry = cache === sheets || cache === thumbs ? 5000 : 15000;
        if ((miss.failed || prefetch) && performance.now() - miss.time < retry) return;
        history.delete(key);
      }
      entry = { cache, key, bitmap: null };
      cache.set(key, entry);
    }
    if (!prefetch) use(entry);
    return entry;
  }

  function move(entry, queue) {
    entry.queue?.delete(entry);
    entry.queue = queue;
    queue.add(entry);
  }

  function use(entry) {
    if (entry.frame === frame) return;
    entry.frame = frame;
    if (entry.bitmap) move(entry, visible);
  }

  function beginFrame() {
    frame++;
    for (const entry of visible) {
      move(entry, entry.cache === sheets ? small : recent);
      if (small.size > RECENT_SHEETS) move(oldest(small), recent);
    }
  }

  function release(entry) {
    entry.queue.delete(entry);
    bytes -= entry.bytes;
    entry.bitmap.close();
    entry.cache.delete(entry.key);
  }

  function trim() {
    while (bytes > BUDGET) {
      const entry = oldest(cold) || oldest(recent) || oldest(small);
      if (!entry) break;
      release(entry);
      remember(entry.cache, entry.key, false);
      evictions++;
    }
  }

  function store({ cache, key, entry }, bitmap, ready) {
    if (cache.get(key) !== entry) return bitmap.close();
    entry.bitmap = bitmap;
    entry.bytes = bitmap.width * bitmap.height * 4;
    bytes += entry.bytes;
    move(entry, entry.frame === frame ? visible : cold);
    ready(cache, key);
    trim();
  }

  function clear(keep = () => false) {
    for (const cache of tiers) {
      for (const entry of cache.values()) {
        if (entry.bitmap && keep(cache, entry.key)) continue;
        if (entry.bitmap) release(entry);
        else cache.delete(entry.key);
      }
      misses.get(cache).clear();
    }
    if (!bytes) evictions = 0;
  }

  function snapshot() {
    function count(cache) {
      let total = 0;
      for (const entry of cache.values()) if (entry.bitmap) total++;
      return total;
    }
    return { bytes, budget: BUDGET, evictions,
      counts: { sheet: count(sheets), m: count(tiles.m), l: count(tiles.l), xl: count(thumbs) } };
  }

  return { sheets, tiles, thumbs, acquire, use, beginFrame, store, fail, trim, clear, snapshot };
}
