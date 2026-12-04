// AquaGuard X · 前端 v0.2（接口与 v0.1 完全一致：/api/config、/api/analyze）
const el = id => document.getElementById(id);
const state = { config: null, data: null, selected: 'observe', runs: 0, probe: null, view: '3d', fresh: false };
const fmt = (x, n = 1) => Number(x ?? 0).toFixed(n);
const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const SVGNS = 'http://www.w3.org/2000/svg';

/* ---------- 颜色：按流量在深蓝到浅冰蓝之间插值 ---------- */
const RAMP = [[43, 54, 64], [130, 160, 180], [230, 245, 255]];
function flowColor(t) {
  t = Math.max(0, Math.min(1, t));
  const seg = t < .5 ? 0 : 1, k = t < .5 ? t / .5 : (t - .5) / .5;
  const a = RAMP[seg], b = RAMP[seg + 1];
  return `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * k)).join(',')})`;
}

/* ---------- 初始化 ---------- */
function syncRange(id, labelId, unit) {
  const r = el(id), p = (r.value - r.min) / (r.max - r.min) * 100;
  r.style.setProperty('--p', p + '%');
  el(labelId).textContent = r.value + unit;
}
function init() {
  for (const [id, lid, u] of [['leak', 'leakLabel', ' L/s'], ['head', 'headLabel', ' m'], ['sensors', 'sensorsLabel', ' 个']]) {
    el(id).addEventListener('input', () => syncRange(id, lid, u));
    el(id).addEventListener('change', run);
    syncRange(id, lid, u);
  }
  el('fault').addEventListener('change', run);
  el('run').onclick = run;
  el('random').onclick = () => {
    const ps = state.config?.pipes || [];
    if (!ps.length) return;
    el('fault').value = ps[Math.floor(Math.random() * ps.length)].id;
    el('leak').value = 5 + Math.floor(Math.random() * 20);
    el('head').value = 50 + Math.floor(Math.random() * 17);
    syncRange('leak', 'leakLabel', ' L/s'); syncRange('head', 'headLabel', ' m');
    run();
  };
  el('view3d').onclick = () => setView('3d');
  el('view2d').onclick = () => setView('2d');
  el('resetView').onclick = () => window.agx3d?.home();
  el('aiForm').addEventListener('submit', e => { e.preventDefault(); askAgent(el('aiInput').value, 'ask'); });
  el('aiDispatch').onclick = () => askAgent('生成抢修处置单', 'dispatch');
  fetch('/api/assistant/status').then(r => r.json()).then(s => {
    const on = s.engine === 'llm';
    el('aiEngine').textContent = on ? `${s.model} 已连接` : '离线规则引擎';
    el('aiEngine').classList.toggle('on', on);
    el('aiEngine').title = on ? `${s.provider}｜${s.base_url}` : '未配置大模型 Key，使用离线规则引擎；在 ai_config.json 填入华为云 MaaS 的 API Key 后自动切换';
    el('aiBar').textContent = on ? `AI：${s.provider}` : 'AI：离线规则引擎';
  }).catch(() => {});
  el('presentBtn').onclick = togglePresent;
  document.addEventListener('keydown', e => {
    if ((e.key === 'f' || e.key === 'F') && !/INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName)) { e.preventDefault(); togglePresent(); }
    if (e.key === 'Escape') { el('viewport').classList.remove('present'); if (window.agx3d?.selected) window.agx3d.select(null); }
  });
  document.addEventListener('fullscreenchange', () => {
    const on = !!document.fullscreenElement;
    el('presentBtn').textContent = on ? '退出全屏' : '全屏演示';
    setTimeout(() => window.agx3d?.resize(), 60);
  });
  el('clock').textContent = new Date().toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' });
  fetch('/api/config').then(r => r.json()).then(c => {
    state.config = c;
    const nm = Object.fromEntries(c.nodes.map(n => [n.id, n.name]));
    el('fault').innerHTML = c.pipes.map(p => `<option value="${p.id}">${p.id}　${esc(nm[p.a])} — ${esc(nm[p.b])}</option>`).join('');
    el('fault').value = c.defaults?.fault || 'P12';
    run();
  });
}

