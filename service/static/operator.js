'use strict';
/* FiberFR operator screen. Read-only: it asks the service for one snapshot a second and
   draws it. Every piece of text goes in through textContent. */

const POLL_MS = 1000;
const FETCH_TIMEOUT_MS = 3000;
const STALE_MS = 5000;
const LOW_S = 10;
const CIRCUMFERENCE = 502.65;            // 2 * pi * 80, the dial's radius in the page

const $ = (id) => document.getElementById(id);
let snap = null;                          // the last snapshot from the service
let snapAt = 0;                           // performance.now() when it arrived
let builtFor = '';                        // socket list the dials were built for

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function socketName(plugId) {
  const digits = String(plugId).replace(/\D/g, '');
  return 'Socket ' + (digits || plugId);
}

function ckb(shannons) {
  const value = Math.round(Number(shannons) / 1e6) / 100;
  return value.toLocaleString('en-US', { maximumFractionDigits: 2 }) + ' CKB';
}

function span(seconds) {                 // 30 -> "30 s", 120 -> "2 min", 5400 -> "1 h 30 min"
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  const parts = [];
  if (h) parts.push(h + ' h');
  if (m) parts.push(m + ' min');
  if (r || !parts.length) parts.push(r + ' s');
  return parts.join(' ');
}

