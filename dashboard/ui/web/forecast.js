/* ---------- forecast ---------- */
const phase = h => h < 6 || h >= 19 ? 'night' : h < 8 ? 'dawn' : h < 16 ? 'day' : h < 18 ? 'golden' : 'dusk';
const clockOf = i => D.forecast.hours[i].time.slice(4);
const series = k => D.forecast.series[k];
const shown = (k, i) => series(k).text[i] === null ? 'Not available' : series(k).text[i] + M[k].u;

function alertBlock() {
  const a = D.alerts;
  if (!a.known) return '';
  const calm = t => `<div class="alert calm">${icon('check')}<p>${t}</p></div>`;
  let out = a.items.map(x => `<div class="alert ${x.severity}">${icon('alert')}<p><b>${x.title}, valid ${x.from} to ${x.to} PKT.</b> Recorded ${x.recorded} PKT: ${x.text}${x.latest ? `<span class="latest">${x.latest}</span>` : ''}</p></div>`).join('');
  if (!a.saved) out += calm('No alert check was saved in the last week.');
  else if (!a.checked) out += `<div class="alert">${icon('clock')}<p>Alerts have not been checked recently, so new ones may be missing.</p></div>`;
  else if (!a.items.length) out += calm('No alert is active. Alerts cover heat, wind, air quality and UV. They do not cover rain.');
  return out;
}

function reportBlock() {
  const r = D.report;
  if (!r) return `<p class="note">${D.alerts.known ? 'No weather report is saved.' : 'The weather report could not be read just now.'}</p>`;
  let body = '', list = '';
  r.lines.forEach(l => {
    if (l.bullet) { list += `<li>${l.text}</li>`; return; }
    if (list) { body += `<ul>${list}</ul>`; list = ''; }
    body += `<p>${l.text}</p>`;
  });
  if (list) body += `<ul>${list}</ul>`;
  const old = r.outdated ? `<div class="alert">${icon('clock')}<p>This report was written before the latest forecast, so its numbers and alerts can differ from those above. It is replaced when conditions change enough, or once a day.</p></div>` : '';
  return fold('report', `Weather Intelligence Report, written ${r.written}`, `<p class="note">${r.writer}</p>${old}<div class="report">${body}</div>`);
}

function statusBlock() {
  const ic = s => s === 'ok' || s === 'fallback' || s === 'earlier' ? 'check' : s === 'waiting' ? 'wait' : 'clock';
  return `<section class="block" aria-labelledby="h-status">
    <div class="head"><h2 id="h-status">System status</h2><a href="#agents">Agent Operations</a></div>
    <div class="system">${D.agents.filter(a => a.id !== 'data').map(a => `<a href="#agents" class="s-${a.state}" data-go="${a.id}">${icon(ic(a.state))}<div><h3>${a.title}</h3><p>${a.summary}</p></div></a>`).join('')}</div>
    ${reportBlock()}
  </section>`;
}