async function run() {
  const btn = el('run');
  btn.disabled = true; btn.classList.add('busy'); btn.textContent = '推演中…';
  try {
    const body = {
      fault: el('fault').value, leak_lps: Number(el('leak').value), source_head: Number(el('head').value),
      sensor_count: Number(el('sensors').value), seed: 17
    };
    const res = await fetch('/api/analyze', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const d = await res.json();
    if (!res.ok) throw Error(d.detail || '求解失败');
    state.data = d; state.selected = 'observe'; state.runs++; state.fresh = true;
    el('runid').textContent = '#' + String(state.runs).padStart(4, '0');
    render();
  } catch (e) {
    el('insight').innerHTML = `<p class="decision-label">推演没有完成</p><p class="why">${esc(e.message)}。请检查参数范围后重新推演；如果本地服务已关闭，请重新运行 start_windows.bat。</p>`;
  } finally {
    btn.disabled = false; btn.classList.remove('busy'); btn.textContent = '开始推演';
  }
}

const RM = matchMedia('(prefers-reduced-motion: reduce)').matches;
function tweenNum(id, to, digits, unit) {
  const node = el(id), from = Number(node.dataset.v ?? to);
  node.dataset.v = to;
  const paint = v => node.innerHTML = `${fmt(v, digits)}<small>${unit}</small>`;
  if (RM || from === to) return paint(to);
  const t0 = performance.now(), dur = 650;
  cancelAnimationFrame(node._raf);
  const step = now => { const k = Math.min(1, (now - t0) / dur), e = 1 - (1 - k) ** 3; paint(from + (to - from) * e); if (k < 1) node._raf = requestAnimationFrame(step); };
  node._raf = requestAnimationFrame(step);
}

function current() {
  const d = state.data;
  const o = d.options.find(o => o.id === state.selected) || d.options[0];
  return { d, o, r: o?.result || d.before };
}

function render() {
  if (!state.data) return;
  const { d, o, r } = current();
  const base = d.healthy.service_pct, diff = r.service_pct - base;
  tweenNum('kpiService', r.service_pct, 1, '%');
  el('kpiServiceSub').innerHTML = `健康基线 ${fmt(base, 1)}%，<span class="${diff < -0.05 ? 'down' : 'up'}">${diff >= 0 ? '+' : ''}${fmt(diff, 1)}</span>`;
  tweenNum('kpiLeak', r.leak_lps, 1, 'L/s');
  el('kpiLeakSub').textContent = r.leak_lps < 0.05 ? '漏点已隔离' : '压力相关漏损';
  tweenNum('kpiPriority', r.weighted_service_pct, 1, '%');
  el('kpiRank').innerHTML = `${fusionRank(d)}<small>/ ${d.pipes.length}</small>`;
  el('modeFlag').textContent = o ? o.name : '故障发生后';
  el('eqError').textContent = `节点水量残差 ${fmt(r.balance_error, 4)} L/s`;
  renderNetwork(r, o);
  if (window.agx3d) window.agx3d.update(d, r, o, state.fresh);
  if (window.agx3d?.selected) showPipeCard(window.agx3d.selected);
  state.fresh = false;
  el('hudRun').textContent = `推演 #${String(state.runs).padStart(4, '0')}　故障 ${d.fault}　漏损 ${fmt(d.leak_lps, 0)} L/s　出厂水头 ${fmt(d.source_head + (o?.boost || 0), 0)} m`;
  renderDecision(o);
  renderRanking();
  renderStrategies();
  renderSensorDesign();
  renderSensors();
  renderGrid(r);
  renderSpectrum();
  renderQuick();
}

/* ---------- 管网图 ---------- */
function renderNetwork(result, o) {
  const d = state.data;
  const nm = Object.fromEntries(d.nodes.map(n => [n.id, n]));
  const pn = Object.fromEntries(result.nodes.map(n => [n.id, n]));
  const flows = result.pipe_flows;
  const qmax = Math.max(1, ...Object.values(flows).map(Math.abs));
  const closed = new Set(o?.closed || []);
  const sensors = new Set(d.sensor_design?.optimized || d.sensors || []);
  const out = [`<defs><pattern id="plot-grid" width="24" height="24" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r="1" fill="rgba(150,190,225,.13)"/></pattern></defs>
    <rect x="-600" y="-400" width="2200" height="1300" fill="url(#plot-grid)" pointer-events="none"/>`];

  for (const p of d.pipes) {
    const a = nm[p.a], b = nm[p.b], q = flows[p.id] ?? 0, mag = Math.abs(q);
    const isClosed = closed.has(p.id), isFault = p.id === d.fault && !isClosed;
    const w = 1.6 + p.diameter * 13;
    const color = isFault ? '' : flowColor(Math.sqrt(mag / qmax));
    const [s, e] = q >= 0 ? [a, b] : [b, a];
    const dur = Math.max(0.7, Math.min(9, 7 / (mag + 0.6)));
    const cls = isClosed ? 'closed' : isFault ? 'fault' : '';
    const title = `${p.id}　${a.name} — ${b.name}\n模拟流量 ${fmt(mag, 2)} L/s　管径 ${Math.round(p.diameter * 1000)} mm　长 ${p.length} m${isClosed ? '\n已关阀隔离' : ''}`;
    out.push(`<g class="pipe ${cls} ${state.probe === p.id ? 'probe' : ''}" data-pipe="${p.id}" tabindex="0" role="button" aria-label="${p.id}，设为故障管段">
      <title>${esc(title)}</title>
      <line class="pipe-casing" x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke-width="${w + 5}"/>
      <line class="pipe-core" x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke-width="${w}" ${color ? `style="stroke:${color}"` : ''}/>
      ${mag > 0.05 && !isClosed ? `<line class="pipe-flow" x1="${s.x}" y1="${s.y}" x2="${e.x}" y2="${e.y}" stroke-width="${Math.max(1.6, w * .55)}" style="--dur:${dur.toFixed(2)}s"/>` : ''}
      <line class="pipe-hit" x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}"/>
    </g>`);
  }

  // 关阀符号：在被隔离管段两端各画一个蝶形阀
  for (const id of closed) {
    const p = d.pipes.find(x => x.id === id); if (!p) continue;
    const a = nm[p.a], b = nm[p.b], ang = Math.atan2(b.y - a.y, b.x - a.x) * 180 / Math.PI;
    for (const t of [.2, .8]) {
      const x = a.x + (b.x - a.x) * t, y = a.y + (b.y - a.y) * t;
      out.push(`<polygon class="valve" points="-7,-5 7,5 7,-5 -7,5" transform="translate(${x.toFixed(1)} ${y.toFixed(1)}) rotate(${ang.toFixed(1)})"/>`);
    }
  }

  // 漏点：故障管段中点，未隔离时脉冲
  const fp = d.pipes.find(x => x.id === d.fault);
  if (fp && !closed.has(fp.id)) {
    const a = nm[fp.a], b = nm[fp.b], mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
    out.push(`<g pointer-events="none"><circle class="leak-ring" cx="${mx}" cy="${my}" r="9"/><circle class="leak-ring r2" cx="${mx}" cy="${my}" r="9"/><circle class="leak-core" cx="${mx}" cy="${my}" r="5.5"/></g>`);
  }

  for (const n of d.nodes) {
    const p = pn[n.id];
    const isSrc = n.type === 'source';
    const ratio = p?.ratio ?? 100, conn = p?.connected !== false;
    const stateCls = isSrc ? 'source' : (!conn || ratio < 60) ? 'crit' : ratio < 99.5 ? 'warn' : 'ok';
    const ringColor = stateCls === 'crit' ? 'var(--crit)' : stateCls === 'warn' ? 'var(--warn)' : 'var(--ok)';
    const big = ['hospital', 'school'].includes(n.type);
    const r = isSrc ? 12 : big ? 8 : 6;
    const ny = n.y > 380 ? r + 19 : -(r + 10);
    const val = isSrc ? `${fmt(d.source_head + (current().o?.boost || 0), 0)} m` : conn ? `${fmt(p?.pressure, 1)} m` : '断水';
    const glyph = isSrc
      ? `<rect class="ring" x="-${r}" y="-${r}" width="${2 * r}" height="${2 * r}" rx="4" style="stroke:var(--signal)"/><path d="M-5 3 L0 -4 L5 3" fill="none" stroke="var(--signal)" stroke-width="2" stroke-linecap="round"/>`
      : `<circle class="ring" r="${r}" style="stroke:${ringColor}"/>${n.type === 'hospital' ? `<path d="M-3.5 0H3.5M0 -3.5V3.5" stroke="${ringColor}" stroke-width="2"/>` : n.type === 'school' ? `<rect x="-2.5" y="-2.5" width="5" height="5" fill="${ringColor}"/>` : `<circle class="pip" r="2.2" fill="${ringColor}"/>`}`;
    const title = isSrc ? `${n.name}（水厂）` : `${n.name}　${n.id}\n压力 ${fmt(p?.pressure, 1)} m　供水 ${fmt(p?.delivered, 2)} / ${fmt(p?.demand, 2)} L/s（${fmt(ratio, 1)}%）`;
    out.push(`<g class="node ${stateCls}" transform="translate(${n.x},${n.y})"><title>${esc(title)}</title>
      ${sensors.has(n.id) ? `<circle class="sensor" r="${r + 6}"/>` : ''}
      ${glyph}
      <text class="node-name" text-anchor="${isSrc ? 'end' : 'middle'}" x="${isSrc ? -(r + 8) : 0}" y="${isSrc ? 4 : ny}">${esc(n.name)}<tspan class="node-val" dx="5">${val}</tspan></text>
    </g>`);
  }

  const svg = el('network');
  svg.innerHTML = out.join('');
  svg.querySelectorAll('[data-pipe]').forEach(g => {
    const pick = () => { el('fault').value = g.dataset.pipe; run(); };
    g.addEventListener('click', pick);
    g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
  });
}

function setProbe(id) {
  state.probe = id;
  if (window.agx3d) window.agx3d.setProbe(id);
  el('network').querySelectorAll('[data-pipe]').forEach(g => g.classList.toggle('probe', g.dataset.pipe === id));
}

/* ---------- 处置建议 ---------- */
function renderDecision(o) {
  const d = state.data, base = d.before;
  const rec = d.options.find(x => x.id === d.recommended), rr = rec.result;
  const dSvc = rr.service_pct - base.service_pct, dLeak = rr.leak_lps - base.leak_lps;
  const isRec = o.id === rec.id;
  const sign = v => (v > 0 ? '+' : v < 0 ? '−' : '') + fmt(Math.abs(v), 1);
  el('insight').innerHTML = `
    <p class="decision-label">推荐处置</p>
    <p class="decision-name">${esc(rec.name)}</p>
    <p class="decision-score">${esc(rec.action)}</p>
    <div class="dstats">
      <div><span>供水满足率</span><b class="${dSvc > 0.05 ? 'good' : dSvc < -0.05 ? 'bad' : ''}">${sign(dSvc)}<small>pt</small></b></div>
      <div><span>漏损</span><b class="${dLeak < -0.05 ? 'good' : ''}">${sign(dLeak)}<small>L/s</small></b></div>
      <div><span>关阀 / 增压</span><b>${rec.closed.length}<small>条</small> ${rec.boost}<small>m</small></b></div>
    </div>
    <p class="why">相对“不处置”计算。四个方案都重新求解管网，按同一评分函数排序，此方案分值 ${fmt(rec.cost, 2)} 最低。</p>
    <div class="viewing">
      <span>${isRec ? '管网图正在显示推荐方案' : `正在查看：${esc(o.name)}（分值 ${fmt(o.cost, 2)}）`}</span>
      ${isRec ? '' : '<button class="btn-apply" type="button" id="applyRec">查看推荐方案</button>'}
    </div>`;
  if (!isRec) el('applyRec').onclick = () => { state.selected = rec.id; render(); };
  renderPresent(o, rec);
}

/* ---------- 全屏演示 ---------- */
function renderPresent(o, rec) {
  const d = state.data, r = o.result;
  el('pStats').innerHTML = [
    ['供水满足率', fmt(r.service_pct, 1), '%'], ['漏损流量', fmt(r.leak_lps, 1), 'L/s'],
    ['医院、学校加权供水', fmt(r.weighted_service_pct, 1), '%'], ['真实漏点融合名次', fusionRank(d), `/ ${d.pipes.length}`]
  ].map(([k, v, u]) => `<div><span>${k}</span><b>${v}<small>${u}</small></b></div>`).join('');
  el('pPlans').innerHTML = d.options.map(x => `<button type="button" class="${x.id === o.id ? 'on' : ''}" data-mode="${x.id}"><span class="pn">${esc(x.name)}${x.id === rec.id ? '<i>推荐</i>' : ''}</span><small>供水 ${fmt(x.result.service_pct, 1)}%　漏损 ${fmt(x.result.leak_lps, 1)} L/s</small></button>`).join('');
  el('pPlans').querySelectorAll('[data-mode]').forEach(b => b.onclick = () => { state.selected = b.dataset.mode; render(); });
}
function togglePresent() {
  const vp = el('viewport');
  if (document.fullscreenElement) return document.exitFullscreen();
  if (state.view !== '3d' && window.agx3d) setView('3d');
  vp.requestFullscreen?.().catch(() => vp.classList.toggle('present'));
}

/* ---------- 故障定位候选 ---------- */
function fusionRank(d) { return d.fusion?.ranks?.[d.fault] ?? d.true_rank; }
function renderRanking() {
  const d = state.data, fu = d.fusion;
  const nm = Object.fromEntries(d.nodes.map(n => [n.id, n.name]));
  const pm = Object.fromEntries(d.pipes.map(p => [p.id, p]));
  if (!fu) { el('ranking').innerHTML = ''; el('rankTruth').textContent = '融合模型未加载。'; return; }
  const top = fu.candidates.slice(0, 6), best = Math.max(1e-9, top[0].fused_score);
  const ag = fu.agreement || {};
  el('agreeBadge').textContent = `两法一致性：${ag.label || '—'}`;
  el('agreeBadge').dataset.level = ag.level || '';
  el('agreeHint').textContent = ag.hint || '';
  el('ranking').innerHTML = top.map(c => {
    const p = pm[c.pipe];
    return `<li class="rank ${c.pipe === d.fault ? 'actual' : ''}" data-pipe="${c.pipe}">
      <span class="rank-id">${c.pipe}</span>
      <span class="rank-meta"><span class="rank-where">${esc(nm[p.a])} — ${esc(nm[p.b])}</span><span class="rank-sub">物理指纹 #${c.physics_rank}　图网络 #${c.graph_rank}</span><span class="rank-bar"><i style="width:${Math.max(4, 100 * c.fused_score / best).toFixed(1)}%"></i></span></span>
      <span class="rank-err">${fmt(c.fused_score, 3)}</span>
    </li>`;
  }).join('');
  const fr = fusionRank(d);
  el('rankTruth').textContent = (fr <= 6
    ? `模拟答案：真实漏点 ${d.fault} 排在 ${d.pipes.length} 条候选的第 ${fr} 位。`
    : `模拟答案：真实漏点 ${d.fault} 排在第 ${fr} 位，未进入前 6。`) + '右侧为融合排序分，只用于排序，不是概率。';
  el('ranking').querySelectorAll('[data-pipe]').forEach(li => {
    li.addEventListener('mouseenter', () => setProbe(li.dataset.pipe));
    li.addEventListener('click', () => { if (state.view === '3d') window.agx3d?.select(li.dataset.pipe); });
    li.addEventListener('mouseleave', () => setProbe(null));
  });
}

/* ---------- 方案对比表 ---------- */
function renderStrategies() {
  const d = state.data, opts = d.options;
  const maxLeak = Math.max(0.01, ...opts.map(o => o.result.leak_lps));
  const maxCost = Math.max(0.01, ...opts.map(o => o.cost));
  const minSvc = Math.min(...opts.map(o => o.result.service_pct));
  const svcW = v => 20 + 80 * (v - minSvc) / Math.max(0.01, 100 - minSvc);
  el('strategyRows').innerHTML = opts.map(o => `
    <tr class="${o.id === state.selected ? 'selected' : ''}" data-mode="${o.id}" tabindex="0" aria-selected="${o.id === state.selected}">
      <td><div class="plan-name">${esc(o.name)}${o.id === d.recommended ? '<span class="tag">推荐</span>' : ''}</div><div class="plan-action">${esc(o.action)}</div></td>
      <td><span class="cell-num">${fmt(o.result.service_pct, 1)}<small>%</small></span><span class="cell-bar"><i style="width:${svcW(o.result.service_pct).toFixed(1)}%"></i></span></td>
      <td><span class="cell-num ${o.result.leak_lps < 0.05 ? 'cell-mute' : ''}">${fmt(o.result.leak_lps, 1)}<small>L/s</small></span><span class="cell-bar leak"><i style="width:${(100 * o.result.leak_lps / maxLeak).toFixed(1)}%"></i></span></td>
      <td><span class="cell-pipes ${o.closed.length ? '' : 'cell-mute'}">${o.closed.join('、') || '无'}</span></td>
      <td><span class="cell-num ${o.boost ? '' : 'cell-mute'}">${o.boost}<small>m</small></span></td>
      <td><span class="cell-num">${fmt(o.cost, 2)}</span><span class="cell-bar score"><i style="width:${(100 * o.cost / maxCost).toFixed(1)}%"></i></span></td>
    </tr>`).join('');
  el('strategyRows').querySelectorAll('[data-mode]').forEach(tr => {
    const pick = () => { state.selected = tr.dataset.mode; render(); el('network').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'center' }); };
    tr.addEventListener('click', pick);
    tr.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
  });
}

