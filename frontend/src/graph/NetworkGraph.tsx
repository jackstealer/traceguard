import cytoscape, { type Core, type ElementDefinition } from 'cytoscape'
import { useEffect, useImperativeHandle, useRef, type Ref } from 'react'
import { useTheme } from '@/stores/theme'

export interface GNode { id: string; kind: 'account' | 'device'; label: string; account_id?: number; account_type?: string | null; in_count?: number; out_count?: number; highlight?: boolean; account_count?: number }
export interface GEdge { id: string; source: string; target: string; kind: string; count?: number; amount_by_currency?: Record<string, number>; first?: string | null; last?: string | null; channels?: string[]; transaction_ids?: number[]; truncated?: boolean }
export interface GraphData { nodes: GNode[]; edges: GEdge[] }

export interface GraphHandle {
  fit: () => void
  png: () => string | undefined
  focus: (text: string) => boolean
  hide: (id: string) => void
  showAll: () => void
  highlightPath: (ids: string[]) => void
  core: () => Core | null
}

const palette = (dark: boolean) => ({
  node: dark ? '#4f8ff7' : '#2563eb', flagged: dark ? '#fbbf24' : '#d97706', device: dark ? '#a78bfa' : '#7c3aed',
  merchant: dark ? '#64748b' : '#94a3b8', edge: dark ? '#334766' : '#b6c2d4', label: dark ? '#c8d3e6' : '#334155',
  active: dark ? '#f87171' : '#dc2626', bg: dark ? '#0f1a2d' : '#ffffff',
})

export function toElements(d: GraphData): ElementDefinition[] {
  return [
    ...d.nodes.map((n) => ({ data: { ...n }, classes: [n.kind, n.highlight ? 'flagged' : '', n.account_type === 'merchant' || n.account_type === 'business' ? 'merchant' : ''].join(' ') })),
    ...d.edges.map((e) => ({ data: { ...e, weight: Math.log2((e.count ?? 1) + 1) }, classes: e.kind === 'USES_DEVICE' ? 'device-edge' : '' })),
  ]
}

interface Props {
  data: GraphData
  onNode?: (n: GNode) => void
  onEdge?: (e: GEdge) => void
  onNodeDouble?: (n: GNode) => void
  layout?: 'cose' | 'concentric' | 'breadthfirst' | 'preset'
  height?: number | string
  handleRef?: Ref<GraphHandle>
  onReady?: (cy: Core) => void
}

export function NetworkGraph({ data, onNode, onEdge, onNodeDouble, layout = 'cose', height = 560, handleRef, onReady }: Props) {
  const el = useRef<HTMLDivElement>(null)
  const cy = useRef<Core | null>(null)
  const dark = useTheme((s) => s.theme === 'dark')
  const handlers = useRef({ onNode, onEdge, onNodeDouble })
  handlers.current = { onNode, onEdge, onNodeDouble }

  useEffect(() => {
    if (!el.current) return
    const c = palette(dark)
    const instance = cytoscape({
      container: el.current,
      elements: toElements(data),
      minZoom: 0.1, maxZoom: 4,
      style: [
        { selector: 'node', style: { 'background-color': c.node, label: 'data(label)', 'font-size': 8, color: c.label, 'text-valign': 'bottom', 'text-margin-y': 3, width: 14, height: 14 } },
        { selector: 'node.merchant', style: { 'background-color': c.merchant, shape: 'round-rectangle' } },
        { selector: 'node.device', style: { 'background-color': c.device, shape: 'diamond', width: 12, height: 12 } },
        { selector: 'node.flagged', style: { 'background-color': c.flagged, width: 20, height: 20, 'border-width': 2, 'border-color': c.bg } },
        { selector: 'node:selected', style: { 'border-width': 3, 'border-color': c.active } },
        { selector: 'edge', style: { width: 'mapData(weight, 1, 6, 1, 4)', 'line-color': c.edge, 'target-arrow-color': c.edge, 'target-arrow-shape': 'triangle', 'arrow-scale': 0.7, 'curve-style': 'bezier', opacity: 0.85 } },
        { selector: 'edge.device-edge', style: { 'line-style': 'dashed', 'target-arrow-shape': 'none', 'line-color': c.device } },
        { selector: 'edge:selected', style: { 'line-color': c.active, 'target-arrow-color': c.active, width: 4 } },
        { selector: '.path', style: { 'line-color': c.active, 'target-arrow-color': c.active, 'border-color': c.active, 'border-width': 3, width: 4 } },
        { selector: '.dim', style: { opacity: 0.15 } },
        { selector: 'node.active', style: { 'background-color': c.active, width: 20, height: 20 } },
        { selector: 'node.newly', style: { 'border-width': 4, 'border-color': c.flagged } },
        { selector: 'edge.active', style: { 'line-color': c.active, 'target-arrow-color': c.active, width: 5 } },
        { selector: 'edge.seen', style: { 'line-color': c.flagged, 'target-arrow-color': c.flagged } },
      ],
      layout: layout === 'preset' ? { name: 'preset' } : layout === 'cose'
        ? { name: 'cose', animate: false, nodeRepulsion: () => 9000, idealEdgeLength: () => 70, randomize: false }
        : { name: layout, animate: false },
    })
    instance.on('tap', 'node', (e) => handlers.current.onNode?.(e.target.data()))
    instance.on('tap', 'edge', (e) => handlers.current.onEdge?.(e.target.data()))
    instance.on('dbltap', 'node', (e) => handlers.current.onNodeDouble?.(e.target.data()))
    cy.current = instance
    onReady?.(instance)
    return () => instance.destroy()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, dark, layout])

  useImperativeHandle(handleRef, () => ({
    fit: () => cy.current?.fit(undefined, 30),
    png: () => cy.current?.png({ full: true, scale: 2, bg: palette(dark).bg }),
    focus: (text) => {
      const c = cy.current
      if (!c) return false
      const hit = c.nodes().filter((n) => String(n.data('label')).toLowerCase().includes(text.toLowerCase()))
      if (!hit.length) return false
      c.elements().unselect()
      hit.select()
      c.animate({ fit: { eles: hit, padding: 80 } }, { duration: 300 })
      return true
    },
    hide: (id) => { cy.current?.getElementById(id).style('display', 'none') },
    showAll: () => { cy.current?.elements().style('display', 'element'); cy.current?.elements().removeClass('path dim') },
    highlightPath: (ids) => {
      const c = cy.current
      if (!c) return
      c.elements().removeClass('path dim')
      if (!ids.length) return
      const set = c.collection()
      ids.forEach((id) => set.merge(c.getElementById(id)))
      for (let i = 0; i + 1 < ids.length; i++) set.merge(c.edges(`[source = "${ids[i]}"][target = "${ids[i + 1]}"]`))
      c.elements().not(set).addClass('dim')
      set.addClass('path')
    },
    core: () => cy.current,
  }), [dark])

  return <div ref={el} style={{ height }} className="w-full rounded-md border border-border bg-surface" />
}

export function downloadPng(dataUrl: string | undefined, name: string) {
  if (!dataUrl) return
  const a = document.createElement('a')
  a.href = dataUrl
  a.download = name
  a.click()
}
