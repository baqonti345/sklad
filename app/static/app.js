// ===== Склад: интерфейс =====
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const num = (x) => {
  if (x === null || x === undefined || x === '') return '';
  const n = Number(x);
  return n.toLocaleString('ru-RU', { maximumFractionDigits: 2 });
};
const money = (x) => num(Math.round(Number(x) || 0)) + ' ₸';

let state = { q: '', low: false, cells: [], markup: 20, scanMode: 'view' };

// ---------- API ----------
async function api(path, opts = {}) {
  const o = { headers: {}, ...opts };
  if (o.body && !(o.body instanceof FormData)) {
    o.headers['Content-Type'] = 'application/json';
    o.body = JSON.stringify(o.body);
  }
  const r = await fetch(path, o);
  if (r.status === 401) { location.href = '/login'; throw new Error('Нужно войти'); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    let msg = data.detail || 'Ошибка';
    if (Array.isArray(msg)) msg = 'Проверьте заполнение полей';
    throw new Error(msg);
  }
  return data;
}

function toast(msg, err = false) {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'show' + (err ? ' err' : '');
  clearTimeout(t._h);
  t._h = setTimeout(() => (t.className = ''), err ? 3500 : 2000);
}
const guard = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };

// ---------- вкладки ----------
function show(view) {
  $$('.view').forEach((v) => v.classList.toggle('active', v.id === 'v-' + view));
  $$('#tabs button').forEach((b) => b.classList.toggle('active', b.dataset.v === view));
  if (view === 'scan') startScanner(); else stopScanner();
  if (view === 'items') loadItems();
  if (view === 'cells') loadCells();
  if (view === 'log') loadLog();
  if (view === 'more') loadMore();
  window.scrollTo(0, 0);
}
$$('#tabs button').forEach((b) => (b.onclick = () => show(b.dataset.v)));
$('#hdrScan').onclick = () => show('scan');

// ---------- товары ----------
function itemCard(it) {
  return `<div class="item ${it.low ? 'low' : ''}" data-id="${it.id}">
    <div class="main">
      <div class="name">${esc(it.name)}</div>
      <div class="sub">
        ${it.cell ? `<span class="badge">${esc(it.cell)}</span>` : '<span class="badge gray">без ячейки</span>'}
        ${it.brand ? `<span>${esc(it.brand)}</span>` : ''}
        ${it.cost_price ? `<span>от ${money(it.min_price)}</span>` : ''}
        ${it.low ? '<span class="badge red">заканчивается</span>' : ''}
      </div>
    </div>
    <div class="qty"><b>${num(it.qty)}</b><small>шт.</small></div>
  </div>`;
}
function bindCards(root) {
  $$('.item', root).forEach((el) => (el.onclick = () => openItem(+el.dataset.id)));
}

const loadItems = guard(async () => {
  const [items, s] = await Promise.all([
    api(`/api/items?q=${encodeURIComponent(state.q)}&low=${state.low}`),
    api('/api/summary'),
  ]);
  state.markup = s.default_markup;
  $('#stats').innerHTML = `
    <div class="stat"><b>${num(s.items)}</b><small>позиций</small></div>
    <div class="stat"><b>${num(s.total_qty)}</b><small>штук всего</small></div>
    <div class="stat"><b>${money(s.cost_value)}</b><small>по себестоимости</small></div>
    <div class="stat ${s.low ? 'warn' : ''}" id="lowStat"><b>${num(s.low)}</b><small>заканчивается</small></div>`;
  $('#lowStat').onclick = () => { state.low = !state.low; $('#fLow').classList.toggle('on', state.low); loadItems(); };
  $('#count').textContent = items.length ? `Найдено: ${items.length}` : '';
  $('#list').innerHTML = items.length ? items.map(itemCard).join('')
    : `<div class="empty">${state.q || state.low ? 'Ничего не найдено' : 'Товаров пока нет.<br>Нажмите «＋ Товар» или загрузите Excel во вкладке «Ещё».'}</div>`;
  bindCards($('#list'));
});

let qTimer;
$('#q').oninput = (e) => {
  clearTimeout(qTimer);
  qTimer = setTimeout(() => { state.q = e.target.value.trim(); if (!$('#v-items').classList.contains('active')) show('items'); else loadItems(); }, 250);
};
$('#fLow').onclick = () => { state.low = !state.low; $('#fLow').classList.toggle('on', state.low); loadItems(); };
$('#addBtn').onclick = () => openForm();