/* ---------- 监测点布设 ---------- */
function renderSensorDesign() {
  const z = state.data.sensor_design;
  const nm = Object.fromEntries(state.data.nodes.map(n => [n.id, n.name]));
  const row = (lab, a, b) => `
    <div class="design-row"><span class="lab">${lab}</span>
      <span class="track"><i class="base" style="width:${fmt(b, 1)}%"></i></span><span class="v base">${fmt(b, 1)}%</span></div>
    <div class="design-row"><span class="lab"></span>
      <span class="track"><i class="opt" style="width:${fmt(a, 1)}%"></i></span><span class="v">${fmt(a, 1)}%</span></div>`;
  el('sensorDesign').innerHTML = `<div class="design">
    <div class="design-key"><span><i style="background:var(--signal)"></i>优化布设</span><span><i style="background:rgba(131,151,170,.45)"></i>固定布设</span></div>
    ${row('首位命中率', z.optimized_score.top1, z.baseline_score.top1)}
    ${row('前三命中率', z.optimized_score.top3, z.baseline_score.top3)}
    <div class="design-row"><span class="lab">图网络前三</span>
      <span class="track"><i class="opt" style="width:${fmt(z.graph_score?.top3 ?? 0, 1)}%"></i></span><span class="v">${fmt(z.graph_score?.top3 ?? 0, 1)}%</span></div>
    <div class="design-nodes">选中的 ${z.optimized.length} 个点位：${z.optimized.map(x => `<span title="${esc(nm[x] || x)}">${x}</span>`).join('')}</div>
    <p class="hint-text">${z.optimized_score.n || ''} 张离线盲测单上的物理指纹命中率（训练用 EPANET 指纹，测试用另一套求解器出读数），不是外场准确率。</p>
  </div>`;
}

