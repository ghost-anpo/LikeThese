// The working set survives a change of filters. Only its current intersection
// is passed to commands. Neither set is tied to mounted cards or viewport size.
export function gallerySelection() {
  const selected = new Set();
  const targets = new Set();
  let anchor;
  let baseline;

  function endRange(next) {
    anchor = next;
    baseline = null;
  }

  function reset() {
    selected.clear();
    targets.clear();
    endRange();
  }

  function project(eligible, changed) {
    if (!changed) targets.clear();
    for (const key of changed || selected) {
      if (selected.has(key) && eligible.has(key)) targets.add(key);
      else targets.delete(key);
    }
  }

  function set(key, include) {
    if (include) selected.add(key);
    else selected.delete(key);
    endRange(key);
  }

  function add(keys) {
    for (const key of keys) selected.add(key);
    endRange(keys.values().next().value);
  }

  function drop(keys) {
    for (const key of keys) {
      selected.delete(key);
      targets.delete(key);
    }
    endRange();
  }

  function extend(items, key, startKey) {
    const start = items.findIndex(item => item.sha256 === (anchor || startKey));
    const end = items.findIndex(item => item.sha256 === key);
    if (end < 0) return;
    if (start < 0) return set(key, true);
    anchor = items[start].sha256;
    // Every Shift adjustment starts at the same baseline, including when shrinking.
    baseline ??= new Set(selected);
    selected.clear();
    for (const id of baseline) selected.add(id);
    for (let i = Math.min(start, end); i <= Math.max(start, end); i++) selected.add(items[i].sha256);
  }

  return { selected, targets, reset, project, set, add, drop, extend, endRange, get anchor() { return anchor; } };
}

// A review of the selection is a local view over a fresh, authorized overview.
// The same indices must be used for every packed field, especially protection.
export function selectedOverview(data, keys) {
  const shas = [], tiles = [], months = [], colors = [], protectedBits = [];
  data.shas.forEach((key, index) => {
    if (!keys.has(key)) return;
    shas.push(key);
    tiles.push(data.tiles[index]);
    months.push(data.months[index]);
    colors.push(data.colors.slice(index * 6, index * 6 + 6));
    protectedBits.push(data.protected[index]);
  });
  return { count: shas.length, shas, tiles, months, colors: colors.join(''),
    protected: protectedBits.join(''), ratingVersion: data.ratingVersion };
}