function forecast() {
  const f = D.forecast;
  if (!f) {
    return `<div class="wrap"><div class="title"><h1>Karachi, the next 24 hours</h1></div>
      <section class="block">${empty(D.forecast_known ? 'No forecast was saved in the last two days. Forecasts are made hourly, after each data update.' : 'The forecast could not be read just now.')}<p style="margin-top:12px"><button type="button" class="btn" data-retry>Try again</button></p></section>
      ${alertBlock()}${statusBlock()}</div>`;
  }
  const t = extremes(series('temp').values);
  return `
  <div class="hero" id="hero">
    <i class="sky night"></i><i class="sky dawn"></i><i class="sky day"></i><i class="sky golden"></i><i class="sky dusk"></i>
    <i class="haze" id="haze"></i>${scene()}
    <div class="wrap hero-top">
      <div>
        <h1 class="when">${icon('clock')}<span id="when"></span></h1>
        <p class="temp" id="temp"></p>
        ${t ? `<p class="hilo"><span>${icon('up')}High ${series('temp').text[t.hiAt]}° at ${clockOf(t.hiAt)}</span><span>${icon('down')}Low ${series('temp').text[t.loAt]}° at ${clockOf(t.loAt)}</span></p>` : ''}
        ${f.stale ? `<p class="stale">${icon('alert')}This forecast is ${f.age_hours} hours old. Newer hourly runs have not arrived.</p>` : ''}
        <a class="made" href="#ai">${icon('model')}<span id="made"></span>${icon('chevron')}</a>
      </div>
      <div class="compass" id="compass">
        <svg viewBox="0 0 200 200" role="img"><circle cx="100" cy="100" r="92" fill="var(--hero-glass)" stroke="var(--hero-line)"/>
          ${Array.from({ length: 36 }, (_, i) => `<line x1="100" y1="${i % 9 ? 14 : 10}" x2="100" y2="21" stroke="#fff" opacity="${i % 9 ? .35 : .9}" transform="rotate(${i * 10} 100 100)"/>`).join('')}
          ${[['N', 100, 41], ['E', 165, 106], ['S', 100, 172], ['W', 35, 106]].map(c => `<text x="${c[1]}" y="${c[2]}" text-anchor="middle" fill="#fff" style="font:700 16px var(--font)">${c[0]}</text>`).join('')}
          <g class="needle"><path d="M100 48V136" stroke="var(--foam)" stroke-width="4" stroke-linecap="round"/><path d="M100 154 88 130h24z" fill="var(--foam)"/><circle cx="100" cy="48" r="6" fill="none" stroke="var(--foam)" stroke-width="3"/></g></svg>
        <div id="wind-text"></div>
      </div>
      <div class="vitals" id="vitals"></div>
    </div>
    <div class="wrap ridge-wrap"><p>24-Hour Forecast Timeline: temperature. Choose a point to move the hour.</p><svg id="ridge" aria-hidden="true"></svg></div>
    <p class="scene-note">The scene follows the forecast hour. It is not a view of the sky.</p>
  </div>
  <div class="wrap">
    ${alertBlock()}
    <section class="block" aria-labelledby="h-next">
      <div class="head"><div><h2 id="h-next">The next 24 hours</h2><p class="note">Issued ${f.issued} PKT by model version ${f.version}. A forecast, not a measurement.</p></div>${tabs(Object.keys(M).map(k => [k, M[k].n, k]), state.m, 'Choose a forecast', 'k')}</div>
      <div class="stage">
        <div class="readout" aria-live="polite" id="readout"></div>
        <svg class="chart" id="chart" tabindex="0" role="img"></svg>
        <input class="scrub" id="scrub" type="range" min="0" max="${f.hours.length - 1}" aria-label="Forecast hour">
        ${fold('adv', 'All forecasts on one time axis', `<svg class="chart" id="gram" role="img" aria-label="Six forecasts on a shared time axis"></svg>`)}
        ${fold('hours', 'Hourly Forecast Details', `<div class="scroll" tabindex="0" role="region" aria-label="Hourly forecast table"><table><tr>${['Time (PKT)', 'Temp °C', 'Humidity %', 'Wind m/s', 'From °', 'US AQI', 'UV', 'Rain %', 'Rain mm'].map((h, i) => `<th${i ? ' class="n"' : ''}>${h}</th>`).join('')}</tr>${f.hours.map((h, i) => `<tr><td>${h.time}</td>${['temp', 'hum', 'wind', 'dir', 'aqi', 'uv', 'rain', 'mm'].map(k => `<td class="n">${k === 'dir' && f.calm[i] ? 'calm' : series(k).text[i] ?? 'n/a'}</td>`).join('')}</tr>`).join('')}</table></div>`)}
      </div>
    </section>
    <section class="block" id="ai" aria-labelledby="h-ai"><div class="head"><h2 id="h-ai">Prediction Model</h2><a href="#models">Compare all models</a></div><div id="intel"></div></section>
    <section class="block duo">
      <div><h2>Air quality</h2><p class="hero-num"><strong id="aqi"></strong><span id="band"></span></p><div class="scale" id="scale"></div>
        <svg class="plot" id="aqiplot"></svg>
        <p class="note">US AQI from the CAMS model, not measured at a station. Alerts for sensitive groups start at 101.</p></div>
      <div><h2>UV index</h2><p class="hero-num"><strong id="uv"></strong><span id="uvn"></span></p>
        <svg class="plot" id="uvplot"></svg>
        <p class="note">Modelled. Sun protection is advised from 3. WHO bands: low below 3, moderate 3 to 5, high 6 to 7, very high 8 to 10, extreme from 11.</p></div>
    </section>
    ${statusBlock()}
  </div>`;
}