// ---------- шторка ----------
function openSheet(html) {
  $('#sheetBody').innerHTML = html;
  $('#sheet').classList.add('open');
  $('#sheetBg').classList.add('open');
  $('#sheet').scrollTop = 0;
}
function closeSheet() {
  $('#sheet').classList.remove('open');
  $('#sheetBg').classList.remove('open');
}
$('#sheetBg').onclick = closeSheet;
$('#sheetClose').onclick = closeSheet;
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeSheet(); });

const KIND = { in: 'Приход', out: 'Расход', move: 'Перемещение', adjust: 'Корректировка', create: 'Создан', delete: 'Удалён' };
function movLine(m, withName = false) {
  const sign = m.kind === 'in' ? `<span class="k-in">+${num(m.qty)}</span>`
    : m.kind === 'out' ? `<span class="k-out">−${num(m.qty)}</span>`
    : m.kind === 'move' ? `${esc(m.cell_from || '—')} → ${esc(m.cell_to || '—')}`
    : m.kind === 'adjust' ? `${m.qty >= 0 ? '+' : ''}${num(m.qty)} → ${num(m.qty_after)}` : num(m.qty);
  return `<div><span>${withName ? `<b>${esc(m.item_name)}</b><br>` : ''}${KIND[m.kind] || m.kind} ${sign}
    ${m.comment ? `<br><span class="hint">${esc(m.comment)}</span>` : ''}</span>
    <span class="hint" style="text-align:right">${esc(m.ts.slice(5, 16))}<br>${esc(m.who)}</span></div>`;
}

const openItem = guard(async (id) => {
  const { item: it, movements } = await api('/api/items/' + id);
  openSheet(`
    <h2>${esc(it.name)}</h2>
    <div class="hint">${esc(it.brand || '')}${it.barcode ? ' · код ' + esc(it.barcode) : ''}</div>
    <div class="kv">
      <div><small>Остаток</small><span class="big-qty" style="color:${it.low ? 'var(--red)' : 'inherit'}">${num(it.qty)}</span> шт.</div>
      <div><small>Ячейка</small><b>${esc(it.cell || '—')}</b></div>
      <div><small>Себестоимость</small><b>${money(it.cost_price)}</b></div>
      <div><small>Мин. цена (наценка ${num(it.markup_effective)}%)</small><b style="color:var(--green)">${money(it.min_price)}</b></div>
    </div>
    ${it.low ? `<div class="price-box" style="background:var(--red-soft);color:var(--red)">⚠️ Заканчивается: остаток ≤ ${num(it.min_qty)}</div>` : ''}
    ${it.note ? `<p class="hint">📝 ${esc(it.note)}</p>` : ''}
    <div class="actions">
      <button class="btn green" data-a="in">➕ Приход</button>
      <button class="btn red" data-a="out">➖ Расход</button>
      <button class="btn" data-a="move">📍 Переместить</button>
      <button class="btn" data-a="adjust">🔢 Пересчёт</button>
      <button class="btn" data-a="edit">✏️ Изменить</button>
      ${it.barcode ? `<a class="btn" style="text-align:center;text-decoration:none" target="_blank" href="/labels?kind=items&ids=${it.id}">🏷 Этикетка</a>` : '<button class="btn" disabled>🏷 Нет кода</button>'}
    </div>
    <h3 style="margin:14px 0 4px;font-size:15px">История</h3>
    <div class="hist">${movements.map((m) => movLine(m)).join('') || '<p class="hint">Пусто</p>'}</div>
    <button class="btn ghost block" data-a="del" style="color:var(--red);margin-top:10px">Удалить товар</button>
  `);
  $$('#sheetBody [data-a]').forEach((b) => (b.onclick = () => itemAction(it, b.dataset.a)));
});

