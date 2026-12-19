import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ApiError, assignCase, ctlCase, ctlShelters, listCases, resetNight, reviewCandidates,
  type BoardCase, type Candidate, type CaseDetail, type CaseEvent, type Shelter,
} from './api'
import Evidence from './Evidence'
import MapView, { STALE_MIN } from './MapView'

const SESSION_KEY = 'alaav-control-session' // demo PIN, sessionStorage only. NOT production auth.
const COLUMNS: { key: string; title: string; tone: string }[] = [
  { key: 'NEW', title: 'New', tone: 'text-slate-200' },
  { key: 'NEEDS_REVIEW', title: 'Needs review', tone: 'text-bad' },
  { key: 'MATCHED', title: 'Matched', tone: 'text-amber' },
  { key: 'IN_PROGRESS', title: 'In progress', tone: 'text-amber' },
  { key: 'RESOLVED', title: 'Resolved', tone: 'text-ok' },
  { key: 'FAILED', title: 'Failed / cancelled', tone: 'text-mute' },
]
const colOf = (s: string) => (s === 'CANCELLED' ? 'FAILED' : s)

const ref = (id: string) => id.slice(-8).toUpperCase()
const plural = (n: number, a: string, b: string) => `${n} ${n === 1 ? a : b}`
function people(c: { men: number; women: number; children: number }) {
  const p = []
  if (c.men) p.push(plural(c.men, 'man', 'men'))
  if (c.women) p.push(plural(c.women, 'woman', 'women'))
  if (c.children) p.push(plural(c.children, 'child', 'children'))
  return p.join(', ') || 'no people'
}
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
    <form onSubmit={go} className="rise mx-auto max-w-sm space-y-5 pt-10">
      <h1 className="text-2xl font-bold">Control room sign-in</h1>
      <input value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 8))} type="password" inputMode="numeric"
        placeholder="Control-room demo PIN" autoComplete="off" className="w-full rounded-xl border border-line bg-panel px-3 py-3 tracking-widest" />
      <p className="rounded-lg border border-amber-dim bg-amber/10 px-3 py-2 text-xs text-amber">
        DEMO ONLY, NOT PRODUCTION AUTH. The PIN is published seed data and is checked on the server.
      </p>
      {err && <p role="alert" className="rounded-lg border border-bad/50 bg-bad/10 px-3 py-2 text-sm text-bad">{err}</p>}
      <button disabled={!pin || busy} className="w-full rounded-2xl bg-amber px-4 py-3 text-lg font-bold text-ink disabled:opacity-50">{busy ? 'Checking…' : 'Sign in'}</button>
    </form>
  )
}

