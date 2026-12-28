/* ---------- climate ---------- */
const CLIM = [['temperature_2m', 'Temperature', '°C', 'var(--gold)'], ['relative_humidity_2m', 'Humidity', '%', 'var(--sky)'], ['precipitation', 'Rain', 'mm per hour', 'var(--rain)'], ['wind_speed_10m', 'Wind speed', 'm/s', 'var(--aqua)'], ['us_aqi', 'US AQI', 'US AQI', 'var(--violet)'], ['uv_index', 'UV index', 'UV index', 'var(--sun)']];
const MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');
const monthName = m => `${MONTHS[+m.slice(5) - 1]} ${m.slice(0, 4)}`;

function rose(season, freq, max) {
  const names = 'N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW'.split(' ');
  const top = freq.indexOf(Math.max(...freq));
  return `<svg viewBox="0 0 200 200" role="img" aria-label="${season}: most often from ${names[top]}, ${Math.round(freq[top] * 100)}% of windy hours">${[.5, 1].map(r => `<circle cx="100" cy="100" r="${80 * r}" fill="none" stroke="var(--line)"/>`).join('')}
    ${freq.map((f, i) => { const r = 80 * f / max, a = (i * 22.5 - 10) * Math.PI / 180, b = (i * 22.5 + 10) * Math.PI / 180; return `<path data-tip="${season}, from ${names[i]}: ${(f * 100).toFixed(1)}%" d="M100 100L${100 + r * Math.sin(a)} ${100 - r * Math.cos(a)}A${r} ${r} 0 0 1 ${100 + r * Math.sin(b)} ${100 - r * Math.cos(b)}Z" fill="var(--aqua)"/>`; }).join('')}
    ${[['N', 100, 12], ['E', 190, 104], ['S', 100, 196], ['W', 10, 104]].map(c => `<text x="${c[1]}" y="${c[2]}" text-anchor="middle" fill="var(--muted)" font-size="12">${c[0]}</text>`).join('')}</svg>`;
}

const incomplete = r => r.hours < new Date(Date.UTC(+r.month.slice(0, 4), +r.month.slice(5), 0)).getUTCDate() * 24;

function climate() {
  const c = D.climate;
  const title = '<h1>Karachi Climate Analytics</h1>';
  if (!c) return `<div class="wrap"><div class="title">${title}</div><section class="block">${empty('The climate summary file is missing or unreadable, so this page has nothing to show. The forecast pages are not affected.')}</section></div>`;
  const max = Math.max(...Object.values(c.rose).flat());
  const panel = (id, h, note) => `<div class="panel"><h3>${h}</h3><p class="note" id="${id}-note">${note}</p><svg class="plot" id="${id}"></svg></div>`;
  return `<div class="wrap">
    <div class="title">${title}<p>Historical data, ${monthName(c.period.from)} to ${monthName(c.period.to)}: the period studied before the models were built. Not the forecast, and not current conditions.</p></div>
    <p class="note" style="margin-top:12px">${c.attribution}</p>
    <section class="block"><div class="head"><h2>Daily and Seasonal Patterns</h2>${tabs(CLIM.map(x => [x[0], x[1]]), state.clim, 'Choose a variable', 'c')}</div>
      <div class="two">${panel('day', 'Average Daily Profile', 'Average by Karachi hour. The steps every few hours are in the source data.')}
      ${panel('month', 'Monthly Trends', 'Average by calendar month.')}
      ${panel('dist', 'Value Distribution', '')}
      ${panel('acf', 'Temporal Autocorrelation', 'How closely a value resembles itself 1 to 72 hours later. 1 is identical, 0 is unrelated.')}</div></section>
    <section class="block"><h2>Seasonal Wind Patterns</h2><p class="note">Where the wind comes from, in hours with at least 1.5 m/s. All four share one scale: the outer ring is ${(max * 100).toFixed(0)}% of hours.</p><div class="roses">${Object.entries(c.rose).map(([s, f]) => `<figure>${rose(s[0].toUpperCase() + s.slice(1), f, max)}<figcaption class="cap">${s}</figcaption></figure>`).join('')}</div></section>
    <section class="block"><h2>Monthly Rainfall</h2><p class="note">Total per month in mm. Most hours are dry, which is why rain is hard to forecast here. ERA5 understates local downpours.</p><svg class="plot" id="rainplot"></svg>
      <p class="legend"><span><i style="background:var(--rain)"></i>Study period</span><span><i style="background:var(--muted)"></i>2026, already inspected (retrospective)</span></p>
      ${c.rain.filter(incomplete).map(r => `<p class="note">${monthName(r.month)} is incomplete: ${r.hours} hours so far, ${r.mm} mm.</p>`).join('')}</section>
    <section class="block corr"><h2>Feature Correlation Matrix</h2><p class="note">How strongly two hourly values move together (Pearson, from -1 to 1). Moving together does not mean one causes the other.</p>
      <table class="heat"><thead><tr><th></th>${c.corr.labels.map(l => `<th scope="col"><span>${l}</span></th>`).join('')}</tr></thead><tbody>${c.corr.matrix.map((row, i) => `<tr><th scope="row">${c.corr.labels[i]}</th>${row.map((v, j) => `<td data-tip="${c.corr.labels[i]} and ${c.corr.labels[j]}: ${v.toFixed(2)}" style="background:rgba(var(${v < 0 ? '--heat-neg' : '--heat-pos'}), ${(Math.abs(v) * .72).toFixed(2)})">${v.toFixed(2).replace(/^(-?)0\./, '$1.')}</td>`).join('')}</tr>`).join('')}</tbody></table>
      <p class="scale-key">-1 opposite<i></i>+1 together</p></section>
    <section class="block"><h2>AQI and PM2.5 Relationship</h2><p class="note">PM2.5 is fine particle pollution. Each point is the mean US AQI for a 5 µg/m³ step of 24-hour mean PM2.5 (horizontal axis), CAMS model.</p><svg class="plot" id="pm"></svg></section>
  </div>`;
}

