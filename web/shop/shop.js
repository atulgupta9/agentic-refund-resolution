/* CartNova live shop (C1 orders, C2 chat intake, C3 status and hand-off, C4 demo bar).

Everything the customer sees comes from the API: orders and return windows (C1), the reason code
(C2, the OpenAI model with the chips as fallback), eligibility and the clause (D1 and C5), the
outcome after the case graph runs (D2, D3, T1), the status tag and the bell (C3). This page decides
nothing: it never computes a window, a risk band or an amount.

Customer calls go to /my/* with the session cookie from POST /session (HttpOnly; never the API
key). The demo bar calls /demo/* with the API key, which the presenter pastes; it is kept in this
tab's memory only. Every string from the server is escaped before it is shown.
*/
'use strict';

/* ---------------------------------------------------------------- api */
// Demo customers from mock_api/demo_overlay.json, one per journey. The server checks each exists.
const DEMO_CUSTOMERS = [
  { id: 'CUST-01284', name: 'Riya Sharma', note: 'All journeys: shirt (auto refund), phone (approval), cookware, serum, earbuds in transit' },
  { id: 'CUST-09001', name: 'Kabir Singh', note: 'Happy path: running shoes, auto refund under ₹5,000' },
  { id: 'CUST-09002', name: 'Arjun Mehta', note: 'Supervisor approval: ₹54,999 laptop' },
  { id: 'CUST-09003', name: 'Vikram Rao', note: 'Fraud review: 11 returns in 90 days, high risk, always a specialist' },
  { id: 'CUST-09004', name: 'Neha Iyer', note: 'Refusals: opened night cream, dinner set past its window' },
];
let demoKey = '';                                                     // memory only

class ApiError extends Error {
  constructor(status, detail) { super((detail && detail.message) || `HTTP ${status}`); this.status = status; this.detail = detail || {}; }
}

async function call(method, path, body, opts = {}) {
  const init = { method, credentials: 'same-origin', headers: {} };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) { init.body = JSON.stringify(body); init.headers['Content-Type'] = 'application/json'; }
  if (opts.key) init.headers['X-API-Key'] = opts.key;
  const res = await fetch(path, init);
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (e) { data = { message: text }; }
  if (!res.ok) throw new ApiError(res.status, (data && data.detail) || data);
  return data;
}
const my = (method, path, body) => call(method, '/my' + path, body);

/* ---------------------------------------------------------------- state */
const V = { me: null, name: '', orders: [], view: 'loading', order: null, caseId: null,
            msgs: [], chips: null, typing: false, step: 1, notifs: [], unread: 0, flow: 0 };
const REASON_LABELS = { size_fit: 'Size or fit issue', defective_damaged: 'Defective or damaged', not_as_described: 'Not as described',
  wrong_item: 'Wrong item delivered', item_missing: 'Item missing from the box', changed_mind: 'Changed my mind',
  late_delivery: 'Arrived too late', other: 'Something else' };
const SYMPTOMS = { Electronics: ['Screen or display problem', "Won't switch on", 'Battery or charging issue', 'Physical damage'],
  Home: ['Broken or cracked', 'Not working as expected', 'Coating peeling'], Fashion: ['Torn or stitching came apart', 'Stained or faded'],
  Footwear: ['Sole or stitching came apart', 'Damaged on arrival'], Beauty: ['Leaked or damaged', 'Skin reaction', 'Expired'] };
const EVIDENCE_REASONS = ['defective_damaged', 'item_missing', 'wrong_item', 'not_as_described'];
const STEPS = ['Tell us what happened', 'Check eligibility', 'Choose resolution', 'Confirm'];

function kindOf(o) {
  if (o.category === 'Electronics') return /bud|earphone|headphone/i.test(o.product_name) ? 'buds' : 'phone';
  return { Fashion: 'shirt', Footwear: 'shirt', Home: 'pot', Beauty: 'serum' }[o.category] || 'pot';
}
function toast(t) { const e = $('#toast'); e.textContent = t; e.classList.add('on'); clearTimeout(toast.t); toast.t = setTimeout(() => e.classList.remove('on'), 2600); }

