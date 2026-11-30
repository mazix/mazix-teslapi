// maziX TeslaPI — launcher hero: the car photo drawn with three.js, broken up
// now and then by a short digital glitch.
//
// launcher.js imports this module inside a try/catch. Until it has drawn a
// frame, the page's plain <img> (object-fit: contain) is the hero, and any
// failure here (three.js missing, no WebGL2, photo missing, shader error,
// lost context) just leaves that photo in place. The canvas draws the photo
// at exactly the img's contain rect, so the hand-over never jumps.
//
// Power: frames are rendered only during a burst. At rest one clean frame
// stays on the canvas, no requestAnimationFrame loop runs, and the next burst
// is a single setTimeout, cleared while the page is hidden. With
// prefers-reduced-motion there is no boot glitch and there are no bursts.
//
// Test / debug hooks (cheap, harmless in production):
//   ?glitch=off           clean photo: no boot glitch, no bursts
//   ?glitch=0.8&seed=3    one frozen glitch frame (intensity 0…1, any seed)
//   ?hero=img             (launcher.js) static photo, this module never loads
//   window.mxHero         { burst(ms, strength), boot(), stats, tuning }
//                         stats.frames counts rendered frames (idle = no change)
//
// Every burst start dispatches window 'mx-glitch' { detail: { duration, strength } }
// so the page can glitch along (the header lockup does).
import {
  ClampToEdgeWrapping, GLSL3, LinearFilter, LinearMipmapLinearFilter, LinearSRGBColorSpace,
  Mesh, NoColorSpace, OrthographicCamera, PlaneGeometry, Scene, ShaderMaterial, Texture,
  Vector2, Vector4, WebGLRenderer,
} from 'three';

/** Timings (ms), odds and strengths. Tune here. */
export const TUNING = {
  bootMs: 950,                   // glitch-in from black once the photo is on the GPU
  bootHz: 20,                    // boot stutter rate
  gapMs: [5000, 12000],          // quiet time between bursts
  burstMs: [120, 420],           // a normal burst (1-3 stutters) …
  strength: [0.22, 0.5],         // … and its peak intensity
  strongOdds: 1 / 6,             // share of strong bursts …
  strongMs: [380, 600],
  strongStrength: [0.75, 1],
  stepHz: [12, 24],              // a stutter shows a new random frame this often
  dropOdds: 0.12,                // chance a stutter step flashes back to the clean photo
};

const VERTEX = /* glsl */ `
void main() {
  gl_Position = vec4(position.xy, 0.0, 1.0);
}`;

