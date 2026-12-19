import { useEffect, useState } from 'react'
import { ApiError, getShelters, newKey, submitStructured, submitText, type Relationship, type Shelter } from './api'
import MapPicker, { type Pin } from './MapPicker'

function Stepper({ label, hint, value, onChange }: { label: string; hint: string; value: number; onChange: (n: number) => void }) {
  return (
    <div className="flex items-center justify-between rounded-xl border border-line bg-panel px-4 py-3">
      <div>
        <div className="font-semibold">{label}</div>
        <div className="text-xs text-mute">{hint}</div>
      </div>
      <div className="flex items-center gap-3">
        <button
          type="button"
          aria-label={`fewer ${label}`}
          disabled={value <= 0}
          onClick={() => onChange(value - 1)}
          className="h-11 w-11 touch-manipulation rounded-full border border-line bg-panel-2 text-2xl leading-none disabled:opacity-30 active:scale-95"
        >
          −
        </button>
        <span className="w-6 text-center text-xl font-bold tabular-nums" aria-live="polite">{value}</span>
        <button
          type="button"
          aria-label={`more ${label}`}
          disabled={value >= 20}
          onClick={() => onChange(value + 1)}
          className="h-11 w-11 touch-manipulation rounded-full border border-amber bg-amber text-2xl leading-none text-ink disabled:opacity-30 active:scale-95"
        >
          +
        </button>
      </div>
    </div>
  )
}

const REL: { v: Relationship | 'unknown'; t: string }[] = [
  { v: 'family', t: 'Same family' },
  { v: 'unrelated', t: 'Not related' },
  { v: 'unknown', t: "Don't know" },
]