/* ---------------------------------------------------------------- header, bell, orders */
function header() {
  return `<header class="hdr"><div class="wrap"><div class="row">
   <a class="logo" href="#" data-act="orders"><span class="mark">${ic('store', 18)}</span><span>cartnova<small>fashion · electronics · 140 stores</small></span></a>
   <span class="grow"></span>
   <button class="hlink" data-act="orders"><span>Hello, ${esc(V.name)}</span><b>Returns &amp; Orders</b></button>
   <span style="position:relative"><button class="hlink" id="bellBtn" aria-label="Notifications">${ic('bell', 22)}${V.unread ? `<span class="badge">${V.unread}</span>` : ''}</button><div id="bellPanel"></div></span>
   <button class="hlink" data-act="signout"><span>Not ${esc(V.name)}?</span><b>Sign out</b></button>
  </div></div></header>`;
}

function renderBell() {
  const bp = $('#bellPanel'); if (!bp) return;
  bp.innerHTML = V.notifs.length
    ? V.notifs.map(n => `<button data-act="notif" data-case="${esc(n.case_id)}"><b>${esc(n.text)}</b><div class="t">${esc(n.at.slice(11, 16))} UTC · ${esc(n.case_id)}</div></button>`).join('')
    : '<div class="bell-empty">No notifications yet.</div>';
}

async function loadNotifs() {
  try { const r = await my('GET', '/notifications'); V.notifs = r.notifications; V.unread = r.unread; } catch (e) { /* the bell is optional */ }
}

function windowLine(w) {
  if (!w) return '';
  if (!w.returnable) return `<div class="rw">${ic('clock', 14)}This item cannot be returned (${esc(w.clause)}). Defective items: ${esc(w.defect_window_days)} days.</div>`;
  const cls = w.open ? (w.days_left <= 4 ? 'soon' : 'open') : '';
  const sale = w.overlay_id ? `<span class="sale" title="${esc(w.clause)}">Sale ${esc(w.overlay_id)}</span>` : '';
  return `<div class="rw ${cls}">${ic('clock', 14)}${w.open ? `Return window open until ${fd(w.closes_on)} (${esc(w.window_days)} days)` : `Return window closed on ${fd(w.closes_on)}`}${sale}</div>`;
}

function statusTag(ret) {
  if (!ret) return '';
  const t = ret.status_tag, icon = t.tone === 'ok' ? 'check' : t.tone === 'bad' ? 'x' : 'clock';
  return `<div class="retstat ${esc(t.tone)}">${ic(icon, 16)}<span>${esc(t.text)}</span></div>`;
}

function orderCard(o) {
  const delivered = !!o.delivery_date, ret = o['return'];
  const st = delivered ? `<p class="stat ok">Delivered ${fdw(o.delivery_date)}</p>` : `<p class="stat">On its way</p>`;
  const acts = !delivered ? `<button class="btn" data-act="todo">${ic('truck', 16)}Track package</button>`
    : ret ? `<button class="btn brand" data-act="chat" data-id="${esc(o.order_id)}">View return status</button>`
    : `<button class="btn cta" data-act="chat" data-id="${esc(o.order_id)}">Return / Claim refund</button>`;
  return `<article class="ord"><div class="ord-h"><div>ORDER PLACED<b>${fd(o.order_date)}</b></div><div>TOTAL<b>${inr(o.amount_inr)}</b></div><div></div><div></div><div class="r">ORDER # ${esc(o.order_id)}</div></div>
   <div class="ord-b"><div>${st}<div class="item"><div class="thumb">${art(kindOf(o))}</div><div><h3>${esc(o.product_name)}</h3>
   <div class="m">Sold by ${o.seller_type === 'first_party' ? 'CartNova Retail' : 'a marketplace seller'}</div><div class="price">${inr(o.amount_inr)}</div>
   ${delivered ? windowLine(o.return_window) : ''}${statusTag(ret)}</div></div></div><div class="acts">${acts}</div></div></article>`;
}

function ordersPage() {
  return `<main class="wrap"><div class="crumbs"><b>Your Orders</b></div><h1 class="pg">Your Orders</h1>
   ${V.orders.length ? V.orders.map(orderCard).join('') : '<p>No orders.</p>'}</main>`;
}

function signinPage(err) {
  return `<main class="wrap"><div class="card signin"><h1>Sign in</h1>
   <p>Demo sign-in: choose a customer. This is a picker, not a real login.</p>
   ${DEMO_CUSTOMERS.map(c => `<button class="btn ${c.id === DEMO_CUSTOMERS[0].id ? 'cta' : ''} who" data-act="signin" data-id="${esc(c.id)}"><b>${esc(c.name)}</b> <span>${esc(c.id)}</span><small>${esc(c.note)}</small></button>`).join('')}
   ${err ? `<p class="err">${esc(err)}</p>` : ''}</div></main>`;
}

