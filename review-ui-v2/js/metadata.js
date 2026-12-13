import { ratings, types } from './state.js';

const categoryNames = { ...types, document: '文档', game: '游戏', meme: '梗图', figure: '手办', other: '其他' };
export const privacyNames = { normal: '人工安全', nsfw: '常规私密', private_self: '本人隐私' };
export const colorNames = {
  red: '红色', orange: '橙色', yellow: '黄色', green: '绿色', cyan: '青色',
  blue: '蓝色', purple: '紫色', pink: '粉色', bw: '黑白灰'
};
export const videoItem = (item) => item.mediaKind === 'video' ||
  /\.(mp4|m4v|mov|webm|avi|mkv|mts|m2ts|mpeg|mpg|wmv|3gp|ogv|flv)$/i.test(item.extension || '');

export function categoryName(item) {
  const key = item.organization?.category || item.standard?.contentType || item.model?.contentType;
  return categoryNames[key] || (videoItem(item) ? '视频' : '未分类');
}

export function ratingName(item) {
  return privacyNames[item.manualPrivacy] || ratings[item.visualRating] || '';
}

export function analysis(item, kind) {
  return (item.analyses || []).filter((entry) => entry.analysisKind === kind && entry.status === 'succeeded')
    .sort((a, b) => (b.analyzedAt || '').localeCompare(a.analyzedAt || ''))[0];
}

export function finite(value) {
  return value !== null && value !== '' && Number.isFinite(Number(value)) ? Number(value) : null;
}

export function scoreText(value, digits = 1) {
  const score = finite(value);
  return score == null ? '' : score.toFixed(digits);
}