// One full-screen pass. Every effect scales with uIntensity; at 0 (and the
// boot reveal done) the photo comes out untouched: one texture read, no
// colour conversion (texture NoColorSpace in, LinearSRGB "out" = as-is).
const FRAGMENT = /* glsl */ `
uniform sampler2D uTex;
uniform vec2  uRes;        // drawing buffer, px
uniform vec4  uRect;       // photo rect in buffer px: x, y (from the bottom), w, h
uniform float uFeather;    // edge fade, buffer px
uniform float uPx;         // buffer px per CSS px: effects keep their on-screen size
uniform float uIntensity;  // 0 = clean photo … 1 = heaviest glitch
uniform float uSeed;       // a new value 12-24 times a second during a burst
uniform float uReveal;     // boot: 0 = black … 1 = every slice switched on

out highp vec4 outColor;

// "Hash without Sine" - Copyright (c) 2014 David Hoskins, MIT License,
// https://www.shadertoy.com/view/4djSRW. Stable across GPUs, no textures.
float hash11(float p) { p = fract(p * .1031); p *= p + 33.33; p *= p + p; return fract(p); }
float hash12(vec2 p) { vec3 p3 = fract(vec3(p.xyx) * .1031); p3 += dot(p3, p3.yzx + 33.33); return fract((p3.x + p3.y) * p3.z); }
vec2 hash22(vec2 p) { vec3 p3 = fract(vec3(p.xyx) * vec3(.1031, .1030, .0973)); p3 += dot(p3, p3.yzx + 33.33); return fract((p3.xx + p3.yz) * p3.zy); }

// Texture gradients of the undisplaced photo, so displaced slices keep the
// right mip level (and no derivatives are taken in non-uniform control flow).
vec2 gdx;
vec2 gdy;

// The photo at buffer pixel p: black outside its rect, edge faded to black.
vec3 photo(vec2 p) {
  vec2 uv = (p - uRect.xy) / uRect.zw;
  vec2 d = min(p - uRect.xy, uRect.xy + uRect.zw - p);
  float edge = clamp(d.x / uFeather, 0.0, 1.0) * clamp(d.y / uFeather, 0.0, 1.0);
  return textureGrad(uTex, uv, gdx, gdy).rgb * edge;
}

void main() {
  vec2 p = gl_FragCoord.xy;
  // Gradients × 2^-0.5 = a -0.5 LOD bias: downscaled photos (phones) stay as
  // crisp as the browser's own <img> scaling instead of trilinear-soft.
  gdx = vec2(0.7071 / uRect.z, 0.0);
  gdy = vec2(0.0, 0.7071 / uRect.w);

  float I = uIntensity;
  if (I <= 0.0 && uReveal >= 1.0) {
    outColor = vec4(photo(p), 1.0);
    return;
  }

  float S = uSeed;
  float px = uPx;
  float y = p.y / uRes.y;

  // (f) whole-frame jitter: 1-3 px sideways, up to 1 px up/down.
  vec2 j = hash22(vec2(S, 3.7)) * 2.0 - 1.0;
  vec2 q = p + vec2(j.x * mix(1.0, 3.0, I), j.y * I) * px;

  // (a) slices: coarse bands and thin slices (random count and phase per
  // seed); a random subset of each slides sideways.
  float n1 = floor(mix(5.0, 16.0, hash11(S + 0.13)));
  float b1 = floor(y * n1 + hash11(S + 0.29));
  float on1 = step(1.0 - 0.55 * I, hash12(vec2(b1, S + 1.7)));
  float n2 = floor(mix(30.0, 110.0, hash11(S + 0.47)));
  float b2 = floor(y * n2 + 3.0 * hash11(S + 0.61));
  float on2 = step(1.0 - 0.32 * I, hash12(vec2(b2, S + 2.3)));
  float slide = (hash12(vec2(b1, S + 4.1)) - 0.5) * 0.08 * on1
              + (hash12(vec2(b2, S + 5.9)) - 0.5) * 0.22 * on2;
  q.x += slide * I * uRect.z;

  // (b) RGB split, direction and width per band; slices that moved split more.
  float sw = hash12(vec2(b1, S + 7.3)) * 2.0 - 1.0;
  float split = sign(sw) * (2.0 + 9.0 * abs(sw)) * px * I * (1.0 + 1.6 * max(on1, on2));
  vec3 col = vec3(photo(q + vec2(split, 0.0)).r, photo(q).g, photo(q - vec2(split, 0.0)).b);

  // (c) datamosh blocks: wide, short rectangles that show a piece from
  // elsewhere, posterize with rotated channels, smear, or turn negative.
  vec2 bs = vec2(mix(40.0, 150.0, hash11(S + 0.71)), mix(12.0, 44.0, hash11(S + 0.83))) * px;
  vec2 boff = hash22(vec2(S, 9.1)) * bs;
  vec2 cell = floor((p + boff) / bs);
  if (hash12(cell + fract(S * 0.123) * 97.0) < 0.085 * I) {
    float kind = hash12(cell + S + 3.3);
    vec3 src = photo(q + (hash22(cell + S) - 0.5) * bs * vec2(5.0, 2.0));
    if (kind < 0.35) col = src;
    else if (kind < 0.6) col = floor(src.brg * 5.0 + 0.5) / 5.0;
    else if (kind < 0.85) col = photo(vec2(cell.x * bs.x - boff.x, q.y));
    else col = mix(src, 1.0 - src, step(0.12, dot(src, vec3(0.333))));
  }

  // Boot: the photo arrives slice by slice.
  if (uReveal < 1.0) col *= step(hash12(vec2(b2, floor(S))), uReveal);

  // (d) scanlines and fine noise (mostly on the picture, barely on black).
  float luma = dot(col, vec3(0.299, 0.587, 0.114));
  col *= 1.0 - 0.2 * I * step(0.5, fract(p.y / (2.0 * px)));
  col += (hash12(p + fract(S * 0.731) * 413.0) - 0.5) * 0.1 * I * (0.2 + smoothstep(0.02, 0.25, luma));

  // (e) now and then a thin bright tear across the full width, with a faint
  // glow; always through the picture, never on the canvas edge.
  float tear = step(1.0 - 0.4 * I, hash11(S + 0.97));
  float dist = abs(p.y - (uRect.y + uRect.w * mix(0.12, 0.88, hash11(S + 1.31))));
  float th = mix(1.0, 2.5, hash11(S + 1.57)) * px;
  col = mix(col, vec3(0.86, 0.97, 1.0), tear * (1.0 - smoothstep(0.0, th, dist)) * (0.6 + 0.4 * I));
  col += tear * 0.08 * I * exp(-dist / (12.0 * px)) * vec3(0.55, 0.9, 1.0);

  outColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}`;