/* ---------------------------------------------------------------- chat */
function chatPage() {
  const o = V.order;
  return `<main class="wrap"><div class="crumbs"><a href="#" data-act="orders">Your Orders</a> › <b>Return or claim refund</b></div>
  <div class="rc"><aside class="side"><div class="card"><div class="thumb">${art(kindOf(o))}</div><h4>${esc(o.product_name)}</h4>
   <dl class="kv"><dt>Order</dt><dd>${esc(o.order_id)}</dd><dt>Delivered</dt><dd>${o.delivery_date ? fd(o.delivery_date) : '—'}</dd><dt>Price</dt><dd>${inr(o.amount_inr)}</dd></dl>
   ${windowLine(o.return_window)}</div>
   <button class="btn" data-act="orders">${ic('left', 16)}Back to your orders</button></aside>
  <section class="chat" aria-label="Returns assistant"><div class="chat-h"><div class="av">${ic('bot', 20)}</div><div class="t"><b>CartNova Returns Assistant<span class="ai">AI</span></b><span>A person can join any time</span></div><button class="btn" data-act="human">${ic('user', 16)}Talk to a person</button></div>
   <div class="disc">${ic('info', 16)}You are chatting with an AI assistant. It explains our policy, but money decisions follow fixed rules and, above ₹5,000, a person approves.</div>
   <div class="steps" id="steps"></div><div class="msgs" id="msgs" aria-live="polite"></div><div class="chips" id="chips"></div>
   <form class="inp" id="inpf"><input id="txt" autocomplete="off" aria-label="Type a message" placeholder="Type a message"><button class="send" aria-label="Send" type="submit">${ic('send', 18)}</button></form></section>
  </div></main>`;
}

function refreshChat() {
  if (!$('#msgs')) return;
  $('#steps').innerHTML = STEPS.map((s, i) => `<span class="s ${i + 1 < V.step ? 'done' : i + 1 === V.step ? 'on' : ''}"><span class="n">${i + 1 < V.step ? ic('check', 12) : i + 1}</span>${s}</span>${i < 3 ? '<span class="bar"></span>' : ''}`).join('');
  const m = $('#msgs');
  m.innerHTML = V.msgs.map(x => x.k === 'sys' ? `<div class="m sys">${x.html}</div>`
    : x.k === 'user' ? `<div class="m user"><div class="bub">${x.html}</div></div>`
    : `<div class="m bot ${x.wide ? 'wide' : ''}"><div class="av">${ic('bot', 16)}</div><div class="bub">${x.html}</div></div>`).join('')
    + (V.typing ? `<div class="m bot"><div class="av">${ic('bot', 16)}</div><div class="typing"><i></i><i></i><i></i></div></div>` : '');
  m.scrollTop = m.scrollHeight;
  $('#chips').innerHTML = V.chips ? V.chips.opts.map((o, i) => `<button class="chip ${o.up ? 'up' : ''} ${o.pri ? 'pri' : ''}" data-chip="${i}">${o.up ? ic('clip', 14) : ''}${esc(o.label)}</button>`).join('') : '';
}

const push = (k, html, opt) => { V.msgs.push({ k, html, ...(opt || {}) }); refreshChat(); };
const userSays = t => push('user', esc(t));
async function bot(html, opt) { V.typing = true; refreshChat(); await sleep(350); V.typing = false; push('bot', html, opt); }
function setStep(n) { V.step = n; refreshChat(); }

/* Wait for a chip (or typed text when `text` is true). Resolves {v, label} or {text}. */
function ask(opts, text) {
  return new Promise(res => { V.chips = { opts, text: !!text, res }; refreshChat(); const t = $('#txt'); t && t.focus(); });
}
function guard(tok) { if (tok !== V.flow) throw 'abort'; }

function errorCard(e) {
  return `<div class="rcard bad"><div class="rh">${ic('x', 18)}Something went wrong</div><div class="rb"><p>${esc(e.message)}</p><p>You can try again from your orders, or ask for a person.</p></div></div>`;
}

