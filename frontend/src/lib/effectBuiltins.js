// Built-in profile effects and starter templates.
// Every effect is plain HTML + CSS + JS so users can duplicate any built-in
// effect into the live Studio, inspect its code, and tweak it freely.

const CELESTIAL_HTML = `<div class="haze"></div>
<svg id="scene" aria-hidden="true"></svg>`;

const CELESTIAL_CSS = `.haze {
  position: absolute;
  inset: 0;
  mix-blend-mode: screen;
  opacity: 0;
  background:
    radial-gradient(45% 60% at 25% 0%, rgba(var(--glow-rgb), 0.16), transparent 70%),
    radial-gradient(35% 50% at 85% 10%, rgba(var(--glow-rgb), 0.12), transparent 70%);
  animation: pfxFade 1.6s ease-out 0.1s forwards;
}

#scene {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  overflow: visible;
}
#scene * { transform-box: view-box; }

@keyframes pfxFade { to { opacity: 1; } }
.pfx-fade { opacity: 0; animation: pfxFade 1.2s ease-out var(--delay, 0s) forwards; }

.pfx-twinkle { animation: pfxTwinkle var(--tw, 2.4s) ease-in-out var(--td, 0s) 3; }
@keyframes pfxTwinkle {
  0%, 100% { transform: scale(1) rotate(0deg); opacity: 1; }
  50%      { transform: scale(0.35) rotate(45deg); opacity: 0.25; }
}

.pfx-glitter { opacity: 0; animation: pfxGlitter var(--gd, 5s) linear var(--gdelay, 0s) 1; }
@keyframes pfxGlitter {
  0%   { transform: translate(0, -20px); opacity: 0; }
  10%  { opacity: 0.9; }
  100% { transform: translate(var(--gx, 10px), var(--gy, 300px)); opacity: 0; }
}

@media (prefers-reduced-motion: reduce) {
  .haze, .pfx-fade { animation: none; opacity: 1; }
  .pfx-twinkle { animation: none; }
  .pfx-glitter { display: none; }
}`;