const CLEAN = Object.freeze({ i: 0, s: 0, r: 1 });
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const rand = ([lo, hi]) => lo + Math.random() * (hi - lo);
/** Deterministic 0…1 from a number: a stutter step looks the same on every rAF tick. */
const hash = (x) => { const s = Math.sin(x * 12.9898 + 78.233) * 43758.5453; return s - Math.floor(s); };
const seedFor = (salt, k) => 1 + ((salt + k * 17.17) % 997);

/** ?glitch=off | ?glitch=<0..1>&seed=<n> | (nothing) */
function parseMode(params) {
  const g = (params.get('glitch') || '').trim().toLowerCase();
  if (g === 'off') return { kind: 'off' };
  const n = Number.parseFloat(g);
  if (g && Number.isFinite(n)) {
    const seed = Number.parseFloat(params.get('seed'));
    return { kind: 'frozen', intensity: clamp(n, 0, 1), seed: Number.isFinite(seed) ? seed : 1 };
  }
  return { kind: 'auto' };
}

async function photoReady(img) {
  if (!img.complete) {
    await new Promise((resolve, reject) => {
      img.addEventListener('load', resolve, { once: true });
      img.addEventListener('error', () => reject(new Error('hero photo did not load')), { once: true });
    });
  }
  if (!img.naturalWidth) throw new Error('hero photo did not load');
  try { await img.decode(); } catch (_) { /* decoded on upload instead */ }
}

/**
 * A burst: 1-3 stutters with short clean gaps. Each stutter steps to a new
 * random frame (seed + intensity) at 12-24 Hz, so it jumps like broken
 * video instead of animating smoothly.
 */
function planBurst(dur, strength) {
  const n = clamp(1 + Math.floor(Math.random() * 3), 1, Math.max(1, Math.floor(dur / 90)));
  const gap = n > 1 ? Math.min(rand([30, 80]), (dur * 0.35) / (n - 1)) : 0;
  const weights = Array.from({ length: n }, () => rand([0.6, 1.4]));
  const total = weights.reduce((a, b) => a + b, 0);
  const active = dur - gap * (n - 1);
  const stutters = [];
  let t = 0;
  for (let k = 0; k < n; k++) {
    const len = (active * weights[k]) / total;
    stutters.push({
      from: t,
      to: t + len,
      hz: rand(TUNING.stepHz),
      peak: strength * (k === 0 ? 1 : rand([0.5, 0.9])),
      salt: Math.random() * 1000,
    });
    t += len + gap;
  }
  return {
    dur,
    strength,
    at(ms) {
      for (const st of stutters) {
        if (ms < st.from || ms >= st.to) continue;
        const k = Math.floor(((ms - st.from) * st.hz) / 1000);
        if (k > 0 && hash(st.salt + k * 2.71) < TUNING.dropOdds) return CLEAN;
        return { i: st.peak * (0.55 + 0.45 * hash(st.salt + k * 1.37)), s: seedFor(st.salt, k), r: 1 };
      }
      return CLEAN;
    },
  };
}

