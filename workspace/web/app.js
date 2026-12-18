'use strict';
// Vesper — single-owner shared room chat PWA. Vanilla JS, no dependencies.

const NS = 'http://www.w3.org/2000/svg';
const AGENT_ICONS = new Set(['note', 'codex', 'claude', 'gemini', 'grok', 'hermes']);
const DEFAULT_AGENTS = ['note'];
const MAX_SOURCES = 3;
const NEW = '_new'; // storage key for a draft typed before any room exists
// Short labels for tight spots (composer pill, sidebar). Full server names stay in tooltips and the picker.
const SHORT_NAMES = { note: 'Note', codex: 'ChatGPT', claude: 'Claude', gemini: 'Gemini', grok: 'Grok', hermes: 'Hermes', chatgpt: 'ChatGPT', openai: 'ChatGPT' };
const HANDOFF_TARGETS = ['Claude', 'ChatGPT', 'Grok', 'Gemini', 'Hermes'];
const HANDOFF_FOR_AGENT = { claude: 'Claude', codex: 'ChatGPT', chatgpt: 'ChatGPT', openai: 'ChatGPT', grok: 'Grok', gemini: 'Gemini', hermes: 'Hermes' };
const MEMORY_COPY = 'Each agent you use here can receive earlier messages, notes and attachments. Long histories may be shortened.';

const ui = Object.fromEntries([
  'sidebar', 'scrim', 'roomList', 'agentList', 'deviceCount', 'mode', 'roomName', 'welcome', 'greeting',
  'today', 'clock', 'thread', 'messages', 'composer', 'draft', 'send', 'chosenAgent', 'attachments',
  'notice', 'toast', 'panel', 'panelTitle', 'panelBody',
].map(id => [id, document.getElementById(id)]));

const store = {
  get(k, d = null) {
    try { const v = localStorage.getItem('vesper.' + k); return v === null ? d : JSON.parse(v); } catch { return d; }
  },
  set(k, v) {
    try {
      if (v === null || v === undefined || v === '' || (Array.isArray(v) && !v.length)) localStorage.removeItem('vesper.' + k);
      else localStorage.setItem('vesper.' + k, JSON.stringify(v));
    } catch { /* storage full or disabled */ }
  },
};

let S = null;            // last good /api/state
let online = false;      // last /api/state succeeded
let activeId = store.get('room');
let room = null;         // detail of activeId
let roomSig = '', renderedRoomId = null;
let roomsSig = '', agentsSig = '', attachSig = '';
let stateSeq = 0, roomSeq = 0, panelSeq = 0;
let pollTimer = 0, toastTimer = 0, installEvt = null;
const sending = new Set();
const nextTurn = new Map();
const selectedOptions = () => nextTurn.get(key()) || {};
const shared = () => S?.mode === 'tailscale';
const topicOf = s => s.title.replace(/-(?:posted|history)$/, '');
const feeds = () => (S?.sources || []).filter(s => s.kind === 'lane');
const topics = () => [...new Set(feeds().map(topicOf))].sort((a,b) => a==='main' ? -1 : b==='main' ? 1 : a.localeCompare(b));
const titleCase = t => ({ x:'X', youtube:'YouTube', linkedin:'LinkedIn', main:'Main' })[t] || t.charAt(0).toUpperCase()+t.slice(1);
const labelOf = s => s.title.endsWith('-posted') ? 'Posts' : s.title.endsWith('-history') ? 'History' : 'Conversation';
const sourceName = (m,id,i) => m.labels?.[i] || sourceById(id)?.title || 'Evidence ' + (i+1);
const mobile = matchMedia('(max-width: 800px)');
const touch = matchMedia('(hover: none) and (pointer: coarse)');

// ---------- helpers ----------
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = text;
  return n;
}
function button(cls, text) { const b = el('button', cls, text); b.type = 'button'; return b; }
function icon(id) {
  const s = document.createElementNS(NS, 'svg');
  s.setAttribute('class', 'icon');
  s.setAttribute('aria-hidden', 'true');
  const u = document.createElementNS(NS, 'use');
  u.setAttribute('href', '#i-' + id);
  s.append(u);
  return s;
}
const agentIcon = id => (AGENT_ICONS.has(id) ? id : 'server');
const agentById = id => (S?.agents || []).find(a => a.id === id);
const agentName = id => agentById(id)?.name || (id === 'note' ? 'Note' : id || 'Unknown');
function shortName(id) {
  if (SHORT_NAMES[id]) return SHORT_NAMES[id];
  const full = agentName(id);
  return full.split(/\s+[-–—(·|:]/)[0].trim() || full;
}
// Note never contacts an AI, so it is usable unless the server explicitly marks it unavailable.
const agentOk = id => (id === 'note' ? agentById('note')?.available ?? true : !!agentById(id)?.available);
const sourceMissing = id => online && Array.isArray(S?.sources) && !sourceById(id);
const sourceById = id => (S?.sources || []).find(s => s.id === id);
const sourceTitle = id => sourceById(id)?.title || id;
const roomMeta = id => (S?.rooms || []).find(r => r.id === id);
const key = () => activeId || NEW;
const pad = n => String(n).padStart(2, '0');

function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
  const h = [...b].map(x => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}
function fmtTime(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return '';
  const t = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return d.toDateString() === new Date().toDateString() ? t : `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${t}`;
}
function notice(msg) { ui.notice.textContent = msg || ''; ui.notice.hidden = !msg; }
function toast(msg) {
  ui.toast.textContent = msg;
  ui.toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { ui.toast.hidden = true; }, 3500);
}

