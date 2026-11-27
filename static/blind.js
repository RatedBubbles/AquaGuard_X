const $ = id => document.getElementById(id);
const buttons = ['newCase','missCase','diagnose','reveal'];
let sheet, answer, ranking, bench = null;
const pct = x => x == null ? '—' : `${(100 * x).toFixed(1)}%`;
function controls(busy) {
  buttons.forEach(id => $(id).disabled = busy || (id === 'diagnose' && !sheet) || (id === 'reveal' && !ranking));
}
async function api(url, body) {
  const res = await fetch(url, body ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {});
  if (!res.ok) throw Error(`请求失败 (${res.status})`);
  return res.json();
}
async function loadBench() {
  try {
    const report = await api('/api/benchmark');
    bench = report.fusion;
    if (!bench || !bench.blind) {
      $('benchNote').textContent = '融合模型未加载：运行 python -m tools.fusion_eval 生成 models/fusion.json。';
      return;
    }
    const b = bench.blind, same = b.agreement.top1_same, diff = b.agreement.top1_differs;
    $('benchNote').textContent =
      `离线盲测 ${b.n_sheets} 张单：融合 Top-3 ${pct(b.fusion.top3)}，物理指纹 ${pct(b.physics.top3)}，`
      + `差异不显著（McNemar p=${(b.mcnemar_vs_physics?.p ?? 1).toFixed(2)}）。`
      + `两法首选一致时融合 Top-3 ${pct(same.fusion_top3_rate)}（${same.n} 张），分歧时 ${pct(diff.fusion_top3_rate)}（${diff.n} 张）——一致性本身就是置信度信号。`;
  } catch (e) {
    $('benchNote').textContent = `离线指标加载失败：${e.message}`;
  }
}
async function newCase(replay = false) {
  controls(true); sheet = answer = ranking = null;
  for (const id of ['readings','head','truth','fusionHint']) $(id).textContent = '';
  $('centroid').textContent = $('graph').textContent = $('physics').textContent = '—';
  $('fused').textContent = '—'; $('agreement').textContent = '—';
  $('agreement').className = 'agree-badge'; $('agreementSub').textContent = '';
  $('status').textContent = '准备测量单…';
  try {
    if (replay) {
      const f = (await api('/api/benchmark')).first_all_outside_top3;
      sheet = {source_head: f.source_head, deltas: f.deltas}; answer = {fault: f.fault, level: f.nominal_lps};
    } else {
      const n = max => Math.floor(Math.random() * max);
      const {pipes} = await api('/api/config');
      const req = {fault: pipes[n(pipes.length)].id, leak_lps: 1 + n(30), source_head: 45 + n(46), sensor_count: 8, seed: n(100001)};
      sheet = await api('/api/sample', req);
      answer = {fault: req.fault, level: req.leak_lps};
    }
    $('head').textContent = `已知水厂水头：${sheet.source_head} m ｜ ${Object.keys(sheet.deltas).length} 个测点`;
    for (const [id, delta] of Object.entries(sheet.deltas)) {
      const tile = document.createElement('div');
      tile.textContent = `${id}　${delta > 0 ? '+' : ''}${delta.toFixed(2)} m`;
      $('readings').append(tile);
    }
    $('status').textContent = '尚未揭晓。点击盲诊，先看 AI 融合排序，再看两种独立意见。';
  } catch (e) { $('status').textContent = e.message; }
  finally { controls(false); }
}
$('newCase').onclick = () => newCase();
$('missCase').onclick = () => newCase(true);
$('diagnose').onclick = async () => {
  controls(true);
  try {
    ranking = await api('/api/diagnose', sheet);
    $('physics').textContent = ranking.candidates.slice(0,3).map(c => c.pipe).join(' · ');
    $('centroid').textContent = ranking.centroid_ranking.slice(0,3).join(' · ');
    $('graph').textContent = ranking.graph_ranking.slice(0,3).join(' · ');
    const f = ranking.fusion;
    if (!f) {
      $('fused').textContent = '融合模型未加载';
      $('fusionHint').textContent = '两种独立意见仍可用；运行 python -m tools.fusion_eval 生成融合模型。';
    } else {
      $('fused').textContent = f.ranking.slice(0,3).join(' · ');
      const a = f.agreement;
      $('agreement').textContent = `一致性 ${a.label}`;
      $('agreement').className = `agree-badge level-${a.level}`;
      $('agreementSub').textContent = a.top1_same ? '两法首选一致' : `首选不同 · 前三条重叠 ${a.top3_overlap_count} 条`;
      $('fusionHint').textContent = a.hint;
      $('fusionMethod').textContent = f.model?.protocol || '';
    }
    $('status').textContent = '融合排序是主方案；下面三种方法各自独立，可以不同意。';
  } catch (e) { $('status').textContent = e.message; }
  finally { controls(false); }
};
$('reveal').onclick = () => {
  const p = ranking.candidates.findIndex(c => c.pipe === answer.fault) + 1;
  const g = ranking.graph_ranking.indexOf(answer.fault) + 1;
  const c = ranking.centroid_ranking.indexOf(answer.fault) + 1;
  const fr = ranking.fusion ? ranking.fusion.ranking.indexOf(answer.fault) + 1 : null;
  const agree = ranking.fusion ? `，融合第 ${fr}` : '';
  const a = ranking.fusion?.agreement;
  const conf = a ? `（两法${a.top1_same ? '首选一致' : '首选不一致，前三条重叠 ' + a.top3_overlap_count + ' 条'}）` : '';
  $('truth').textContent = `真值：${answer.fault}，标称强度 ${answer.level} L/s。物理指纹排第 ${p}，图网络排第 ${g}，开源基线排第 ${c}${agree}（共 27 条）。${conf}`;
};
newCase();
loadBench();