// ------------------------------------------------------------------ board
function CaseCard({ c, now, onOpen, selected }: { c: BoardCase; now: number; onOpen: () => void; selected: boolean }) {
  const left = c.hold_state === 'HELD' && c.hold_expires_at ? c.hold_expires_at - now : null
  return (
    <button onClick={onOpen} className={`w-full rounded-xl border bg-panel-2 p-3 text-left transition hover:border-amber ${selected ? 'border-amber' : 'border-line'}`}>
      <div className="flex items-center justify-between text-[11px] text-mute">
        <span className="tracking-widest">{ref(c.case_id)}</span><span>{clock(c.created_at)}</span>
      </div>
      <div className="mt-1 text-sm font-semibold">{people(c)}</div>
      {c.shelter_name && <div className="mt-1 text-xs text-slate-300">{c.shelter_name.replace('SYNTHETIC ', '')}</div>}
      <div className="mt-2 flex flex-wrap gap-1.5 text-[11px]">
        {c.hold_state && <span className="rounded-full bg-amber/15 px-2 py-0.5 text-amber">{c.hold_state}{left !== null ? ` · ${left > 0 ? Math.ceil(left) + ' s' : 'overdue'}` : ''}</span>}
        <span className={`rounded-full px-2 py-0.5 ${c.reroutes ? 'bg-bad/15 text-bad' : 'bg-line text-mute'}`}>re-routes {Math.min(c.reroutes, 3)}/3{c.reroutes > 3 ? ' · cap reached' : ''}</span>
        {c.medical && <span className="rounded-full bg-bad/15 px-2 py-0.5 text-bad">medical</span>}
      </div>
      {c.status === 'NEEDS_REVIEW' && <div className="mt-2 rounded-lg bg-amber px-2 py-1 text-center text-xs font-bold text-ink">Assign to shelter →</div>}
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
    <section className="rounded-xl border-2 border-amber bg-amber/5 p-3" aria-label="Assign to shelter">
      <h3 className="font-semibold text-amber">Assign to shelter (human decision)</h3>
      <p className="mt-1 text-xs text-mute">
        You may choose any shelter, including SPECIAL ones the automatic matcher never uses. The same bed-hold transaction
        still refuses a shelter without enough free beds. Distances are approx straight-line.
      </p>
      {!opts ? <p className="mt-2 text-xs text-mute">{err || 'Loading shelters…'}</p> : (
        <div className="mt-3 space-y-2">
          <label className="block text-xs text-mute">Shelter (needs {opts.beds_needed} bed{opts.beds_needed === 1 ? '' : 's'})
            <select value={sid} onChange={(e) => { setSid(e.target.value); setConfirm(false) }}
              className="mt-1 w-full rounded-lg border border-line bg-panel px-2 py-2 text-sm text-slate-100">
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
            <ul className="space-y-1 rounded-lg bg-panel-2 p-2 text-xs">
              <li className="font-semibold">{pick.matcher_would_allow ? 'The matcher would accept this shelter:' : 'The matcher would NOT choose this shelter:'}</li>
              {(pick.matcher_would_allow ? pick.reasons : pick.problems).map((t, i) => <li key={i} className={pick.matcher_would_allow ? 'text-ok' : 'text-bad'}>• {t}</li>)}
            </ul>
          )}
          <label className="block text-xs text-mute">Reviewer note (optional, max 200, visible to control only)
            <textarea value={note} onChange={(e) => setNote(e.target.value.slice(0, 200))} rows={2}
              className="mt-1 w-full rounded-lg border border-line bg-panel px-2 py-1 text-sm text-slate-100" />
          </label>
          {err && <p role="alert" className="text-sm text-bad">{err}</p>}
          {!confirm ? (
            <button disabled={!sid} onClick={() => setConfirm(true)} className="w-full rounded-lg bg-amber py-2 font-bold text-ink disabled:opacity-40">Assign to shelter</button>
          ) : (
            <div role="alertdialog" aria-label="Confirm assignment" className="rounded-lg border-2 border-amber bg-panel p-3">
              <p className="text-sm">Hold {opts.beds_needed} bed{opts.beds_needed === 1 ? '' : 's'} at <b>{pick?.name.replace('SYNTHETIC ', '')}</b> for this case?
                {pick && !pick.matcher_would_allow && <span className="text-bad"> This overrides the automatic rules.</span>} The shelter must still accept.</p>
              <div className="mt-2 grid grid-cols-2 gap-2">
                <button onClick={() => setConfirm(false)} className="rounded-lg border border-line py-2">Cancel</button>
                <button disabled={busy} onClick={go} className="rounded-lg bg-amber py-2 font-bold text-ink disabled:opacity-50">{busy ? 'Assigning…' : 'Yes, assign'}</button>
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
  return (
    <aside className="rise rounded-2xl border border-line bg-panel p-4" aria-label="Case detail">
      <div className="flex items-start justify-between">
        <div>
          <div className="text-xs uppercase tracking-widest text-mute">Case {ref(id)}</div>
          <h2 className="text-xl font-bold">{d ? d.case.status.replace('_', ' ') : 'Loading…'}</h2>
        </div>
        <button onClick={onClose} className="rounded-lg border border-line px-3 py-1 text-sm" aria-label="Close detail">Close</button>
      </div>
      {notice && <p role="status" className="mt-3 rounded-lg border border-ok/40 bg-ok/10 p-3 text-sm text-ok">{notice}</p>}
      {gone && <p role="status" className="mt-3 rounded-lg bg-panel-2 p-3 text-sm text-mute">This case no longer exists (the demo night was reset). Close this panel.</p>}
      {err && !gone && <p role="alert" className="mt-2 text-sm text-bad">{err}</p>}
      {gone ? null : !d ? <div className="mt-4 h-32 animate-pulse rounded-xl bg-panel-2" /> : (
        <div className="mt-4 space-y-5 text-sm">
          <div className="grid grid-cols-2 gap-2 text-xs">
            <div className="rounded-lg bg-panel-2 p-2"><div className="text-mute">Group</div>{people(d.case.input as { men: number; women: number; children: number })}</div>
            <div className="rounded-lg bg-panel-2 p-2"><div className="text-mute">Re-routes</div>{Math.min(d.case.reroutes, 3)} of 3{d.case.reroutes > 3 || d.plan?.review_reasons?.some((r) => r.code === 'REROUTE_CAP_EXCEEDED') ? ' · cap reached' : ''} · tried {d.case.tried_shelters.length ? d.case.tried_shelters.join(', ') : 'none'}</div>
            {d.hold && <div className="col-span-2 rounded-lg bg-panel-2 p-2"><div className="text-mute">Active hold</div>{name(d.hold.shelter_id)} · {d.hold.beds} beds · {d.hold.state}</div>}
          </div>
          {d.case.status === 'NEEDS_REVIEW' && <AssignPanel pin={pin} id={id} onDone={() => { setNotice('Assigned. A hold was created and the shelter was asked to confirm.'); setTick((n) => n + 1) }} />}
          {d.extraction && !d.extraction.ok && <p className="rounded-lg border border-bad/40 bg-bad/10 p-2 text-xs text-bad">AI extraction failed ({d.extraction.failure}); the fail-safe sent this case to human review.</p>}

          <section>
            <h3 className="mb-2 font-semibold">Audit timeline</h3>
            <ol className="space-y-2 border-l border-line pl-4">
              {d.events.map((e, i) => (
                <li key={i} className="relative">
                  <span className="absolute -left-[21px] top-1.5 h-2.5 w-2.5 rounded-full bg-amber ring-4 ring-panel" />
                  <div>{eventTitle(e, name)}</div>
                  <div className="text-xs text-mute">
                    {clock(e.at)} · by <b className="text-slate-300">{firedBy(e)}</b>
                    {e.hold_version != null && <> · hold v{e.hold_version}</>}
                    {e.reason && <> · reason {e.reason}</>}
                    {e.reviewer_note && <> · note: “{e.reviewer_note}”</>}
                  </div>
                </li>
              ))}
            </ol>
          </section>

          <section>
            <h3 className="mb-1 font-semibold">{d.plan?.review_reasons?.length ? (d.case.status === 'NEEDS_REVIEW' ? 'Why a human must decide (rules, no AI)' : 'Why this was escalated (rules, no AI)') : 'Why this shelter (matcher, no AI)'}</h3>
            {d.plan?.review_reasons?.length ? (
              <ul className="mb-2 list-disc space-y-1 pl-5 text-bad">{d.plan.review_reasons.map((r) => <li key={r.code}>{r.text}</li>)}</ul>
            ) : null}
            {d.plan?.explanation && <p className="mb-2 text-xs text-mute">{d.plan.explanation}</p>}
            <p className="mb-2 text-[11px] text-mute">Distances are approx straight-line. Last matcher run shown; ranked by freshness, distance, beds.</p>
            {d.plan?.considered?.length ? (
              <ul className="space-y-1.5">
                {[...d.plan.considered].sort((a, b) => Number(b.eligible) - Number(a.eligible) || (a.rank ?? 99) - (b.rank ?? 99)).map((c) => (
                  <li key={c.shelter_id} className={`rounded-lg border p-2 text-xs ${c.eligible ? 'border-ok/40 bg-ok/5' : 'border-line bg-panel-2 text-mute'}`}>
                    <span className={c.eligible ? 'font-semibold text-ok' : 'font-semibold'}>{c.eligible ? `#${c.rank} eligible` : 'rejected'}</span> · {c.explanation}
                  </li>
                ))}
              </ul>
            ) : <p className="text-xs text-mute">No shelter evaluation stored for this case.</p>}
          </section>
        </div>
      )}
    </aside>
  )
}

// ------------------------------------------------------------------ shelter table
function ShelterTable({ shelters }: { shelters: Shelter[] }) {
  return (
    <section className="rounded-2xl border border-line bg-panel p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">Shelter capacity</h2>
        <span className="rounded-full border border-amber-dim bg-amber/10 px-2 py-0.5 text-[11px] text-amber">occupancy SIMULATED · shelters synthetic</span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] text-left text-sm">
          <thead className="text-xs text-mute"><tr>
            <th className="py-2">Shelter</th><th>Type</th><th className="text-right">Available</th><th className="text-right">Held</th>
            <th className="text-right">Occupied</th><th className="text-right">Out of service</th><th className="text-right">Capacity</th><th>Check</th><th>Updated</th>
          </tr></thead>
          <tbody>
            {shelters.map((s) => {
              const ok = s.available >= 0 && s.held >= 0 && s.occupied >= 0 && s.out_of_service >= 0 &&
                s.available + s.held + s.occupied + s.out_of_service === s.capacity
              const stale = s.updated_minutes_ago > STALE_MIN
              return (
                <tr key={s.shelter_id} className="border-t border-line/60">
                  <td className="py-2 pr-2">{s.name.replace('SYNTHETIC ', '')}</td><td className="text-xs text-mute">{s.category}</td>
                  <td className="text-right font-semibold tabular-nums text-ok">{s.available}</td>
                  <td className="text-right tabular-nums text-amber">{s.held}</td>
                  <td className="text-right tabular-nums">{s.occupied}</td>
                  <td className="text-right tabular-nums text-mute">{s.out_of_service}</td>
                  <td className="text-right tabular-nums">{s.capacity}</td>
                  <td className={ok ? 'pl-3 text-ok' : 'pl-3 text-bad'}>{ok ? 'balanced' : 'MISMATCH'}</td>
                  <td className={`text-xs ${stale ? 'text-bad' : 'text-mute'}`}>{s.updated_minutes_ago} min{stale ? ' · stale' : ''}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-[11px] text-mute">Check = available + held + occupied + out of service equals capacity (counter check on the displayed numbers).</p>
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

  const names = useMemo(() => Object.fromEntries(shelters.map((s) => [s.shelter_id, s.name.replace('SYNTHETIC ', '')])), [shelters])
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
  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">Control room</h1>
          <p className="text-xs text-mute">{total} cases · updates every 5 s{err ? ` · connection problem: ${err}` : ''}</p>
        </div>
        <nav className="flex gap-1 rounded-full border border-line bg-panel p-1 text-sm" aria-label="Control room sections">
          {tabs.map(([k, t]) => (
            <button key={k} onClick={() => setTab(k)} aria-current={tab === k} className={`rounded-full px-4 py-1.5 ${tab === k ? 'bg-amber font-semibold text-ink' : 'text-mute hover:text-white'}`}>{t}</button>
          ))}
        </nav>
        <div className="flex gap-2">
          <button onClick={() => setConfirm(true)} className="rounded-lg border border-bad/60 px-3 py-1.5 text-sm text-bad hover:bg-bad/10">Reset demo night</button>
          <button onClick={onOut} className="rounded-lg border border-line px-3 py-1.5 text-sm">Sign out</button>
        </div>
      </header>

      {resetMsg && <p role="status" className="rounded-lg border border-line bg-panel px-3 py-2 text-sm">{resetMsg}</p>}
      {confirm && (
        <div role="alertdialog" aria-label="Confirm reset" className="rounded-xl border-2 border-bad bg-panel p-4">
          <p className="font-semibold">Reset the demo night?</p>
          <p className="mt-1 text-sm text-mute">This deletes ALL cases, holds and audit events in the demo table and puts every shelter back to its seed counters. It cannot be undone.</p>
          <div className="mt-3 flex gap-2">
            <button onClick={() => setConfirm(false)} className="rounded-lg border border-line px-4 py-2">Cancel</button>
            <button disabled={busy} onClick={doReset} className="rounded-lg bg-bad px-4 py-2 font-bold text-ink disabled:opacity-50">{busy ? 'Resetting…' : 'Yes, reset everything'}</button>
          </div>
        </div>
      )}

      <div className={`grid gap-4 ${sel && tab !== 'evidence' ? 'xl:grid-cols-[1fr_420px]' : ''}`}>
        <div className="min-w-0">
          {tab === 'board' && (cases === null ? (
            <div className="grid gap-3 md:grid-cols-3 xl:grid-cols-6" aria-busy="true">{COLUMNS.map((c) => <div key={c.key} className="h-48 animate-pulse rounded-2xl bg-panel" />)}</div>
          ) : (
            <div className="grid gap-3 md:grid-cols-3 xl:grid-cols-6">
              {COLUMNS.map((col) => {
                const list = cases.filter((c) => colOf(c.status) === col.key)
                return (
                  <section key={col.key} className="rounded-2xl border border-line bg-panel p-2" aria-label={col.title}>
                    <h2 className={`flex items-center justify-between px-2 py-1 text-sm font-semibold ${col.tone}`}>{col.title}<span className="rounded-full bg-line px-2 text-xs text-slate-200">{list.length}</span></h2>
                    <div className="space-y-2">
                      {list.length === 0 ? <p className="px-2 py-4 text-center text-xs text-mute">none</p>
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
        {sel && tab !== 'evidence' && <Detail key={sel} pin={pin} id={sel} names={names} onClose={() => setSel(null)} />}
      </div>
    </div>
  )
}

export default function ControlApp() {
  const [pin, setPin] = useState<string | null>(() => sessionStorage.getItem(SESSION_KEY))
  if (!pin) return <Login onIn={(p) => { sessionStorage.setItem(SESSION_KEY, p); setPin(p) }} />
  return <Dashboard pin={pin} onOut={() => { sessionStorage.removeItem(SESSION_KEY); setPin(null) }} />
}
