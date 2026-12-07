/* Python Tools dashboard (runs inside the VS Code webview). No external dependencies. */
(function () {
  'use strict';
  var vscode = acquireVsCodeApi();
  var boot = JSON.parse(document.getElementById('boot').textContent);
  var S = {
    section: boot.section || 'dashboard', query: '', sections: boot.sections, tools: boot.tools, fav: new Set(boot.favorites),
    history: boot.history || [], overview: boot.overview, scores: boot.scores || [], ai: boot.ai, theme: boot.theme || 'dark',
    results: {}, running: new Set(boot.running || []), busy: false, hasWorkspace: boot.hasWorkspace
  };
  (boot.results || []).forEach(function (r) { S.results[r.id] = r; });

  /* ---------- icons: one hand-drawn glyph per section (24x24, stroke) ---------- */
  var P = {
    dashboard: 'M3 3h8v8H3z M13 3h8v5h-8z M13 10h8v11h-8z M3 13h8v8H3z',
    intelligence: 'M8 7l-5 5 5 5 M16 7l5 5-5 5 M13.5 5l-3 14',
    debugging: 'M9 7a3 3 0 0 1 6 0 M7 10h10v5a5 5 0 0 1-10 0z M12 10v10 M3 12h4 M17 12h4 M4 19l3-2 M20 19l-3-2 M5 6l3 2 M19 6l-3 2',
    environments: 'M12 2l9 5v10l-9 5-9-5V7z M3 7l9 5 9-5 M12 12v10',
    packages: 'M16.5 9.4L7.5 4.2 M21 8v8l-9 5-9-5V8l9-5z M3.3 7L12 12l8.7-5 M12 22V12',
    quality: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M8 12l3 3 5-6',
    security: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z M9 12l2 2 4-4',
    performance: 'M4 18a8.5 8.5 0 1 1 16 0 M12 18l4-6 M12 6v2 M5.6 9.6l1.4 1.4 M18.4 9.6L17 11',
    testing: 'M9 3h6 M10 3v6l-5 9a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-9V3 M8 15h8',
    web: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M3 12h18 M12 3c3 3 3 15 0 18 M12 3c-3 3-3 15 0 18',
    data: 'M3 21h18 M6 21V11 M11 21V4 M16 21v-7',
    'ai-ml': 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z',
    automation: 'M13 2L4 14h7l-1 8 9-12h-7z',
    database: 'M12 3c4.4 0 8 1.3 8 3s-3.6 3-8 3-8-1.3-8-3 3.6-3 8-3z M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6 M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6',
    docs: 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z M14 3v5h5 M9 13h6 M9 17h6',
    generator: 'M4 4h16v16H4z M12 8v8 M8 12h8',
    git: 'M6 3v12 M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M18 9a9 9 0 0 1-9 9',
    playground: 'M4 4h16v16H4z M10 9l5 3-5 3z',
    assistant: 'M21 12a8 8 0 0 1-11.5 7.2L4 20l1-4.5A8 8 0 1 1 21 12z M9 11h.01 M12 11h.01 M15 11h.01',
    settings: 'M4 6h10 M18 6h2 M4 12h4 M12 12h8 M4 18h12 M14 4v4 M8 10v4 M16 16v4',
    star: 'M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z',
    history: 'M3 12a9 9 0 1 0 3-6.7 M3 4v5h5 M12 7v5l3 2',
    search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z M20 20l-4-4',
    play: 'M7 4l12 8-12 8z',
    refresh: 'M20 11a8 8 0 1 0-2 6 M20 4v7h-7',
    download: 'M12 4v11 M7 11l5 5 5-5 M4 20h16',
    close: 'M6 6l12 12 M18 6L6 18',
    copy: 'M9 9h11v11H9z M5 15H4V4h11v1'
  };
  function icon(name) {
    var s = document.createElement('span'); s.className = 'ico'; s.setAttribute('aria-hidden', 'true');
    s.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="' + (P[name] || P.dashboard) + '"/></svg>';
    return s;
  }
  var LOGO = '<svg viewBox="0 0 256 256" aria-hidden="true"><defs><linearGradient id="lb" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#5aa9ff"/><stop offset="1" stop-color="#2f6db5"/></linearGradient><linearGradient id="ly" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ffe873"/><stop offset="1" stop-color="#f5b800"/></linearGradient></defs><path fill="url(#lb)" d="M124 30C82 30 84 48 84 48L84 68L126 68L126 76L68 76C68 76 40 73 40 118C40 163 64 161 64 161L78 161L78 140C78 140 77 116 102 116L144 116C144 116 168 117 168 94L168 54C168 54 172 30 124 30Z"/><circle cx="105" cy="49" r="7" fill="#0f0d1a" fill-opacity=".85"/><g transform="rotate(180 128 128)"><path fill="url(#ly)" d="M124 30C82 30 84 48 84 48L84 68L126 68L126 76L68 76C68 76 40 73 40 118C40 163 64 161 64 161L78 161L78 140C78 140 77 116 102 116L144 116C144 116 168 117 168 94L168 54C168 54 172 30 124 30Z"/><circle cx="105" cy="49" r="7" fill="#0f0d1a" fill-opacity=".85"/></g></svg>';

  /* ---------- tiny DOM helper ---------- */
  function h(tag, props) {
    var el = document.createElement(tag);
    if (props) {
      Object.keys(props).forEach(function (k) {
        var v = props[k];
        if (v === undefined || v === null || v === false) return;
        if (k === 'class') el.className = v;
        else if (k.slice(0, 2) === 'on') el.addEventListener(k.slice(2), v);
        else if (k === 'text') el.textContent = v;
        else el.setAttribute(k, v === true ? '' : v);
      });
    }
    for (var i = 2; i < arguments.length; i++) append(el, arguments[i]);
    return el;
  }
  function append(el, c) {
    if (c === null || c === undefined || c === false) return;
    if (Array.isArray(c)) { c.forEach(function (x) { append(el, x); }); return; }
    el.appendChild(typeof c === 'string' || typeof c === 'number' ? document.createTextNode(String(c)) : c);
  }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); }
  function send(m) { vscode.postMessage(m); }
  function sectionOf(id) { return S.sections.filter(function (s) { return s.id === id; })[0]; }
  function toolsOf(id) { return S.tools.filter(function (t) { return t.section === id; }); }
  function ago(ts) {
    var s = Math.max(1, Math.round((Date.now() - ts) / 1000));
    if (s < 60) return s + 's ago'; if (s < 3600) return Math.round(s / 60) + 'm ago';
    if (s < 86400) return Math.round(s / 3600) + 'h ago'; return Math.round(s / 86400) + 'd ago';
  }
  function tone(v) {
    var s = String(v).toLowerCase();
    if (/^(critical|high|error|fail|failed|bad|copyleft)$/.test(s)) return 'bad';
    if (/^(medium|warn|warning|review|needs attention)$/.test(s)) return 'warn';
    if (/^(ok|pass|success|up to date)$/.test(s)) return 'ok';
    if (/^(low|info|note)$/.test(s)) return 'info';
    return '';
  }

  /* ---------- theme ---------- */
  function applyTheme() {
    var t = S.theme === 'auto' ? (document.body.classList.contains('vscode-light') ? 'light' : 'dark') : S.theme;
    document.documentElement.setAttribute('data-theme', t);
  }
  new MutationObserver(function () { if (S.theme === 'auto') applyTheme(); }).observe(document.body, { attributes: true, attributeFilter: ['class'] });

  /* ---------- shell ---------- */
  var app = document.getElementById('app');
  var sidebar = h('nav', { class: 'sidebar', 'aria-label': 'Sections' });
  var content = h('main', { class: 'content', id: 'content' });
  var searchInput = h('input', { type: 'search', placeholder: 'Search all tools', 'aria-label': 'Search all tools', oninput: function (e) { S.query = e.target.value.trim(); renderContent(); } });
  var topbar = h('header', { class: 'topbar' },
    h('label', { class: 'search' }, icon('search'), searchInput, h('kbd', { text: 'Ctrl K' })),
    h('span', { class: 'pill' + (S.ai && S.ai.provider !== 'none' ? ' ai' : ''), id: 'aipill' }));
  app.appendChild(h('div', { class: 'shell' }, sidebar, h('div', { class: 'main' }, topbar, content)));
  document.addEventListener('keydown', function (e) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); searchInput.focus(); searchInput.select(); }
    if (e.key === 'Escape' && document.activeElement === searchInput) { searchInput.value = ''; S.query = ''; renderContent(); }
  });

  function go(section) { S.section = section; S.query = ''; searchInput.value = ''; renderSidebar(); renderContent(); content.scrollTop = 0; }

  function renderSidebar() {
    clear(sidebar);
    sidebar.appendChild(h('div', { class: 'brand' }, (function () { var d = h('span'); d.innerHTML = LOGO; return d; })(), h('div', null, h('b', { text: 'Python Tools' }), h('small', { text: 'Your complete Python workspace' }))));
    var nav = h('div', { class: 'nav' });
    function item(id, label, ic, tag) {
      return h('button', { 'aria-current': S.section === id && !S.query ? 'page' : null, title: label, onclick: function () { go(id); } }, icon(ic), h('span', { class: 'lbl', text: label }), tag ? h('span', { class: 'tag', text: tag }) : null);
    }
    S.sections.forEach(function (s) {
      if (s.id === 'settings') return;
      nav.appendChild(item(s.id, s.title, s.id, s.status === 'planned' ? 'soon' : ''));
    });
    nav.appendChild(h('div', { class: 'sep' }));
    nav.appendChild(item('favorites', 'Favorites', 'star', S.fav.size ? String(S.fav.size) : ''));
    nav.appendChild(item('history', 'History', 'history', ''));
    nav.appendChild(item('settings', 'Settings', 'settings', ''));
    sidebar.appendChild(nav);
    var pill = document.getElementById('aipill');
    if (pill) {
      var a = S.ai || {};
      pill.textContent = a.provider && a.provider !== 'none' ? 'AI: ' + a.label + (a.needsKey && !a.hasKey ? ' (no key)' : '') : 'AI off';
      pill.className = 'pill' + (a.provider && a.provider !== 'none' ? ' ai' : '');
    }
  }

  /* ---------- tool cards ---------- */
  function aiBlocked() { return !S.ai || S.ai.provider === 'none' || (S.ai.needsKey && !S.ai.hasKey); }
  function toolCard(t) {
    var running = S.running.has(t.id);
    var fav = S.fav.has(t.id);
    var runBtn = h('button', { class: 'btn small primary', disabled: running || null, 'aria-label': 'Run ' + t.title, onclick: function () { send({ type: 'run', id: t.id }); } },
      running ? h('span', { class: 'spin' }) : icon('play'), running ? 'Running' : 'Run');
    var badges = [];
    if (t.ai) badges.push(h('span', { class: 'pill ai', text: aiBlocked() ? 'Needs API key or local model' : 'AI' }));
    return h('article', { class: 'card tool' },
      h('div', { class: 'head' }, h('div', { class: 'badge-ico' }, icon(t.section)), h('div', null, h('h3', { text: t.title }), h('p', { text: t.description }))),
      h('div', { class: 'actions' }, runBtn, badges,
        h('button', { class: 'star' + (fav ? ' on' : ''), style: 'margin-left:auto', title: fav ? 'Remove from favorites' : 'Add to favorites', 'aria-pressed': String(fav), 'aria-label': 'Favorite ' + t.title, onclick: function () { send({ type: 'fav', id: t.id }); } }, icon('star'))));
  }
  function toolGrid(list) { return h('div', { class: 'grid' }, list.map(toolCard)); }

  /* ---------- result rendering ---------- */
  function pillCell(v) { var t = tone(v); return t ? h('span', { class: 'pill ' + t, text: String(v) }) : String(v); }
  var PILL_COLS = /^(severity|level|status|flag|grade)$/i;
  function renderTable(b) {
    var wrap = h('div');
    var limit = 300, sortCol = -1, sortDir = 1, filter = '';
    var tbody = h('tbody');
    var data = b.rows.map(function (r, i) { return { r: r, link: b.links ? b.links[i] : null }; });
    function draw() {
      clear(tbody);
      var rows = data.filter(function (d) { return !filter || d.r.join(' ').toLowerCase().indexOf(filter) >= 0; });
      if (sortCol >= 0) rows = rows.slice().sort(function (a, c) {
        var x = a.r[sortCol], y = c.r[sortCol];
        var nx = typeof x === 'number', ny = typeof y === 'number';
        return (nx && ny ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true })) * sortDir;
      });
      rows.slice(0, limit).forEach(function (d) {
        var tr = h('tr', { class: d.link ? 'link' : null, tabindex: d.link ? '0' : null, title: d.link ? 'Open ' + d.link.file + (d.link.line ? ':' + d.link.line : '') : null });
        if (d.link) {
          var open = function () { send({ type: 'open', file: d.link.file, line: d.link.line }); };
          tr.addEventListener('click', open); tr.addEventListener('keydown', function (e) { if (e.key === 'Enter') open(); });
        }
        d.r.forEach(function (c, i) {
          var isPill = PILL_COLS.test(b.columns[i] || '');
          tr.appendChild(h('td', { class: typeof c === 'number' ? 'num' : null }, c === null ? '' : isPill ? pillCell(c) : String(c)));
        });
        tbody.appendChild(tr);
      });
      more.style.display = rows.length > limit ? '' : 'none';
      more.textContent = 'Show more (' + (rows.length - limit) + ' hidden)';
    }
    var more = h('button', { class: 'btn small', style: 'margin-top:8px', onclick: function () { limit += 300; draw(); } });
    var thead = h('thead', null, h('tr', null, b.columns.map(function (c, i) {
      return h('th', { scope: 'col', tabindex: '0', title: 'Sort', onclick: function () { sortDir = sortCol === i ? -sortDir : 1; sortCol = i; draw(); } }, c);
    })));
    if (b.rows.length > 8) wrap.appendChild(h('input', { class: 'tfilter', type: 'search', placeholder: 'Filter ' + b.rows.length + ' rows', 'aria-label': 'Filter table', oninput: function (e) { filter = e.target.value.toLowerCase(); limit = 300; draw(); } }));
    wrap.appendChild(h('div', { class: 'tw' }, h('table', null, thead, tbody)));
    wrap.appendChild(more);
    draw();
    return wrap;
  }
  function renderBars(b) {
    var max = Math.max.apply(null, b.items.map(function (i) { return i.value; }).concat([1e-9]));
    return h('div', { class: 'bars', role: 'img', 'aria-label': b.title || 'Bar chart' }, b.title ? h('div', { class: 'bars-title', text: b.title }) : null,
      b.items.map(function (i) {
        var bar = h('div', { class: 'bar' }); bar.style.width = Math.max(1, (i.value / max) * 100) + '%';
        return h('div', { class: 'bar-row' }, h('span', { class: 'bar-label', title: i.label, text: i.label }), h('div', { class: 'bar-track' }, bar), h('span', { class: 'bar-val', text: String(i.value) + (b.unit || '') }));
      }));
  }
  function renderBlock(b) {
    switch (b.t) {
      case 'stats': return h('div', { class: 'stats' }, b.items.map(function (i) { return h('div', { class: 'card stat ' + (i.tone || '') }, h('b', { text: String(i.value) }), h('span', { text: i.label })); }));
      case 'table': return renderTable(b);
      case 'kv': return h('dl', { class: 'kv' }, b.items.map(function (p) { return [h('dt', { text: p[0] }), h('dd', { text: p[1] })]; }));
      case 'bars': return renderBars(b);
      case 'text': return h('div', null, h('pre', { class: 'text', text: b.text }), h('button', { class: 'btn small', style: 'margin-top:6px', onclick: function () { send({ type: 'copy', text: b.text }); } }, icon('copy'), 'Copy'));
      case 'notice': return h('div', { class: 'notice ' + (b.tone || 'info'), role: 'status', text: b.text });
    }
    return null;
  }
  function resultCard(r) {
    var tool = S.tools.filter(function (t) { return t.id === r.id; })[0];
    var card = h('section', { class: 'card result', 'aria-label': 'Result: ' + r.title });
    card.appendChild(h('div', { class: 'rh' },
      h('div', null, h('h2', { text: r.title }), h('div', { class: 'sub', text: (r.error ? 'Failed' : r.summary || 'Done') + ' - ' + ago(r.ts) + ' - ' + (r.ms / 1000).toFixed(1) + 's' })),
      h('div', { class: 'row' },
        tool ? h('button', { class: 'btn small', onclick: function () { send({ type: 'run', id: r.id }); } }, icon('refresh'), 'Run again') : null,
        r.error ? null : h('button', { class: 'btn small', onclick: function () { send({ type: 'export', id: r.id, format: 'md' }); } }, icon('download'), 'Markdown'),
        r.error ? null : h('button', { class: 'btn small', onclick: function () { send({ type: 'export', id: r.id, format: 'json' }); } }, icon('download'), 'JSON'),
        h('button', { class: 'btn small', 'aria-label': 'Dismiss result', onclick: function () { delete S.results[r.id]; renderContent(); } }, icon('close')))));
    if (r.error) card.appendChild(h('div', { class: 'notice bad', role: 'alert', text: r.error }));
    (r.blocks || []).forEach(function (b) { var el = renderBlock(b); if (el) card.appendChild(h('div', { class: 'blk' }, el)); });
    return card;
  }
  function resultsFor(ids) {
    return ids.map(function (id) { return S.results[id]; }).filter(Boolean).sort(function (a, b) { return b.ts - a.ts; }).map(resultCard);
  }

  /* ---------- dashboard ---------- */
  function ring(label, value, color, big) {
    var R = 40, C = 2 * Math.PI * R;
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 100 100'); svg.setAttribute('aria-hidden', 'true');
    var t = document.createElementNS('http://www.w3.org/2000/svg', 'circle'); t.setAttribute('class', 'track'); t.setAttribute('cx', 50); t.setAttribute('cy', 50); t.setAttribute('r', R);
    var v = document.createElementNS('http://www.w3.org/2000/svg', 'circle'); v.setAttribute('class', 'val'); v.setAttribute('cx', 50); v.setAttribute('cy', 50); v.setAttribute('r', R);
    v.setAttribute('stroke-dasharray', C); v.setAttribute('stroke-dashoffset', C);
    svg.appendChild(t); svg.appendChild(v);
    requestAnimationFrame(function () { requestAnimationFrame(function () { v.setAttribute('stroke-dashoffset', C * (1 - value / 100)); }); });
    var col = value >= 80 ? 'var(--ok)' : value >= 60 ? 'var(--warn)' : 'var(--bad)';
    var el = h('div', { class: 'card ring' + (big ? ' big' : ''), style: '--c:' + (color || col), role: 'img', 'aria-label': label + ' ' + value + ' out of 100' },
      svg, h('div', null, h('div', { class: 'num', text: String(value) }), h('small', { text: label })));
    return el;
  }
  function chart() {
    var pts = S.scores;
    var W = 640, Hh = 170, pad = 26;
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg'); svg.setAttribute('viewBox', '0 0 ' + W + ' ' + Hh); svg.setAttribute('class', 'chart'); svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', 'Score trend over ' + pts.length + ' analyses');
    [0, 50, 100].forEach(function (g) {
      var y = Hh - pad - (g / 100) * (Hh - pad * 1.6);
      var l = document.createElementNS(ns, 'line'); l.setAttribute('x1', pad); l.setAttribute('x2', W - 8); l.setAttribute('y1', y); l.setAttribute('y2', y); l.setAttribute('stroke', 'var(--border)'); svg.appendChild(l);
      var t = document.createElementNS(ns, 'text'); t.setAttribute('x', 2); t.setAttribute('y', y + 3); t.textContent = g; svg.appendChild(t);
    });
    var series = [['health', 'var(--violet)'], ['quality', 'var(--blue)'], ['security', 'var(--ok)'], ['performance', 'var(--yellow)']];
    series.forEach(function (s) {
      var d = pts.map(function (p, i) {
        var x = pts.length === 1 ? W / 2 : pad + (i / (pts.length - 1)) * (W - pad - 12);
        var y = Hh - pad - (p[s[0]] / 100) * (Hh - pad * 1.6);
        return [x, y];
      });
      if (d.length > 1) {
        var path = document.createElementNS(ns, 'path'); path.setAttribute('d', 'M' + d.map(function (q) { return q[0].toFixed(1) + ' ' + q[1].toFixed(1); }).join(' L'));
        path.setAttribute('fill', 'none'); path.setAttribute('stroke', s[1]); path.setAttribute('stroke-width', 2.2); path.setAttribute('stroke-linejoin', 'round'); svg.appendChild(path);
      }
      var last = d[d.length - 1];
      if (last) { var c = document.createElementNS(ns, 'circle'); c.setAttribute('cx', last[0]); c.setAttribute('cy', last[1]); c.setAttribute('r', 3.5); c.setAttribute('fill', s[1]); svg.appendChild(c); }
    });
    return h('div', null, svg, h('div', { class: 'legend' }, series.map(function (s) { var i = h('i'); i.style.background = s[1]; return h('span', null, i, s[0]); })));
  }
  function countUp(el, to) {
    if (!isFinite(to) || window.matchMedia('(prefers-reduced-motion: reduce)').matches) { el.textContent = String(to); return; }
    var t0 = performance.now();
    (function step(t) { var p = Math.min(1, (t - t0) / 700); el.textContent = Math.round(to * (1 - Math.pow(1 - p, 3))).toLocaleString(); if (p < 1) requestAnimationFrame(step); })(t0);
  }
  function statCard(label, value) {
    var b = h('b', { text: '-' });
    if (typeof value === 'number') countUp(b, value); else b.textContent = value === null || value === undefined ? '-' : String(value);
    return h('div', { class: 'card stat' }, b, h('span', { text: label }));
  }
  function renderDashboard() {
    var o = S.overview, page = h('div', { class: 'page' });
    var logo = h('div', { class: 'logo' }); logo.innerHTML = LOGO;
    page.appendChild(h('div', { class: 'hero' }, logo,
      h('div', null, h('h1', { text: o ? o.workspace : 'Python Tools' }),
        h('div', { class: 'sub', style: 'color:var(--muted)', text: 'Project overview, health and quick actions' }),
        h('div', { class: 'meta' },
          h('span', { class: 'pill info', text: 'Python ' + (o ? o.pythonVersion : '-') }),
          h('span', { class: 'pill', title: o ? o.interpreter : '', text: 'Env: ' + (o ? o.envLabel : '-') }),
          h('span', { class: 'pill', text: (o && o.packages !== null ? o.packages : '-') + ' packages' }))),
      h('div', { class: 'row' },
        h('button', { class: 'btn primary', disabled: S.busy || null, onclick: function () { send({ type: 'refresh' }); } }, S.busy ? h('span', { class: 'spin' }) : icon('refresh'), S.busy ? 'Analyzing' : 'Analyze project'),
        h('button', { class: 'btn', onclick: function () { searchInput.focus(); } }, icon('search'), 'Search tools'))));
    if (!o || S.busy && !o.metrics) { page.appendChild(h('div', { class: 'rings' }, [1, 2, 3, 4].map(function () { return h('div', { class: 'skeleton' }); }))); }
    else if (o.error) {
      page.appendChild(h('div', { class: 'notice bad', role: 'alert', text: o.error }));
      page.appendChild(h('p', null, h('button', { class: 'btn', onclick: function () { send({ type: 'command', command: 'pythonTools.selectInterpreter' }); } }, 'Select interpreter')));
    } else if (!o.metrics) {
      page.appendChild(h('div', { class: 'notice info', text: S.hasWorkspace ? 'Run "Analyze project" to calculate scores.' : 'Open a folder that contains Python code to see project scores.' }));
    } else {
      var m = o.metrics, sc = m.scores;
      page.appendChild(h('div', { class: 'rings' }, ring('Project health', sc.health, null, true), ring('Code quality', sc.quality), ring('Security', sc.security), ring('Performance (estimate)', sc.performance)));
      page.appendChild(h('div', { class: 'stats' }, statCard('Python files', m.files), statCard('Lines of code', m.lines), statCard('Functions', m.functions), statCard('Classes', m.classes),
        statCard('Security findings', m.security.critical + m.security.high + m.security.medium + m.security.low)));
      page.appendChild(h('div', { class: 'two' },
        h('section', { class: 'card' }, h('h2', { text: 'Score trend' }), S.scores.length ? chart() : h('div', { class: 'empty', text: 'Scores are recorded each time you analyze the project.' })),
        h('section', { class: 'card' }, h('h2', { text: 'Project warnings' }),
          m.warnings.length ? h('ul', { class: 'list' }, m.warnings.map(function (w) { return h('li', null, h('span', { class: 'dot bad' }), w); })) : h('div', { class: 'empty', text: 'No warnings. Nice.' }))));
      page.appendChild(h('section', { class: 'card', style: 'margin-bottom:14px' }, h('h2', { text: 'Recommendations' }), h('ul', { class: 'list' }, m.recommendations.map(function (r) { return h('li', null, h('span', { class: 'dot' }), r); }))));
    }
    var quick = ['intel.health', 'sec.audit', 'intel.unusedImports', 'pkg.outdated', 'env.create', 'sec.vulns'];
    page.appendChild(h('section', { class: 'card', style: 'margin-bottom:14px' }, h('h2', { text: 'Quick actions' }), h('div', { class: 'row' }, quick.map(function (id) {
      var t = S.tools.filter(function (x) { return x.id === id; })[0]; if (!t) return null;
      return h('button', { class: 'btn', disabled: S.running.has(id) || null, onclick: function () { send({ type: 'run', id: id }); } }, icon(t.section), t.title);
    }))));
    page.appendChild(h('section', { class: 'card' }, h('h2', { text: 'Recent activity' }), historyList(8)));
    var res = resultsFor(['intel.health']);
    return [page, res.length ? h('div', { class: 'page', style: 'margin-top:14px' }, res) : null];
  }
  function historyList(n) {
    var list = S.history.slice(0, n);
    if (!list.length) return h('div', { class: 'empty', text: 'Nothing yet. Run a tool and it will show up here.' });
    return h('ul', { class: 'list' }, list.map(function (e) {
      return h('li', { class: 'hist' }, h('time', { text: ago(e.ts) }), h('span', { class: 'dot ' + (e.ok ? 'ok' : 'bad') }), h('span', null, h('b', { text: e.title }), e.summary ? ' - ' + e.summary : ''));
    }));
  }

  /* ---------- section pages ---------- */
  function header(title, desc, extra) { return h('div', { style: 'margin-bottom:18px' }, h('h1', { text: title }), h('p', { class: 'lead', text: desc }), extra); }
  function renderSection(s) {
    var tools = toolsOf(s.id), page = h('div', { class: 'page' });
    page.appendChild(header(s.title, s.description));
    if (s.status === 'planned') {
      page.appendChild(h('div', { class: 'notice info', text: 'This section is planned for the next release phase. It is not available yet, so nothing here is clickable.' }));
      page.appendChild(h('section', { class: 'card', style: 'margin-top:14px' }, h('h2', { text: 'Planned tools' }), h('div', { class: 'row' }, (s.planned || []).map(function (p) { return h('span', { class: 'pill', text: p }); }))));
      return page;
    }
    if (s.id === 'assistant') {
      page.appendChild(aiPanel());
    }
    page.appendChild(toolGrid(tools));
    var res = resultsFor(tools.map(function (t) { return t.id; }));
    if (res.length) page.appendChild(h('div', { style: 'margin-top:18px' }, res));
    return page;
  }
  function aiPanel() {
    var a = S.ai || { provider: 'none', label: 'Off', keys: {} };
    var names = { openai: 'OpenAI', anthropic: 'Claude', gemini: 'Gemini', ollama: 'Ollama (local)' };
    return h('section', { class: 'card', style: 'margin-bottom:16px' }, h('h2', { text: 'AI provider (optional)' }),
      h('p', { class: 'lead', style: 'margin-bottom:10px', text: 'Core tools never need AI. Bring your own key; keys live in VS Code SecretStorage. Nothing is sent without your approval.' }),
      h('div', { class: 'row' }, h('span', { class: 'pill ' + (a.provider === 'none' ? '' : 'ai'), text: 'Selected: ' + a.label }),
        Object.keys(names).map(function (k) { return h('span', { class: 'pill ' + (a.keys && a.keys[k] ? 'ok' : ''), text: names[k] + (k === 'ollama' ? '' : a.keys && a.keys[k] ? ': key saved' : ': no key') }); }),
        h('button', { class: 'btn small', onclick: function () { send({ type: 'command', command: 'pythonTools.ai.selectProvider' }); } }, 'Choose provider'),
        h('button', { class: 'btn small', onclick: function () { send({ type: 'command', command: 'pythonTools.ai.manageKeys' }); } }, 'Manage keys')));
  }
  function renderSettings() {
    var page = h('div', { class: 'page' });
    page.appendChild(header('Settings', 'Interpreter, appearance and AI provider.'));
    var seg = h('div', { class: 'seg', role: 'group', 'aria-label': 'Theme' }, ['auto', 'dark', 'light'].map(function (t) {
      return h('button', { 'aria-pressed': String(S.theme === t), onclick: function () { S.theme = t; applyTheme(); send({ type: 'setTheme', theme: t }); renderContent(); } }, t === 'auto' ? 'Follow VS Code' : t[0].toUpperCase() + t.slice(1));
    }));
    page.appendChild(h('section', { class: 'card', style: 'margin-bottom:16px' }, h('h2', { text: 'Appearance' }), seg));
    page.appendChild(aiPanel());
    page.appendChild(toolGrid(toolsOf('settings')));
    return page;
  }
  function renderSearch() {
    var q = S.query.toLowerCase();
    var list = S.tools.filter(function (t) { return (t.title + ' ' + t.description + ' ' + t.section).toLowerCase().indexOf(q) >= 0; });
    var page = h('div', { class: 'page' }, header('Search', list.length + ' tool(s) match "' + S.query + '"'));
    page.appendChild(list.length ? toolGrid(list) : h('div', { class: 'empty', text: 'No tool matches. Planned tools are listed inside their sections.' }));
    return page;
  }

  function renderContent() {
    clear(content);
    var view;
    if (S.query) view = renderSearch();
    else if (S.section === 'dashboard') view = renderDashboard();
    else if (S.section === 'favorites') {
      var fav = S.tools.filter(function (t) { return S.fav.has(t.id); });
      view = h('div', { class: 'page' }, header('Favorites', 'Your pinned tools.'), fav.length ? toolGrid(fav) : h('div', { class: 'empty', text: 'Tap the star on any tool to pin it here.' }),
        h('div', { style: 'margin-top:18px' }, resultsFor(fav.map(function (t) { return t.id; }))));
    } else if (S.section === 'history') {
      view = h('div', { class: 'page' }, header('History', 'The last operations you ran.'),
        h('section', { class: 'card' }, historyList(100), S.history.length ? h('p', null, h('button', { class: 'btn small', onclick: function () { send({ type: 'clearHistory' }); } }, 'Clear history')) : null));
    } else if (S.section === 'settings') view = renderSettings();
    else { var s = sectionOf(S.section); view = s ? renderSection(s) : renderDashboard(); }
    append(content, view);
  }

  /* ---------- messages from the extension ---------- */
  window.addEventListener('message', function (ev) {
    var m = ev.data || {};
    switch (m.type) {
      case 'running': if (m.running) S.running.add(m.id); else S.running.delete(m.id); renderContent(); break;
      case 'result': S.results[m.payload.id] = m.payload; S.running.delete(m.payload.id); renderContent(); break;
      case 'history': S.history = m.history; renderContent(); break;
      case 'favorites': S.fav = new Set(m.favorites); renderSidebar(); renderContent(); break;
      case 'overview': S.overview = m.overview; if (m.scores) S.scores = m.scores; renderContent(); break;
      case 'overviewBusy': S.busy = m.busy; renderContent(); break;
      case 'ai': S.ai = m.ai; renderSidebar(); renderContent(); break;
      case 'theme': S.theme = m.theme; applyTheme(); renderContent(); break;
      case 'navigate': go(m.section); break;
    }
  });

  applyTheme(); renderSidebar(); renderContent();
  send({ type: 'ready' });
})();
