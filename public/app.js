import {initializeWorkspace, matchesWorkspace, decorateWorkspace, decorateDetail, toggleSaved, handleWorkspaceAction, setWorkspaceDistanceCaption} from './workspace.js?v=2301';
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
const tg=window.Telegram?.WebApp;
try{tg?.ready?.();tg?.expand?.();tg?.setHeaderColor?.('#f6f7f9');tg?.setBackgroundColor?.('#f6f7f9');tg?.setBottomBarColor?.('#f6f7f9')}catch{}
let listings=[],stats={},me=null,scanStatus=null,pollTimer=null,listingsRefreshAt=0,rejectTarget=null,scanActionError='',searchContext=null,searchTimer=null,searchAbort=null,loadedDedupe=true;
const state={types:new Set(),planning:new Set(),localities:new Set(),sources:new Set(),status:'active',age:'all',minArea:'',maxArea:'',maxPrice:'',maxPpm:'',onlyPhone:false,onlyParcel:false,onlyPriceChanges:false,dedupe:true};
const desiredDedupe=()=>state.dedupe&&!state.sources.size;
function listingsApiUrl({includeStats=false,query=''}={}){const p=new URLSearchParams();if(includeStats)p.set('stats','1');if(query)p.set('q',query);if(!desiredDedupe())p.set('dedupe','0');const qs=p.toString();return `/api/listings${qs?`?${qs}`:''}`;}
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[c]));
const icon=(name)=>{const paths={pin:'<path d="M12 21s6-5.4 6-11a6 6 0 1 0-12 0c0 5.6 6 11 6 11Z"/><circle cx="12" cy="10" r="2"/>',warn:'<path d="M10.3 3.8 2.5 18a2 2 0 0 0 1.8 3h15.4a2 2 0 0 0 1.8-3L13.7 3.8a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4m0 4h.01"/>',external:'<path d="M14 4h6v6"/><path d="m20 4-9 9"/><path d="M19 13v6a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h6"/>',phone:'<path d="M5 4h3l2 5-2 1.5a14 14 0 0 0 5.5 5.5L15 14l5 2v3c0 1.1-.9 2-2 2C10.3 21 3 13.7 3 6c0-1.1.9-2 2-2Z"/>',info:'<circle cx="12" cy="12" r="8"/><path d="M12 11v5m0-8h.01"/>',save:'<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9L12 3Z"/>',hide:'<path d="M3 3l18 18M10.6 5.1A11.7 11.7 0 0 1 12 5c5.2 0 8.8 5 9.6 7-.3.8-1.1 2.2-2.3 3.6M6.7 6.7C4.5 8.2 3 10.6 2.4 12c.8 2 4.4 7 9.6 7 1.5 0 2.9-.4 4.1-1M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',compare:'<path d="M7 3v18M17 7v14M3 7h8M13 11h8M3 13h8M13 17h8"/>',reject:'<path d="M12 3 3 20h18L12 3Z"/><path d="M12 9v4m0 3h.01"/>'};return `<svg class="ui-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${paths[name]||''}</svg>`};
const fmtGrouped=v=>Math.round(+v).toString().replace(/\B(?=(\d{3})+(?!\d))/g,'\u00a0');
const fmtMoney=v=>v==null?'—':`${fmtGrouped(v)} zł`,fmtArea=v=>v==null?'—':`${fmtGrouped(v)} m²`,fmtPpm=v=>v==null?'—':`${(+v).toFixed(2).replace('.',',')} zł/m²`;
const loc=r=>r.area_locality||r.location||'lokalizacja nieustalona';
const isArchived=r=>+r.active!==1||String(r.source_status||'').toLowerCase()==='archived';
function dateOnly(v){if(!v)return '—';try{return new Intl.DateTimeFormat('pl-PL',{dateStyle:'short',timeZone:'Europe/Warsaw'}).format(new Date(v))}catch{return String(v).slice(0,10)}}
function dateTime(v){if(!v)return '—';try{return new Intl.DateTimeFormat('pl-PL',{dateStyle:'short',timeStyle:'short',timeZone:'Europe/Warsaw'}).format(new Date(v))}catch{return String(v)}}
function marketDelta(r){if(!r.price_m2||!r.median_comparable)return null;return ((+r.price_m2-+r.median_comparable)/+r.median_comparable)*100}
function pct(v){return v==null?'—':`${v>=0?'+':''}${v.toFixed(1).replace('.',',')}%`}
function dealChip(r){const d=marketDelta(r);if(d==null)return '';if(d<=-15)return `<span class="deal-chip good">↓ ${Math.abs(d).toFixed(0)}% poniżej rynku</span>`;if(d<=-5)return `<span class="deal-chip good">↓ ${Math.abs(d).toFixed(0)}% poniżej</span>`;if(d>=20)return `<span class="deal-chip high">↑ ${d.toFixed(0)}% powyżej</span>`;return `<span class="deal-chip neutral">≈ rynek</span>`}
function sourceHost(url){try{return new URL(url).hostname.replace(/^www\./,'')}catch{return ''}}
function shortText(value,max=170){const t=String(value||'').replace(/\s+/g,' ').trim();return t.length>max?`${t.slice(0,max-1).trim()}…`:t}
function listingImage(r,extraClass=''){if(!r.image_url)return '';const proxy=r.id?`/api/listing/${encodeURIComponent(r.id)}/image`:r.image_url;return `<img class="listing-photo ${extraClass}" src="${esc(proxy)}" data-direct-src="${esc(r.image_url)}" loading="eager" decoding="async" referrerpolicy="no-referrer" alt="Zdjęcie z ogłoszenia: ${esc(r.title||'działka')}">`}
function bindListingImages(scope=document){scope.querySelectorAll?.('img.listing-photo').forEach(img=>{if(img.dataset.bound==='1')return;img.dataset.bound='1';const reveal=()=>img.closest('.photo,.detail-photo')?.classList.add('has-image');img.addEventListener('load',reveal);img.addEventListener('error',()=>{const direct=img.dataset.directSrc;if(img.dataset.directTried!=='1'&&direct&&img.src!==direct){img.dataset.directTried='1';img.src=direct;return}img.remove();});if(img.complete&&img.naturalWidth>0)reveal();});}
function locationFlag(r){const c=String(r.area_confidence||r.location_confidence||'').toLowerCase();return (!c||c.includes('unknown')||c.includes('unverified')||c.includes('nieustal'))?`<span class="verify-chip">${icon('warn')}lokalizacja do sprawdzenia</span>`:''}
function distanceLabel(){return `Od ${searchContext?.center?.name||'Bieśnika'}`}
function applySearchContext(data){searchContext=data?.center?data:null;setWorkspaceDistanceCaption(distanceLabel());const name=searchContext?.center?.name||'Bieśnik',radius=searchContext?.center?.radius_km,extras=Object.keys(searchContext?.locality_radius_overrides||{});const extraLabel=extras.length?` + ${extras.join(', ')}`:'';const scope=`${name}${radius?` · ≤${radius} km`:''}${extraLabel}`;$('#regionChip').textContent=scope;$('#footerScope').textContent=`Property Radar · ${scope}`;$('#loginScopeTitle').textContent='Oferty działek';$('#loginScopeText').textContent=radius?`Działki na sprzedaż w promieniu ${radius} km od ${name}${extraLabel}.`:'Działki na sprzedaż w okolicy Bieśnika.';if(listings.length)render()}