export function assetDate(item, full = false) {
  const taken = item.metadata?.taken_at || item.takenAt;
  if (taken && /^\d{4}-\d{2}-\d{2}/.test(taken) && !taken.startsWith('0000')) {
    return { label: '拍摄', value: full ? taken.slice(0, 19).replace('T', ' ') : taken.slice(0, 10) };
  }
  if (item.mtimeNs > 0) {
    const date = new Date(item.mtimeNs / 1e6);
    const formatted = new Intl.DateTimeFormat('zh-CN', {
      year: 'numeric', month: '2-digit', day: '2-digit',
      ...(full ? { hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' } : {})
    }).format(date).replaceAll('/', '-');
    return { label: '修改', value: formatted };
  }
  return null;
}

export function assetSizeParts(item) {
  const width = item.metadata?.width || item.width;
  const height = item.metadata?.height || item.height;
  const size = finite(item.fileSize ?? item.sizeBytes);
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const power = size > 0 ? Math.min(units.length - 1, Math.max(0, Math.floor(Math.log(size) / Math.log(1024)))) : 0;
  const bytes = size == null ? '' : (size / 1024 ** power).toFixed(power ? 1 : 0) + ' ' + units[power];
  return [width > 0 && height > 0 ? width + '×' + height : '', bytes].filter(Boolean);
}

export function assetSize(item) {
  return assetSizeParts(item).join(' · ');
}

export function deviceInfo(item) {
  const camera = item.metadata?.camera_model || item.cameraModel;
  const source = item.metadata?.source_app || item.sourceApp;
  return [...new Set([source, camera].filter(Boolean))].join(' / ');
}

const exposurePrograms = ['未定义', '手动', '自动程序', '光圈优先', '快门优先',
  '慢速创意程序', '高速运动程序', '人像模式', '风景模式'];
const meteringModes = ['未知', '平均测光', '中央重点', '点测光', '多点测光', '多区测光', '局部测光'];

function exifNumber(value) {
  if (typeof value === 'string' && /^-?\d+\/\d+$/.test(value)) {
    const [numerator, denominator] = value.split('/').map(Number);
    return denominator ? numerator / denominator : null;
  }
  return finite(value);
}

function coordinate(value, ref, decimal, directions) {
  const degrees = String(value ?? '').replace(/[()[\]]/g, '').split(',').map((part) => exifNumber(part.trim()));
  let angle = degrees.length === 3 && degrees.every((part) => part != null)
    ? degrees[0] + degrees[1] / 60 + degrees[2] / 3600 : finite(decimal);
  if (angle == null || Math.abs(angle) > (directions === 'NS' ? 90 : 180)) return '';
  if (ref === directions[1]) angle = -Math.abs(angle);
  return Math.abs(angle).toFixed(4) + '° ' + directions[Number(angle < 0)];
}

function captureDate(item, tags) {
  const taken = tags.DateTimeOriginal || item.metadata?.taken_at || item.takenAt;
  const match = /^(\d{4})[:-](\d{2})[:-](\d{2})(?:[ T](\d{2}:\d{2}:\d{2})(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/.exec(taken ?? '');
  if (!match || match[1] === '0000') return '';
  const [, year, month, day, time, embeddedOffset] = match;
  const fraction = tags.SubsecTimeOriginal || tags.SubSecTimeOriginal
    || /[T ]\d{2}:\d{2}:\d{2}\.(\d+)/.exec(taken)?.[1];
  const clock = time && /^\d{1,9}$/.test(fraction || '') ? time + '.' + fraction : time;
  const offset = tags.OffsetTimeOriginal || embeddedOffset;
  const zone = offset === 'Z' ? 'UTC' : /^[+-]\d{2}:?\d{2}$/.test(offset ?? '')
    ? 'UTC' + offset.replace(/^([+-]\d{2})(\d{2})$/, '$1:$2') : '时区未记录';
  return [year + '-' + month + '-' + day, clock, zone].filter(Boolean).join(' ');
}

export function fileModifiedDate(item) {
  if (!(item.mtimeNs > 0)) return '';
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
    second: '2-digit', hourCycle: 'h23', timeZoneName: 'shortOffset'
  }).format(new Date(item.mtimeNs / 1e6)).replaceAll('/', '-');
}

function appleAlbums(value) {
  try {
    const albums = JSON.parse(value || '[]');
    return Array.isArray(albums) ? albums.join(' · ') : '';
  } catch { return ''; }
}

export function photographyDetails(item, tags = {}) {
  const meta = item.metadata || {};
  const read = (tag, fallback) => exifNumber(tags[tag]) ?? finite(fallback);
  const focal = read('FocalLength', meta.focal_length);
  const equivalent = read('FocalLengthIn35mmFilm');
  const aperture = read('FNumber', meta.f_number);
  const seconds = read('ExposureTime', meta.exposure_time);
  const iso = read('PhotographicSensitivity', tags.ISOSpeedRatings ?? meta.iso);
  const zoom = read('DigitalZoomRatio');
  const bias = read('ExposureBiasValue');
  const flash = read('Flash');
  const meter = read('MeteringMode');
  const altitude = read('GPSAltitude', meta.gps_alt);
  const precision = read('GPSHPositioningError');
  const rounded = (value, digits = 1) => Number(value.toFixed(digits));
  const lens = (tags.LensModel || meta.lens_model || '')
    .replace(/\bback (triple|dual|single) camera\b/i, (_, count) => ({
      triple: '后置三摄', dual: '后置双摄', single: '后置摄像头'
    })[count.toLowerCase()])
    .replace(/\bback camera\b/i, '后置摄像头')
    .replace(/\bfront (?:TrueDepth )?camera\b/i, '前置摄像头');
  const model = tags.Model || meta.camera_model || item.cameraModel;
  const colorProfile = tags.ColorProfile || '';
  const color = /display p3|dci[- ]p3|^p3$/i.test(colorProfile) ? '广色域 P3'
    : /srgb/i.test(colorProfile) || tags.ColorSpace === '1' || tags.InteroperabilityIndex === 'R98' ? 'sRGB'
      : /adobe rgb/i.test(colorProfile) || tags.ColorSpace === '2' || tags.InteroperabilityIndex === 'R03' ? 'Adobe RGB'
        : tags.ColorSpace === '65535' ? '未指定色彩空间' : '';
  const north = coordinate(tags.GPSLatitude, tags.GPSLatitudeRef, meta.gps_lat, 'NS');
  const east = coordinate(tags.GPSLongitude, tags.GPSLongitudeRef, meta.gps_lon, 'EW');
  const elevation = altitude == null ? '' : rounded((tags.GPSAltitudeRef === '1' || tags.GPSAltitudeRef === "b'\\x01'")
    ? -Math.abs(altitude) : altitude) + ' m';
  const focalText = [equivalent > 0 && '等效 ' + rounded(equivalent) + ' mm',
    focal > 0 && '物理 ' + rounded(focal, 3) + ' mm'].filter(Boolean).join(' / ');
  const exposure = exposurePrograms[read('ExposureProgram')]
    || ['自动曝光', '手动', '包围曝光'][read('ExposureMode')];
  return {
    taken: captureDate(item, tags),
    color,
    elevation,
    summary: [model, equivalent > 0 ? '等效 ' + rounded(equivalent) + 'mm' : focal > 0 && rounded(focal) + 'mm',
      aperture > 0 && 'f/' + rounded(aperture), seconds > 0 && (seconds < 1
        ? '1/' + Math.round(1 / seconds) + 's' : rounded(seconds, 2) + 's'),
      iso > 0 && 'ISO ' + Math.round(iso)].filter(Boolean).join(' · '),
    fields: [
      ['相机 / 设备', model], ['来源应用', meta.source_app || item.sourceApp],
      ['设备来源', meta.apple_device_hint, 'private-metadata'], ['入库时间', meta.added_date?.replace('T', ' ')],
      ['原相册', appleAlbums(meta.apple_albums_json), 'private-metadata'],
      ['源设备收藏', meta.apple_favorite === 1 ? '已收藏' : ''],
      ['镜头型号', lens], ['焦距', focalText],
      ['数码变焦', zoom > 0 && rounded(zoom, 2) !== 1 ? rounded(zoom, 2) + '×' : ''],
      ['曝光模式', exposure],
      ['测光模式', meteringModes[meter] || (meter === 255 ? '其他' : '')],
      ['曝光补偿', bias == null ? '' : (bias > 0 ? '+' : '') + rounded(bias, 2) + ' EV'],
      ['白平衡', ['自动', '手动'][read('WhiteBalance')]],
      ['闪光灯', flash == null ? '' : flash & 1 ? '已闪光' : '未闪光'],
      ['色彩空间', color],
      ['GPS 坐标', north && east ? north + ', ' + east : '', 'location-name'],
      ['海拔', elevation, 'location-name'],
      ['定位精度', precision != null && precision >= 0 ? '±' + rounded(precision) + ' m' : '', 'location-name'],
      ['系统 / 软件版本', tags.Software || meta.software]
    ]
  };
}
