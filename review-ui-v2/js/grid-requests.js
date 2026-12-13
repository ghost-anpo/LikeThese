const PARALLEL = 6;
const WARM_LIMIT = 2;
const BATCH = 128;

function jobs(items, detailFirst = false) {
  const sheets = [], detail = [];
  for (const item of items) {
    const list = item.kind === 'sheet' ? sheets : detail;
    const last = list.at(-1);
    if ((item.kind === 'm' || item.kind === 'l') && last?.kind === item.kind && last.items.length < BATCH) {
      last.items.push(item);
    } else {
      list.push({ kind: item.kind, items: [item] });
    }
  }
  const [first, second] = detailFirst ? [detail, sheets] : [sheets, detail];
  const result = [];
  for (let i = 0; i < Math.max(first.length, second.length); i++) {
    if (first[i]) result.push(first[i]);
    if (second[i]) result.push(second[i]);
  }
  return result;
}

function discard({ cache, key, entry }) {
  if (!entry.bitmap && cache.get(key) === entry) cache.delete(key);
}

export function gridRequests(load, fail) {
  const wanted = new Map();
  const active = new Set();
  let visible = [], warm = [];
  let detailFirst = false;

  // Visible cells are collected first. A fallback can keep an existing load
  // useful during motion without starting a new high-resolution request.
  function want(cache, key, entry, kind, prefetch = false) {
    if (!wanted.has(entry)) wanted.set(entry, { cache, key, entry, kind, prefetch });
  }

  function cancel(job) {
    job.controller.abort();
    job.items.forEach(discard);
  }

  function pump() {
    let warming = 0;
    for (const job of active) if (job.prefetch) warming++;
    while (active.size < PARALLEL) {
      const job = visible.shift() || (warming < WARM_LIMIT && warm.shift());
      if (!job) return;
      job.prefetch = job.items[0].prefetch;
      if (job.prefetch) warming++;
      else detailFirst = job.kind === 'sheet';
      job.controller = new AbortController();
      active.add(job);
      load(job, job.controller.signal).catch(() => {
        if (job.controller.signal.aborted) return;
        job.items.forEach(fail);
      }).finally(() => {
        active.delete(job);
        pump();
      });
    }
  }

  function dispatch() {
    for (const job of [...visible, ...warm]) {
      for (const item of job.items) if (!wanted.get(item.entry)?.kind) discard(item);
    }
    const stale = [];
    let running = 0;
    for (const job of active) {
      if (job.controller.signal.aborted) continue;
      running++;
      let useful = false;
      job.prefetch = true;
      for (const { entry } of job.items) {
        const item = wanted.get(entry);
        if (!item) continue;
        useful = true;
        if (!item.prefetch) job.prefetch = false;
        wanted.delete(entry);
      }
      if (!useful) stale.push(job);
    }
    const now = [], later = [];
    for (const item of wanted.values()) {
      if (item.kind) (item.prefetch ? later : now).push(item);
    }
    wanted.clear();
    visible = jobs(now, detailFirst);
    warm = jobs(later);
    // Abort only enough obsolete loads to fit the blocked visible jobs.
    for (const job of stale) {
      if (running + visible.length <= PARALLEL) break;
      cancel(job);
      running--;
    }
    pump();
  }

  function reset() {
    detailFirst = false;
    wanted.clear();
    for (const job of [...visible, ...warm]) job.items.forEach(discard);
    visible = [];
    warm = [];
    for (const job of active) cancel(job);
  }

  return { want, dispatch, reset };
}
