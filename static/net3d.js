// AquaGuard X · 三维管网视图
// 地形 = 节点真实高程插值；管道铺在地形上；竖线 = 测压管水头（高度即压力）；
// 竖线顶端相连 = 水力坡度线。漏损时漏点附近的坡度线会塌陷。
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { CSS2DRenderer, CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';

const CX = 496, CY = 268, S = 0.2;            // 平面坐标 → 场景坐标
const V = 0.75, V0 = 8;                        // 竖向夸张：Y = (m - 8) × 0.75
const elevY = z => (z - V0) * V;
const C = {
  bg: 0x000000, grid: 0x5a646e, pipeLo: new THREE.Color(0x1c242b), pipeHi: new THREE.Color(0xb4c6d4),
  ice: new THREE.Color(0xbfe6ff), fault: new THREE.Color(0xff4a3d), warn: new THREE.Color(0xf2b544),
  ok: new THREE.Color(0xdfe9f0), closed: 0x4a525a, hgl: 0xcfe3f2
};
const WHITE = new THREE.Color(0xffffff);
const LIFT = 17;                // 聚焦管网时整张管网抬升的高度（场景单位）
const CITY_TOP = 34;            // 最高建筑顶部，消融扫描面从这里开始往下走
const smooth = (a, b, x) => { const t = Math.max(0, Math.min(1, (x - a) / (b - a))); return t * t * (3 - 2 * t); };
function rng(seed) { return () => { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

class Net3D {
  constructor(host, hud) {
    this.host = host; this.hud = hud;
    this.onPick = null; this.onHover = null;
    this.pickables = []; this.pipeMeshes = new Map(); this.streaks = []; this.shocks = [];
    this.probe = null; this.hover = null; this.clock = new THREE.Clock();

    const r = this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
    r.setPixelRatio(Math.min(devicePixelRatio, 1.5));
    r.setClearColor(C.bg, 1);
    r.localClippingEnabled = true;
    this.cityClip = new THREE.Plane(new THREE.Vector3(0, -1, 0), 999);
    this.focusK = 0; this.focusGoal = 0; this.selected = null; this.drops = [];
    host.appendChild(r.domElement);
    this.labels = new CSS2DRenderer();
    this.labels.domElement.className = 'net3d-labels';
    host.appendChild(this.labels.domElement);

    this.scene = new THREE.Scene();
    this.scene.fog = new THREE.FogExp2(C.bg, 0.0026);
    // 城市底图单独一个场景先画；管网场景随后清掉深度再画，所以管网永远不被楼挡住
    this.cityScene = new THREE.Scene();
    this.cityScene.fog = new THREE.FogExp2(C.bg, 0.0026);
    this.camera = new THREE.PerspectiveCamera(34, 1, 1, 2000);
    this.camera.position.set(-58, 118, 222);

    const ctl = this.controls = new OrbitControls(this.camera, this.labels.domElement);
    ctl.target.set(0, 10, 0);
    ctl.enableDamping = true; ctl.dampingFactor = 0.06;
    ctl.minDistance = 90; ctl.maxDistance = 420;
    ctl.minPolarAngle = 0.25; ctl.maxPolarAngle = 1.38;
    ctl.autoRotate = !reduceMotion; ctl.autoRotateSpeed = 0.35;
    let idle;
    ctl.addEventListener('start', () => { ctl.autoRotate = false; clearTimeout(idle); this.tw = null; this.userAt = performance.now(); });
    ctl.addEventListener('end', () => { clearTimeout(idle); if (!reduceMotion) idle = setTimeout(() => ctl.autoRotate = true, 9000); });

    this.composer = new EffectComposer(r);
    this.composer.addPass(new RenderPass(this.cityScene, this.camera));
    const netPass = new RenderPass(this.scene, this.camera);
    netPass.clear = false; netPass.clearDepth = true;
    this.composer.addPass(netPass);
    this.bloom = new UnrealBloomPass(new THREE.Vector2(512, 512), 0.7, 0.4, 0.42);
    this.composer.addPass(this.bloom);
    this.composer.addPass(new OutputPass());

    this.dyn = new THREE.Group(); this.scene.add(this.dyn);
    this.ray = new THREE.Raycaster(); this.ray.params.Line.threshold = 1.5;
    this.mouse = new THREE.Vector2(-9, -9);
    const el = this.labels.domElement;
    el.addEventListener('pointermove', e => { const b = el.getBoundingClientRect(); this.mouse.set((e.clientX - b.left) / b.width * 2 - 1, -(e.clientY - b.top) / b.height * 2 + 1); this.mousePx = [e.clientX - b.left, e.clientY - b.top]; });
    el.addEventListener('pointerleave', () => this.mouse.set(-9, -9));
    let down;
    el.addEventListener('pointerdown', e => down = [e.clientX, e.clientY]);
    el.addEventListener('pointerup', e => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5) return;
      if (this.hover) this.select(this.hover); else if (this.selected) this.select(null);
    });

    new ResizeObserver(() => this.resize()).observe(host);
    this.resize();
    this.loop = this.loop.bind(this);
    requestAnimationFrame(this.loop);
  }

  resize() {
    const w = this.host.clientWidth, h = this.host.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h); this.composer.setSize(w, h); this.labels.setSize(w, h);
    this.bloom.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.zoom = Math.min(1, (w / h) / 1.45);   // 视口偏窄时整体拉远，旋转到任何角度都能装下整张管网
    this.camera.updateProjectionMatrix();
  }

  /* ---------- 静态底图：真实高程插值出的细线地形 ---------- */
  buildTerrain(nodes) {
    if (this.terrain) return;
    const pts = nodes.map(n => [(n.x - CX) * S, (n.y - CY) * S, n.z]);
    this.heightAt = (x, z) => {
      let ws = 0, s = 0;
      for (const [px, pz, h] of pts) { const d2 = (x - px) ** 2 + (z - pz) ** 2 + 4; const w = 1 / (d2 * d2); ws += w; s += w * h; }
      return s / ws;
    };
    const W = 240, D = 136, nx = 80, nz = 46, pos = [], col = [];
    const vy = (x, z) => elevY(this.heightAt(x, z)) - 0.15;
    const fade = (x, z) => Math.max(0, 1 - Math.hypot(x / (W * .5), z / (D * .5)) ** 2.2);
    const push = (x1, z1, x2, z2) => {
      pos.push(x1, vy(x1, z1), z1, x2, vy(x2, z2), z2);
      const f1 = fade(x1, z1), f2 = fade(x2, z2);
      col.push(f1, f1, f1, f2, f2, f2);
    };
    for (let i = 0; i <= nx; i++) { const x = -W / 2 + W * i / nx; for (let j = 0; j < nz; j++) push(x, -D / 2 + D * j / nz, x, -D / 2 + D * (j + 1) / nz); }
    for (let j = 0; j <= nz; j++) { const z = -D / 2 + D * j / nz; for (let i = 0; i < nx; i++) push(-W / 2 + W * i / nx, z, -W / 2 + W * (i + 1) / nx, z); }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    g.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
    this.tFade = col.filter((_, i) => i % 3 === 0);     // 每个顶点的边缘衰减
    this.terrain = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: .17, depthWrite: false }));
    this.cityScene.add(this.terrain);

    // 以管网中心为圆心的同心环，给画面一个空间参照
    const rings = new THREE.Group();
    for (let k = 1; k <= 5; k++) {
      const rr = k * 20, seg = 160, p = [];
      for (let i = 0; i <= seg; i++) { const a = i / seg * Math.PI * 2; p.push(new THREE.Vector3(Math.cos(a) * rr, -0.5, Math.sin(a) * rr)); }
      const ln = new THREE.Line(new THREE.BufferGeometry().setFromPoints(p), new THREE.LineDashedMaterial({ color: 0x343c44, dashSize: 0.6, gapSize: 1.6, transparent: true, opacity: .5 }));
      ln.computeLineDistances(); rings.add(ln);
    }
    // 罗盘刻度环：地图上方为北。每 5° 一格，每 30° 一条长刻度并标出方位角
    const R = 138, y = -0.4, tick = [];
    for (let deg = 0; deg < 360; deg += 5) {
      const a = THREE.MathUtils.degToRad(deg), len = deg % 30 === 0 ? 4.5 : deg % 10 === 0 ? 2.2 : 1.2;
      const sx = Math.sin(a), sz = -Math.cos(a);                     // 0° 指向 -Z（北），顺时针
      tick.push(sx * R, y, sz * R, sx * (R - len), y, sz * (R - len));
    }
    const tg = new THREE.BufferGeometry(); tg.setAttribute('position', new THREE.Float32BufferAttribute(tick, 3));
    rings.add(new THREE.LineSegments(tg, new THREE.LineBasicMaterial({ color: 0x7d868e, transparent: true, opacity: .55 })));
    for (const rr of [R, R + 7]) {
      const p = []; for (let i = 0; i <= 240; i++) { const a = i / 240 * Math.PI * 2; p.push(new THREE.Vector3(Math.cos(a) * rr, y, Math.sin(a) * rr)); }
      rings.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(p), new THREE.LineBasicMaterial({ color: 0x5b646c, transparent: true, opacity: rr === R ? .6 : .25 })));
    }
    const card = { 0: '北', 90: '东', 180: '南', 270: '西' };
    for (let deg = 0; deg < 360; deg += 30) {
      const a = THREE.MathUtils.degToRad(deg), div = document.createElement('div');
      div.className = card[deg] ? 'compass cardinal' : 'compass';
      div.textContent = card[deg] || String(deg).padStart(3, '0');
      const o = new CSS2DObject(div); o.position.set(Math.sin(a) * (R + 12), y, -Math.cos(a) * (R + 12)); rings.add(o); (this.compass ||= []).push(o);
    }
    this.scene.add(rings);
  }

  // 地面着色：按节点压力缺口做反距离插值，压力不足的区域在网格上泛出琥珀色
  tintTerrain(d, pn) {
    const pts = d.nodes.filter(n => n.type !== 'source').map(n => {
      const p = pn[n.id], def = p?.connected === false ? 1 : Math.max(0, Math.min(1, (20 - (p?.pressure ?? 20)) / 8));
      return [(n.x - CX) * S, (n.y - CY) * S, def];
    });
    const pos = this.terrain.geometry.attributes.position, col = this.terrain.geometry.attributes.color;
    for (let i = 0; i < pos.count; i++) {
      const x = pos.getX(i), z = pos.getZ(i);
      let ws = 0, s = 0;
      for (const [px, pz, v] of pts) { const d2 = (x - px) ** 2 + (z - pz) ** 2 + 9; const w = 1 / (d2 * d2); ws += w; s += w * v; }
      const def = s / ws, f = this.tFade[i];
      col.setXYZ(i, f * (.32 + .62 * def), f * (.34 + .37 * def), f * (.36 - .2 * def));
    }
    col.needsUpdate = true;
  }

  // 推演扫描：一道光从漏点出发，按管网距离（沿管长的最短路径）依次点亮各管段
  startSweep(d, nm, closed) {
    if (reduceMotion) return;
    const fp = d.pipes.find(p => p.id === d.fault); if (!fp) return;
    const adj = {}; for (const p of d.pipes) if (!closed.has(p.id)) { (adj[p.a] ||= []).push([p.b, p.length]); (adj[p.b] ||= []).push([p.a, p.length]); }
    const dist = Object.fromEntries(d.nodes.map(x => [x.id, Infinity]));
    dist[fp.a] = dist[fp.b] = fp.length / 2;
    const todo = new Set(d.nodes.map(x => x.id));
    while (todo.size) {
      let u = null; for (const k of todo) if (u === null || dist[k] < dist[u]) u = k;
      todo.delete(u); if (dist[u] === Infinity) break;
      for (const [v, w] of adj[u] || []) if (dist[u] + w < dist[v]) dist[v] = dist[u] + w;
    }
    let max = 1;
    for (const p of d.pipes) { const m = p.id === fp.id ? 0 : Math.min(dist[p.a], dist[p.b]) + p.length / 2; if (isFinite(m)) max = Math.max(max, m); this.pipeMeshes.get(p.id).userData.dist = m; }
    for (const m of this.pipeMeshes.values()) m.userData.delay = isFinite(m.userData.dist) ? 0.25 + 2.3 * m.userData.dist / max : 99;
    this.sweepAt = this.clock.elapsedTime;
    if (this.introDone && !this.flying) this.focusLeak(d, nm);
  }

  tweenTo(target, position, dur, then) {
    this.controls.autoRotate = false;
    this.tw = { t0: performance.now(), dur, ft: this.controls.target.clone(), fp: this.camera.position.clone(), tt: target.clone(), tp: position.clone(), then };
  }
  focusOn(point, scale = .55, dur = 1300, then) {
    const off = this.camera.position.clone().sub(this.controls.target).multiplyScalar(scale);
    this.tweenTo(point, point.clone().add(off), dur, then);
  }
  focusLeak(d, nm) {
    const fp = d.pipes.find(p => p.id === d.fault);
    const M = this.node3(nm[fp.a]).lerp(this.node3(nm[fp.b]), .5);
    const { t: homeT, p: homeP } = this.homePose();
    const t0 = performance.now();
    this.setFocus(true);
    M.y += LIFT;
    this.focusOn(M, .55, 1300, () => setTimeout(() => {
      if ((this.userAt || 0) > t0) return;                 // 用户已接管镜头，就不再自动退回
      if (!this.selected) this.setFocus(false);
      this.tweenTo(homeT, homeP, 1600, () => { if (!reduceMotion) this.controls.autoRotate = true; });
    }, 1700));
  }
  focusPipe(id) {
    const m = this.pipeMeshes.get(id); if (!m || reduceMotion) return;
    m.geometry.computeBoundingBox(); const c = new THREE.Vector3(); m.geometry.boundingBox.getCenter(c);
    c.y += LIFT * this.focusGoal;
    this.focusOn(c, .5, 1100);
  }
  // 全景视角：固定的观察中心和距离，保留当前方位与俯角
  homePose() {
    const t = new THREE.Vector3(0, 10, 0), dist = new THREE.Vector3(-58, 108, 222).length();
    const dir = this.camera.position.clone().sub(this.controls.target).normalize();
    return { t, p: t.clone().add(dir.multiplyScalar(dist)) };
  }
  home() { const { t, p } = this.homePose(); this.tweenTo(t, p, 1400, () => { if (!reduceMotion) this.controls.autoRotate = true; }); }

  /* ---------- 线框城市 ----------
     秩序优先：道路沿管道铺设；建筑沿街排布、与道路平行、统一退线；楼高由片区决定、平滑过渡。
     线条分两层：主层（体块轮廓、路缘）始终可见；细节层（楼层线、窗棂、屋顶设备、车道线）随镜头拉近才浮现。 */
  buildCity(nodes, pipes) {
    if (this.city) return;
    const rand = rng(20261127), R = (a, b) => a + rand() * (b - a);
    const nxz = n => [(n.x - CX) * S, (n.y - CY) * S];
    const byId = Object.fromEntries(nodes.map(n => [n.id, n]));
    const roads = pipes.map(p => { const [x1, z1] = nxz(byId[p.a]), [x2, z2] = nxz(byId[p.b]); return { x1, z1, x2, z2, a: byId[p.a], b: byId[p.b] }; });
    const distSeg = (x, z, s) => { const dx = s.x2 - s.x1, dz = s.z2 - s.z1, t = Math.max(0, Math.min(1, ((x - s.x1) * dx + (z - s.z1) * dz) / (dx * dx + dz * dz))); return Math.hypot(x - s.x1 - t * dx, z - s.z1 - t * dz); };
    const nodeXZ = nodes.map(nxz);
    const yAt = (x, z) => elevY(this.heightAt(x, z)) - .08;
    const main = { pos: [], col: [] }, det = { pos: [], col: [] }, solid = [];
    const L = (layer, x1, y1, z1, x2, y2, z2, b) => { layer.pos.push(x1, y1, z1, x2, y2, z2); layer.col.push(b, b, b, b, b, b); };
    const ROAD = 2.2, SETBACK = 1.1;

    // 片区高度：每个节点给一个峰值，按反距离插值，整座城的天际线因此连续起伏
    const peak = { home: 14, hub: 10, industry: 3.6, hospital: 8, school: 4.5, public: 7, source: 3.5 };
    const district = (x, z) => {
      let ws = 0, h = 0, best = null, bd = 1e9;
      for (const nd of nodes) { const [nx, nz] = nxz(nd), d2 = (x - nx) ** 2 + (z - nz) ** 2; const w = 1 / (d2 + 30) ** 1.4; ws += w; h += w * peak[nd.type]; if (d2 < bd) { bd = d2; best = nd; } }
      return { h: h / ws, type: best.type };
    };

    // 道路：路缘双线（主层），虚线车道线（细节层），路口留空
    for (const s of roads) {
      const len = Math.hypot(s.x2 - s.x1, s.z2 - s.z1), ux = (s.x2 - s.x1) / len, uz = (s.z2 - s.z1) / len, px = -uz, pz = ux;
      const a = 3.2, b = len - 3.2, steps = Math.max(4, Math.round(len / 3));
      for (const off of [-ROAD, ROAD]) for (let i = 0; i < steps; i++) {
        const t1 = a + (b - a) * i / steps, t2 = a + (b - a) * (i + 1) / steps;
        const xa = s.x1 + ux * t1 + px * off, za = s.z1 + uz * t1 + pz * off, xb = s.x1 + ux * t2 + px * off, zb = s.z1 + uz * t2 + pz * off;
        L(main, xa, yAt(xa, za) + .06, za, xb, yAt(xb, zb) + .06, zb, .8);
      }
      for (let t = a + .8; t < b - 1.2; t += 2.6) {
        const xa = s.x1 + ux * t, za = s.z1 + uz * t, xb = s.x1 + ux * (t + 1.1), zb = s.z1 + uz * (t + 1.1);
        L(det, xa, yAt(xa, za) + .06, za, xb, yAt(xb, zb) + .06, zb, .5);
      }
    }

    // 旋转矩形的碰撞检测（分离轴）
    const placed = [];
    const corners = r => { const c = Math.cos(r.ang), s = Math.sin(r.ang); return [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([i, j]) => [r.x + c * i * r.w / 2 - s * j * r.d / 2, r.z + s * i * r.w / 2 + c * j * r.d / 2]); };
    const overlap = (A, B) => {
      const ca = corners(A), cb = corners(B);
      for (const ang of [A.ang, A.ang + Math.PI / 2, B.ang, B.ang + Math.PI / 2]) {
        const ax = Math.cos(ang), az = Math.sin(ang), pa = ca.map(([x, z]) => x * ax + z * az), pb = cb.map(([x, z]) => x * ax + z * az);
        if (Math.max(...pa) + .5 < Math.min(...pb) || Math.max(...pb) + .5 < Math.min(...pa)) return false;
      }
      return true;
    };
    const fits = r => {
      const cs = corners(r);
      if (cs.some(([x, z]) => Math.abs(x) > 108 || Math.abs(z) > 56)) return false;
      if (cs.concat([[r.x, r.z]]).some(([x, z]) => roads.some(s => distSeg(x, z, s) < ROAD + .45))) return false;
      if (nodeXZ.some(([nx, nz]) => Math.hypot(r.x - nx, r.z - nz) < Math.hypot(r.w, r.d) / 2 + 3)) return false;
      return !placed.some(o => overlap(r, o));
    };

    // 建筑：旋转体块。主层画轮廓；细节层画楼层线和窗棂
    const mass = (r, y0, h, o = {}) => {
      const cs = corners(r), y1 = y0 + h;
      // 消隐用的实体：黑色体块，挡住它后面的线
      const q = (a, b, c, d) => solid.push(...a, ...b, ...c, ...a, ...c, ...d);
      const B = cs.map(([x, z]) => [x, y0, z]), T = cs.map(([x, z]) => [x, y1, z]);
      for (let i = 0; i < 4; i++) { const j = (i + 1) % 4; q(B[i], B[j], T[j], T[i]); }
      q(T[0], T[1], T[2], T[3]);
      const ring = (layer, y, b) => { for (let i = 0; i < 4; i++) { const [x1, z1] = cs[i], [x2, z2] = cs[(i + 1) % 4]; L(layer, x1, y, z1, x2, y, z2, b); } };
      ring(main, y0, .35); ring(main, y1, .75);
      for (const [x, z] of cs) L(main, x, y0, z, x, y1, z, .6);
      if (o.floor) for (let y = y0 + o.floor; y < y1 - .3; y += o.floor) ring(det, y, .42);
      if (o.mull) for (let i = 0; i < 4; i++) {
        const [x1, z1] = cs[i], [x2, z2] = cs[(i + 1) % 4], len = Math.hypot(x2 - x1, z2 - z1), n = Math.floor(len / o.mull);
        for (let k = 1; k < n; k++) { const t = k / n; L(det, x1 + (x2 - x1) * t, y0, z1 + (z2 - z1) * t, x1 + (x2 - x1) * t, y1, z1 + (z2 - z1) * t, .22); }
      }
      return y1;
    };
    const sub = (r, f, dx = 0) => ({ x: r.x + Math.cos(r.ang) * dx, z: r.z + Math.sin(r.ang) * dx, w: r.w * f, d: r.d * f, ang: r.ang });
    const circle = (layer, cx, y, cz, rr, b, seg = 36) => { for (let i = 0; i < seg; i++) { const a1 = i / seg * Math.PI * 2, a2 = (i + 1) / seg * Math.PI * 2; L(layer, cx + Math.cos(a1) * rr, y, cz + Math.sin(a1) * rr, cx + Math.cos(a2) * rr, y, cz + Math.sin(a2) * rr, b); } };

    const build = (r, h, type) => {
      const y0 = yAt(r.x, r.z);
      if (type === 'industry') {                           // 厂房：锯齿屋顶
        const top = mass(r, y0, h), n = Math.max(3, Math.round(r.w / 1.8)), c = Math.cos(r.ang), s = Math.sin(r.ang);
        for (let i = 0; i < n; i++) {
          const t1 = -r.w / 2 + i * r.w / n, t2 = t1 + r.w / n;
          for (const j of [-1, 1]) {
            const px = -s * j * r.d / 2, pz = c * j * r.d / 2;
            L(main, r.x + c * t1 + px, top, r.z + s * t1 + pz, r.x + c * t1 + px, top + 1, r.z + s * t1 + pz, .6);
            L(main, r.x + c * t1 + px, top + 1, r.z + s * t1 + pz, r.x + c * t2 + px, top, r.z + s * t2 + pz, .6);
          }
          L(det, r.x + c * t1 + s * r.d / 2, top + 1, r.z + s * t1 - c * r.d / 2, r.x + c * t1 - s * r.d / 2, top + 1, r.z + s * t1 + c * r.d / 2, .45);
        }
        return;
      }
      if (h > 10) {                                        // 塔楼：裙楼 + 退台塔身 + 屋顶设备
        const ph = 3.2; mass(r, y0, ph);
        const t = sub(r, .68), top = mass(t, y0 + ph, h - ph, { floor: 1.8, mull: 1.5 });
        mass(sub(r, .26), top, .8);
        if (h > 14) L(det, r.x, top + .8, r.z, r.x, top + 3.6, r.z, .7);
        return;
      }
      mass(r, y0, h, { floor: h > 4 ? 1.8 : 0, mull: h > 6 ? 1.8 : 0 });
    };

    // 地标：医院、学校、文化中心先占位，沿最近道路摆正
    const nearestRoad = (x, z) => roads.reduce((b, s) => (distSeg(x, z, s) < distSeg(x, z, b) ? s : b));
    const landmark = (nd, kind) => {
      const [nx, nz] = nxz(nd);
      for (let tries = 0; tries < 80; tries++) {
        const ang0 = rand() * Math.PI * 2, rad = R(7.5, 11), x = nx + Math.cos(ang0) * rad, z = nz + Math.sin(ang0) * rad;
        const s = nearestRoad(x, z), ang = Math.atan2(s.z2 - s.z1, s.x2 - s.x1);
        const r = { x, z, ang, w: kind === 'school' ? 11 : 7.5, d: kind === 'school' ? 9 : 6.5 };
        if (!fits(r)) continue;
        placed.push(r);
        const y0 = yAt(x, z), c = Math.cos(ang), sn = Math.sin(ang);
        if (kind === 'hospital') {                          // 医院：主楼 + 侧翼，屋顶十字、停机坪
          const a = sub(r, 1); a.d = r.d * .5; const top = mass({ ...a, x: x + sn * r.d * .22, z: z - c * r.d * .22 }, y0, 10, { floor: 1.4, mull: 1.2 });
          mass({ x: x - c * r.w * .25 - sn * r.d * .22, z: z - sn * r.w * .25 + c * r.d * .22, w: r.w * .45, d: r.d * .5, ang }, y0, 6, { floor: 1.4 });
          const hx = x + sn * r.d * .22, hz = z - c * r.d * .22, k = 1.1;
          L(main, hx - c * k, top + .05, hz - sn * k, hx + c * k, top + .05, hz + sn * k, .95); L(main, hx + sn * k, top + .05, hz - c * k, hx - sn * k, top + .05, hz + c * k, .95);
          circle(det, hx + c * 2.2, top + .05, hz + sn * 2.2, .9, .6, 20);
        } else if (kind === 'school') {                     // 学校：教学楼 + 双跑道操场
          mass({ x: x + sn * r.d * .3, z: z - c * r.d * .3, w: r.w, d: r.d * .32, ang }, y0, 4.6, { floor: 1.5, mull: 1.2 });
          const tx = x - sn * r.d * .18, tz = z + c * r.d * .18, hl = r.w * .26, y = yAt(tx, tz) + .05;
          for (const [rr, layer, b] of [[2.6, main, .6], [1.9, det, .45]]) {
            for (const j of [-1, 1]) L(layer, tx - c * hl - sn * j * rr, y, tz - sn * hl + c * j * rr, tx + c * hl - sn * j * rr, y, tz + sn * hl + c * j * rr, b);
            for (const [k0, a0] of [[hl, -Math.PI / 2], [-hl, Math.PI / 2]]) for (let i = 0; i < 14; i++) {
              const a1 = a0 + i / 14 * Math.PI, a2 = a0 + (i + 1) / 14 * Math.PI;
              const p1 = [k0 + Math.cos(a1) * rr, Math.sin(a1) * rr], p2 = [k0 + Math.cos(a2) * rr, Math.sin(a2) * rr];
              L(layer, tx + c * p1[0] - sn * p1[1], y, tz + sn * p1[0] + c * p1[1], tx + c * p2[0] - sn * p2[1], y, tz + sn * p2[0] + c * p2[1], b);
            }
          }
        } else {                                           // 文化中心：方台 + 穹顶
          const top = mass(sub(r, .8), y0, 4, { floor: 2 }), rr = Math.min(r.w, r.d) * .32;
          for (let k = 0; k < 4; k++) { const a = k / 4 * Math.PI / 2; circle(k ? det : main, x, top + Math.sin(a) * rr * .85, z, Math.cos(a) * rr, k ? .5 : .85, 32); }
          for (let i = 0; i < 8; i++) { const a = i / 8 * Math.PI * 2; for (let k = 0; k < 6; k++) { const b1 = k / 6 * Math.PI / 2, b2 = (k + 1) / 6 * Math.PI / 2; L(main, x + Math.cos(a) * Math.cos(b1) * rr, top + Math.sin(b1) * rr * .85, z + Math.sin(a) * Math.cos(b1) * rr, x + Math.cos(a) * Math.cos(b2) * rr, top + Math.sin(b2) * rr * .85, z + Math.sin(a) * Math.cos(b2) * rr, .55); } }
        }
        return;
      }
    };
    for (const nd of nodes) {
      if (nd.type === 'hospital') landmark(nd, 'hospital');
      if (nd.type === 'school') landmark(nd, 'school');
      if (nd.type === 'public') landmark(nd, 'dome');
      if (nd.type === 'source') {                        // 水厂：三座圆形水池 + 泵房
        const [nx, nz] = nxz(nd);
        for (const [ox, oz, rr] of [[-9, -6, 3.2], [-9, 4.5, 3.2], [-16, -.8, 2.6]]) {
          const cx = nx + ox, cz = nz + oz, y0 = yAt(cx, cz);
          circle(main, cx, y0, cz, rr, .5); circle(main, cx, y0 + 3, cz, rr, .85); circle(det, cx, y0 + 1.5, cz, rr, .45);
          for (let i = 0; i < 8; i++) { const a = i / 8 * Math.PI * 2; L(main, cx + Math.cos(a) * rr, y0, cz + Math.sin(a) * rr, cx + Math.cos(a) * rr, y0 + 3, cz + Math.sin(a) * rr, .55); }
          placed.push({ x: cx, z: cz, w: rr * 2, d: rr * 2, ang: 0 });
        }
      }
    }

    // 沿街排布：每条道路两侧，从路口退开后按地块依次布楼，与道路平行、统一退线
    for (const s of roads) {
      const len = Math.hypot(s.x2 - s.x1, s.z2 - s.z1), ux = (s.x2 - s.x1) / len, uz = (s.z2 - s.z1) / len, ang = Math.atan2(uz, ux);
      for (const side of [-1, 1]) {
        let t = 4.2;
        while (t < len - 4.2) {
          const mx = s.x1 + ux * t, mz = s.z1 + uz * t, dist = district(mx, mz);
          const ind = dist.type === 'industry';
          const w = ind ? R(5.5, 8) : dist.h > 10 ? R(3.4, 4.6) : R(2.8, 4.4), d = ind ? R(4.5, 6) : dist.h > 10 ? R(3.4, 4.4) : R(3, 5.2);
          if (t + w > len - 4.2) break;
          const off = ROAD + SETBACK + d / 2, cx = s.x1 + ux * (t + w / 2) - uz * side * off, cz = s.z1 + uz * (t + w / 2) + ux * side * off;
          const r = { x: cx, z: cz, w, d, ang };
          if (fits(r)) {
            placed.push(r);
            const h = ind ? R(3, 4.4) : Math.max(2.4, dist.h * R(.78, 1.12));
            build(r, h, ind ? 'industry' : 'block');
            t += w + R(.7, 1.3);
          } else t += 1.2;
        }
      }
    }

    const mk = (layer, opacity) => {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(layer.pos, 3));
      g.setAttribute('color', new THREE.Float32BufferAttribute(layer.col, 3));
      const m = new THREE.LineBasicMaterial({ color: 0xb4c0ca, vertexColors: true, transparent: true, opacity, depthWrite: false, clippingPlanes: [this.cityClip] });
      return new THREE.LineSegments(g, m);
    };
    this.city = mk(main, .4); this.cityMat = this.city.material;
    this.cityDetail = mk(det, 0); this.cityDetailMat = this.cityDetail.material;
    this.city.userData.segments = (main.pos.length + det.pos.length) / 6;
    this.city.userData.buildings = placed.length;
    const sg = new THREE.BufferGeometry(); sg.setAttribute('position', new THREE.Float32BufferAttribute(solid, 3));
    this.citySolid = new THREE.Mesh(sg, new THREE.MeshBasicMaterial({ color: 0x000000, side: THREE.DoubleSide, clippingPlanes: [this.cityClip], polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }));
    this.citySolid.renderOrder = -1; this.city.renderOrder = 1; this.cityDetail.renderOrder = 1;
    this.cityScene.add(this.citySolid, this.city, this.cityDetail);
  }

  setFocus(on) { this.focusGoal = on ? 1 : 0; if (reduceMotion) this.focusK = this.focusGoal; }

  select(id) {
    this.selected = id;
    this.setFocus(!!id);
    this.setProbe(this.probe);
    if (id) this.focusPipe(id); else this.home();
    this.onSelect?.(id);
  }

  // 每帧：推进聚焦进度，切建筑、抬管网、画高差
  tickFocus(dt) {
    const g = this.focusGoal, speed = dt / 1.6;
    this.focusK = g > this.focusK ? Math.min(g, this.focusK + speed) : Math.max(g, this.focusK - speed);
    const k = this.focusK;
    // 进入时先切建筑再抬管网；退出时先落管网再长建筑（同一条曲线倒放）
    const cut = smooth(0, .62, k), lift = smooth(.3, 1, k);
    this.cityClip.constant = CITY_TOP + 1 - cut * (CITY_TOP + 4);
    const vis = 1 - smooth(.55, .7, k);
    if (this.cityMat) this.cityMat.opacity = .4 * vis;
    if (this.cityDetailMat) {                          // 细节层：镜头越近越清楚，远看自动隐去
      const dist = this.camera.position.distanceTo(this.controls.target) / this.camera.zoom;
      this.cityDetailMat.opacity = .45 * vis * (1 - smooth(130, 240, dist));
    }
    this.dyn.position.y = LIFT * lift;
    for (const dl of this.drops) { if (!dl.isFoot) dl.scale.y = Math.max(.001, LIFT * lift); dl.material.opacity = (dl.isFoot ? .7 : .55) * lift; }
    if (this.shadow) this.shadow.material.opacity = .32 * lift;
  }

  // 高差：每个节点一条落地虚线，地面上一份管网投影
  buildGround(d, nm, closed) {
    const pts = [];
    for (const p of d.pipes) { if (closed.has(p.id)) continue; const A = this.node3(nm[p.a], .05), B = this.node3(nm[p.b], .05); pts.push(A, B); }
    this.shadow = new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: 0xbfe6ff, transparent: true, opacity: 0, depthWrite: false }));
    this.ground.add(this.shadow);
    for (const n of d.nodes) {
      const b = this.node3(n, .3);
      const dl = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 1, 0)]), new THREE.LineDashedMaterial({ color: 0xcfe3f2, dashSize: .04, gapSize: .05, transparent: true, opacity: 0 }));
      dl.computeLineDistances(); dl.position.copy(b); this.ground.add(dl); this.drops.push(dl);
      const foot = new THREE.Mesh(new THREE.RingGeometry(.5, .7, 24), new THREE.MeshBasicMaterial({ color: 0xbfe6ff, transparent: true, opacity: .0, side: THREE.DoubleSide }));
      foot.rotation.x = -Math.PI / 2; foot.position.copy(b); this.ground.add(foot); this.drops.push(Object.assign(foot, { isFoot: true }));
    }
  }

  intro() {
    if (reduceMotion || this.introDone) return;
    this.introDone = true;
    const from = new THREE.Vector3(10, 360, 430), to = this.camera.position.clone(), t0 = performance.now(), dur = 2800;
    this.camera.position.copy(from); this.controls.autoRotate = false; this.flying = true;
    const step = now => {
      const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 4);
      this.camera.position.lerpVectors(from, to, e);
      if (k < 1) requestAnimationFrame(step); else { this.flying = false; this.controls.autoRotate = true; }
    };
    requestAnimationFrame(step);
  }

  node3(n, lift = 0) { return new THREE.Vector3((n.x - CX) * S, elevY(n.z) + lift, (n.y - CY) * S); }

  clear() {
    for (const o of [...this.dyn.children]) {
      o.traverse(c => { c.geometry?.dispose?.(); if (c.material) [].concat(c.material).forEach(m => m.dispose()); if (c.isCSS2DObject) c.element.remove(); });
      this.dyn.remove(o);
    }
    this.pickables = []; this.pipeMeshes.clear(); this.streaks = []; this.shocks = [];
    if (this.ground) { this.ground.traverse(c => { c.geometry?.dispose?.(); c.material?.dispose?.(); }); this.scene.remove(this.ground); }
    this.ground = new THREE.Group(); this.scene.add(this.ground); this.drops = [];
  }

  /* ---------- 每次推演或切换方案时重建动态层 ---------- */
  update(d, result, option, fresh = false) {
    this.buildTerrain(d.nodes);
    this.buildCity(d.nodes, d.pipes);
    this.clear();
    this.pulseAt = this.clock.elapsedTime;
    const hn = Object.fromEntries(d.healthy.nodes.map(n => [n.id, n]));
    const nm = Object.fromEntries(d.nodes.map(n => [n.id, n]));
    const pn = Object.fromEntries(result.nodes.map(n => [n.id, n]));
    const flows = result.pipe_flows;
    const qmax = Math.max(1, ...Object.values(flows).map(Math.abs));
    const closed = new Set(option?.closed || []);
    const sensors = new Set(d.sensor_design?.optimized || []);
    const boost = option?.boost || 0;
    const headOf = n => n.type === 'source' ? d.source_head + boost : (pn[n.id]?.head ?? n.z);
    const capY = n => elevY(headOf(n));
    this.tintTerrain(d, pn);

    // 管道
    for (const p of d.pipes) {
      const a = nm[p.a], b = nm[p.b], A = this.node3(a, .25), B = this.node3(b, .25);
      const q = flows[p.id] ?? 0, mag = Math.abs(q), t = Math.sqrt(mag / qmax);
      const isClosed = closed.has(p.id), isFault = p.id === d.fault && !isClosed;
      const radius = 0.06 + p.diameter * 0.75;
      const curve = new THREE.LineCurve3(A, B);
      const color = isFault ? C.fault.clone() : C.pipeLo.clone().lerp(C.pipeHi, 0.25 + 0.75 * t);
      const tube = new THREE.Mesh(new THREE.TubeGeometry(curve, 1, radius, 8, false),
        new THREE.MeshBasicMaterial({ color, transparent: true, opacity: isClosed ? 0.0 : (isFault ? 1 : 0.5 + 0.45 * t) }));
      tube.userData = { pipe: p.id, base: color.clone(), opacity: tube.material.opacity };
      this.dyn.add(tube); this.pickables.push(tube); this.pipeMeshes.set(p.id, tube);
      if (!isClosed && (t > .35 || isFault)) {
        const glow = new THREE.Mesh(new THREE.TubeGeometry(curve, 1, radius * 4.5, 8, false),
          new THREE.MeshBasicMaterial({ color: isFault ? C.fault : C.ice, transparent: true, opacity: isFault ? .14 : .05 * t, blending: THREE.AdditiveBlending, depthWrite: false }));
        this.dyn.add(glow);
      }
      if (isClosed) {
        const dl = new THREE.Line(new THREE.BufferGeometry().setFromPoints([A, B]), new THREE.LineDashedMaterial({ color: C.closed, dashSize: 1.2, gapSize: 1 }));
        dl.computeLineDistances(); this.dyn.add(dl);
        for (const k of [.18, .82]) {
          const v = new THREE.Mesh(new THREE.OctahedronGeometry(1.25, 0), new THREE.MeshBasicMaterial({ color: 0xffffff }));
          v.position.lerpVectors(A, B, k); v.scale.set(1, 1.6, 1); this.dyn.add(v);
        }
        continue;
      }
      if (mag > 0.05) {
        const [s, e] = q >= 0 ? [A, B] : [B, A];
        const n = Math.round(3 + 14 * t), len = A.distanceTo(B);
        const speed = (4 + 26 * t) / len;            // 每秒走过管长的比例
        for (let i = 0; i < n; i++) this.streaks.push({ s, e, u: i / n + Math.random() * .5 / n, speed, tail: Math.min(.35, 5.5 / len), fault: isFault, t });
      }
    }
    this.buildStreaks();
    this.buildGround(d, nm, closed);
    if (fresh) this.startSweep(d, nm, closed);

    // 节点：地面环 + 测压管竖线 + 顶帽
    const hgl = [];
    for (const n of d.nodes) {
      const p = pn[n.id], isSrc = n.type === 'source';
      const ratio = p?.ratio ?? 100, conn = p?.connected !== false;
      const st = isSrc ? 'source' : (!conn || ratio < 60) ? 'crit' : ratio < 99.5 ? 'warn' : 'ok';
      const col = st === 'crit' ? C.fault : st === 'warn' ? C.warn : C.ok;
      const base = this.node3(n, .3), top = new THREE.Vector3(base.x, capY(n), base.z);
      const g = new THREE.Group(); g.userData.node = n.id;
      const ring = new THREE.Mesh(new THREE.RingGeometry(isSrc ? 2.4 : 1.1, isSrc ? 2.9 : 1.5, 40), new THREE.MeshBasicMaterial({ color: isSrc ? 0xffffff : col, side: THREE.DoubleSide }));
      ring.rotation.x = -Math.PI / 2; ring.position.copy(base); g.add(ring);
      const stem = new THREE.Line(new THREE.BufferGeometry().setFromPoints([base, top]), new THREE.LineBasicMaterial({ color: isSrc ? 0xffffff : col, transparent: true, opacity: .85 }));
      g.add(stem);
      const cap = new THREE.Mesh(isSrc ? new THREE.BoxGeometry(2.2, 0.5, 2.2) : new THREE.CylinderGeometry(.75, .75, .22, 24), new THREE.MeshBasicMaterial({ color: isSrc ? 0xffffff : col }));
      cap.position.copy(top); g.add(cap);
      // 正常工况水头：空心刻度；与当前水头之间的琥珀色段 = 这次故障造成的压力损失
      const h0 = hn[n.id];
      if (!isSrc && h0) {
        const gy = elevY(h0.head), drop = gy - top.y;
        if (drop > 0.25) {
          const seg = new THREE.Mesh(new THREE.CylinderGeometry(.2, .2, drop, 8, 1, true), new THREE.MeshBasicMaterial({ color: C.warn, transparent: true, opacity: .9 }));
          seg.position.set(top.x, top.y + drop / 2, top.z); g.add(seg);
          const tick = new THREE.Mesh(new THREE.RingGeometry(.75, .98, 32), new THREE.MeshBasicMaterial({ color: 0xffffff, side: THREE.DoubleSide, transparent: true, opacity: .75 }));
          tick.rotation.x = -Math.PI / 2; tick.position.set(top.x, gy, top.z); g.add(tick);
        }
      }
      const hitH = Math.max(top.y, h0 ? elevY(h0.head) : top.y) - base.y;
      const hitbox = new THREE.Mesh(new THREE.CylinderGeometry(1.8, 1.8, hitH + 2, 8), new THREE.MeshBasicMaterial({ visible: false }));
      hitbox.position.set(base.x, base.y + hitH / 2, base.z); hitbox.userData.node = n.id;
      g.add(hitbox); this.pickables.push(hitbox);
      if (sensors.has(n.id)) {
        const sr = new THREE.Mesh(new THREE.RingGeometry(2.6, 2.75, 64, 1, 0, Math.PI * 1.6), new THREE.MeshBasicMaterial({ color: 0xbfe6ff, side: THREE.DoubleSide, transparent: true, opacity: .8 }));
        sr.rotation.x = -Math.PI / 2; sr.position.copy(base); sr.userData.spin = true; g.add(sr);
      }
      const div = document.createElement('div');
      const major = isSrc || st !== 'ok' || ['hospital', 'school'].includes(n.type);
      div.className = `lbl3 ${st} ${major ? 'major' : 'minor'}`;
      div.innerHTML = major ? `<b>${n.name}</b><span>${isSrc ? `水头 ${(d.source_head + boost).toFixed(0)} m` : conn ? `${(p?.pressure ?? 0).toFixed(1)} m` : '断水'}</span>` : `<b>${n.name}</b>`;
      const lbl = new CSS2DObject(div); lbl.position.set(top.x, top.y + 1.6, top.z); lbl.center.set(.5, 1); g.add(lbl);
      this.dyn.add(g);
      hgl.push([n.id, top]);
    }
    // 水力坡度线：相连节点的水头顶点连线（已关阀的管段不连）
    const top = Object.fromEntries(hgl);
    const hp = [];
    for (const p of d.pipes) if (!closed.has(p.id)) hp.push(top[p.a], top[p.b]);
    const hglLine = new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(hp), new THREE.LineDashedMaterial({ color: C.hgl, dashSize: .5, gapSize: .7, transparent: true, opacity: .45 }));
    hglLine.computeLineDistances(); this.dyn.add(hglLine); this.hgl = hglLine;

    // 漏点：红色光柱 + 地面冲击环
    const fp = d.pipes.find(x => x.id === d.fault);
    if (fp && !closed.has(fp.id)) {
      const M = this.node3(nm[fp.a], .3).lerp(this.node3(nm[fp.b], .3), .5);
      const core = new THREE.Mesh(new THREE.SphereGeometry(.9, 20, 12), new THREE.MeshBasicMaterial({ color: 0xff6a5c }));
      core.position.copy(M); this.dyn.add(core);
      const beam = new THREE.Mesh(new THREE.CylinderGeometry(.12, .12, 30, 8, 1, true), new THREE.MeshBasicMaterial({ color: C.fault, transparent: true, opacity: .55 }));
      beam.position.set(M.x, M.y + 15, M.z); this.dyn.add(beam);
      for (let i = 0; i < 3; i++) {
        const sh = new THREE.Mesh(new THREE.RingGeometry(.92, 1, 72), new THREE.MeshBasicMaterial({ color: C.fault, side: THREE.DoubleSide, transparent: true, opacity: .8, depthWrite: false }));
        sh.rotation.x = -Math.PI / 2; sh.position.copy(M); sh.userData.phase = i / 3; this.dyn.add(sh); this.shocks.push(sh);
      }
      const div = document.createElement('div'); div.className = 'lbl3 leak';
      div.innerHTML = `<b>漏点 ${fp.id}</b><span>${d.leak_lps.toFixed(0)} L/s 设定</span>`;
      const l = new CSS2DObject(div); l.position.set(M.x, M.y + 31, M.z); l.center.set(.5, 1); this.dyn.add(l);
    }
    this.setProbe(this.probe);
    this.intro();
    if (reduceMotion) this.renderOnce();
  }

  buildStreaks() {
    const n = this.streaks.length;
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(n * 6), 3));
    const col = new Float32Array(n * 6);
    this.streaks.forEach((s, i) => {
      const c = s.fault ? new THREE.Color(1, .5, .45) : C.ice.clone().multiplyScalar(.6 + .7 * s.t);
      col.set([c.r, c.g, c.b, 0, 0, 0], i * 6);         // 头亮尾暗，叠加混合下形成拖尾
    });
    g.setAttribute('color', new THREE.BufferAttribute(col, 3));
    this.streakMesh = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false }));
    this.dyn.add(this.streakMesh);
    this.tickStreaks(0);
  }

  tickStreaks(dt) {
    if (!this.streakMesh) return;
    const pos = this.streakMesh.geometry.attributes.position, a = new THREE.Vector3(), b = new THREE.Vector3();
    this.streaks.forEach((s, i) => {
      s.u = (s.u + dt * s.speed) % 1;
      const u2 = Math.max(0, s.u - s.tail);
      a.lerpVectors(s.s, s.e, s.u); b.lerpVectors(s.s, s.e, u2);
      a.y += .05; b.y += .05;
      pos.setXYZ(i * 2, a.x, a.y, a.z); pos.setXYZ(i * 2 + 1, b.x, b.y, b.z);
    });
    pos.needsUpdate = true;
  }

  setProbe(id) {
    this.probe = id;
    for (const [pid, m] of this.pipeMeshes) {
      const on = pid === id || pid === this.hover || pid === this.selected;
      m.material.color.copy(on ? new THREE.Color(0xffffff) : m.userData.base);
      m.material.opacity = on ? 1 : m.userData.opacity;
      m.scale.setScalar(1);
    }
    if (reduceMotion) this.renderOnce();
  }

  pick() {
    if (this.mouse.x < -2) { if (this.hoverKey) { this.hover = null; this.hoverKey = null; this.setProbe(this.probe); this.onHover?.(null); } return; }
    this.ray.setFromCamera(this.mouse, this.camera);
    const hit = this.ray.intersectObjects(this.pickables, false)[0];
    const ud = hit?.object.userData || {};
    const key = ud.pipe ? 'p:' + ud.pipe : ud.node ? 'n:' + ud.node : null;
    if (key !== this.hoverKey) {
      this.hoverKey = key; this.hover = ud.pipe || null; this.setProbe(this.probe);
      this.labels.domElement.style.cursor = ud.pipe ? 'pointer' : 'grab';
    }
    if (key) this.onHover?.(key, this.mousePx); else if (this._hadTip) this.onHover?.(null);
    this._hadTip = !!key;
  }

  renderOnce() { this.tickFocus(1); this.controls.update(); this.composer.render(); this.labels.render(this.scene, this.camera); }

  loop() {
    requestAnimationFrame(this.loop);
    const dt = Math.min(this.clock.getDelta(), .05);
    if (document.hidden || !this.host.offsetParent) return;
    if (this.tw) {
      const k = Math.min(1, (performance.now() - this.tw.t0) / this.tw.dur), e = k < .5 ? 4 * k ** 3 : 1 - (-2 * k + 2) ** 3 / 2;
      this.controls.target.lerpVectors(this.tw.ft, this.tw.tt, e); this.camera.position.lerpVectors(this.tw.fp, this.tw.tp, e);
      if (k >= 1) { const f = this.tw.then; this.tw = null; f?.(); }
    }
    this.controls.update();
    this.tickFocus(dt);
    if (!reduceMotion) {
      this.tickStreaks(dt);
      const t = this.clock.elapsedTime;
      for (const sh of this.shocks) {
        const k = ((t - (this.pulseAt || 0)) * .45 + sh.userData.phase) % 1;
        sh.scale.setScalar(1 + k * 16); sh.material.opacity = .85 * (1 - k) ** 1.6;
      }
      this.dyn.traverse(o => { if (o.userData.spin) o.rotation.z += dt * .6; });
      if (this.sweepAt != null) {
        const s = t - this.sweepAt, W = .34;
        for (const [pid, m] of this.pipeMeshes) {
          if (pid === this.probe || pid === this.hover || pid === this.selected) continue;
          const k = Math.max(0, 1 - Math.abs(s - m.userData.delay) / W);
          m.material.color.copy(m.userData.base).lerp(WHITE, k);
          m.material.opacity = Math.max(m.userData.opacity, k);
        }
        if (s > 3.2) { this.sweepAt = null; this.setProbe(this.probe); }
      }
      if (this.hgl) { const a = Math.max(0, 1 - (t - (this.pulseAt || 0)) / 1.4); this.hgl.material.opacity = .4 + .55 * a; }
    }
    this.pick();
    this.composer.render();
    this.labels.render(this.scene, this.camera);
    const az = THREE.MathUtils.radToDeg(this.controls.getAzimuthalAngle());
    const po = THREE.MathUtils.radToDeg(this.controls.getPolarAngle());
    // 罗盘刻度字只显示朝向镜头的半圈，远侧会落在管网标签上
    if (this.compass && (this._f || 0) % 6 === 0) {
      const camD = this.camera.position.distanceTo(this.controls.target);
      for (const o of this.compass) o.visible = o.position.distanceTo(this.camera.position) < camD + 20;
    }
    if (this.hud && (this._f = (this._f || 0) + 1) % 6 === 0) this.hud.textContent = `方位 ${((az + 360) % 360).toFixed(0).padStart(3, '0')}°　俯角 ${(90 - po).toFixed(0)}°`;
  }

  resetView() { this.camera.position.set(-58, 118, 222); this.controls.target.set(0, 10, 0); }
}

function webglOK() { try { const c = document.createElement('canvas'); return !!(c.getContext('webgl2') || c.getContext('webgl')); } catch { return false; } }

const host = document.getElementById('net3d');
if (host && webglOK()) {
  window.agx3d = new Net3D(host, document.getElementById('hudView'));
  window.dispatchEvent(new Event('net3d-ready'));
} else {
  window.dispatchEvent(new Event('net3d-unavailable'));
}
