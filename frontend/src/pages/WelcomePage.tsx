import '@fontsource-variable/schibsted-grotesk'
import { ShieldCheck } from 'lucide-react'
import { useRef, useState, type PointerEvent, type ReactNode } from 'react'
import { Link } from 'react-router'
import overview from '@/assets/overview.webp'
import { FlowBackground } from '@/graph/FlowBackground'
import { cn } from '@/lib/utils'

// `shape` matches SHAPE in graph/FlowScene, which is not imported here so the 3D code stays in its own download.
const PATTERNS = [
  { shape: 4, name: 'Round in a circle', text: 'Money leaves an account and comes back to it within 7 days, in five steps or fewer.' },
  { shape: 0, name: 'Many into one', text: 'Eight or more accounts pay the same account within 72 hours.' },
  { shape: 2, name: 'One to many', text: 'One account pays out to eight or more others within 72 hours.' },
  { shape: 3, name: 'Along a chain', text: 'Similar amounts pass through three or more transfers, each within 24 hours of the last.' },
]

const solid = 'inline-flex h-12 items-center rounded-full bg-accent px-7 text-base font-semibold text-accent-fg transition-opacity hover:opacity-90'
const focus = 'focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#ffb13d]'

function Stage({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <section data-stage className={cn('mx-auto mb-[45svh] flex min-h-svh max-w-7xl flex-col justify-end px-6 pb-[8svh] lg:justify-center lg:px-12 lg:pb-0', className)}>
      {children}
    </section>
  )
}

/** Product screenshot in 3D space: it leans towards the pointer, with one real alert lifted off the surface. */
function TiltedScreen() {
  const ref = useRef<HTMLDivElement>(null)
  const lean = (e: PointerEvent) => {
    const r = e.currentTarget.getBoundingClientRect()
    ref.current?.style.setProperty('--ry', `${((e.clientX - r.left) / r.width - 0.5) * 14}deg`)
    ref.current?.style.setProperty('--rx', `${10 - ((e.clientY - r.top) / r.height) * 12}deg`)
  }
  const rest = () => { for (const v of ['--rx', '--ry']) ref.current?.style.removeProperty(v) }
  return (
    <figure className="mx-auto w-full max-w-4xl [perspective:1400px]" onPointerMove={lean} onPointerLeave={rest}>
      <div ref={ref} className="relative transition-transform duration-300 ease-out [transform-style:preserve-3d] [transform:rotateX(var(--rx,10deg))_rotateY(var(--ry,-5deg))] motion-reduce:transform-none motion-reduce:transition-none">
        <img src={overview} width={1440} height={900} loading="lazy" draggable={false}
          alt="TraceGuard overview page with totals for payments, accounts and alerts, and activity charts"
          className="h-auto w-full rounded-xl border border-border shadow-[0_40px_120px_rgba(20,70,200,.45)]" />
        <div className="absolute -bottom-10 right-3 w-64 rounded-lg border border-[#ffb13d]/60 bg-[#0d1728] p-4 text-left shadow-2xl sm:w-72 lg:-right-10 [transform:translateZ(70px)]">
          <p className="flex items-baseline justify-between gap-3 text-sm font-semibold">Account P00073<span className="text-[#ffb13d]">High priority</span></p>
          <p className="mt-1.5 text-sm leading-snug text-[#b4c1d8]">Quiet for 145 days, then 19 payments in 7 days. 95% of the money received was sent on within 48 hours.</p>
        </div>
      </div>
    </figure>
  )
}

