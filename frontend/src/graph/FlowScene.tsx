import { useEffect, useRef } from 'react'
import * as THREE from 'three'

// Shapes the payment fibres can take. The numbers are the `k` values in the shader's shape().
export const SHAPE = { fanIn: 0, scatter: 1, fanOut: 2, chain: 3, cycle: 4 } as const

/** Scroll stages of the welcome page; -1 stands for the pattern the visitor picked. */
const STAGES = [SHAPE.fanIn, SHAPE.scatter, -1, SHAPE.fanIn]
const GOLD = [0.16, 0.015, 0.5, 0.12]
const ACCOUNTS = 90

/** Which two stages a scroll position sits between, and how far the morph has gone. */
export function stageMix(stage: number) {
  const s = Math.min(Math.max(stage, 0), STAGES.length - 1)
  const from = Math.min(Math.floor(s), STAGES.length - 2)
  return { from, to: from + 1, mix: THREE.MathUtils.smoothstep(s - from, 0.15, 0.85) }
}

const SHAPES_GLSL = /* glsl */ `
#define PI 3.14159265
uniform int uFrom, uTo, uPrev, uPattern;
uniform float uMix, uPatternMix;
const float M = ${ACCOUNTS}.0;

vec3 hash(float n) { return fract(sin(vec3(n * 12.9898 + 1.3, n * 78.233 + 2.1, n * 37.719 + 4.7)) * 43758.5453); }
vec3 rotY(vec3 p, float a) { float c = cos(a), s = sin(a); return vec3(c * p.x + s * p.z, p.y, c * p.z - s * p.x); }
vec3 tilt(vec3 p) { float c = cos(0.6), s = sin(0.6); return vec3(p.x, c * p.y - s * p.z, s * p.y + c * p.z); }

vec3 shell(float id) {
  float y = 1.0 - 2.0 * (id + 0.5) / M, r = sqrt(1.0 - y * y), a = id * 2.39996;
  return vec3(cos(a) * r, y * 0.8, sin(a) * r) * (3.6 + 2.2 * hash(id).x);
}
vec3 cloud(float id) { return (hash(id + 7.0) - 0.5) * vec3(13.0, 6.6, 7.0); }
vec3 chainAt(float t) { return vec3(mix(-4.6, 4.6, t), 1.1 * cos(t * 4.0 * PI), 0.8 * sin(t * 2.0 * PI)); }
vec3 ringAt(float a) { return vec3(cos(a), 0.0, sin(a)) * 3.1; }

vec3 fan(vec4 s, float t) {
  vec3 a = shell(floor(s.x * M)) + (hash(s.y * 91.0) - 0.5) * 0.9;
  vec3 b = rotY(a * 0.72, 0.75 + s.z * 0.5), c = rotY(a * 0.2, 1.9);
  float u = 1.0 - t;
  return u * u * u * a + 3.0 * u * u * t * b + 3.0 * u * t * t * c;
}

vec3 shape(int k, vec4 s, float t) {
  if (k == 0) return fan(s, t);
  if (k == 2) return fan(s, 1.0 - t) * vec3(-1.0, 1.0, 1.0);
  float phi = s.y * 2.0 * PI;
  if (k == 1) {
    vec3 a = cloud(floor(s.x * M)), b = cloud(floor(s.y * M));
    vec3 side = normalize(cross(b - a, vec3(0.3, 1.0, 0.2)) + 0.001);
    return mix(a, b, t) + (side * (s.z - 0.5) * 1.6 + vec3(0.0, 0.5 * s.w, 0.0)) * sin(PI * t);
  }
  if (k == 3) {
    float r = (0.1 + 0.95 * s.z) * abs(sin(4.0 * PI * t));
    return chainAt(t) + vec3(0.0, cos(phi + t * 3.0), sin(phi + t * 3.0)) * r;
  }
  float a = 2.0 * PI * (s.x + t * 0.6);
  float r = (0.08 + 0.8 * s.z) * abs(sin(2.5 * a));
  return tilt(ringAt(a) * (1.0 + cos(phi + a) * r / 3.1) + vec3(0.0, sin(phi + a) * r, 0.0));
}

// xyz = account position, w = size (0 hides accounts a shape does not use).
vec4 account(int k, float id) {
  if (k == 1) return vec4(cloud(id), 0.5 + 0.5 * hash(id).y);
  if (k == 3) return vec4(chainAt(min(id, 4.0) / 4.0), id < 5.0 ? 1.9 : 0.0);
  if (k == 4) return vec4(tilt(ringAt(2.0 * PI * min(id, 4.0) / 5.0)), id < 5.0 ? 1.9 : 0.0);
  if (id < 1.0) return vec4(0.0, 0.0, 0.0, 2.8);
  return vec4(shell(id) * (k == 2 ? vec3(-1.0, 1.0, 1.0) : vec3(1.0)), 0.45 + 0.5 * hash(id).y);
}
`