const CELESTIAL_JS = `// Celestial: rope-simulated silk drapes, hanging crescent moons, star ornament,
// twinkling sparkles, and a gentle shower of glitter.
const { w, h, avoid, seed, rng, starPath, reducedMotion, onCleanup } = ctx;
const svg = document.getElementById("scene");
svg.setAttribute("width", w);
svg.setAttribute("height", h);
svg.setAttribute("viewBox", \`0 0 \${w} \${h}\`);

const NS = "http://www.w3.org/2000/svg";
const el = (tag, attrs = {}, parent = null) => {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) node.setAttribute(k, String(v));
  }
  if (parent) parent.appendChild(node);
  return node;
};

// --- Tiny Verlet rope simulation ---
const GRAVITY = 1400, STEP = 1 / 240, DAMP = 0.996, ITER = 14;
const PENDANT = { grav: 0.4, damp: 0.987 };

function createWorld() {
  const pts = [], links = [];
  return {
    pts,
    point(x, y, inv = 1, release = 0, { grav = 1, damp = DAMP } = {}) {
      pts.push({ x, y, px: x, py: y, inv, release, grav, damp });
      return pts.length - 1;
    },
    link(a, b, len) { links.push([a, b, len]); },
    step(t) {
      let moved = 0;
      for (const p of pts) {
        if (!p.inv || t < p.release) { p.px = p.x; p.py = p.y; continue; }
        const vx = (p.x - p.px) * p.damp, vy = (p.y - p.py) * p.damp;
        p.px = p.x; p.py = p.y;
        p.x += vx;
        p.y += vy + GRAVITY * p.grav * STEP * STEP;
      }
      for (let k = 0; k < ITER; k++) {
        for (const [a, b, len] of links) {
          const pa = pts[a], pb = pts[b];
          const ia = t < pa.release ? 0 : pa.inv, ib = t < pb.release ? 0 : pb.inv;
          if (!ia && !ib) continue;
          const dx = pb.x - pa.x, dy = pb.y - pa.y, d = Math.hypot(dx, dy);
          if (d <= len || !d) continue;
          const f = (d - len) / d / (ia + ib);
          pa.x += dx * f * ia; pa.y += dy * f * ia;
          pb.x -= dx * f * ib; pb.y -= dy * f * ib;
        }
      }
      for (const p of pts) moved = Math.max(moved, Math.abs(p.x - p.px) + Math.abs(p.y - p.py));
      return moved;
    },
  };
}

const ropePath = (pts, ids) => {
  const p = ids.map(i => pts[i]);
  let d = \`M\${p[0].x.toFixed(1)} \${p[0].y.toFixed(1)}\`;
  for (let i = 1; i < p.length - 1; i++) {
    const mx = (p[i].x + p[i + 1].x) / 2, my = (p[i].y + p[i + 1].y) / 2;
    d += \`Q\${p[i].x.toFixed(1)} \${p[i].y.toFixed(1)} \${mx.toFixed(1)} \${my.toFixed(1)}\`;
  }
  const e = p[p.length - 1];
  return d + \`L\${e.x.toFixed(1)} \${e.y.toFixed(1)}\`;
};
const hangAngle = (a, b) => (Math.atan2(-(b.x - a.x), b.y - a.y) * 180) / Math.PI;

// --- Seeded layout ---
const rand = rng(seed);
const r = (a, b) => a + rand() * (b - a);
const clear = x => !avoid || x < avoid.x1 || x > avoid.x2;

const drapes = [];
for (const front of [false, true]) {
  let x = -r(10, 60);
  while (x < w) {
    const span = r(80, 220), slack = front ? r(1.03, 1.11) : r(1.05, 1.15);
    const n = Math.max(8, Math.round((span * slack) / 8));
    const every = Math.round(r(3, 6));
    drapes.push({
      x1: x, x2: x + span, y1: r(-3, 1), y2: r(-3, 1), front, slack, n,
      beads: Array.from({ length: n }, (_, i) => i).filter(i => i > 1 && i < n - 2 && i % every === 0),
      delay: 0.05 + Math.max(0, x / w) * 0.35 + (front ? 0.08 : 0),
      drips: Array.from({ length: rand() < 0.65 ? (rand() < 0.35 ? 2 : 1) : 0 },
        () => ({ at: r(0.2, 0.8), len: r(10, 48) })).filter(dr => clear(x + span * dr.at)),
      charm: front && rand() < 0.5 && clear(x + span / 2),
    });
    x += span;
  }
}

const from = avoid ? Math.min(avoid.x2 + 10, w * 0.6) : 0;
const moonCount = Math.max(2, Math.round((w - from) / 220));
const moons = Array.from({ length: moonCount }, (_, i) => {
  const x = from + (i + 0.5) * ((w - from) / moonCount) + r(-14, 14);
  return { x, len: r(30, 64), size: r(6, 8.5), delay: 0.35 + i * 0.15 + r(0, 0.1), dir: x < w / 2 ? 1 : -1 };
});
const ornament = { x: w - Math.min(90, w * 0.2), len: r(34, 48), delay: 0.5 };
const sparkles = Array.from({ length: Math.round(w / 45) }, () => {
  const edge = rand() < 0.5;
  return {
    x: edge ? (rand() < 0.5 ? r(6, 40) : r(w - 40, w - 6)) : r(20, w - 20),
    y: edge ? r(16, h - 10) : r(8, Math.min(h, 120)),
    size: r(2.5, 5.5), dur: r(1.6, 3.4), delay: r(0, 3),
  };
});
const glitter = Array.from({ length: Math.round(w / 60) }, () => ({
  x: r(0, w), size: r(0.5, 1.3), dur: r(3, 6), delay: r(0.3, 2.5), drift: r(-25, 25),
}));

// --- Build SVG defs & nodes ---
const THREAD = "rgba(var(--glow-rgb), 0.55)";
const defs = el("defs", {}, svg);
const grad = el("linearGradient", { id: "pfx-silver", x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
el("stop", { offset: 0, "stop-color": "#ffffff" }, grad);
el("stop", { offset: 1, style: "stop-color: rgb(var(--glow-rgb))" }, grad);

const fGlow = el("filter", { id: "pfx-glow", x: "-50%", y: "-50%", width: "200%", height: "200%" }, defs);
el("feGaussianBlur", { stdDeviation: "1.6", result: "b" }, fGlow);
const m1 = el("feMerge", {}, fGlow);
el("feMergeNode", { in: "b" }, m1);
el("feMergeNode", { in: "SourceGraphic" }, m1);

const fBig = el("filter", { id: "pfx-bigglow", x: "-100%", y: "-100%", width: "300%", height: "300%" }, defs);
el("feGaussianBlur", { stdDeviation: "4", result: "b" }, fBig);
const m2 = el("feMerge", {}, fBig);
el("feMergeNode", { in: "b" }, m2);
el("feMergeNode", { in: "b" }, m2);
el("feMergeNode", { in: "SourceGraphic" }, m2);

moons.forEach((m, i) => {
  const mask = el("mask", { id: \`pfx-moon-\${i}\`, maskContentUnits: "userSpaceOnUse" }, defs);
  el("rect", { x: -m.size * 2, y: -m.size, width: m.size * 4, height: m.size * 4, fill: "white" }, mask);
  el("circle", { cx: m.size * 0.45, cy: m.size * 0.75, r: m.size * 0.85, fill: "black" }, mask);
});

const world = createWorld();
const strand = (fromId, n, seg, inv, release, endInv = inv, feel) => {
  const ids = [fromId];
  const p = world.pts[fromId];
  for (let k = 1; k <= n; k++) {
    ids.push(world.point(p.x, p.y, k === n ? endInv : inv, release, feel));
    world.link(ids[k - 1], ids[k], seg);
  }
  return ids;
};
const pendant = ({ x, len, dir, delay }, endInv, segs = 6) => {
  const seg = len / segs;
  const ids = [world.point(x, -1, 0)];
  for (let k = 1; k <= segs; k++) {
    ids.push(world.point(x + dir * k * seg, -1, k === segs ? endInv : 1, delay, PENDANT));
    world.link(ids[k - 1], ids[k], seg);
  }
  return ids;
};

const refs = {};
const simDrapes = drapes.map((d, i) => {
  const g = el("g", { class: "pfx-fade", style: \`--delay:\${d.delay}s\` }, svg);
  refs[\`d\${i}\`] = el("path", {
    fill: "none", stroke: "url(#pfx-silver)",
    "stroke-width": d.front ? 0.95 : 0.65,
    "stroke-opacity": d.front ? 0.9 : 0.45,
    filter: d.front ? "url(#pfx-glow)" : undefined,
  }, g);
  const span = d.x2 - d.x1, len = span * d.slack;
  const ids = [];
  for (let k = 0; k < d.n; k++) {
    const t = k / (d.n - 1);
    ids.push(world.point(d.x1 + span * t, d.y1 + (d.y2 - d.y1) * t, k === 0 || k === d.n - 1 ? 0 : 1, d.delay));
    if (k) world.link(ids[k - 1], ids[k], len / (d.n - 1));
  }
  const drips = d.drips.map((dr, j) => {
    const dg = el("g", {}, g);
    refs[\`d\${i}r\${j}\`] = el("path", { fill: "none", stroke: THREAD, "stroke-width": ".6" }, dg);
    refs[\`d\${i}r\${j}e\`] = el("circle", { r: "1.5", fill: "url(#pfx-silver)", filter: "url(#pfx-glow)" }, dg);
    const m = Math.max(3, Math.round(dr.len / 6));
    return strand(ids[Math.round(dr.at * (d.n - 1))], m, dr.len / m, 1, d.delay, 0.5);
  });
  d.beads.forEach((_, j) => {
    refs[\`d\${i}b\${j}\`] = el("circle", { r: j % 3 ? 1 : 1.4, fill: "url(#pfx-silver)", opacity: d.front ? 1 : 0.6 }, g);
  });
  let charm = null;
  if (d.charm) {
    refs[\`d\${i}c\`] = el("path", { fill: "none", stroke: THREAD, "stroke-width": ".6" }, g);
    const cg = el("g", {}, g);
    el("path", { d: "M0 0l3 5-3 6-3-6z", fill: "url(#pfx-silver)", filter: "url(#pfx-glow)" }, cg);
    refs[\`d\${i}ce\`] = cg;
    charm = strand(ids[Math.floor(d.n / 2)], 2, 5, 1, d.delay, 0.4, PENDANT);
  }
  return { ids, drips, charm, beads: d.beads.map(bi => ids[bi]) };
});

const simMoons = moons.map((m, i) => {
  const g = el("g", { class: "pfx-fade", style: \`--delay:\${m.delay}s\` }, svg);
  refs[\`m\${i}\`] = el("path", { fill: "none", stroke: THREAD, "stroke-width": ".7" }, g);
  const mg = el("g", {}, g);
  el("circle", { cy: -1, r: 1.6, fill: "url(#pfx-silver)" }, mg);
  el("circle", { cy: m.size, r: m.size, fill: "url(#pfx-silver)", mask: \`url(#pfx-moon-\${i})\`, filter: "url(#pfx-glow)" }, mg);
  refs[\`m\${i}e\`] = mg;
  return pendant(m, 0.25);
});

const og = el("g", { class: "pfx-fade", style: \`--delay:\${ornament.delay}s\` }, svg);
refs.o = el("path", { fill: "none", stroke: THREAD, "stroke-width": ".7" }, og);
const oEnd = el("g", {}, og);
const oStar = el("g", { filter: "url(#pfx-bigglow)", transform: "translate(0 15)" }, oEnd);
el("path", { d: starPath(15), fill: "url(#pfx-silver)" }, oStar);
el("path", { d: starPath(8), transform: "rotate(45)", fill: "url(#pfx-silver)", opacity: ".8" }, oStar);
el("circle", { r: 2.4, fill: "white" }, oStar);
refs.oe = oEnd;
const simOrnament = pendant({ ...ornament, dir: -1 }, 0.12, 7);

const spG = el("g", { class: "pfx-fade", style: "--delay:0.4s" }, svg);
sparkles.forEach(s => {
  const sg = el("g", {
    class: "pfx-twinkle", filter: "url(#pfx-glow)",
    style: \`transform-origin:\${s.x}px \${s.y}px;--tw:\${s.dur}s;--td:\${s.delay}s\`,
  }, spG);
  el("path", { d: starPath(s.size), transform: \`translate(\${s.x} \${s.y})\`, fill: "url(#pfx-silver)" }, sg);
});
glitter.forEach(g => {
  el("circle", {
    class: "pfx-glitter", cx: g.x, cy: 0, r: g.size, fill: "white",
    style: \`--gd:\${g.dur}s;--gdelay:\${g.delay}s;--gx:\${g.drift}px;--gy:\${h + 20}px\`,
  }, svg);
});

// --- Animate ropes until settled ---
const pts = world.pts;
const setPath = (k, ids) => refs[k]?.setAttribute("d", ropePath(pts, ids));
const setDot = (k, id) => { refs[k]?.setAttribute("cx", pts[id].x); refs[k]?.setAttribute("cy", pts[id].y); };
const setHang = (k, ids) => {
  const a = pts[ids[ids.length - 2]], b = pts[ids[ids.length - 1]];
  refs[k]?.setAttribute("transform", \`translate(\${b.x} \${b.y}) rotate(\${hangAngle(a, b)})\`);
};
const paint = () => {
  simDrapes.forEach((d, i) => {
    setPath(\`d\${i}\`, d.ids);
    d.beads.forEach((id, j) => setDot(\`d\${i}b\${j}\`, id));
    d.drips.forEach((ids, j) => { setPath(\`d\${i}r\${j}\`, ids); setDot(\`d\${i}r\${j}e\`, ids[ids.length - 1]); });
    if (d.charm) { setPath(\`d\${i}c\`, d.charm); setHang(\`d\${i}ce\`, d.charm); }
  });
  simMoons.forEach((ids, i) => { setPath(\`m\${i}\`, ids); setHang(\`m\${i}e\`, ids); });
  setPath("o", simOrnament); setHang("oe", simOrnament);
};

if (reducedMotion) {
  for (const p of pts) p.release = 0;
  for (let i = 0; i < 10 / STEP; i++) world.step(i * STEP);
  paint();
} else {
  let t = 0, still = 0, raf = 0, last = null;
  const frame = now => {
    if (last == null) last = now;
    const target = t + Math.min((now - last) / 1000, 0.05);
    last = now;
    while (t < target) {
      const moved = world.step(t);
      t += STEP;
      still = pts.every(p => t >= p.release) && moved < 0.004 ? still + STEP : 0;
    }
    paint();
    if (still < 0.5 && t < 10) raf = requestAnimationFrame(frame);
  };
  paint();
  raf = requestAnimationFrame(frame);
  onCleanup(() => cancelAnimationFrame(raf));
}`;