function renderSensors() {
  const d = state.data;
  const nm = Object.fromEntries(d.nodes.map(n => [n.id, n.name]));
  const rows = [...d.sensor_observations].sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta));
  const m = Math.max(.05, ...rows.map(r => Math.abs(r.delta)));
  el('sensorBars').innerHTML = rows.map(r => `
    <div class="delta ${Math.abs(r.delta) < m * .35 ? 'small' : ''}">
      <span class="who"><b>${r.id}</b>${esc(nm[r.id] || '')}</span>
      <span class="track"><i style="width:${Math.min(100, 100 * Math.abs(r.delta) / m).toFixed(1)}%"></i></span>
      <span class="val">${r.delta >= 0 ? '+' : ''}${fmt(r.delta, 2)}</span>
    </div>`).join('');
}

/* ---------- AI 调度助手 ---------- */
function scenarioBody() {
  return { fault: el('fault').value, leak_lps: Number(el('leak').value), source_head: Number(el('head').value), sensor_count: Number(el('sensors').value), seed: 17 };
}
function renderQuick() {
  const d = state.data; if (!d) return;
  const nb = d.pipes.find(p => p.id !== d.fault && [p.a, p.b].some(x => [d.pipes.find(q => q.id === d.fault).a, d.pipes.find(q => q.id === d.fault).b].includes(x)));
  const qs = [`关掉 ${nb ? nb.id : 'P07'}，医院还能保供吗？`, `关闭 ${d.fault} 再增压 3 米效果如何？`, '漏点可能在哪？', '四种方案对比一下'];
  el('aiQuick').innerHTML = qs.map(q => `<button type="button">${esc(q)}</button>`).join('');
  el('aiQuick').querySelectorAll('button').forEach(b => b.onclick = () => { el('aiInput').value = b.textContent; askAgent(b.textContent, 'ask'); });
}
const TOOL_CN = { simulate: '水力推演', node_status: '节点查询', compare_plans: '方案对比', localize: '融合定位', isolation_plan: '关阀分段', closure_impact: '停水影响', inspection_route: '巡检路线' };
async function askAgent(q, mode) {
  if (mode === 'ask' && !q.trim()) { el('aiInput').focus(); return; }
  const out = el('aiOut'), send = el('aiSend'), disp = el('aiDispatch');
  send.disabled = disp.disabled = true; send.textContent = '推演中…';
  out.hidden = false; out.classList.add('busy'); out.innerHTML = '<p class="ai-wait">正在理解问题并调用水力求解器…</p>';
  try {
    const res = await fetch('/api/agent', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question: q, mode, scenario: scenarioBody() }) });
    const d = await res.json();
    if (!res.ok) throw Error(d.detail || '调度助手没有返回结果');
    const trace = d.trace.map((t, i) => {
      const args = Object.entries(t.args || {}).filter(([, v]) => v !== undefined && !(Array.isArray(v) && !v.length) && v !== 0).map(([k, v]) => `${k}=${Array.isArray(v) ? v.join('、') : v}`).join('，');
      return `<li><b>${i + 1}. ${TOOL_CN[t.tool] || t.tool}</b>${args ? `<span>${esc(args)}</span>` : ''}</li>`;
    }).join('');
    out.innerHTML = `
      ${mode === 'dispatch' ? '<p class="ai-q">抢修处置单</p>' : `<p class="ai-q">${esc(q)}</p>`}
      <div class="ai-a">${esc(d.answer)}</div>
      <p class="ai-meta">${esc(d.engine)}${d.model && !String(d.engine).includes(d.model) ? ' · ' + esc(d.model) : ''}${d.fallback_reason ? '（大模型调用失败，已自动切换）' : ''}</p>
      ${d.trace.length ? `<details class="ai-trace"><summary>调用了 ${d.trace.length} 次工具（水力求解器 / 融合诊断）</summary><ol>${trace}</ol></details>` : ''}
      <div class="ai-actions">
        ${d.preview ? '<button type="button" class="btn-apply" id="aiPreview">在管网图上查看这次推演</button>' : ''}
        <button type="button" class="hud-btn" id="aiCopy">复制</button>
      </div>`;
    if (d.preview) el('aiPreview').onclick = () => {
      if (!state.data) return;
      state.data.options = state.data.options.filter(o => o.id !== 'agent').concat([d.preview]);
      state.selected = 'agent'; render();
      el('viewport').scrollIntoView({ behavior: RM ? 'auto' : 'smooth', block: 'center' });
    };
    el('aiCopy').onclick = () => navigator.clipboard?.writeText(d.answer).then(() => { el('aiCopy').textContent = '已复制'; });
    // 右栏内部滚动时，把回答顶部滚进视野（保留上方的提问框）
    out.scrollTop = 0;
    const br = out.closest('.brief');
    if (br && br.scrollHeight > br.clientHeight + 4) {
      const top = br.scrollTop + out.getBoundingClientRect().top - br.getBoundingClientRect().top - 140;
      br.scrollTo({ top: Math.max(0, top), behavior: RM ? 'auto' : 'smooth' });
    }
  } catch (e) {
    out.innerHTML = `<p class="ai-err">${esc(e.message)}。请确认本地服务仍在运行后重试。</p>`;
  } finally {
    out.classList.remove('busy');
    send.disabled = disp.disabled = false; send.textContent = '提问';
  }
}