async function api(path, opts = {}) {
  const init = { cache: 'no-store', headers: { Accept: 'application/json' } };
  if (opts.body !== undefined) {
    init.method = 'POST';
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  let res;
  try { res = await fetch(path, init); } catch {
    const e = new Error(navigator.onLine ? 'server unreachable' : 'you are offline');
    e.status = 0;
    throw e;
  }
  let data = null;
  try { data = await res.json(); } catch { /* empty or non-JSON body */ }
  if (!res.ok) {
    const e = new Error(data?.error || `HTTP ${res.status}`);
    e.status = res.status;
    throw e;
  }
  return data ?? {};
}

// Move per-room local data (draft, attachments, agent, pending request, handoff draft) between keys
// without overwriting. Drafts are merged. Anything that cannot be moved stays where it was (never discarded).
function migrate(from, to) {
  for (const p of ['draft', 'src', 'agent', 'pending', 'handoff']) {
    const v = store.get(`${p}.${from}`);
    if (!v) continue;
    const cur = store.get(`${p}.${to}`);
    if (!cur) store.set(`${p}.${to}`, v);
    else if (p === 'draft' && cur !== v) store.set(`${p}.${to}`, `${cur}\n\n${v}`);
    else if (JSON.stringify(cur) !== JSON.stringify(v)) continue;
    store.set(`${p}.${from}`, null);
  }
}

// ---------- agent / attachments / draft ----------
function chosen() {
  const stored = store.get('agent.' + key());
  if (stored) return stored;
  const last = (room && room.id === activeId && room.agent) || roomMeta(activeId)?.agent;
  if (last) return last;
  return DEFAULT_AGENTS.find(id => agentById(id)?.available) || null;
}
function selectAgent(id) {
  store.set('agent.' + key(), id);
  notice('');
  renderChosen();
  renderAgents();
  closeNav();
}
const attached = () => store.get('src.' + key(), []);
function setAttached(list) { store.set('src.' + key(), list); renderAttachments(); }
function toggleSource(id) {
  const l = attached();
  const i = l.indexOf(id);
  if (i >= 0) l.splice(i, 1);
  else if (l.length >= MAX_SOURCES) { toast(`Up to ${MAX_SOURCES} sources per message`); return false; }
  else l.push(id);
  setAttached(l);
  return true;
}
function loadDraft() { ui.draft.value = store.get('draft.' + key(), ''); renderBusy(); }

// Replace a list's children while keeping keyboard focus on the equivalent row (matched by data attribute).
function replaceKeepingFocus(box, attr, nodes) {
  const f = box.contains(document.activeElement) ? document.activeElement.closest(`[data-${attr}]`)?.dataset[attr] : null;
  box.replaceChildren(...nodes);
  if (f) box.querySelector(`[data-${attr}="${CSS.escape(f)}"]`)?.focus();
}

// ---------- rendering ----------
// Lists are only rebuilt when their visible content changes, so polling never steals focus or hover.
function renderRooms() {
  const rooms = S?.rooms || [];
  const sig = JSON.stringify([activeId, rooms.map(r => [r.id, r.name, r.count, r.preview])]);
  if (sig === roomsSig) return;
  roomsSig = sig;
  replaceKeepingFocus(ui.roomList, 'room', rooms.map(r => {
    const b = button('room-row');
    b.dataset.room = r.id;
    if (r.preview) b.title = r.preview;
    if (r.id === activeId) { b.classList.add('selected'); b.setAttribute('aria-current', 'true'); }
    b.append(icon('hash'), el('span', 'room-name', r.name || 'Untitled'));
    if (r.count > 0) b.append(el('small', 'count', String(r.count)));
    return b;
  }));
}
function renderAgents() {
  const cur = chosen(), agents = (S?.agents || []).filter(a => a.id !== 'note');
  const sig = JSON.stringify([cur, agents.map(a => [a.id, a.name, !!a.available, a.detail])]);
  if (sig === agentsSig) return;
  agentsSig = sig;
  replaceKeepingFocus(ui.agentList, 'agent', agents.map(a => {
    const b = button('agent-row');
    b.dataset.agent = a.id;
    const full = a.name || a.id;
    b.title = a.available ? `${full}${a.detail ? ' · ' + a.detail : ''}` : `${full} is unavailable: ${a.detail || 'no reason given'}`;
    b.setAttribute('aria-label', a.available ? full : `${full}, unavailable`);
    if (!a.available) b.setAttribute('aria-disabled', 'true');
    if (a.id === cur) { b.classList.add('selected'); b.setAttribute('aria-current', 'true'); }
    const dot = el('i', 'dot');
    if (a.available) dot.classList.add('online');
    b.append(icon(agentIcon(a.id)), el('span', null, shortName(a.id)), dot);
    return b;
  }));
}
function unavailableReason(id) {
  return agentById(id)?.detail || (online ? 'not reported by the server' : 'server unreachable');
}
function renderTools() {
  const b = document.getElementById('toolsBtn'), o = selectedOptions();
  const labels = [o.recall && 'Search memory', o.tools && 'Tools', S?.apps?.[o.app]].filter(Boolean);
  b.classList.toggle('active', !!labels.length);
  b.title = labels.length ? 'Next message · ' + labels.join(' · ') : 'Memory and tools';
  b.setAttribute('aria-label', b.title);
  const flags = document.getElementById('activeTools');
  flags.hidden = !labels.length;
  flags.textContent = labels.length ? 'Next message · ' + labels.join(' · ') : '';
}
function renderChosen() {
  renderTools();
  const id = chosen(), a = agentById(id), ok = !!id && agentOk(id), short = id ? shortName(id) : '';
  ui.chosenAgent.replaceChildren(icon(id ? agentIcon(id) : 'plus'), el('span', null, id ? short : 'Choose'));
  ui.chosenAgent.classList.toggle('unavailable', !!id && !ok);
  ui.chosenAgent.title = !id ? 'No agent selected'
    : ok ? `${agentName(id)}${a?.detail ? ' · ' + a.detail : ''}`
    : `${agentName(id)} is unavailable: ${unavailableReason(id)}`;
  const chooser = ui.chosenAgent.closest('button');
  if (chooser) chooser.setAttribute('aria-label', id ? `Choose agent. Current: ${agentName(id)}` : 'Choose agent');

  ui.draft.placeholder = !id ? 'Choose an agent, then type a message…'
    : id === 'note' ? 'Save a note to this room…'
    : !ok ? `${short} is unavailable. Choose another agent…`
    : id === 'codex' ? 'Ask ChatGPT via Codex…'
    : `Ask ${short} anything…`;
  const label = id === 'note' ? 'Save note' : id ? `Send to ${short}` : 'Send';
  ui.send.setAttribute('aria-label', label);
  ui.send.title = id === 'note' ? 'Save note to this room. No AI is contacted.' : label;
}
function renderAttachments() {
  const list = attached();
  const sig = JSON.stringify([list, list.map(id => [sourceTitle(id), sourceMissing(id)])]);
  if (sig !== attachSig) {
    attachSig = sig;
    replaceKeepingFocus(ui.attachments, 'remove', list.map(id => {
      const chip = el('span', 'chip');
      const missing = sourceMissing(id);
      const x = button('chip-remove');
      x.dataset.remove = id;
      x.setAttribute('aria-label', 'Remove ' + sourceTitle(id));
      x.append(icon('close'));
      chip.append(icon('file'), el('span', null, missing ? `${sourceTitle(id)} (unavailable)` : sourceTitle(id)), x);
      if (missing) {
        chip.classList.add('unavailable');
        chip.title = 'The Vesper server no longer lists this source. It may have been renamed or removed. Remove it before sending.';
      }
      return chip;
    }));
  }
  ui.attachments.hidden = !list.length;
}
function renderBusy() {
  const busy = sending.has(key());
  ui.send.disabled = busy || !ui.draft.value.trim();
  ui.composer.setAttribute('aria-busy', String(busy));
}
function renderStatus() {
  document.getElementById('topicCount').textContent = topics().length ? topics().length + (topics().length === 1 ? ' topic' : ' topics') : '';
  const dev = S?.devices || [];
  ui.deviceCount.textContent = online && dev.length ? `${dev.filter(d => d.online).length} of ${dev.length} online` : 'Unavailable';
  ui.mode.textContent = !online ? 'Offline' : shared() ? 'Tailscale' : 'Local';
}
function renderState() {
  renderRooms(); renderAgents(); renderStatus(); renderChosen(); renderAttachments(); renderBusy();
  ui.roomName.textContent = room?.name || roomMeta(activeId)?.name || (activeId ? '' : 'New room');
}

function renderMessage(m) {
  const status = m.status || 'done';
  const a = el('article', `message ${m.role} ${status}`);
  a.dataset.id = m.id;
  const head = el('div', 'message-head');
  const who = m.role === 'user' ? 'You' : m.role === 'note' ? 'Note' : agentName(m.agent);
  const ic = m.role === 'user' ? 'user' : m.role === 'note' ? 'note' : agentIcon(m.agent);
  const t = el('time', null, fmtTime(m.created));
  t.dateTime = m.created || '';
  head.append(icon(ic), el('strong', null, who), t);
  if (m.role === 'user' && m.agent) head.append(el('small', null, '→ ' + agentName(m.agent)));
  if (status !== 'done') head.append(el('small', 'status', status === 'pending' ? 'Pending' : 'Error'));
  const body = el('div', 'message-body',
    m.text || (status === 'pending' ? 'Working…' : status === 'error' ? 'Failed without details.' : ''));
  a.append(head, body);
  if (m.sources?.length) {
    const s = el('div', 'message-sources');
    for (const [i,id] of m.sources.entries()) {
      const c = button('chip');
      c.append(icon('file'), el('span', null, sourceName(m,id,i)));
      c.onclick = () => openEvidence(m.id,id);
      s.append(c);
    }
    a.append(s);
  }
  return a;
}
function renderRoom() {
  const msgs = (room && room.id === activeId && room.messages) || [];
  ui.welcome.hidden = msgs.length > 0;
  ui.thread.hidden = !msgs.length;
  const sig = `${activeId}|${S?.agents?.length}|${S?.sources?.length}|${JSON.stringify(msgs)}`;
  if (sig === roomSig) return;
  roomSig = sig;
  const box = ui.messages;
  const near = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  box.replaceChildren(...msgs.map(renderMessage));
  if (near || renderedRoomId !== activeId) box.scrollTop = box.scrollHeight;
  renderedRoomId = activeId;
}
function renderAll() { renderState(); renderRoom(); }

function tickClock() {
  const d = new Date(), h = d.getHours();
  ui.greeting.textContent = h < 12 ? 'Good morning,' : h < 18 ? 'Good afternoon,' : 'Good evening,';
  ui.today.textContent = d.toLocaleDateString([], { weekday: 'long', month: 'long', day: 'numeric' });
  ui.clock.textContent = `${pad(h)}:${pad(d.getMinutes())}`;
}

// ---------- data loading (sequence-guarded against stale responses) ----------
async function refreshState() {
  const seq = ++stateSeq;
  try {
    const data = await api('/api/state');
    if (seq !== stateSeq) return;
    S = data; online = true;
    const name = data.displayName || 'Vesper';
    document.getElementById('owner').textContent = name + '.';
    document.getElementById('avatar').textContent = [...name][0].toUpperCase();
  } catch {
    if (seq !== stateSeq) return;
    online = false;
  }
  renderState();
}
async function loadRoom(id = activeId) {
  if (!id) return;
  const seq = ++roomSeq;
  try {
    const r = await api(`/api/rooms/${encodeURIComponent(id)}`);
    if (seq !== roomSeq || id !== activeId) return;
    room = r;
    renderAll();
  } catch (e) {
    if (seq !== roomSeq || id !== activeId) return;
    if (e.status === 404) {
      toast('That room no longer exists');
      leaveMissingRoom(id);
    }
  }
}
// Never silently lose a draft that belonged to a room that disappeared: move it to the "new room" slot.
function leaveMissingRoom(id) {
  migrate(id, NEW);
  activeId = null; room = null;
  store.set('room', null);
  loadDraft();
  renderAll();
}
function openRoom(id) {
  if (id !== activeId) {
    activeId = id; room = null;
    store.set('room', id);
    notice('');
    loadDraft();
  }
  closeNav();
  renderAll();
  loadRoom(id).then(schedule);
}

function schedule() {
  clearTimeout(pollTimer);
  const busy = room?.messages?.some(m => m.status === 'pending');
  pollTimer = setTimeout(tick, busy ? 1500 : 5000);
}
async function tick() {
  if (!document.hidden) await Promise.all([refreshState(), loadRoom()]);
  schedule();
}

// ---------- sending ----------
async function send() {
  const k0 = key();
  if (sending.has(k0)) return;
  const text = ui.draft.value.trim();
  if (!text) return;
  store.set('draft.' + k0, ui.draft.value);
  const agentId = chosen();
  if (!agentId) { notice('Choose an agent before sending. Your draft is kept.'); openAgents(); return; }
  if (!agentOk(agentId)) {
    notice(`${agentName(agentId)} is unavailable: ${unavailableReason(agentId)}. Your draft is kept.`);
    return;
  }
  const sources = attached().slice(0, MAX_SOURCES);
  const options = agentId === 'note' ? {} : { ...selectedOptions() };
  notice('');
  sending.add(k0);
  renderBusy();
  let id = activeId;
  try {
    if (!id) {
      const r = await api('/api/rooms', { body: { name: text.replace(/\s+/g, ' ').slice(0, 48) } });
      if (!r.id) throw new Error('server returned no room id');
      id = r.id;
      sending.add(id);
      migrate(NEW, id);
      if (nextTurn.has(NEW)) { nextTurn.set(id, nextTurn.get(NEW)); nextTurn.delete(NEW); }
      if (!activeId) { activeId = id; store.set('room', id); }
      refreshState();
    }
    // Reuse the same requestId for an identical retry so the server can dedupe; new content gets a new id.
    let p = store.get('pending.' + id);
    if (!p || p.text !== text || p.agent !== agentId || JSON.stringify(p.options||{}) !== JSON.stringify(options) || JSON.stringify(p.sources) !== JSON.stringify(sources)) {
      p = { requestId: uuid(), text, agent: agentId, sources, options };
      store.set('pending.' + id, p);
    }
    const body = { text, agent: agentId, requestId: p.requestId };
    if (sources.length) body.sources = sources;
    if (Object.keys(options).length) body.options = options;
    await api(`/api/rooms/${encodeURIComponent(id)}/messages`, { body });

    nextTurn.delete(k0); nextTurn.delete(id);
    renderTools();
    store.set('pending.' + id, null);
    store.set('agent.' + id, agentId);
    if ((store.get('draft.' + id, '') || '').trim() === text) store.set('draft.' + id, null);
    if (JSON.stringify(store.get('src.' + id, [])) === JSON.stringify(sources)) store.set('src.' + id, null);
    if (activeId === id) {
      if (ui.draft.value.trim() === text) ui.draft.value = '';
      renderAttachments();
      renderBusy();
      await loadRoom(id);
    }
    refreshState();
  } catch (e) {
    // Definite rejections (4xx) were not committed: drop the request id. Network/5xx stays for safe retry.
    if (id && e.status >= 400 && e.status < 500) store.set('pending.' + id, null);
    if (!id || activeId === id) {
      notice(e.status === 409
        ? 'Room is busy with another reply. Wait for it to finish, then send again. Your draft is kept.'
        : `Not sent: ${e.message}. Your draft is kept.${e.status === 0 || e.status >= 500 ? ' Sending again will not duplicate it.' : ''}`);
    } else toast(`A message in another room was not sent: ${e.message}`);
  } finally {
    sending.delete(k0);
    if (id) sending.delete(id);
    renderBusy();
    schedule();
  }
}

// ---------- panel (native dialog) ----------
function openPanel(title, nodes = []) {
  panelSeq++;
  ui.panelBody.scrollTop = 0;
  ui.panelTitle.textContent = title;
  ui.panelBody.replaceChildren(...nodes);
  if (!ui.panel.open) ui.panel.showModal();
  return panelSeq;
}
function closePanel() { if (ui.panel.open) ui.panel.close(); }
function item(ic, title, detail, opts = {}) {
  const b = opts.onClick || opts.disabled ? button('item') : el('div','item');
  const d = el('div');
  d.append(el('strong', null, title));
  if (detail) d.append(el('small', null, detail));
  b.append(icon(ic), d);
  if (opts.online !== undefined) {
    const dot = el('i', 'dot');
    if (opts.online) dot.classList.add('online');
    b.append(dot);
  }
  if (opts.check) b.append(icon('check'));
  if (opts.disabled) b.disabled = true;
  if (opts.onClick) b.addEventListener('click', opts.onClick);
  return b;
}
function field(type, placeholder) {
  const i = el('input', 'field');
  i.type = type;
  i.placeholder = placeholder;
  i.setAttribute('aria-label', placeholder);
  return i;
}

function openAgents() {
  const cur = chosen(), reported = S?.agents || [];
  // Note is always offered when the server reports agents, even if it is not in the list.
  const agents = reported.length && !reported.some(a => a.id === 'note')
    ? [{ id: 'note', name: 'Note', available: true }, ...reported] : reported;
  const nodes = agents.length
    ? agents.map(a => item(agentIcon(a.id), a.name || a.id,
      a.id === 'note' && agentOk('note') ? (a.detail || 'Saves to this room. Does not contact any AI.')
        : a.available ? (a.detail || 'Available') : `Unavailable — ${a.detail || 'no reason given'}`,
      { online: agentOk(a.id), check: a.id === cur, disabled: !agentOk(a.id), onClick: () => { selectAgent(a.id); closePanel(); } }))
    : [el('p', null, online ? 'The server reported no agents.' : 'Agents are unavailable while the server is unreachable.')];
  openPanel('Choose agent', [
    el('p', null, MEMORY_COPY + ' A sign-in does not guarantee remaining quota.'),
    ...nodes,
  ]);
}

function openDevices() {
  if (!online) { openPanel('Devices', [el('p', null, 'Server unreachable — device status is unavailable.')]); return; }
  const dev = S.devices || [];
  openPanel('Devices', [
    el('p', null, shared() ? 'Devices on your Tailscale network. Open this address on your other devices to continue a room. ' + (S.address || location.origin) : 'Vesper is running on this computer. Tailscale shows which devices are online. Their files and chats stay on each device.'),
    ...(dev.length ? dev.map(d => item(/ios|iphone|ipad|android|mobile/i.test(d.os || '') ? 'phone' : 'monitor',
      d.name || 'Unnamed device', `${d.os || 'Unknown OS'} · ${d.online ? 'Online' : 'Offline'}`, { online: !!d.online }))
      : [el('p', null, 'No devices reported.')]),
  ]);
}

function exposureText() {
  const id = chosen();
  if (!id) return `Choose an agent first. Attached sources go to whichever AI receives the message. ${MEMORY_COPY}`;
  if (id === 'note') return `Saving a note does not contact any AI. Attached sources are saved with the note as snapshots. ${MEMORY_COPY}`;
  return `${shortName(id)} can read the sources you attach. ${MEMORY_COPY}`;
}
// Plain-language reason why sources cannot be listed or loaded.
function sourcesUnavailableText() {
  const how = shared()
    ? 'Check that this device is connected to Tailscale and that the Vesper server is running.'
    : 'Open Vesper on this computer to restart the local server.';
  return `Sources are listed by the Vesper server, and Vesper cannot reach it right now. ${how} Your draft and attachments are kept.`;
}
function action(label, fn, primary = false) {
  const b = button(primary ? 'primary' : null, label);
  b.addEventListener('click', fn);
  return b;
}

async function openEvidence(mid, id) {
  const seq = openPanel('Saved evidence', [el('p', null, 'Loading…')]);
  try {
    const s = await api('/api/sources/' + id + '?message=' + encodeURIComponent(mid));
    if (seq !== panelSeq || !ui.panel.open) return;
    ui.panelTitle.textContent = s.title;
    ui.panelBody.replaceChildren(el('p', null, 'Saved with this message'), el('pre','source-text',s.text));
  } catch (e) {
    if (seq === panelSeq) ui.panelBody.replaceChildren(el('p',null,e.message));
  }
}

function openTelegram() {
  const nodes = [el('p',null,'Read your saved Telegram conversations and posts. Older messages may be shortened or missing. Replies here stay in Vesper.')];
  for (const name of topics()) {
    const group = feeds().filter(s => topicOf(s) === name);
    nodes.push(item('plane', titleCase(name), group.map(labelOf).join(' · ') + '  ·  ' + fmtTime(group[0].updated),
      {onClick:() => openTopic(name)}));
  }
  if (!topics().length) nodes.push(el('p',null,online?'Add Markdown exports to workspace/data/lanes to see topics here.':sourcesUnavailableText()));
  openPanel('Telegram',nodes);
}

async function openTopic(name, focus) {
  const group = feeds().filter(s => topicOf(s) === name);
  const source = group.find(s => s.id===focus) || group.find(s => labelOf(s)==='Conversation') || group[0];
  if (!source) return openTelegram();
  const seq = openPanel('Telegram · ' + titleCase(name), [el('p',null,'Loading…')]);
  const back = action('All topics',openTelegram);
  try {
    const data = await api('/api/sources/' + source.id);
    if (seq !== panelSeq || !ui.panel.open) return;
    const timeline = el('div','feed');
    const input = field('search','Search this feed');
    const records = data.text.split(/^##\s+/m).filter(x => x.trim()).reverse();
    function draw() {
      const q = input.value.trim().toLowerCase();
      const matches = records.filter(r => r.toLowerCase().includes(q));
      timeline.replaceChildren(...matches.map(r => {
        const card = el('article','entry-card');
        const [head,...lines] = r.trim().split('\n');
        card.append(el('small',null,head),el('div',null,lines.join('\n').trim()));
        return card;
      }));
      if (!matches.length) timeline.append(el('p','feed-empty',q?'No matches.':'Nothing saved yet.'));
      timeline.scrollTop = 0;
    }
    draw();
    input.oninput = draw;
    const resume = action('Continue in a room',async () => {
      resume.disabled=true;
      const title = 'Telegram · ' + titleCase(name);
      try {
        const known = S.rooms.find(r => r.name === title);
        const r = known || await api('/api/rooms',{body:{name:title}});
        if (seq!==panelSeq || !ui.panel.open) { refreshState(); return; }
        closePanel();
        openRoom(r.id);
        if (!attached().includes(source.id) && !toggleSource(source.id)) {
          notice('This room already has three attachments. Remove one and try again.');
        } else {
          notice('Telegram feed attached. Your message stays in Vesper.');
        }
        refreshState();
        ui.draft.focus();
      } catch (e) { resume.disabled=false; ui.panelBody.append(el('p',null,e.message)); }
    },true);
    ui.panelBody.replaceChildren(...group.map(s => action(labelOf(s), () => openTopic(name,s.id),s.id===source.id)),
      el('p',null,'Saved feed · newest first · read-only'),input,timeline,resume,back,
      action('Refresh',()=>openTopic(name,source.id)));
  } catch (e) {
    if (seq===panelSeq) ui.panelBody.replaceChildren(el('p',null,e.message),back);
  }
}

function openApps() {
  const skills = (S?.sources || []).filter(s=>['skill','reference'].includes(s.kind)).sort((a,b)=>Number(a.kind==='reference')-Number(b.kind==='reference'));
  const nodes = [el('h3',null,'Skills'),el('p',null,'Read a Vesper skill or attach its instructions to the next message.'),
    ...skills.map(s=>item('spark',s.title,s.kind==='reference'?'Skill reference':'View skill',{check:attached().includes(s.id),onClick:()=>previewSource(s.id,openApps)}))];
  if (!skills.length) nodes.push(el('p',null,online?'No skills connected here.':sourcesUnavailableText()));
  nodes.push(el('h3',null,'Apps'),el('p',null,'Read-only snapshots from the workspace. Opening a view does not contact an AI.'),
    item('plane','Telegram','Saved topics and posts',{onClick:openTelegram}),
    ...Object.entries(S?.apps || {}).map(([id,label]) => item('library',label,'View saved data',{onClick:()=>readApp(id)})),
    item('devices','Tailscale','Check your devices',{onClick:openDevices}));
  openPanel('Skills & apps',nodes);
}

async function readApp(id) {
  const seq = openPanel(S.apps[id],[el('p',null,'Reading the latest snapshot…')]);
  const back = action('Back to apps',openApps);
  try {
    const {text} = await api('/api/tool',{body:{name:id}});
    if (seq!==panelSeq || !ui.panel.open) return;
    const view = el('div','feed');
    try {
      const start = text.search(/^[\[{]/m);
      const data = JSON.parse(text.slice(start));
      if (start>0) view.append(el('p',null,text.slice(0,start)));
      const parts = Array.isArray(data) ? data : Object.entries(data).map(([k,v])=>({[k]:v}));
      for (const part of parts) {
        const card = el('article','entry-card');
        if (part && typeof part==='object') {
          for (const [k,v] of Object.entries(part)) {
            if (v==null) continue;
            const detail = typeof v==='object' ? Object.entries(v).map(([a,b])=>a+' · '+b).join('\n') : String(v);
            card.append(el('small',null,titleCase(k)),el('div',null,detail));
          }
        } else card.append(el('div',null,String(part)));
        view.append(card);
      }
    } catch { view.append(el('div','entry-card',null)); view.lastChild.append(el('div',null,text)); }
    ui.panelBody.replaceChildren(el('p',null,'Read-only · saved by Vesper'),view,
      action('Use on next message',()=>{setOption('app',id);closePanel();closeNav();},true),back);
  } catch(e) {
    if (seq===panelSeq) ui.panelBody.replaceChildren(el('p',null,e.message),back);
  }
}

function setOption(k,v) {
  const o = {...selectedOptions()};
  if (v && k==='app') delete o.tools;
  if (v && k==='tools') delete o.app;
  if (v) o[k]=v; else delete o[k];
  nextTurn.set(key(),o);
  renderTools();
  if (chosen()==='note') notice('Choose an AI to use memory and tools. Notes never contact an AI.');
}

function openTools() {
  const o = selectedOptions();
  function toggle(k,v,ic,label,desc) {
    const active = o[k]===v;
    const b = item(ic,label,desc,{check:active,onClick:()=>{
      setOption(k,active?null:v);openTools();
    }});
    b.setAttribute('aria-pressed',String(active));
    return b;
  }
  openPanel('Memory & tools',[
    el('p',null,'For the next message only. The selected agent receives the results. You can reopen them later. Other agents in this room see the answer.'),
    toggle('recall',true,'search','Search memory','Find relevant passages in notes, Telegram, skills and other rooms.'),
    toggle('tools',true,'tools','Let the agent look things up','Allow one read-only call to search the workspace or list Tailscale devices.'),
    ...(Object.keys(S?.apps || {}).length ? [el('h3',null,'Include an app'),el('p',null,'Include one saved view instead of an agent-selected tool.'),
      ...Object.entries(S.apps).map(([id,label])=>toggle('app',id,'library',label,''))] : []),
    action('Done',()=>{closePanel();closeNav();ui.draft.focus();},true),
    action('Clear',()=>{nextTurn.delete(key());renderTools();openTools();}),
    action('Skills & apps',openApps),
  ]);
}

function openSources() {
  const input = field('search', 'Filter sources');
  const list = el('div', 'list');
  const draw = () => {
    const q = input.value.trim().toLowerCase(), att = attached();
    const all = S?.sources || [];
    const src = all.filter(s => !q || (s.title || '').toLowerCase().includes(q));
    list.replaceChildren(...(src.length
      ? src.map(s => item('file', s.title || s.id, `${s.kind || 'source'} · updated ${fmtTime(s.updated)}`,
        { check: att.includes(s.id), onClick: () => previewSource(s.id) }))
      : [el('p', null, !online ? sourcesUnavailableText() : all.length ? 'No matches.'
        : 'No sources yet. Files the Vesper server shares appear here once they are available.')]));
  };
  input.addEventListener('input', draw);
  draw();
  const missing = attached().filter(sourceMissing).length;
  openPanel('Shared memory', [
    el('p', null, exposureText()),
    el('p', null, `Attached ${attached().length} of ${MAX_SOURCES}.${missing ? ` ${missing === 1 ? 'One attached source is' : `${missing} attached sources are`} no longer listed by the server. Remove ${missing === 1 ? 'it' : 'them'} from the message before sending.` : ''}`),
    input, list,
  ]);
  input.focus();
}
async function previewSource(id, previous = openSources) {
  const back = button(null, previous === openSources ? 'Back to sources' : 'Back to skills');
  back.addEventListener('click', previous);
  const seq = openPanel('Source', [el('p', null, 'Loading…')]);
  try {
    const s = await api(`/api/sources/${encodeURIComponent(id)}`);
    if (seq !== panelSeq || !ui.panel.open) return;
    const att = attached().includes(id);
    const btn = button('primary', att ? 'Remove from message' : 'Attach to message');
    btn.addEventListener('click', () => { if (toggleSource(id)) previous(); });
    ui.panelTitle.textContent = s.title || sourceTitle(id);
    ui.panelBody.replaceChildren(el('p', null, `${s.kind || 'source'} · ${exposureText()}`), el('pre', 'source-text', s.text || ''), btn, back);
  } catch (e) {
    if (seq !== panelSeq || !ui.panel.open) return;
    const why = e.status === 0 ? sourcesUnavailableText()
      : e.status === 404 ? 'The Vesper server no longer has this source. It may have been renamed or removed.'
      : 'The Vesper server could not open this source right now. Try again in a moment.';
    ui.panelBody.replaceChildren(el('p', null, `Could not load source: ${e.message}. ${why}`), back);
  }
}

function openSearch() {
  const input = field('search', 'Search rooms and sources');
  const list = el('div', 'list');
  let timer = 0, qseq = 0;
  const seq = openPanel('Search', [input, list]);
  const run = async () => {
    const q = input.value.trim(), my = ++qseq;
    if (!q) { list.replaceChildren(); return; }
    try {
      const r = await api('/api/search?q=' + encodeURIComponent(q));
      if (my !== qseq || seq !== panelSeq) return;
      const hits = r.hits || [];
      list.replaceChildren(...(hits.length ? hits.map(h => item(h.roomId ? 'hash' : 'file', h.title || 'Untitled', h.snippet || '', {
        onClick: () => {
          if (h.roomId) { closePanel(); openRoom(h.roomId); } else if (h.sourceId) previewSource(h.sourceId);
        },
      })) : [el('p', null, 'No results.')]));
    } catch (e) {
      if (my !== qseq || seq !== panelSeq) return;
      list.replaceChildren(el('p', null, `Search failed: ${e.message}`));
    }
  };
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(run, 250); });
  input.focus();
}

function openNewRoom() {
  const input = field('text', 'Room name');
  input.maxLength = 80;
  const btn = button('primary', 'Create room');
  const msg = el('p');
  msg.hidden = true;
  const seq = openPanel('New room', [input, btn, msg]);
  let busy = false;
  const create = async () => {
    const name = input.value.trim();
    if (!name || busy) { input.focus(); return; }
    busy = true; btn.disabled = true;
    try {
      const r = await api('/api/rooms', { body: { name } });
      if (!r.id) throw new Error('server returned no room id');
      if (!activeId) migrate(NEW, r.id);
      await refreshState();
      if (seq === panelSeq) closePanel();
      openRoom(r.id);
    } catch (e) {
      msg.textContent = `Could not create room: ${e.message}`;
      msg.hidden = false;
    } finally { busy = false; btn.disabled = false; }
  };
  btn.addEventListener('click', create);
  input.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); create(); } });
  input.focus();
}