function toast(s){const e=$('#toast');e.textContent=s;e.classList.add('show');setTimeout(()=>e.classList.remove('show'),2400)}
async function api(path,opts={}){const read=!opts.method||String(opts.method).toUpperCase()==='GET';const url=read?`${path}${path.includes('?')?'&':'?'}_=${Date.now()}`:path;const r=await fetch(url,{credentials:'include',cache:'no-store',...opts,headers:{'content-type':'application/json','cache-control':'no-cache',...(opts.headers||{})}});let b={};try{b=await r.json()}catch{}if(!r.ok)throw Object.assign(new Error(b.error||`HTTP ${r.status}`),{status:r.status});return b}
async function telegramAutoLogin(){if(!tg?.initData)return false;try{await api('/api/auth/telegram',{method:'POST',body:JSON.stringify({initData:tg.initData})});return true}catch{return false}}
async function boot(){try{me=(await api('/api/me')).user;showApp();await load();startPolling();return}catch(e){if(e.status!==401)console.warn(e)}if(await telegramAutoLogin()){me=(await api('/api/me')).user;showApp();await load();startPolling();return}$('#login').classList.remove('hidden')}
function showApp(){initializeWorkspace(me,render,toast);$('#login').classList.add('hidden');$('#app').classList.remove('hidden');const admin=me?.role==='admin'||me?.uid==='web';$('#scanNowBtn').classList.toggle('hidden',!admin);$('#stopScanBtn').classList.toggle('hidden',!admin);api('/api/search-context').then(applySearchContext).catch(()=>applySearchContext(null))}
$('#loginForm').addEventListener('submit',async e=>{e.preventDefault();$('#loginError').textContent='';try{await api('/api/login',{method:'POST',body:JSON.stringify({password:$('#password').value})});me=(await api('/api/me')).user;showApp();await load();startPolling()}catch(x){$('#loginError').textContent=x.message}});
$('#logoutBtn').addEventListener('click',async()=>{try{await api('/api/logout',{method:'POST',body:'{}'})}finally{location.reload()}});
async function load(){const dedupeFlag=desiredDedupe(),query=$('#search')?.value.trim()||'';const [d,s]=await Promise.all([api(listingsApiUrl({includeStats:true,query})),api('/api/status').catch(()=>null)]);loadedDedupe=d.deduped!==false&&dedupeFlag;listings=d.listings||[];stats=d.stats||{};scanStatus=s||scanStatus;hydrateFilters();renderStats();syncStateToInputs();render();renderScan()}
function renderStats(){$('#marketMedian').textContent=fmtPpm(stats.median_ppm);$('#marketMean').textContent=fmtPpm(stats.avg_ppm);$('#statActive').textContent=stats.plots||0;$('#stat30').textContent=stats.published30||0;$('#statPhone').textContent=stats.with_phone||0;$('#statBlocked').textContent=stats.blocked_urls||0;$('#lastScan').textContent=`${dateTime(stats.last_scan?.finished_at)}${stats.last_scan?` · ${stats.last_scan.healthy_sources||0}/${stats.last_scan.total_sources||0} źródeł`:''}`}
function renderScan(){
  if(!scanStatus)return;
  const name=String(scanStatus.scan_state||'idle'),p=scanStatus.scan_progress||{};
  const running=['running','queued','cancelling'].includes(name),done=+p.done_sources||0,total=+p.total_sources||0;
  let pc=total?Math.min(100,Math.round(done/total*100)):(running?4:0);
  if(name==='running'&&total&&done>=total)pc=96;
  $('#scanCommand').classList.toggle('running',running);$('#scanCompactStatus').textContent=running?`W toku · ${done}/${total} źródeł`:name==='error'||name==='stale'?'Wymaga uwagi':scanStatus.last_scan?.status==='warning'?'Skan częściowy · sprawdź źródła':'Ostatni: '+dateTime(scanStatus.last_scan?.finished_at);
  const labels={running:'SKANUJE',queued:'W KOLEJCE',cancelling:'ZATRZYMYWANIE',error:'BŁĄD',stale:'ZAWIESZONY',cancelled:'ZATRZYMANY',idle:'GOTOWY'};
  const badge=$('#scanStateBadge');badge.textContent=labels[name]||'GOTOWY';badge.className=`state-badge ${running?'live':name==='error'||name==='stale'?'error':'ready'}`;
  $('#scanHeadline').textContent=name==='cancelled'?'Skan zatrzymany':name==='running'?'Skan w toku':name==='queued'?'Skan w kolejce':name==='cancelling'?'Zatrzymywanie skanu':name==='error'?'Skan zakończony błędem':name==='stale'?'Skan prawdopodobnie zawieszony':'Skan gotowy';
  const heartbeat=p.heartbeat_at?Math.max(0,Math.round((Date.now()-new Date(p.heartbeat_at).getTime())/1000)):null;
  const elapsed=Number(p.elapsed_s||0);
  const control=scanStatus.scan_control||{};
  let phase=scanActionError||scanStatus.system?.scan_phase?.value||(running?'Skanowanie…':'Oczekiwanie na następny skan.');
  if(!scanActionError&&running&&elapsed>0)phase+=` · ${Math.floor(elapsed/60)}:${String(elapsed%60).padStart(2,'0')}`;
  if(!scanActionError&&running&&heartbeat!=null)phase+=` · sygnał ${heartbeat}s temu`;
  if(!scanActionError&&me?.role==='admin'&&!control.configured&&!running)phase='Sterowanie skanem: brak GITHUB_DISPATCH_TOKEN w Workerze.';
  $('#scanPhase').textContent=phase;
  $('#scanProgressBar').style.width=`${pc}%`;
  $('#scanProgressText').textContent=total?`${done}/${total} · ${pc}%${heartbeat!=null&&running?` · AKTYWNY`:''}`:(running?'LIVE · GitHub Actions':'—');
  $('#scanDownloaded').textContent=Number(p.downloaded_records||0).toLocaleString('pl-PL');
  $('#scanAccepted').textContent=Number(p.accepted_records||0).toLocaleString('pl-PL');
  $('#scanNext').textContent=scanStatus.next_scan||'—';
  $('#scanStarted').textContent=running?dateTime(scanStatus.system?.scan_started_at?.value||scanStatus.system?.scan_requested_at?.value):dateTime(scanStatus.last_scan?.finished_at);
  const src=Array.isArray(p.sources)?p.sources:[];
  $('#scanSources').innerHTML=src.length?src.map(x=>{const c=x.status==='done'?(x.healthy?'done':'warn'):x.status==='running'?'running':'';return `<span class="source-chip ${c}" title="${esc(x.error||'')}">${esc(x.name||'?')}${x.status==='done'&&x.records!=null?` · ${x.records}`:''}</span>`}).join(''):(running?'<span class="source-chip running">GitHub Actions uruchamia skaner…</span>':'<span class="source-chip">Szczegóły pojawią się podczas skanu.</span>');
  const admin=me?.role==='admin'||me?.uid==='web';
  $('#scanNowBtn').disabled=!admin||running;
  $('#stopScanBtn').disabled=!admin||!['running','queued'].includes(name);
}
let pollInFlight = null;
let pollingStarted = false;

