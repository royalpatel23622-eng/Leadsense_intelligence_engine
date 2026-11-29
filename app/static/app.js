/* WebSignal dashboard. All website-derived text is escaped with esc() before it touches innerHTML. */
const $ = (s, r = document) => r.querySelector(s);
const main = $('#main');
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtDate = (iso) => iso ? new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : '-';
const ACR = { seo: 'SEO', ux: 'UX', cms: 'CMS', crm: 'CRM' };
const label = (s) => ACR[s] || String(s || '').replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
let pollTimer = null;

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
  let body = null;
  try { body = await res.json(); } catch (e) { /* non-JSON */ }
  if (!res.ok) throw new Error((body && (body.detail && (typeof body.detail === 'string' ? body.detail : body.detail[0]?.msg))) || `Request failed (${res.status})`);
  return body;
}
const loading = (t = 'Loading...') => `<div class="empty"><span class="spin"></span><p>${esc(t)}</p></div>`;
const errorBox = (m) => `<div class="msg err" role="alert">${esc(m)}</div>`;
const sevChip = (s) => `<span class="chip ${esc(s)}">${esc(s)}</span>`;
const statusChip = (s) => `<span class="chip ${esc(s)}">${esc(s)}</span>`;
const scoreText = (v) => v == null ? '-' : Number(v).toFixed(0);

/* ---------- system status ---------- */
async function loadSys() {
  const box = $('#sys');
  try {
    const [ai, h] = await Promise.all([api('/api/ai/status'), api('/api/health')]);
    box.innerHTML = `
      <div class="row"><span class="dot ${ai.ready ? 'ok' : 'bad'}"></span><div><b>AI: ${ai.ready ? 'ready' : 'not available'}</b><br>${esc(ai.provider)}${ai.model ? ' / ' + esc(ai.model) : ''}${ai.ready ? '' : '<br>' + esc(ai.message || '')}</div></div>
      <div class="row"><span class="dot ${h.browser_analysis ? 'ok' : ''}"></span><div>Browser analysis: ${h.browser_analysis ? 'on' : 'off'}</div></div>`;
    box.title = (ai.setup_instructions || []).join('\n');
  } catch (e) { box.innerHTML = '<div class="row"><span class="dot bad"></span><div>Backend unreachable</div></div>'; }
}

/* ---------- views ---------- */
async function dashboard() {
  main.innerHTML = `<h1>Dashboard</h1><p class="lede">Real results from the scans you have run. Nothing here is demo data.</p>${loading()}`;
  try {
    const s = await api('/api/stats');
    const stat = (n, l) => `<div class="card stat"><div class="n">${esc(n)}</div><div class="l">${esc(l)}</div></div>`;
    main.innerHTML = `<h1>Dashboard</h1><p class="lede">Real results from the scans you have run. Nothing here is demo data.</p>
      <div class="grid stats">${stat(s.websites_scanned, 'Websites scanned')}${stat(s.total_signals, 'Signals detected')}${stat(s.total_opportunities, 'Opportunities identified')}${stat(s.high_priority_opportunities, 'High-priority (80+)')}</div>
      <p class="hint">${esc(s.basis)}</p>
      <h2>Recent scans</h2><div class="card">${scanTable(s.recent_scans, true)}</div>`;
    bindRows();
  } catch (e) { main.innerHTML = `<h1>Dashboard</h1>${errorBox(e.message)}`; }
}

function scanTable(items, compact = false) {
  if (!items.length) return `<div class="empty"><h3>No scans yet</h3><p>Run your first scan to see findings and opportunities.</p><a class="btn primary" href="#/scan">Start a scan</a></div>`;
  return `<div class="scroll"><table><thead><tr><th>Website</th><th>Scanned</th><th>Status</th><th>Signals</th><th>Opp. score</th>${compact ? '' : '<th></th>'}</tr></thead><tbody>
    ${items.map((s) => `<tr class="link" data-href="#/report/${esc(s.id)}"><td><b>${esc(s.domain)}</b></td><td>${esc(fmtDate(s.created_at))}</td><td>${statusChip(s.status)}</td>
      <td>${s.status === 'completed' ? esc(s.total_signals) : '-'}</td><td class="score">${s.status === 'completed' ? scoreText(s.overall_score) : '-'}</td>
      ${compact ? '' : `<td><button class="btn small" data-del="${esc(s.id)}" ${['queued', 'running'].includes(s.status) ? 'disabled' : ''}>Delete</button></td>`}</tr>`).join('')}</tbody></table></div>`;
}
function bindRows() {
  document.querySelectorAll('tr.link').forEach((tr) => tr.addEventListener('click', (e) => { if (!e.target.closest('button')) location.hash = tr.dataset.href; }));
}