const FIBRE_VERT = /* glsl */ `
attribute vec4 seed;
uniform float uAspect, uHeight, uPush;
uniform vec2 uPointer;
varying float vT, vSide, vNear, vGain;
varying vec4 vSeed;
${SHAPES_GLSL}
// Fibres add up to white where they crowd together, so dim them there.
float gain(int k, float t) {
  if (k == 1) return 0.8;
  if (k == 0) return mix(1.0, 0.07, smoothstep(0.45, 0.93, t));
  if (k == 2) return mix(1.0, 0.07, smoothstep(0.45, 0.93, 1.0 - t));
  float a = k == 3 ? 4.0 * PI * t : 5.0 * PI * (seed.x + t * 0.6);
  return (0.06 + 0.16 * abs(sin(a)) * (0.4 + seed.z)) * (k == 3 ? 0.5 : 1.0);
}
float gainOf(int k, float t) { return k >= 0 ? gain(k, t) : mix(gain(uPrev, t), gain(uPattern, t), uPatternMix); }
vec3 resolve(int k, float t) {
  vec3 p = shape(k >= 0 ? k : uPattern, seed, t);
  return k < 0 && uPatternMix < 1.0 ? mix(shape(uPrev, seed, t), p, uPatternMix) : p;
}
// Every call here is copied into the compiled shader, so keep them few: first visits wait for that compile.
vec3 at(float t) {
  vec3 p = resolve(uMix < 1.0 ? uFrom : uTo, t);
  return uMix > 0.0 && uMix < 1.0 ? mix(p, resolve(uTo, t), uMix) : p;
}
void main() {
  float t = position.x * 0.99;
  vec4 p = projectionMatrix * modelViewMatrix * vec4(at(t), 1.0);
  vec4 q = projectionMatrix * modelViewMatrix * vec4(at(t + 0.01), 1.0);
  vec2 asp = vec2(uAspect, 1.0);
  vec2 d = (q.xy / q.w - p.xy / p.w) * asp;
  d = length(d) > 1e-6 ? normalize(d) : vec2(1.0, 0.0);
  vec2 away = (p.xy / p.w - uPointer) * asp;
  vNear = exp(-dot(away, away) * 14.0) * uPush;
  p.xy += normalize(away + 1e-4) / asp * vNear * 0.11 * p.w;
  float px = clamp(mix(13.0, 26.0, seed.z) / p.w, 1.1, 4.0);
  p.xy += vec2(-d.y, d.x) / asp * position.y * px / uHeight * 2.0 * p.w;
  gl_Position = p;
  vGain = mix(gainOf(uFrom, t), gainOf(uTo, t), uMix);
  vT = t; vSide = position.y; vSeed = seed;
}`

