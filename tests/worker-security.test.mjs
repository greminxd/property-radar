import assert from 'node:assert/strict';
import test from 'node:test';
import { deduplicateListings } from '../src/dedup.js';
import { handleApi, isPublicImageUrl, rejectLegacyPublicListing, stopScan } from '../src/index.js';

const appOrigin = 'https://property-radar.example';
const endpoint = new URL(`${appOrigin}/api/scan`);

test('blocks a cross-origin POST before authentication or side effects', async () => {
  const response = await handleApi(
    new Request(endpoint, { method: 'POST', headers: { origin: 'https://attacker.example' } }),
    {},
    endpoint,
  );

  assert.equal(response.status, 403);
  assert.deepEqual(await response.json(), { error: 'invalid request origin' });
});

test('blocks a POST without browser origin evidence', async () => {
  const response = await handleApi(
    new Request(endpoint, { method: 'POST' }),
    {},
    endpoint,
  );

  assert.equal(response.status, 403);
});

test('blocks cross-origin profile PUT and DELETE before authentication', async () => {
  for (const method of ['PUT', 'DELETE']) {
    const response = await handleApi(
      new Request(`${appOrigin}/api/config/profiles/default`, { method, headers: { origin: 'https://attacker.example' } }),
      {},
      new URL(`${appOrigin}/api/config/profiles/default`),
    );
    assert.equal(response.status, 403);
  }
});

test('allows a same-origin POST to continue to the authentication boundary', async () => {
  const response = await handleApi(
    new Request(endpoint, { method: 'POST', headers: { origin: appOrigin } }),
    {},
    endpoint,
  );

  assert.equal(response.status, 401);
  assert.deepEqual(await response.json(), { error: 'unauthorized' });
});

test('accepts only public HTTPS image URLs for the Worker proxy', () => {
  assert.equal(isPublicImageUrl(new URL('https://images.example.com/photo.webp')), true);
  assert.equal(isPublicImageUrl(new URL('http://images.example.com/photo.webp')), false);
  assert.equal(isPublicImageUrl(new URL('https://127.0.0.1/photo.webp')), false);
  assert.equal(isPublicImageUrl(new URL('https://192.168.1.10/photo.webp')), false);
  assert.equal(isPublicImageUrl(new URL('https://[::1]/photo.webp')), false);
  assert.equal(isPublicImageUrl(new URL('https://[::ffff:127.0.0.1]/photo.webp')), false);
});

test('keeps legacy rejection effective when only the Worker reads the description', () => {
  assert.equal(rejectLegacyPublicListing({ title: 'Oferta gruntu', description: 'Mieszkanie do wynajęcia od zaraz' }), true);
  assert.equal(rejectLegacyPublicListing({ title: 'Działka budowlana', description: 'Sprzedaż z dostępem do drogi' }), false);
});