async function history() {
  main.innerHTML = `<h1>Scan history</h1><p class="lede">Every saved scan. Open one to see its full report.</p>${loading()}`;
  try {
    const { items } = await api('/api/scans?limit=100');
    main.innerHTML = `<h1>Scan history</h1><p class="lede">Every saved scan. Open one to see its full report.</p><div class="card">${scanTable(items)}</div>`;
    bindRows();
    document.querySelectorAll('[data-del]').forEach((b) => b.addEventListener('click', async () => {
      if (!confirm('Delete this scan and its report?')) return;
      try { await api(`/api/scans/${b.dataset.del}`, { method: 'DELETE' }); history(); } catch (e) { alert(e.message); }
    }));
  } catch (e) { main.innerHTML = `<h1>Scan history</h1>${errorBox(e.message)}`; }
}

function newScan() {
  main.innerHTML = `<h1>New scan</h1><p class="lede">Enter a public website. The scanner reads up to 10 pages, respects robots.txt, and never contacts private networks.</p>
    <div class="card"><form id="f" class="formrow" novalidate><input id="u" type="text" inputmode="url" autocomplete="off" placeholder="https://example.com" aria-label="Website URL" required>
    <select id="mp" class="sel" aria-label="Pages to scan"><option value="5">5 pages</option><option value="10" selected>10 pages</option><option value="20">20 pages</option></select>
    <button class="btn primary" id="go" type="submit">Start scan</button></form>
    <p class="hint">Only scan sites you are allowed to analyse. Findings are evidence-based; nothing is guessed.</p><div id="out"></div></div>`;
  $('#f').addEventListener('submit', async (e) => {
    e.preventDefault();
    const url = $('#u').value.trim();
    if (!url) { $('#out').innerHTML = errorBox('Please enter a website URL.'); return; }
    $('#go').disabled = true;
    $('#out').innerHTML = loading('Starting scan...');
    try {
      const r = await api('/api/scans', { method: 'POST', body: JSON.stringify({ url, max_pages: Number($('#mp').value) }) });
      trackScan(r.id);
    } catch (err) { $('#out').innerHTML = errorBox(err.message); $('#go').disabled = false; }
  });
}

function trackScan(id) {
  let lastLog = 0;
  $('#out').innerHTML = `<div class="progress"><div class="top"><span id="st"><span class="spin"></span> Queued</span><span id="pc">0%</span></div><div class="bar"><i id="pb" style="width:2%"></i></div><div class="log" id="log" aria-live="polite"></div><div id="done"><button class="btn small" id="cancel" style="margin-top:12px">Cancel scan</button></div></div>`;
  $('#cancel').addEventListener('click', async () => { $('#cancel').disabled = true; try { await api(`/api/scans/${id}/cancel`, { method: 'POST' }); } catch (e) { $('#cancel').disabled = false; alert(e.message); } });
  clearInterval(pollTimer);
  const tick = async () => {
    try {
      const [s, logs] = await Promise.all([api(`/api/scans/${id}`), api(`/api/scans/${id}/logs?after=${lastLog}`)]);
      const log = $('#log'); if (!log) { clearInterval(pollTimer); return; }
      logs.items.forEach((l) => { lastLog = l.id; log.insertAdjacentHTML('beforeend', `<div class="${esc(l.level)}">${esc(l.message)}</div>`); log.scrollTop = log.scrollHeight; });
      $('#pb').style.width = s.progress + '%'; $('#pc').textContent = s.progress + '%';
      if (['queued', 'running'].includes(s.status)) { $('#st').innerHTML = `<span class="spin"></span> ${esc(label(s.stage))}: ${esc(s.status_message || '')}`; return; }
      clearInterval(pollTimer);
      if (s.status === 'completed') { $('#st').textContent = 'Complete'; $('#done').innerHTML = `<div class="msg ok">Scan complete: ${s.pages_scanned} pages, ${s.total_signals} signals, ${s.total_opportunities} opportunities.</div><p><a class="btn primary" href="#/report/${esc(id)}">Open report</a></p>`; }
      else if (s.status === 'cancelled') { $('#st').textContent = 'Cancelled'; $('#done').innerHTML = `<div class="msg info">Scan cancelled.</div><p><a class="btn" href="#/scan" onclick="setTimeout(()=>location.reload(),50)">Start another</a></p>`; }
      else if (s.status === 'blocked') { $('#st').textContent = 'Blocked'; $('#done').innerHTML = `<div class="msg warn">${esc(s.error)}</div><p><a class="btn" href="#/report/${esc(id)}">View partial report</a></p>`; }
      else { $('#st').textContent = 'Failed'; $('#done').innerHTML = errorBox(s.error || 'The scan failed.') + `<p><button class="btn" onclick="location.hash='#/scan';location.reload()">Try another URL</button></p>`; }
      $('#go') && ($('#go').disabled = false);
    } catch (e) { clearInterval(pollTimer); $('#done').innerHTML = errorBox(e.message); }
  };
  tick(); pollTimer = setInterval(tick, 1200);
}