const FIBRE_FRAG = /* glsl */ `
uniform float uTime, uGold, uDim;
varying float vT, vSide, vNear, vGain;
varying vec4 vSeed;
void main() {
  float gold = smoothstep(uGold + 0.01, uGold - 0.01, vSeed.w);
  // A bright head with a fading tail: one payment travelling along the fibre.
  float run = fract(uTime * (0.06 + 0.09 * vSeed.y) + vSeed.z * 7.0 - vT);
  float pulse = exp(-run * 16.0) * smoothstep(0.0, 0.012, run);
  float ends = smoothstep(0.0, 0.05, vT) * smoothstep(0.99, 0.95, vT);
  float edge = 1.0 - vSide * vSide;
  vec3 blue = mix(vec3(0.07, 0.22, 0.75), vec3(0.22, 0.56, 1.0), vSeed.y);
  vec3 col = mix(blue, vec3(1.0, 0.64, 0.14), gold);
  float a = (0.13 + 0.13 * gold + pulse * 0.75 + vNear * 0.3) * ends * edge * uDim * vGain;
  gl_FragColor = vec4((col + pulse * 0.3) * a, a);
}`

const NODE_VERT = /* glsl */ `
attribute float id;
uniform float uHeight, uGold;
varying float vGold;
${SHAPES_GLSL}
vec4 resolve(int k) {
  return k >= 0 ? account(k, id) : mix(account(uPrev, id), account(uPattern, id), uPatternMix);
}
void main() {
  vec4 n = mix(resolve(uFrom), resolve(uTo), uMix);
  vec4 mv = modelViewMatrix * vec4(n.xyz, 1.0);
  gl_Position = projectionMatrix * mv;
  gl_PointSize = n.w * uHeight * 0.19 / -mv.z;
  vGold = smoothstep(1.1, 1.8, n.w);
}`

const NODE_FRAG = /* glsl */ `
uniform float uDim;
varying float vGold;
void main() {
  vec2 c = gl_PointCoord * 2.0 - 1.0;
  float r2 = dot(c, c);
  if (r2 > 1.0) discard;
  // Shade the point as a lit sphere.
  vec3 n = vec3(c.x, -c.y, sqrt(1.0 - r2));
  float light = max(dot(n, normalize(vec3(-0.5, 0.7, 0.6))), 0.0);
  vec3 col = mix(vec3(0.16, 0.42, 0.95), vec3(1.0, 0.66, 0.18), vGold);
  float rim = pow(1.0 - n.z, 2.5);
  gl_FragColor = vec4((col * (0.22 + 0.85 * light) + col * rim * 0.6 + pow(light, 24.0) * 0.5) * uDim, 1.0);
}`

interface Props {
  /** Current scroll stage, 0 to 3. Read every frame. */
  stage: () => number
  pattern?: number
  /** Sign-in page: centred behind the form, and quieter. */
  backdrop?: boolean
  still?: boolean
  onFail?: () => void
}