function qtyPrompt(it, kind) {
  const title = { in: '➕ Приход', out: '➖ Расход', adjust: '🔢 Пересчёт (фактический остаток)' }[kind];
  openSheet(`
    <h2>${title}</h2><div class="hint">${esc(it.name)} · сейчас ${num(it.qty)} шт.</div>
    <form id="qf" style="margin-top:12px">
      <label class="f">${kind === 'adjust' ? 'Сколько фактически' : 'Количество'}
        <input name="qty" type="number" inputmode="decimal" step="any" min="0" required value="${kind === 'adjust' ? num(it.qty).replace(/\s/g, '').replace(',', '.') : ''}"></label>
      <div class="row" style="margin:-4px 0 10px">${[1, 5, 10].map((n) => `<button type="button" class="chip" data-n="${n}">${n}</button>`).join('')}</div>
      <label class="f">Комментарий (необязательно)<input name="comment" placeholder="${kind === 'out' ? 'Кому / номер заказа' : 'Поставщик / накладная'}"></label>
      <div class="row"><button type="button" class="btn" id="back">Назад</button>
        <button class="btn ${kind === 'out' ? 'red' : kind === 'in' ? 'green' : 'primary'}">Сохранить</button></div>
    </form>`);
  const f = $('#qf');
  f.qty.focus();
  $$('[data-n]', f).forEach((b) => (b.onclick = () => (f.qty.value = b.dataset.n)));
  $('#back').onclick = () => openItem(it.id);
  f.onsubmit = guard(async (e) => {
    e.preventDefault();
    const r = await api(`/api/items/${it.id}/${kind}`, { method: 'POST', body: { qty: f.qty.value, comment: f.comment.value } });
    toast(`Готово. Остаток: ${num(r.qty)} шт.`);
    openItem(it.id); loadItems();
  });
}

function cellOptions(selected) {
  return `<option value="">— без ячейки —</option>` + state.cells.map((c) =>
    `<option value="${esc(c.code)}" ${c.code === selected ? 'selected' : ''}>${esc(c.code)} (стеллаж ${c.rack}, полка ${c.level})</option>`).join('');
}
async function ensureCells() { if (!state.cells.length) state.cells = await api('/api/cells'); }

const itemAction = guard(async (it, a) => {
  if (a === 'in' || a === 'out' || a === 'adjust') return qtyPrompt(it, a);
  if (a === 'edit') return openForm(it);
  if (a === 'move') {
    await ensureCells();
    openSheet(`<h2>📍 Переместить</h2><div class="hint">${esc(it.name)} · сейчас: ${esc(it.cell || 'без ячейки')}</div>
      <form id="mf" style="margin-top:12px"><label class="f">Новая ячейка<select name="cell">${cellOptions(it.cell)}</select></label>
      <div class="row"><button type="button" class="btn" id="back">Назад</button><button class="btn primary">Переместить</button></div></form>`);
    $('#back').onclick = () => openItem(it.id);
    $('#mf').onsubmit = guard(async (e) => {
      e.preventDefault();
      await api(`/api/items/${it.id}/move`, { method: 'POST', body: { cell: e.target.cell.value || null } });
      toast('Перемещено'); openItem(it.id); loadItems();
    });
  }
  if (a === 'del') {
    if (!confirm(`Удалить «${it.name}»? Это нельзя отменить.`)) return;
    await api('/api/items/' + it.id, { method: 'DELETE' });
    toast('Удалено'); closeSheet(); loadItems();
  }
});

// ---------- форма товара ----------
const openForm = guard(async (it = null, preset = {}) => {
  await ensureCells();
  const v = { ...(it || {}), ...preset };
  openSheet(`
    <h2>${it ? '✏️ Изменить товар' : '＋ Новый товар'}</h2>
    <form id="itf" style="margin-top:10px">
      <label class="f">Название *<input name="name" required value="${esc(v.name)}"></label>
      <div class="row">
        <label class="f">Штрихкод / QR<input name="barcode" value="${esc(v.barcode)}" inputmode="text"></label>
        <label class="f">Бренд<input name="brand" value="${esc(v.brand)}"></label>
      </div>
      <div class="row">
        ${it ? '' : `<label class="f">Количество<input name="qty" type="number" inputmode="decimal" step="any" min="0" value="${esc(v.qty ?? '')}"></label>`}
        <label class="f">Ячейка<select name="cell">${cellOptions(v.cell)}</select></label>
      </div>
      <div class="row">
        <label class="f">Себестоимость, ₸<input name="cost_price" type="number" inputmode="decimal" step="any" min="0" value="${esc(v.cost_price ?? '')}"></label>
        <label class="f">Наценка, %<input name="markup" type="number" inputmode="decimal" step="any" min="0" placeholder="${num(state.markup)} (по умолч.)" value="${esc(v.markup ?? '')}"></label>
      </div>
      <div class="price-box" id="minPrice"></div>
      <label class="f">Предупредить, когда остаток ≤<input name="min_qty" type="number" inputmode="decimal" step="any" min="0" value="${esc(v.min_qty || '')}" placeholder="0 — не предупреждать"></label>
      <label class="f">Примечание<textarea name="note" rows="2">${esc(v.note)}</textarea></label>
      <div class="row"><button type="button" class="btn" id="cancel">Отмена</button><button class="btn primary">Сохранить</button></div>
    </form>`);
  const f = $('#itf');
  const calc = () => {
    const cost = parseFloat(f.cost_price.value) || 0;
    const m = f.markup.value === '' ? state.markup : parseFloat(f.markup.value) || 0;
    $('#minPrice').textContent = `Мин. цена продажи: ${money(cost * (1 + m / 100))}`;
  };
  f.cost_price.oninput = f.markup.oninput = calc; calc();
  $('#cancel').onclick = () => (it ? openItem(it.id) : closeSheet());
  if (!it) f.name.focus();
  f.onsubmit = guard(async (e) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(f));
    if (body.markup === '') body.markup = null;
    const r = it ? await api('/api/items/' + it.id, { method: 'PUT', body })
      : await api('/api/items', { method: 'POST', body });
    toast('Сохранено'); openItem(r.id); loadItems();
  });
});