/* ---------- report ---------- */
async function report(id) {
  main.innerHTML = loading('Loading report...');
  try {
    const [data, cmp] = await Promise.all([api(`/api/scans/${id}/report`), api(`/api/scans/${id}/compare`).catch(() => ({ previous: null }))]);
    renderReport(id, data.scan, data.report, cmp);
  } catch (e) {
    try {
      const s = await api(`/api/scans/${id}`);
      if (['queued', 'running'].includes(s.status)) { main.innerHTML = `<h1>${esc(s.domain)}</h1><p class="lede">This scan is still running.</p><div id="out" class="card"></div>`; trackScan(id); return; }
      main.innerHTML = `<h1>${esc(s.domain)}</h1>${errorBox(s.error || e.message)}<p><a class="btn" href="#/history">Back to history</a></p>`;
    } catch (e2) { main.innerHTML = errorBox(e2.message); }
  }
}

function renderReport(id, scan, r, cmp) {
  const ov = r.overview, h = r.technical_health;
  main.innerHTML = `
    <div class="rhead"><div><h1>${esc(ov.domain)}</h1><div class="meta">${esc(ov.final_url || ov.input_url)} &middot; scanned ${esc(fmtDate(scan.finished_at))} &middot; ${r.pages_scanned.length} page(s)</div></div>
      <div class="actions"><a class="btn" href="/api/scans/${esc(id)}/report.json">Export JSON</a><a class="btn" href="/api/scans/${esc(id)}/report.pdf">Download PDF</a></div></div>
    ${ov.status_note ? `<div class="msg warn">${esc(ov.status_note)}</div>` : ''}
    <div class="card hero"><div><div class="bigscore">${scoreText(ov.overall_opportunity_score)}<small> / 100</small></div><div class="meta">Opportunity score</div></div>
      <div><div class="health">${Object.entries(h.categories).map(([k, v]) => `<div><div class="h">${esc(label(k))} health</div><div class="v">${v.score}</div><div class="bar"><i style="width:${v.score}%"></i></div></div>`).join('')}</div>
      <p class="hint">${esc(ov.overall_score_method)} Health is a heuristic: ${esc(h.method)}</p></div></div>
    ${compareCard(cmp)}
    <p style="margin-top:16px">${esc(ov.summary || '')}</p>
    <div class="tabs" role="tablist" id="tabs"></div><div id="panel" style="padding-top:18px"></div>`;
  const nFeat = ((r.feature_suggestions || {}).rule_based || []).length + ((((r.feature_suggestions || {}).ai || {}).ideas) || []).length;
  const tabs = [['opps', `Opportunities (${r.opportunities.length})`], ['site', 'On the site'], ['findings', `Findings (${r.signals.filter((s) => s.finding_type !== 'observation').length})`], ['feat', `Feature ideas (${nFeat})`], ['tech', 'Technology'], ['perf', 'Performance'], ['pages', `Pages (${r.pages_scanned.length})`], ['ai', 'AI analysis'], ['lim', 'Limitations']];
  const views = { opps: () => oppsView(r), site: () => siteView(r), feat: () => featView(r, id), findings: () => findingsView(r), tech: () => techView(r), perf: () => perfView(r), pages: () => pagesView(r), ai: () => aiView(r, id), lim: () => limView(r) };
  const show = (k) => {
    document.querySelectorAll('.tab').forEach((t) => { t.classList.toggle('on', t.dataset.k === k); t.setAttribute('aria-selected', t.dataset.k === k); });
    $('#panel').innerHTML = views[k](); if (k === 'ai' || k === 'feat') bindAI(id); if (k === 'site') bindSite(r);
  };
  $('#tabs').innerHTML = tabs.map(([k, n]) => `<button class="tab" role="tab" data-k="${k}">${esc(n)}</button>`).join('');
  document.querySelectorAll('.tab').forEach((t) => t.addEventListener('click', () => show(t.dataset.k)));
  show('opps');
}