const AURORA_HTML = `<div class="ribbon r1"></div>
<div class="ribbon r2"></div>
<div class="motes">
  <span style="--x:72%;--d:0s;--t:5.2s;--s:3px"></span>
  <span style="--x:84%;--d:1.1s;--t:6.4s;--s:2.5px"></span>
  <span style="--x:58%;--d:2.2s;--t:5.8s;--s:2px"></span>
  <span style="--x:91%;--d:0.6s;--t:4.8s;--s:3.5px"></span>
  <span style="--x:65%;--d:3.1s;--t:6.1s;--s:2px"></span>
</div>`;

const AURORA_CSS = `.ribbon {
  position: absolute;
  inset: -40% -20%;
  filter: blur(28px);
  mix-blend-mode: screen;
  opacity: 0.45;
  pointer-events: none;
}

.r1 {
  background: radial-gradient(40% 55% at 78% 28%, rgba(var(--glow-rgb), 0.42), transparent 72%);
  animation: driftA 9s ease-in-out infinite alternate;
}

.r2 {
  background: radial-gradient(38% 50% at 32% 10%, rgba(var(--accent-rgb), 0.36), transparent 70%);
  animation: driftB 11s ease-in-out infinite alternate;
}

@keyframes driftA {
  from { transform: translate(-4%, -6%) scale(1); }
  to   { transform: translate(5%, 8%) scale(1.12); }
}
@keyframes driftB {
  from { transform: translate(6%, 4%) scale(1.05); }
  to   { transform: translate(-5%, -4%) scale(0.95); }
}

.motes span {
  position: absolute;
  left: var(--x);
  bottom: -8px;
  width: var(--s);
  height: var(--s);
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 0 8px var(--glow), 0 0 14px rgba(var(--glow-rgb), 0.8);
  opacity: 0;
  animation: rise var(--t) ease-in var(--d) infinite;
}

@keyframes rise {
  0%   { transform: translateY(0) scale(0.7); opacity: 0; }
  20%  { opacity: 0.85; }
  85%  { opacity: 0.6; }
  100% { transform: translateY(-160px) scale(1.1); opacity: 0; }
}

@media (prefers-reduced-motion: reduce) {
  .ribbon, .motes span { animation: none; }
  .motes span { display: none; }
}`;

