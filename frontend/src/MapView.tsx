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
    paint: { 'raster-brightness-min': 0.9, 'raster-brightness-max': 0.2, 'raster-hue-rotate': 205, 'raster-saturation': -0.85, 'raster-contrast': -0.3 } }],
}

export const STALE_MIN = 120

/** capacity colour: red = no beds, amber = fewer than 3 (matcher "capacity risk"), green otherwise */
export function capColour(s: Shelter) {
  if (s.available <= 0) return '#ff7a7a'
  if (s.available < 3) return '#ffb02e'
  return '#34d3be'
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
        paint: { 'line-color': '#ffb02e', 'line-width': 2.5, 'line-dasharray': [2, 2] } })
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
        d.style.cssText = `width:18px;height:18px;border-radius:5px;background:${capColour(s)};border:2px solid #0a0f1c;` +
          (stale ? 'outline:2px dashed #ff7a7a;outline-offset:3px;' : 'box-shadow:0 0 0 1px #ffffff88;')
        d.setAttribute('role', 'img')
        d.setAttribute('aria-label', d.title)
        markers.current.push(new maplibregl.Marker({ element: d }).setLngLat([s.lng, s.lat])
          .setPopup(new maplibregl.Popup({ offset: 12 }).setHTML(
            `<div style="color:#0a0f1c;font:14px system-ui"><b>${esc(s.name)}</b><br>${s.available}/${s.capacity} beds available<br>` +
            `<i>occupancy simulated${stale ? ` · STALE ${s.updated_minutes_ago} min` : ` · ${s.updated_minutes_ago} min ago`}</i></div>`))
          .addTo(m))
      }
      const feats: { type: 'Feature'; properties: object; geometry: { type: 'LineString'; coordinates: number[][] } }[] = []
      for (const c of cases) {
        if (!ACTIVE.has(c.status) || c.lat === null || c.lng === null) continue
        const d = document.createElement('div')
        const col = c.status === 'NEEDS_REVIEW' ? '#ff7a7a' : '#ffb02e'
        d.style.cssText = `width:22px;height:22px;border-radius:50%;background:${col};border:4px solid #fff;box-shadow:0 2px 8px rgba(0,0,0,.6);cursor:pointer`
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
    <div className="space-y-3">
      <div ref={el} className="h-[440px] w-full overflow-hidden rounded-2xl border border-line md:h-[560px] xl:h-[640px] 2xl:h-[690px]" role="application" aria-label="Map of shelters and active cases" />
      <div className="card grid gap-x-6 gap-y-2 p-3.5 text-sm sm:grid-cols-2 lg:grid-cols-3" aria-label="Map legend">
        <div className="flex items-center gap-2"><span className="inline-block h-4 w-4 shrink-0 rounded-[5px] bg-ok" />3+ beds free</div>
        <div className="flex items-center gap-2"><span className="inline-block h-4 w-4 shrink-0 rounded-[5px] bg-amber" />under 3 beds (capacity risk)</div>
        <div className="flex items-center gap-2"><span className="inline-block h-4 w-4 shrink-0 rounded-[5px] bg-bad" />no beds</div>
        <div className="flex items-center gap-2"><span className="inline-block h-4 w-4 shrink-0 rounded-[5px] border-2 border-dashed border-bad" />stale occupancy (&gt;{STALE_MIN} min)</div>
        <div className="flex items-center gap-2"><span className="inline-block h-4 w-4 shrink-0 rounded-full border-[3px] border-white bg-amber" />active case (click for detail)</div>
        <div className="flex items-center gap-2"><span className="inline-block h-4 w-4 shrink-0 rounded-full border-[3px] border-white bg-bad" />case needing a person</div>
        <div className="text-xs text-mute sm:col-span-2 lg:col-span-3">Squares are shelters (synthetic, occupancy simulated). Dashed line = case to held shelter, approx straight-line, not a route.</div>
      </div>
    </div>
  )
}

function esc(s: string) {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)
}
