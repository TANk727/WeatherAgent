/* ---------- models ---------- */
/* Feature importance: mean absolute SHAP value as ribbon width. */
function flow(el, item) {
  const items = item.inputs.slice(0, 5), total = items.reduce((a, b) => a + b.value, 0) || 1, max = items[0]?.value || 1;
  const color = M[item.key].c, W = el.clientWidth || 600;
  el.setAttribute('aria-label', `Average influence of inputs on the ${item.name} model: ` + items.map(s => `${s.name} ${s.text}`).join(', '));
  if (W < 600) {
    el.setAttribute('height', items.length * 46);
    el.innerHTML = items.map((s, i) => `<text x="0" y="${i * 46 + 16}">${s.name}</text><text class="s" x="${W}" y="${i * 46 + 16}" text-anchor="end">${s.text}</text><rect x="0" y="${i * 46 + 24}" width="${Math.max(3, s.value / max * W)}" height="8" rx="3" fill="${color}"/>`).join('');
    return;
  }
  const L = 222, node = W - 196, thick = 150;
  const sizes = items.map(s => Math.max(2, s.value / total * thick)), slots = sizes.map(t => Math.max(t, 36) + 18);
  const H = Math.max(280, slots.reduce((a, b) => a + b, 0));
  let y = (H - sizes.reduce((a, b) => a + b, 0)) / 2, top = 0, out = '';
  items.forEach((s, i) => {
    const t = sizes[i], a = top + slots[i] / 2, b = y + t / 2; y += t; top += slots[i];
    out += `<path d="M${L} ${a}C${L + (node - L) * .55} ${a} ${node - (node - L) * .45} ${b} ${node} ${b}" fill="none" stroke="${color}" stroke-width="${t}" opacity="${.85 - i * .11}"/>
      <text x="${L - 14}" y="${a + 1}" text-anchor="end">${s.name}</text><text class="s" x="${L - 14}" y="${a + 17}" text-anchor="end">${s.text}</text>`;
  });
  out += `<rect x="${node}" y="${H / 2 - 84}" width="12" height="168" rx="4" fill="${color}"/>
    <text x="${node + 26}" y="${H / 2 - 14}" style="font-size:20px;font-weight:650">${item.family}</text>
    <text class="s" x="${node + 26}" y="${H / 2 + 6}">${item.name.split(' (')[0]}</text>
    <text class="s" x="${node + 26}" y="${H / 2 + 24}">hours 1 to 24</text>`;
  el.setAttribute('height', H); el.innerHTML = out;
}

const unitAfter = u => !u ? '' : u === '°' || u === '%' ? u : ' ' + u;
const errorUnit = p => p.measure === 'Brier' ? ' Brier score' : `${unitAfter(p.unit)} ${p.measure}`;

/* the chosen forecast: its SHAP values beside its 2026 retrospective result */
function showIntel(key) {
  const parts = D.shap.filter(s => s.key === key), item = parts[state.part] || parts[0];
  const rows = D.past.rows.filter(r => (GROUP[r.key] || r.key) === key), p = rows[0];
  const max = p ? Math.max(p.score_value, p.base_value) : 1;
  const also = rows.slice(1).map(r => r.passed
    ? `<p class="note">${r.metric}: ${r.score}${errorUnit(r)} against ${r.base_score} for ${r.base}.</p>`
    : `<p class="note fail">${r.metric} did not beat its baseline (${r.score} against ${r.base_score}${errorUnit(r)}).</p>`).join('');
  const labels = { wind_speed_ms: 'Speed', wind_u_ms: 'East-west', wind_v_ms: 'North-south', rain_occurrence: 'Probability', precipitation_mm: 'Amount' };
  $('#intel').innerHTML = `<div class="intel">
    <div><div class="head" style="margin:0"><div><h3>Feature Importance</h3><p class="note">Average influence of the five strongest inputs across many forecasts (SHAP). It shows what the model uses, not one hour's explanation and not a cause of the weather.</p></div>${parts.length > 1 ? tabs(parts.map((s, i) => [String(i), labels[s.target] || s.name]), String(Math.max(0, parts.indexOf(item))), 'Model output', 'part') : ''}</div>
      ${item ? `<svg class="flow" role="img"></svg><p class="note">Width shows mean absolute SHAP value, in ${item.unit}.</p>` : empty('Feature importance is not available for this model.')}</div>
    <div class="verdict">${p ? `
      <div><p class="muted">Selected Model, 2026 retrospective</p><p class="big${p.passed ? '' : ' fail'}">${p.passed ? p.reduction + '% lower' : 'No gain'}</p><p>${p.claim}</p></div>
      <div class="pair"><span>${p.model}</span><span>${p.score}${errorUnit(p)}</span><i style="width:${p.score_value / max * 100}%"></i><span>${p.base}</span><span>${p.base_score}${errorUnit(p)}</span><i class="base" style="width:${p.base_value / max * 100}%"></i></div>
      ${also}${key === 'rain' ? '<p class="note fail">Rain forecasts are experimental and never raise an alert.</p>' : ''}
      <p class="note">${D.past.note}</p>` : empty('No retrospective result for this forecast.')}
    </div></div>`;
  if (item) flow($('#intel .flow'), item);
}