export function WelcomePage() {
  const main = useRef<HTMLElement>(null)
  const [picked, setPicked] = useState(PATTERNS[0])

  // Scroll position as a stage number: 1.5 is halfway between the second and third section.
  const stage = () => {
    const tops = [...(main.current?.querySelectorAll<HTMLElement>('[data-stage]') ?? [])].map((s) => s.offsetTop)
    const next = tops.findIndex((t) => t > window.scrollY)
    if (next === 0) return 0
    if (next < 0) return tops.length - 1
    return next - 1 + (window.scrollY - tops[next - 1]) / (tops[next] - tops[next - 1])
  }

  return (
    <div className="dark relative text-text [font-family:'Schibsted_Grotesk_Variable',var(--font-sans)]">
      <FlowBackground stage={stage} pattern={picked.shape} />
      {/* Keeps the words readable where fibres pass behind them. */}
      <div className="pointer-events-none fixed inset-0 bg-gradient-to-t from-[#050b18] via-[#050b18]/70 to-transparent to-65% lg:bg-gradient-to-r lg:via-[#050b18]/55 lg:via-25% lg:to-45%" />

      <header className="fixed inset-x-0 top-0 z-10 bg-gradient-to-b from-[#050b18] to-transparent">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-6 py-5 lg:px-12">
          <span className="flex items-center gap-2 text-lg font-semibold"><ShieldCheck className="h-6 w-6 text-accent" aria-hidden="true" />TraceGuard</span>
          <Link to="/signin" className={cn('rounded-full border border-[#3a5383] bg-[#0a1428]/80 px-5 py-2 text-sm font-semibold hover:border-accent', focus)}>Sign in</Link>
        </div>
      </header>

      <main ref={main} className="relative touch-pan-y cursor-grab active:cursor-grabbing">
        <Stage>
          <h1 className="max-w-[11ch] cursor-auto text-5xl font-semibold leading-[1.02] tracking-[-0.03em] sm:text-6xl lg:text-7xl">See where the money really goes</h1>
          <p className="mt-6 max-w-md cursor-auto text-lg leading-relaxed text-[#b4c1d8]">
            TraceGuard connects every payment to the next, points out the patterns money launderers leave behind, and shows you why.
          </p>
          <div className="mt-9 flex flex-wrap items-center gap-6">
            <Link to="/signin" className={cn(solid, focus)}>Sign in</Link>
            <Link to="/signup" className={cn('rounded-full border border-[#3a5383] bg-[#0a1428]/80 px-7 py-3 text-base font-semibold hover:border-accent', focus)}>Create account</Link>
            <a href="#patterns" className={cn('rounded text-base font-semibold underline decoration-[#3a5383] underline-offset-8 hover:decoration-accent', focus)}>Explore the patterns</a>
          </div>
        </Stage>

        <Stage>
          <h2 className="max-w-[13ch] cursor-auto text-4xl font-semibold leading-[1.06] tracking-[-0.025em] lg:text-6xl">One payment tells you almost nothing</h2>
          <p className="mt-6 max-w-md cursor-auto text-lg leading-relaxed text-[#b4c1d8]">
            Each line is a transfer between two accounts, and each looks ordinary. A few of these are not. Drag the picture to turn it and try to find them.
          </p>
        </Stage>

        <Stage>
          <h2 id="patterns" className="max-w-[13ch] scroll-mt-[45svh] lg:scroll-mt-[25svh] cursor-auto text-4xl font-semibold leading-[1.06] tracking-[-0.025em] lg:text-6xl">Together, they make a shape</h2>
          <p className="mt-6 max-w-md cursor-auto text-lg leading-relaxed text-[#b4c1d8]">Choose a pattern to see how the money moves.</p>
          <div role="group" aria-label="Money movement patterns" data-no-drag className="mt-6 flex max-w-md flex-wrap gap-2">
            {PATTERNS.map((p) => (
              <button key={p.shape} type="button" aria-pressed={p === picked} onClick={() => setPicked(p)}
                className={cn('min-h-11 rounded-full border px-5 text-base font-medium transition-colors', focus,
                  p === picked ? 'border-[#ffb13d] bg-[#ffb13d] text-[#1c1202]' : 'border-[#3a5383] bg-[#0a1428]/80 hover:border-[#ffb13d]')}>
                {p.name}
              </button>
            ))}
          </div>
          <p aria-live="polite" className="mt-6 min-h-28 max-w-md lg:min-h-20 cursor-auto text-lg leading-relaxed">{picked.text}</p>
          <p className="max-w-md cursor-auto text-sm leading-relaxed text-[#8fa0bf]">These are the starting limits, and you can change them. A match is a reason to look closer, not proof of wrongdoing.</p>
        </Stage>

        <Stage className="mb-0 items-center gap-14 py-28 text-center lg:pb-28">
          <div>
            <h2 className="cursor-auto text-4xl font-semibold leading-[1.06] tracking-[-0.025em] lg:text-6xl">Then a person decides</h2>
            <p className="mx-auto mt-5 max-w-xl cursor-auto text-lg leading-relaxed text-[#b4c1d8]">
              Every alert shows the payments behind it, what information is missing, and the innocent reasons it could have.
            </p>
          </div>
          <TiltedScreen />
          <div className="mt-6">
            <Link to="/signin" className={cn(solid, focus)}>Sign in</Link>
            <p className="mt-5 text-sm text-[#8fa0bf]">The screenshot and account shown use made-up data.</p>
          </div>
        </Stage>
      </main>
    </div>
  )
}