const DIM_NAMES = { problem_severity: 'Problem severity', evidence_confidence: 'Evidence confidence', service_relevance: 'Service relevance', scope_of_impact: 'Scope of impact' };
function oppsView(r) {
  if (!r.opportunities.length) return `<div class="card empty"><h3>No opportunities identified</h3><p>No evidence-backed service opportunities were found for the scanned pages.</p></div>`;
  return r.opportunities.map((o) => {
    const dims = Object.entries(o.score_dimensions);
    const colors = ['var(--d1)', 'var(--d2)', 'var(--d3)', 'var(--d4)'];
    const ai = o.ai_notes;
    return `<article class="card opp"><div class="head"><div><div class="rank">#${o.rank} &middot; ${esc(o.tier)}</div><h3 style="font-size:1.15rem;margin-top:4px">${esc(o.title)}</h3><div class="meta">Service: ${esc(o.service)}</div></div>
      <div class="big">${scoreText(o.score)}<small>of 100</small></div></div>
      <div class="stack" role="img" aria-label="Score composition">${dims.map(([k, d], i) => `<i style="width:${d.weighted}%;background:${colors[i]}" title="${esc(DIM_NAMES[k])}: ${d.weighted}"></i>`).join('')}</div>
      <div class="legend">${dims.map(([k, d], i) => `<span><b style="background:${colors[i]}"></b>${esc(DIM_NAMES[k])} ${d.value.toFixed(0)} &times; ${Math.round(d.weight * 100)}%</span>`).join('')}</div>
      <div class="ladder">
        <div class="rung c"><span class="k">Confirmed technical problem</span>${esc(o.confirmed_problem)}</div>
        <div class="rung i"><span class="k">Inferred business implication</span>${esc(o.inferred_implication)}</div>
        <div class="rung p"><span class="k">Potential commercial opportunity</span>${esc(o.potential_opportunity)} <span class="meta">${esc(o.why_service)}</span></div>
        <div class="rung u"><span class="k">Purchasing intent</span>${esc(o.purchase_intent)}</div></div>
      <details><summary>Evidence (${o.evidence.length})</summary><div class="in">${o.evidence.map((e) => `<div class="ev"><div>${sevChip(e.severity)} <span class="chip neutral">${esc(label(e.finding_type))}</span> <b>${esc(e.signal_id)}</b> ${esc(e.title)} <span class="meta">(confidence ${esc(e.confidence)})</span></div><div>${esc(e.observation)}</div><div class="u">${esc(e.url || '')}</div></div>`).join('')}</div></details>
      <details><summary>How this score was calculated</summary><div class="in">${dims.map(([k, d]) => `<p><b>${esc(DIM_NAMES[k])}: ${d.value.toFixed(1)}</b> &times; ${d.weight} = ${d.weighted}<br><span class="meta">${esc(d.explanation)}</span></p>`).join('')}<p class="meta">Deterministic formula; no AI is involved. This rates evidence quality and service fit, not the chance the owner will buy.</p></div></details>
      <details><summary>Suggested outreach angle</summary><div class="in"><p>${esc(o.outreach_angle)}</p>${ai && ai.outreach_angle ? `<p><span class="chip neutral">AI suggestion</span> ${esc(ai.outreach_angle)}</p>` : ''}</div></details>
      ${ai ? `<details open><summary>AI interpretation</summary><div class="in"><p>${esc(ai.interpretation)}</p>${(ai.recommended_next_steps || []).length ? `<ul class="ul">${ai.recommended_next_steps.map((s) => `<li>${esc(s)}</li>`).join('')}</ul>` : ''}</div></details>` : ''}
      </article>`;
  }).join('') + (r.recommended_services.length ? `<h2>Recommended services</h2><div class="card"><ul class="ul">${r.recommended_services.map((s) => `<li><b>${esc(s.service)}</b> (score ${scoreText(s.score)}): ${esc(s.what)}</li>`).join('')}</ul></div>` : '');
}