function outcomeCard(c) {
  const t = c.status_tag, tone = t.tone === 'ok' ? 'ok' : t.tone === 'bad' ? 'bad' : t.tone === 'warn' ? 'warn' : 'info';
  const e = c.eligibility, r = c.resolution, lg = c.logistics;
  const rows = [['Case ID', c.case_id], ['Status', t.text]];
  if (r && r.type) rows.push(['Resolution', r.type + (r.amount != null && r.type !== 'exchange' ? ' · ' + inr(r.amount) : '')]);
  if (lg && lg.mode) rows.push([lg.mode === 'store' ? 'Store drop' : 'Pickup', (lg.state || 'pending') + (lg.drop_code ? ' · code ' + lg.drop_code : '')]);
  const quote = e && e.text ? `<div class="quote">“${esc(e.text)}” <code>${esc(e.citation || e.clause)}</code></div>` : '';
  const notes = (c.notes || []).map(n => `<p class="note">${ic('info', 14)} ${esc(n)}</p>`).join('');
  return `<div class="rcard ${tone}"><div class="rh">${ic(tone === 'ok' ? 'check' : tone === 'bad' ? 'x' : 'clock', 18)}${esc(t.text)}</div><div class="rb">${notes}${quote}<dl>${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl></div></div>`;
}

async function openChat(orderId) {
  V.order = V.orders.find(o => o.order_id === orderId); if (!V.order) return;
  V.view = 'chat'; V.msgs = []; V.chips = null; V.step = 1; V.caseId = null; V.lastStatus = null;
  const tok = ++V.flow; render();
  try { await runFlow(tok); } catch (e) { if (e !== 'abort') { console.error(e); V.chips = null; push('bot', errorCard(e), { wide: true }); } }
}

