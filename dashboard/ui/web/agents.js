/* ---------- agents ---------- */
const BADGE = { ok: 'Successful', fallback: 'Rule-based fallback', warn: 'Needs attention', delayed: 'Delayed', waiting: 'Insufficient data', earlier: 'Earlier forecast', unavailable: 'Unavailable' };
const NODE_ICON = { data: 'data', forecast: 'model', alert: 'alert', report: 'report', drift: 'drift' };

function runsBlock() {
  const runs = D.runs;
  if (!runs) return empty('The list of runs could not be read just now.');
  if (!runs.length) return empty('No forecast was saved in the last two days.');
  const top = Math.max(60, ...runs.map(r => r.minutes));
  return `<p class="note">Bar height: minutes from the forecast hour until the run was saved.</p>
    <div class="runs">${[...runs].reverse().map(r => `<div class="${r.complete ? '' : 'partial'}" title="Forecast hour ${r.issued}, saved ${r.saved}, ${r.values} values"><i style="height:${Math.max(3, r.minutes / top * 110)}px"></i>${r.minutes}<br>${r.issued.slice(0, 3)}<br>${r.issued.slice(4)}</div>`).join('')}</div>
    <p class="note">${runs.filter(r => r.complete).length} of ${runs.length} saved runs hold all ${D.expected_values} values (8 outputs for 24 hours). Hours without a saved run are not drawn.</p>
    ${fold('runs', 'Every run', table(['Forecast hour (PKT)', 'Saved (PKT)', 'Values saved'], runs.map(r => [r.issued, r.saved, r.complete ? r.values : `<span class="fail">${r.values}, partial</span>`])))}`;
}

function changesBlock() {
  if (!D.changes) return empty('Alerts could not be read just now.');
  if (!D.changes.length) return empty('No alert was issued in the last 8 days.');
  return table(['Time (PKT)', 'Change', 'Alert', 'For', 'Severity'], D.changes.map(a => [a.time, a.change, a.alert, a.audience, a.severity]))
    + '<p class="note">Alerts are shown here only. Nothing is sent to anyone yet.</p>';
}

function callsList() {
  const calls = state.failedOnly ? D.calls.filter(c => c.status !== 'ok') : D.calls;
  if (!calls.length) return empty(state.failedOnly ? 'No call failed or was rejected.' : 'No LLM call in the last 8 days. Alerts and reports use fixed text until the LLM is used.');
  return calls.map(c => fold(`call-${D.calls.indexOf(c)}`, `${c.agent}, ${c.time}: <span class="${c.status === 'ok' ? '' : 'fail'}">&nbsp;${c.status === 'ok' ? 'successful' : c.status}</span>`,
    `<dl class="kv"><dt>Model</dt><dd class="mono">${c.model}</dd><dt>Took</dt><dd>${c.latency_ms} ms</dd>${c.problem ? `<dt>Problem</dt><dd>${c.problem}</dd>` : ''}</dl>`
    + (c.prompt === null ? '<p class="note">Only the newest calls keep their text on this page.</p>'
      : `<h3>Prompt</h3><pre tabindex="0">${c.prompt}</pre><h3>Response</h3><pre tabindex="0">${c.response || '(none)'}</pre>`))).join('');
}

function callsBlock() {
  if (!D.calls) return empty('The LLM call log could not be read just now.');
  const failed = D.calls.filter(c => c.status !== 'ok').length;
  return `<p class="note">${D.calls.length} ${D.calls.length === 1 ? 'call' : 'calls'} in the last 8 days (at most the newest 100), ${failed} failed or rejected. A rejected draft is replaced by fixed wording.</p>
    ${D.calls.length ? `<label class="check"><input type="checkbox" id="failed-only"${state.failedOnly ? ' checked' : ''}>Only failed or rejected</label>` : ''}<div id="calls">${callsList()}</div>`;
}

function driftBlock() {
  const d = D.drift;
  if (!d) return empty('The drift checks could not be read just now.');
  if (!d.rows.length) return empty('No drift check was saved in the last three weeks.');
  const types = [...new Set(d.rows.map(r => r.type))], signals = [...new Set(d.rows.map(r => r.signal))];
  const cell = (s, t) => {
    const r = d.rows.find(x => x.signal === s && x.type === t);
    if (!r) return '<span class="wait">Not checked</span>';
    if (r.status === 'ok') return `<span class="ok">${icon('check')}${r.label}</span>`;
    return `<span class="wait ${r.status === 'breach' ? 'breach' : ''}">${icon(r.status === 'breach' ? 'alert' : 'wait')}${r.label}</span>`;
  };
  return `<p class="note">Drift means the inputs or errors have moved away from what the model learned from. Of ${d.rows.length} checks: ${d.summary}. A check awaiting data has not failed.</p>
    <div class="scroll"><table class="grid-drift cards"><tr class="h"><th>Signal</th>${types.map(t => `<th>${t}</th>`).join('')}</tr>${signals.map(s => `<tr><td data-l="Signal"><b>${s}</b></td>${types.map(t => `<td data-l="${t}"${d.rows.some(x => x.signal === s && x.type === t) ? '' : ' class="none"'}>${cell(s, t)}</td>`).join('')}</tr>`).join('')}</table></div>
    ${fold('drift', 'Scores, limits and samples', table(['Signal', 'Check', 'Result', 'Score', 'Limit', 'Samples', 'Action', 'Checked (PKT)'], d.rows.map(r => [r.signal, r.type, r.label, r.score ?? 'n/a', r.limit ?? 'n/a', r.samples, r.action, r.checked])))}`;
}

function agents() {
  return `<div class="wrap">
    <div class="title"><h1>Agent Operations</h1><p>After each hourly data update, four agents forecast, check for hazards, write a report and watch for drift. Choose a step to see where it stands.</p></div>
    <div class="pipe">${D.agents.map(a => `<button type="button" class="node s-${a.state}" data-node="${a.id}" aria-pressed="false">${icon(NODE_ICON[a.id])}<b>${a.title}</b><span>${a.summary}</span><span class="badge s-${a.state}">${BADGE[a.state]}</span></button>`).join('')}</div>
    <div class="detail" id="detail" aria-live="polite"></div>
    <section class="block"><h2>Forecast Execution History</h2>${runsBlock()}</section>
    <section class="block duo">
      <div><h2>Generated Alerts</h2>${changesBlock()}</div>
      <div><h2>LLM Activity</h2>${callsBlock()}</div>
    </section>
    <section class="block"><h2>Drift Monitor</h2>${driftBlock()}</section>
  </div>`;
}

function mountAgents() {
  const show = () => {
    const a = D.agents.find(x => x.id === state.node) || D.agents[1];
    $('#detail').innerHTML = `<h3>${a.title}: ${BADGE[a.state]}</h3><p>${a.detail}</p>`;
    press('node', a.id);
  };
  $('#main').addEventListener('click', e => { const b = e.target.closest('[data-node]'); if (b) { state.node = b.dataset.node; show(); } });
  $('#main').addEventListener('change', e => { if (e.target.id === 'failed-only') { state.failedOnly = e.target.checked; $('#calls').innerHTML = callsList(); } });
  return show;
}