function sigRow(s) {
  const ex = s.evidence.examples || [];
  return `<div class="sig"><div class="t"><span class="id">${esc(s.signal_id)}</span>${sevChip(s.severity)}<span class="chip neutral">${esc(label(s.finding_type))}</span><b>${esc(s.title)}</b><span class="meta">confidence ${esc(s.confidence)} &middot; ${s.scope === 'site' ? 'site-wide' : esc(s.affected_pages) + ' page(s)'}</span></div>
    <p>${esc(s.description)}</p>
    <details><summary>Evidence</summary><div class="in"><div class="ev"><div>${esc(s.evidence.observation)}</div><div class="u">${esc(s.evidence.url || '')}</div></div>
    ${ex.slice(1).map((e) => `<div class="ev"><div>${esc(e.observation)}</div><div class="u">${esc(e.url || '')}</div></div>`).join('')}
    ${(s.evidence.elements || []).map((e) => `<div class="ev"><div class="meta">${esc(e.label)} (${esc(e.device)}, ${esc(e.page)})</div><code class="snip">${esc(e.snippet)}</code></div>`).join('')}</div></details></div>`;
}
function findingsView(r) {
  const cats = [['technical', 'Technical'], ['seo', 'SEO'], ['performance', 'Performance'], ['ux', 'UX'], ['conversion', 'Conversion']];
  const html = cats.map(([k, name]) => {
    const f = r.findings[k]; const all = [...f.confirmed_issues, ...f.possible_recommendations];
    return `<h2 style="margin-top:20px">${name} <span class="meta">${f.confirmed_issues.length} confirmed &middot; ${f.possible_recommendations.length} possible</span></h2><div class="card">${all.length ? all.map(sigRow).join('') : '<p class="meta">Nothing flagged in this category.</p>'}</div>`;
  }).join('');
  return `<p class="hint" style="margin-top:0">Confirmed issues were observed directly. Possible recommendations are heuristics and are not treated as defects.</p>${html}`;
}
function techView(r) {
  const t = r.technology.by_category;
  const names = { cms: 'CMS / platform', ecommerce: 'E-commerce & payments', booking: 'Booking', chat: 'Chat & messaging', crm: 'CRM & marketing automation', analytics: 'Analytics', pixel: 'Marketing pixels', forms: 'Forms' };
  const rows = Object.keys(names).map((k) => `<div><h3>${names[k]}</h3>${t[k] ? `<div class="tech">${t[k].map((x) => `<span class="chip ok" title="${esc(x.evidence)}">${esc(x.name)}</span>`).join('')}</div>` : '<span class="meta">None detected</span>'}</div>`).join('');
  return `<div class="card grid two">${rows}</div><p class="hint">Detected from public HTML, headers and scripts. "None detected" does not prove a tool is absent; it may run server-side or on unscanned pages.</p>`;
}
function perfView(r) {
  const p = r.performance_measurements;
  const http = p.http_fetch;
  return `<div class="msg info">${esc(p.core_web_vitals)}</div>
    <h2>HTTP fetch timings <span class="chip neutral">approximate</span></h2><div class="card"><p class="meta">${esc(http.note)}</p>${http.pages.length ? `<div class="scroll"><table><thead><tr><th>Page</th><th>Fetch ms</th><th>First byte ms</th><th>HTML KB</th></tr></thead><tbody>${http.pages.map((x) => `<tr><td>${esc(x.url)}</td><td>${esc(x.fetch_ms)}</td><td>${esc(x.first_byte_ms ?? '-')}</td><td>${esc(x.html_kb)}</td></tr>`).join('')}</tbody></table></div>` : '<p class="meta">No timings.</p>'}</div>
    <h2>Browser measurements <span class="chip neutral">headless Chromium, not Lighthouse</span></h2><div class="card">${p.browser.length ? p.browser.map((b) => b.error ? `<p class="meta">${esc(b.url)}: ${esc(b.error)}</p>` : `<dl class="kv"><dt>Page</dt><dd>${esc(b.url)}</dd><dt>Load event</dt><dd>${esc(b.load_event_ms ?? '-')} ms</dd><dt>DOM content loaded</dt><dd>${esc(b.dom_content_loaded_ms ?? '-')} ms</dd><dt>First contentful paint</dt><dd>${esc(b.first_contentful_paint_ms ?? '-')} ms</dd><dt>Requests</dt><dd>${esc(b.requests)}</dd><dt>Transferred</dt><dd>${esc(b.transfer_mb)} MB (JS ${esc(b.js_mb)} MB, images ${esc(b.image_mb)} MB)${b.sizes_partial ? ' <span class="meta">(some cross-origin sizes unavailable)</span>' : ''}</dd><dt>Mobile overflow</dt><dd>${b.mobile_horizontal_overflow == null ? 'not tested' : (b.mobile_horizontal_overflow ? 'Yes: wider than a 390px screen' : 'No')}</dd></dl>`).join('<hr style="border:0;border-top:1px solid var(--rule)">') : `<p class="meta">${esc(p.browser_note || 'No browser measurements.')}</p>`}</div>
    <h2>Lighthouse</h2><div class="card">${p.lighthouse ? `<dl class="kv"><dt>Performance</dt><dd>${esc(p.lighthouse.performance_score)}/100 (Lighthouse ${esc(p.lighthouse.version)})</dd><dt>LCP</dt><dd>${esc(Math.round(p.lighthouse.lcp_ms))} ms</dd><dt>TBT</dt><dd>${esc(Math.round(p.lighthouse.tbt_ms))} ms</dd><dt>CLS</dt><dd>${esc(p.lighthouse.cls)}</dd></dl>` : `<p class="meta">${esc(p.lighthouse_note)}</p>`}</div>`;
}
function pagesView(r) {
  return `<div class="card scroll"><table><thead><tr><th>URL</th><th>Type</th><th>Status</th><th>Title</th><th>Words</th><th>ms</th></tr></thead><tbody>${r.pages_scanned.map((p) => `<tr><td style="word-break:break-all">${esc(p.url)}</td><td>${esc(p.type)}</td><td>${p.status ? `<span class="chip ${p.status < 400 ? 'ok' : 'failed'}">${esc(p.status)}</span>` : esc(p.error || '-')}</td><td>${esc(p.title || '')}</td><td>${esc(p.words)}</td><td>${esc(p.load_ms ?? '-')}</td></tr>`).join('')}</tbody></table></div>
    <div class="card" style="margin-top:14px"><dl class="kv"><dt>robots.txt</dt><dd>${r.overview.robots_txt.found ? 'found' : 'not found'}${r.overview.robots_txt.issues.length ? ' &middot; ' + esc(r.overview.robots_txt.issues.join('; ')) : ''}</dd><dt>sitemap.xml</dt><dd>${r.overview.sitemap.found ? r.overview.sitemap.urls_listed + ' URLs listed' : 'not found'}</dd></dl></div>`;
}
function aiView(r, id) {
  const ai = r.ai_analysis, a = ai.analysis;
  const head = `<div class="card" style="margin-bottom:14px;display:flex;gap:14px;align-items:center;justify-content:space-between;flex-wrap:wrap"><div><b>Status:</b> <span class="chip ${ai.status === 'ok' ? 'ok' : 'blocked'}">${esc(ai.status)}</span> ${ai.model ? `<span class="meta">${esc(ai.provider)} / ${esc(ai.model)}</span>` : ''}</div><button class="btn" id="rerun">Run AI analysis again</button></div><div id="aimsg"></div>`;
  if (!a) return head + `<div class="msg warn">AI interpretation is not available${ai.error ? ': ' + esc(ai.error) : ''}. This report is fully deterministic: all findings, opportunities and scores are unaffected.</div><p class="hint">To enable local AI: install Ollama, run <code>ollama pull &lt;model&gt;</code>, set <code>OLLAMA_MODEL</code> in .env, then click "Run AI analysis again".</p>`;
  return head + `<div class="aibox"><b>Executive summary</b><p style="margin:6px 0 0">${esc(a.executive_summary)}</p></div>
    ${a.signal_groups.length ? `<h2 style="margin-top:8px">Grouped problems</h2><div class="card">${a.signal_groups.map((g) => `<div class="sig"><b>${esc(g.title)}</b><p>${esc(g.underlying_problem)}</p><div class="meta">${g.signal_ids.map(esc).join(', ')}</div></div>`).join('')}</div>` : ''}
    ${a.caveats.length ? `<h2>AI caveats</h2><ul class="ul">${a.caveats.map((c) => `<li>${esc(c)}</li>`).join('')}</ul>` : ''}
    ${(ai.warnings || []).length ? `<details><summary>${ai.warnings.length} unsupported statement(s) removed by safety checks</summary><div class="in">${ai.warnings.map((w) => `<div class="ev">${esc(w)}</div>`).join('')}</div></details>` : ''}
    <p class="hint">AI wording is interpretation only. It cannot create findings or change scores.</p>`;
}
function bindAI(id) {
  const b = $('#rerun'); if (!b) return;
  b.addEventListener('click', async () => {
    b.disabled = true; $('#aimsg').innerHTML = loading('Running AI analysis (can take a minute on a local model)...');
    try { const r = await api(`/api/scans/${id}/ai`, { method: 'POST' }); await report(id); } catch (e) { $('#aimsg').innerHTML = errorBox(e.message); b.disabled = false; }
  });
}
function limView(r) {
  return `<div class="card"><ul class="ul">${r.limitations.map((l) => `<li>${esc(l)}</li>`).join('')}</ul></div>
    <h2>How to read claims</h2><div class="card"><dl class="kv">${Object.entries(r.claim_levels).map(([k, v]) => `<dt>${esc(label(k))}</dt><dd>${esc(v)}</dd>`).join('')}</dl></div>`;
}

