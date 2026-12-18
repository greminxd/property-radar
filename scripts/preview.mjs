import {createServer} from 'node:http';
import {readFile, readdir, stat} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {resolve, extname, sep} from 'node:path';
import {deduplicateListings} from '../src/dedup.js';

const root = fileURLToPath(new URL('../public/', import.meta.url));
const repositoryRoot = resolve(root, '..');
const search = JSON.parse(await readFile(resolve(repositoryRoot, 'search-config.json'), 'utf8'));
const today = new Date();
const daysAgo = days => new Date(today.getTime() - days * 86400000).toISOString();
async function dryRunFiles(directory) {
  const files = [];
  for (const entry of await readdir(directory, {withFileTypes:true})) {
    const file = resolve(directory, entry.name);
    if (entry.isDirectory()) files.push(...await dryRunFiles(file));
    else if (/^dry-run-.*\.json$/i.test(entry.name)) files.push(file);
  }
  return files;
}

async function loadPreviewListings() {
  const artifacts = resolve(repositoryRoot, 'test-artifacts');
  let files = [];
  try { files = await dryRunFiles(artifacts); } catch {}
  if(!files.length) files=[resolve(repositoryRoot,'reports/olx-fixed-area-live-2026-12-18.json')];
  const newest = (await Promise.all(files.map(async file => {try{return {file,mtime:(await stat(file)).mtimeMs}}catch{return null}}))).filter(Boolean);
  const reports = await Promise.all(newest.sort((a,b)=>b.mtime-a.mtime).map(async ({file}) => {
    try { return JSON.parse(await readFile(file, 'utf8')); } catch { return null; }
  }));
  const seenSources = new Set(), samples = [];
  for (const report of reports) for (const source of report?.sources || []) {
    const name = String(source?.source || '');
    if (!['Otodom','OLX'].includes(name) || seenSources.has(name) || source?.status !== 'ok') continue;
    const rows = (source.samples || []).filter(row => row?.canonical_url && row?.image_url);
    if (!rows.length) continue;
    seenSources.add(name);
    samples.push(...rows.map(row => ({...row, source:name})));
  }
  return samples.map((record, index) => ({
    ...record,
    id:index + 1,
    active:1,
    source_status:'active',
    plot_type:record.plot_type || 'działka',
    first_seen:record.published_at || daysAgo(index + 1),
    last_seen:daysAgo(0),
    area_confidence:record.lat != null && record.lon != null
      ? `radius-verified:${record.source === 'OLX' ? 'olx-api' : 'listing-geo'}`
      : 'radius-verified:listing-geo',
    distance_km:record.lat != null && record.lon != null ? 2.4 + index * .7 : null,
    planning_status:'do weryfikacji',
  }));
}
const listings = await loadPreviewListings();
const status = {scan_state:'idle',next_scan:'Podgląd — skany wyłączone',scan_control:{configured:false},scan_progress:{total_sources:0,done_sources:0,downloaded_records:0,accepted_records:0,sources:[]}};
const prices = listings.map(row => Number(row.price_m2)).filter(Number.isFinite);
const stats = {plots:listings.length,median_ppm:prices.length?[...prices].sort((a,b)=>a-b)[Math.floor(prices.length/2)]:0,avg_ppm:prices.length?prices.reduce((a,b)=>a+b,0)/prices.length:0,published30:listings.filter(row=>row.published_at).length,with_phone:0,blocked_urls:0};
const banner = '<div style="position:sticky;top:0;z-index:1000;background:#172033;color:#fff;text-align:center;padding:7px 12px;font:11px system-ui">PODGLĄD · rekordy z ostatnich raportów dry-run · skanowanie oraz alerty wyłączone</div>';
const imageHosts = new Set(listings.map(row => { try { return new URL(row.image_url).hostname; } catch { return ''; } }).filter(Boolean));
createServer(async (request, response) => {
  const path = new URL(request.url, 'http://127.0.0.1').pathname;
  // The preview does not need mutation payloads. Drain them so a browser keep-alive
  // request cannot keep the mock response pending during UI tests.
  if (request.method !== 'GET') request.resume();
  response.setHeader('Cache-Control','no-store');
  const json = (data, code=200) => {response.writeHead(code, {'content-type':'application/json; charset=utf-8'});response.end(JSON.stringify(data));};
  if (path === '/api/me') return json({user:{uid:'preview',role:'admin'}});
  if (path === '/api/search-context' && request.method === 'GET') return json({name:search.name,center:search.locations.center,localities:search.locations.localities,locality_radius_overrides:search.locations.locality_radius_overrides||{}});
  const rejectMatch=path.match(/^\/api\/listing\/(\d+)\/reject$/);
  if (rejectMatch && request.method === 'POST') {const index=listings.findIndex(item=>String(item.id)===rejectMatch[1]);if(index<0)return json({error:'listing not found'},404);listings.splice(index,1);return json({ok:true});}
  if (request.method !== 'GET') return json({error:'Podgląd nie obsługuje tej operacji.'},403);
  if (path === '/api/listings') {const u=new URL(request.url,'http://127.0.0.1');const query=String(u.searchParams.get('q')||'').trim().toLowerCase();const found=query?listings.filter(item=>[item.title,item.location,item.area_locality,item.parcel_number,item.phone,item.description].join(' ').toLowerCase().includes(query)):listings;const dedupeEnabled=u.searchParams.get('dedupe')!=='0';const grouped=dedupeEnabled?deduplicateListings(found):found;const slim=grouped.map(({description,...item})=>item);const includeStats=u.searchParams.get('stats')==='1';return json(includeStats?{listings:slim,deduped:dedupeEnabled,raw_count:found.length,stats}:{listings:slim,deduped:dedupeEnabled,raw_count:found.length});}
  if (/^\/api\/listing\/\d+$/.test(path)) {const listing=listings.find(item=>String(item.id)===path.split('/').pop());return listing?json({listing}):json({error:'listing not found'},404);}
  if (path === '/api/status') return json(status);
  if (/^\/api\/listing\/\d+\/history$/.test(path)) return json({history:[]});
  const imageMatch = path.match(/^\/api\/listing\/(\d+)\/image$/);
  if (imageMatch) {
    const listing=listings.find(item=>String(item.id)===imageMatch[1]);
    if(!listing?.image_url)return json({error:'image unavailable'},404);
    let image;
    try { image = new URL(listing.image_url); } catch { return json({error:'image unavailable'},404); }
    if (image.protocol !== 'https:' || !imageHosts.has(image.hostname)) return json({error:'image host unavailable'},403);
    try {
      const remote = await fetch(image, {headers:{accept:'image/avif,image/webp,image/*;q=0.8,*/*;q=0.5',referer:listing.canonical_url}});
      const type = remote.headers.get('content-type') || '';
      if (!remote.ok || !type.startsWith('image/')) return json({error:'image unavailable'},502);
      response.writeHead(200, {'content-type':type, 'cache-control':'public, max-age=300'});
      return response.end(Buffer.from(await remote.arrayBuffer()));
    } catch { return json({error:'image unavailable'},502); }
  }
  if (path.startsWith('/api/')) return json({error:'Nieznany endpoint podglądu'},404);
  const file = resolve(root, '.' + (path === '/' ? '/index.html' : decodeURIComponent(path)));
  if (!file.startsWith(root.endsWith(sep)?root:root+sep)) return json({error:'Forbidden'},403);
  try {
    const extension = extname(file);
    let content = await readFile(file);
    if (extension === '.html') content = content.toString().replace('<body>','<body>'+banner).replace('<script src="https://telegram.org/js/telegram-web-app.js"></script>','');
    response.writeHead(200,{'content-type':({'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8'})[extension] || 'application/octet-stream'});
    response.end(content);
  } catch {json({error:'Not found'},404);}
}).listen(4173,'127.0.0.1',()=>console.log('Podgląd: http://127.0.0.1:4173 — dane przykładowe, bez skanów i alertów.'));
