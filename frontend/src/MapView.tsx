import * as maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import { useEffect, useRef } from 'react'
import type { BoardCase, Shelter } from './api'

maplibregl.setWorkerUrl(workerUrl)

const STYLE: maplibregl.StyleSpecification = {
  version: 8,
  sources: {
    osm: { type: 'raster', tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'], tileSize: 256, maxzoom: 19,
      attribution: '&copy; OpenStreetMap contributors' },
  },
  layers: [{ id: 'osm', type: 'raster', source: 'osm',
    // dark look on the TILES only (an inverted canvas would also recolour our own lines)
    paint: { 'raster-brightness-min': 0.9, 'raster-brightness-max': 0.12, 'raster-hue-rotate': 200, 'raster-saturation': -0.4 } }],
}

export const STALE_MIN = 120

/** capacity colour: red = no beds, amber = fewer than 3 (matcher "capacity risk"), green otherwise */
export function capColour(s: Shelter) {
  if (s.available <= 0) return '#ff6b6b'
  if (s.available < 3) return '#f5a524'
  return '#3ecf8e'
}

const ACTIVE = new Set(['NEW', 'MATCHED', 'IN_PROGRESS', 'NEEDS_REVIEW'])

export default function MapView({ shelters, cases, onPick }: {
  shelters: Shelter[]; cases: BoardCase[]; onPick: (id: string) => void
}) {
  const el = useRef<HTMLDivElement>(null)
  const map = useRef<maplibregl.Map | null>(null)
  const ready = useRef(false)
  const markers = useRef<maplibregl.Marker[]>([])
  const pick = useRef(onPick)
  pick.current = onPick

  useEffect(() => {
    if (!el.current) return
    const m = new maplibregl.Map({ container: el.current, style: STYLE, center: [77.209, 28.6139], zoom: 10.6,
      attributionControl: { compact: true } })
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')
    m.on('load', () => {
      m.addSource('links', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } })
      m.addLayer({ id: 'links', type: 'line', source: 'links',
        paint: { 'line-color': '#f5a524', 'line-width': 2, 'line-dasharray': [2, 2] } })
      ready.current = true
    })
    map.current = m
    return () => { ready.current = false; m.remove() }
  }, [])

  useEffect(() => {
    const m = map.current
    if (!m) return
    const draw = () => {
      markers.current.forEach((x) => x.remove())
      markers.current = []
      const sh = Object.fromEntries(shelters.map((s) => [s.shelter_id, s]))
      for (const s of shelters) {
        const stale = s.updated_minutes_ago > STALE_MIN
        const d = document.createElement('div')
        d.title = `${s.name}\n${s.available} of ${s.capacity} beds available (simulated)${stale ? `\nSTALE: updated ${s.updated_minutes_ago} min ago` : ''}`
        d.style.cssText = `width:16px;height:16px;border-radius:4px;background:${capColour(s)};border:2px solid #0b1220;` +
          (stale ? 'outline:2px dashed #ff6b6b;outline-offset:2px;' : 'box-shadow:0 0 0 1px #ffffff55;')
        d.setAttribute('aria-label', d.title)
        markers.current.push(new maplibregl.Marker({ element: d }).setLngLat([s.lng, s.lat])
          .setPopup(new maplibregl.Popup({ offset: 12 }).setHTML(
            `<div style="color:#0b1220;font:13px system-ui"><b>${esc(s.name)}</b><br>${s.available}/${s.capacity} beds available<br>` +
            `<i>occupancy simulated${stale ? ` · STALE ${s.updated_minutes_ago} min` : ` · ${s.updated_minutes_ago} min ago`}</i></div>`))
          .addTo(m))
      }
      const feats: { type: 'Feature'; properties: object; geometry: { type: 'LineString'; coordinates: number[][] } }[] = []
      for (const c of cases) {
        if (!ACTIVE.has(c.status) || c.lat === null || c.lng === null) continue
        const d = document.createElement('div')
        const col = c.status === 'NEEDS_REVIEW' ? '#ff6b6b' : '#f5a524'
        d.style.cssText = `width:18px;height:18px;border-radius:50%;background:${col};border:3px solid #0b1220;box-shadow:0 0 0 2px ${col};cursor:pointer`
        d.title = `Case ${c.case_id.slice(-8).toUpperCase()} · ${c.status}`
        d.addEventListener('click', (e) => { e.stopPropagation(); pick.current(c.case_id) })
        markers.current.push(new maplibregl.Marker({ element: d }).setLngLat([c.lng, c.lat]).addTo(m))
        const t = c.shelter_id && sh[c.shelter_id]
        if (t) feats.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: [[c.lng, c.lat], [t.lng, t.lat]] } })
      }
      ;(m.getSource('links') as maplibregl.GeoJSONSource | undefined)?.setData({ type: 'FeatureCollection', features: feats })
    }
    if (ready.current) draw()
    else m.once('load', draw)
  }, [shelters, cases])

  return (
    <div className="relative">
      <div ref={el} className="h-[520px] w-full overflow-hidden rounded-2xl border border-line" role="application" aria-label="Map of shelters and active cases" />
      <div className="pointer-events-none absolute bottom-8 left-3 space-y-1 rounded-lg bg-ink/90 p-3 text-[11px] text-slate-200">
        <div><span className="mr-2 inline-block h-3 w-3 rounded-sm bg-ok align-middle" />3+ beds free</div>
        <div><span className="mr-2 inline-block h-3 w-3 rounded-sm bg-amber align-middle" />under 3 beds (capacity risk)</div>
        <div><span className="mr-2 inline-block h-3 w-3 rounded-sm bg-bad align-middle" />no beds</div>
        <div><span className="mr-2 inline-block h-3 w-3 rounded-sm border-2 border-dashed border-bad align-middle" />stale occupancy (&gt;{STALE_MIN} min)</div>
        <div><span className="mr-2 inline-block h-3 w-3 rounded-full bg-amber align-middle" />active case (click for detail)</div>
        <div className="text-mute">Dashed line = case to held shelter, approx straight-line, not a route.</div>
      </div>
    </div>
  )
}

function esc(s: string) {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)
}