function liveScores() {
  const s = D.scores;
  if (!s) return empty('Live scores could not be read just now.');
  const why = 'Reference values (ERA5 and CAMS) are published days after the forecast hour, so scores appear here automatically, later than the forecasts.';
  if (!s.rows.length) return empty(`No live scores yet. ${why}`);
  const versions = new Set(s.rows.map(r => r.version));
  return table(['Forecast', 'Model version', 'Measure', 'Model error', 'Error of the value 24 h earlier', 'Error Reduction vs Baseline', 'Hours compared'],
    s.rows.map(r => [r.metric, r.version, r.measure, r.model + unitAfter(r.unit), r.baseline + unitAfter(r.unit),
      r.reduction === null ? 'n/a' : !r.better ? '<span class="fail">Baseline Outperformed Model</span>' : r.reduction ? `${r.reduction}%` : 'Under 1%',
      r.hours < 24 ? `${r.hours}, a small sample` : r.hours]))
    + `<p class="note">Lower error is better. Compared with ERA5 and CAMS values, not station measurements. These are live forecasts, separate from the 2026 retrospective.${versions.size > 1 ? ' Each model version is scored on its own forecasts.' : ''}</p>`
    + (s.waiting.length ? `<p class="note">No score yet: ${s.waiting.join(', ')}. ${why}</p>` : '');
}

function models() {
  const past = D.past.rows;
  return `<div class="wrap">
    <div class="title"><h1>Model Intelligence</h1><p>Random Forest, LSTM and SARIMAX models were compared with simple baseline methods, and one was selected for each forecast. Choose a row to inspect it.</p></div>
    <section class="block"><h2>Live Model Performance</h2>${liveScores()}</section>
    <section class="block"><div class="head"><div><h2>2026 Retrospective Evaluation</h2><p class="note">Past data that had already been inspected. It is not a test on new data.</p></div><span class="muted">Lower error is better</span></div>
      <h3>Model Performance Comparison</h3>
      <table class="ledger cards"><tr class="h"><th>Forecast</th><th>Selected Model</th><th class="n">Model Error</th><th>Baseline Model</th><th class="n">Baseline Error</th><th>Model above, baseline below</th><th class="n">Error Reduction vs Baseline</th></tr>
      ${past.map(p => { const max = Math.max(p.score_value, p.base_value); return `<tr data-row="${GROUP[p.key] || p.key}"><td data-l="Forecast"><button type="button">${p.metric}</button></td><td data-l="Selected Model">${p.model}</td><td class="n" data-l="Model Error">${p.score}${errorUnit(p)}</td><td data-l="Baseline Model">${p.base}</td><td class="n" data-l="Baseline Error">${p.base_score}${errorUnit(p)}</td><td data-l="Compared"><div class="pair" aria-hidden="true"><i style="width:${p.score_value / max * 100}%"></i><i class="base" style="width:${p.base_value / max * 100}%"></i></div></td><td class="n" data-l="Error Reduction">${p.passed ? p.reduction + '%' : '<span class="fail">Baseline Outperformed Model</span>'}</td></tr>`; }).join('')}</table>
      <dl class="metric-help"><div><dt>MAE</dt><dd>Mean absolute error: the average miss, in the unit of the forecast.</dd></div><div><dt>RMSE</dt><dd>Root mean squared error: like MAE, but large misses count more.</dd></div><div><dt>Brier score</dt><dd>Mean squared error of a probability, from 0 (perfect) to 1.</dd></div></dl>
      <p class="note">${D.past.note}</p></section>
    <section class="block" id="chosen"><h2 id="chosen-h"></h2><div id="intel"></div></section>
  </div>`;
}

function mountModels() {
  const show = () => {
    $('#chosen-h').textContent = `${M[state.m].n} model in detail`;
    showIntel(state.m);
    $$('.ledger tr[data-row]').forEach(r => r.setAttribute('aria-selected', r.dataset.row === state.m));
  };
  $('#main').addEventListener('click', e => {
    const r = e.target.closest('tr[data-row]'); if (r) { state.m = r.dataset.row; state.part = 0; show(); }
    const c = e.target.closest('[data-part]'); if (c) { state.part = +c.dataset.part; showIntel(state.m); }
  });
  return show;
}