function isScanRunning(status = scanStatus) {
    return ['running', 'queued', 'cancelling']
        .includes(status?.scan_state);
}

function schedulePolling() {
    clearTimeout(pollTimer);

    if (!pollingStarted || document.hidden || !me) return;

    pollTimer = setTimeout(
        () => poll(),
        isScanRunning() ? 2500 : 60000
    );
}

async function poll(force = false) {
    if (!me || document.hidden) return;

    if (pollInFlight) {
        await pollInFlight;
        if (force) return poll(true);
        return;
    }

    clearTimeout(pollTimer);

    pollInFlight = (async () => {
        try {
            const wasRunning = isScanRunning();

            scanStatus = await api('/api/status?light=1');
            renderScan();

            const running = isScanRunning();
            const now = Date.now();

            const scanChanged =
                stats.last_scan?.finished_at !==
                scanStatus.last_scan?.finished_at;

            if (
                force ||
                scanChanged ||
                (wasRunning && !running) ||
                (running && now - listingsRefreshAt > 15000)
            ) {
                const query = $('#search').value.trim();
                const dedupeFlag = desiredDedupe();
                const d = await api(listingsApiUrl({includeStats:true,query}));

                loadedDedupe = d.deduped !== false && dedupeFlag;
                listings = d.listings || [];
                stats = d.stats || {};
                listingsRefreshAt = Date.now();

                hydrateFilters();
                renderStats();
                render();
            }
        } catch (e) {
            console.warn('poll', e);
        }
    })();

    try {
        await pollInFlight;
    } finally {
        pollInFlight = null;
        schedulePolling();
    }
}