export default function ReportForm({ onCreated }: { onCreated: (id: string) => void }) {
  const [men, setMen] = useState(0)
  const [women, setWomen] = useState(0)
  const [children, setChildren] = useState(0)
  const [rel, setRel] = useState<Relationship | 'unknown'>('unknown')
  const [medical, setMedical] = useState(false)
  const [pin, setPin] = useState<Pin | null>(null)
  const [landmark, setLandmark] = useState('')
  const [shelters, setShelters] = useState<Shelter[]>([])
  const [gpsMsg, setGpsMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [useText, setUseText] = useState(false)
  const [text, setText] = useState('')
  const [aiMsg, setAiMsg] = useState('')

  useEffect(() => {
    getShelters().then((r) => setShelters(r.shelters)).catch(() => undefined)
  }, [])

  const total = men + women + children
  const mixed = men > 0 && women + children > 0
  const childrenAlone = children > 0 && men + women === 0

  function locate() {
    setGpsMsg('Finding your location…')
    if (!navigator.geolocation) return setGpsMsg('GPS is not available here. Tap the map instead.')
    navigator.geolocation.getCurrentPosition(
      (p) => {
        setPin({ lat: p.coords.latitude, lng: p.coords.longitude })
        setGpsMsg('Using your GPS location (stored coarsely, about 100 m).')
      },
      () => setGpsMsg('Could not get GPS. Tap the map to drop a pin instead.'),
      { enableHighAccuracy: true, timeout: 8000 },
    )
  }

  async function submit() {
    setErr('')
    setAiMsg('')
    if (!pin) return setErr('Please set the location: use GPS or tap the map.')
    if (!useText && total === 0) return setErr('Add at least one person.')
    if (useText && !text.trim()) return setErr('Write a short description, or switch back to the form.')
    setBusy(true)
    try {
      const key = newKey()
      const r = useText
        ? await submitText(text.trim(), pin.lat, pin.lng, key)
        : await submitStructured(
            {
              men, women, children,
              relationship: mixed && rel !== 'unknown' ? rel : null,
              medical, lat: pin.lat, lng: pin.lng, landmark: landmark.trim().slice(0, 80),
            },
            key,
          )
      onCreated(r.case_id)
    } catch (e) {
      const ae = e as ApiError
      if (useText) setAiMsg('AI is unavailable right now. Please use the form instead.')
      else setErr(ae.message || 'Something went wrong. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="rise space-y-5">
      <header>
        <h1 className="text-2xl font-bold">Report people sleeping outside</h1>
        <p className="mt-1 text-sm text-mute">
          Tell us how many people and where. We find an eligible shelter and ask it to confirm a bed. No names, no photos.
        </p>
      </header>

      {!useText && (
        <section className="space-y-2" aria-label="Who is outside">
          <Stepper label="Men" hint="adult men" value={men} onChange={setMen} />
          <Stepper label="Women" hint="adult women" value={women} onChange={setWomen} />
          <Stepper label="Children" hint="under 18" value={children} onChange={setChildren} />
          {childrenAlone && (
            <p className="rounded-lg border border-amber-dim bg-amber/10 px-3 py-2 text-sm text-amber">
              Children with no adult are always passed to a human reviewer, not auto-placed.
            </p>
          )}
          {mixed && (
            <fieldset className="rounded-xl border border-line bg-panel px-4 py-3">
              <legend className="px-1 text-sm text-mute">Are the men and the women/children one family?</legend>
              <div className="mt-1 grid grid-cols-3 gap-2">
                {REL.map((o) => (
                  <button
                    key={o.t}
                    type="button"
                    aria-pressed={rel === o.v}
                    onClick={() => setRel(o.v)}
                    className={`rounded-lg border px-2 py-2 text-sm ${rel === o.v ? 'border-amber bg-amber text-ink font-semibold' : 'border-line bg-panel-2'}`}
                  >
                    {o.t}
                  </button>
                ))}
              </div>
              <p className="mt-2 text-xs text-mute">If unsure, a human checks before any bed is held.</p>
            </fieldset>
          )}
          <label className="flex items-center justify-between rounded-xl border border-line bg-panel px-4 py-3">
            <span>
              <span className="block font-semibold">Someone needs medical help</span>
              <span className="text-xs text-mute">Sent to a human; call emergency services if urgent.</span>
            </span>
            <input type="checkbox" checked={medical} onChange={(e) => setMedical(e.target.checked)} className="h-6 w-6 accent-amber" />
          </label>
        </section>
      )}

      <section className="space-y-2" aria-label="Location">
        <div className="flex items-center justify-between">
          <h2 className="font-semibold">Where are they?</h2>
          <button type="button" onClick={locate} className="rounded-lg border border-line bg-panel-2 px-3 py-2 text-sm active:scale-95">
            Use my GPS
          </button>
        </div>
        <MapPicker pin={pin} onPin={(p) => { setPin(p); setGpsMsg('Pin placed. Tap again to move it.') }} shelters={shelters} />
        <p className="text-xs text-mute" aria-live="polite">
          {gpsMsg || 'Tap the map to drop a pin. Green dots are synthetic demo shelters.'}
        </p>
        <input
          value={landmark}
          onChange={(e) => setLandmark(e.target.value)}
          maxLength={80}
          placeholder="Landmark (optional label, e.g. near metro gate 2)"
          className="w-full rounded-xl border border-line bg-panel px-4 py-3 text-sm placeholder:text-mute"
        />
      </section>

      <section className="rounded-xl border border-line bg-panel">
        <button
          type="button"
          onClick={() => { setUseText(!useText); setAiMsg('') }}
          aria-expanded={useText}
          className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left"
        >
          <span>
            <span className="block font-semibold">Describe in Hindi / Hinglish (optional)</span>
            <span className="text-xs text-mute">AI reading is currently unavailable, so this goes to a human reviewer. The form is the reliable way.</span>
          </span>
          <span className="shrink-0 font-semibold text-amber">{useText ? 'Use form' : 'Try'}</span>
        </button>
        {useText && (
          <div className="space-y-2 px-4 pb-4">
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              maxLength={600}
              rows={4}
              lang="hi"
              placeholder="जैसे: मेट्रो के पास 2 औरतें और 3 बच्चे सड़क पर सो रहे हैं"
              className="w-full rounded-xl border border-line bg-panel-2 px-3 py-2 text-sm placeholder:text-mute"
            />
            <p className="text-xs text-mute">The AI only reads the numbers. Matching and bed holds are done by fixed rules. Location still comes from the pin.</p>
          </div>
        )}
        {aiMsg && <p role="alert" className="mx-4 mb-4 rounded-lg border border-bad/50 bg-bad/10 px-3 py-2 text-sm text-bad">{aiMsg}</p>}
      </section>

      {err && <p role="alert" className="rounded-lg border border-bad/50 bg-bad/10 px-3 py-2 text-sm text-bad">{err}</p>}

      <button
        type="button"
        onClick={submit}
        disabled={busy}
        className="w-full rounded-2xl bg-amber px-4 py-4 text-lg font-bold text-ink shadow-lg shadow-amber/20 active:scale-[.98] disabled:opacity-60"
      >
        {busy ? 'Sending…' : 'Find a shelter'}
      </button>
    </div>
  )
}