const STARDUST_HTML = `<canvas id="sky"></canvas>`;

const STARDUST_CSS = `#sky {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}`;

const STARDUST_JS = `// Twinkling constellations & gentle starlight drift (Canvas 2D)
const { w, h, avoid, seed, rng, reducedMotion, onCleanup } = ctx;
const canvas = document.getElementById("sky");
const dpr = Math.min(window.devicePixelRatio || 1, 2);
canvas.width = Math.max(1, Math.round(w * dpr));
canvas.height = Math.max(1, Math.round(h * dpr));
const g = canvas.getContext("2d");
g.scale(dpr, dpr);

const styles = getComputedStyle(document.documentElement);
const glowRgb = styles.getPropertyValue("--glow-rgb").trim() || "120, 180, 255";

const rand = rng(seed);
const count = Math.max(14, Math.round(w / 26));
const stars = Array.from({ length: count }, () => {
  let x = rand() * w;
  let y = rand() * h;
  // Bias stars gently outside the avatar/name safe zone
  if (avoid && x < avoid.x2 && rand() < 0.7) x = avoid.x2 + rand() * Math.max(20, w - avoid.x2);
  return {
    x, y,
    r: 0.8 + rand() * 1.9,
    phase: rand() * Math.PI * 2,
    speed: 1.1 + rand() * 2.2,
    vx: (rand() - 0.5) * 4,
    vy: (rand() - 0.5) * 2,
  };
});

let raf = 0;
const draw = (now) => {
  const t = now / 1000;
  g.clearRect(0, 0, w, h);

  // Faint constellation lines between nearby stars
  g.lineWidth = 0.7;
  for (let i = 0; i < stars.length; i++) {
    for (let j = i + 1; j < stars.length; j++) {
      const a = stars[i], b = stars[j];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      if (dist < 85) {
        const alpha = (1 - dist / 85) * 0.22;
        g.strokeStyle = \`rgba(\${glowRgb}, \${alpha.toFixed(3)})\`;
        g.beginPath();
        g.moveTo(a.x, a.y);
        g.lineTo(b.x, b.y);
        g.stroke();
      }
    }
  }

  for (const s of stars) {
    if (!reducedMotion) {
      s.x = (s.x + s.vx * 0.016 + w) % w;
      s.y = (s.y + s.vy * 0.016 + h) % h;
    }
    const pulse = reducedMotion ? 0.85 : 0.35 + 0.65 * (0.5 + 0.5 * Math.sin(t * s.speed + s.phase));
    g.fillStyle = \`rgba(255, 255, 255, \${pulse.toFixed(3)})\`;
    g.shadowColor = \`rgba(\${glowRgb}, 0.9)\`;
    g.shadowBlur = s.r * 4;
    g.beginPath();
    g.arc(s.x, s.y, s.r, 0, Math.PI * 2);
    g.fill();
  }
  if (!reducedMotion) raf = requestAnimationFrame(draw);
};

raf = requestAnimationFrame(draw);
onCleanup(() => cancelAnimationFrame(raf));`;

