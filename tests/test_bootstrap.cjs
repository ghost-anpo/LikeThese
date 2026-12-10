const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Exercise the actual initialization load block against legacy and failing APIs.
const source = fs.readFileSync(path.join(__dirname, '../archive/review-ui-v1/app.js'), 'utf8');
const start = source.indexOf('  // Optional views must not prevent');
const end = source.indexOf('\n}\n\ninitialize()', start);
const navigationStart = source.indexOf('async function loadNavigationView');
const navigationEnd = source.indexOf('async function loadAlbumRoute', navigationStart);
assert(start >= 0 && end > start && navigationStart >= 0 && navigationEnd > navigationStart);

async function run(organization, failedLoader) {
  const calls = [];
  const buttons = [{ hidden: false }, { hidden: false }];
  const context = {
    state: { config: organization ? { organization: {} } : {} },
    document: { querySelectorAll: () => buttons },
    history: { state: null },
    appHistoryKey: 'image-library-console',
    query: new URLSearchParams(),
    requestedDetail: '',
    routeReady: false,
    routeSpace: () => 'sfw',
    applySpace: () => {},
    restoreRoute: () => 'gallery',
    writeRoute: () => {},
    restoreBrowsePosition: () => {},
    guarded: operation => operation().catch(error => calls.push(error.message))
  };
  for (const name of ['loadSpaceSidebar', 'loadGallery', 'loadItems', 'loadQueueOverview',
    'loadFailures', 'loadJobHistory', 'loadArchiveBatches', 'loadOrganize', 'loadAlbums', 'pollJob']) {
    context[name] = async () => {
      calls.push(name);
      if (name === failedLoader) throw new Error('接口不存在');
    };
  }
  vm.createContext(context);
  vm.runInContext(source.slice(navigationStart, navigationEnd), context);
  await vm.runInContext(`(async () => {${source.slice(start, end)}})()`, context);
  return { calls, buttons };
}

(async () => {
  const legacy = await run(false);
  assert(legacy.calls.includes('loadGallery'));
  assert(!legacy.calls.includes('loadOrganize'));
  assert(!legacy.calls.includes('loadAlbums'));
  assert(legacy.buttons.every(button => button.hidden));
  const partial = await run(true, 'loadQueueOverview');
  assert(partial.calls.includes('loadGallery'));
  assert(partial.calls.includes('loadQueueOverview'));
  assert(!partial.calls.includes('接口不存在'));
  assert(partial.buttons.every(button => !button.hidden));
  const failedGallery = await run(true, 'loadGallery');
  assert(failedGallery.calls.includes('接口不存在'));
  console.log('Bootstrap regression checks passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
