/* Shared helpers, icons and charts.
   The files in this folder are joined into one ES module (see ../__init__.py).
   Every string in the data is already HTML-escaped by ../payload.py. */
let D, root, state; /* payload, the .wa element and the browser-side choices; set in main.js */

const $ = (s, el = root) => el.querySelector(s);
const $$ = (s, el = root) => [...el.querySelectorAll(s)];

const P = {
  temp: 'M10 14V5a2 2 0 0 1 4 0v9a4 4 0 1 1-4 0zM12 11v6', hum: 'M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.500 6-11 6-11z',
  wind: 'M3 8h10a3 3 0 1 0-3-3M3 12h15a3 3 0 1 1-3 3M3 16h6', aqi: 'M4 16c3-1 3-5 6-5s3 4 6 4 3-3 4-3M5 8h.01M11 6h.01M17 9h.01',
  uv: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.500 1.500M17.500 17.500 19 19M19 5l-1.500 1.500M6.500 17.500 5 19',
  rain: 'M7 14a4 4 0 1 1 .5-8 5.5 5.5 0 0 1 10.3 2A3 3 0 0 1 17 14M8 18l-1 2M13 18l-1 2M18 18l-1 2',
  clock: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7v5l3 2', pin: 'M12 21s7-6 7-11a7 7 0 0 0-14 0c0 5 7 11 7 11zM12 8a2 2 0 1 0 0 4 2 2 0 0 0 0-4z',
  sunmode: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1 1M18 18l1 1M19 5l-1 1M6 18l-1 1', moon: 'M20 14A8 8 0 0 1 10 4a8 8 0 1 0 10 10z',
  alert: 'M12 3 22 20H2zM12 10v4M12 17v.01', check: 'M4 12.500 10 18 20 6', wait: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM8 12h8',
  data: 'M4 6c0-4 16-4 16 0s-16 4-16 0zM4 6v12c0 4 16 4 16 0V6M4 12c0 4 16 4 16 0', model: 'M6 4a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM6 16a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM18 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM8 6.500 16 11M8 17.500 16 13',
  report: 'M6 3h9l4 4v14H6zM15 3v4h4M9 12h7M9 16h7', drift: 'M3 17l5-5 4 3 8-9M15 6h5v5', chevron: 'M9 5l7 7-7 7',
  up: 'M12 19V5M6 11l6-6 6 6', down: 'M12 5v14M6 13l6 6 6-6'
};
const icon = (n, cls = '') => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${P[n]}"/></svg>`;

/* one description per forecast: label, unit, colour, SHAP unit note */
const M = {
  temp: { n: 'Temperature', u: ' °C', c: 'var(--gold)' },
  hum: { n: 'Humidity', u: '%', c: 'var(--sky)' },
  wind: { n: 'Wind speed', u: ' m/s', c: 'var(--aqua)' },
  aqi: { n: 'US AQI', u: '', c: 'var(--violet)' },
  uv: { n: 'UV index', u: '', c: 'var(--sun)' },
  rain: { n: 'Rain chance', u: '%', c: 'var(--rain)' }
};
const GROUP = { dir: 'wind', mm: 'rain' }; /* outputs shown with their parent forecast */
const lower = n => /^U[SV]/.test(n) ? n : n.toLowerCase(); /* keep US and UV */
const summary = t => `<summary>${icon('chevron')}${t}</summary>`;
const fold = (id, title, body) => `<details class="more" data-id="${id}"${state.open.has(id) ? ' open' : ''}>${summary(title)}<div>${body}</div></details>`;
const tabs = (items, sel, label, attr) => `<div class="tabs" role="group" aria-label="${label}">${items.map(([k, t, ic]) => `<button type="button" data-${attr}="${k}" aria-pressed="${k === sel}"${M[k] ? ` style="--series:${M[k].c}"` : ''}>${ic ? icon(ic) : ''}${t}</button>`).join('')}</div>`;
const press = (attr, val) => $$(`[data-${attr}]`).forEach(b => b.setAttribute('aria-pressed', String(b.dataset[attr]) === String(val)));
const empty = text => `<p class="empty">${text}</p>`;
/* rows: [[label, value, class?]]; on phones .cards turns each row into labelled lines */
const table = (heads, rows, cls = '') => `<div class="scroll"><table class="cards ${cls}"><tr class="h">${heads.map(h => `<th>${h}</th>`).join('')}</tr>${rows.map(r => `<tr>${r.map((v, i) => `<td data-l="${heads[i]}">${v}</td>`).join('')}</tr>`).join('')}</table></div>`;