export const BUILTIN_EFFECTS = [
  {
    id: "celestial",
    name: "Celestial",
    hint: "Silk strings, hanging moons, twinkling stars",
    html: CELESTIAL_HTML,
    css: CELESTIAL_CSS,
    js: CELESTIAL_JS,
    builtin: true,
  },
  {
    id: "aurora",
    name: "Aurora",
    hint: "Drifting theme glow ribbons and rising motes (CSS only)",
    html: AURORA_HTML,
    css: AURORA_CSS,
    js: "",
    builtin: true,
  },
  {
    id: "stardust",
    name: "Stardust",
    hint: "Twinkling constellations and drifting starlight (Canvas)",
    html: STARDUST_HTML,
    css: STARDUST_CSS,
    js: STARDUST_JS,
    builtin: true,
  },
];

export const STARTER_TEMPLATES = [
  {
    id: "blank",
    label: "Blank canvas",
    hint: "Start fresh with empty HTML, CSS, and JS",
    html: `<div class="accent-glow"></div>`,
    css: `.accent-glow {\n  position: absolute;\n  inset: 0;\n  background: radial-gradient(50% 80% at 85% 20%, rgba(var(--glow-rgb), 0.22), transparent 70%);\n}`,
    js: `// Available on ctx: root, w, h, avoid ({ x1, x2, y1, y2 }), seed, rng(seed), starPath(size), reducedMotion, onCleanup(fn)\n`,
  },
  ...BUILTIN_EFFECTS.map(e => ({
    id: e.id,
    label: `Copy of ${e.name}`,
    hint: e.hint,
    html: e.html,
    css: e.css,
    js: e.js,
  })),
];

