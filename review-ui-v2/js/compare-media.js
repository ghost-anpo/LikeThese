import { api, mediaURL, thumbnail, url } from './api.js';
import { protectedItem } from './dom.js';
import { videoItem } from './metadata.js';
import { prefs, route } from './state.js';

// Recheck even previously viewed candidates. The rating may have changed in
// another tab. Every fallback must stay inside the very same library and rating.
export async function readComparison(sha, original, signal) {
  const rating = route.rating;
  const item = await api(url('/api/items/' + sha, { rating }), { signal });
  if (prefs.shield && protectedItem(item)) return { hidden: true };
  const poster = videoItem(item);
  const full = original && !poster;
  const source = poster ? thumbnail(sha, rating) : full ? mediaURL('/original/' + sha, { rating })
    : mediaURL('/api/preview/' + sha, { tier: 'hq', rating });
  const request = { signal, cache: 'no-store' };
  let response = await fetch(source, request);
  // A cold cache and an out-of-scope photo can both produce a 404. The
  // thumbnail endpoint checks the scope again before generating missing data.
  if (!poster && !full && response.status === 404) response = await fetch(thumbnail(sha, rating), request);
  if (!response.ok) throw Object.assign(new Error(), { status: response.status });
  const quality = poster ? '视频封面' : full ? '原图' :
    response.headers.get('X-Preview-Source') === 'hq-cache' ? '高清预览' : '缩略图';
  const image = new Image();
  image.alt = '';
  image.className = 'compare-picture';
  image.draggable = false;
  image.dataset.sha = sha;
  const objectURL = URL.createObjectURL(await response.blob());
  try {
    image.src = objectURL;
    await image.decode();
    return { item, image, quality, full };
  } finally {
    URL.revokeObjectURL(objectURL);
  }
}