/** Boot: the car materializes from black through a decaying glitch. */
function planBoot() {
  const dur = TUNING.bootMs;
  const steps = Math.max(1, Math.ceil((dur * TUNING.bootHz) / 1000));
  const salt = Math.random() * 1000;
  return {
    dur,
    strength: 0.7,
    at(ms) {
      const k = Math.min(steps - 1, Math.floor((ms * TUNING.bootHz) / 1000));
      const p = (k + 1) / steps;
      return {
        i: (1 - p) ** 1.4 * (0.75 + 0.25 * hash(salt + k)),
        s: seedFor(salt, k),
        r: Math.min(1, p / 0.6),
      };
    },
  };
}

/**
 * Take over the hero: root = the .hero box, img = its <img>. Resolves once
 * the canvas shows the photo; rejects (leaving the page untouched) if
 * anything is missing.
 */
export async function startHero({ root, img, params = new URLSearchParams(location.search), report = () => {} }) {
  const mode = parseMode(params);
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  await photoReady(img);

  const canvas = document.createElement('canvas');
  canvas.className = 'hero-gl';
  canvas.setAttribute('aria-hidden', 'true');
  root.append(canvas);

  // Our own context: no WebGL2 → a clean rejection instead of three's console error.
  const gl = canvas.getContext('webgl2', {
    alpha: false, antialias: false, depth: false, stencil: false,
    powerPreference: 'low-power', preserveDrawingBuffer: false,
  });
  if (!gl) {
    canvas.remove();
    throw new Error('WebGL2 is not available');
  }

  let renderer;
  let shaderError = '';
  const tex = new Texture(img);
  const geometry = new PlaneGeometry(2, 2);
  const material = new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: VERTEX,
    fragmentShader: FRAGMENT,
    depthTest: false,
    depthWrite: false,
    uniforms: {
      uTex: { value: tex },
      uRes: { value: new Vector2(1, 1) },
      uRect: { value: new Vector4(0, 0, 1, 1) },
      uFeather: { value: 1 },
      uPx: { value: 1 },
      uIntensity: { value: 0 },
      uSeed: { value: 0 },
      uReveal: { value: 1 },
    },
  });
  const u = material.uniforms;
  const scene = new Scene();
  const camera = new OrthographicCamera(-1, 1, 1, -1, 0, 1);
  const quad = new Mesh(geometry, material);
  quad.frustumCulled = false;
  scene.add(quad);

  // The photo's stored (sRGB) bytes go to the screen unchanged: no sRGB
  // decode on sampling, no encode on output, no gamma shift.
  tex.colorSpace = NoColorSpace;
  tex.wrapS = ClampToEdgeWrapping;
  tex.wrapT = ClampToEdgeWrapping;
  tex.minFilter = LinearMipmapLinearFilter;   // clean downscale on small screens
  tex.magFilter = LinearFilter;
  tex.generateMipmaps = true;
  tex.needsUpdate = true;

  const stats = { frames: 0, loops: 0, bursts: 0, mode: mode.kind, state: CLEAN };
  const rest = mode.kind === 'frozen' ? { i: mode.intensity, s: mode.seed, r: 1 } : CLEAN;
  let cur = rest;         // what the canvas shows (or should show)
  let burst = null;       // the running burst, if any
  let raf = 0;
  let timer = 0;
  let dead = false;
  let ro = null;
  let boot = false;       // glitch in from black (the photo was never shown)

  // ---- drawing ----

  /**
   * Size the drawing buffer and place the photo where the img shows it:
   * object-fit: contain in a box --hero-zoom times wider than the hero
   * (launcher.css), centred. Parts outside the canvas are simply not drawn.
   */
  function layout() {
    const box = root.getBoundingClientRect();
    const w = box.width;
    const h = box.height;
    if (w < 1 || h < 1) return false;
    const cs = getComputedStyle(root);
    const zoom = parseFloat(cs.getPropertyValue('--hero-zoom')) || 1;
    const share = parseFloat(cs.getPropertyValue('--hero-feather')) || 0;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(w, h, false);
    const sx = canvas.width / w;
    const sy = canvas.height / h;
    const s = Math.min((w * zoom) / img.naturalWidth, h / img.naturalHeight);
    const rw = img.naturalWidth * s;
    const rh = img.naturalHeight * s;
    const rx = (w - rw) / 2;
    const ry = (h - rh) / 2;
    u.uRes.value.set(canvas.width, canvas.height);
    u.uRect.value.set(rx * sx, (h - ry - rh) * sy, rw * sx, rh * sy);
    u.uPx.value = sx;
    u.uFeather.value = Math.max(0.5, share * Math.min(rw, rh)) * sx;
    return true;
  }

  /**
   * Max luma (0-255) of a 3×3 grid of pixels in the middle of the photo, read
   * back right after a draw (same task, so preserveDrawingBuffer is not needed).
   */
  function probe() {
    const [x, y, w, h] = u.uRect.value.toArray();
    const px = new Uint8Array(4);
    let max = 0;
    for (const fx of [0.3, 0.5, 0.7]) {
      for (const fy of [0.35, 0.5, 0.65]) {
        const sx = clamp(Math.round(x + fx * w), 0, canvas.width - 1);
        const sy = clamp(Math.round(y + fy * h), 0, canvas.height - 1);
        gl.readPixels(sx, sy, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
        max = Math.max(max, 0.2126 * px[0] + 0.7152 * px[1] + 0.0722 * px[2]);
      }
    }
    return Math.round(max);
  }

  function gpuName() {
    try {
      const ext = gl.getExtension('WEBGL_debug_renderer_info');
      return String(gl.getParameter(ext ? ext.UNMASKED_RENDERER_WEBGL : gl.RENDERER));
    } catch (_) { return '?'; }
  }

  function draw(st) {
    u.uIntensity.value = st.i;
    u.uSeed.value = st.s;
    u.uReveal.value = st.r;
    renderer.render(scene, camera);
    stats.frames += 1;
    stats.state = st;
    cur = st;
  }

  /** Draw st unless the canvas already shows exactly that. */
  function show(st) {
    if (st.i !== cur.i || st.s !== cur.s || st.r !== cur.r || !stats.frames) draw(st);
  }

  // ---- bursts ----

  function startBurst(b) {
    cancelAnimationFrame(raf);
    clearTimeout(timer);
    timer = 0;
    burst = b;
    b.t0 = performance.now();
    stats.bursts += 1;
    window.dispatchEvent(new CustomEvent('mx-glitch', { detail: { duration: b.dur, strength: b.strength } }));
    show(b.at(0));
    raf = requestAnimationFrame(tick);
  }

  function tick(now) {
    raf = 0;
    stats.loops += 1;
    if (!burst || dead) return;
    const t = Math.max(0, now - burst.t0);
    if (t >= burst.dur) {
      burst = null;
      show(rest);
      scheduleNext();
      return;
    }
    show(burst.at(t));
    raf = requestAnimationFrame(tick);
  }

  function stopBurst() {
    cancelAnimationFrame(raf);
    raf = 0;
    if (burst) {
      burst = null;
      show(rest);
    }
  }

  function scheduleNext() {
    clearTimeout(timer);
    timer = 0;
    if (dead || mode.kind !== 'auto' || document.hidden || reduced.matches) return;
    timer = setTimeout(() => {
      timer = 0;
      if (dead || document.hidden || reduced.matches) return;
      const strong = Math.random() < TUNING.strongOdds;
      startBurst(strong
        ? planBurst(rand(TUNING.strongMs), rand(TUNING.strongStrength))
        : planBurst(rand(TUNING.burstMs), rand(TUNING.strength)));
    }, rand(TUNING.gapMs));
  }

  // ---- lifecycle ----

  function onVisibility() {
    if (document.hidden) {
      clearTimeout(timer);
      timer = 0;
      stopBurst();
    } else {
      scheduleNext();
    }
  }

  function onMotionPref() {
    if (reduced.matches) {
      clearTimeout(timer);
      timer = 0;
      stopBurst();
    } else {
      scheduleNext();
    }
  }

  function teardown() {
    if (dead) return;
    dead = true;
    cancelAnimationFrame(raf);
    clearTimeout(timer);
    ro?.disconnect();
    document.removeEventListener('visibilitychange', onVisibility);
    reduced.removeEventListener('change', onMotionPref);
    if (window.mxHero?.stats === stats) delete window.mxHero;
    material.dispose();
    geometry.dispose();
    tex.dispose();
    renderer?.dispose();
  }

  /** Back to the plain photo (CSS fades the canvas out, the img in). */
  function fallBack(why) {
    console.warn(`hero: showing the static photo (${why})`);
    report('fallback', { why });
    root.classList.remove('gl', 'cut');
    root.classList.add('static');
    teardown();
    setTimeout(() => canvas.remove(), 600);
  }

  try {
    renderer = new WebGLRenderer({
      canvas, context: gl, antialias: false, alpha: false, depth: false, stencil: false,
      powerPreference: 'low-power',
    });
    renderer.debug.onShaderError = (glc, program, vs, fs) => {
      shaderError = glc.getShaderInfoLog(fs) || glc.getShaderInfoLog(vs) || glc.getProgramInfoLog(program) || 'link failed';
    };
    renderer.outputColorSpace = LinearSRGBColorSpace;
    renderer.setClearColor(0x000000, 1);
    if (!layout()) throw new Error('hero box has no size');

    // Compile the shader and upload the photo (+ mipmaps) before the first
    // visible frame, so the boot glitch does not stall on step one. Without
    // KHR_parallel_shader_compile, compileAsync only polls (and warns).
    if (gl.getExtension('KHR_parallel_shader_compile')) await renderer.compileAsync(scene, camera);
    else renderer.compile(scene, camera);
    renderer.initTexture(tex);
    if (gl.isContextLost()) throw new Error('WebGL context lost');

    // If the plain photo is already on screen (we are late, see the 2 s
    // fallback in launcher.css), take over silently: no glitch-in from black.
    // Same in a background tab: the boot would sit on its black first frame.
    const shown = () => parseFloat(getComputedStyle(img).opacity) || 0;
    if (shown() > 0.01 && shown() < 0.99) {
      await new Promise((r) => { img.addEventListener('animationend', r, { once: true }); setTimeout(r, 1000); });
      if (gl.isContextLost()) throw new Error('WebGL context lost');
    }
    boot = mode.kind === 'auto' && !reduced.matches && !document.hidden
      && shown() <= 0.01 && !root.classList.contains('static');

    layout();                 // the hero may have changed size while we compiled

    // Trust, but verify, on the real GPU: draw the clean photo while the
    // canvas is still invisible and read a few pixels back. Some GPU/driver
    // combinations run WebGL without errors yet sample the photo as black;
    // there the plain <img> must stay (the catch below rejects → static).
    draw(rest);
    stats.probe = probe();
    if (shaderError) throw new Error(`hero shader: ${shaderError.trim()}`);
    if (stats.probe < 8) throw new Error(`canvas renders black (luma ${stats.probe}, ${gpuName()})`);
    report('gl', { luma: stats.probe, gpu: gpuName(), buf: `${canvas.width}x${canvas.height}` });

    if (boot) startBurst(planBoot());
    else draw(rest);
    if (shaderError) throw new Error(`hero shader: ${shaderError.trim()}`);
  } catch (err) {
    teardown();
    canvas.remove();
    throw err;
  }

  // Booting from black: the photo was never visible, so cut to the canvas at
  // once (launcher.css .cut) instead of cross-fading over a pending fade-in.
  root.classList.toggle('cut', boot);
  root.classList.add('gl');
  ro = new ResizeObserver(() => { if (!dead && layout()) draw(cur); });
  ro.observe(root);
  canvas.addEventListener('webglcontextlost', () => fallBack('WebGL context lost'), { once: true });
  document.addEventListener('visibilitychange', onVisibility);
  reduced.addEventListener('change', onMotionPref);
  if (!burst) scheduleNext();

  window.mxHero = {
    stats,
    tuning: TUNING,
    /** Start a burst now (debug / demo). Returns at once; the burst runs on rAF. */
    burst(ms = 400, strength = 0.6) {
      if (dead) return null;
      const b = planBurst(clamp(Number(ms) || 400, 16, 5000), clamp(Number(strength) || 0, 0, 1));
      startBurst(b);
      return { duration: b.dur, strength: b.strength };
    },
    /** Replay the glitch-in from black (debug / demo). */
    boot() {
      if (dead) return null;
      startBurst(planBoot());
      return { duration: TUNING.bootMs };
    },
  };
  return window.mxHero;
}