/* ---------- series with gaps ---------- */
const known = v => v.map((n, i) => [n, i]).filter(p => p[0] !== null);
function extremes(v) {
  const k = known(v);
  if (!k.length) return null;
  const hi = k.reduce((a, b) => b[0] > a[0] ? b : a), lo = k.reduce((a, b) => b[0] < a[0] ? b : a);
  return { hi: hi[0], hiAt: hi[1], lo: lo[0], loAt: lo[1] };
}
/* a missing value breaks the line; nothing is drawn across it */
function path(v, X, Y) {
  let out = '', pen = false;
  v.forEach((n, i) => {
    if (n === null) { pen = false; return; }
    out += (pen ? 'L' : 'M') + X(i).toFixed(1) + ' ' + Y(n).toFixed(1); pen = true;
  });
  return out;
}
function area(v, X, Y, base) {
  let out = '', run = [];
  const close = () => { if (run.length > 1) out += `M${run.map(i => X(i).toFixed(1) + ' ' + Y(v[i]).toFixed(1)).join('L')}L${X(run[run.length - 1]).toFixed(1)} ${base}L${X(run[0]).toFixed(1)} ${base}Z`; run = []; };
  v.forEach((n, i) => n === null ? close() : run.push(i));
  close();
  return out;
}

/* round axis steps: 1, 2, 2.5 or 5 times a power of ten */
function nice(lo, hi, n = 4) {
  const raw = (hi - lo || 1) / n, p = 10 ** Math.floor(Math.log10(raw)), step = p * ([1, 2, 2.5, 5, 10].find(s => s * p >= raw));
  const a = Math.floor(lo / step) * step, b = Math.ceil(hi / step) * step || step;
  return { lo: a, hi: b, ticks: Array.from({ length: Math.round((b - a) / step) + 1 }, (_, i) => +(a + i * step).toFixed(3)) };
}

function showTip(x, y, html) {
  const tip = $('#tip');
  tip.innerHTML = html; tip.hidden = false;
  const r = tip.getBoundingClientRect();
  tip.style.left = Math.min(Math.max(8, x + 14), innerWidth - r.width - 8) + 'px';
  tip.style.top = Math.max(8, y - r.height - 12) + 'px';
}
const hideTip = () => { const tip = $('#tip'); if (tip) tip.hidden = true; };

/* A labelled series, line or bars, drawn at the element's real width.
   Pointer and arrow keys read single values. */
function plot(el, { values, labels, color, h = 200, lo, hi, bar = false, every, unit = '', digits = 1, fills, name }) {
  const W = el.clientWidth || 320, L = 36, R = 8, T = 10, B = 24, e = extremes(values);
  el.setAttribute('height', h);
  if (!e) { el.innerHTML = `<text x="0" y="20">No values for this forecast.</text>`; return; }
  /* lo and hi are the least range shown; a value outside it widens the axis */
  const scale = nice(Math.min(lo ?? (bar ? 0 : e.lo), e.lo), Math.max(hi ?? e.hi, e.hi), 3);
  lo = scale.lo; hi = scale.hi;
  const n = values.length, step = (W - L - R) / (bar ? n : n - 1 || 1);
  const X = i => L + step * (i + (bar ? .5 : 0)), Y = v => T + (h - T - B) * (1 - (v - lo) / (hi - lo || 1));
  let out = scale.ticks.map(v => `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/><text x="${L - 6}" y="${Y(v) + 4}" text-anchor="end">${v}</text>`).join('');
  if (bar) out += values.map((v, i) => v === null ? '' : `<rect x="${X(i) - step * .36}" y="${Y(v)}" width="${step * .72}" height="${Math.max(Y(lo) - Y(v), .5)}" rx="2" fill="${fills ? fills[i] : color}"/>`).join('');
  else out += `<path d="${area(values, X, Y, Y(lo))}" fill="${color}" opacity=".14"/><path d="${path(values, X, Y)}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/>`;
  const gap = every || Math.ceil(n / Math.max(2, Math.floor((W - L) / 52)));
  out += labels.map((t, i) => i % gap ? '' : `<text x="${X(i)}" y="${h - 6}" text-anchor="${bar || i ? 'middle' : 'start'}">${t}</text>`).join('');
  el.innerHTML = out;
  const text = i => `${labels[i]}<br><b>${values[i] === null ? 'Not available' : values[i].toFixed(digits) + unit}</b>`;
  let at = 0;
  const show = i => { at = Math.max(0, Math.min(n - 1, i)); const r = el.getBoundingClientRect(); showTip(r.left + X(at), r.top + Y(values[at] ?? lo), text(at)); };
  el.setAttribute('tabindex', '0');
  el.setAttribute('role', 'img');
  if (name) el.setAttribute('aria-label', `${name}: ${e.lo.toFixed(digits)} to ${e.hi.toFixed(digits)}${unit}. Use left and right arrows to read each value.`);
  el.onpointermove = ev => show(Math.floor((ev.offsetX - L) / step + (bar ? 0 : .5)));
  el.onkeydown = ev => { const d = { ArrowRight: 1, ArrowLeft: -1 }[ev.key]; if (d) { ev.preventDefault(); show(at + d); } };
  el.onpointerleave = el.onblur = hideTip;
}
