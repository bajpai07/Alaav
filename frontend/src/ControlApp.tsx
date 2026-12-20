import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ApiError, assignCase, ctlCase, ctlShelters, listCases, resetNight, reviewCandidates,
  type BoardCase, type Candidate, type CaseDetail, type CaseEvent, type Shelter,
} from './api'
import Evidence from './Evidence'
import MapView, { STALE_MIN } from './MapView'
import { shortName } from './fmt'
import { AuthShell, Badge, Icon, Notice, Skeleton, StateBadge } from './ui'

const SESSION_KEY = 'alaav-control-session' // demo PIN, sessionStorage only. NOT production auth.
const COLUMNS: { key: string; title: string; tone: string; dot: string }[] = [
  { key: 'NEEDS_REVIEW', title: 'Needs review', tone: 'text-bad', dot: 'bg-bad' },
  { key: 'NEW', title: 'New', tone: 'text-slate-100', dot: 'bg-slate-300' },
  { key: 'MATCHED', title: 'Matched', tone: 'text-amber', dot: 'bg-amber' },
  { key: 'IN_PROGRESS', title: 'In progress', tone: 'text-amber', dot: 'bg-amber' },
  { key: 'RESOLVED', title: 'Resolved', tone: 'text-ok', dot: 'bg-ok' },
  { key: 'FAILED', title: 'Failed / cancelled', tone: 'text-mute', dot: 'bg-mute' },
]
const colOf = (s: string) => (s === 'CANCELLED' ? 'FAILED' : s)

const ref = (id: string) => id.slice(-8).toUpperCase()
const plural = (n: number, a: string, b: string) => `${n} ${n === 1 ? a : b}`
function people(c: { men: number; women: number; children: number }) {
  const p = []
  if (c.men) p.push(plural(c.men, 'man', 'men'))
  if (c.women) p.push(plural(c.women, 'woman', 'women'))
  if (c.children) p.push(plural(c.children, 'child', 'children'))
  return p.join(', ') || 'Group size not given'
}
const clockShort = (t?: number) => (t ? new Date(t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '')
const clock = (t?: number) => (t ? new Date(t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '')

/** who fired a transition: the audit event records actor_role and (for system actors) how it was delivered */
function firedBy(e: CaseEvent) {
  if (e.actor_role === 'shelter') return 'Shelter (via API)'
  if (e.actor_role === 'scheduler') return e.via === 'sweeper' ? 'Sweeper (1-min backstop)' : 'EventBridge Scheduler'
  if (e.actor_role === 'control') return 'Control reviewer'
  if (e.actor_role === 'system') return 'System (matcher + engine)'
  return e.actor_role || 'unknown'
}
function eventTitle(e: CaseEvent, name: (id?: string | null) => string) {
  if (e.type === 'HOLD_CREATED') return `Hold created at ${name(e.shelter_id)} (${e.beds} beds)`
  if (e.type === 'CASE_REVIEW_ASSIGNED') return `Reviewer assigned the case to ${name(e.shelter_id)} (NEEDS_REVIEW → MATCHED → hold)`
  if (e.type === 'CASE_ESCALATED') return `Escalated to a human: ${(e.reasons ?? []).join(', ')}`
  return `${name(e.shelter_id)}: ${e.from_state} → ${e.to_state}`
}

// ------------------------------------------------------------------ login
function Login({ onIn }: { onIn: (pin: string) => void }) {
  const [pin, setPin] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  async function go(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true); setErr('')
    try { await listCases(pin); onIn(pin) } catch (x) {
      const ae = x as ApiError
      setErr(ae.status === 429 ? 'Too many wrong PINs. Wait a minute.' : ae.status === 401 ? 'Wrong PIN.' : ae.message)
      setPin('')
    } finally { setBusy(false) }
  }
  return (
    <AuthShell eyebrow="Control room" headline="See every case, shelter and decision in one place."
      points={['Case board with risk flags and a live audit trail.', 'Assign cases that need a human, with the matcher reasons shown.', 'Shelter capacity, map and real test evidence.']}>
    <form onSubmit={go} className="card w-full space-y-5 p-6 lg:border-0 lg:bg-transparent lg:p-0 lg:shadow-none">
      <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-amber/15 text-amber"><Icon name="lock" className="h-6 w-6" /></div>
      <div>
        <h1 className="text-2xl font-extrabold">Control room sign-in</h1>
        <p className="mt-1 text-sm text-mute">Dispatcher view: case board, shelter capacity, map and audit trail.</p>
      </div>
      <label className="block">
        <span className="text-sm font-semibold">PIN</span>
        <input value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 8))} type="password" inputMode="numeric"
          placeholder="Control-room demo PIN" autoComplete="off" className="field mt-1 tracking-widest" />
      </label>
      <Notice tone="amber" icon="alert">
        <b>DEMO ONLY, NOT PRODUCTION AUTH.</b> The PIN is published seed data and is checked on the server.
      </Notice>
      {err && <Notice tone="bad" icon="alert" role="alert">{err}</Notice>}
      <button disabled={!pin || busy} className="btn btn-primary btn-lg w-full">{busy ? 'Checking…' : 'Sign in'}</button>
    </form>
    </AuthShell>
  )
}

