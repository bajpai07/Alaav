import { useEffect, useState } from 'react'
import { ApiError, getShelters, newKey, submitStructured, submitText, type Relationship, type Shelter } from './api'
import MapPicker, { type Pin } from './MapPicker'
import { Icon, Notice } from './ui'

function Stepper({ label, hint, value, onChange }: { label: string; hint: string; value: number; onChange: (n: number) => void }) {
  return (
    <div className={`flex items-center justify-between gap-3 rounded-2xl border px-4 py-3 transition-colors ${value > 0 ? 'border-amber/50 bg-panel-2' : 'border-line bg-panel'}`}>
      <div>
        <div className="text-lg font-semibold leading-tight">{label}</div>
        <div className="text-sm text-mute">{hint}</div>
      </div>
      <div className="flex items-center gap-3">
        <button
          type="button"
          aria-label={`fewer ${label}`}
          disabled={value <= 0}
          onClick={() => onChange(value - 1)}
          className="flex h-12 w-12 touch-manipulation items-center justify-center rounded-full border border-line-soft bg-panel-2 text-text hover:border-mute disabled:border-line-soft disabled:bg-transparent disabled:text-line active:scale-95"
        >
          <Icon name="minus" className="h-5 w-5" />
        </button>
        <span className="num w-8 text-center text-3xl font-bold" aria-live="polite">{value}</span>
        <button
          type="button"
          aria-label={`more ${label}`}
          disabled={value >= 20}
          onClick={() => onChange(value + 1)}
          className="flex h-12 w-12 touch-manipulation items-center justify-center rounded-full bg-amber text-[#1b1200] shadow-md shadow-amber/20 hover:bg-[#ffbf55] disabled:opacity-30 active:scale-95"
        >
          <Icon name="plus" className="h-5 w-5" />
        </button>
      </div>
    </div>
  )
}