function exportRoom() {
  if (!room || room.id !== activeId || !room.messages?.length) { toast('Nothing to export in this room'); return; }
  const lines = [`# ${room.name || 'Room'}`, `Exported ${new Date().toLocaleString()}`, ''];
  for (const m of room.messages) {
    const who = m.role === 'user' ? `You → ${agentName(m.agent)}` : m.role === 'note' ? 'Note' : agentName(m.agent);
    lines.push(`## ${who} · ${new Date(m.created).toLocaleString()}${m.status && m.status !== 'done' ? ` (${m.status})` : ''}`, '');
    if (m.sources?.length) lines.push(`Sources: ${m.sources.map((id,i) => sourceName(m,id,i)).join(', ')}`, '');
    lines.push(m.text || '', '');
  }
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/markdown' }));
  a.download = `${(room.name || 'room').replace(/[^\w.-]+/g, '-').slice(0, 60) || 'room'}.md`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

// ---------- handoff: continue in another AI without a CLI (copy out, paste reply back) ----------
function handoffTranscript(r) {
  const msgs = (r?.messages || [])
    .map((m, i) => [m, i])
    .sort(([a, i], [b, j]) => ((Date.parse(a.created) || 0) - (Date.parse(b.created) || 0)) || i - j)
    .map(([m]) => m)
    .filter(m => m.text || m.status !== 'pending');
  if (!msgs.length) return '';
  const lines = [
    `Conversation from the Vesper room "${r.name || 'Untitled'}", oldest message first.`,
    'Attached sources are listed by title only. Their contents are not included.',
    '',
  ];
  for (const m of msgs) {
    const who = m.role === 'user' ? (m.agent ? `You (to ${agentName(m.agent)})` : 'You')
      : m.role === 'note' ? 'Note' : agentName(m.agent);
    const when = m.created && !isNaN(new Date(m.created)) ? ` · ${new Date(m.created).toLocaleString()}` : '';
    const status = m.status && m.status !== 'done' ? ` (${m.status})` : '';
    lines.push(`[${who}${when}]${status}`, m.text || '(no text)');
    if (m.sources?.length) lines.push(`Attached sources: ${m.sources.map((id,i) => sourceName(m,id,i)).join(', ')}`);
    lines.push('');
  }
  lines.push('Please continue from here.');
  return lines.join('\n');
}
// Copy on explicit click only. Local clipboard, no network. Falls back to execCommand on plain-HTTP LAN origins.
async function copyText(text, host) {
  try {
    if (navigator.clipboard && isSecureContext) { await navigator.clipboard.writeText(text); return true; }
  } catch { /* fall through to legacy copy */ }
  const ta = el('textarea');
  ta.value = text;
  ta.readOnly = true;
  ta.setAttribute('aria-hidden', 'true');
  ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none';
  host.append(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch { ok = false; }
  ta.remove();
  return ok;
}
async function openHandoff() {
  const startSeq = panelSeq;
  let rid = activeId;
  if (rid && !(room && room.id === rid)) await loadRoom(rid);
  if (activeId !== rid || panelSeq !== startSeq) return; // room vanished or another panel opened meanwhile
  let k = rid || NEW;
  const saved = store.get('handoff.' + k, {}) || {};
  const transcript = rid && room?.id === rid ? handoffTranscript(room) : '';

  const select = el('select', 'field');
  select.setAttribute('aria-label', 'Continue in');
  for (const t of HANDOFF_TARGETS) { const o = el('option', null, t); o.value = t; select.append(o); }
  select.value = HANDOFF_TARGETS.includes(saved.target) ? saved.target : HANDOFF_FOR_AGENT[chosen()] || 'Claude';

  const intro = el('p', null, transcript
    ? 'Copy this conversation to continue in another app. Only the titles of attachments are included.'
    : 'This room has no messages yet, so there is nothing to copy. You can still paste a reply from another AI below.');
  const preview = transcript ? el('pre', 'source-text', transcript) : null;
  if (preview) { preview.tabIndex = 0; preview.setAttribute('aria-label', 'Handoff preview'); }
  const copyBtn = button('primary');
  copyBtn.hidden = !transcript;
  const copyMsg = el('p');
  copyMsg.setAttribute('role', 'status');
  copyMsg.hidden = true;

  const where = el('p');
  const reply = el('textarea', 'field');
  reply.rows = 6;
  reply.maxLength = 19900;
  reply.value = saved.text || '';
  const saveBtn = button('primary', 'Save reply');
  const saveMsg = el('p');
  saveMsg.setAttribute('role', 'alert');
  saveMsg.hidden = true;

  let busy = false;
  const persist = () => {
    const cur = store.get('handoff.' + k, {}) || {};
    store.set('handoff.' + k, { ...cur, target: select.value, text: reply.value });
  };
  const sync = () => {
    const t = select.value;
    const roomLabel = rid ? `#${room?.name || roomMeta(rid)?.name || 'this room'}` : 'a new room that Vesper creates for it';
    copyBtn.textContent = `Copy for ${t}`;
    reply.placeholder = `Paste the reply from ${t} here`;
    reply.setAttribute('aria-label', `Reply from ${t}`);
    where.textContent = `Save a note from ${t} in ${roomLabel}. Agents you use in this room can read it later.`;
    saveBtn.disabled = busy || !reply.value.trim();
  };

  select.addEventListener('change', () => { persist(); sync(); copyMsg.hidden = true; });
  reply.addEventListener('input', () => { persist(); sync(); });
  copyBtn.addEventListener('click', async () => {
    const ok = await copyText(transcript, ui.panelBody);
    if (seq !== panelSeq) return;
    copyMsg.textContent = ok ? `Copied. Paste it into ${select.value}. Nothing was sent anywhere.`
      : 'Could not copy automatically. Select the preview text and copy it yourself.';
    copyMsg.hidden = false;
    copyBtn.focus();
  });

  const save = async () => {
    const t = select.value, text = reply.value.trim();
    if (!text || busy) { reply.focus(); return; }
    busy = true; sync();
    saveMsg.hidden = true;
    const full = `From ${t} (pasted)\n${text}`;
    const keepAgent = chosen(); // pin the composer's agent so the note does not become the room's "last agent"
    let id = rid;
    try {
      if (!id) {
        const r = await api('/api/rooms', { body: { name: `From ${t} (pasted)` } });
        if (!r.id) throw new Error('server returned no room id');
        id = rid = r.id;
        migrate(NEW, id); // composer draft, sources, agent and this handoff draft move along, nothing is wiped
        k = id;
        if (!activeId) { activeId = id; store.set('room', id); renderAll(); }
        refreshState();
      }
      // Same content reuses the same requestId so a retry after a network/5xx failure cannot duplicate the note.
      const cur = store.get('handoff.' + k, {}) || {};
      const p = cur.pending?.text === full ? cur.pending : { requestId: uuid(), text: full };
      store.set('handoff.' + k, { ...cur, target: t, text: reply.value, pending: p });
      if (keepAgent && !store.get('agent.' + id)) store.set('agent.' + id, keepAgent);
      await api(`/api/rooms/${encodeURIComponent(id)}/messages`, { body: { text: full, agent: 'note', requestId: p.requestId } });

      // Only clear the pasted text if it was not edited while saving.
      const after = store.get('handoff.' + k, {}) || {};
      store.set('handoff.' + k, (after.text || '').trim() === text ? { target: t } : { target: t, text: after.text });
      toast(`Reply from ${t} saved to this room as a note`);
      if (seq === panelSeq) closePanel();
      if (activeId === id) await loadRoom(id);
      refreshState();
    } catch (e) {
      if (id && e.status >= 400 && e.status < 500) {
        const cur = store.get('handoff.' + k, {}) || {};
        store.set('handoff.' + k, { ...cur, pending: undefined });
      }
      const msg = e.status === 409
        ? 'Room is busy with another reply. Wait for it to finish, then save again. Your pasted text is kept.'
        : `Not saved: ${e.message}. Your pasted text is kept.${e.status === 0 || e.status >= 500 ? ' Saving again will not duplicate it.' : ''}`;
      if (seq === panelSeq) { saveMsg.textContent = msg; saveMsg.hidden = false; } else toast(msg);
    } finally {
      busy = false;
      if (seq === panelSeq) sync();
    }
  };
  saveBtn.addEventListener('click', save);

  sync();
  const seq = openPanel('Take context with you', [
    intro, select, ...(preview ? [preview] : []), copyBtn, copyMsg,
    el('h3', null, 'Bring a reply back'), where, reply, saveBtn, saveMsg,
  ]);
  (transcript ? select : reply).focus();
}

async function install() {
  if (installEvt) {
    const e = installEvt;
    installEvt = null;
    e.prompt();
    try { await e.userChoice; } catch { /* dismissed */ }
    return;
  }
  const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  const ios = /iphone|ipad|ipod/i.test(navigator.userAgent);
  openPanel('Install Vesper', [
    el('p', null, standalone ? 'Vesper is already running as an installed app.'
      : !isSecureContext ? 'Installing needs a secure origin: open Vesper on localhost or over HTTPS (for example Tailscale Serve).'
      : ios ? 'In Safari, tap Share, then Add to Home Screen.'
      : 'Use your browser menu and choose Install app (or Add to Home screen).'),
    el('p', null, shared() ? 'Open Vesper over Tailscale on another device at ' + (S.address || location.origin) : 'This workspace runs on the current computer. Other devices will need a private server address.'),
  ]);
}

function toggleNav() {
  if (mobile.matches) document.body.classList.toggle('nav-open');
  else store.set('collapsed', document.body.classList.toggle('collapsed') || null);
}
function closeNav() { document.body.classList.remove('nav-open'); }
function toggleWallpaper() { store.set('fresco', document.body.classList.toggle('fresco') || null); }

const actions = {
  handoff: openHandoff, apps: openApps, telegram: openTelegram, tools: openTools,
  toggle: toggleNav, new: openNewRoom, agents: openAgents, devices: openDevices, sources: openSources,
  search: openSearch, export: exportRoom, wallpaper: toggleWallpaper, install, close: closePanel,
};

// ---------- events ----------
document.addEventListener('click', e => {
  const t = e.target.closest('[data-action],[data-room],[data-agent],[data-remove]');
  if (!t) return;
  if (t.dataset.room) { openRoom(t.dataset.room); return; }
  if (t.dataset.agent) {
    const a = agentById(t.dataset.agent);
    if (a?.available) selectAgent(a.id);
    else toast(`${a?.name || 'Agent'} is unavailable: ${a?.detail || 'no reason given'}`);
    return;
  }
  if (t.dataset.remove) { setAttached(attached().filter(x => x !== t.dataset.remove)); return; }
  const act = actions[t.dataset.action];
  if (act) { e.preventDefault(); act(); }
});
ui.scrim?.addEventListener('click', closeNav);
ui.panel.addEventListener('click', e => {
  if (e.target !== ui.panel) return;
  const r = ui.panel.getBoundingClientRect();
  if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) closePanel();
});
ui.panel.addEventListener('close', () => { panelSeq++; ui.panelBody.replaceChildren(); });
document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openSearch(); }
  else if (e.key === 'Escape' && !ui.panel.open && document.body.classList.contains('nav-open')) closeNav();
});
ui.composer.addEventListener('submit', e => { e.preventDefault(); send(); });
ui.draft.addEventListener('input', () => { store.set('draft.' + key(), ui.draft.value); renderBusy(); });
ui.draft.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !touch.matches) { e.preventDefault(); send(); }
});
mobile.addEventListener?.('change', closeNav);
document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });
window.addEventListener('online', tick);
window.addEventListener('offline', () => { online = false; renderState(); });
window.addEventListener('beforeinstallprompt', e => { e.preventDefault(); installEvt = e; });
window.addEventListener('appinstalled', () => { installEvt = null; toast('Vesper installed'); });
window.addEventListener('storage', e => { // keep drafts consistent across tabs
  if (e.key === 'vesper.draft.' + key() && document.activeElement !== ui.draft) loadDraft();
});

// ---------- init ----------
async function init() {
  if (/mac|iphone|ipad/i.test(navigator.platform)) document.querySelector('.search kbd').textContent = '⌘ K';
  document.body.classList.toggle('fresco', store.get('fresco') === true);
  if (!mobile.matches && store.get('collapsed')) document.body.classList.add('collapsed');
  tickClock();
  setInterval(tickClock, 15000);
  loadDraft(); // offline draft restore; never auto-sent
  renderAll();
  await refreshState();
  if (online) {
    const rooms = S.rooms || [];
    if (activeId && !rooms.some(r => r.id === activeId)) leaveMissingRoom(activeId);
    if (!activeId && rooms.length && !store.get('draft.' + NEW)) { activeId = rooms[0].id; store.set('room', activeId); loadDraft(); }
  }
  renderAll();
  await loadRoom();
  schedule();
  if ('serviceWorker' in navigator && isSecureContext) {
    navigator.serviceWorker.register('/sw.js').catch(() => { /* app still works without offline shell */ });
  }
}
init();