export const AI_PROMPT_TEMPLATE = `Create a decorative profile banner overlay effect using 3 separate code blocks: HTML, CSS, and JS.

Environment rules:
- The effect renders in a transparent overlay filling a dark creator profile banner (pointer-events: none).
- Keep the left side (where the avatar and creator name sit) mostly clear — use \`ctx.avoid\` ({ x1, x2, y1, y2 }) to place hanging or dense ornaments outside it.
- Use the app's CSS theme variables so it adapts to any color theme:
  --accent, --accent-rgb, --glow, --glow-rgb, --bg, --surface, --text, --muted
- In JS, \`ctx\` provides:
  - ctx.root: root container element
  - ctx.w, ctx.h: banner width & height in px
  - ctx.avoid: { x1, x2, y1, y2 } safe zone to avoid covering text
  - ctx.seed: creator name string
  - ctx.rng(seed?): deterministic random () => 0..1
  - ctx.starPath(size): 4-point sparkle SVG path centered at 0,0
  - ctx.reducedMotion: boolean
  - ctx.onCleanup(fn): register cleanup (e.g. cancelAnimationFrame)

Design I want: [describe your effect here, e.g. falling cherry blossoms / neon rain / hanging lanterns]`;

// ===========================================================================
// Built-in App Backgrounds (full-viewport backdrops behind the app)
// ===========================================================================

const BG_CYBER_RAIN_HTML = `<canvas id="rain"></canvas>`;

const BG_CYBER_RAIN_CSS = `#rain {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  opacity: 0.72;
}`;

const BG_CYBER_RAIN_JS = `// Falling glyph rain — tweak COLOURS, GLYPHS, SPEED, or DENSITY live!
const { w, h, reducedMotion, onCleanup } = ctx;
const canvas = document.getElementById("rain");
const dpr = Math.min(window.devicePixelRatio || 1, 2);
canvas.width = Math.max(1, Math.round(w * dpr));
canvas.height = Math.max(1, Math.round(h * dpr));
const g = canvas.getContext("2d");
g.scale(dpr, dpr);

const COLOURS = ["#5b9dff", "#f472b6", "#a855f7", "#c4b5fd", "#e8ecf6"];
const GLYPHS = "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾉﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓﾔﾕﾖﾗﾘﾙﾚﾛﾜﾝ0123456789:=*+<>|";
const CELL = 17;
const cols = Math.max(18, Math.round(w / 22));

const drops = Array.from({ length: cols }, (_, i) => ({
  x: (i + 0.5) * (w / cols) + (Math.random() - 0.5) * 10,
  y: Math.random() * (h + 240) - 120,
  len: 6 + ((Math.random() * 14) | 0),
  speed: 32 + Math.random() * 68,
  color: COLOURS[(Math.random() * COLOURS.length) | 0],
  size: 11 + Math.random() * 4,
}));

g.textAlign = "center";
g.textBaseline = "middle";

let raf = 0, last = performance.now();
const frame = (now) => {
  const dt = Math.min((now - last) / 1000, 0.05);
  last = now;
  g.clearRect(0, 0, w, h);

  for (const d of drops) {
    if (!reducedMotion) {
      d.y += d.speed * dt;
      if (d.y - d.len * CELL > h + 40) d.y = -20 - Math.random() * 120;
    }
    g.font = \`\${d.size.toFixed(0)}px "JetBrains Mono", ui-monospace, monospace\`;
    for (let k = 0; k < d.len; k++) {
      const y = d.y - k * CELL;
      if (y < -20 || y > h + 20) continue;
      const fade = 1 - k / d.len;
      const ch = GLYPHS[((Math.floor(now / 140) + k * 7 + Math.floor(d.x)) % GLYPHS.length + GLYPHS.length) % GLYPHS.length];
      g.globalAlpha = k === 0 ? 0.85 : fade * fade * 0.45;
      g.fillStyle = k === 0 ? "#eef1f8" : d.color;
      g.fillText(ch, d.x, y);
    }
  }
  g.globalAlpha = 1;
  if (!reducedMotion) raf = requestAnimationFrame(frame);
};

raf = requestAnimationFrame(frame);
onCleanup(() => cancelAnimationFrame(raf));`;