function StepHead({ n, title, children }: { n: number; title: string; children?: React.ReactNode }) {
  return (
    <div className="flex items-center gap-3">
      <span className="num flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-amber text-sm font-extrabold text-[#1b1200]" aria-hidden="true">{n}</span>
      <h2 className="text-lg font-bold">{title}</h2>
      {children && <div className="ml-auto">{children}</div>}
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
    <div className="rise grid gap-y-7 md:grid-cols-2 md:gap-x-8 xl:grid-cols-[minmax(0,560px)_minmax(0,1fr)] xl:gap-x-12">
      <header className="md:col-span-2">
        <h1 className="text-3xl font-extrabold leading-tight sm:text-4xl">Report people sleeping outside</h1>
        <p className="mt-2 max-w-2xl text-base text-mute">
          Tell us how many people and where. We find an eligible shelter and ask it to confirm a bed. No names, no photos.
        </p>
      </header>

      {!useText && (
        <section className="space-y-3 md:col-start-1" aria-label="Who is outside">
          <StepHead n={1} title="Who is outside?" />
          <Stepper label="Men" hint="adult men" value={men} onChange={setMen} />
          <Stepper label="Women" hint="adult women" value={women} onChange={setWomen} />
          <Stepper label="Children" hint="under 18" value={children} onChange={setChildren} />
          {childrenAlone && (
            <Notice tone="amber" icon="info">Children with no adult are always passed to a human reviewer, not auto-placed.</Notice>
          )}
          {mixed && (
            <fieldset className="rounded-2xl border border-line bg-panel px-4 py-3">
              <legend className="px-1 text-sm font-semibold">Are the men and the women/children one family?</legend>
              <div className="mt-1 grid grid-cols-3 gap-2">
                {REL.map((o) => (
                  <button
                    key={o.t}
                    type="button"
                    aria-pressed={rel === o.v}
                    onClick={() => setRel(o.v)}
                    className={`min-h-11 touch-manipulation rounded-xl border px-2 text-sm ${rel === o.v ? 'border-amber bg-amber font-bold text-[#1b1200]' : 'border-line bg-panel-2 hover:border-mute'}`}
                  >
                    {o.t}
                  </button>
                ))}
              </div>
              <p className="mt-2 text-sm text-mute">If unsure, a human checks before any bed is held.</p>
            </fieldset>
          )}
          <label className={`flex min-h-16 cursor-pointer items-center justify-between gap-4 rounded-2xl border-2 px-4 py-3 transition-colors ${medical ? 'border-bad bg-bad/10' : 'border-line bg-panel hover:border-mute'}`}>
            <span className="flex items-start gap-3">
              <span className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full ${medical ? 'bg-bad text-[#2a0707]' : 'bg-panel-2 text-mute'}`}><Icon name="medical" className="h-4 w-4" /></span>
              <span>
                <span className="block text-lg font-semibold leading-tight">Someone needs medical help</span>
                <span className="text-sm text-mute">Sent to a human; call emergency services if urgent.</span>
              </span>
            </span>
            <input type="checkbox" checked={medical} onChange={(e) => setMedical(e.target.checked)} className="peer sr-only" />
            <span aria-hidden="true" className={`relative h-8 w-14 shrink-0 rounded-full border transition-colors peer-focus-visible:outline peer-focus-visible:outline-[3px] peer-focus-visible:outline-offset-2 peer-focus-visible:outline-focus ${medical ? 'border-bad bg-bad' : 'border-line bg-panel-2'}`}>
              <span className={`absolute top-1 h-6 w-6 rounded-full bg-white transition-all ${medical ? 'left-7' : 'left-1'}`} />
            </span>
          </label>
        </section>
      )}

      <section className="space-y-3 md:col-start-1" aria-label="Location">
        <StepHead n={useText ? 1 : 2} title="Where are they?">
          <button type="button" onClick={locate} className="btn btn-secondary text-sm">
            <Icon name="gps" /> Use my GPS
          </button>
        </StepHead>
      </section>

      {/* the map: below the step heading on mobile, a sticky right-hand column from tablet up */}
      <div className="space-y-3 md:sticky md:top-14 md:col-start-2 md:row-span-5 md:row-start-2 md:self-start">
        <MapPicker pin={pin} onPin={(p) => { setPin(p); setGpsMsg('Tap the map again to move it.') }} shelters={shelters} />
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-mute" aria-label="Map legend">
          <span className="inline-flex items-center gap-1.5"><span className="inline-block h-3.5 w-3.5 rounded-full border-2 border-white bg-amber" /> Your pin</span>
          <span className="inline-flex items-center gap-1.5"><span className="inline-block h-3 w-3 rounded-full bg-ok" /> Synthetic demo shelter</span>
        </div>
        {pin ? (
          <Notice tone="ok" icon="check" role="status"><b>Pin dropped.</b> {gpsMsg || 'Tap the map again to move it.'}</Notice>
        ) : (
          <p className="text-sm text-mute" aria-live="polite">{gpsMsg || 'Tap the map to drop a pin where the people are.'}</p>
        )}
      </div>

      <input
        value={landmark}
        onChange={(e) => setLandmark(e.target.value)}
        maxLength={80}
        placeholder="Landmark (optional), e.g. metro gate 2"
        aria-label="Landmark (optional)"
        className="field text-base md:col-start-1"
      />

      <section className="rounded-2xl border border-dashed border-line bg-transparent md:col-start-1">
        <button
          type="button"
          onClick={() => { setUseText(!useText); setAiMsg('') }}
          aria-expanded={useText}
          className="flex min-h-14 w-full items-center justify-between gap-3 rounded-2xl px-4 py-3 text-left"
        >
          <span>
            <span className="block text-base font-semibold text-mute">Describe in Hindi / Hinglish (optional)</span>
            <span className="text-sm text-mute">AI reading is currently unavailable, so this goes to a human reviewer. The form is the reliable way.</span>
          </span>
          <span className="shrink-0 rounded-lg border border-line px-3 py-1.5 text-sm font-semibold text-text">{useText ? 'Use form' : 'Try'}</span>
        </button>
        {useText && (
          <div className="space-y-2 px-4 pb-4">
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              maxLength={600}
              rows={4}
              lang="hi"
              aria-label="Describe the situation in Hindi or Hinglish"
              placeholder="जैसे: मेट्रो के पास 2 औरतें और 3 बच्चे सड़क पर सो रहे हैं"
              className="field text-base"
            />
            <p className="text-sm text-mute">The AI only reads the numbers. Matching and bed holds are done by fixed rules. Location still comes from the pin.</p>
          </div>
        )}
        {aiMsg && <div className="mx-4 mb-4"><Notice tone="bad" icon="alert" role="alert">{aiMsg}</Notice></div>}
      </section>

      {/* Send: a sticky bottom bar on phones and wide desktops, a normal step in between */}
      <section aria-label="Send" className="space-y-3 max-md:sticky max-md:bottom-0 max-md:z-30 max-md:-mx-4 max-md:border-t max-md:border-line max-md:bg-ink/95 max-md:px-4 max-md:py-3 max-md:backdrop-blur md:col-start-1 xl:sticky xl:bottom-3 xl:z-30 xl:col-span-2 xl:flex xl:flex-wrap xl:items-center xl:gap-x-6 xl:space-y-0 xl:rounded-2xl xl:border xl:border-line xl:bg-ink/95 xl:px-5 xl:py-3 xl:shadow-xl xl:backdrop-blur">
        <div className="max-md:hidden"><StepHead n={useText ? 2 : 3} title="Send" /></div>
        {!useText && (
          <p className="text-sm text-mute"><span className="num font-semibold text-text">{total}</span> {total === 1 ? 'person' : 'people'} · {pin ? 'pin dropped' : 'no pin yet'}</p>
        )}
        {err && <div className="xl:order-last xl:mt-2 xl:w-full"><Notice tone="bad" icon="alert" role="alert">{err}</Notice></div>}
        <button type="button" onClick={submit} disabled={busy} className="btn btn-primary btn-lg w-full xl:ml-auto xl:w-96">
          {busy ? 'Sending…' : 'Find a shelter'}
        </button>
      </section>
    </div>
  )
}
