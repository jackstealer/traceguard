import { Component, lazy, Suspense, useState, type ComponentProps, type ReactNode } from 'react'

const FlowScene = lazy(() => import('./FlowScene'))

/** If the 3D code cannot be downloaded, keep the picture instead of breaking the page. */
class KeepPicture extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() { return this.state.failed ? null : this.props.children }
}

/** The 3D payment flow, loaded after the page itself. Browsers without 3D support keep a still picture. */
export function FlowBackground(props: Omit<ComponentProps<typeof FlowScene>, 'onFail'>) {
  const [failed, setFailed] = useState(false)
  return (
    <div className="fixed inset-0 bg-[#050b18]">
      {failed
        ? <img src="/flow-still.webp" alt="" className={`h-full w-full object-cover ${props.backdrop ? 'opacity-40' : 'opacity-70'}`} />
        : <KeepPicture><Suspense fallback={null}><FlowScene {...props} onFail={() => setFailed(true)} /></Suspense></KeepPicture>}
    </div>
  )
}