const BG_GRID_HTML = `<div class="grid-plane"></div>
<div class="grid-glow"></div>`;

const BG_GRID_CSS = `.grid-plane {
  position: absolute;
  inset: -40px;
  background-image:
    linear-gradient(rgba(var(--glow-rgb), 0.08) 1px, transparent 1px),
    linear-gradient(90deg, rgba(var(--glow-rgb), 0.08) 1px, transparent 1px);
  background-size: 40px 40px;
  mask-image: radial-gradient(80% 75% at 50% 45%, #000 35%, transparent 100%);
  animation: gridSlide 18s linear infinite;
}

.grid-glow {
  position: absolute;
  inset: 0;
  background:
    radial-gradient(50% 45% at 20% 15%, rgba(var(--accent-rgb), 0.14), transparent 70%),
    radial-gradient(45% 45% at 82% 80%, rgba(var(--glow-rgb), 0.12), transparent 70%);
}

@keyframes gridSlide {
  from { transform: translate3d(0, 0, 0); }
  to   { transform: translate3d(40px, 40px, 0); }
}

@media (prefers-reduced-motion: reduce) {
  .grid-plane { animation: none; }
}`;

const BG_ORBS_HTML = `<div class="orb o1"></div>
<div class="orb o2"></div>
<div class="orb o3"></div>`;

const BG_ORBS_CSS = `.orb {
  position: absolute;
  border-radius: 50%;
  filter: blur(72px);
  mix-blend-mode: screen;
  opacity: 0.28;
}

.o1 {
  width: 44vw; height: 44vw; max-width: 560px; max-height: 560px;
  top: -12%; left: -8%;
  background: radial-gradient(circle, rgba(var(--accent-rgb), 0.9), transparent 70%);
  animation: floatA 22s ease-in-out infinite alternate;
}

.o2 {
  width: 38vw; height: 38vw; max-width: 480px; max-height: 480px;
  bottom: -14%; right: -6%;
  background: radial-gradient(circle, rgba(var(--glow-rgb), 0.85), transparent 70%);
  animation: floatB 26s ease-in-out infinite alternate;
}

.o3 {
  width: 30vw; height: 30vw; max-width: 360px; max-height: 360px;
  top: 40%; left: 45%;
  background: radial-gradient(circle, rgba(var(--accent-rgb), 0.55), transparent 70%);
  animation: floatC 19s ease-in-out infinite alternate;
}

@keyframes floatA { from { transform: translate(0, 0); } to { transform: translate(8vw, 6vh); } }
@keyframes floatB { from { transform: translate(0, 0); } to { transform: translate(-7vw, -8vh); } }
@keyframes floatC { from { transform: translate(0, 0) scale(1); } to { transform: translate(-5vw, 5vh) scale(1.15); } }

@media (prefers-reduced-motion: reduce) {
  .orb { animation: none; }
}`;