/* ---------- router ---------- */
function route() {
  clearInterval(pollTimer);
  const [, a, b] = location.hash.replace(/^#/, '').split('/');
  document.querySelectorAll('nav a').forEach((l) => l.classList.toggle('on', l.dataset.nav === (a === 'report' ? 'history' : (a || 'dashboard'))));
  if (a === 'scan') newScan(); else if (a === 'history') history(); else if (a === 'report' && b) report(b); else dashboard();
  window.scrollTo(0, 0);
}
window.addEventListener('hashchange', route);
loadSys(); route();


/* ---------- v1.1: compare, on-the-site markers, feature ideas ---------- */
function compareCard(c) {
  if (!c || !c.previous) return '';
  const chg = (v, unit = '') => v == null ? '-' : (v > 0 ? '+' : '') + v + unit;
  const list = (t, arr) => arr.length ? `<details><summary>${esc(t)} (${arr.length})</summary><div class="in">${arr.map((x) => `<div class="ev">${sevChip(x.severity)} ${esc(x.title)} ${x.was ? `<span class="meta">(was ${esc(x.was)})</span>` : ''}</div>`).join('')}</div></details>` : '';
  return `<div class="card" style="margin-top:16px"><b>Since the previous scan</b> <span class="meta">(${esc(fmtDate(c.previous.created_at))})</span>
    <div class="health" style="margin-top:8px"><div><div class="h">Fixed</div><div class="v" style="color:var(--ok)">${c.resolved.length}</div></div><div><div class="h">New issues</div><div class="v" style="color:var(--high)">${c.new.length}</div></div>
    <div><div class="h">Worse / better</div><div class="v">${c.worse.length} / ${c.better.length}</div></div><div><div class="h">Opportunity score</div><div class="v">${chg(c.score_change)}</div></div><div><div class="h">Health</div><div class="v">${chg(c.health_change)}</div></div></div>
    ${list('Fixed', c.resolved)}${list('New', c.new)}${list('Got worse', c.worse)}${list('Improved', c.better)}</div>`;
}

let siteSel = 0;
function siteView(r) {
  const v = r.visual || [];
  if (!v.length) return `<div class="card empty"><h3>No annotated screenshots</h3><p>Screenshots need browser analysis (Playwright + Chromium). Run <code>playwright install chromium</code> and make sure USE_BROWSER=true, then scan again.</p></div>`;
  siteSel = Math.min(siteSel, v.length - 1);
  const cur = v[siteSel];
  const pills = v.map((x, i) => `<button class="tab pill ${i === siteSel ? 'on' : ''}" data-v="${i}">${esc(x.device === 'mobile' ? 'Mobile' : 'Desktop')}: ${esc(x.url.replace(/^https?:\/\/[^/]+/, '') || '/')} <span class="meta">(${x.markers.length})</span></button>`).join('');
  const legend = cur.markers.map((m) => `<div class="lg" data-n="${m.n}"><span class="badge ${esc(m.severity)}">${m.n}</span><div><div>${sevChip(m.severity)} <b>${esc(m.title)}</b> <span class="meta">${esc(m.signal_id)}</span></div><div class="meta">${esc(m.label)}</div><code class="snip">${esc(m.snippet)}</code></div></div>`).join('');
  const pageIssues = cur.page_issues.length ? `<h3 style="margin-top:16px">Issues on this page with no single spot</h3>${cur.page_issues.map((p) => `<div class="ev">${sevChip(p.severity)} <b>${esc(p.title)}</b> <span class="meta">${esc(p.signal_id)}</span><div class="meta">${esc(p.observation)}</div></div>`).join('')}` : '';
  return `<p class="hint" style="margin-top:0">Numbered boxes mark the exact elements behind findings. Click a box or a list item to link them. Screenshots are taken by a headless browser at the time of the scan.</p>
    <div class="tabs" style="margin-top:0;margin-bottom:14px">${pills}</div>
    <div class="sitegrid ${cur.device}"><div class="shotwrap"><div class="shot" id="shot" style="aspect-ratio:${cur.width}/${cur.height}"><img src="${esc(cur.image)}" alt="Screenshot of ${esc(cur.url)}" loading="lazy">
      ${cur.markers.map((m) => `<button class="mk ${esc(m.severity)}" data-n="${m.n}" aria-label="Issue ${m.n}: ${esc(m.title)}" title="${esc(m.title)}: ${esc(m.label)}" style="left:${(m.x / cur.width * 100).toFixed(3)}%;top:${(m.y / cur.height * 100).toFixed(3)}%;width:${Math.max(m.w / cur.width * 100, 0.8).toFixed(3)}%;height:${Math.max(m.h / cur.height * 100, 0.6).toFixed(3)}%"><i>${m.n}</i></button>`).join('')}</div>
      ${cur.truncated ? '<p class="hint">Only the top part of this long page is shown.</p>' : ''}</div>
    <div class="card legend-col">${cur.markers.length ? `<h3>${cur.markers.length} marked issue${cur.markers.length === 1 ? '' : 's'}</h3>${legend}` : '<h3>No element-level issues on this view</h3><p class="meta">Nothing in this screenshot could be tied to a specific element.</p>'}${pageIssues}</div></div>`;
}
function bindSite(r) {
  document.querySelectorAll('[data-v]').forEach((b) => b.addEventListener('click', () => { siteSel = +b.dataset.v; $('#panel').innerHTML = siteView(r); bindSite(r); }));
  const on = (n) => { document.querySelectorAll('.mk, .lg').forEach((e) => e.classList.toggle('hot', e.dataset.n === String(n)));
    const lg = document.querySelector(`.lg[data-n="${n}"]`); if (lg) lg.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); };
  document.querySelectorAll('.mk').forEach((m) => m.addEventListener('click', () => on(m.dataset.n)));
  document.querySelectorAll('.lg').forEach((l) => l.addEventListener('click', () => { on(l.dataset.n); const mk = document.querySelector(`.mk[data-n="${l.dataset.n}"]`); if (mk) mk.scrollIntoView({ block: 'center', behavior: 'smooth' }); }));
}