function countdown(seconds) {            // 83 -> "1:23", 3700 -> "1:01:40"
  const s = Math.max(0, Math.ceil(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  const two = (n) => String(n).padStart(2, '0');
  return h ? h + ':' + two(m) + ':' + two(r) : m + ':' + two(r);
}

function clockTime(unixSeconds) {
  const d = unixSeconds === undefined ? new Date() : new Date(unixSeconds * 1000);
  return d.toLocaleTimeString('en-GB', { hour12: false });
}

function isStale() {
  return !snap || performance.now() - snapAt > STALE_MS;
}

/* ---------- top bar ---------- */

function drawTop() {
  const pill = $('pill');
  let text = 'Connecting', kind = 'warn';
  if (snap && isStale()) {
    text = 'No data from the service'; kind = 'bad';
  } else if (!snap) {
    if (performance.now() > STALE_MS) { text = 'No data from the service'; kind = 'bad'; }
  } else if (snap.phase !== 'selling') {
    text = 'Starting · waiting for the ' + (snap.waiting_for === 'clock' ? 'clock' : 'plugs');
  } else if (snap.sales_open) {
    text = 'Sales open'; kind = 'open';
  } else {
    text = 'Sales paused';
  }
  pill.textContent = text;
  pill.className = 'pill ' + kind;
  $('clock').textContent = clockTime();
  if (snap) {
    const n = snap.today.sessions;
    $('today').textContent = ckb(snap.today.amount_shannons) + ' · ' + n + (n === 1 ? ' session' : ' sessions');
  }
}

/* ---------- dials ---------- */

function buildDials(sockets) {
  const key = sockets.map((s) => s.plug_id).join(',');
  if (key === builtFor) return;
  const host = $('dials');
  host.replaceChildren();
  for (const socket of sockets) {
    const node = $('dial').content.firstElementChild.cloneNode(true);
    node.dataset.plug = socket.plug_id;
    host.appendChild(node);
  }
  builtFor = key;
}

function drawDials() {
  if (!snap) return;
  buildDials(snap.sockets);
  const elapsed = Math.min(performance.now() - snapAt, STALE_MS) / 1000;
  const nodes = $('dials').children;
  snap.sockets.forEach((socket, i) => {
    const node = nodes[i];
    const big = node.querySelector('.big'), sub = node.querySelector('.sub');
    const name = node.querySelector('.name'), arc = node.querySelector('.arc');
    const dot = node.querySelector('.dot'), linkText = node.querySelector('.link span');
    const title = socketName(socket.plug_id);
    let state = 'idle', offset = CIRCUMFERENCE;

    if (!socket.for_sale) {
      state = 'unsold';
      big.textContent = 'Not for sale'; sub.textContent = ''; name.textContent = title;
      dot.className = 'dot'; linkText.textContent = '';
    } else {
      const remaining = Math.max(0, socket.remaining_s - elapsed);
      if (remaining > 0 && socket.bought_s > 0) {
        const fraction = Math.min(1, Math.max(0, remaining / socket.bought_s));
        state = remaining <= LOW_S ? 'on low' : 'on';
        offset = CIRCUMFERENCE * (1 - fraction);
        big.textContent = countdown(remaining);
        sub.textContent = socket.waiting ? 'top-up waiting for payment' : 'of ' + countdown(socket.bought_s);
        name.textContent = title + ' · On';
      } else if (socket.waiting) {
        state = 'waiting';
        big.textContent = 'Waiting\nfor payment';
        sub.textContent = '';
        name.textContent = title + ' · ' + span(socket.waiting.seconds) + ' · ' + ckb(socket.waiting.amount_shannons);
      } else {
        big.textContent = 'Idle'; sub.textContent = ''; name.textContent = title;
      }
      const link = socket.link || { state: 'down' };
      dot.className = 'dot ' + (link.state === 'ok' ? 'ok' : link.state === 'slow' ? 'slow' : 'down');
      linkText.textContent = link.state === 'ok' ? 'Plug answering'
        : link.state === 'slow' ? 'Plug answering slowly' : 'Plug not answering';
    }
    big.style.whiteSpace = state === 'waiting' ? 'pre-line' : 'normal';
    node.className = 'dial ' + state;
    arc.style.strokeDashoffset = state === 'waiting' ? '' : String(offset);
  });
}

/* ---------- activity ---------- */

function eventText(e) {
  const where = socketName(e.plug_id);
  switch (e.kind) {
    case 'invoice': return 'Invoice created · ' + where.toLowerCase() + ' · ' + span(e.seconds);
    case 'paid': return 'Paid ' + ckb(e.amount_shannons) + ' · ' + where.toLowerCase();
    case 'on': return where + ' switched on · ' + span(e.seconds);
    case 'topup': return where + ' topped up · ' + span(e.seconds);
    case 'ended': return where + ' time ended';
    case 'failed': return 'Paid but not delivered · ' + ckb(e.amount_shannons) + ' · ' + where.toLowerCase();
    default: return where;
  }
}

function drawActivity() {
  const host = $('events');
  host.replaceChildren();
  if (!snap.activity.length) {
    host.appendChild(el('div', 'empty', 'Nothing yet. Payments and switching will appear here.'));
    return;
  }
  for (const e of snap.activity) {
    const known = ['invoice', 'paid', 'on', 'topup', 'ended', 'failed'].includes(e.kind);
    const row = el('div', 'event ' + (known ? e.kind : ''));
    row.appendChild(el('time', 'num', clockTime(e.at)));
    row.appendChild(el('span', '', eventText(e)));
    host.appendChild(row);
  }
}

/* ---------- node ---------- */

function line(dotClass, text, extraClass) {
  const row = el('div', 'line' + (extraClass ? ' ' + extraClass : ''));
  if (dotClass) row.appendChild(el('i', 'dot ' + dotClass));
  row.appendChild(el('span', '', text));
  return row;
}

function drawNode() {
  const host = $('nodebody');
  host.replaceChildren();
  const node = snap.node || { state: 'down' };
  if (node.state !== 'ok') {
    host.appendChild(line('down', 'Fiber node not answering'));
    return;
  }
  host.appendChild(line('ok', 'Fiber node connected · ' + node.peers + (node.peers === 1 ? ' peer' : ' peers')));
  if (!node.channel_count) {
    host.appendChild(line('', 'No channels open', 'dim'));
    return;
  }
  host.appendChild(line('', 'Can receive ' + ckb(node.can_receive_shannons) + ' · holding ' + ckb(node.holding_shannons)
    + ' · ' + node.channel_count + (node.channel_count === 1 ? ' channel' : ' channels'), 'dim'));
  for (const c of node.channels) {
    const total = c.local_shannons + c.remote_shannons;
    const box = el('div', 'chan');
    const head = el('div');
    head.appendChild(el('span', '', c.id + ' · ' + (c.state === 'ChannelReady' ? 'Ready' : c.state)));
    head.appendChild(el('span', 'num', 'can receive ' + ckb(c.remote_shannons)));
    const bar = el('span', 'bar'), fill = el('i');
    fill.style.width = (total > 0 ? Math.min(100, 100 * c.local_shannons / total) : 0) + '%';
    bar.appendChild(fill);
    box.appendChild(head);
    box.appendChild(bar);
    host.appendChild(box);
  }
  if (node.more > 0) host.appendChild(line('', '+' + node.more + ' more', 'dim'));
}

/* ---------- loop ---------- */

function valid(data) {
  return data && typeof data === 'object' && Array.isArray(data.sockets) && Array.isArray(data.activity)
    && data.today && typeof data.today === 'object';
}

async function poll() {
  const control = new AbortController();
  const timer = setTimeout(() => control.abort(), FETCH_TIMEOUT_MS);
  try {
    const reply = await fetch('/api/operator', { signal: control.signal, cache: 'no-store' });
    if (!reply.ok) throw new Error('status ' + reply.status);
    const data = await reply.json();
    if (!valid(data)) throw new Error('unexpected reply');
    snap = data;
    snapAt = performance.now();
    drawActivity();
    drawNode();
    tick();
  } catch (err) {
    /* keep the last snapshot; drawTop() shows the stale banner */
  } finally {
    clearTimeout(timer);
    setTimeout(poll, POLL_MS);
  }
}

function tick() {
  try {
    drawTop();
    if (!isStale() || snap) drawDials();
  } catch (err) {
    /* a bad field in one snapshot must not stop the next from drawing */
  }
}

poll();
setInterval(tick, 250);
tick();