async function runFlow(tok) {
  const o = V.order;
  let c;
  try {
    c = await my('POST', '/returns', { order_id: o.order_id });
    V.caseId = c.case_id;
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 409 && e.detail.case_id)) throw e;
    V.caseId = e.detail.case_id;                            // one case per order: open the existing one
  }
  guard(tok);
  let cv = await my('GET', `/returns/${V.caseId}`); guard(tok);
  if (cv.status !== 'open' || cv.eligibility) {
    V.step = 4; V.lastStatus = cv.status; await bot(outcomeCard(cv), { wide: true });
    if (cv.status === 'evidence') await evidenceRequested(tok);
    return;
  }

  await bot(`Hi ${esc(V.name.split(' ')[0])}, I can help you return <b>${esc(o.product_name)}</b> from order <b>${esc(o.order_id)}</b>. What went wrong? Tell me in your own words, or pick one.`);
  guard(tok);

  /* 1. reason (C2-01): typed text goes to the model; chips are the fallback */
  let reason = cv.reason;
  const chips = () => Object.entries(REASON_LABELS).filter(([v]) => v !== 'late_delivery' && (v !== 'size_fit' || ['Fashion', 'Footwear'].includes(o.category))).map(([v, label]) => ({ v, label }));
  while (!reason) {
    const a = await ask(chips(), true); guard(tok);
    const r = a.text ? await my('POST', `/returns/${V.caseId}/reason`, { text: a.text }) : await my('POST', `/returns/${V.caseId}/reason`, { chip: a.v });
    guard(tok);
    if (r.ask_chips) { await bot(r.source === 'refused' ? "I can't use that message. Which of these is closest?" : 'Thanks. Which of these is closest?'); continue; }
    reason = r.reason;
    if (a.text) push('sys', `Understood: ${esc(REASON_LABELS[reason] || reason)}`);
  }

  /* 2. condition and symptom (C2-03) */
  if (!cv.condition) {
    let condition, symptom = null;
    if (reason === 'defective_damaged') {
      await bot('Sorry to hear that. What is happening with it?');
      const s = await ask((SYMPTOMS[o.category] || ['Not working']).map(x => ({ v: x, label: x })), true); guard(tok);
      symptom = s.text || s.label; condition = 'opened';
    } else if (reason === 'item_missing') {
      await bot('I\'m sorry about that. Was the parcel sealed when it arrived?');
      const s = await ask([{ v: 'sealed', label: 'Yes, it was sealed' }, { v: 'open', label: 'It was already open' }, { v: 'unsure', label: 'Not sure' }]); guard(tok);
      symptom = 'Parcel: ' + s.label.toLowerCase(); condition = 'unopened';
    } else if (reason === 'wrong_item') {
      condition = 'unopened';
    } else {
      const fashion = ['Fashion', 'Footwear'].includes(o.category);
      await bot(fashion ? 'Thanks. What is the condition of the item?' : 'Thanks. Has the item been opened or used?');
      const s = await ask(fashion ? [{ v: 'tags_intact', label: 'Unused, tags attached' }, { v: 'tags_removed', label: 'Tags removed' }, { v: 'used_worn', label: 'Worn or washed' }]
        : [{ v: 'unopened', label: 'Unopened and sealed' }, { v: 'opened', label: 'Opened' }, { v: 'used_worn', label: 'Used' }]); guard(tok);
      condition = s.v;
    }
    try { await my('POST', `/returns/${V.caseId}/condition`, symptom ? { condition, symptom } : { condition }); }
    catch (e) {
      if (!(e instanceof ApiError && e.status === 422)) throw e;
      await bot("I couldn't save that description, so I've noted the condition only.");
      await my('POST', `/returns/${V.caseId}/condition`, { condition });
    }
    guard(tok);
  }

  /* 3. photo evidence (C2-03) */
  if (EVIDENCE_REASONS.includes(reason) && !cv.photos) {
    await bot(reason === 'item_missing' ? 'If you have a photo of the parcel and the shipping label, please add it.' : 'A photo helps us verify this quickly. Please add one if you can.');
    const p = await ask([{ v: 'photo', label: 'Upload photo', up: true }, { v: 'skip', label: 'Skip for now' }]); guard(tok);
    if (p.v === 'photo') {
      const file = await pickPhoto(); guard(tok);
      if (file) {
        const fdata = new FormData(); fdata.append('photo', file);
        try { await my('POST', `/returns/${V.caseId}/evidence`, fdata); push('user', `<span class="photo"><span>${ic('img', 20)}</span>${esc(file.name)}</span>`); }
        catch (e) { await bot(`That photo was not accepted: ${esc(e.message)}`); }
        guard(tok);
      }
    }
  }

  /* 4. eligibility preview (D1 + C5): the rules decide, this page only shows it */
  setStep(2);
  await bot('Checking the return policy in force on your order date…');
  const el = await my('GET', `/returns/${V.caseId}/eligibility`); guard(tok);
  if (el.result !== 'yes') {
    const done = await my('POST', `/returns/${V.caseId}/resolution`, { type: 'refund' }); guard(tok);   // records the refusal
    V.step = 4; await bot(outcomeCard(done), { wide: true });
    const x = await ask([{ v: 'human', label: 'Ask a person to review', pri: true }, { v: 'back', label: 'Back to my orders' }]); guard(tok);
    if (x.v === 'human') await handoff(); else { V.view = 'orders'; await reloadOrders(); }
    return;
  }
  await bot(`<div class="rcard ok"><div class="rh">${ic('check', 18)}Good news: this item is eligible for return</div><div class="rb"><p>Day ${esc(el.days_since_delivery)} of ${esc(el.window_days)}. The window closes on ${fd(el.closes_on)}.</p><div class="quote">“${esc(el.text)}” <code>${esc(el.clause)}</code></div></div></div>`, { wide: true });

  /* 5. resolution and slot (D2, D3) */
  setStep(3);
  await bot('How would you like to resolve this?');
  const rs = await ask([{ v: 'refund', label: `Refund ${inr(o.amount_inr)}` }, { v: 'exchange', label: 'Exchange for the same item' }, { v: 'credit', label: `Store credit ${inr(o.amount_inr)}` }]); guard(tok);
  const slots = (await my('GET', `/returns/${V.caseId}/slots`)).slots; guard(tok);
  await bot('How should we collect it?');
  const sl = await ask(slots.map(s => ({ v: s.slot_id, label: (s.mode === 'pickup' ? 'Pickup: ' : '') + s.label }))); guard(tok);

  /* 6. confirm: the case graph runs on the server and answers with the outcome */
  setStep(4);
  await bot(`<div class="rcard info"><div class="rh">${ic('list', 18)}Please confirm</div><div class="rb"><dl><dt>Item</dt><dd>${esc(o.product_name)}</dd><dt>Reason</dt><dd>${esc(REASON_LABELS[reason] || reason)}</dd><dt>Resolution</dt><dd>${esc(rs.label)}</dd><dt>Collection</dt><dd>${esc(sl.label)}</dd></dl></div></div>`, { wide: true });
  const cf = await ask([{ v: 'yes', label: 'Confirm return', pri: true }, { v: 'no', label: 'Not now' }]); guard(tok);
  if (cf.v === 'no') { await bot('No problem. You can come back to this return from your orders.'); return; }
  V.typing = true; refreshChat();
  const done = await my('POST', `/returns/${V.caseId}/resolution`, { type: rs.v, slot_id: sl.v }); guard(tok);
  V.typing = false; V.lastStatus = done.status;
  await bot(outcomeCard(done), { wide: true });
  await loadNotifs(); rerenderHeader(); syncTimeoutToggle();
}

