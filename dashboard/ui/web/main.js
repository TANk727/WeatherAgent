/* ---------- shell: header, routing, theme, refresh ---------- */
const PAGES = { forecast: [forecast, mountForecast, 'Forecast'], agents: [agents, mountAgents, 'Agents'], models: [models, mountModels, 'Models'], climate: [climate, mountClimate, 'Climate'] };
const mounts = new WeakMap(); /* one per component element */

const LOGO = `<svg width="38" height="32" viewBox="0 0 38 32" aria-hidden="true"><path d="M9 18a10 10 0 0 1 20 0z" fill="var(--gold)"/><path d="M3 24l8-4 8 5 8-6 8 3" fill="none" stroke="var(--aqua)" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/><g fill="var(--bg)" stroke="var(--aqua)" stroke-width="2"><circle cx="11" cy="20" r="2.6"/><circle cx="19" cy="25" r="2.6"/><circle cx="27" cy="19" r="2.6"/></g></svg>`;
const SHELL = () => `<button type="button" class="skip">Skip to content</button>
  <header class="bar">
    <a class="brand" href="#forecast">${LOGO}<span>Weather<b>Agent</b></span></a>
    <nav aria-label="Pages">${Object.entries(PAGES).map(([k, p]) => `<a href="#${k}">${p[2]}</a>`).join('')}</nav>
    <div class="status"><span class="place">${icon('pin')}Karachi</span><span class="fresh" id="freshness"></span><button type="button" id="theme" class="icon-btn"></button></div>
  </header>
  <p class="wrap data-source" id="data-source"></p>
  <div class="wrap notices" id="notices" role="status"></div>
  <main id="main" tabindex="-1"></main>
  <footer><p>Weather inputs from GFS and air quality from CAMS, through Open-Meteo.com (CC BY 4.0); contains Copernicus Atmosphere Monitoring Service information. All times are Pakistan time (PKT).</p></footer>
  <div id="tip" role="status" hidden></div>`;

const stored = () => { try { return localStorage.getItem('wa-theme'); } catch { return null; } };
function setTheme(t) {
  root.dataset.theme = t;
  const b = $('#theme');
  b.innerHTML = icon(t === 'dark' ? 'sunmode' : 'moon');
  b.setAttribute('aria-label', t === 'dark' ? 'Use light theme' : 'Use dark theme');
}
/* '#agents' and '#activity' are the same page; other hashes (in-page anchors) keep the page */
const pageOf = hash => { const h = hash.slice(1) === 'activity' ? 'agents' : hash.slice(1); return PAGES[h] ? h : null; };

function render(app, top) {
  root = app.root; state = app.state; D = app.data;
  const name = state.page;
  const old = $('#main'), main = old.cloneNode(false); old.replaceWith(main); /* drops the last page's listeners */
  main.innerHTML = PAGES[name][0]();
  main.setAttribute('aria-label', PAGES[name][2]);
  $$('.bar nav a').forEach(a => a.toggleAttribute('aria-current', a.hash === '#' + name));
  main.addEventListener('toggle', e => { const id = e.target.dataset?.id; if (id) state.open[e.target.open ? 'add' : 'delete'](id); }, true);
  hideTip();
  app.redraw = PAGES[name][1]();
  app.redraw();
  if (top) root.scrollTop = 0;
}

function chrome(app) {
  const f = D.forecast;
  $('#freshness').innerHTML = f ? `${icon(f.stale ? 'alert' : 'clock')}Issued ${f.issued_short} PKT${f.stale ? ', out of date' : ''}` : 'No recent forecast';
  $('#data-source').textContent = D.updated ? `Last updated ${D.updated} PKT. Data source: ${D.source}.` : '';
  $('#notices').innerHTML = D.notices.map(n => `<div class="notice ${n.level}">${icon('alert')}<p>${n.text}</p><button type="button" class="btn" data-retry>Try again</button></div>`).join('');
}

function start(parentElement, data, page, retry) {
  root = parentElement.querySelector('.wa');
  const app = { root, data: null, json: '', redraw: () => {}, retry,
    state: { page: pageOf(location.hash) || page, hour: null, m: 'temp', part: 0, node: 'forecast', clim: 'temperature_2m', failedOnly: false, open: new Set() } };
  state = app.state;
  root.innerHTML = SHELL();
  setTheme(stored() || (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'));
  /* fonts: @font-face is ignored inside a shadow root, so load them on the document */
  for (const [family, file] of [['WA Sans', 'sans'], ['WA Mono', 'mono']]) {
    const face = new FontFace(family, `url(app/static/${file}.woff2)`, { weight: '200 900' });
    document.fonts.add(face);
    face.load().then(() => app.data && render(app), () => {});
  }
  root.addEventListener('click', e => {
    root = app.root; state = app.state;
    if (e.target.closest('#theme')) {
      setTheme(root.dataset.theme === 'dark' ? 'light' : 'dark');
      try { localStorage.setItem('wa-theme', root.dataset.theme); } catch { /* private mode */ }
    }
    if (e.target.closest('.skip')) $('#main').focus();
    if (e.target.closest('[data-retry]')) app.retry();
    const go = e.target.closest('[data-go]'); if (go) state.node = go.dataset.go;
    if (e.target.closest('a[href="#ai"]')) { e.preventDefault(); $('#ai').scrollIntoView(); }
  });
  const onHash = () => { const next = pageOf(location.hash); if (next && next !== app.state.page) { app.state.page = next; render(app, true); } };
  let timer;
  const onResize = () => { clearTimeout(timer); timer = setTimeout(() => { root = app.root; state = app.state; D = app.data; app.redraw(); }, 120); };
  root.addEventListener('scroll', hideTip, { passive: true }); /* a tooltip must not stay behind */
  addEventListener('hashchange', onHash);
  addEventListener('resize', onResize);
  app.stop = () => { removeEventListener('hashchange', onHash); removeEventListener('resize', onResize); clearTimeout(timer); };
  return app;
}

export default function ({ parentElement, data, setTriggerValue }) {
  let app = mounts.get(parentElement);
  if (!app) { app = start(parentElement, data, data.page, () => setTriggerValue('retry', true)); mounts.set(parentElement, app); }
  app.retry = () => setTriggerValue('retry', true);
  const json = JSON.stringify(data.payload);
  if (json !== app.json) { /* a refresh with nothing new leaves the page alone */
    const scroll = app.root.scrollTop;
    app.json = json; app.data = data.payload; D = data.payload; root = app.root; state = app.state;
    chrome(app);
    render(app);
    app.root.scrollTop = scroll;
  }
  return () => { app.stop(); mounts.delete(parentElement); app.root.innerHTML = ''; };
}
