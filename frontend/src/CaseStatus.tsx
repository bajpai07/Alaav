import { useEffect, useMemo, useState } from 'react'
import { ApiError, getCase, getShelters, type CaseDetail, type CaseEvent } from './api'

const DONE = new Set(['RESOLVED', 'FAILED', 'CANCELLED'])

interface Step { key: string; tone: 'info' | 'ok' | 'bad' | 'warn'; title: string; at?: number }

function timeLabel(at?: number) {
  if (!at) return ''
  return new Date(at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

function buildSteps(d: CaseDetail, name: (id?: string | null) => string): Step[] {
  const steps: Step[] = [{ key: 'recv', tone: 'ok', title: 'Report received', at: d.events[0]?.at }]
  d.events.forEach((e: CaseEvent, i) => {
    const k = `${i}-${e.type}`
    if (e.type === 'HOLD_CREATED') steps.push({ key: k, tone: 'info', title: `Beds held at ${name(e.shelter_id)}, asking them to confirm`, at: e.at })
    else if (e.type === 'CASE_ESCALATED') steps.push({ key: k, tone: 'warn', title: 'Passed to a human reviewer', at: e.at })
    else if (e.type === 'HOLD_TRANSITION') {
      const n = name(e.shelter_id)
      const s = e.to_state
      if (s === 'CONFIRMED') steps.push({ key: k, tone: 'ok', title: `${n} confirmed the beds`, at: e.at })
      else if (s === 'DECLINED') steps.push({ key: k, tone: 'bad', title: `${n} declined. Beds released, finding another shelter`, at: e.at })
      else if (s === 'EXPIRED') steps.push({ key: k, tone: 'bad', title: `${n} did not answer in time. Beds released, re-routing`, at: e.at })
      else if (s === 'ARRIVED') steps.push({ key: k, tone: 'ok', title: `Arrived at ${n}`, at: e.at })
      else if (s === 'CANCELLED') steps.push({ key: k, tone: 'bad', title: `Hold at ${n} cancelled`, at: e.at })
      else if (s === 'RELEASED') steps.push({ key: k, tone: 'bad', title: `Beds at ${n} released (no-show)`, at: e.at })
    }
  })
  return steps
}

const TONE: Record<Step['tone'], string> = {
  info: 'bg-amber', ok: 'bg-ok', bad: 'bg-bad', warn: 'bg-amber',
}

function countdown(expires: number, now: number) {
  const s = Math.max(0, expires - now)
  if (s <= 0) return 'Waiting for the shelter’s answer, any moment now'
  if (s < 60) return 'less than a minute left to confirm'
  return `about ${Math.round(s / 60)} minute${Math.round(s / 60) === 1 ? '' : 's'} left to confirm`
}

export default function CaseStatus({ caseId, onNew }: { caseId: string; onNew: () => void }) {
  const [d, setD] = useState<CaseDetail | null>(null)
  const [err, setErr] = useState('')
  const [names, setNames] = useState<Record<string, string>>({})
  const [now, setNow] = useState(() => Date.now() / 1000)

  useEffect(() => {
    getShelters().then((r) => setNames(Object.fromEntries(r.shelters.map((s) => [s.shelter_id, s.name])))).catch(() => undefined)
  }, [])

  useEffect(() => {
    let alive = true
    let timer: number | undefined
    const tick = async () => {
      try {
        const r = await getCase(caseId)
        if (!alive) return
        setD(r)
        setErr('')
        if (DONE.has(r.case.status)) return
      } catch (e) {
        if (!alive) return
        setErr(e instanceof ApiError ? e.message : 'Connection problem. Retrying…')
      }
      timer = window.setTimeout(tick, 5000)
    }
    tick()
    return () => { alive = false; window.clearTimeout(timer) }
  }, [caseId])

  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => window.clearInterval(t)
  }, [])

  const name = (id?: string | null) => (id && names[id]) || 'the shelter'
  const steps = useMemo(() => (d ? buildSteps(d, name) : []), [d, names]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!d) {
    return (
      <div className="rise space-y-3">
        <p className="text-mute">{err || 'Loading your case…'}</p>
        {err && <button onClick={onNew} className="rounded-lg border border-line px-3 py-2 text-sm">Start a new report</button>}
      </div>
    )
  }

  const hold = d.hold
  const review = d.case.status === 'NEEDS_REVIEW'
  const aiFailed = d.extraction && !d.extraction.ok
  const dist = hold ? d.plan?.ranked.find((r) => r.shelter_id === hold.shelter_id)?.distance_km : undefined

  let head: { title: string; sub: string; tone: string }
  if (review) head = { title: 'A human will review this case', sub: 'No bed has been held automatically. A control-room volunteer will take over.', tone: 'border-amber text-amber' }
  else if (d.case.status === 'RESOLVED' || hold?.state === 'ARRIVED') head = { title: 'They have arrived', sub: 'Case closed.', tone: 'border-ok text-ok' }
  else if (hold?.state === 'CONFIRMED') head = { title: `${name(hold.shelter_id)} is expecting them`, sub: `${hold.beds} bed${hold.beds > 1 ? 's' : ''} confirmed.`, tone: 'border-ok text-ok' }
  else if (hold?.state === 'HELD') head = { title: `Beds held at ${name(hold.shelter_id)}`, sub: countdown(hold.expires_at, now), tone: 'border-amber text-amber' }
  else if (['FAILED', 'CANCELLED'].includes(d.case.status)) head = { title: 'This case was closed', sub: 'Start a new report if people are still outside.', tone: 'border-bad text-bad' }
  else head = { title: 'Finding a shelter…', sub: 'Checking eligibility and free beds.', tone: 'border-amber text-amber' }

  return (
    <div className="rise space-y-5">
      <div className={`rounded-2xl border-2 bg-panel p-5 ${head.tone}`}>
        <div className="text-xs uppercase tracking-widest text-mute">Case {d.case.case_id.slice(-8)}</div>
        <h1 className="mt-1 text-2xl font-bold">{head.title}</h1>
        <p className="mt-1 text-sm text-slate-200">{head.sub}</p>
        {hold && !review && (
          <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
            <div className="rounded-lg bg-panel-2 p-3">
              <dt className="text-xs text-mute">Shelter</dt>
              <dd className="font-semibold text-slate-100">{name(hold.shelter_id)}</dd>
            </div>
            <div className="rounded-lg bg-panel-2 p-3">
              <dt className="text-xs text-mute">Distance (approx. straight-line)</dt>
              <dd className="font-semibold text-slate-100">{dist !== undefined ? `${dist.toFixed(1)} km` : 'n/a'}</dd>
            </div>
          </dl>
        )}
        {review && d.plan?.review_reasons?.length ? (
          <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-slate-200">
            {d.plan.review_reasons.map((r) => <li key={r.code}>{r.text}</li>)}
          </ul>
        ) : null}
      </div>

      {aiFailed && (
        <p role="alert" className="rounded-lg border border-bad/50 bg-bad/10 px-3 py-2 text-sm text-bad">
          AI is unavailable right now, so this written report could not be read. A human will review it. Next time please use the form.
        </p>
      )}

      {d.plan?.explanation && !review && (
        <p className="rounded-xl border border-line bg-panel px-4 py-3 text-sm text-mute">
          <span className="font-semibold text-slate-200">Why this shelter: </span>{d.plan.explanation}
        </p>
      )}

      <section aria-label="Timeline">
        <h2 className="mb-3 font-semibold">What is happening</h2>
        <ol className="relative space-y-4 border-l border-line pl-5">
          {steps.map((s) => (
            <li key={s.key} className="rise relative">
              <span className={`absolute -left-[27px] top-1.5 h-3 w-3 rounded-full ring-4 ring-ink ${TONE[s.tone]}`} />
              <div className="text-sm">{s.title}</div>
              <div className="text-xs text-mute">{timeLabel(s.at)}</div>
            </li>
          ))}
        </ol>
        {d.case.reroutes > 0 && <p className="mt-3 text-xs text-mute">Re-routed {Math.min(d.case.reroutes, 3)} time{Math.min(d.case.reroutes, 3) > 1 ? 's' : ''} (max 3, then a human takes over{d.case.reroutes > 3 ? '; cap reached' : ''}).</p>}
      </section>

      {err && <p className="text-xs text-mute">Connection problem, retrying… ({err})</p>}
      <p className="text-xs text-mute">Updates every 5 seconds.</p>
      <button onClick={onNew} className="w-full rounded-2xl border border-line bg-panel px-4 py-3 font-semibold active:scale-[.98]">
        New report
      </button>
    </div>
  )
}