/* The timeout is one-shot: once a refund used it, the mock disarms it. Show the real state. */
async function syncTimeoutToggle() {
  if (!demoKey) return;
  try {
    const st = await call('GET', '/demo/state', undefined, { key: demoKey });
    const sel = $('#inject');
    if (!st.payments_timeout_armed && sel.value === 'timeout') { sel.value = 'normal'; toast('The one-shot payment timeout was used: back to Normal.'); }
  } catch (e) { /* the toggle is cosmetic; the server state is what counts */ }
}

/* The reviewer asked for one more photo (console: request evidence). */
async function evidenceRequested(tok) {
  await bot('The reviewer asked for one more photo. Please add it here.');
  while (true) {
    const p = await ask([{ v: 'photo', label: 'Upload photo', up: true }, { v: 'later', label: 'Later' }]); guard(tok);
    if (p.v !== 'photo') { await bot('No problem. You can add it from your orders any time.'); return; }
    const file = await pickPhoto(); guard(tok);
    if (!file) continue;
    const fdata = new FormData(); fdata.append('photo', file);
    try {
      await my('POST', `/returns/${V.caseId}/evidence`, fdata); guard(tok);
      push('user', `<span class="photo"><span>${ic('img', 20)}</span>${esc(file.name)}</span>`);
      await bot("Thank you. I've sent the photo to the reviewer. You'll hear back soon.");
      return;
    } catch (e) { await bot(`That photo was not accepted: ${esc(e.message)}`); }
  }
}

/* Light refresh while a return waits on someone: the status, the tag and the bell update by
   themselves. Polls only while something is waiting, every 8 seconds. */
const WAITING = ['pending_approval', 'pending_risk', 'evidence', 'refund_pending'];
async function poll() {
  if (document.hidden || V.view === 'signin' || V.view === 'loading') return;
  try {
    if (V.view === 'orders' && V.orders.some(o => o['return'] && WAITING.includes(o['return'].status))) {
      const r = await my('GET', '/orders'); V.orders = r.orders; await loadNotifs();
      if (V.view === 'orders') render();
    } else if (V.view === 'chat' && V.caseId && V.lastStatus && WAITING.includes(V.lastStatus)) {
      const tok = V.flow, cv = await my('GET', `/returns/${V.caseId}`);
      if (tok !== V.flow || cv.status === V.lastStatus) return;
      V.lastStatus = cv.status; await loadNotifs(); rerenderHeader(); syncTimeoutToggle();
      push('sys', 'Update on your return');
      push('bot', outcomeCard(cv), { wide: true });
      if (cv.status === 'evidence') evidenceRequested(tok).catch(e => { if (e !== 'abort') console.error(e); });
    }
  } catch (e) { /* the next poll tries again */ }
}
setInterval(poll, 8000);

function pickPhoto() {
  return new Promise(res => {
    const input = $('#photoInput'); input.value = '';
    input.onchange = () => res(input.files && input.files[0] ? input.files[0] : null);
    input.click();
  });
}

async function handoff(note) {
  if (!V.caseId) { toast('Start a return first'); return; }
  try {
    push('sys', 'Connecting you to a team member');
    const r = await my('POST', `/returns/${V.caseId}/handoff`, note ? { note } : {});
    push('bot', esc(r.message));
    await loadNotifs(); rerenderHeader();
  } catch (e) { push('bot', errorCard(e), { wide: true }); }
}

/* ---------------------------------------------------------------- render and events */
function nameOf(id) { return (DEMO_CUSTOMERS.find(c => c.id === id) || { name: id }).name; }

async function reloadOrders() {
  const r = await my('GET', '/orders');
  V.me = r.customer_id; V.name = nameOf(r.customer_id);      // the session decides who this is
  V.orders = r.orders; await loadNotifs(); render();
}

function render() {
  const app = $('#app');
  if (V.view === 'loading') { app.innerHTML = '<main class="wrap"><p>Loading…</p></main>'; return; }
  if (V.view === 'signin') { app.innerHTML = signinPage(V.signinError); return; }
  app.innerHTML = header() + (V.view === 'chat' ? chatPage() : ordersPage());
  renderBell();
  if (V.view === 'chat') refreshChat();
}
function rerenderHeader() { const h = $('#app header.hdr'); if (!h) return; const d = document.createElement('div'); d.innerHTML = header(); h.replaceWith(d.firstElementChild); renderBell(); }