// ------------------------------------------------------------------ board
function CaseCard({ c, now, onOpen, selected }: { c: BoardCase; now: number; onOpen: () => void; selected: boolean }) {
  const left = c.hold_state === 'HELD' && c.hold_expires_at ? c.hold_expires_at - now : null
  const used = Math.min(c.reroutes, 3)
  return (
    <button onClick={onOpen} aria-pressed={selected} className={`w-full rounded-xl border bg-panel-2 p-3 text-left transition-colors hover:border-mute ${selected ? 'border-amber ring-1 ring-amber' : 'border-line-soft'}`}>
      <div className="flex items-center justify-between gap-2 text-xs text-mute">
        <span className="num font-semibold tracking-widest">{ref(c.case_id)}</span>
        <span className="num whitespace-nowrap">{clockShort(c.created_at)}</span>
      </div>
      <div className="mt-1.5 text-[15px] font-semibold leading-snug">{people(c)}</div>
      {c.shelter_name && <div className="mt-0.5 text-sm leading-snug text-mute">{c.shelter_name.replace('SYNTHETIC ', '')}</div>}
      <div className="mt-2.5 flex flex-wrap gap-1.5">
        {c.hold_state === 'HELD'
          ? <Badge tone="amber" icon="hourglass">Held{left !== null ? <> · <span className="num">{left > 0 ? Math.ceil(left) + ' s' : 'overdue'}</span></> : ''}</Badge>
          : c.hold_state ? <StateBadge state={c.hold_state} /> : null}
        {c.medical && <Badge tone="bad" icon="medical">Medical</Badge>}
        {c.reroutes > 0 && <Badge tone={c.reroutes >= 3 ? 'bad' : 'grey'} icon="reroute">re-routes <span className="num">{used}/3</span></Badge>}
        {c.reroutes > 3 && <Badge tone="bad" icon="alert">cap reached</Badge>}
      </div>
      {c.status === 'NEEDS_REVIEW' && <div className="btn btn-primary mt-3 w-full text-sm">Assign to shelter →</div>}
    </button>
  )
}