// ---------- сканер ----------
let scanner = null, lastCode = '', lastAt = 0;
$$('#modes .chip').forEach((b) => (b.onclick = () => {
  state.scanMode = b.dataset.m;
  $$('#modes .chip').forEach((x) => x.classList.toggle('on', x === b));
  $('#qtyRow').style.display = state.scanMode === 'view' ? 'none' : 'flex';
}));

async function startScanner() {
  if (scanner || !window.Html5Qrcode) return;
  if (!window.isSecureContext) {
    $('#reader').style.display = 'none';
    $('#camHint').innerHTML = '📵 Камера в браузере работает только по защищённой ссылке (https) или на этом компьютере. Откройте портал по ссылке из бота (/link) или введите код вручную.';
    return;
  }
  try {
    scanner = new Html5Qrcode('reader', { verbose: false });
    await scanner.start({ facingMode: 'environment' },
      { fps: 10, qrbox: (w, h) => ({ width: Math.min(w, h) * 0.8, height: Math.min(w, h) * 0.55 }) },
      onScan, () => {});
    $('#camHint').textContent = 'Наведите камеру на QR или штрихкод товара либо ячейки.';
  } catch (e) {
    scanner = null;
    $('#reader').style.display = 'none';
    $('#camHint').textContent = '📵 Нет доступа к камере: ' + (e.message || e) + '. Разрешите камеру в настройках браузера или введите код вручную.';
  }
}
async function stopScanner() {
  if (!scanner) return;
  try { await scanner.stop(); scanner.clear(); } catch (e) { /* уже остановлен */ }
  scanner = null;
}

function onScan(code) {
  const t = Date.now();
  if (code === lastCode && t - lastAt < 2500) return; // защита от двойного срабатывания
  lastCode = code; lastAt = t;
  if (navigator.vibrate) navigator.vibrate(60);
  handleCode(code);
}
$('#manual').onsubmit = (e) => { e.preventDefault(); const c = $('#manualCode').value.trim(); if (c) handleCode(c); };

const handleCode = guard(async (code) => {
  const r = await api('/api/items/by-code/' + encodeURIComponent(code));
  const box = $('#scanResult');
  if (r.type === 'item') {
    let it = r.item;
    if (state.scanMode !== 'view') {
      const qty = $('#scanQty').value || 1;
      it = await api(`/api/items/${it.id}/${state.scanMode}`, { method: 'POST', body: { qty, comment: 'Скан' } });
      toast(`${state.scanMode === 'in' ? '+' : '−'}${qty} · ${it.name} · остаток ${num(it.qty)}`);
    }
    box.innerHTML = itemCard(it);
    box.firstElementChild.classList.add('flash-ok');
    bindCards(box);
    if (state.scanMode === 'view') openItem(it.id);
  } else if (r.type === 'cell') {
    box.innerHTML = `<div class="card"><h3>🗄 Ячейка ${esc(r.cell.code)} · ${r.items.length} поз.</h3>
      <div class="list">${r.items.map(itemCard).join('') || '<p class="hint">Пусто</p>'}</div></div>`;
    bindCards(box);
  } else {
    box.innerHTML = `<div class="card"><h3>Код «${esc(code)}» не найден</h3>
      <button class="btn primary block" id="newFromScan">＋ Добавить товар с этим кодом</button></div>`;
    $('#newFromScan').onclick = () => openForm(null, { barcode: code });
  }
});