function startPolling() {
    pollingStarted = true;

    if (!scanStatus && !document.hidden) {
        poll();
    } else {
        schedulePolling();
    }
}

document.addEventListener('visibilitychange', () => {
    clearTimeout(pollTimer);

    if (!document.hidden && pollingStarted && me) {
        poll();
    }
});

$('#refreshScanBtn').addEventListener('click', () => poll(true));

$('#scanNowBtn').addEventListener('click', async () => {
    scanActionError = '';
    renderScan();

    try {
        const d = await api('/api/scan', {
            method: 'POST',
            body: '{}'
        });

        toast(d.message || 'Skan zlecony');
        await poll(true);
    } catch (e) {
        scanActionError = e.message || 'Nie udało się uruchomić skanu';
        renderScan();
        toast(scanActionError);
    }
});

$('#stopScanBtn').addEventListener('click', async () => {
    scanActionError = '';

    try {
        await api('/api/scan/stop', {
            method: 'POST',
            body: '{}'
        });

        toast('Zatrzymywanie skanu');
        await poll(true);
    } catch (e) {
        scanActionError = e.message || 'Nie udało się zatrzymać skanu';
        renderScan();
        toast(scanActionError);
    }
});
function uniq(k){return [...new Set(listings.map(x=>x[k]).filter(x=>x&&x!=='nieustalona'&&x!=='nieustalone'))].sort((a,b)=>String(a).localeCompare(String(b),'pl'))}
function checks(id,vals,set){const e=$(id);e.innerHTML=vals.map(v=>`<label><input type="checkbox" value="${esc(v)}" ${set.has(v)?'checked':''}><span>${esc(v)}</span></label>`).join('')}
function hydrateFilters(){checks('#localityFilters',[...new Set(listings.map(loc).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'pl')),state.localities);checks('#typeFilters',uniq('plot_type'),state.types);checks('#planningFilters',uniq('planning_status'),state.planning);const allSources=[...new Set(listings.flatMap(x=>[x.source,...(Array.isArray(x.dup_offers)?x.dup_offers.map(o=>o.source):[])]).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'pl'));checks('#sourceFilters',allSources,state.sources)}
function readSet(id,set){set.clear();$$(id+' input:checked').forEach(x=>set.add(x.value))}
function syncInputs(){readSet('#localityFilters',state.localities);readSet('#typeFilters',state.types);readSet('#planningFilters',state.planning);readSet('#sourceFilters',state.sources);state.status=$('#statusFilter').value;state.age=$('#ageFilter').value;state.minArea=$('#minArea').value;state.maxArea=$('#maxArea').value;state.maxPrice=$('#maxPrice').value;state.maxPpm=$('#maxPpm').value;state.onlyPhone=$('#onlyPhone').checked;state.onlyParcel=$('#onlyParcel').checked;state.onlyPriceChanges=$('#onlyPriceChanges').checked;const de=$('#dedupeOffers');if(de)state.dedupe=de.checked}
function syncStateToInputs(){$('#statusFilter').value=state.status;$('#ageFilter').value=state.age;$('#minArea').value=state.minArea;$('#maxArea').value=state.maxArea;$('#maxPrice').value=state.maxPrice;$('#maxPpm').value=state.maxPpm;$('#onlyPhone').checked=state.onlyPhone;$('#onlyParcel').checked=state.onlyParcel;$('#onlyPriceChanges').checked=state.onlyPriceChanges;const de=$('#dedupeOffers');if(de)de.checked=state.dedupe}
function ageDays(r){if(!r.published_at)return null;const t=new Date(r.published_at).getTime();return Number.isFinite(t)?(Date.now()-t)/86400000:null}
function freshnessBucket(r){const a=ageDays(r);if(a!=null&&a>=-.5&&a<=7)return 0;if(a!=null&&a<=30)return 1;return 2}
function freshnessLabel(bucket){return bucket===0?'Nowe · ostatnie 7 dni':bucket===1?'Świeże · 8–30 dni':'Starsze / data nieustalona'}
function match(r){const arch=isArchived(r);if(state.status==='active'&&arch)return false;if(state.status==='archived'&&!arch)return false;const a=ageDays(r);if(state.age==='unknown'&&a!=null)return false;if(!['all','unknown'].includes(state.age)&&(a==null||a>+state.age||a<-.5))return false;if(state.localities.size&&!state.localities.has(loc(r)))return false;if(state.types.size&&!state.types.has(r.plot_type))return false;if(state.planning.size&&!state.planning.has(r.planning_status))return false;if(state.sources.size&&!state.sources.has(r.source)&&!(Array.isArray(r.dup_offers)&&r.dup_offers.some(o=>state.sources.has(o.source))))return false;if(state.minArea&&+r.area_m2<+state.minArea)return false;if(state.maxArea&&(r.area_m2==null||+r.area_m2>+state.maxArea))return false;if(state.maxPrice&&(r.price==null||+r.price>+state.maxPrice))return false;if(state.maxPpm&&(r.price_m2==null||+r.price_m2>+state.maxPpm))return false;if(state.onlyPhone&&!r.phone)return false;if(state.onlyParcel&&!r.parcel_number)return false;if(state.onlyPriceChanges&&!r.last_meaningful_price_change_at)return false;return true}
function sorted(rows){const m=$('#sort').value,n=(v,d=0)=>v!=null&&v!==''&&Number.isFinite(+v)?+v:d;return [...rows].sort((a,b)=>m==='freshness'?(freshnessBucket(a)-freshnessBucket(b)||new Date(b.published_at||b.first_seen||0)-new Date(a.published_at||a.first_seen||0)):m==='priceAsc'?n(a.price,Infinity)-n(b.price,Infinity):m==='priceDesc'?n(b.price)-n(a.price):m==='ppm'?n(a.price_m2,Infinity)-n(b.price_m2,Infinity):m==='distance'?n(a.distance_km,Infinity)-n(b.distance_km,Infinity):m==='areaDesc'?n(b.area_m2)-n(a.area_m2):m==='updated'?new Date(b.updated_at||b.last_seen||0)-new Date(a.updated_at||a.last_seen||0):new Date(b.published_at||b.first_seen||0)-new Date(a.published_at||a.first_seen||0))}
function activeFilterCount(){return state.localities.size+state.types.size+state.planning.size+state.sources.size+['minArea','maxArea','maxPrice','maxPpm'].filter(k=>state[k]).length+[state.onlyPhone,state.onlyParcel,state.onlyPriceChanges,state.status!=='active',state.age!=='all',!state.dedupe].filter(Boolean).length}
function clusterOthers(r){return Array.isArray(r?.dup_offers)?r.dup_offers.filter(o=>o?.canonical_url&&o.canonical_url!==r.canonical_url):[]}
function card(r){
  const d=r.distance_km==null?'':`${(+r.distance_km).toFixed(1)} km`,admin=me?.role==='admin'||me?.uid==='web';
  const img=listingImage(r),src=esc(r.source||'Źródło'),others=clusterOthers(r);
  const extra=others.length?`<b class="source-extra">+${others.length}</b>`:'',extraTitle=others.length?` title="Również na: ${esc(others.map(o=>o.source).join(', '))}"`:'';
  const facts=[fmtArea(r.area_m2),loc(r),d,r.published_at?dateOnly(r.published_at):''].filter(value=>value&&value!=='—');
  return `<article class="card ${isArchived(r)?'archived-card':''}" data-card-detail="${r.id}" tabindex="0">
    <div class="photo">${img}<div class="photo-fallback"><b>Brak zdjęcia</b><span>Otwórz szczegóły oferty</span></div><div class="photo-top"><span class="source-tag"${extraTitle}>${src}${extra}</span>${isArchived(r)?'<span class="archive-chip">Archiwalna</span>':''}<span class="card-save-control"></span></div></div>
    <div class="card-body">
      <div class="price-row"><strong>${fmtMoney(r.price)}</strong><span>${fmtPpm(r.price_m2)}</span></div>
      <p class="card-facts">${facts.map(fact=>`<span>${esc(fact)}</span>`).join('')}</p>
      <h3><button class="title-link" type="button" data-detail="${r.id}">${esc(r.title||'Działka na sprzedaż')}</button></h3>
      <div class="card-footer"><button class="detail-btn" type="button" data-detail="${r.id}">Szczegóły</button><a class="card-external" href="${esc(r.canonical_url)}" target="_blank" rel="noopener">Otwórz ofertę <span aria-hidden="true">↗</span></a><span class="card-workspace-actions"></span>${admin?`<button class="more-btn" data-reject="${r.id}" title="Błędna oferta" aria-label="Oznacz jako błędną ofertę">•••</button>`:''}</div>
    </div>
  </article>`
}
function renderCards(rows){if(!rows.length)return `<div class="empty"><b>Brak ofert dla tego filtra.</b><span>Spróbuj poszerzyć datę albo wyczyścić filtry.</span></div>`;if($('#sort').value!=='freshness'||state.age!=='all')return rows.map(card).join('');let out='',last=-1;for(const r of rows){const b=freshnessBucket(r);if(b!==last){out+=`<div class="age-section age-${b}"><span>${freshnessLabel(b)}</span></div>`;last=b}out+=card(r)}return out}
function tableIconButton(action,id,label,name,extra=''){return `<button type="button" class="table-icon-btn ${extra}" data-workspace-action="${action}" data-listing-id="${id}" title="${label}" aria-label="${label}">${icon(name)}</button>`}
function tableRow(r){const admin=me?.role==='admin'||me?.uid==='web',src=esc(r.source||'Źródło'),others=clusterOthers(r),extraTitle=others.length?` title="Również na: ${esc(others.map(o=>o.source).join(', '))}"`:'',img=listingImage(r,'table-photo'),distance=r.distance_km==null?'':`${(+r.distance_km).toFixed(1)} km`,place=[loc(r),distance].filter(Boolean).join(' · '),type=String(r.plot_type||'').trim(),showType=type&&!/^(—|nieustalon|do weryfikacji)/i.test(type);return `<tr class="${isArchived(r)?'archived-row':''}"><td class="table-offer"><div class="table-thumb">${img||'<span>Brak zdjęcia</span>'}</div><div class="table-offer-copy"><button type="button" class="table-title" data-detail="${r.id}">${esc(r.title||'Działka na sprzedaż')}</button><small>${esc(place||'Lokalizacja nieustalona')}</small></div></td><td class="table-price"><b>${fmtMoney(r.price)}</b><small>${fmtPpm(r.price_m2)}</small></td><td class="table-area"><b>${fmtArea(r.area_m2)}</b>${showType?`<small>${esc(type)}</small>`:''}</td><td class="table-source"><span class="table-source-pill"${extraTitle}>${src}${others.length?` +${others.length}`:''}</span>${r.published_at?`<small>${dateOnly(r.published_at)}</small>`:''}</td><td class="table-actions"><button type="button" class="table-icon-btn" data-detail="${r.id}" title="Szczegóły oferty" aria-label="Szczegóły oferty">${icon('info')}</button>${tableIconButton('save',r.id,'Zapisz ofertę','save')}<a class="table-icon-btn" href="${esc(r.canonical_url)}" target="_blank" rel="noopener" title="Otwórz ofertę" aria-label="Otwórz ofertę">${icon('external')}</a>${tableIconButton('hide',r.id,'Ukryj ofertę','hide')}<label class="table-icon-btn table-compare-btn" title="Porównaj ofertę" aria-label="Porównaj ofertę"><input data-workspace-action="compare" data-listing-id="${r.id}" type="checkbox">${icon('compare')}</label>${admin?`<button type="button" class="table-icon-btn table-reject-btn" data-reject="${r.id}" title="Oznacz jako błędną ofertę" aria-label="Oznacz jako błędną ofertę">${icon('reject')}</button>`:''}</td></tr>`}
function renderTable(rows){if(!rows.length)return renderCards(rows);return `<div class="table-scroll" tabindex="0" role="region" aria-label="Tabela ofert"><table class="listing-table"><thead><tr><th scope="col">Oferta</th><th scope="col">Cena</th><th scope="col">Powierzchnia</th><th scope="col">Źródło / data</th><th scope="col">Akcje</th></tr></thead><tbody>${rows.map(tableRow).join('')}</tbody></table></div>`}
function render(){syncInputs();const rows=sorted(listings.filter(record=>match(record)&&matchesWorkspace(record)));$('#resultCount').textContent=rows.length;
  const caption=$('#resultCount').nextElementSibling;
  const count=rows.reduce((n,r)=>n+Math.max(1,r.dup_offers?.length||0),0);
  if(caption)caption.textContent=loadedDedupe?'grup z '+count+' ogł.':'ogł.';
  $('#filterCount').textContent=activeFilterCount();const table=window.innerWidth>=840&&$('#cards').dataset.layout==='table';$('#cards').innerHTML=table?renderTable(rows):renderCards(rows);bindListingImages($('#cards'));decorateWorkspace(listings,rows)}
