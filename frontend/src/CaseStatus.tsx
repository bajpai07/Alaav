import { useEffect, useMemo, useState } from 'react'
import { ApiError, getCase, getShelters, type CaseDetail, type CaseEvent } from './api'
import { shortName } from './fmt'
import { Badge, CountdownRing, Icon, Notice, Skeleton, StateBadge, SyntheticTag } from './ui'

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

const TONE: Record<Step['tone'], { dot: string; icon: string }> = {
  info: { dot: 'bg-amber/15 text-amber border-amber/50', icon: 'hourglass' },
  ok: { dot: 'bg-ok/15 text-ok border-ok/50', icon: 'check' },
  bad: { dot: 'bg-bad/15 text-bad border-bad/50', icon: 'x' },
  warn: { dot: 'bg-amber/15 text-amber border-amber/50', icon: 'person' },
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

  const name = (id?: string | null) => (id && names[id] && shortName(names[id])) || 'the shelter'
  const steps = useMemo(() => (d ? buildSteps(d, name) : []), [d, names]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!d) {
    return (
      <div className="rise mx-auto max-w-2xl space-y-4" aria-busy="true">
        {err ? (
          <>
            <h1 className="text-2xl font-extrabold">We could not load this case</h1>
            <Notice tone="bad" icon="alert" role="alert">{err}</Notice>
            <button onClick={onNew} className="btn btn-secondary">Start a new report</button>
          </>
        ) : (
          <>
            <p className="sr-only">Loading your case…</p>
            <Skeleton className="h-60" />
            <Skeleton className="h-20" />
            <Skeleton className="h-40" />
          </>
        )}
      </div>
    )
  }

  const hold = d.hold
  const review = d.case.status === 'NEEDS_REVIEW'
  const aiFailed = d.extraction && !d.extraction.ok
  const dist = hold ? d.plan?.ranked.find((r) => r.shelter_id === hold.shelter_id)?.distance_km : undefined
  const held = hold?.state === 'HELD' && !review
  const confirmed = hold?.state === 'CONFIRMED' && !review
  const arrived = !review && (d.case.status === 'RESOLVED' || hold?.state === 'ARRIVED')
  const created = hold ? [...d.events].reverse().find((e) => e.type === 'HOLD_CREATED' && e.shelter_id === hold.shelter_id)?.at : undefined
  const total = created && hold && hold.expires_at > created ? Math.min(900, hold.expires_at - created) : 120
  const left = hold ? Math.max(0, hold.expires_at - now) : 0
  const used = Math.min(d.case.reroutes, 3)

  let head: { title: string; sub: string; tone: 'amber' | 'ok' | 'bad' }
  if (review) head = { title: 'A human will review this case', sub: 'No bed has been held automatically. A control-room volunteer will take over.', tone: 'amber' }
  else if (arrived) head = { title: 'They have arrived', sub: 'Case closed.', tone: 'ok' }
  else if (confirmed) head = { title: `${name(hold!.shelter_id)} is expecting them`, sub: `${hold!.beds} bed${hold!.beds > 1 ? 's' : ''} confirmed.`, tone: 'ok' }
  else if (held) head = { title: `Beds held at ${name(hold!.shelter_id)}`, sub: countdown(hold!.expires_at, now), tone: 'amber' }
  else if (['FAILED', 'CANCELLED'].includes(d.case.status)) head = { title: 'This case was closed', sub: 'Start a new report if people are still outside.', tone: 'bad' }
  else head = { title: 'Finding a shelter…', sub: 'Checking eligibility and free beds.', tone: 'amber' }

  const border = { amber: 'border-amber/60', ok: 'border-ok/60', bad: 'border-bad/60' }[head.tone]
  const glow = { amber: 'shadow-[0_0_60px_-30px_rgba(255,176,46,.55)]', ok: 'shadow-[0_0_60px_-28px_rgba(52,211,190,.6)]', bad: '' }[head.tone]
  const stateKey = review ? 'NEEDS_REVIEW' : arrived ? 'ARRIVED' : confirmed ? 'CONFIRMED' : held ? 'HELD' : d.case.status

  const inp = d.case.input as { men?: number; women?: number; children?: number; medical?: boolean }
  const nPeople = [inp.men && `${inp.men} ${inp.men === 1 ? 'man' : 'men'}`, inp.women && `${inp.women} ${inp.women === 1 ? 'woman' : 'women'}`, inp.children && `${inp.children} ${inp.children === 1 ? 'child' : 'children'}`].filter(Boolean).join(', ')

  return (
    <div className="rise mx-auto grid max-w-2xl gap-6 lg:max-w-none lg:grid-cols-2 lg:items-start lg:gap-10">
      <div className="space-y-6">
      <section className={`card border-2 p-5 sm:p-6 xl:p-8 ${border} ${glow}`} aria-label="Status">
        <div className="flex items-center justify-between gap-3">
          <span className="eyebrow">Case {d.case.case_id.slice(-8)}</span>
          <StateBadge state={stateKey} />
        </div>
        <h1 className="mt-3 text-3xl font-extrabold leading-tight xl:text-4xl">{head.title}</h1>
        <p className="mt-2 text-base text-slate-200">{head.sub}</p>

        {hold && !review && (
          <div className="mt-5 flex flex-col items-center gap-5 sm:flex-row sm:items-center xl:mt-8 xl:gap-8">
            {held ? <CountdownRing left={left} total={total} />
              : (
                <div className={`success-pulse flex h-36 w-36 shrink-0 items-center justify-center rounded-full border-[9px] xl:h-48 xl:w-48 ${confirmed || arrived ? 'border-ok text-ok' : 'border-line text-mute'}`} aria-hidden="true">
                  <Icon name="check" className="h-14 w-14" />
                </div>
              )}
            <dl className="grid w-full flex-1 grid-cols-2 gap-3">
              <div className="card-soft col-span-2 p-3">
                <dt className="text-sm text-mute">Shelter</dt>
                <dd className="text-lg font-bold leading-snug xl:text-xl">{name(hold.shelter_id)}<SyntheticTag /></dd>
              </div>
              <div className="card-soft p-3">
                <dt className="text-sm text-mute">Distance</dt>
                <dd className="num text-lg font-bold">{dist !== undefined ? `${dist.toFixed(1)} km` : 'n/a'}</dd>
                <dd className="text-xs text-mute">approx. straight-line</dd>
              </div>
              <div className="card-soft p-3">
                <dt className="text-sm text-mute">Beds</dt>
                <dd className="num text-lg font-bold">{hold.beds}</dd>
                <dd className="text-xs text-mute">{confirmed || arrived ? 'confirmed' : 'held for you'}</dd>
              </div>
            </dl>
          </div>
        )}

        {review && (
          <div className="mt-5 space-y-3">
            {d.plan?.review_reasons?.length ? (
              <div className="card-soft p-4">
                <div className="text-sm font-semibold text-mute">Why a person needs to look</div>
                <ul className="mt-2 space-y-1.5 text-base">
                  {d.plan.review_reasons.map((r) => <li key={r.code} className="flex gap-2"><Icon name="person" className="mt-1 h-4 w-4 text-amber" />{r.text}</li>)}
                </ul>
              </div>
            ) : null}
            <p className="text-sm text-mute">You do not need to do anything else. Keep this page open: it updates every 5 seconds.</p>
          </div>
        )}
      </section>

      {aiFailed && (
        <Notice tone="bad" icon="alert" role="alert">
          AI is unavailable right now, so this written report could not be read. A human will review it. Next time please use the form.
        </Notice>
      )}

      {d.plan?.explanation && !review && (
        <section className="card p-4" aria-label="Why this shelter">
          <h2 className="text-base font-bold">Why this shelter</h2>
          <p className="mt-1 text-base leading-relaxed text-mute">{d.plan.explanation}</p>
        </section>
      )}

      </div>

      <div className="space-y-6">
      <section aria-label="Timeline" className="card p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-bold xl:text-xl">What is happening</h2>
          {d.case.reroutes > 0 && (
            <Badge tone={used >= 3 ? 'bad' : 'amber'} icon="reroute">
              <span className="num">{used} of 3</span> re-routes used{d.case.reroutes > 3 ? ' · cap reached' : ''}
            </Badge>
          )}
        </div>
        <ol className="relative">
          {steps.map((s, i) => {
            const t = TONE[s.tone]
            return (
              <li key={s.key} className="rise relative flex gap-4 pb-5 last:pb-0 xl:pb-7">
                {i < steps.length - 1 && <span className="absolute left-[15px] top-8 h-[calc(100%-1.5rem)] w-px bg-line" aria-hidden="true" />}
                <span className={`z-10 flex h-8 w-8 shrink-0 items-center justify-center rounded-full border ${t.dot}`}><Icon name={t.icon} className="h-4 w-4" /></span>
                <div className="pt-0.5">
                  <div className="text-base leading-snug xl:text-lg">{s.title}</div>
                  <div className="num text-sm text-mute">{timeLabel(s.at)}</div>
                </div>
              </li>
            )
          })}
        </ol>
        {d.case.reroutes > 0 && (
          <p className="mt-4 text-sm text-mute">Re-routed {used} time{used > 1 ? 's' : ''} (max 3, then a human takes over{d.case.reroutes > 3 ? '; cap reached' : ''}).</p>
        )}
      </section>

      <section className="card p-5" aria-label="Case details">
        <h2 className="text-lg font-bold">Case details</h2>
        <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-3 text-base">
          <div><dt className="text-sm text-mute">Case</dt><dd className="num font-semibold uppercase tracking-wide">{d.case.case_id.slice(-8)}</dd></div>
          <div><dt className="text-sm text-mute">People reported</dt><dd className="font-semibold">{nPeople || 'see reviewer'}</dd></div>
          <div><dt className="text-sm text-mute">Re-routes used</dt><dd className="num font-semibold">{used} of 3{d.case.reroutes > 3 ? ' · cap reached' : ''}</dd></div>
          <div><dt className="text-sm text-mute">Medical concern</dt><dd className="font-semibold">{inp.medical ? 'Yes' : 'None reported'}</dd></div>
        </dl>
      </section>

      {err && <p className="text-sm text-mute">Connection problem, retrying… ({err})</p>}
      <p className="text-sm text-mute">Updates every 5 seconds.</p>
      <button onClick={onNew} className="btn btn-secondary w-full">
        New report
      </button>
      </div>
    </div>
  )
}