test('restores the running state when GitHub rejects scan cancellation', async () => {
  const writes = [];
  const bindings = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    if (String(url).endsWith('/actions/runs/42')) {
      return Response.json({ status: 'in_progress' });
    }
    if (String(url).endsWith('/actions/runs/42/cancel') && options.method === 'POST') {
      return new Response('rate limited', { status: 429 });
    }
    throw new Error(`Unexpected URL: ${url}`);
  };

  const env = {
    GITHUB_DISPATCH_TOKEN: 'test-token',
    GITHUB_REPO: 'owner/repo',
    DB: {
      prepare(sql) {
        return {
          bind(...values) {
            bindings.push(values);
            return this;
          },
          async all() {
            return { results: [{ key: 'scan_github_run_id', value: '42' }] };
          },
          async run() {
            writes.push(sql);
          },
        };
      },
      async batch(statements) {
        for (const statement of statements) await statement.run();
      },
    },
  };

  try {
    const result = await stopScan(env);
    assert.equal(result.ok, false);
    assert.equal(result.http_status, 429);
    assert.match(writes.join('\n'), /scan_status/);
    assert.deepEqual(
      bindings.map(([key]) => key).filter(Boolean).sort(),
      ['last_error', 'scan_phase', 'scan_status'],
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('restores the running state when GitHub cancellation has a transport error', async () => {
  const bindings = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    if (String(url).endsWith('/actions/runs/42')) return Response.json({ status: 'in_progress' });
    if (String(url).endsWith('/actions/runs/42/cancel')) throw new Error('network unavailable');
    throw new Error(`Unexpected URL: ${url}`);
  };

  const env = {
    GITHUB_DISPATCH_TOKEN: 'test-token',
    GITHUB_REPO: 'owner/repo',
    DB: {
      prepare() {
        return {
          bind(...values) {
            bindings.push(values);
            return this;
          },
          async all() {
            return { results: [{ key: 'scan_github_run_id', value: '42' }] };
          },
          async run() {},
        };
      },
      async batch(statements) {
        for (const statement of statements) await statement.run();
      },
    },
  };

  try {
    const result = await stopScan(env);
    assert.equal(result.ok, false);
    assert.equal(result.http_status, 502);
    assert.deepEqual(
      bindings.map(([key]) => key).filter(Boolean).sort(),
      ['last_error', 'scan_phase', 'scan_status'],
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('sale listings mentioning future rent and mortgage instalments stay visible', () => {
  for (const description of [
    'Na sprzedaż działka. W sąsiedztwie są domki na wynajem.',
    'Działka sprzedawana z projektem; drugi dom można przeznaczyć na wynajem.',
    'Działka na sprzedaż z projektem przewidującym sypialnie. Rata 931 zł/mies.',
  ]) assert.equal(rejectLegacyPublicListing({title:'Działka budowlana', description, category:'plot'}),false,description);
  assert.equal(rejectLegacyPublicListing({title:'Działka na wynajem',description:'W pobliżu dom na sprzedaż.'}),true);
  assert.equal(rejectLegacyPublicListing({title:'Działka',description:'Przedmiotem wynajmu jest działka. W pobliżu dom na sprzedaż.'}),true);
});

test('fixed search context is served without database or profile records', async () => {
  const env = {PANEL_PASSWORD:'test-only-password',SESSION_SECRET:'test-only-secret'};
  const loginUrl = new URL(appOrigin+'/api/login');
  const login = await handleApi(new Request(loginUrl,{method:'POST',headers:{origin:appOrigin,'content-type':'application/json'},body:JSON.stringify({password:env.PANEL_PASSWORD})}),env,loginUrl);
  const cookie = login.headers.get('set-cookie').split(';')[0];
  const url = new URL(appOrigin+'/api/search-context');
  const res = await handleApi(new Request(url,{headers:{cookie}}),env,url);
  assert.equal(res.status,200);
  const body = await res.json();
  assert.deepEqual(body.center,{name:'Bieśnik / Zakliczyn',lat:49.84,lon:20.808,radius_km:4.5});
  assert.deepEqual(body.locality_radius_overrides,{Siemiechów:10});
  assert.equal(body.profiles,undefined);
  const obsolete = new URL(appOrigin+'/api/config/profiles/default');
  const removed = await handleApi(new Request(obsolete,{method:'DELETE',headers:{cookie,origin:appOrigin}}),env,obsolete);
  assert.equal(removed.status,404);
});

test('known out-of-scope coordinates cannot remain in the fixed area feed', () => {
  const local={category:'plot', title:'Na sprzedaż działka', description:'Działka', location:'Bieśnik',lat:49.82625,lon:20.8099};
  assert.equal(rejectLegacyPublicListing(local),false);
  assert.equal(rejectLegacyPublicListing({...local,lat:50.1,lon:20.8099}),true);
  const siemiechow={category:'plot', title:'Działka Siemiechów', description:'Działka', location:'Siemiechów', area_locality:'Siemiechów', lat:49.8536, lon:20.9060};
  assert.equal(rejectLegacyPublicListing(siemiechow),false);
  const otherOutside={...siemiechow, location:'Nowa Wieś', area_locality:'Nowa Wieś', title:'Działka Nowa Wieś'};
  assert.equal(rejectLegacyPublicListing(otherOutside),true);
});

test('cross-portal duplicates merge into one primary card with all portal links while distinct lots stay separate', () => {
  const desc = 'DZIAŁKA ROLNO-BUDOWLANA 1,23 HA - SIEMIECHÓW GMINA GROMNIK 30 ARÓW TERENU MIESZKANIOWO-USŁUGOWEGO MPZP MEDIA ASFALTOWY DOJAZD';
  const rows = [
    { id: 1, source: 'Oferty.net', canonical_url: 'https://oferty.net/1', title: 'Tarnowski, Gromnik, Siemiechów', area_locality: 'Siemiechów', price: 150000, area_m2: 12300, price_m2: 12.2, image_url: 'https://img2.staticoferty.net.pl/a/1.jpg', lat: 49.8536, lon: 20.906, area_confidence: 'radius-verified:location-geocode', description: `NET-REMAX-301-GS-DUO001 ${desc}`, active: 1 },
    { id: 2, source: 'Otodom', canonical_url: 'https://otodom.pl/2', title: 'Działka 1,23 ha | UM + R | Siemiechów', area_locality: 'Siemiechów', price: 150000, area_m2: 12300, price_m2: 12.2, image_url: 'https://ireland.apollo.olxcdn.com/v1/files/abc/image', lat: 49.8518, lon: 20.9065, area_confidence: 'radius-verified:listing-geo', parcel_number: '1', description: desc, active: 1 },
    { id: 3, source: 'Domiporta', canonical_url: 'https://domiporta.pl/3', title: 'Działka budowlana na sprzedaż Siemiechów - 12300,0m 2', area_locality: 'Siemiechów', price: 150000, area_m2: 12300, price_m2: 12.2, image_url: 'https://img.domiporta.pl/x.jpg', phone: '600 123 456', description: desc, active: 1 },
    { id: 4, source: 'Morizon', canonical_url: 'https://morizon.pl/4', title: 'Działka 1,23 ha | UM + R | Siemiechów', area_locality: 'Siemiechów', price: 150000, area_m2: 12300, price_m2: 12.2, image_url: 'https://morizon.pl/y.jpg', description: desc, active: 1 },
    { id: 5, source: 'Otodom', canonical_url: 'https://otodom.pl/5', title: 'Działka budowlana Zdonia blisko lasu', area_locality: 'Zdonia', price: 150000, area_m2: 1500, price_m2: 100, lat: 49.826, lon: 20.809, area_confidence: 'radius-verified:listing-geo', parcel_number: '1', description: 'Spokojna działka budowlana przy drodze gminnej w Zdoni, media na sąsiedniej działce, kształt prostokąta.', active: 1 },
    { id: 6, source: 'OLX', canonical_url: 'https://olx.pl/6', title: 'Działka widokowa Zdonia centrum', area_locality: 'Zdonia', price: 150000, area_m2: 1500, price_m2: 100, lat: 49.832, lon: 20.816, area_confidence: 'radius-verified:olx-api', parcel_number: '1', description: 'Widokowa parcela na wzniesieniu w centrum Zdoni z dostępem do asfaltu oraz sieci gazowej i prądu.', active: 1 },
  ];
  const deduped = deduplicateListings(rows);
  assert.equal(deduped.length, 3);
  const siemiechowCard = deduped.find(r => r.area_locality === 'Siemiechów');
  assert.equal(siemiechowCard.source, 'Otodom');
  assert.equal(siemiechowCard.dup_count, 4);
  assert.equal(siemiechowCard.dup_offers.length, 4);
  assert.equal(siemiechowCard.phone, '600 123 456');
});