/* ---------- 仪表条 ---------- */
function renderGrid(r) {
  const d = state.data, nm = Object.fromEntries(d.nodes.map(n => [n.id, n]));
  const cells = [`<div class="cell src" title="${esc(nm.SRC?.name || '水厂')}"><b>SRC</b><span>水厂</span></div>`];
  let short = 0;
  for (const p of r.nodes) {
    const ratio = p.connected === false ? 0 : p.ratio;
    const cls = ratio < 60 ? 'crit' : ratio < 99.5 ? 'warn' : '';
    if (cls) short++;
    cells.push(`<div class="cell ${cls}" title="${esc(nm[p.id].name)}　供水 ${fmt(ratio, 1)}%　压力 ${fmt(p.pressure, 1)} m"><b>${p.id}</b><span>${fmt(ratio, 0)}%</span><i style="width:${Math.max(2, ratio).toFixed(0)}%"></i></div>`);
  }
  el('nodeGrid').innerHTML = cells.join('');
  el('gridMeta').textContent = short ? `${short} 个节点供水不足` : '全部满足';
}
function renderSpectrum() {
  const d = state.data, c = d.candidates;
  const errs = c.map(x => x.error), max = Math.max(...errs), min = Math.min(...errs);
  el('spectrum').innerHTML = c.map((x, i) => {
    const h = 8 + 92 * (1 - (x.error - min) / (max - min + 1e-9));
    const cls = x.pipe === d.fault ? 'truth' : i < 3 ? 'top' : '';
    return `<i class="${cls}" style="height:${h.toFixed(1)}%" title="${x.pipe}　误差 ${fmt(x.error, 3)}"></i>`;
  }).join('') ;
  el('spectrum').insertAdjacentHTML('afterend', el('specAxis') ? '' : '<div class="spectrum-axis" id="specAxis"><span>最吻合</span><span>最不吻合</span></div>');
  el('specMeta').textContent = `物理指纹第 ${d.true_rank} 位`;
  el('specNote').textContent = `物理指纹的拟合误差，前 ${c.length} 条从左到右越来越不吻合。红色是真实漏点，白色是前三名。`;
  el('designMeta').textContent = `${d.sensor_design.optimized.length} 个点位`;
}