export default function FlowScene({ stage, pattern = SHAPE.cycle, backdrop = false, still = false, onFail }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const props = useRef({ stage, pattern, still, onFail })
  useEffect(() => { props.current = { stage, pattern, still, onFail } })

  useEffect(() => {
    const el = host.current!
    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: false, alpha: true, powerPreference: 'high-performance' })
      // Without a graphics card the processor draws this and starves everything else, sign-in included.
      // Not every browser honours failIfMajorPerformanceCaveat, so check the renderer's name.
      const gl = renderer.getContext()
      const info = gl.getExtension('WEBGL_debug_renderer_info')
      if (info && /swiftshader|llvmpipe|software|basic render/i.test(String(gl.getParameter(info.UNMASKED_RENDERER_WEBGL)))) {
        renderer.dispose()
        renderer.forceContextLoss()
        throw new Error('software rendering')
      }
    } catch {
      props.current.onFail?.()
      return
    }
    renderer.debug.checkShaderErrors = import.meta.env.DEV
    const canvas = renderer.domElement

    const count = window.innerWidth < 768 ? 700 : 2000
    const STEPS = 48

    const uniforms = {
      uFrom: { value: 0 }, uTo: { value: 1 }, uMix: { value: 0 },
      uPrev: { value: props.current.pattern }, uPattern: { value: props.current.pattern }, uPatternMix: { value: 1 },
      uTime: { value: 0 }, uGold: { value: GOLD[0] }, uDim: { value: 1 }, uPush: { value: 0 },
      uAspect: { value: 1 }, uHeight: { value: 1 }, uPointer: { value: new THREE.Vector2(9, 9) },
    }

    const strip: number[] = [], index: number[] = []
    for (let i = 0; i <= STEPS; i++) {
      strip.push(i / STEPS, -1, 0, i / STEPS, 1, 0)
      if (i < STEPS) index.push(i * 2, i * 2 + 1, i * 2 + 2, i * 2 + 1, i * 2 + 3, i * 2 + 2)
    }
    const fibres = new THREE.InstancedBufferGeometry()
    fibres.setAttribute('position', new THREE.Float32BufferAttribute(strip, 3))
    fibres.setIndex(index)
    fibres.setAttribute('seed', new THREE.InstancedBufferAttribute(Float32Array.from({ length: count * 4 }, Math.random), 4))
    fibres.instanceCount = count
    const fibreMat = new THREE.ShaderMaterial({
      uniforms, vertexShader: FIBRE_VERT, fragmentShader: FIBRE_FRAG, side: THREE.DoubleSide, transparent: true, depthWrite: false,
      blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor,
    })

    const nodes = new THREE.BufferGeometry()
    nodes.setAttribute('position', new THREE.Float32BufferAttribute(new Float32Array(ACCOUNTS * 3), 3))
    nodes.setAttribute('id', new THREE.Float32BufferAttribute(Float32Array.from({ length: ACCOUNTS }, (_, i) => i), 1))
    const nodeMat = new THREE.ShaderMaterial({ uniforms, vertexShader: NODE_VERT, fragmentShader: NODE_FRAG })

    // The shaders move every vertex, so three's own bounds would cull them wrongly.
    const group = new THREE.Group()
    for (const o of [new THREE.Points(nodes, nodeMat), new THREE.Mesh(fibres, fibreMat)]) { o.frustumCulled = false; group.add(o) }
    const scene = new THREE.Scene().add(group)
    const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 60)
    camera.position.z = 12

    let dpr = Math.min(window.devicePixelRatio, 1.75)
    const resize = () => {
      const w = el.clientWidth, h = el.clientHeight
      renderer.setPixelRatio(dpr)
      renderer.setSize(w, h)
      camera.aspect = w / h
      camera.updateProjectionMatrix()
      uniforms.uAspect.value = w / h
      uniforms.uHeight.value = h * dpr
      redraw()
    }

    const pointer = new THREE.Vector2(), look = new THREE.Vector2()
    let push = 0, yaw = 0, pitch = 0, spinYaw = 0, spinPitch = 0, drag: { x: number; y: number } | null = null
    const onMove = (e: PointerEvent) => {
      pointer.set((e.clientX / window.innerWidth) * 2 - 1, 1 - (e.clientY / window.innerHeight) * 2)
      if (e.pointerType === 'mouse') push = 1
      if (!drag) return
      spinYaw += (e.clientX - drag.x) * 0.006
      spinPitch = THREE.MathUtils.clamp(spinPitch + (e.clientY - drag.y) * 0.004, -0.9, 0.9)
      drag = { x: e.clientX, y: e.clientY }
      redraw()
    }
    const onDown = (e: PointerEvent) => {
      if (!(e.target as Element).closest('a,button,input,label,p,h1,h2,img,[data-no-drag]')) drag = { x: e.clientX, y: e.clientY }
    }
    const onUp = () => { drag = null }
    const onLeave = () => { push = 0 }
    const noSelect = (e: Event) => { if (drag) e.preventDefault() }

    let now = props.current.stage(), last = 0, slow = 0, seen = 0, ready = false
    const frame = (dt: number) => {
      if (!ready) return
      const { still } = props.current
      const ease = still ? 1 : 1 - Math.exp(-dt * 5)
      now += (props.current.stage() - now) * ease
      const { from, to, mix } = stageMix(now)
      uniforms.uFrom.value = STAGES[from]
      uniforms.uTo.value = STAGES[to]
      uniforms.uMix.value = mix
      if (props.current.pattern !== uniforms.uPattern.value) {
        uniforms.uPrev.value = uniforms.uPattern.value
        uniforms.uPattern.value = props.current.pattern
        uniforms.uPatternMix.value = 0
      }
      uniforms.uPatternMix.value = still ? 1 : Math.min(1, uniforms.uPatternMix.value + dt / 1.1)
      uniforms.uGold.value = THREE.MathUtils.lerp(GOLD[from], GOLD[to], mix)
      uniforms.uTime.value += dt

      if (!still) {
        look.lerp(pointer, ease)
        uniforms.uPointer.value.lerp(pointer, Math.min(1, dt * 10))
        uniforms.uPush.value += (push - uniforms.uPush.value) * ease
      }
      yaw += (spinYaw - yaw) * ease
      pitch += (spinPitch - pitch) * ease
      group.rotation.set(0.18 + pitch - look.y * 0.14, yaw + look.x * 0.22 + Math.sin(uniforms.uTime.value * 0.16) * 0.3, 0)

      // Beside the text on wide screens, above it on narrow ones.
      const wide = camera.aspect > 1.1
      const side = backdrop ? 0 : wide ? 3 : 0
      const x = [side, side, side, 0], y = backdrop ? [0, 0, 0, 0] : wide ? [0, 0, 0, 0.6] : [2, 2, 2.5, 0.2]
      group.position.set(THREE.MathUtils.lerp(x[from], x[to], mix), THREE.MathUtils.lerp(y[from], y[to], mix), 0)
      group.scale.setScalar(wide ? 1 : 0.5)
      const dim = [1, 1, 1, 0.5]
      uniforms.uDim.value = backdrop ? 0.5 : THREE.MathUtils.lerp(dim[from], dim[to], mix)
      renderer.render(scene, camera)
    }

    const loop = (ms: number) => {
      const raw = (ms - last) / 1000
      last = ms
      frame(Math.min(raw, 0.05))
      // Slow graphics: first drop resolution, then draw fewer fibres, then give up and show the picture.
      if (raw < 3 && ++seen > 20 && (slow += raw > 0.03 ? 1 : -1) > 40) {
        slow = 0
        if (dpr > 1) { dpr = 1; resize() } else if (fibres.instanceCount > 500) fibres.instanceCount /= 2; else props.current.onFail?.()
      }
      slow = Math.max(slow, 0)
    }

    // Stopped by the visitor: no loop, only redraw when they scroll, drag or pick a pattern.
    const redraw = () => { if (props.current.still) frame(0) }
    const play = () => {
      if (!ready) return
      last = performance.now()
      renderer.setAnimationLoop(props.current.still ? null : loop)
      redraw()
    }

    const observer = new ResizeObserver(resize)
    observer.observe(el)
    resize()
    const off = new AbortController()
    const on = { signal: off.signal }
    window.addEventListener('pointermove', onMove, on)
    window.addEventListener('pointerdown', onDown, on)
    window.addEventListener('pointerup', onUp, on)
    window.addEventListener('pointercancel', onUp, on)
    document.documentElement.addEventListener('pointerleave', onLeave, on)
    document.addEventListener('selectstart', noSelect, on)
    canvas.addEventListener('webglcontextlost', () => props.current.onFail?.(), on)
    window.addEventListener('scroll', redraw, on)
    window.addEventListener('flow-redraw', play, on)
    // Drawing before the shaders are compiled would freeze the page for seconds on a first visit.
    void renderer.compileAsync(scene, camera).then(() => {
      if (off.signal.aborted) return
      ready = true
      el.append(canvas)
      play()
    })

    return () => {
      off.abort()
      observer.disconnect()
      renderer.setAnimationLoop(null)
      for (const d of [fibres, nodes, fibreMat, nodeMat, renderer]) d.dispose()
      renderer.forceContextLoss()
      canvas.remove()
    }
  }, [backdrop])

  useEffect(() => { window.dispatchEvent(new Event('flow-redraw')) }, [pattern, still])

  return <div ref={host} aria-hidden="true" className="absolute inset-0" />
}
