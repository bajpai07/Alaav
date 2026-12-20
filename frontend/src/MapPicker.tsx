import * as maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import { useEffect, useRef } from 'react'
import type { Shelter } from './api'

maplibregl.setWorkerUrl(workerUrl) // Vite: the default worker URL does not resolve after pre-bundling

export interface Pin {
  lat: number
  lng: number
}

const DELHI: [number, number] = [77.209, 28.6139]

// Stock OSM raster tiles (demo only; tile usage policy applies). The dark look is a CSS filter.
const STYLE: maplibregl.StyleSpecification = {
  version: 8,
  sources: {
    osm: {
      type: 'raster',
      tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
      tileSize: 256,
      maxzoom: 19,
      attribution: '&copy; OpenStreetMap contributors',
    },
  },
  layers: [{ id: 'osm', type: 'raster', source: 'osm',
    // dark look on the TILES only (an inverted canvas would also recolour our own lines)
    paint: { 'raster-brightness-min': 0.9, 'raster-brightness-max': 0.2, 'raster-hue-rotate': 205, 'raster-saturation': -0.85, 'raster-contrast': -0.3 } }],
}

export default function MapPicker({
  pin,
  onPin,
  shelters,
}: {
  pin: Pin | null
  onPin: (p: Pin) => void
  shelters: Shelter[]
}) {
  const el = useRef<HTMLDivElement>(null)
  const map = useRef<maplibregl.Map | null>(null)
  const marker = useRef<maplibregl.Marker | null>(null)
  const onPinRef = useRef(onPin)
  onPinRef.current = onPin

  useEffect(() => {
    if (!el.current) return
    const m = new maplibregl.Map({
      container: el.current,
      style: STYLE,
      center: DELHI,
      zoom: 10.5,
      attributionControl: { compact: true },
    })
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')
    m.on('click', (e) => onPinRef.current({ lat: e.lngLat.lat, lng: e.lngLat.lng }))
    map.current = m
    return () => m.remove()
  }, [])

  useEffect(() => {
    const m = map.current
    if (!m) return
    const ms = shelters.map((s) => {
      const d = document.createElement('div')
      d.title = `${s.name} (synthetic)`
      d.style.cssText =
        'width:12px;height:12px;border-radius:50%;background:#34d3be;border:2px solid #0a0f1c;box-shadow:0 0 0 1px #34d3be99'
      return new maplibregl.Marker({ element: d }).setLngLat([s.lng, s.lat]).addTo(m)
    })
    return () => ms.forEach((x) => x.remove())
  }, [shelters])

  useEffect(() => {
    const m = map.current
    if (!m) return
    marker.current?.remove()
    marker.current = null
    if (pin) {
      const d = document.createElement('div')
      d.className = 'pulse'
      d.style.cssText =
        'width:28px;height:28px;border-radius:50%;background:#ffb02e;border:4px solid #fff;box-shadow:0 2px 10px rgba(0,0,0,.6)'
      marker.current = new maplibregl.Marker({ element: d }).setLngLat([pin.lng, pin.lat]).addTo(m)
      m.easeTo({ center: [pin.lng, pin.lat], zoom: Math.max(m.getZoom(), 13), duration: 500 })
    }
  }, [pin])

  return (
    <div
      ref={el}
      className="h-72 w-full overflow-hidden rounded-2xl border border-line sm:h-80 md:h-[460px] xl:h-[600px] 2xl:h-[660px]"
      role="application"
      aria-label="Map: tap to drop a pin where the people are"
    />
  )
}