function mountClimate() {
  const c = D.climate;
  if (!c) return () => {};
  const show = () => {
    const [k, name, unit, color] = CLIM.find(x => x[0] === state.clim), rain = k === 'precipitation';
    const u = ' ' + unit, digits = rain ? 3 : 1;
    press('c', k);
    plot($('#day'), { values: c.hour[k], labels: c.hour[k].map((_, i) => String(i).padStart(2, '0')), color, unit: u, digits, bar: rain, h: 220, name: `${name} by hour of day` });
    plot($('#month'), { values: c.month[k], labels: MONTHS, color, unit: u, digits, bar: rain, h: 220, name: `${name} by month` });
    const d = c.dist[k], w = (d.high - d.low) / d.hours.length;
    $('#dist-note').textContent = `Number of hours in each of ${d.hours.length} ranges of ${unit}${rain ? ', wet hours only' : k === 'uv_index' ? ', hours above zero' : ''}.`;
    plot($('#dist'), { values: d.hours, labels: d.hours.map((_, i) => String(Math.round(d.low + i * w))), color, bar: true, digits: 0, unit: ' hours', h: 220, name: `${name} distribution` });
    plot($('#acf'), { values: c.acf[k], labels: c.acf[k].map((_, i) => `${i + 1} h`), color, digits: 2, h: 220, every: 12, name: `${name} autocorrelation` });
    const narrow = $('#rainplot').clientWidth < 700;
    plot($('#rainplot'), { values: c.rain.map(r => r.mm), labels: c.rain.map(r => narrow ? r.month.slice(0, 4) : `${MONTHS[+r.month.slice(5) - 1]} ${r.month.slice(2, 4)}`), color: 'var(--rain)', fills: c.rain.map(r => r.retrospective ? 'var(--muted)' : 'var(--rain)'), bar: true, unit: ' mm', h: 250, every: narrow ? 12 : undefined, name: 'Monthly rainfall' });
    plot($('#pm'), { values: c.pm.map(r => r[1]), labels: c.pm.map(r => String(r[0])), color: 'var(--violet)', h: 280, digits: 0, unit: ' US AQI', name: 'US AQI by PM2.5' });
  };
  $('#main').addEventListener('click', e => { const b = e.target.closest('[data-c]'); if (b) { state.clim = b.dataset.c; show(); } });
  /* roses and heat cells: hover or tap for the value */
  const tipFor = e => { const t = e.target.closest('[data-tip]'); if (t) showTip(e.clientX, e.clientY, t.dataset.tip); else hideTip(); };
  $('#main').addEventListener('pointermove', e => { if (!e.target.closest('.plot')) tipFor(e); });
  $('#main').addEventListener('click', tipFor);
  return show;
}
