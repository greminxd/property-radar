const select = selector => document.querySelector(selector);
const all = selector => [...document.querySelectorAll(selector)];
const defaults = {metrics:true, scan:true, scanOpen:false, dark:false, layout:'grid'};
const sections = {metrics:'.summary-grid', scan:'#scanSection'};
const escape = value => String(value ?? '').replace(/[&<>"']/g, token => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[token]));
const read = (key, fallback) => {try {return JSON.parse(localStorage.getItem(key)) ?? fallback;} catch {return fallback;}};
const write = (key, value) => {try {localStorage.setItem(key, JSON.stringify(value));return true;} catch {return false;}};
// A visual redesign gets an intentional clean start. In particular, do not
// carry the former dark dashboard preference into the light default theme.
const layoutStorageKey = 'radar:layout:v3';
const storedPreferences = read(layoutStorageKey, {});
const preferences = {...defaults, ...storedPreferences, dark: storedPreferences.dark === true};
let accountKey = 'radar:personal:anonymous', personal = {}, collection = 'all', selection = new Set(), records = [], refresh = () => {}, notify = () => {};
let distanceCaption='Od centrum profilu';
const keyOf = record => record.canonical_url;
const keysOf = record => [...new Set([record?.canonical_url, ...(Array.isArray(record?.dup_offers) ? record.dup_offers.map(o => o?.canonical_url) : [])].filter(Boolean))];
const datum = record => {
  for (const key of keysOf(record)) {
    const entry = personal[key];
    if (entry && Object.keys(entry).length) return entry;
  }
  return personal[keyOf(record)] || {};
};
function updateClusterPersonal(record, patch) {
  const base = datum(record);
  const next = {...base, ...patch};
  for (const key of keysOf(record)) personal[key] = {...(personal[key] || {}), ...next};
}
const number = (value, suffix) => value == null || !Number.isFinite(Number(value)) ? 'Nieustalone' : `${Number(value).toLocaleString('pl-PL', {maximumFractionDigits:1})} ${suffix}`;

export function locationEvidence(record) {
  const confidence = record.area_confidence || '';
  if (confidence.includes('egib-exact')) return 'EGiB · punkt geometrii działki';
  if (confidence.includes('location-geocode')) return 'Przybliżenie · środek miejscowości';
  if (/listing-geo|olx-api/.test(confidence)) return 'Punkt portalu · może być przybliżony';
  return 'Lokalizacja do weryfikacji';
}

function applyPreferences() {
  document.documentElement.dataset.theme = preferences.dark ? 'dark' : 'light';
  select('meta[name="theme-color"]').content = preferences.dark ? '#111827' : '#f6f7f9';
  try {window.Telegram?.WebApp?.setHeaderColor?.(preferences.dark ? '#111827' : '#f6f7f9');window.Telegram?.WebApp?.setBackgroundColor?.(preferences.dark ? '#111827' : '#f6f7f9');} catch {}
  Object.entries(sections).forEach(([name, selector]) => {const node=select(selector);if(node)node.classList.toggle('hidden', !preferences[name]);});
  const lastScan=select('#lastScan');if(lastScan)lastScan.classList.toggle('hidden', !preferences.metrics);
  const scanSection=select('#scanSection');if(scanSection)scanSection.open = preferences.scanOpen;
  const cards=select('#cards');if(cards)cards.dataset.layout = preferences.layout;
  all('[data-section]').forEach(input => {input.checked = preferences[input.dataset.section];});
  const darkTheme=select('#darkTheme');if(darkTheme)darkTheme.checked = preferences.dark;
  all('button[data-layout]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.layout === preferences.layout)));
}

function persistPersonal() {
  if (!write(accountKey, personal)) notify('Pamięć przeglądarki niedostępna — zmiany tylko do zamknięcia aplikacji.');
}

export function initializeWorkspace(user, render, toast) {
  accountKey = `radar:personal:v1:${user?.uid || user?.id || 'web'}`;
  personal = read(accountKey, {});
  if (!personal || typeof personal !== 'object' || Array.isArray(personal)) personal = {};
  refresh = render;
  notify = toast;
  applyPreferences();
}

export function matchesWorkspace(record) {
  const saved = datum(record);
  return collection === 'hidden' ? !!saved.hidden : !saved.hidden && (collection !== 'saved' || saved.saved);
}

export function decorateWorkspace(rows, visible) {
  records = rows;
  select('#savedCount').textContent = rows.filter(record => datum(record).saved && !datum(record).hidden).length;
  select('#hiddenCount').textContent = rows.filter(record => datum(record).hidden).length;
  const existing = new Set(rows.map(keyOf));
  selection = new Set([...selection].filter(key => existing.has(key)));
  all('#cards .card').forEach((element, index) => {
    const record = visible[index];
    if (!record) return;
    const personalData = datum(record);
    const saveSlot = element.querySelector('.card-save-control');
    const actionSlot = element.querySelector('.card-workspace-actions');
    if (saveSlot) saveSlot.innerHTML = `<button type="button" class="save-btn card-save-btn ${personalData.saved?'saved':''}" data-workspace-action="save" data-listing-id="${record.id}" aria-pressed="${!!personalData.saved}" aria-label="${personalData.saved?'Usuń z zapisanych':'Zapisz ofertę'}" title="${personalData.saved?'Usuń z zapisanych':'Zapisz ofertę'}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9L12 3Z"/></svg></button>`;
    if (actionSlot) actionSlot.innerHTML = `<button type="button" class="hide-btn card-icon-action" data-workspace-action="hide" data-listing-id="${record.id}" title="${personalData.hidden?'Przywróć ofertę':'Ukryj ofertę'}" aria-label="${personalData.hidden?'Przywróć ofertę':'Ukryj ofertę'}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 3l18 18M10.6 5.1A11.7 11.7 0 0 1 12 5c5.2 0 8.8 5 9.6 7-0.3.8-1.1 2.2-2.3 3.6M6.7 6.7C4.5 8.2 3 10.6 2.4 12c.8 2 4.4 7 9.6 7 1.5 0 2.9-.4 4.1-1M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg></button><label class="compare-check card-icon-action" title="Porównaj ofertę" aria-label="Porównaj ofertę"><input data-workspace-action="compare" data-listing-id="${record.id}" type="checkbox" ${selection.has(keyOf(record))?'checked':''}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3v18M17 7v14M3 7h8M13 11h8M3 13h8M13 17h8"/></svg></label>`;
  });
  all('#cards .table-icon-btn[data-workspace-action="save"]').forEach(control => {
    const record = rows.find(item => String(item.id) === String(control.dataset.listingId));
    if (!record) return;
    const saved = !!datum(record).saved;
    control.classList.toggle('saved', saved);
    control.setAttribute('aria-pressed', String(saved));
    control.setAttribute('aria-label', saved ? 'Usuń z zapisanych' : 'Zapisz ofertę');
    control.title = saved ? 'Usuń z zapisanych' : 'Zapisz ofertę';
  });
  all('#cards .table-icon-btn[data-workspace-action="hide"]').forEach(control => {
    const record = rows.find(item => String(item.id) === String(control.dataset.listingId));
    if (!record) return;
    const hidden = !!datum(record).hidden;
    control.setAttribute('aria-label', hidden ? 'Przywróć ofertę' : 'Ukryj ofertę');
    control.title = hidden ? 'Przywróć ofertę' : 'Ukryj ofertę';
  });
  all('#cards .table-compare-btn input').forEach(control => {
    const record = rows.find(item => String(item.id) === String(control.dataset.listingId));
    if (record) control.checked = selection.has(keyOf(record));
  });
  updateTray();
}

export function handleWorkspaceAction(target) {
  const control=target.closest?.('[data-workspace-action]');
  if(!control)return false;
  const record=records.find(item=>String(item.id)===String(control.dataset.listingId));
  if(!record)return false;
  const personalData=datum(record),key=keyOf(record),action=control.dataset.workspaceAction;
  if(action==='save'){updateClusterPersonal(record,{saved:!personalData.saved});persistPersonal();refresh();return true;}
  if(action==='hide'){updateClusterPersonal(record,{hidden:!personalData.hidden});persistPersonal();refresh();notify(personalData.hidden?'Oferta przywrócona':'Ukryta tylko u Ciebie. Przywrócisz ją w zakładce „Ukryte”.');return true;}
  if(action==='compare'){if(control.checked&&selection.size>=3){control.checked=false;notify('Porównaj maksymalnie 3 działki naraz.');return true;}if(control.checked)selection.add(key);else selection.delete(key);updateTray();return true;}
  return false;
}

export function toggleSaved(record) {
  const current=datum(record);
  updateClusterPersonal(record,{saved:!current.saved});
  persistPersonal();
  refresh();
}

export function setWorkspaceDistanceCaption(value) { distanceCaption=String(value||'Od centrum profilu'); }

export function decorateDetail(record) {
  const container = document.createElement('section');
  container.className = 'personal-note';
  container.innerHTML = `<p class="location-evidence">${escape(locationEvidence(record))} · odległość w linii prostej, nie dojazd.</p>${record.area_warning?`<p class="data-warning">${escape(record.area_warning)}</p>`:''}<label for="listingNote">Moja notatka <span>tylko na tym urządzeniu</span></label><textarea id="listingNote" maxlength="2000" placeholder="Dojazd, pytania do właściciela, wrażenia z oględzin…"></textarea>`;
  const textarea = container.querySelector('textarea');
  textarea.value = datum(record).note || '';
  textarea.onchange = () => {updateClusterPersonal(record,{note:textarea.value});persistPersonal();};
  select('#detailBody').append(container);
}

function updateTray() {
  select('#compareTray').classList.toggle('hidden', !selection.size);
  select('#compareCount').textContent = selection.size;
  select('#openCompare').disabled = selection.size < 2;
}

const workspaceSettings=select('#workspaceSettings');if(workspaceSettings)workspaceSettings.onclick = () => select('#workspaceDialog').showModal();
const closeWorkspace=select('[data-close-workspace]');if(closeWorkspace)closeWorkspace.onclick = () => select('#workspaceDialog').close();
all('[data-section]').forEach(input => input.onchange = () => {preferences[input.dataset.section] = input.checked;write(layoutStorageKey, preferences);applyPreferences();});
select('#darkTheme').onchange = event => {preferences.dark = event.target.checked;write(layoutStorageKey, preferences);applyPreferences();};
const scanSection=select('#scanSection');if(scanSection)scanSection.ontoggle = () => {preferences.scanOpen = scanSection.open;write(layoutStorageKey, preferences);};
const resetWorkspace=select('#resetWorkspace');if(resetWorkspace)resetWorkspace.onclick = () => {Object.keys(preferences).forEach(key=>delete preferences[key]);Object.assign(preferences, defaults);write(layoutStorageKey, preferences);applyPreferences();};
all('button[data-layout]').forEach(button => button.onclick = () => {preferences.layout = button.dataset.layout;write(layoutStorageKey, preferences);applyPreferences();refresh();});
all('[data-collection]').forEach(button => button.onclick = () => {collection = button.dataset.collection;all('[data-collection]').forEach(item => {item.classList.toggle('active', item === button);item.setAttribute('aria-pressed', String(item === button));});refresh();});
select('#clearCompare').onclick = () => {selection.clear();refresh();};
select('#closeCompare').onclick = () => select('#compareDialog').close();
select('#openCompare').onclick = () => {
  const chosen = records.filter(record => selection.has(keyOf(record)));
  const fields = [
    ['Cena', record => number(record.price, 'zł')], ['Powierzchnia', record => number(record.area_m2, 'm²')],
    ['Cena / m²', record => number(record.price_m2, 'zł/m²')], [distanceCaption, record => number(record.distance_km, 'km')],
    ['Lokalizacja', locationEvidence], ['Przeznaczenie', record => record.plot_type || 'Nieustalone'],
    ['Plan / WZ', record => record.planning_status || 'Nieustalone'], ['Moja notatka', record => datum(record).note || '—']
  ];
  select('#compareBody').innerHTML = `<div class="compare-scroll"><table><thead><tr><th scope="col">Parametr</th>${chosen.map(record => `<th scope="col">${escape(record.area_locality || record.location)}<small>${escape(record.title)}</small></th>`).join('')}</tr></thead><tbody>${fields.map(([label, value]) => `<tr><th scope="row">${label}</th>${chosen.map(record => `<td>${escape(value(record))}</td>`).join('')}</tr>`).join('')}</tbody></table></div><p class="muted">Dane deklarowane w ogłoszeniach. Zweryfikuj dokumenty i rzeczywiste granice przed zakupem.</p>`;
  select('#compareDialog').showModal();
};
applyPreferences();