/* ---------- 三维 / 平面切换 ---------- */
function setView(v) {
  if (v === '3d' && !window.agx3d) return;
  state.view = v;
  el('viewport').classList.toggle('mode2d', v === '2d');
  el('view3d').setAttribute('aria-selected', v === '3d');
  el('view2d').setAttribute('aria-selected', v === '2d');
  el('tip').hidden = true;
  if (v === '3d' && window.agx3d) window.agx3d.resize();
}
function pipeTip(key, px) {
  const tip = el('tip');
  if (!key || !state.data || state.view !== '3d') { tip.hidden = true; return; }
  const { d, o, r } = current();
  const [kind, id] = key.split(':');
  const nm = Object.fromEntries(d.nodes.map(n => [n.id, n]));
  if (kind === 'p') {
    const p = d.pipes.find(x => x.id === id), q = Math.abs(r.pipe_flows[id] ?? 0);
    const status = o?.closed.includes(id) ? '已关阀隔离' : id === d.fault ? '故障管段（漏损中）' : '运行中';
    tip.innerHTML = `<b>${id}　${esc(nm[p.a].name)} — ${esc(nm[p.b].name)}</b>\n流量 ${fmt(q, 2)} L/s　管径 ${Math.round(p.diameter * 1000)} mm\n长度 ${p.length} m　${status}\n点击设为故障位置`;
  } else {
    const n = nm[id];
    if (n.type === 'source') tip.innerHTML = `<b>${esc(n.name)}</b>\n出厂水头 ${fmt(d.source_head + (o?.boost || 0), 0)} m　地面高程 ${n.z} m`;
    else {
      const p = r.nodes.find(x => x.id === id), h = d.healthy.nodes.find(x => x.id === id);
      const drop = (h?.pressure ?? 0) - (p?.pressure ?? 0);
      tip.innerHTML = `<b>${esc(n.name)}　${id}</b>\n压力 ${fmt(p.pressure, 1)} m　正常时 ${fmt(h?.pressure, 1)} m\n${drop > 0.05 ? `压力下降 ${fmt(drop, 1)} m` : drop < -0.05 ? `压力上升 ${fmt(-drop, 1)} m` : '压力与正常时持平'}\n供水 ${fmt(p.delivered, 2)} / ${fmt(p.demand, 2)} L/s（${fmt(p.ratio, 1)}%）`;
    }
  }
  tip.style.left = px[0] + 'px'; tip.style.top = px[1] + 'px';
  tip.hidden = false;
}
/* ---------- 选中管道：信息卡 ---------- */
function showPipeCard(id) {
  const card = el('pipeCard');
  if (!id || !state.data) { card.hidden = true; return; }
  const { d, o, r } = current();
  const nm = Object.fromEntries(d.nodes.map(n => [n.id, n.name]));
  const p = d.pipes.find(x => x.id === id), q = r.pipe_flows[id] ?? 0;
  const h = d.healthy.pipe_flows?.[id];
  const rank = d.candidates.findIndex(c => c.pipe === id);
  const status = o?.closed.includes(id) ? '已关阀隔离' : id === d.fault ? '故障管段，漏损中' : '运行中';
  card.innerHTML = `
    <div class="pc-head"><b>${id}</b><span>${status}</span></div>
    <p class="pc-route">${esc(nm[p.a])} — ${esc(nm[p.b])}</p>
    <dl>
      <dt>当前流量</dt><dd>${fmt(Math.abs(q), 2)} L/s</dd>
      ${h != null ? `<dt>正常时流量</dt><dd>${fmt(Math.abs(h), 2)} L/s</dd>` : ''}
      <dt>管径 / 长度</dt><dd>${Math.round(p.diameter * 1000)} mm / ${p.length} m</dd>
      <dt>定位候选</dt><dd>${rank >= 0 ? `第 ${rank + 1} 位` : '未进前列'}</dd>
    </dl>
    <div class="pc-actions">
      ${id === d.fault ? '' : '<button type="button" class="btn-apply" id="pcRun">设为故障并推演</button>'}
      <button type="button" class="hud-btn" id="pcClose">返回城市视图</button>
    </div>`;
  card.hidden = false;
  el('pcClose').onclick = () => window.agx3d?.select(null);
  if (el('pcRun')) el('pcRun').onclick = () => { window.agx3d?.select(null); el('fault').value = id; run(); };
}

function hook3d() {
  const n = window.agx3d; if (!n) return;
  n.onSelect = showPipeCard;
  n.onHover = pipeTip;
  if (state.data) render();
  setView(state.view);
}
window.addEventListener('net3d-ready', hook3d);
window.addEventListener('net3d-unavailable', () => { setView('2d'); el('view3d').disabled = true; el('view3d').title = '此浏览器不支持 WebGL，已切换为平面视图'; });
if (window.agx3d) hook3d();

init();