$('#cards').addEventListener('click',event=>{if(handleWorkspaceAction(event.target))return;const control=event.target.closest('[data-detail],[data-reject],[data-save]');if(control){if(control.dataset.detail)return showDetail(+control.dataset.detail);if(control.dataset.reject)return askReject(+control.dataset.reject);const record=listings.find(item=>+item.id===+control.dataset.save);if(record)toggleSaved(record);return}const cardTarget=event.target.closest('.card[data-card-detail]');if(cardTarget&&!event.target.closest('a,button,input,label'))showDetail(+cardTarget.dataset.cardDetail)});
$('#cards').addEventListener('keydown',event=>{if((event.key==='Enter'||event.key===' ')&&event.target.matches('.card[data-card-detail]')){event.preventDefault();showDetail(+event.target.dataset.cardDetail)}});
$('#cards').addEventListener('change',event=>{handleWorkspaceAction(event.target)});
let resizeRenderTimer;
window.addEventListener('resize',()=>{
  if($('#cards')?.dataset.layout!=='table')return;
  clearTimeout(resizeRenderTimer);
  resizeRenderTimer=setTimeout(render,80);
});
async function showDetail(id){
  let base=listings.find(x=>+x.id===id);if(!base)return;let r=base,history=[];try{const [detail,historyResult]=await Promise.all([api(`/api/listing/${id}`),api(`/api/listing/${id}/history`)]);const srv=detail.listing||{};r={...base,...srv,dup_offers:base.dup_offers,dup_count:base.dup_count,phone:srv.phone||base.phone,parcel_number:srv.parcel_number||base.parcel_number,parcel_id:srv.parcel_id||base.parcel_id,image_url:srv.image_url||base.image_url,lat:base.lat??srv.lat,lon:base.lon??srv.lon,distance_km:base.distance_km??srv.distance_km};history=historyResult.history||[]}catch{}
  const delta=marketDelta(r),admin=me?.role==='admin'||me?.uid==='web',host=sourceHost(r.canonical_url),img=listingImage(r,'detail-photo-img');
  const offers=Array.isArray(r.dup_offers)&&r.dup_offers.length>1?r.dup_offers:[];
  const clusterHtml=offers.length?`<div class="cluster-box"><span>Ta sama działka na ${offers.length} portalach</span><div class="cluster-links">${offers.map(o=>`<a class="cluster-link${o.canonical_url===r.canonical_url?' current':''}" href="${esc(o.canonical_url)}" target="_blank" rel="noopener"><b>${esc(o.source||'Portal')}</b><span>${fmtMoney(o.price)}</span>${icon('external')}</a>`).join('')}</div></div>`:'';
  const grid=[['Powierzchnia',fmtArea(r.area_m2)],['Cena / m²',fmtPpm(r.price_m2)],['Cena vs podobne',pct(delta)],[distanceLabel(),r.distance_km==null?'—':`${(+r.distance_km).toFixed(1)} km`],['Typ',r.plot_type||'nieustalona'],['Plan / WZ',r.planning_status||'nieustalone'],['Nr działki',r.parcel_number||'—'],['ID EGiB',r.parcel_id||'—'],['Telefon',r.phone||'brak / ukryty'],['Dodano w portalu',dateTime(r.published_at)],['Odświeżono w portalu',dateTime(r.updated_at)],['Pierwszy raz w Radarze',dateTime(r.first_seen)],['Ostatnio widziana',dateTime(r.last_seen)]];
  $('#detailBody').innerHTML=`<div class="detail-content">
    ${r.image_url?`<a class="detail-photo" href="${esc(r.canonical_url)}" target="_blank" rel="noopener">${img}<span>Zdjęcie z ogłoszenia · otwórz ${esc(r.source||'źródło')} ${icon('external')}</span></a>`:''}
    <div class="detail-kicker">${esc(r.source||'?')} · ${esc(host||'źródło')}${offers.length?` · +${offers.length-1} kopii`:''}</div><h2>${esc(r.title||'Oferta')}</h2>
    <div class="detail-location">${icon('pin')} ${esc(loc(r))}${r.distance_km==null?'':` · ${(+r.distance_km).toFixed(1)} km ${distanceLabel().toLowerCase()}`}</div>
    <a class="detail-source-url" href="${esc(r.canonical_url)}" target="_blank" rel="noopener">${esc(r.canonical_url)} ${icon('external')}</a>
    ${clusterHtml}
    <div class="detail-price"><strong>${fmtMoney(r.price)}</strong><span>${fmtPpm(r.price_m2)}</span></div>
    <div class="detail-grid">${grid.map(([a,b])=>`<div><span>${esc(a)}</span><b>${esc(b)}</b></div>`).join('')}</div>
    ${r.median_comparable?`<div class="market-box"><span>Porównanie ceny za m²</span><b>${pct(delta)} vs mediana ${fmtPpm(r.median_comparable)}</b><small>${r.comparable_count||0} podobnych ofert · ${esc(r.comparison_quality||'')}</small></div>`:''}
    ${r.description?`<div class="description"><h3>Opis z ogłoszenia</h3>${esc(r.description)}</div>`:''}
    <div class="history"><h3>Historia ceny</h3>${history.length?history.map(x=>`<div class="history-row"><span>${dateTime(x.seen_at)}</span><b>${fmtMoney(x.price)}</b></div>`).join(''):'<div class="muted">Brak zarejestrowanych zmian ceny.</div>'}</div>
    <div class="detail-actions"><a class="btn primary" href="${esc(r.canonical_url)}" target="_blank" rel="noopener">Otwórz ${esc(r.source||'ogłoszenie')} ${icon('external')}</a>${r.phone?`<a class="btn soft" href="tel:${esc(r.phone)}">${icon('phone')} ${esc(r.phone)}</a>`:''}${admin?`<button class="btn danger-soft" data-detail-reject="${r.id}">Błędna oferta · usuń</button>`:''}</div>
  </div>`;
  bindListingImages($('#detailBody'));decorateDetail(r);$('#detailDialog').showModal();const b=$('[data-detail-reject]');if(b)b.addEventListener('click',()=>{$('#detailDialog').close();askReject(+b.dataset.detailReject)})
}
function askReject(id){rejectTarget=id;$('#rejectDialog').showModal()}
$('#rejectCancel').addEventListener('click',()=>{$('#rejectDialog').close();rejectTarget=null});$('#rejectConfirm').addEventListener('click',async()=>{if(!rejectTarget)return;const id=rejectTarget;$('#rejectConfirm').disabled=true;try{await api(`/api/listing/${id}/reject`,{method:'POST',body:JSON.stringify({reason:'manual-invalid'})});await searchListings();stats.blocked_urls=(+stats.blocked_urls||0)+1;stats.total_rows=Math.max(0,(+stats.total_rows||0)-1);stats.plots=Math.max(0,(+stats.plots||0)-1);renderStats();toast('Oferta usunięta i zablokowana');$('#rejectDialog').close()}catch(e){toast(e.message)}finally{$('#rejectConfirm').disabled=false;rejectTarget=null}});
$('#detailClose').addEventListener('click',()=>$('#detailDialog').close());$('#detailDialog').addEventListener('click',e=>{if(e.target===$('#detailDialog'))$('#detailDialog').close()});
async function searchListings(){const query=$('#search').value.trim(),dedupeFlag=desiredDedupe();searchAbort?.abort();searchAbort=new AbortController();try{const data=await api(listingsApiUrl({includeStats:false,query}),{signal:searchAbort.signal});if(query!==$('#search').value.trim())return;loadedDedupe=data.deduped!==false&&dedupeFlag;listings=data.listings||[];hydrateFilters();render()}catch(error){if(error.name!=='AbortError')console.warn('search',error)}}
$('#search').addEventListener('input',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(searchListings,150)});$('#sort').addEventListener('change',render);
function resetFilters(){state.types.clear();state.planning.clear();state.localities.clear();state.sources.clear();state.status='active';state.age='all';state.minArea='';state.maxArea='';state.maxPrice='';state.maxPpm='';state.onlyPhone=false;state.onlyParcel=false;state.onlyPriceChanges=false;state.dedupe=true;syncStateToInputs();hydrateFilters()}
function openFilters(){hydrateFilters();syncStateToInputs();$('#filters').classList.add('open');$('#filters').inert=false;$('#filters').setAttribute('aria-hidden','false');$('#filtersClose').focus();$('#backdrop').classList.remove('hidden')}function closeFilters(){$('#filters').classList.remove('open');$('#filters').inert=true;$('#filters').setAttribute('aria-hidden','true');$('#filtersBtn').focus();$('#backdrop').classList.add('hidden')}
$('#filtersBtn').addEventListener('click',openFilters);$('#filtersClose').addEventListener('click',closeFilters);$('#backdrop').addEventListener('click',closeFilters);$('#applyFilters').addEventListener('click',async()=>{syncInputs();closeFilters();if(loadedDedupe!==desiredDedupe()){await searchListings()}else{render()}});$('#clearFilters').addEventListener('click',async()=>{resetFilters();if(loadedDedupe!==desiredDedupe()){await searchListings()}else{render()}});
document.addEventListener('keydown',event=>{
  if(!$('#filters').classList.contains('open'))return;
  if(event.key==='Escape'){event.preventDefault();closeFilters()}
  if(event.key==='Tab'){
    const controls=$$('#filters button, #filters input, #filters select').filter(element=>!element.disabled);
    const first=controls[0],last=controls[controls.length-1];
    if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus()}
    else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus()}
  }
});
boot();