// ---------- ячейки ----------
const loadCells = guard(async () => {
  state.cells = await api('/api/cells');
  const racks = {};
  state.cells.forEach((c) => (racks[c.rack] ||= []).push(c));
  $('#racks').innerHTML = Object.entries(racks).map(([r, cs]) => `
    <div class="rack"><h4>Стеллаж ${r}</h4>
      ${cs.slice().sort((a, b) => b.level - a.level).map((c) =>
        `<button class="shelf ${c.items ? 'full' : ''}" data-c="${esc(c.code)}">П${c.level} · ${c.items ? num(c.total_qty) + ' шт.' : 'пусто'}</button>`).join('')}
    </div>`).join('');
  $$('.shelf').forEach((b) => (b.onclick = () => openCell(b.dataset.c)));
});

const openCell = guard(async (code) => {
  const items = await api('/api/items?cell=' + encodeURIComponent(code));
  openSheet(`<h2>🗄 Ячейка ${esc(code)}</h2><div class="hint">${items.length} позиций</div>
    <div class="list" style="margin-top:10px">${items.map(itemCard).join('') || '<p class="hint">Пусто</p>'}</div>
    <button class="btn ghost block" id="delCell" style="color:var(--red);margin-top:10px">Удалить ячейку</button>`);
  bindCards($('#sheetBody'));
  $('#delCell').onclick = guard(async () => {
    if (!confirm('Удалить ячейку ' + code + '?')) return;
    await api('/api/cells/' + encodeURIComponent(code), { method: 'DELETE' });
    toast('Ячейка удалена'); closeSheet(); loadCells();
  });
});

$('#addCell').onclick = () => {
  openSheet(`<h2>＋ Новая ячейка</h2><form id="cf" style="margin-top:10px">
    <div class="row"><label class="f">Стеллаж<input name="rack" type="number" min="1" required></label>
    <label class="f">Полка (уровень)<input name="level" type="number" min="1" required></label></div>
    <button class="btn primary block">Добавить</button></form>`);
  $('#cf').onsubmit = guard(async (e) => {
    e.preventDefault();
    const c = await api('/api/cells', { method: 'POST', body: { rack: +e.target.rack.value, level: +e.target.level.value } });
    toast('Добавлена ' + c.code); closeSheet(); loadCells();
  });
};

// ---------- журнал ----------
const loadLog = guard(async () => {
  const ms = await api('/api/movements?limit=200');
  $('#log').innerHTML = ms.length ? `<div class="card hist">${ms.map((m) => movLine(m, true)).join('')}</div>`
    : '<div class="empty">Движений пока нет</div>';
});

// ---------- ещё ----------
const loadMore = guard(async () => {
  const [me, s] = await Promise.all([api('/api/me'), api('/api/summary')]);
  $('#markupInput').value = s.default_markup;
  if (me.public_url) { $('#linkCard').style.display = ''; $('#publicUrl').href = me.public_url; $('#publicUrl').textContent = me.public_url; }
});
$('#markupForm').onsubmit = guard(async (e) => {
  e.preventDefault();
  await api('/api/settings/markup', { method: 'PUT', body: { value: parseFloat($('#markupInput').value) } });
  state.markup = parseFloat($('#markupInput').value);
  toast('Наценка сохранена');
});
$('#impFile').onchange = guard(async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const fd = new FormData(); fd.append('file', file);
  $('#impResult').innerHTML = '<p class="hint">Загружаю…</p>';
  try {
    const r = await api('/api/import', { method: 'POST', body: fd });
    $('#impResult').innerHTML = `<p>✅ Создано: <b>${r.created}</b>, обновлено: <b>${r.updated}</b></p>` +
      (r.errors.length ? `<p class="hint" style="color:var(--red)">${r.errors.map(esc).join('<br>')}</p>` : '');
    state.cells = [];
  } finally { e.target.value = ''; }
});
$('#pwForm').onsubmit = guard(async (e) => {
  e.preventDefault();
  await api('/api/password', { method: 'POST', body: { old: e.target.old.value, new: e.target.new.value } });
  e.target.reset(); toast('Пароль изменён');
});
$('#logout').onclick = guard(async () => { await api('/api/logout', { method: 'POST' }); location.href = '/login'; });

// ---------- старт ----------
loadItems();
ensureCells().catch(() => {});