const EFFORT = { S: 'Small effort', M: 'Medium effort', L: 'Large effort' };
function ideaCard(i, ai) {
  return `<article class="card idea"><div class="head"><div><span class="chip ${ai ? 'neutral' : 'ok'}">${ai ? 'AI idea, not a finding' : 'Rule-based suggestion'}</span> <span class="chip neutral">${esc(EFFORT[i.effort] || i.effort)}</span>${i.confidence ? ` <span class="chip neutral">fit: ${esc(i.confidence)}</span>` : ''}</div></div>
    <h3 style="font-size:1.05rem;margin:8px 0 4px">${esc(i.title)}</h3>
    <p style="margin:4px 0"><b>Why it fits this site:</b> ${esc(i.why_it_fits)}</p><p style="margin:4px 0"><b>What to build:</b> ${esc(i.what_to_build)}</p>
    ${i.expected_benefit ? `<p style="margin:4px 0"><b>Possible benefit:</b> ${esc(i.expected_benefit)}</p>` : ''}${i.service ? `<p class="meta" style="margin:4px 0">Service: ${esc(i.service)}</p>` : ''}
    ${(i.related_signal_ids || []).length ? `<p class="meta" style="margin:4px 0">Related findings: ${i.related_signal_ids.map(esc).join(', ')}</p>` : ''}</article>`;
}
function featView(r, id) {
  const b = r.business_profile || {}, inv = r.feature_inventory || {}, fs = r.feature_suggestions || { rule_based: [], ai: null }, ai = fs.ai;
  const profile = `<div class="card"><h3>Business profile (a guess, shown with its evidence)</h3>
    <p style="margin:4px 0">${b.type && b.type !== 'unknown' ? `<b>${esc(b.label)}</b> <span class="meta">confidence ${esc(b.confidence)}</span>` : `<b>${esc(b.label || 'Unknown')}</b> <span class="meta">not enough evidence to suggest rule-based features</span>`}</p>
    ${(b.evidence || []).length ? `<p class="meta" style="margin:4px 0">Matched: ${b.evidence.map(esc).join(', ')}</p>` : ''}</div>`;
  const chips = Object.entries(inv).map(([k, v]) => `<span class="chip ${v.present ? 'ok' : 'neutral'}" title="${esc(v.evidence)}">${v.present ? '&#10003; ' : ''}${esc(v.label)}${v.present ? '' : ': not detected'}</span>`).join(' ');
  const aiBlock = !ai ? '' : ai.status === 'ok' ? (ai.ideas.length ? ai.ideas.map((i) => ideaCard(i, true)).join('') : '<div class="msg info">The model returned no ideas that passed the safety checks.</div>')
    : `<div class="msg warn">AI feature ideas are not available${ai.error ? ': ' + esc(ai.error) : ''}. Rule-based suggestions above are unaffected.</div>`;
  return `${profile}<h2>Features detected on the scanned pages</h2><div class="card"><div class="tech">${chips}</div><p class="hint">"Not detected" means not seen on the scanned pages. It may exist elsewhere or run server-side.</p></div>
    <h2>Rule-based suggestions</h2>${fs.rule_based.length ? fs.rule_based.map((i) => ideaCard(i, false)).join('') : '<div class="card empty"><p>No rule-based suggestions: either the business type was unclear or the common features were already detected.</p></div>'}
    <h2>AI-tailored ideas <span class="chip neutral">ideas, not findings</span></h2>
    <div class="card" style="margin-bottom:14px;display:flex;gap:14px;align-items:center;justify-content:space-between;flex-wrap:wrap"><div class="meta">Generated by ${ai && ai.model ? esc(ai.provider + ' / ' + ai.model) : 'your local model'} from the site's content summary and the findings above. Ideas for features already detected are removed.</div><button class="btn" id="rerun">Generate again</button></div><div id="aimsg"></div>${aiBlock}`;
}