async function signIn(id) {
  try {
    await call('POST', '/session', { customer_id: id });
    V.view = 'orders';
    await reloadOrders();
  } catch (e) { V.signinError = e.status === 503 ? 'Sign-in is not configured on the server (APP_SESSION_SECRET).' : e.message; V.view = 'signin'; render(); }
}

document.addEventListener('click', async e => {
  const bellBtn = e.target.closest('#bellBtn'), panel = $('#bellPanel');
  if (bellBtn) { e.stopPropagation(); panel && panel.classList.toggle('open'); V.unread = 0; return; }
  if (panel && !e.target.closest('#bellPanel')) panel.classList.remove('open');
  const t = e.target.closest('[data-act],[data-chip]'); if (!t) return;
  if (t.dataset.chip !== undefined) {
    const p = V.chips; if (!p) return;
    const o = p.opts[+t.dataset.chip]; V.chips = null;
    if (!o.up) userSays(o.label);
    p.res({ v: o.v, label: o.label }); return;
  }
  const a = t.dataset.act; e.preventDefault();
  if (a === 'signin') return signIn(t.dataset.id);
  if (a === 'signout') { await call('DELETE', '/session').catch(() => {}); V.view = 'signin'; V.flow++; render(); return; }
  if (a === 'orders') { V.flow++; V.chips = null; V.view = 'orders'; await reloadOrders(); return; }
  if (a === 'chat') return openChat(t.dataset.id);
  if (a === 'notif') { const o = V.orders.find(x => x['return'] && x['return'].case_id === t.dataset.case); if (o) openChat(o.order_id); return; }
  if (a === 'human') return handoff();
  if (a === 'todo') toast('Not part of this demo.');
});

document.addEventListener('submit', e => {
  if (e.target.id !== 'inpf') return; e.preventDefault();
  const v = $('#txt').value.trim(); if (!v) return; $('#txt').value = '';
  userSays(v);
  const p = V.chips;
  if (p && p.text) { V.chips = null; p.res({ text: v }); }
  else if (V.caseId) askQuestion(v);
});

/* A follow-up question (C5 knowledge agent): the facts come from the case; the policy part is
   shown only if it passed the grounding checks on the server. Otherwise a person is offered. */
async function askQuestion(q) {
  const tok = V.flow;
  V.typing = true; refreshChat();
  try {
    const r = await my('POST', `/returns/${V.caseId}/ask`, { question: q });
    if (tok !== V.flow) return;
    V.typing = false;
    if (r.source === 'off_topic') { push('bot', esc(r.message)); return; }   // no facts, no clause, no hand-off offer
    const policy = r.policy ? `<p>${esc(r.policy)}</p>` : `<p>I can't confirm the policy wording for that here. A team member can help.</p>`;
    push('bot', `<p>${esc(r.facts)}</p>${policy}`);
    if (r.offer_person && !V.chips) {
      const x = await ask([{ v: 'human', label: 'Talk to a person', pri: true }, { v: 'no', label: 'No, thanks' }]);
      if (tok === V.flow && x.v === 'human') await handoff(q);
    }
  } catch (e) { V.typing = false; if (tok === V.flow) push('bot', errorCard(e), { wide: true }); }
}

/* ---------------------------------------------------------------- C4 demo bar (API key, memory only) */
function withKey(fn) {
  if (demoKey) return fn();
  $('#keyrow').hidden = false; $('#demoKey').focus();
  withKey.pending = fn;
}
$('#keyOk').addEventListener('click', () => {
  demoKey = $('#demoKey').value.trim(); $('#demoKey').value = '';
  if (!demoKey) return;
  $('#keyrow').hidden = true;
  const fn = withKey.pending; withKey.pending = null; fn && fn();
  refreshPolicyNow();
});
async function demoCall(path, body, done) {
  try { const r = await call('POST', path, body, { key: demoKey }); done(r); }
  catch (e) { if (e.status === 401) { demoKey = ''; toast('That API key was refused.'); } else toast(e.message); }
}
$('#inject').addEventListener('change', e => {
  const armed = e.target.value === 'timeout';
  withKey(() => demoCall('/demo/inject-payment-timeout', { armed }, () => toast(armed ? 'The next refund call will time out' : 'Payments back to normal')));
});
$('#reset').addEventListener('click', () => withKey(() => demoCall('/demo/reset', undefined, async () => {
  V.flow++; V.chips = null; if (V.view === 'chat') V.view = 'orders';
  $('#inject').value = 'normal'; refreshPolicyNow(); $('#policyResult').hidden = true;
  toast('Demo reset: payments cleared, timeout off, startup policy restored, demo returns cleared.');
  if (V.view !== 'signin') await reloadOrders();
})));

