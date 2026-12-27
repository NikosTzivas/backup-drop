(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const api = () => (window.pywebview && window.pywebview.api) || null;
  // ===== UI kit: small helpers shared by every part of the window =====
  const NS = 'http://www.w3.org/2000/svg';
  function icon(name) {
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('class', 'i');
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS(NS, 'use');
    use.setAttribute('href', '#i-' + name);
    svg.appendChild(use);
    return svg;
  }
  function h(tag, className, text) {
    const e = document.createElement(tag);
    if (className) e.className = className;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  // A status mark holds every glyph; CSS shows the one that fits its class (off, run, ok, failed, warn, skipped).
  function mark(state, large) {
    const m = h('span', 'mark ' + (state || 'off') + (large ? ' lg' : ''));
    m.appendChild(h('span', 'spin'));
    const glyph = (cls, d) => {
      const svg = document.createElementNS(NS, 'svg');
      svg.setAttribute('class', 'g ' + cls);
      svg.setAttribute('viewBox', '0 0 24 24');
      const p = document.createElementNS(NS, 'path');
      p.setAttribute('d', d);
      p.setAttribute('pathLength', '1');
      svg.appendChild(p);
      return svg;
    };
    m.append(glyph('chk', 'M5 12.5l4.5 4.5L19 7.5'), glyph('x', 'M6 6l12 12M18 6L6 18'), glyph('dash', 'M7 12h10'));
    return m;
  }
  function setMark(m, state, live) {
    const large = m.classList.contains('lg');
    m.className = 'mark ' + state + (large ? ' lg' : '') + (live ? ' live' : '');
  }
  // Update a list in place, keyed, so a poll every second never redraws (and never replays the animations of) what did not change.
  function syncKeyed(container, items, keyOf, create, update) {
    const keys = items.map((item, i) => String(keyOf(item, i)));
    [...container.children].forEach((c) => { if (!keys.includes(c.dataset.key)) c.remove(); });
    items.forEach((item, i) => {
      let el = [...container.children].find((c) => c.dataset.key === keys[i]);
      if (!el) { el = create(item); el.dataset.key = keys[i]; }
      update(el, item);
      if (container.children[i] !== el) container.insertBefore(el, container.children[i] || null);
    });
  }
  const duration = (ms) => { if (ms < 1000) return ''; const s = Math.max(0, Math.round(ms / 1000)); return s < 60 ? `${s} s` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')} min`; };

  // ---- the modal dialog ----
  function showModal(title, kind, items, okText, cancelText) {
    return new Promise((resolve) => {
      $('modalTitle').textContent = title;
      $('modalTitle').className = kind || '';
      const list = $('modalList');
      list.textContent = '';
      items.forEach((item) => {
        const li = h('li', item.ok === false ? 'bad' : '');
        li.append(h('span', 'k', item.name || ''), h('span', 'v', item.text || ''));
        list.append(li);
      });
      $('modalOk').textContent = okText || 'OK';
      $('modalCancel').hidden = !cancelText;
      $('modalCancel').textContent = cancelText || '';
      $('modal').hidden = false;
      $('modalOk').focus();
      const close = (value) => { $('modal').hidden = true; $('modalOk').onclick = null; $('modalCancel').onclick = null; resolve(value); };
      $('modalOk').onclick = () => close(true);
      $('modalCancel').onclick = () => close(false);
    });
  }
  // ---- the timeline of an action: finished steps, the step that runs now, a failed step ----
  // steps: [{ status: ok|run|failed|skipped, title, detail, time, tag }]
  function renderTimeline(list, steps, withTime) {
    list.className = 'timeline' + (withTime ? '' : ' no-time');
    syncKeyed(list, steps, (s, i) => s.key !== undefined ? s.key : i, () => {
      const li = h('li');
      const body = h('div', 't-body');
      body.append(h('span', 't-tag'), h('span', 't-title'), h('span', 't-detail'));
      li.append(mark('off'), h('span', 't-time'), body);
      return li;
    }, (li, s) => {
      li.className = s.status === 'failed' ? 'bad' : '';
      const m = li.querySelector('.mark');
      if (!m.classList.contains(s.status)) setMark(m, s.status, false);
      li.querySelector('.t-time').textContent = s.time || '';
      const tag = li.querySelector('.t-tag');
      tag.textContent = s.tag || ''; tag.hidden = !s.tag;
      li.querySelector('.t-title').textContent = s.title || '';
      const detail = li.querySelector('.t-detail');
      detail.textContent = s.detail || ''; detail.hidden = !s.detail;
    });
    const last = list.lastElementChild;
    if (last && list.dataset.follow === 'on') list.scrollTop = list.scrollHeight;
  }
  // Theme: light by default; the choice is remembered where the window can store it.
  function setTheme(t) {
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem('bdrop-theme', t); } catch (e) { /* the window cannot store it: it still switches */ }
  }
  (function () {
    const b = document.getElementById('btnTheme');
    if (b) b.addEventListener('click', () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
  })();


  // Liquid Glass menu (the drop button): glass on / off, wash colours, still or moving, movement, speed, strength. Kept in this window's own storage.
  const GLASS_PALETTES = {
    none: { name: 'None' },
    mist: { name: 'Mist', still: ['#b8c6e6', '#d9c8ec'], vivid: ['#7c93ff', '#c77dff'], dark: ['#3a4a86', '#5a3f8a'], base: '#eef1f6' },
    sky:  { name: 'Sky',  still: ['#9fd0f5', '#c3d4f7'], vivid: ['#38b6ff', '#6c7cff'], dark: ['#1d6aa6', '#3a52b0'], base: '#eef4fa' },
    mint: { name: 'Mint', still: ['#a6e3cc', '#bfe6ef'], vivid: ['#1fd6a0', '#2bb8e8'], dark: ['#17856a', '#1c7a96'], base: '#eef7f3' },
    rose: { name: 'Rose', still: ['#f2b8cf', '#e4c6f0'], vivid: ['#ff6fa5', '#b86cf0'], dark: ['#a8386a', '#7a3fa0'], base: '#f9eff3' },
    sand: { name: 'Sand', still: ['#f0d6a8', '#f2c4b4'], vivid: ['#ffb43a', '#ff7a59'], dark: ['#9a7226', '#9a4a36'], base: '#f8f3ea' },
    stone:{ name: 'Stone',still: ['#c4cad6', '#d6d9e0'], vivid: ['#7d8aa8', '#a3adc4'], dark: ['#3f4960', '#30384a'], base: '#f0f1f4' },
  };
  const GLASS_EFFECTS = [['drift', 'Drift'], ['liquid', 'Liquid'], ['waves', 'Waves'], ['pulse', 'Pulse']];
  const SPEED = [2.4, 1.6, 1, 0.62, 0.38];
  const STRENGTH = [0.3, 0.5, 0.72, 0.88, 1];
  const GLASS_DEFAULT = { palette: 'none', motion: 'still', effect: 'liquid', speed: 3, strength: 3 };
  function readGlassBg() {
    try {
      const raw = JSON.parse(localStorage.getItem('bdrop-glassbg') || 'null') || {};
      const n = (v, d) => (Number.isInteger(v) && v >= 1 && v <= 5 ? v : d);
      return {
        palette: GLASS_PALETTES[raw.palette] ? raw.palette : GLASS_DEFAULT.palette,
        motion: raw.motion === 'moving' ? 'moving' : 'still',
        effect: GLASS_EFFECTS.some((e) => e[0] === raw.effect) ? raw.effect : GLASS_DEFAULT.effect,
        speed: n(raw.speed, 3), strength: n(raw.strength, 3),
      };
    } catch (e) { return { ...GLASS_DEFAULT }; }
  }
  let glassBg = readGlassBg();
  function applyGlassBg() {
    const root = document.documentElement;
    const p = GLASS_PALETTES[glassBg.palette];
    const dark = root.dataset.theme === 'dark';
    const wash = glassBg.palette !== 'none';
    root.dataset.wash = wash ? 'on' : 'off';
    root.dataset.motion = glassBg.motion;
    root.dataset.effect = glassBg.effect;
    if (wash) {
      const pair = dark ? p.dark : glassBg.motion === 'moving' ? p.vivid : p.still;
      root.style.setProperty('--gc1', pair[0]);
      root.style.setProperty('--gc2', pair[1]);
      root.style.setProperty('--gbase', dark ? '#0b0f12' : p.base);
    }
    root.style.setProperty('--gspeed', String(SPEED[glassBg.speed - 1]));
    root.style.setProperty('--gint', String(STRENGTH[glassBg.strength - 1]));
  }
  function setGlassBg(patch) {
    glassBg = { ...glassBg, ...patch };
    if (glassBg.motion === 'moving' && glassBg.palette === 'none') glassBg.palette = 'mist';
    try { localStorage.setItem('bdrop-glassbg', JSON.stringify(glassBg)); } catch (e) { /* the window cannot store it: it still switches */ }
    applyGlassBg();
    renderGlassMenu();
  }
  function setGlass(on) {
    document.documentElement.dataset.glass = on ? 'on' : 'off';
    const b = document.getElementById('btnGlass');
    if (b) { b.setAttribute('aria-pressed', on ? 'true' : 'false'); b.classList.toggle('is-glass', on); }
    try { localStorage.setItem('bdrop-glass', on ? '1' : '0'); } catch (e) { /* the window cannot store it: it still switches */ }
    renderGlassMenu();
  }
  let glassMenu = null;
  function renderGlassMenu() {
    if (!glassMenu) return;
    const on = document.documentElement.dataset.glass === 'on';
    const chip = (label, active, attr) => `<button type="button" class="gm-chip${active ? ' on' : ''}" ${attr}>${label}</button>`;
    const moving = glassBg.motion === 'moving';
    const range = (key, label) => `<label class="gm-range"><span>${label}</span><input type="range" min="1" max="5" step="1" value="${glassBg[key]}" data-range="${key}"></label>`;
    glassMenu.innerHTML =
      `<div class="gm-row gm-head"><b>Liquid Glass</b><button type="button" class="gm-switch${on ? ' on' : ''}" data-act="glass" role="switch" aria-checked="${on}"><i></i></button></div>` +
      `<div class="gm-title">Colours</div><div class="gm-chips">${Object.keys(GLASS_PALETTES).map((id) => {
        const p = GLASS_PALETTES[id];
        const sw = id === 'none' ? '' : `<i class="gm-dot" style="background:linear-gradient(135deg,${p.vivid[0]},${p.vivid[1]})"></i>`;
        return chip(sw + p.name, glassBg.palette === id, `data-palette="${id}"`);
      }).join('')}</div>` +
      `<div class="gm-title">Background</div><div class="gm-chips">${chip('Still', !moving, 'data-motion="still"')}${chip('Moving', moving, 'data-motion="moving"')}</div>` +
      (moving && glassBg.palette !== 'none'
        ? `<div class="gm-title">Movement</div><div class="gm-chips">${GLASS_EFFECTS.map((e) => chip(e[1], glassBg.effect === e[0], `data-effect="${e[0]}"`)).join('')}</div>` + range('speed', 'Speed') + range('strength', 'Strength')
        : '');
  }
  function placeGlassMenu() {
    const b = document.getElementById('btnGlass');
    if (!b || !glassMenu) return;
    const r = b.getBoundingClientRect();
    glassMenu.style.top = `${Math.round(r.bottom + 8)}px`;
    glassMenu.style.right = `${Math.max(8, Math.round(window.innerWidth - r.right))}px`;
  }
  function closeGlassMenu() {
    if (!glassMenu) return;
    glassMenu.remove(); glassMenu = null;
    const b = document.getElementById('btnGlass');
    if (b) b.setAttribute('aria-expanded', 'false');
  }
  (function () {
    const b = document.getElementById('btnGlass');
    if (!b) return;
    setGlass(document.documentElement.dataset.glass === 'on');
    applyGlassBg();
    b.addEventListener('click', (ev) => {
      ev.stopPropagation();
      if (glassMenu) { closeGlassMenu(); return; }
      glassMenu = document.createElement('div');
      glassMenu.className = 'gm-menu';
      glassMenu.setAttribute('role', 'dialog');
      glassMenu.setAttribute('aria-label', 'Liquid Glass');
      document.body.appendChild(glassMenu);
      b.setAttribute('aria-expanded', 'true');
      renderGlassMenu(); placeGlassMenu();
      glassMenu.addEventListener('click', (e) => {
        e.stopPropagation();
        const t = e.target.closest('button'); if (!t) return;
        if (t.dataset.act === 'glass') setGlass(document.documentElement.dataset.glass !== 'on');
        else if (t.dataset.palette) setGlassBg({ palette: t.dataset.palette });
        else if (t.dataset.motion) setGlassBg({ motion: t.dataset.motion });
        else if (t.dataset.effect) setGlassBg({ effect: t.dataset.effect });
      });
      glassMenu.addEventListener('input', (e) => { const k = e.target.dataset && e.target.dataset.range; if (k) setGlassBg({ [k]: Number(e.target.value) }); });
    });
    document.addEventListener('click', (e) => { if (glassMenu && !glassMenu.contains(e.target)) closeGlassMenu(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeGlassMenu(); });
    window.addEventListener('resize', placeGlassMenu);
    // The sun / moon button changes the colours of the wash too (dark pair or light pair).
    new MutationObserver(applyGlassBg).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  })();

  // ===== Backup Drop window =====
  const logoImg = $('logoImg');
  logoImg.addEventListener('load', () => { if (logoImg.naturalWidth > 0) $('logo').classList.add('has-image'); });
  if (logoImg.complete && logoImg.naturalWidth > 0) $('logo').classList.add('has-image');
  { const old = $('headMark'); const m = mark('off'); m.id = 'headMark'; old.replaceWith(m); }

  // The window talks to Python through window.pywebview.api.*; every answer is {ok, ...} or a plain value.
  const call = async (name, ...args) => {
    const a = api();
    if (!a || !a[name]) return { ok: false, error: 'Το app δεν απαντά.' };
    try { return await a[name](...args); } catch (e) { return { ok: false, error: String((e && e.message) || e) }; }
  };

  let currentTab = 'dash';
  function showTab(name) {
    currentTab = name;
    document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.dataset.tab === name));
    document.querySelectorAll('.pane').forEach((p) => p.classList.toggle('active', p.id === name));
    if (name === 'log') refreshLog();
  }
  document.querySelectorAll('.tab').forEach((tab) => tab.addEventListener('click', () => showTab(tab.dataset.tab)));
  $('btnGoSettings').addEventListener('click', () => showTab('settings'));

  // ---------- small formatters ----------
  const bytes = (n) => {
    if (typeof n !== 'number' || Number.isNaN(n)) return '';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
    return (i === 0 ? String(Math.round(n)) : n.toFixed(n < 10 ? 2 : 1)) + ' ' + units[i];
  };
  const when = (sec) => (sec ? new Date(sec * 1000).toLocaleString('el-GR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }) : '');
  const nowSec = () => Date.now() / 1000;
  function everyText(min) {
    if (!min) return 'μόνο με εντολή';
    if (min < 60) return `κάθε ${min} λεπτά`;
    if (min % 1440 === 0) return min === 1440 ? 'κάθε μέρα' : min === 10080 ? 'κάθε εβδομάδα' : `κάθε ${min / 1440} μέρες`;
    if (min % 60 === 0) return min === 60 ? 'κάθε ώρα' : `κάθε ${min / 60} ώρες`;
    return `κάθε ${min} λεπτά`;
  }
  function inText(sec) {
    const d = sec - nowSec();
    if (d <= 0) return 'τώρα';
    const m = Math.round(d / 60);
    if (m < 1) return 'σε λίγα δευτερόλεπτα';
    if (m < 60) return `σε ${m} λεπτά`;
    const hr = Math.floor(m / 60);
    if (hr < 48) return hr === 1 ? 'σε 1 ώρα' : `σε ${hr} ώρες`;
    return `σε ${Math.floor(hr / 24)} μέρες`;
  }
  const setMsg = (id, text, kind) => { const e = $(id); e.textContent = text || ''; e.className = 'form-msg' + (kind ? ' ' + kind : ''); };
  const fail = (title, text) => showModal(title, 'bad', [{ ok: false, name: 'Λόγος', text }], 'OK');

  // ---------- state ----------
  let state = null;          // last status from Python
  let staged = [];           // dropped / picked items waiting for "send": { path, name, kind, size, info }
  let editingId = '';        // id of the job being edited in the form, or ''

  // ---------- staged items ----------
  function renderStaged() {
    syncKeyed($('items'), staged, (it) => it.path, (it) => {
      const li = h('li');
      const body = h('div');
      body.append(h('span', 'it-name'), h('span', 'it-sub'));
      const rm = h('button', 'btn xs danger');
      rm.title = 'Αφαίρεση';
      rm.setAttribute('aria-label', 'Αφαίρεση');
      rm.append(icon('x'));
      li.append(icon(it.kind === 'folder' ? 'folder' : 'file'), body, h('span', 'it-size'), rm);
      return li;
    }, (li, it) => {
      li.querySelector('.it-name').textContent = it.name + (it.kind === 'folder' ? '  → zip' : '');
      li.querySelector('.it-sub').textContent = it.path.replace(/\/$/, '');
      li.querySelector('.it-size').textContent = it.kind === 'folder'
        ? (it.info ? `${it.info.files} αρχεία · ${bytes(it.info.bytes)}${it.info.truncated ? '+' : ''}` : 'μετράω…')
        : bytes(it.size);
      li.querySelector('button').onclick = () => { staged = staged.filter((x) => x.path !== it.path); renderStaged(); };
    });
    $('stagedFoot').hidden = staged.length === 0;
    $('stagedChip').textContent = staged.length ? `${staged.length} επιλεγμένα` : '';
    $('stagedChip').className = 'chip' + (staged.length ? ' info' : '');
    $('zipTogether').closest('label').hidden = staged.length < 2;
    paintSend();
  }
  function paintSend() {
    const ready = Boolean(state && state.telegram.configured);
    const b = $('btnSend');
    b.disabled = !ready || staged.length === 0;
    b.title = ready ? '' : 'Πρώτα ρύθμισε το Telegram (tab Ρυθμίσεις)';
  }
  function addStaged(items) {
    let added = 0;
    (items || []).forEach((it) => {
      if (!it || !it.path || staged.some((x) => x.path === it.path)) return;
      const entry = { path: it.path, name: it.name, kind: it.kind, size: it.size, info: null };
      staged.push(entry);
      added += 1;
      if (entry.kind === 'folder') call('folder_info', entry.path).then((info) => { if (info && typeof info.bytes === 'number') { entry.info = info; renderStaged(); } });
    });
    showTab('dash');
    renderStaged();
    if (added) { const z = $('dropzone'); z.classList.remove('flash'); void z.offsetWidth; z.classList.add('flash'); }
  }
  window.__bdDropped = addStaged;   // Python calls this after a drop


  // ---------- join the downloaded parts ----------
  let joinGroups = [];       // [{base, paths, count, bytes, ok, problems, warnings}]
  let joinPoll = null;
  let joinFinal = null;      // last finished result, kept until the next load
  function renderJoin() {
    const list = $('joinGroups');
    list.textContent = '';
    joinGroups.forEach((g) => {
      const li = h('li');
      const body = h('div');
      const name = h('span', 'it-name', g.base);
      const sub = h('span', 'it-sub', g.ok ? `${g.count} κομμάτια · πλήρη ✓` : g.problems.join(' · '));
      if (!g.ok) sub.style.color = 'var(--bad)';
      body.append(name, sub);
      if (g.warnings && g.warnings.length) body.append(h('span', 'it-sub', '⚠️ ' + g.warnings.join(' ')));
      li.append(icon('file'), body, h('span', 'it-size', bytes(g.bytes)));
      list.append(li);
    });
    const has = joinGroups.length > 0;
    $('joinEmpty').hidden = has;
    $('joinFoot').hidden = !has;
    $('joinShaField').hidden = !has;
    $('joinChip').textContent = has ? `${joinGroups.length} backup` : '';
    $('joinChip').className = 'chip' + (has ? ' info' : '');
    const single = joinGroups.length === 1 && joinGroups[0].ok;
    const go = $('btnJoinGo');
    go.disabled = !single || (joinPoll !== null);
    go.title = joinGroups.length > 1 ? 'Φόρτωσε κομμάτια ενός μόνο backup τη φορά' : (single ? '' : 'Λείπουν κομμάτια');
    setMsg('joinMsg', joinGroups.length > 1 ? 'Βρέθηκαν κομμάτια από περισσότερα backup. Καθάρισε και φόρτωσε ένα τη φορά.' : '', joinGroups.length > 1 ? 'bad' : '');
  }
  function joinAdd(r) {
    if (!r || r.ok === false) { if (r && r.error) fail('Δεν φορτώθηκαν', r.error); return; }
    const incoming = r.groups || [];
    if (!incoming.length) { setMsg('joinMsg', 'Δεν βρέθηκαν αρχεία .001, .002, … εκεί.', 'bad'); return; }
    // merge by name: loading more parts of the same backup replaces its group
    incoming.forEach((g) => { joinGroups = joinGroups.filter((x) => x.base !== g.base); joinGroups.push(g); });
    // parts loaded in several rounds: re-check the union so "missing" disappears when the rest arrives
    const all = joinGroups.flatMap((g) => g.paths);
    call('join_inspect', all).then((again) => { if (again && again.groups) { joinGroups = again.groups; renderJoin(); } });
    joinFinal = null; $('joinResult').hidden = true; $('joinBar').hidden = true;
    renderJoin();
  }
  const prevDropped = window.__bdDropped;
  window.__bdDropped = (items) => {
    if (currentTab === 'join') { call('join_inspect', (items || []).map((i) => i.path)).then(joinAdd); return; }
    prevDropped(items);
  };
  $('btnJoinFiles').addEventListener('click', async () => joinAdd(await call('join_pick', false)));
  $('btnJoinFolder').addEventListener('click', async () => joinAdd(await call('join_pick', true)));
  $('btnJoinClear').addEventListener('click', () => { if (joinPoll) return; joinGroups = []; $('joinResult').hidden = true; $('joinBar').hidden = true; $('joinSha').value = ''; setMsg('joinMsg', ''); renderJoin(); });
  $('btnJoinGo').addEventListener('click', async () => {
    const r = await call('join_start', joinGroups[0].paths, $('joinSha').value);
    if (!r.ok) { if (!r.cancelled) fail('Δεν έγινε η ένωση', r.error); return; }
    $('joinResult').hidden = true;
    $('joinBar').hidden = false; $('joinBar').className = 'bar live'; $('joinFill').style.width = '0%';
    setMsg('joinMsg', '');
    joinPoll = setInterval(pollJoin, 400);
    renderJoin();
  });
  async function pollJoin() {
    const st = await call('join_status');
    if (!st || st.ok === false) return;
    if (st.state === 'running') { $('joinFill').style.width = (st.total ? Math.round(st.done / st.total * 100) : 0) + '%'; return; }
    clearInterval(joinPoll); joinPoll = null;
    $('joinFill').style.width = '100%'; $('joinBar').className = 'bar';
    const box = $('joinResult');
    box.textContent = '';
    box.hidden = false;
    if (st.state === 'done') {
      const verdict = st.match === true ? '✅ Το sha256 ταιριάζει: το αρχείο είναι ακριβώς το αρχικό.'
        : st.match === false ? '❌ Το sha256 ΔΕΝ ταιριάζει: λείπει ή είναι χαλασμένο κάποιο κομμάτι. Κατέβασέ τα ξανά.'
        : 'sha256: ' + st.sha256 + ' (σύγκρινέ το με το σχόλιο του τελευταίου μέρους)';
      box.className = 'result ' + (st.match === false ? 'bad' : 'ok');
      const body = h('div');
      body.append(h('b', '', `Έτοιμο: ${st.dest.split('/').pop()} · ${bytes(st.bytes)}`), h('span', '', verdict), h('br'), h('span', '', st.dest));
      body.style.flex = '1'; body.style.minWidth = '0'; body.style.wordBreak = 'break-all';
      const reveal = h('button', 'btn small');
      reveal.textContent = window.__bdLinux ? 'Άνοιγμα φακέλου' : 'Εμφάνιση στο Finder';
      reveal.style.cssText = 'white-space:nowrap;flex-shrink:0;align-self:center';
      reveal.onclick = () => call('reveal', st.dest);
      box.append(body, reveal);
      if (st.match === false) $('joinBar').className = 'bar bad';
    } else {
      box.className = 'result bad';
      const body = h('div');
      body.append(h('b', '', 'Η ένωση απέτυχε'), h('span', '', st.error || ''));
      box.append(body);
    }
    renderJoin();
  }
  renderJoin();

  $('btnPickFiles').addEventListener('click', async () => { const r = await call('pick_files'); if (r && r.ok) addStaged(r.items); });
  $('btnPickFolder').addEventListener('click', async () => { const r = await call('pick_folder'); if (r && r.ok) addStaged(r.items); });
  $('btnClear').addEventListener('click', () => { staged = []; renderStaged(); });
  $('btnSend').addEventListener('click', async () => {
    const r = await call('send_items', staged.map((s) => s.path), $('zipTogether').checked);
    if (!r.ok) { fail('Δεν στάλθηκε', r.error); return; }
    staged = []; renderStaged();
    setTimeout(refresh, 300);
  });
  $('btnRunAll').addEventListener('click', async () => {
    const r = await call('run_all');
    if (!r.ok) fail('Δεν ξεκίνησε', r.error);
    setTimeout(refresh, 300);
  });

  // The whole window is a drop target. Python receives the real paths (see main.py); here we only draw the feedback.
  let dragDepth = 0;
  const hasFiles = (e) => Array.from((e.dataTransfer && e.dataTransfer.types) || []).includes('Files');
  const dropTarget = () => (currentTab === 'join' ? $('joinDrop') : $('dropzone'));
  const clearOver = () => { $('dropzone').classList.remove('over'); $('joinDrop').classList.remove('over'); };
  document.addEventListener('dragenter', (e) => { if (!hasFiles(e)) return; dragDepth += 1; if (currentTab !== 'join') showTab('dash'); dropTarget().classList.add('over'); });
  document.addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
  document.addEventListener('dragleave', (e) => { if (!hasFiles(e)) return; dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) clearOver(); });
  document.addEventListener('drop', (e) => { e.preventDefault(); dragDepth = 0; clearOver(); });

  // ---------- rendering the status ----------
  function renderStrip(s) {
    const tg = s.telegram, eng = s.engine;
    let level = 'off', text, sub, mac = '', tgNode = '', moving = false;
    if (!tg.configured) { level = 'warn'; text = 'Δεν έχει ρυθμιστεί το Telegram'; sub = 'Βάλε το token και το Chat ID στις Ρυθμίσεις.'; tgNode = 'unknown'; }
    else if (eng.busy) { level = 'ok'; text = 'Στέλνει στο Telegram…'; sub = `${eng.current.label} · ${Math.round(eng.current.percent)}%` + (eng.current.uploading ? ` · ${etaText(eng.current)}${eng.queued ? ' (μόνο αυτό)' : ''}` : '') + (eng.queued ? ` · σε ουρά: ${eng.queued}` : ''); mac = 'on'; tgNode = 'on'; moving = true; }
    else { level = 'ok'; text = 'Έτοιμο για αποστολή'; sub = `Chat ${tg.chat_id}` + (tg.commands.enabled ? ' · εντολές Telegram ενεργές' : ' · εντολές Telegram κλειστές'); mac = 'on'; tgNode = 'on'; }
    $('placeText').textContent = text;
    $('placeSub').textContent = sub;
    $('placement').className = 'placement ' + level;
    $('nodeMac').className = 'pnode ' + mac;
    $('nodeTg').className = 'pnode ' + tgNode;
    $('placeWire').className = 'wire' + (moving ? ' moving' : '');
    $('btnGoSettings').hidden = tg.configured;
  }

  // «απομένουν ~1 ώρ. 5 λεπτά · 2.1 MB/s», from the numbers the engine measures
  function etaText(cur) {
    if (cur.eta === null || cur.eta === undefined || !cur.speed) return 'υπολογίζω τον χρόνο…';
    const s = Math.round(cur.eta);
    const left = s < 60 ? `${s} δευτ.` : s < 3600 ? `${Math.floor(s / 60)} λεπτά` : `${Math.floor(s / 3600)} ώρ. ${Math.floor((s % 3600) / 60)} λεπτά`;
    const speed = cur.speed >= 1048576 ? `${(cur.speed / 1048576).toFixed(1)} MB/s` : `${Math.round(cur.speed / 1024)} KB/s`;
    return `απομένουν ~${left} · ${speed}`;
  }

  function renderActivity(eng) {
    const cur = eng.current, last = eng.last;
    const steps = cur ? cur.steps : last ? last.steps : [];
    const result = $('actResult'), bar = $('actBar');
    $('actEmpty').hidden = Boolean(cur || last);
    if (cur) {
      $('actTitle').textContent = 'Αποστολή: ' + cur.label;
      $('actDesc').textContent = cur.source + (cur.uploading ? ` · ${etaText(cur)}${eng.queued ? ' (μόνο αυτό το backup)' : ''}` : '') + (eng.queued ? ` · σε ουρά: ${eng.queued}` : '');
      $('actTimer').textContent = duration(Date.now() - cur.started * 1000) || '0 s';
      $('actTimer').className = 'chip info';
      bar.hidden = false; bar.className = 'bar live';
      $('actFill').style.width = cur.percent + '%';
      result.hidden = true;
    } else {
      $('actTitle').textContent = 'Δραστηριότητα';
      $('actTimer').textContent = ''; $('actTimer').className = 'chip';
      bar.hidden = true;
      if (last) {
        $('actDesc').textContent = `Η τελευταία ενέργεια · ${when(last.time)}`;
        result.hidden = false;
        // Rebuilt only when the result itself changes: rebuilding every second would replay the check-mark animation.
        const key = `${last.id}|${last.ok}|${last.skipped}|${last.summary}`;
        if (result.dataset.key !== key) {
          result.dataset.key = key;
          result.className = 'result ' + (last.ok ? 'ok' : 'bad');
          result.textContent = '';
          const body = h('div');
          body.append(h('b', '', last.ok ? (last.skipped ? 'Καμία αλλαγή' : 'Ολοκληρώθηκε') : 'Δεν πέτυχε'), h('span', '', last.summary));
          result.append(mark(last.ok ? 'ok' : 'failed'), body);
        }
      } else {
        $('actDesc').textContent = 'Καμία ενέργεια αυτή τη στιγμή.';
        result.hidden = true;
      }
    }
    $('actSteps').dataset.follow = cur ? 'on' : 'off';
    renderTimeline($('actSteps'), steps.map((x) => ({ key: x.id, status: x.status, title: x.title, detail: x.detail })), false);
  }

  function renderHistory(eng) {
    $('histEmpty').hidden = eng.history.length > 0;
    syncKeyed($('histList'), eng.history, (x) => x.id, () => {
      const li = h('li');
      const body = h('div');
      const head = h('div');
      head.append(h('span', 'h-label'), h('span', 'h-src'));
      body.append(head, h('span', 'h-sum'));
      li.append(mark('off'), body, h('span', 'h-time'));
      return li;
    }, (li, x) => {
      const want = x.ok ? (x.skipped ? 'skipped' : 'ok') : 'failed';
      li.className = x.ok ? '' : 'bad';
      const m = li.querySelector('.mark');
      if (!m.classList.contains(want)) setMark(m, want, false);
      li.querySelector('.h-label').textContent = x.label;
      li.querySelector('.h-src').textContent = x.source;
      li.querySelector('.h-sum').textContent = x.summary;
      li.querySelector('.h-time').textContent = when(x.time);
    });
  }

  function renderJobs(s) {
    const jobs = s.jobs;
    $('jobsEmpty').hidden = jobs.length > 0;
    $('jobsChip').textContent = jobs.length ? `${jobs.length}` : '';
    $('btnRunAll').disabled = !s.telegram.configured || jobs.length === 0;
    syncKeyed($('jobList'), jobs, (j) => j.id, () => {
      const li = h('li');
      const sw = h('button', 'gm-switch');
      sw.setAttribute('role', 'switch');
      sw.append(document.createElement('i'));
      const body = h('div');
      body.append(h('span', 'j-name'), h('span', 'j-path'), h('div', 'j-meta'));
      const actions = h('div', 'j-actions');
      [['play', 'Τρέξε τώρα', 'run'], ['edit', 'Επεξεργασία', 'edit'], ['trash', 'Διαγραφή', 'del']].forEach(([ic, title, act]) => {
        const b = h('button', 'btn xs' + (act === 'del' ? ' danger' : ''));
        b.title = title; b.setAttribute('aria-label', title); b.dataset.act = act; b.append(icon(ic));
        actions.append(b);
      });
      li.append(sw, body, actions);
      return li;
    }, (li, j) => {
      li.className = j.enabled ? '' : 'off';
      const sw = li.querySelector('.gm-switch');
      sw.classList.toggle('on', j.enabled);
      sw.setAttribute('aria-checked', String(j.enabled));
      sw.title = j.enabled ? 'Ενεργό: πάτα για παύση' : 'Σε παύση: πάτα για ενεργοποίηση';
      sw.onclick = async () => { const r = await call('job_update', j.id, { enabled: !j.enabled }); if (!r.ok) fail('Δεν άλλαξε', r.error); refresh(); };
      li.querySelector('.j-name').textContent = j.name;
      li.querySelector('.j-path').textContent = j.path;
      const meta = li.querySelector('.j-meta');
      meta.textContent = '';
      const add = (text, cls) => meta.append(h('span', cls || '', text));
      add(everyText(j.interval_min));
      if (j.incremental) add('μόνο αλλαγές');
      if (j.interval_min && j.enabled && j.next_run !== null && !j.pending) add('επόμενο ' + inText(j.next_run));
      if (!j.enabled) add('σε παύση');
      if (j.pending) add('σε ουρά / εκτελείται', 'run');
      else if (j.last_ok === true) add('✓ ' + when(j.last_ok_at), 'ok');
      else if (j.last_ok === false) add('✗ ' + (j.last_error || 'απέτυχε'), 'bad');
      else add('δεν έχει τρέξει ακόμα');
      li.querySelector('[data-act=run]').onclick = async () => { const r = await call('job_run', j.id); if (!r.ok) fail('Δεν ξεκίνησε', r.error); setTimeout(refresh, 300); };
      li.querySelector('[data-act=edit]').onclick = () => startEdit(j);
      li.querySelector('[data-act=del]').onclick = async () => {
        const yes = await showModal(`Να διαγραφεί το «${j.name}»;`, '', [{ ok: true, name: 'Προσοχή', text: 'Σταματούν τα αυτόματα backups αυτού του path. Τα αρχεία σου δεν πειράζονται και ό,τι στάλθηκε ήδη μένει στο Telegram.' }], 'Διαγραφή', 'Άκυρο');
        if (!yes) return;
        if (editingId === j.id) resetForm();
        await call('job_delete', j.id); refresh();
      };
    });
  }

  function renderCommands(tg) {
    const chip = $('cmdChip');
    if (!tg.configured) { chip.textContent = 'χωρίς Telegram'; chip.className = 'chip'; }
    else if (!tg.commands.enabled) { chip.textContent = 'κλειστές'; chip.className = 'chip'; }
    else if (tg.commands.error) { chip.textContent = 'πρόβλημα'; chip.className = 'chip bad'; }
    else if (tg.commands.active) { chip.textContent = 'ακούει'; chip.className = 'chip ok'; }
    else { chip.textContent = 'ξεκινά…'; chip.className = 'chip info'; }
    $('cmdNote').textContent = tg.commands.error || 'Ακούνε μόνο στο chat που έχεις ορίσει. Μηνύματα από άλλους αγνοούνται.';
    const tgChip = $('tgChip');
    tgChip.textContent = tg.configured ? 'ρυθμισμένο' : 'δεν έχει ρυθμιστεί';
    tgChip.className = 'chip' + (tg.configured ? ' ok' : ' warn');
  }

  function render(s) {
    state = s;
    const eng = s.engine, tg = s.telegram;
    $('headline').textContent = !tg.configured ? 'Χρειάζεται ρύθμιση Telegram' : eng.busy ? 'Στέλνει…' : 'Έτοιμο';
    $('headline').className = 'headline' + (tg.configured && !eng.busy ? ' ok' : '');
    setMark($('headMark'), !tg.configured ? 'warn' : eng.busy ? 'run' : 'ok', tg.configured && !eng.busy);
    const chip = $('runChip');
    chip.textContent = !tg.configured ? 'ΡΥΘΜΙΣΗ' : eng.busy ? 'ΣΤΕΛΝΕΙ' : 'ΑΔΡΑΝΕΣ';
    chip.className = 'chip ' + (!tg.configured ? 'warn' : eng.busy ? 'info' : 'ok');
    renderStrip(s);
    renderActivity(eng);
    renderHistory(eng);
    renderJobs({ ...s, jobs: s.jobs.map((j) => ({ ...j, pending: eng.pending_jobs.includes(j.id) })) });
    renderCommands(tg);
    paintSend();
  }
  async function refresh() {
    const s = await call('status');
    if (s && s.telegram && s.engine) render(s);
    else $('headline').textContent = 'Δεν διαβάζεται η κατάσταση';
  }
  async function refreshLog() {
    const box = $('logBox');
    const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 24;
    const lines = await call('log');
    box.textContent = Array.isArray(lines) && lines.length ? lines.join('\n') : 'Το log είναι ακόμα άδειο.';
    if (atEnd) box.scrollTop = box.scrollHeight;
  }
  $('btnLogs').addEventListener('click', () => call('open_logs'));

  // ---------- job form ----------
  const everySel = $('fEvery');
  everySel.addEventListener('change', () => { $('fCustom').hidden = everySel.value !== 'custom'; if (!$('fCustom').hidden) $('fCustom').focus(); });
  function intervalValue() {
    if (everySel.value === 'custom') return parseInt($('fCustom').value, 10) || null;
    return everySel.value ? parseInt(everySel.value, 10) : null;
  }
  let picked = [];  // several items chosen for new automatic backups: [{ path, name }]
  function showPicked() {
    const many = picked.length > 1, list = $('fPicked');
    list.textContent = ''; list.hidden = !many;
    $('fPath').readOnly = many; $('fName').disabled = many;
    $('fName').placeholder = many ? 'Κάθε ένα παίρνει το όνομά του' : 'π.χ. Project';
    if (!editingId) $('fSave').querySelector('.lbl').textContent = many ? `Προσθήκη (${picked.length})` : 'Προσθήκη';
    if (!many) return;
    $('fPath').value = `${picked.length} επιλεγμένα`; $('fName').value = '';
    picked.forEach((item, index) => {
      const li = h('li'), remove = h('button', 'btn small', '×');
      remove.title = 'Αφαίρεση'; remove.type = 'button';
      remove.addEventListener('click', () => {
        picked.splice(index, 1);
        if (picked.length === 1) { $('fPath').value = picked[0].path; $('fName').value = picked[0].name; }
        showPicked();
      });
      li.append(h('span', 'mono', item.path), remove);
      list.append(li);
    });
  }
  function resetForm() {
    editingId = '';
    picked = [];
    $('fName').value = ''; $('fPath').value = ''; everySel.value = '60'; $('fCustom').value = ''; $('fCustom').hidden = true; $('fChanged').checked = true; $('fIncr').checked = false;
    $('formTitle').textContent = 'Νέο backup';
    $('fSave').querySelector('.lbl').textContent = 'Προσθήκη';
    $('fCancel').hidden = true;
    setMsg('formMsg', '');
    showPicked();
  }
  function startEdit(j) {
    editingId = j.id;
    picked = []; showPicked();
    $('fName').value = j.name; $('fPath').value = j.path; $('fChanged').checked = Boolean(j.only_if_changed); $('fIncr').checked = Boolean(j.incremental);
    const known = Array.from(everySel.options).some((o) => o.value === String(j.interval_min || ''));
    everySel.value = known ? String(j.interval_min || '') : 'custom';
    $('fCustom').hidden = known; $('fCustom').value = known ? '' : j.interval_min;
    $('formTitle').textContent = 'Επεξεργασία';
    $('fSave').querySelector('.lbl').textContent = 'Αποθήκευση';
    $('fCancel').hidden = false;
    setMsg('formMsg', '');
    $('fName').focus();
  }
  $('fCancel').addEventListener('click', resetForm);
  async function pickInto(kind) {
    const r = await call(kind === 'folder' ? 'pick_folder' : 'pick_files');
    if (!r || !r.ok || !r.items || !r.items[0]) return;
    const items = r.items.map((x) => ({ path: x.path.replace(/(.)\/$/, '$1'), name: x.name }));
    if (editingId) {  // an existing backup has one path
      $('fPath').value = items[0].path;
      if (items.length > 1) setMsg('formMsg', 'Στην επεξεργασία κρατάω μόνο το πρώτο.', 'bad');
      return;
    }
    items.forEach((item) => { if (!picked.some((x) => x.path === item.path)) picked.push(item); });  // folders, then files too
    if (picked.length === 1) {
      $('fPath').value = picked[0].path;
      if (!$('fName').value.trim()) $('fName').value = picked[0].name;
    }
    showPicked();
  }
  $('fPath').addEventListener('input', () => { picked = []; });
  $('fPickFolder').addEventListener('click', () => pickInto('folder'));
  $('fPickFile').addEventListener('click', () => pickInto('file'));
  $('fSave').addEventListener('click', async () => {
    const payload = { name: $('fName').value, path: $('fPath').value, interval_min: intervalValue(), only_if_changed: $('fChanged').checked, incremental: $('fIncr').checked };
    const many = !editingId && picked.length > 1;
    const r = editingId ? await call('job_update', editingId, payload)
      : many ? await call('job_add_many', picked.map((x) => x.path), payload) : await call('job_add', payload);
    if (!r.ok) { setMsg('formMsg', r.error, 'bad'); return; }
    resetForm();
    setMsg('formMsg', many ? `Προστέθηκαν ${r.added}.${r.skipped.length ? ` Υπήρχαν ήδη: ${r.skipped.join(', ')}.` : ''}` : 'Αποθηκεύτηκε.', 'ok');
    setTimeout(() => setMsg('formMsg', ''), many ? 6000 : 2500);
    refresh();
  });

  // ---------- telegram settings ----------
  async function loadSettings() {
    const r = await call('settings');
    if (!r || !r.telegram) return;
    $('sChat').value = r.telegram.chat_id || '';
    $('sCommands').checked = Boolean(r.telegram.commands_enabled);
    if (r.upload_workers) $('sWorkers').value = String(r.upload_workers);
    $('sLimit').value = String(r.upload_limit_kbs || 0); $('sNight').checked = Boolean(r.night_unlimited);
    if (r.app) {
      $('aLogin').checked = Boolean(r.app.launch_at_login); $('aKeep').checked = Boolean(r.app.keep_running);
      window.__bdLinux = r.app.platform !== 'mac';
      if (r.version) $('aboutLine').textContent = `Backup Drop ${r.version} · MIT License`;
      if (r.app.platform !== 'mac') {   // same app, wording for Linux and Windows
        const win = r.app.platform === 'windows';
        $('aLoginTxt').textContent = win ? 'Εκκίνηση με τα Windows (χωρίς παράθυρο)' : 'Εκκίνηση με το σύστημα (χωρίς παράθυρο)';
        $('nodeMac').lastChild.textContent = 'Υπολογιστής';
        $('aHint').textContent = r.app.tray
          ? (win ? 'Στο background το app έχει εικονίδιο στην περιοχή ειδοποιήσεων (δίπλα στο ρολόι, ίσως κάτω από το βέλος ^). Από εκεί το ανοίγεις ξανά ή βγαίνεις τελείως με «Έξοδος». Τα αυτόματα backup και οι εντολές Telegram συνεχίζουν να δουλεύουν.'
                 : 'Στο background το app έχει εικονίδιο στο system tray (δίπλα στο ρολόι). Από εκεί το ανοίγεις ξανά ή βγαίνεις τελείως με «Έξοδος». Τα αυτόματα backup και οι εντολές Telegram συνεχίζουν να δουλεύουν.')
          : (win ? '⚠️ Δεν δημιουργήθηκε εικονίδιο στην περιοχή ειδοποιήσεων (λείπουν τα πακέτα pystray/Pillow), οπότε το κλείσιμο του παραθύρου θα κλείνει το app.'
                 : '⚠️ Δεν βρέθηκε εικονίδιο tray σε αυτό το σύστημα, οπότε το κλείσιμο του παραθύρου θα κλείνει το app. Δες το README (πακέτο gir1.2-ayatanaappindicator3-0.1).');
      }
    }
    $('sToken').placeholder = r.telegram.has_token ? `${r.telegram.token_hint} (αποθηκευμένο, άφησέ το κενό για να μείνει)` : '123456789:AAH…';
  }
  const saveSettings = () => call('settings_save', { token: $('sToken').value, chat_id: $('sChat').value, commands_enabled: $('sCommands').checked });
  async function saveApp(changed) {
    // login start needs keep-running: ticking login ticks keep; unticking keep unticks login
    if (changed === 'keep' && !$('aKeep').checked) $('aLogin').checked = false;
    if (changed === 'login' && $('aLogin').checked) $('aKeep').checked = true;
    const r = await call('app_settings_save', { launch_at_login: $('aLogin').checked, keep_running: $('aKeep').checked });
    if (!r.ok) { setMsg('appMsg', r.error, 'bad'); await loadSettings(); return; }
    setMsg('appMsg', r.app.launch_at_login ? (window.__bdLinux ? 'Θα ξεκινά μόνο του όταν μπαίνεις στο σύστημα.' : 'Θα ξεκινά μόνο του όταν ανοίγεις τον Mac.') : 'Αποθηκεύτηκε.', 'ok');
    setTimeout(() => setMsg('appMsg', ''), 3000);
  }
  $('sWorkers').addEventListener('change', async () => {
    const r = await call('upload_workers_save', Number($('sWorkers').value));
    setMsg('workersMsg', r.ok ? 'Αποθηκεύτηκε. Ισχύει από το επόμενο αρχείο.' : r.error, r.ok ? 'ok' : 'bad');
    setTimeout(() => setMsg('workersMsg', ''), 3000);
  });
  async function refreshDisk() {
    const r = await call('storage_usage');
    if (!r || !r.ok) return;
    for (const [id, key] of [['diskTotal', 'total'], ['diskTemp', 'temp'], ['diskLogs', 'logs'], ['diskRecords', 'records'], ['diskOther', 'other'], ['diskProgram', 'program']]) $(id).textContent = bytes(r[key]);
  }
  $('diskClean').addEventListener('click', async () => {
    const r = await call('storage_clean');
    setMsg('diskMsg', r.ok ? `Καθαρίστηκαν ${bytes(r.freed)}.` : r.error, r.ok ? 'ok' : 'bad');
    setTimeout(() => setMsg('diskMsg', ''), 5000);
    refreshDisk();
  });
  async function saveLimit() {
    const r = await call('upload_limit_save', Number($('sLimit').value), $('sNight').checked);
    setMsg('workersMsg', r.ok ? 'Αποθηκεύτηκε. Το όριο ισχύει αμέσως.' : r.error, r.ok ? 'ok' : 'bad');
    setTimeout(() => setMsg('workersMsg', ''), 3000);
  }
  $('sLimit').addEventListener('change', saveLimit);
  $('sNight').addEventListener('change', saveLimit);
  $('aLogin').addEventListener('change', () => saveApp('login'));
  $('aKeep').addEventListener('change', () => saveApp('keep'));
  $('sSave').addEventListener('click', async () => {
    setMsg('setMsg', 'Αποθήκευση…');
    const saved = await saveSettings();
    if (!saved.ok) { setMsg('setMsg', saved.error, 'bad'); return; }
    $('sToken').value = '';
    await loadSettings();
    setMsg('setMsg', 'Αποθηκεύτηκε. Δοκιμάζω τη σύνδεση…');
    const t = await call('telegram_test');
    setMsg('setMsg', t.ok ? `Συνδέθηκε με το bot @${t.bot}. Έστειλα μήνυμα επιβεβαίωσης στο Telegram.` : t.error, t.ok ? 'ok' : 'bad');
    refresh();
  });
  $('sFind').addEventListener('click', async () => {
    setMsg('setMsg', 'Ψάχνω…');
    if ($('sToken').value.trim()) {
      const saved = await saveSettings();
      if (!saved.ok) { setMsg('setMsg', saved.error, 'bad'); return; }
      $('sToken').value = '';
      await loadSettings();
    }
    const r = await call('telegram_find_chat');
    const box = $('chatChoices');
    box.textContent = '';
    if (!r.ok) { setMsg('setMsg', r.error, 'bad'); return; }
    if (!r.chats.length) { setMsg('setMsg', 'Δεν βρήκα μηνύματα. Γράψε «hi» στο bot στο Telegram και ξαναπάτα.', 'bad'); return; }
    r.chats.forEach((c) => {
      const b = h('button', 'gm-chip', `${c.name} · ${c.id}`);
      b.type = 'button';
      b.addEventListener('click', () => { $('sChat').value = String(c.id); setMsg('setMsg', 'Πάτα «Αποθήκευση και δοκιμή».', 'ok'); });
      box.append(b);
    });
    if (r.chats.length === 1) { $('sChat').value = String(r.chats[0].id); setMsg('setMsg', `Βρέθηκε: ${r.chats[0].name}. Πάτα «Αποθήκευση και δοκιμή».`, 'ok'); }
    else setMsg('setMsg', 'Βρέθηκαν περισσότερα chat: διάλεξε ένα.', '');
  });

  // ---- hidden window: nothing may keep polling, animating or painting while the app only lives in the menu bar / tray ----
  let sleeping = false;
  let forced = false;   // Python said "sleep": only Python, a real input event or the page becoming visible again may undo it
  function setSleeping(on, byPython) {
    on = Boolean(on);
    forced = on && Boolean(byPython);
    if (on === sleeping) return;
    sleeping = on;
    document.documentElement.classList.toggle('bd-sleep', on);   // CSS: body hidden, background effects and animations off
    if (!on) { refresh(); if ($('log').classList.contains('active')) refreshLog(); }
  }
  window.__bdSleep = (on) => setSleeping(on, true);   // Python calls this when the window is hidden or shown
  document.addEventListener('visibilitychange', () => setSleeping(document.visibilityState !== 'visible', false));

  function begin() {
    resetForm();
    renderStaged();
    setSleeping(document.visibilityState !== 'visible', false);
    if (!sleeping) refresh();
    loadSettings();
    setInterval(() => {
      if (sleeping && !forced && document.visibilityState === 'visible') setSleeping(false);   // never stay blank in a window you can see
      if (!sleeping) refresh();
    }, 1000);
    setInterval(() => { if (!sleeping && $('log').classList.contains('active')) refreshLog(); }, 2000);
    setInterval(() => { if (!sleeping && $('settings').classList.contains('active')) refreshDisk(); }, 2000);
    ['pointerdown', 'focus'].forEach((name) => window.addEventListener(name, () => { if (sleeping) setSleeping(false, false); }, true));
  }
  if (api()) begin(); else window.addEventListener('pywebviewready', begin);
})();