function mountForecast() {
  const f = D.forecast;
  if (!f) return () => {};
  const n = f.hours.length, chart = $('#chart'), scrub = $('#scrub'), needle = $('.needle');
  const L = 40, R = 14; let step = 1, turn = null;
  const hourNow = () => Math.max(0, f.hours.findIndex(h => h.time === state.hour));

  function mainChart(at) {
    const k = state.m, m = M[k], v = series(k).values, text = series(k).text, e = extremes(v);
    const W = chart.clientWidth, H = W < 600 ? 270 : 390;
    chart.setAttribute('height', e ? H : 60);
    const extra = v[at] === null ? '' : { aqi: D.aqi_bands[series('aqi').band[at]]?.name, uv: series('uv').band[at], wind: f.calm[at] ? 'calm' : series('dir').from[at] && `from the ${series('dir').from[at]}`, rain: `experimental, ${series('mm').text[at] ?? 'n/a'} mm this hour, ${f.rain_total ?? 'n/a'} mm expected in all ${n} hours` }[k];
    $('#readout').innerHTML = `<strong>${shown(k, at)}</strong><span>${f.hours[at].time} PKT${extra ? ', ' + extra : ''}</span><span class="hl">Forecast, issued ${f.issued_short}</span>`;
    if (!e) {
      chart.innerHTML = '<text x="0" y="30">The inputs for this forecast were missing, so none was made.</text>';
      chart.setAttribute('aria-label', `${m.n}: not available`); return;
    }
    step = (W - L - R) / (n - 1 || 1);
    const limit = { aqi: [101, 'Sensitive-group alerts from 101'], uv: [3, 'Sun protection from 3'] }[k];
    const full = k === 'hum' || k === 'rain';
    const sc = nice(full ? 0 : k === 'temp' ? e.lo - 1 : 0, full ? 100 : Math.max(e.hi * 1.12, limit ? limit[0] * 1.15 : 0));
    const X = i => L + i * step, Y = x => 28 + (H - 60) * (1 - (x - sc.lo) / (sc.hi - sc.lo));
    let out = sc.ticks.map(x => `<line x1="${L}" x2="${W - R}" y1="${Y(x)}" y2="${Y(x)}" stroke="var(--line)"/><text x="${L - 8}" y="${Y(x) + 4}" text-anchor="end">${x}</text>`).join('');
    out += `<text x="0" y="12">${m.u.trim() || m.n}</text>`;
    if (limit) out += `<line x1="${L}" x2="${W - R}" y1="${Y(limit[0])}" y2="${Y(limit[0])}" stroke="var(--warn)" stroke-width="1.5"/><text x="${W - R}" y="${Y(limit[0]) - 6}" text-anchor="end" style="fill:var(--warn)">${limit[1]}</text>`;
    out += `<defs><linearGradient id="fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${m.c}" stop-opacity=".38"/><stop offset="1" stop-color="${m.c}" stop-opacity="0"/></linearGradient></defs>
      <path d="${area(v, X, Y, H - 32)}" fill="url(#fill)"/><path d="${path(v, X, Y)}" fill="none" stroke="${m.c}" stroke-width="3" stroke-linejoin="round" stroke-linecap="round"/>`;
    const gap = W < 600 ? 6 : 3;
    out += f.hours.map((h, i) => i % gap ? '' : `<text x="${X(i)}" y="${H - 10}" text-anchor="${i ? 'middle' : 'start'}">${clockOf(i)}</text>`).join('');
    if (e.hi !== e.lo) out += [[e.hiAt, 'High ', -12], [e.loAt, 'Low ', 20]].map(([i, word, dy]) => `<circle cx="${X(i)}" cy="${Y(v[i])}" r="4" fill="var(--bg-2)" stroke="${m.c}" stroke-width="2"/><text class="lbl" x="${Math.min(Math.max(X(i), L + 34), W - 48)}" y="${Y(v[i]) + dy}" text-anchor="middle">${word}${text[i]}</text>`).join('');
    out += `<line x1="${X(at)}" x2="${X(at)}" y1="16" y2="${H - 32}" stroke="var(--ink)" stroke-width="1"/>`;
    if (v[at] !== null) out += `<circle cx="${X(at)}" cy="${Y(v[at])}" r="11" fill="${m.c}" opacity=".25"/><circle cx="${X(at)}" cy="${Y(v[at])}" r="6" fill="var(--ink)" stroke="${m.c}" stroke-width="3"/>`;
    chart.innerHTML = out;
    chart.setAttribute('aria-label', `${m.n} forecast, ${e.lo.toFixed(1)} to ${e.hi.toFixed(1)}${m.u}. Use left and right arrows to choose an hour.`);
    scrub.style.paddingInline = `${L - 8}px ${R - 8}px`;
  }
  function gram(at) {
    const el = $('#gram'), W = el.clientWidth; if (!W) return;
    const s = (W - L - R) / (n - 1 || 1);
    let y = 0, out = '';
    for (const [k, m] of Object.entries(M)) {
      const v = series(k).values, e = extremes(v);
      out += `<text class="lbl" x="0" y="${y + 14}">${m.n}${m.u ? ' (' + m.u.trim() + ')' : ''}</text><text x="${W - R}" y="${y + 14}" text-anchor="end" style="fill:var(--ink)">${shown(k, at)}</text>`;
      if (e) {
        const sc = nice(k === 'temp' ? e.lo : 0, k === 'hum' || k === 'rain' ? 100 : e.hi, 2);
        const Y = x => y + 24 + 56 * (1 - (x - sc.lo) / (sc.hi - sc.lo));
        out += `<text x="${L - 8}" y="${Y(sc.hi) + 4}" text-anchor="end">${sc.hi}</text><text x="${L - 8}" y="${Y(sc.lo) + 4}" text-anchor="end">${sc.lo}</text><line x1="${L}" x2="${W - R}" y1="${Y(sc.lo)}" y2="${Y(sc.lo)}" stroke="var(--line)"/><path d="${path(v, i => L + i * s, Y)}" fill="none" stroke="${m.c}" stroke-width="2"/>`;
        if (v[at] !== null) out += `<circle cx="${L + at * s}" cy="${Y(v[at])}" r="4" fill="${m.c}"/>`;
      }
      y += 96;
    }
    out += `<line x1="${L + at * s}" x2="${L + at * s}" y1="20" y2="${y - 12}" stroke="var(--ink)" opacity=".6"/>` + f.hours.map((h, i) => i % (W < 600 ? 6 : 3) ? '' : `<text x="${L + i * s}" y="${y + 4}" text-anchor="${i ? 'middle' : 'start'}">${clockOf(i)}</text>`).join('');
    el.setAttribute('height', y + 10); el.innerHTML = out;
  }
  function hero(at) {
    const hr = f.hours[at].hour, ph = phase(hr), el = $('#hero');
    $$('.sky', el).forEach(s => s.classList.toggle('on', s.classList.contains(ph)));
    el.toggleAttribute('data-lit', ph === 'night' || ph === 'dusk' || ph === 'dawn');
    const aqi = series('aqi').values[at], wind = series('wind').values[at], dir = series('dir').values[at];
    $('#haze').style.opacity = Math.min((aqi ?? 0) / 420, .4);
    $$('.swell', el).forEach((s, i) => s.style.setProperty('--t', (48 / Math.max(wind ?? 4, 1) + i * 3).toFixed(1) + 's'));
    $('#when').textContent = `Forecast for ${f.hours[at].time} PKT in Karachi`;
    const temp = series('temp').text[at];
    $('#temp').className = temp === null ? 'temp none' : 'temp';
    $('#temp').innerHTML = temp === null ? 'Temperature not available' : `${temp}<small>°C</small>`;

    const from = f.calm[at] ? null : series('dir').from[at];
    needle.style.display = from ? '' : 'none';
    if (from) { turn = turn === null ? dir : turn + ((dir - turn) % 360 + 540) % 360 - 180; needle.style.transform = `rotate(${turn}deg)`; }
    $('#compass svg').setAttribute('aria-label', from ? `Wind from the ${from}, ${series('dir').text[at]} degrees. The arrow shows where it blows to.` : 'Wind direction not shown');
    $('#wind-text').innerHTML = `<p>${shown('wind', at)}</p><span>${from ? `from the ${from}, ${series('dir').text[at]}°` : f.calm[at] ? 'nearly calm, so no direction' : 'direction not available'}</span>`;

    const bars = (count, on, color) => `<div class="meter">${Array.from({ length: count }, (_, i) => `<i${i < on ? ` style="background:${color(i)}"` : ''}></i>`).join('')}</div>`;
    const hum = series('hum').values[at], uv = series('uv').values[at], band = series('aqi').band[at], mm = series('mm').text[at];
    $('#vitals').innerHTML = `
      <div class="vital">${icon('hum')}<span>Humidity</span><strong>${shown('hum', at)}</strong>${bars(20, Math.round((hum ?? 0) / 5), () => '#7cc8ff')}</div>
      <div class="vital">${icon('aqi')}<span>US AQI, modelled</span><strong>${shown('aqi', at)}</strong>${bars(6, band === null ? 0 : band + 1, i => `var(--aqi-${i + 1})`)}<em>${band === null ? '' : D.aqi_bands[band].name}</em></div>
      <div class="vital">${icon('uv')}<span>UV index, modelled</span><strong>${shown('uv', at)}</strong>${bars(11, Math.round(uv ?? 0), () => '#ffd166')}<em>${series('uv').band[at] ?? ''}</em></div>
      <div class="vital">${icon('rain')}<span>Rain chance</span><strong>${shown('rain', at)}</strong><em>${mm === null ? '' : mm + ' mm. '}Experimental: do not plan around it.</em></div>`;
  }
  const family = k => D.shap.find(s => s.key === k)?.family;
  function model() {
    const k = state.m, p = D.past.rows.find(r => r.key === k);
    /* The 2026 row describes the frozen champions; a later version may differ. */
    $('#made').innerHTML = f.version === 1 && family(k) ? `<b>${family(k)}</b>${p ? `<span>${p.claim}</span>` : ''}` : `<b>Model version ${f.version}</b><span>No retrospective result for this version.</span>`;
    showIntel(k);
  }
  function air(at) {
    const aqi = series('aqi'), uv = series('uv'), band = aqi.band[at];
    $('#aqi').textContent = aqi.text[at] ?? 'n/a';
    $('#band').textContent = band === null ? 'Not available' : `${D.aqi_bands[band].name.replace(/&#x27;/g, "'")} at ${clockOf(at)}`;
    $('#scale').innerHTML = D.aqi_bands.map((b, i) => {
      const low = i ? D.aqi_bands[i - 1].top : 0;
      return `<div><i style="background:var(--aqi-${i + 1})">${i === band ? `<b style="left:${Math.min(100, (aqi.values[at] - low) / (b.top - low) * 100)}%"></b>` : ''}</i>${i === 5 ? '301+' : `${i ? low + 1 : 0}–${b.top}`}<br>${['Good', 'Moderate', 'Sensitive', 'Unhealthy', 'Very unhealthy', 'Hazardous'][i]}</div>`;
    }).join('');
    $('#uv').textContent = uv.text[at] ?? 'n/a';
    $('#uvn').textContent = uv.band[at] ? `${uv.band[at]} at ${clockOf(at)}` : 'Not available';
    const labels = f.hours.map((_, i) => clockOf(i));
    plot($('#aqiplot'), { values: aqi.values, labels, color: 'var(--violet)', h: 140, lo: 50, hi: 110, digits: 0, name: 'US AQI' });
    plot($('#uvplot'), { values: uv.values, labels, color: 'var(--sun)', h: 196, lo: 0, hi: 6, bar: true, name: 'UV index' });
  }
  const ridgeEl = $('#ridge');
  function ridge(at) {
    const W = ridgeEl.clientWidth, H = 96, v = series('temp').values, e = extremes(v);
    ridgeEl.setAttribute('height', H);
    if (!e) { ridgeEl.innerHTML = ''; return; }
    const X = i => 8 + i * (W - 16) / (n - 1 || 1), Y = x => 28 + 48 * (1 - (x - e.lo) / (e.hi - e.lo || 1));
    const gap = W < 600 ? 6 : 3;
    ridgeEl.innerHTML = `<path d="${path(v, X, Y)}" fill="none" stroke="var(--gold)" stroke-width="2.4" stroke-linejoin="round"/>`
      + v.map((x, i) => x === null ? '' : `<circle cx="${X(i)}" cy="${Y(x)}" r="${i === at ? 7 : 3}" fill="${i === at ? '#fff' : 'var(--gold)'}"/>`).join('')
      + (v[at] === null ? '' : `<text x="${Math.min(Math.max(X(at), 26), W - 26)}" y="${Y(v[at]) - 13}" text-anchor="middle">${series('temp').text[at]}°</text>`)
      + f.hours.map((h, i) => i % gap ? '' : `<text class="t" x="${X(i)}" y="${H - 2}" text-anchor="${i ? 'middle' : 'start'}">${clockOf(i)}</text>`).join('');
  }
  function hours() { const at = hourNow(); scrub.value = at; scrub.setAttribute('aria-valuetext', f.hours[at].time); hero(at); ridge(at); mainChart(at); gram(at); air(at); }
  const set = i => { state.hour = f.hours[Math.max(0, Math.min(n - 1, i))].time; hours(); };
  ridgeEl.addEventListener('click', e => set(Math.round((e.offsetX - 8) / ((ridgeEl.clientWidth - 16) / (n - 1 || 1)))));
  scrub.addEventListener('input', () => set(+scrub.value));
  const at = e => Math.round((e.offsetX - L) / step);
  chart.addEventListener('pointermove', e => { const i = at(e); if (i < 0 || i >= n) return hideTip(); showTip(e.clientX, e.clientY, `${f.hours[i].time} PKT<br><b>${shown(state.m, i)}</b>`); });
  chart.addEventListener('pointerleave', hideTip);
  chart.addEventListener('click', e => set(at(e)));
  chart.addEventListener('keydown', e => { const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (d) { e.preventDefault(); set(hourNow() + d); } });
  $('#main').addEventListener('click', e => {
    const b = e.target.closest('[data-k]');
    if (b) { state.m = b.dataset.k; state.part = 0; press('k', state.m); mainChart(hourNow()); model(); }
    const c = e.target.closest('[data-part]');
    if (c) { state.part = +c.dataset.part; showIntel(state.m); }
  });
  $('[data-id=adv]').addEventListener('toggle', () => gram(hourNow()));
  return () => { hours(); model(); };
}