/* ---------------------------------------------------------------- C4/C5 policy curveball (API key) */
const ELEC = 'overlays/sale_overlay_ELEC-30D_EXAMPLE.pdf', BAD = 'overlays/sale_overlay_BAD_example.pdf';
const STARTUP = ['DIWALI-2026-FASHION'];
function policyLabel(live) {
  const names = { 'DIWALI-2026-FASHION': 'Diwali', 'ELEC-30D-EXAMPLE': 'Electronics sale' };
  return ['base', ...live.map(o => names[o] || o)].join(' + ');
}
async function refreshPolicyNow() {
  if (!demoKey) return;
  try { const a = await call('GET', '/policies/active', undefined, { key: demoKey }); $('#policyNow').textContent = '· ' + policyLabel(a.live_overlays); return a; }
  catch (e) { return null; }
}
function showPolicyResult(tone, html) {
  const box = $('#policyResult'); box.className = 'policy-result ' + tone; box.hidden = false;
  box.innerHTML = `<button aria-label="Close" onclick="this.parentElement.hidden=true">×</button>${html}`;
}
async function policyAction(kind) {
  try {
    if (kind === 'bad') {
      try { await call('POST', '/admin/policies/ingest', { file: BAD }, { key: demoKey }); showPolicyResult('bad', '<b>Unexpected:</b> the bad file was accepted.'); }
      catch (e) {
        if (e.status !== 422) throw e;
        const a = await refreshPolicyNow();
        showPolicyResult('bad', `<b>Bad policy file rejected.</b> ${esc(BAD.split('/').pop())} was not loaded:
          <ul>${(e.detail.errors || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul>
          The last good policy keeps serving: <b>${esc(policyLabel(a ? a.live_overlays : []))}</b> (policy set ${esc(a ? a.snapshot_id : '?')}).`);
      }
      return;
    }
    if (kind === 'sale-on') await call('POST', '/admin/policies/ingest', { file: ELEC }, { key: demoKey });
    const ids = kind === 'sale-on' ? [...STARTUP, 'ELEC-30D-EXAMPLE'] : STARTUP;
    const a = await call('POST', '/admin/policies/activate', { overlay_ids: ids }, { key: demoKey });
    $('#policyNow').textContent = '· ' + policyLabel(a.live_overlays);
    showPolicyResult('ok', kind === 'sale-on'
      ? `<b>Electronics sale is live, no restart.</b> Electronics ordered 1–7 Dec now get a 30-day return window (clause OV-ELEC-30D-EXAMPLE), in the rules and in the quoted policy. Policy set ${esc(a.snapshot_id)}.`
      : `<b>Sale ended.</b> Back to ${esc(policyLabel(a.live_overlays))} (policy set ${esc(a.snapshot_id)}).`);
    if (V.view === 'orders') await reloadOrders();
  } catch (e) {
    if (e.status === 401) { demoKey = ''; toast('That API key was refused.'); } else showPolicyResult('bad', esc(e.message));
  }
}
$('#policyBtn').addEventListener('click', e => {
  e.stopPropagation();
  const m = $('#policyMenu'), open = m.hidden; m.hidden = !open; $('#policyBtn').setAttribute('aria-expanded', String(open));
});
$('#policyMenu').addEventListener('click', e => {
  const b = e.target.closest('[data-policy]'); if (!b) return;
  e.stopPropagation(); $('#policyMenu').hidden = true;
  withKey(() => policyAction(b.dataset.policy));
});
document.addEventListener('click', e => { if (!e.target.closest('.menu')) { const m = $('#policyMenu'); if (m) m.hidden = true; } });

/* ---------------------------------------------------------------- start */
if (window.self !== window.top) document.body.classList.add('embedded');   // inside the side-by-side view
(async () => {
  render();
  try { V.view = 'orders'; await reloadOrders(); }
  catch (e) { V.view = 'signin'; render(); }
})();
