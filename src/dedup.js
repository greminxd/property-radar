/**
 * Cross-portal duplicate clustering for Property Radar feeds.
 * Keeps all source records intact in D1 while merging high-confidence copies into one card.
 */

const KNOWN_LOCALITIES = [
  'zakliczyn', 'konczyska', 'zdonia', 'biesnik', 'slona', 'wesolow',
  'luslawice', 'fasciszowa', 'stroze', 'roztoka', 'olszowa', 'siemiechow',
  'palesnica', 'borowa', 'dzierzaniny', 'filipowice', 'wroblowice',
  'gwozdziec', 'melsztyn', 'charzewice', 'ruda kameralna', 'zawada lanckoronska',
];

const STOPWORDS = new Set([
  'na', 'w', 'i', 'do', 'od', 'z', 'za', 'po', 'dla', 'przy', 'bez', 'nad', 'pod', 'lub', 'oraz', 'jest', 'sie', 'nie',
  'sprzedam', 'sprzedaz', 'sprzedazy', 'dzialka', 'dzialki', 'dzialke', 'dzialek', 'grunt', 'oferta', 'oferty',
  'nr', 'id', 'tel', 'telefon', 'kontakt', 'cena', 'pln', 'zl', 'powierzchnia', 'gmina', 'powiat', 'tarnowski', 'malopolskie',
]);

const GENERIC_IMAGE_NAMES = new Set(['image', 'photo', 'thumbnail', 'thumb', 'main', 'cover', 'default', 'zdjecie', 'obrazek']);

const SOURCE_RANK = {
  Otodom: 12,
  OLX: 11,
  Morizon: 10,
  Gratka: 9,
  'Nieruchomosci-online': 8,
  Domiporta: 7,
  Adresowo: 6,
  Lento: 5,
  Sprzedajemy: 4,
  'Oferty.net': 3,
};

export function foldText(value) {
  return String(value ?? '')
    .toLowerCase()
    .replace(/ł/g, 'l')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '');
}

function normalizeLocalityKey(row) {
  const raw = foldText(row?.area_locality || row?.location || '');
  if (!raw) return '';
  for (const name of KNOWN_LOCALITIES) {
    if (new RegExp(`(?:^|[^a-z0-9])${name}(?=$|[^a-z0-9])`).test(raw)) return name;
  }
  return raw
    .replace(/\b(?:gmina|gm\.?|powiat)\s+[a-z0-9-]+/g, ' ')
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

function isApproximateGeocode(row) {
  return String(row?.area_confidence || '').toLowerCase().includes('location-geocode');
}

function validCoords(row) {
  const lat = Number(row?.lat);
  const lon = Number(row?.lon);
  return row?.lat != null && row?.lon != null && Number.isFinite(lat) && Number.isFinite(lon) ? [lat, lon] : null;
}

function haversineKm(a, b) {
  const rad = Math.PI / 180;
  const dLat = (b[0] - a[0]) * rad;
  const dLon = (b[1] - a[1]) * rad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[0] * rad) * Math.cos(b[0] * rad) * Math.sin(dLon / 2) ** 2;
  return 6371.0088 * 2 * Math.asin(Math.sqrt(Math.min(1, Math.max(0, h))));
}

function ratioDiff(a, b) {
  const va = Number(a);
  const vb = Number(b);
  if (!(a != null && b != null && Number.isFinite(va) && Number.isFinite(vb) && va > 0 && vb > 0)) return null;
  return Math.abs(va - vb) / Math.max(va, vb);
}

function normPhone(value) {
  const digits = String(value || '').replace(/\D+/g, '');
  return digits.length >= 9 ? digits.slice(-9) : '';
}

function validParcel(row) {
  const pid = String(row?.parcel_id || '').trim();
  if (pid.length >= 6) return `pid:${foldText(pid)}`;
  const raw = String(row?.parcel_number || '').trim();
  if (!raw) return '';
  if (raw.includes('/') || raw.replace(/\D+/g, '').length >= 3) {
    return `nr:${foldText(raw).replace(/\s+/g, '')}`;
  }
  return '';
}

