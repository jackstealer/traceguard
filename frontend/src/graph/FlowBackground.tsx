import { Pause, Play } from 'lucide-react'
import { Component, lazy, Suspense, useState, type ComponentProps, type ReactNode } from 'react'

const FlowScene = lazy(() => import('./FlowScene'))

/** If the 3D code cannot be downloaded, keep the picture instead of breaking the page. */
class KeepPicture extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() { return this.state.failed ? null : this.props.children }
}

/** The 3D payment flow, loaded after the page itself. Browsers without 3D support keep a still picture. */
export function FlowBackground(props: Omit<ComponentProps<typeof FlowScene>, 'onFail' | 'still'>) {
  const [failed, setFailed] = useState(false)
  // Moves even when the system asks for less motion: the owner wants it seen, so everyone gets a button to stop it.
  const [still, setStill] = useState(() => localStorage.getItem('tg-still') === '1')
  const toggle = () => { localStorage.setItem('tg-still', still ? '0' : '1'); setStill(!still) }
  const Icon = still ? Play : Pause
  return (<>
    <div className="fixed inset-0 bg-[#050b18]">
      {failed
        ? <img src="/flow-still.webp" alt="" className={`h-full w-full object-cover ${props.backdrop ? 'opacity-40' : 'opacity-70'}`} />
        : <KeepPicture><Suspense fallback={null}><FlowScene {...props} still={still} onFail={() => setFailed(true)} /></Suspense></KeepPicture>}
    </div>
    {!failed && (
      <button type="button" onClick={toggle} className="fixed bottom-4 right-4 z-10 flex items-center gap-2 rounded-full border border-[#3a5383] bg-[#0a1428]/80 px-4 py-2 text-xs font-medium text-[#e6edf7] hover:border-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent">
        <Icon className="h-3.5 w-3.5" aria-hidden="true" />{still ? 'Play motion' : 'Stop motion'}
      </button>
    )}
  </>)
}