// ------------------------------------------------------------------ reviewer: assign a NEEDS_REVIEW case
function AssignPanel({ pin, id, onDone }: { pin: string; id: string; onDone: () => void }) {
  const [opts, setOpts] = useState<{ beds_needed: number; candidates: Candidate[] } | null>(null)
  const [err, setErr] = useState('')
  const [sid, setSid] = useState('')
  const [note, setNote] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    reviewCandidates(pin, id).then(setOpts).catch((e) => setErr((e as ApiError).message))
  }, [pin, id])
  const pick = opts?.candidates.find((c) => c.shelter_id === sid)
  async function go() {
    setBusy(true); setErr('')
    try {
      await assignCase(pin, id, sid, note)
      setConfirm(false); onDone()
    } catch (e) {
      const ae = e as ApiError
      setErr(ae.code === 'INSUFFICIENT_CAPACITY' ? 'The shelter no longer has enough free beds. Pick another one.'
        : ae.code === 'CASE_STATE_CONFLICT' ? 'This case is no longer waiting for review.' : ae.message)
      setConfirm(false)
      reviewCandidates(pin, id).then(setOpts).catch(() => undefined)
    } finally { setBusy(false) }
  }
  return (
    <section className="rounded-2xl border-2 border-amber/70 bg-amber/5 p-4" aria-label="Assign to shelter">
      <h3 className="flex items-center gap-2 text-base font-bold text-amber"><Icon name="person" /> Assign to shelter (human decision)</h3>
      <p className="mt-1 text-sm text-mute">
        You may choose any shelter, including SPECIAL ones the automatic matcher never uses. The same bed-hold transaction
        still refuses a shelter without enough free beds. Distances are approx straight-line.
      </p>
      {!opts ? (err ? <p className="mt-2 text-sm text-bad">{err}</p> : <Skeleton className="mt-3 h-12" />) : (
        <div className="mt-3 space-y-3">
          <label className="block text-sm font-semibold">Shelter (needs {opts.beds_needed} bed{opts.beds_needed === 1 ? '' : 's'})
            <select value={sid} onChange={(e) => { setSid(e.target.value); setConfirm(false) }}
              className="field mt-1 text-sm font-normal">
              <option value="">Choose a shelter…</option>
              {opts.candidates.map((c) => (
                <option key={c.shelter_id} value={c.shelter_id} disabled={!c.can_hold}>
                  {c.name.replace('SYNTHETIC ', '')} · {c.category} · {c.available}/{c.capacity} free
                  {c.distance_km !== null ? ` · ${c.distance_km} km` : ''} · {c.can_hold ? (c.matcher_would_allow ? 'matcher: OK' : 'matcher: would not choose') : 'no room'}
                </option>
              ))}
            </select>
          </label>
          {pick && (
            <ul className="card-soft space-y-1 p-3 text-sm">
              <li className="font-semibold">{pick.matcher_would_allow ? 'The matcher would accept this shelter:' : 'The matcher would NOT choose this shelter:'}</li>
              {(pick.matcher_would_allow ? pick.reasons : pick.problems).map((t, i) => <li key={i} className={pick.matcher_would_allow ? 'text-ok' : 'text-bad'}>• {t}</li>)}
            </ul>
          )}
          <label className="block text-sm font-semibold">Reviewer note <span className="font-normal text-mute">(optional, max 200, visible to control only)</span>
            <textarea value={note} onChange={(e) => setNote(e.target.value.slice(0, 200))} rows={2}
              className="field mt-1 text-sm font-normal" />
          </label>
          {err && <p role="alert" className="text-sm text-bad">{err}</p>}
          {!confirm ? (
            <button disabled={!sid} onClick={() => setConfirm(true)} className="btn btn-primary w-full">Assign to shelter</button>
          ) : (
            <div role="alertdialog" aria-label="Confirm assignment" className="rounded-xl border-2 border-amber bg-panel p-3">
              <p className="text-sm">Hold {opts.beds_needed} bed{opts.beds_needed === 1 ? '' : 's'} at <b>{pick?.name.replace('SYNTHETIC ', '')}</b> for this case?
                {pick && !pick.matcher_would_allow && <span className="text-bad"> This overrides the automatic rules.</span>} The shelter must still accept.</p>
              <div className="mt-3 grid grid-cols-2 gap-2">
                <button onClick={() => setConfirm(false)} className="btn btn-secondary">Cancel</button>
                <button disabled={busy} onClick={go} className="btn btn-primary">{busy ? 'Assigning…' : 'Yes, assign'}</button>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  )
}

// ------------------------------------------------------------------ detail
function Detail({ pin, id, names, onClose }: { pin: string; id: string; names: Record<string, string>; onClose: () => void }) {
  const [d, setD] = useState<CaseDetail | null>(null)
  const [err, setErr] = useState('')
  const [gone, setGone] = useState(false)
  const [notice, setNotice] = useState('')
  const [tick, setTick] = useState(0)
  useEffect(() => {
    let alive = true
    let t: number | undefined
    const f = () => ctlCase(pin, id).then((r) => alive && (setD(r), setErr(''))).catch((e) => {
      if (!alive) return
      const ae = e as ApiError
      if (ae.status === 404) { setGone(true); window.clearInterval(t) } // e.g. the night was reset: stop polling, no scary error
      else setErr(ae.message)
    })
    f()
    t = window.setInterval(f, 5000)
    return () => { alive = false; window.clearInterval(t) }
  }, [pin, id, tick])
  const name = (sid?: string | null) => (sid && (names[sid] || sid)) || '-'
  const used = d ? Math.min(d.case.reroutes, 3) : 0
  const capHit = d ? d.case.reroutes > 3 || !!d.plan?.review_reasons?.some((r) => r.code === 'REROUTE_CAP_EXCEEDED') : false
  const ranked = d?.plan?.considered ? [...d.plan.considered].sort((a, b) => Number(b.eligible) - Number(a.eligible) || (a.rank ?? 99) - (b.rank ?? 99)) : []
  const eligible = ranked.filter((c) => c.eligible)
  const rejected = ranked.filter((c) => !c.eligible)
  return (
    <aside className="rise fixed inset-x-0 bottom-0 top-9 z-30 overflow-y-auto overscroll-contain bg-panel p-4 sm:p-6 md:left-auto md:right-0 md:w-[540px] md:border-l md:border-line md:shadow-[-30px_0_60px_-20px_rgba(0,0,0,.75)] xl:sticky xl:w-auto xl:shadow-none xl:inset-x-auto xl:bottom-auto xl:top-[7.5rem] xl:z-10 xl:max-h-[calc(100vh-8.5rem)] xl:rounded-2xl xl:border xl:border-line" aria-label="Case detail">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="eyebrow">Case {ref(id)}</div>
          <h2 className="mt-1 flex flex-wrap items-center gap-2 text-2xl font-extrabold">
            {d ? d.case.status.replace('_', ' ') : 'Loading…'}
            {d && <StateBadge state={d.case.status} />}
          </h2>
        </div>
        <button onClick={onClose} className="btn btn-secondary shrink-0" aria-label="Close detail">Close</button>
      </div>
      {notice && <div className="mt-3"><Notice tone="ok" icon="check" role="status">{notice}</Notice></div>}
      {gone && <div className="mt-3"><Notice tone="grey" icon="info" role="status">This case no longer exists (the demo night was reset). Close this panel.</Notice></div>}
      {err && !gone && <p role="alert" className="mt-2 text-sm text-bad">{err}</p>}
      {gone ? null : !d ? <Skeleton className="mt-4 h-40" /> : (
        <div className="mt-5 space-y-6 text-sm">
          <div className="grid grid-cols-2 gap-2.5">
            <div className="card-soft p-3"><div className="text-xs text-mute">Group</div><div className="mt-0.5 text-base font-semibold">{people(d.case.input as { men: number; women: number; children: number })}</div></div>
            <div className="card-soft p-3">
              <div className="text-xs text-mute">Re-routes</div>
              <div className="mt-0.5 flex items-center gap-2 text-base font-semibold">
                <span className="flex gap-1" aria-hidden="true">{[0, 1, 2].map((i) => <span key={i} className={`h-2.5 w-2.5 rounded-full ${i < used ? (capHit ? 'bg-bad' : 'bg-amber') : 'bg-line'}`} />)}</span>
                <span className="num">{used} of 3</span>{capHit ? <span className="text-bad"> · cap reached</span> : ''}
              </div>
              <div className="mt-0.5 text-xs text-mute">tried {d.case.tried_shelters.length ? d.case.tried_shelters.join(', ') : 'none'}</div>
            </div>
            {d.hold && <div className="card-soft col-span-2 p-3"><div className="text-xs text-mute">Active hold</div><div className="mt-0.5 text-base font-semibold">{name(d.hold.shelter_id)} · {d.hold.beds} beds · {d.hold.state}</div></div>}
          </div>
          {d.case.status === 'NEEDS_REVIEW' && <AssignPanel pin={pin} id={id} onDone={() => { setNotice('Assigned. A hold was created and the shelter was asked to confirm.'); setTick((n) => n + 1) }} />}
          {d.extraction && !d.extraction.ok && <Notice tone="bad" icon="alert">AI extraction failed ({d.extraction.failure}); the fail-safe sent this case to human review.</Notice>}

          <section>
            <h3 className="mb-3 text-base font-bold">Audit timeline</h3>
            <ol>
              {d.events.map((e, i) => (
                <li key={i} className="relative flex gap-3 pb-4 last:pb-0">
                  {i < d.events.length - 1 && <span className="absolute left-[7px] top-5 h-[calc(100%-0.75rem)] w-px bg-line" aria-hidden="true" />}
                  <span className="z-10 mt-1 h-4 w-4 shrink-0 rounded-full border-2 border-amber bg-panel" />
                  <div>
                    <div className="text-sm font-medium leading-snug">{eventTitle(e, name)}</div>
                    <div className="mt-0.5 text-xs text-mute">
                      <span className="num">{clock(e.at)}</span> · by <b className="text-slate-200">{firedBy(e)}</b>
                      {e.hold_version != null && <> · hold v{e.hold_version}</>}
                      {e.reason && <> · reason {e.reason}</>}
                      {e.reviewer_note && <> · note: “{e.reviewer_note}”</>}
                    </div>
                  </div>
                </li>
              ))}
            </ol>
          </section>

          <section>
            <h3 className="mb-2 text-base font-bold">{d.plan?.review_reasons?.length ? (d.case.status === 'NEEDS_REVIEW' ? 'Why a human must decide (rules, no AI)' : 'Why this was escalated (rules, no AI)') : 'Why this shelter (matcher, no AI)'}</h3>
            {d.plan?.review_reasons?.length ? (
              <ul className="mb-2 space-y-1 text-bad">{d.plan.review_reasons.map((r) => <li key={r.code} className="flex gap-2"><Icon name="alert" className="mt-0.5 h-4 w-4" />{r.text}</li>)}</ul>
            ) : null}
            {d.plan?.explanation && <p className="mb-2 text-sm text-slate-200">{d.plan.explanation}</p>}
            <p className="mb-3 text-xs text-mute">Distances are approx straight-line. Last matcher run shown; ranked by freshness, distance, beds.</p>
            {ranked.length ? (
              <>
                <ul className="space-y-1.5">
                  {eligible.map((c) => (
                    <li key={c.shelter_id} className="rounded-xl border border-ok/35 bg-ok/5 p-2.5 text-sm">
                      <span className="font-semibold text-ok">{c.rank != null ? `#${c.rank} eligible` : 'eligible'}</span> · {c.explanation}
                    </li>
                  ))}
                </ul>
                {rejected.length > 0 && (
                  <details className="mt-2 rounded-xl border border-line-soft bg-panel-2 p-2.5">
                    <summary className="cursor-pointer text-sm font-semibold text-mute">Rejected shelters ({rejected.length})</summary>
                    <ul className="mt-2 space-y-1.5">
                      {rejected.map((c) => <li key={c.shelter_id} className="text-sm text-mute"><span className="font-semibold text-slate-200">rejected</span> · {c.explanation}</li>)}
                    </ul>
                  </details>
                )}
              </>
            ) : <p className="text-sm text-mute">No shelter evaluation stored for this case.</p>}
          </section>
        </div>
      )}
    </aside>
  )
}

// ------------------------------------------------------------------ shelter table
function SplitBar({ s }: { s: Shelter }) {
  const pct = (n: number) => `${Math.max(0, (n / s.capacity) * 100)}%`
  return (
    <div className="flex h-2 w-full overflow-hidden rounded-full bg-line-soft" role="img"
      aria-label={`${s.available} available, ${s.held} held, ${s.occupied} occupied, ${s.out_of_service} out of service`}>
      <span style={{ width: pct(s.occupied) }} className="bg-slate-400" />
      <span style={{ width: pct(s.held) }} className="bg-amber" />
      <span style={{ width: pct(s.out_of_service) }} className="bg-line" />
      <span style={{ width: pct(s.available) }} className="bg-ok" />
    </div>
  )
}
function ShelterTable({ shelters }: { shelters: Shelter[] }) {
  const rows = shelters.map((s) => {
    const ok = s.available >= 0 && s.held >= 0 && s.occupied >= 0 && s.out_of_service >= 0 &&
      s.available + s.held + s.occupied + s.out_of_service === s.capacity
    return { s, ok, stale: s.updated_minutes_ago > STALE_MIN }
  })
  const thl = 'whitespace-nowrap px-2 py-2.5 xl:px-3 text-xs font-semibold uppercase tracking-wide text-mute'
  const th = thl + ' text-right'
  return (
    <section className="card p-4 sm:p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-bold">Shelter capacity</h2>
        <Badge tone="amber" icon="info">occupancy SIMULATED · shelters synthetic</Badge>
      </div>
      <div className="hidden overflow-x-auto lg:block" tabIndex={0} role="region" aria-label="Shelter capacity table">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-line"><tr>
            <th className={thl}>Shelter</th><th className={thl}>Type</th>
            <th className={th}>Available</th><th className={th}>Held</th><th className={th}>Occupied</th>
            <th className={th}>Out of service</th><th className={th}>Capacity</th>
            <th className={thl + ' hidden w-32 xl:table-cell'}>Split</th><th className={thl}>Check</th><th className={thl}>Updated</th>
          </tr></thead>
          <tbody>
            {rows.map(({ s, ok, stale }) => (
              <tr key={s.shelter_id} className="border-b border-line-soft last:border-0 hover:bg-panel-2/60">
                <td className="xl:min-w-[230px] px-2 py-2.5 xl:px-3 font-medium">{s.name.replace('SYNTHETIC ', '')}</td>
                <td className="px-2 py-2.5 xl:px-3 text-xs text-mute">{s.category}</td>
                <td className="num px-2 py-2.5 xl:px-3 text-right text-base font-bold text-ok">{s.available}</td>
                <td className="num px-2 py-2.5 xl:px-3 text-right text-amber">{s.held}</td>
                <td className="num px-2 py-2.5 xl:px-3 text-right">{s.occupied}</td>
                <td className="num px-2 py-2.5 xl:px-3 text-right text-mute">{s.out_of_service}</td>
                <td className="num px-2 py-2.5 xl:px-3 text-right">{s.capacity}</td>
                <td className="hidden px-2 py-2.5 xl:px-3 xl:table-cell"><SplitBar s={s} /></td>
                <td className="px-2 py-2.5 xl:px-3">{ok ? <Badge tone="ok" icon="check">balanced</Badge> : <Badge tone="bad" icon="alert">MISMATCH</Badge>}</td>
                <td className="whitespace-nowrap px-2 py-2.5 xl:px-3 text-xs">{stale ? <Badge tone="bad" icon="clock">{s.updated_minutes_ago} min · stale</Badge> : <span className="num text-mute">{s.updated_minutes_ago} min</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ul className="grid gap-3 sm:grid-cols-2 lg:hidden">
        {rows.map(({ s, ok, stale }) => (
          <li key={s.shelter_id} className="card-soft p-3">
            <div className="flex items-start justify-between gap-2">
              <div className="font-semibold leading-snug">{s.name.replace('SYNTHETIC ', '')}</div>
              <span className="text-xs text-mute">{s.category}</span>
            </div>
            <div className="mt-2"><SplitBar s={s} /></div>
            <dl className="mt-2 grid grid-cols-5 gap-1 text-center">
              {([['Free', s.available, 'text-ok'], ['Held', s.held, 'text-amber'], ['Occ.', s.occupied, ''], ['Out', s.out_of_service, 'text-mute'], ['Cap.', s.capacity, '']] as const).map(([k, v, c]) => (
                <div key={k}><dd className={`num text-lg font-bold ${c}`}>{v}</dd><dt className="text-xs text-mute">{k}</dt></div>
              ))}
            </dl>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              {ok ? <Badge tone="ok" icon="check">balanced</Badge> : <Badge tone="bad" icon="alert">MISMATCH</Badge>}
              {stale ? <Badge tone="bad" icon="clock">{s.updated_minutes_ago} min · stale</Badge> : <span className="num text-xs text-mute">updated {s.updated_minutes_ago} min ago</span>}
            </div>
          </li>
        ))}
      </ul>
      <p className="mt-4 text-xs text-mute">Check = available + held + occupied + out of service equals capacity (counter check on the displayed numbers). Bar: <span className="text-ok">free</span>, <span className="text-amber">held</span>, grey = occupied, dark = out of service.</p>
    </section>
  )
}

// ------------------------------------------------------------------ main
type Tab = 'board' | 'map' | 'shelters' | 'evidence'
function Dashboard({ pin, onOut }: { pin: string; onOut: () => void }) {
  const [tab, setTab] = useState<Tab>('board')
  const [cases, setCases] = useState<BoardCase[] | null>(null)
  const [shelters, setShelters] = useState<Shelter[]>([])
  const [serverNow, setServerNow] = useState(() => Date.now() / 1000)
  const [err, setErr] = useState('')
  const [sel, setSel] = useState<string | null>(null)
  const [confirm, setConfirm] = useState(false)
  const [resetMsg, setResetMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const skew = useRef(0)
  const alive = useRef(true)

  const refresh = useCallback(async () => {
    try {
      const [c, s] = await Promise.all([listCases(pin), ctlShelters(pin)])
      if (!alive.current) return
      setCases(c.cases); setShelters(s.shelters); setErr('')
      skew.current = c.server_time - Date.now() / 1000
    } catch (e) { if (alive.current) setErr((e as ApiError).message) }
  }, [pin])
  useEffect(() => {
    alive.current = true
    refresh()
    const t = window.setInterval(refresh, 5000)
    return () => { alive.current = false; window.clearInterval(t) }
  }, [refresh])
  useEffect(() => {
    const t = window.setInterval(() => setServerNow(Date.now() / 1000 + skew.current), 1000)
    return () => window.clearInterval(t)
  }, [])

  const names = useMemo(() => Object.fromEntries(shelters.map((s) => [s.shelter_id, shortName(s.name)])), [shelters])
  const open = (id: string) => { setSel(id) }

  async function doReset() {
    setBusy(true); setResetMsg('')
    try {
      const r = await resetNight(pin)
      setResetMsg(`Night reset: ${r.deleted.cases} cases, ${r.deleted.holds} holds removed; ${r.shelters_reset} shelters back to seed.`)
      setSel(null); setConfirm(false); await refresh()
    } catch (e) { setResetMsg('Reset failed: ' + (e as ApiError).message); setConfirm(false) } finally { setBusy(false) }
  }

  const tabs: [Tab, string][] = [['board', 'Case board'], ['map', 'Map'], ['shelters', 'Shelters'], ['evidence', 'Evidence']]
  const total = cases?.length ?? 0
  const docked = tab === 'board' || (tab === 'map' && !!sel)
  const count = (f: (c: BoardCase) => boolean) => (cases ?? []).filter(f).length
  const kpis: { k: string; v: number; tone: string; icon: string }[] = [
    { k: 'Need a person', v: count((c) => c.status === 'NEEDS_REVIEW'), tone: 'text-bad', icon: 'person' },
    { k: 'Waiting for a shelter', v: count((c) => c.hold_state === 'HELD'), tone: 'text-amber', icon: 'hourglass' },
    { k: 'Confirmed', v: count((c) => c.hold_state === 'CONFIRMED'), tone: 'text-ok', icon: 'check' },
    { k: 'Arrived', v: count((c) => c.status === 'RESOLVED'), tone: 'text-ok', icon: 'home' },
  ]
  return (
    <div className="space-y-4">
      <header className="sticky top-9 z-20 -mx-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line-soft bg-ink/95 px-4 py-3 backdrop-blur sm:-mx-6 sm:px-6">
        <div>
          <h1 className="text-xl font-extrabold">Control room</h1>
          <p className="text-xs text-mute"><span className="num">{total}</span> cases · updates every 5 s</p>
        </div>
        <nav className="order-last flex w-full gap-1 overflow-x-auto rounded-full border border-line bg-panel p-1 text-sm sm:order-none sm:w-auto" aria-label="Control room sections">
          {tabs.map(([k, t]) => (
            <button key={k} onClick={() => setTab(k)} aria-current={tab === k} className={`min-h-11 flex-1 whitespace-nowrap rounded-full px-4 font-semibold transition-colors sm:flex-none ${tab === k ? 'bg-amber text-[#1b1200]' : 'text-mute hover:text-white'}`}>{t}</button>
          ))}
        </nav>
        <div className="flex gap-2">
          <button onClick={() => setConfirm(true)} className="btn btn-danger-ghost text-sm">Reset demo night</button>
          <button onClick={onOut} className="btn btn-secondary text-sm">Sign out</button>
        </div>
      </header>

      {err && <Notice tone="bad" icon="alert" role="alert">Connection problem: {err}. Retrying every 5 seconds.</Notice>}
      {resetMsg && <Notice tone="grey" icon="info" role="status">{resetMsg}</Notice>}
      {confirm && (
        <div role="alertdialog" aria-label="Confirm reset" className="rounded-2xl border-2 border-bad bg-panel p-4">
          <p className="text-lg font-bold">Reset the demo night?</p>
          <p className="mt-1 text-sm text-mute">This deletes ALL cases, holds and audit events in the demo table and puts every shelter back to its seed counters. It cannot be undone.</p>
          <div className="mt-3 flex gap-2">
            <button onClick={() => setConfirm(false)} className="btn btn-secondary">Cancel</button>
            <button disabled={busy} onClick={doReset} className="btn btn-danger">{busy ? 'Resetting…' : 'Yes, reset everything'}</button>
          </div>
        </div>
      )}

      {tab === 'board' && cases !== null && (
        <div className="flex flex-wrap gap-2" aria-label="Summary">
          {kpis.map((x) => (
            <div key={x.k} className="card flex items-center gap-2.5 rounded-xl py-1.5 pl-2.5 pr-4">
              <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-panel-2 ${x.tone}`}><Icon name={x.icon} className="h-4 w-4" /></span>
              <span className={`num text-xl font-extrabold leading-none ${x.v ? x.tone : 'text-mute'}`}>{x.v}</span>
              <span className="text-sm text-mute">{x.k}</span>
            </div>
          ))}
        </div>
      )}

      <div className={`grid gap-4 xl:gap-6 ${docked ? 'xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]' : ''}`}>
        <div className="min-w-0">
          {tab === 'board' && (cases === null ? (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3" aria-busy="true"><p className="sr-only">Loading cases…</p>{COLUMNS.map((c) => <Skeleton key={c.key} className="h-48" />)}</div>
          ) : (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3">
              {COLUMNS.map((col) => {
                const list = cases.filter((c) => colOf(c.status) === col.key)
                return (
                  <section key={col.key} className="card p-2.5" aria-label={col.title}>
                    <h2 className={`flex items-center justify-between gap-2 px-1.5 pb-2 pt-1 text-sm font-bold ${col.tone}`}>
                      <span className="flex items-center gap-2"><span className={`h-2 w-2 rounded-full ${col.dot}`} aria-hidden="true" />{col.title}</span>
                      <span className="num rounded-full bg-line px-2 text-xs font-semibold text-slate-100">{list.length}</span>
                    </h2>
                    <div className="space-y-2">
                      {list.length === 0 ? <p className="rounded-xl border border-dashed border-line-soft px-2 py-5 text-center text-xs text-mute">No cases</p>
                        : list.map((c) => <CaseCard key={c.case_id} c={c} now={serverNow} selected={sel === c.case_id} onOpen={() => open(c.case_id)} />)}
                    </div>
                  </section>
                )
              })}
            </div>
          ))}
          {tab === 'map' && <MapView shelters={shelters} cases={cases ?? []} onPick={open} />}
          {tab === 'shelters' && <ShelterTable shelters={shelters} />}
          {tab === 'evidence' && <Evidence />}
        </div>
        {sel && (tab === 'board' || tab === 'map') && <Detail key={sel} pin={pin} id={sel} names={names} onClose={() => setSel(null)} />}
        {!sel && tab === 'board' && (
          <aside className="card sticky top-[7.5rem] hidden flex-col items-center justify-center gap-3 p-10 text-center xl:flex xl:min-h-[420px]" aria-label="No case selected">
            <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-panel-2 text-mute"><Icon name="person" className="h-6 w-6" /></span>
            <h2 className="text-lg font-bold">Select a case</h2>
            <p className="max-w-xs text-sm text-mute">Open a card to see its audit timeline, the matcher&rsquo;s reasons and, for cases needing a person, the assign form.</p>
          </aside>
        )}
      </div>
    </div>
  )
}

export default function ControlApp() {
  const [pin, setPin] = useState<string | null>(() => sessionStorage.getItem(SESSION_KEY))
  if (!pin) return <Login onIn={(p) => { sessionStorage.setItem(SESSION_KEY, p); setPin(p) }} />
  return <Dashboard pin={pin} onOut={() => { sessionStorage.removeItem(SESSION_KEY); setPin(null) }} />
}