function decodeImageTarget(rawUrl) {
  const value = String(rawUrl || '').trim();
  if (!value) return '';
  try {
    const parsed = new URL(value);
    const b64Match = parsed.pathname.match(/\/thumbnail\/([A-Za-z0-9+/_-]{16,}={0,2})(?:\/|$)/);
    if (b64Match) {
      const normalized = b64Match[1].replace(/-/g, '+').replace(/_/g, '/');
      const decoded = atob(normalized);
      if (/^https?:\/\//i.test(decoded)) return decoded.split('#')[0];
    }
    return `${parsed.hostname.toLowerCase()}${parsed.pathname}`;
  } catch {
    return '';
  }
}

function canonicalImageKey(url) {
  const target = decodeImageTarget(url);
  if (!target) return '';
  const clean = target.toLowerCase().split('?')[0].split('#')[0];
  const file = clean.split('/').pop()?.replace(/\.[a-z0-9]{2,5}$/, '') || '';
  if (file.length >= 12 && !GENERIC_IMAGE_NAMES.has(file) && /[0-9]/.test(file) && /[-_]/.test(file)) {
    return `file:${file}`;
  }
  return `path:${clean}`;
}

function tokenSet(text, minLen = 3) {
  const words = foldText(text).slice(0, 3500).match(/[a-z0-9]+/g) || [];
  const out = new Set();
  for (const w of words) {
    if (w.length < minLen || STOPWORDS.has(w)) continue;
    out.add(w);
  }
  return out;
}

function extractRefCodes(title, description) {
  const matches = foldText(`${title || ''} ${String(description || '').slice(0, 800)}`)
    .match(/\b[a-z]{2,8}(?:-[a-z0-9]{2,10}){2,}\b/g) || [];
  const codes = new Set();
  for (const code of matches) {
    if (/\d/.test(code) && !code.startsWith('http')) codes.add(code);
  }
  return codes;
}

function setOverlap(a, b) {
  if (!a.size || !b.size) return { common: 0, overlap: 0, jaccard: 0 };
  const [small, large] = a.size <= b.size ? [a, b] : [b, a];
  let common = 0;
  for (const item of small) {
    if (large.has(item)) common += 1;
  }
  if (!common) return { common: 0, overlap: 0, jaccard: 0 };
  return {
    common,
    overlap: common / small.size,
    jaccard: common / (a.size + b.size - common),
  };
}

function setsIntersect(a, b) {
  if (!a.size || !b.size) return false;
  for (const item of a) if (b.has(item)) return true;
  return false;
}

function prepareMeta(row, index) {
  return {
    index,
    row,
    loc: normalizeLocalityKey(row),
    coords: validCoords(row),
    approxGeo: isApproximateGeocode(row),
    parcel: validParcel(row),
    phone: normPhone(row?.phone),
    image: canonicalImageKey(row?.image_url),
    refs: extractRefCodes(row?.title, row?.description),
    titleTokens: tokenSet(row?.title, 2),
    descTokens: tokenSet(row?.description, 3),
    fingerprint: String(row?.fingerprint || ''),
  };
}

export function areListingMetasDuplicates(a, b) {
  if (a.loc && b.loc && a.loc !== b.loc) return false;
  const areaDiff = ratioDiff(a.row?.area_m2, b.row?.area_m2);
  if (areaDiff != null && areaDiff > 0.025) return false;
  if (a.coords && b.coords && !a.approxGeo && !b.approxGeo && haversineKm(a.coords, b.coords) > 0.35) {
    return false;
  }
  if (a.parcel && b.parcel && a.parcel !== b.parcel) return false;

  // Rule 1: exact cadastral parcel match.
  if (a.parcel && b.parcel && a.parcel === b.parcel) return true;

  const sameArea = areaDiff != null && areaDiff <= 0.015;
  if (!sameArea) return false;

  const desc = setOverlap(a.descTokens, b.descTokens);
  // Rule 2: shared CRM reference code or strongly matching description on identical plot area.
  if (setsIntersect(a.refs, b.refs)) return true;
  if (a.descTokens.size >= 8 && b.descTokens.size >= 8 && desc.common >= 6 && desc.overlap >= 0.58) {
    return true;
  }

  const priceDiff = ratioDiff(a.row?.price, b.row?.price);
  // Rule 3: identical image file with matching area & compatible price.
  if (a.image && b.image && a.image === b.image && (priceDiff == null || priceDiff <= 0.05)) {
    return true;
  }

  // Rule 4: exact price + exact area + same locality + corroborating signal.
  if (!(a.loc && b.loc && areaDiff <= 0.005 && priceDiff != null && priceDiff <= 0.01)) {
    return false;
  }
  if (a.descTokens.size >= 8 && b.descTokens.size >= 8 && desc.overlap < 0.15) return false;

  if (a.phone && b.phone && a.phone === b.phone) return true;
  if (a.fingerprint && b.fingerprint && a.fingerprint === b.fingerprint) return true;
  if (a.coords && b.coords && !a.approxGeo && !b.approxGeo && haversineKm(a.coords, b.coords) <= 0.15) return true;
  if (desc.common >= 4 && desc.overlap >= 0.35) return true;
  const title = setOverlap(a.titleTokens, b.titleTokens);
  if (a.titleTokens.size >= 2 && b.titleTokens.size >= 2 && title.common >= 2 && title.overlap >= 0.55) return true;

  const areaVal = Number(a.row?.area_m2 || 0);
  if (areaVal >= 500 && Math.round(areaVal) % 100 !== 0) return true;

  return false;
}

function qualityScore(meta) {
  const r = meta.row;
  const active = Number(r?.active) === 1 && String(r?.source_status || '').toLowerCase() !== 'archived';
  const titleWords = [...meta.titleTokens].filter(w => !KNOWN_LOCALITIES.includes(w) && w !== 'gromnik');
  const specificTitle = titleWords.length >= 1 && String(r?.title || '').trim().length > 10;
  return (
    (active ? 1000 : 0)
    + (r?.image_url ? 200 : 0)
    + (specificTitle ? 120 : 0)
    + (meta.coords && !meta.approxGeo ? 80 : meta.coords ? 20 : 0)
    + (meta.phone ? 60 : 0)
    + (meta.parcel ? 40 : 0)
    + (r?.published_at ? 30 : 0)
    + Math.min(30, Math.floor(String(r?.description || '').length / 50))
    + (SOURCE_RANK[r?.source] || 0)
  );
}

function enrichPrimary(primary, clusterMetas) {
  const out = { ...primary.row };
  for (const m of clusterMetas) {
    const r = m.row;
    if (!out.phone && r.phone) out.phone = r.phone;
    if (!out.parcel_number && r.parcel_number) out.parcel_number = r.parcel_number;
    if (!out.parcel_id && r.parcel_id) out.parcel_id = r.parcel_id;
    if (!out.image_url && r.image_url) out.image_url = r.image_url;
    if (!out.published_at && r.published_at) out.published_at = r.published_at;
    if ((!validCoords(out) || isApproximateGeocode(out)) && m.coords && !m.approxGeo) {
      out.lat = r.lat;
      out.lon = r.lon;
      if (r.distance_km != null) out.distance_km = r.distance_km;
      if (r.area_confidence) out.area_confidence = r.area_confidence;
    }
  }
  out.dup_count = clusterMetas.length;
  out.dup_offers = clusterMetas.map(m => ({
    id: m.row.id,
    source: m.row.source,
    canonical_url: m.row.canonical_url,
    title: m.row.title,
    price: m.row.price,
    area_m2: m.row.area_m2,
    price_m2: m.row.price_m2,
    published_at: m.row.published_at,
    active: m.row.active,
    source_status: m.row.source_status,
  }));
  return out;
}

export function deduplicateListings(rows) {
  const list = Array.isArray(rows) ? rows : [];
  if (list.length <= 1) return list.map(r => ({ ...r }));

  const metas = list.map((row, index) => prepareMeta(row, index));
  const parent = metas.map((_, i) => i);
  const find = i => {
    while (parent[i] !== i) {
      parent[i] = parent[parent[i]];
      i = parent[i];
    }
    return i;
  };
  const unite = (a, b) => {
    const ra = find(a);
    const rb = find(b);
    if (ra === rb) return;
    if (ra < rb) parent[rb] = ra;
    else parent[ra] = rb;
  };

  for (let i = 0; i < metas.length; i += 1) {
    for (let j = i + 1; j < metas.length; j += 1) {
      if (find(i) === find(j)) continue;
      if (areListingMetasDuplicates(metas[i], metas[j])) unite(i, j);
    }
  }

  const groups = new Map();
  for (let i = 0; i < metas.length; i += 1) {
    const root = find(i);
    if (!groups.has(root)) groups.set(root, []);
    groups.get(root).push(metas[i]);
  }

  const out = [];
  for (const cluster of groups.values()) {
    if (cluster.length === 1) {
      out.push({ ...cluster[0].row });
      continue;
    }
    const ordered = [...cluster].sort((a, b) => qualityScore(b) - qualityScore(a) || a.index - b.index);
    out.push(enrichPrimary(ordered[0], ordered));
  }
  return out;
}