const BG_STARFIELD_HTML = `<canvas id="stars"></canvas>`;
const BG_STARFIELD_CSS = `#stars { position: absolute; inset: 0; width: 100%; height: 100%; }`;
const BG_STARFIELD_JS = `// Calm drifting deep starfield
const { w, h, rng, reducedMotion, onCleanup } = ctx;
const canvas = document.getElementById("stars");
const dpr = Math.min(window.devicePixelRatio || 1, 2);
canvas.width = Math.max(1, Math.round(w * dpr));
canvas.height = Math.max(1, Math.round(h * dpr));
const g = canvas.getContext("2d");
g.scale(dpr, dpr);

const glowRgb = getComputedStyle(document.documentElement).getPropertyValue("--glow-rgb").trim() || "159, 147, 255";
const rand = rng("starfield");
const count = Math.min(220, Math.max(60, Math.round((w * h) / 9500)));
const stars = Array.from({ length: count }, () => ({
  x: rand() * w,
  y: rand() * h,
  z: 0.3 + rand() * 0.7,
  phase: rand() * Math.PI * 2,
  tinted: rand() < 0.35,
}));

let raf = 0;
const draw = (now) => {
  const t = now / 1000;
  g.clearRect(0, 0, w, h);
  for (const s of stars) {
    if (!reducedMotion) {
      s.y += s.z * 0.22;
      if (s.y > h + 4) { s.y = -4; s.x = rand() * w; }
    }
    const a = (0.25 + 0.55 * (0.5 + 0.5 * Math.sin(t * (0.8 + s.z) + s.phase))) * s.z;
    g.fillStyle = s.tinted ? \`rgba(\${glowRgb}, \${a.toFixed(3)})\` : \`rgba(235, 240, 255, \${a.toFixed(3)})\`;
    g.beginPath();
    g.arc(s.x, s.y, s.z * 1.45, 0, Math.PI * 2);
    g.fill();
  }
  if (!reducedMotion) raf = requestAnimationFrame(draw);
};
raf = requestAnimationFrame(draw);
onCleanup(() => cancelAnimationFrame(raf));`;

export const DEFAULT_BACKGROUND = "cyber-rain";

export const BUILTIN_BACKGROUNDS = [
  {
    id: "cyber-rain",
    name: "Glyph Rain",
    hint: "Falling neon katakana & numbers (classic backdrop)",
    html: BG_CYBER_RAIN_HTML,
    css: BG_CYBER_RAIN_CSS,
    js: BG_CYBER_RAIN_JS,
    builtin: true,
    native: true,
  },
  {
    id: "grid-pulse",
    name: "Synth Grid",
    hint: "Slow-scrolling theme grid with soft corner glow (CSS only)",
    html: BG_GRID_HTML,
    css: BG_GRID_CSS,
    js: "",
    builtin: true,
  },
  {
    id: "ambient-orbs",
    name: "Ambient Orbs",
    hint: "Soft drifting colour orbs matching your theme (CSS only)",
    html: BG_ORBS_HTML,
    css: BG_ORBS_CSS,
    js: "",
    builtin: true,
  },
  {
    id: "starfield",
    name: "Deep Starfield",
    hint: "Calm twinkling starfield drifting slowly downward (Canvas)",
    html: BG_STARFIELD_HTML,
    css: BG_STARFIELD_CSS,
    js: BG_STARFIELD_JS,
    builtin: true,
  },
];

export const BG_STARTER_TEMPLATES = [
  {
    id: "blank",
    label: "Blank canvas",
    hint: "Start fresh with empty HTML, CSS, and JS",
    html: `<div class="bg-glow"></div>`,
    css: `.bg-glow {\n  position: absolute;\n  inset: 0;\n  background: radial-gradient(60% 60% at 50% 0%, rgba(var(--glow-rgb), 0.15), transparent 70%);\n}`,
    js: `// Full-screen app background — ctx gives { root, w, h, seed, rng, starPath, reducedMotion, onCleanup }\n`,
  },
  ...BUILTIN_BACKGROUNDS.map(b => ({
    id: b.id,
    label: `Copy of ${b.name}`,
    hint: b.hint,
    html: b.html,
    css: b.css,
    js: b.js,
  })),
];

export const BG_AI_PROMPT_TEMPLATE = `Create a subtle full-screen animated app background using 3 separate code blocks: HTML, CSS, and JS.

Environment rules:
- Renders behind a dark-mode app UI (pointer-events: none, transparent over dark --bg).
- Keep contrast gentle and low-clutter so cards, text, and thumbnails stay easy to read.
- Use the app's CSS theme variables so it adapts to any color theme:
  --accent, --accent-rgb, --glow, --glow-rgb, --bg, --surface, --text, --muted
- In JS, \`ctx\` provides:
  - ctx.root: full-viewport root container element
  - ctx.w, ctx.h: viewport width & height in px
  - ctx.rng(seed?): deterministic random () => 0..1
  - ctx.reducedMotion: boolean
  - ctx.onCleanup(fn): register cleanup (e.g. cancelAnimationFrame)

Background style I want: [describe your background here, e.g. subtle falling snow / matrix hex rain / slow aurora waves]`;
