import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiError, DECLINE_REASONS, acceptHold, declineHold, getInbox, getShelters,
  type Inbox, type InboxHold, type Shelter,
} from './api'

const SESSION_KEY = 'alaav-shelter-session' // demo PIN kept in sessionStorage only; NOT production auth

function plural(n: number, one: string, many: string) {
  return `${n} ${n === 1 ? one : many}`
}
function group(h: InboxHold) {
  const parts = []
  if (h.men) parts.push(plural(h.men, 'man', 'men'))
  if (h.women) parts.push(plural(h.women, 'woman', 'women'))
  if (h.children) parts.push(plural(h.children, 'child', 'children'))
  return parts.join(', ') || 'no people listed'
}
function remaining(s: number) {
  if (s <= 0) return 'time is up'
  const m = Math.floor(s / 60)
  return m > 0 ? `${m} min ${Math.floor(s % 60)} s left` : `${Math.floor(s)} s left`
}

// ------------------------------------------------------------------ login
function Login({ onIn }: { onIn: (sid: string, pin: string) => void }) {
  const [list, setList] = useState<Shelter[] | null>(null)
  const [loadErr, setLoadErr] = useState('')
  const [sid, setSid] = useState('')
  const [pin, setPin] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [lockUntil, setLockUntil] = useState(0)
  const [now, setNow] = useState(Date.now())

  const load = useCallback(() => {
    setLoadErr('')
    getShelters().then((r) => setList(r.shelters)).catch((e) => setLoadErr((e as ApiError).message))
  }, [])
  useEffect(load, [load])
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 500)
    return () => window.clearInterval(t)
  }, [])

  const locked = lockUntil > now
  async function go(e: React.FormEvent) {
    e.preventDefault()
    if (!sid || !pin || locked) return
    setBusy(true)
    setErr('')
    try {
      await getInbox(sid, pin) // server-side PIN check
      onIn(sid, pin)
    } catch (x) {
      const ae = x as ApiError
      if (ae.status === 429) {
        setLockUntil(Date.now() + 60_000)
        setErr('Too many wrong PINs. This shelter is locked for about a minute.')
      } else if (ae.status === 401) setErr('Wrong PIN for this shelter. 5 wrong tries in a minute lock it.')
      else setErr(ae.message)
      setPin('')
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={go} className="rise space-y-5">
      <header>
        <h1 className="text-2xl font-bold">Shelter sign-in</h1>
        <p className="mt-1 text-sm text-mute">Choose your shelter and enter its PIN to see incoming bed requests.</p>
      </header>
      {loadErr ? (
        <div role="alert" className="rounded-lg border border-bad/50 bg-bad/10 p-3 text-sm text-bad">
          Could not load shelters: {loadErr}{' '}
          <button type="button" onClick={load} className="underline">Retry</button>
        </div>
      ) : !list ? (
        <div className="h-12 animate-pulse rounded-xl bg-panel" aria-label="Loading shelters" />
      ) : (
        <label className="block">
          <span className="text-sm text-mute">Shelter</span>
          <select value={sid} onChange={(e) => setSid(e.target.value)}
            className="mt-1 w-full rounded-xl border border-line bg-panel px-3 py-3">
            <option value="">Select a shelter…</option>
            {list.map((s) => <option key={s.shelter_id} value={s.shelter_id}>{s.name}</option>)}
          </select>
        </label>
      )}
      <label className="block">
        <span className="text-sm text-mute">PIN</span>
        <input value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 8))}
          inputMode="numeric" autoComplete="off" type="password" placeholder="4-digit demo PIN"
          className="mt-1 w-full rounded-xl border border-line bg-panel px-3 py-3 tracking-widest" />
      </label>
      <p className="rounded-lg border border-amber-dim bg-amber/10 px-3 py-2 text-xs text-amber">
        DEMO ONLY, NOT PRODUCTION AUTH. These PINs are published seed data (see the repo). The PIN is checked on the server.
      </p>
      {err && <p role="alert" className="rounded-lg border border-bad/50 bg-bad/10 px-3 py-2 text-sm text-bad">{err}</p>}
      {locked && <p className="text-sm text-amber">Try again in {Math.ceil((lockUntil - now) / 1000)} s.</p>}
      <button disabled={!sid || !pin || busy || locked}
        className="w-full rounded-2xl bg-amber px-4 py-4 text-lg font-bold text-ink disabled:opacity-50 active:scale-[.98]">
        {busy ? 'Checking…' : locked ? 'Locked' : 'Sign in'}
      </button>
    </form>
  )
}

// ------------------------------------------------------------------ capacity
function Capacity({ s }: { s: Inbox['shelter'] }) {
  const cells: [string, number, string][] = [
    ['Available', s.available, 'text-ok'], ['Held', s.held, 'text-amber'],
    ['Occupied', s.occupied, 'text-slate-100'], ['Out of service', s.out_of_service, 'text-mute'],
  ]
  const pct = (n: number) => `${(n / s.capacity) * 100}%`
  return (
    <section className="rounded-2xl border border-line bg-panel p-4" aria-label="Capacity">
      <div className="flex items-baseline justify-between">
        <h2 className="font-semibold">Capacity: {s.capacity} beds</h2>
        <span className="rounded-full border border-amber-dim bg-amber/10 px-2 py-0.5 text-[11px] text-amber">occupancy simulated</span>
      </div>
      <div className="mt-3 flex h-3 overflow-hidden rounded-full bg-panel-2" role="img"
        aria-label={`${s.available} available, ${s.held} held, ${s.occupied} occupied, ${s.out_of_service} out of service`}>
        <span style={{ width: pct(s.occupied) }} className="bg-slate-400" />
        <span style={{ width: pct(s.held) }} className="bg-amber" />
        <span style={{ width: pct(s.out_of_service) }} className="bg-line" />
        <span style={{ width: pct(s.available) }} className="bg-ok" />
      </div>
      <dl className="mt-3 grid grid-cols-4 gap-2 text-center">
        {cells.map(([k, v, c]) => (
          <div key={k} className="rounded-lg bg-panel-2 py-2">
            <dd className={`text-xl font-bold tabular-nums ${c}`}>{v}</dd>
            <dt className="text-[10px] leading-tight text-mute">{k}</dt>
          </div>
        ))}
      </dl>
      <p className={`mt-3 text-xs ${s.invariant_ok ? 'text-ok' : 'text-bad'}`}>
        {s.invariant_ok
          ? 'Counts balance: available + held + occupied + out of service = capacity.'
          : 'WARNING: counts do not add up to capacity. Tell the control room.'}
      </p>
    </section>
  )
}

// ------------------------------------------------------------------ one request card
function HoldCard({ h, left, onAccept, onDecline, busy }: {
  h: InboxHold; left: number; busy: boolean
  onAccept: (id: string) => void; onDecline: (id: string, reason: string) => void
}) {
  const [mode, setMode] = useState<'idle' | 'accept' | 'decline'>('idle')
  const [reason, setReason] = useState('')
  const expired = h.state === 'HELD' && (h.expired || left <= 0)
  const confirmed = h.state === 'CONFIRMED'
  const tone = confirmed ? 'border-ok' : expired ? 'border-line opacity-70' : 'border-amber'
  return (
    <article className={`rise rounded-2xl border-2 bg-panel p-4 ${tone}`}>
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="text-xs uppercase tracking-widest text-mute">Case {h.case_ref}</div>
          <div className="mt-1 text-lg font-bold">{h.beds} bed{h.beds === 1 ? '' : 's'} requested</div>
        </div>
        <span className={`rounded-full px-2 py-1 text-xs font-semibold ${confirmed ? 'bg-ok/15 text-ok' : expired ? 'bg-bad/15 text-bad' : 'bg-amber/15 text-amber'}`}>
          {confirmed ? 'Confirmed' : expired ? 'Expired' : 'Waiting for you'}
        </span>
      </div>
      <p className="mt-2 text-sm">{group(h)}</p>
      <ul className="mt-2 space-y-1 text-xs text-mute">
        {h.distance_km !== null && <li>Approx. straight-line distance: {h.distance_km.toFixed(1)} km</li>}
        {h.relationship === 'family' && <li>Reported as one family</li>}
        {h.medical && <li className="text-bad">Medical concern reported</li>}
      </ul>
      {!confirmed && (
        <p className={`mt-3 text-sm font-semibold ${expired ? 'text-bad' : 'text-amber'}`} aria-live="off">
          {expired ? 'This hold has expired. The beds are being released automatically.' : `Please answer: ${remaining(left)}`}
        </p>
      )}
      {confirmed && <p className="mt-3 text-sm text-ok">You confirmed these beds. Keep them free for arrival.</p>}

      {!confirmed && !expired && mode === 'idle' && (
        <div className="mt-4 grid grid-cols-2 gap-3">
          <button disabled={busy} onClick={() => setMode('decline')}
            className="rounded-xl border border-line bg-panel-2 py-3 font-semibold active:scale-95 disabled:opacity-50">Decline</button>
          <button disabled={busy} onClick={() => setMode('accept')}
            className="rounded-xl bg-ok py-3 font-bold text-ink active:scale-95 disabled:opacity-50">Accept</button>
        </div>
      )}
      {mode === 'accept' && h.state === 'HELD' && !expired && (
        <div className="mt-4 space-y-3 rounded-xl bg-panel-2 p-3">
          <p className="text-sm">Confirm {h.beds} bed{h.beds === 1 ? '' : 's'} for {group(h)}?</p>
          <div className="grid grid-cols-2 gap-3">
            <button onClick={() => setMode('idle')} className="rounded-lg border border-line py-2">Back</button>
            <button disabled={busy} onClick={() => onAccept(h.hold_id)} className="rounded-lg bg-ok py-2 font-bold text-ink disabled:opacity-50">
              {busy ? 'Confirming…' : 'Yes, confirm'}
            </button>
          </div>
        </div>
      )}
      {mode === 'decline' && h.state === 'HELD' && !expired && (
        <div className="mt-4 space-y-3 rounded-xl bg-panel-2 p-3">
          <label className="block text-sm">
            Reason (optional)
            <select value={reason} onChange={(e) => setReason(e.target.value)}
              className="mt-1 w-full rounded-lg border border-line bg-panel px-2 py-2">
              <option value="">No reason given</option>
              {DECLINE_REASONS.map((r) => <option key={r.v} value={r.v}>{r.t}</option>)}
            </select>
          </label>
          <p className="text-xs text-mute">Declining releases the beds and the system looks for another shelter.</p>
          <div className="grid grid-cols-2 gap-3">
            <button onClick={() => setMode('idle')} className="rounded-lg border border-line py-2">Back</button>
            <button disabled={busy} onClick={() => onDecline(h.hold_id, reason)} className="rounded-lg bg-bad py-2 font-bold text-ink disabled:opacity-50">
              {busy ? 'Declining…' : 'Decline'}
            </button>
          </div>
        </div>
      )}
    </article>
  )
}

// ------------------------------------------------------------------ inbox
function InboxView({ sid, pin, onOut }: { sid: string; pin: string; onOut: () => void }) {
  const [data, setData] = useState<Inbox | null>(null)
  const [err, setErr] = useState('')
  const [fatal, setFatal] = useState('')
  const [skew, setSkew] = useState(0)
  const [now, setNow] = useState(() => Date.now() / 1000)
  const [busyId, setBusyId] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null)
  const alive = useRef(true)

  const refresh = useCallback(async () => {
    try {
      const r = await getInbox(sid, pin)
      if (!alive.current) return
      setData(r); setErr(''); setSkew(r.server_time - Date.now() / 1000)
    } catch (e) {
      if (!alive.current) return
      const ae = e as ApiError
      if (ae.status === 401 || ae.status === 429) setFatal(ae.status === 429 ? 'This shelter is locked for a minute after wrong PINs.' : 'Your session is no longer valid.')
      else setErr(ae.message)
    }
  }, [sid, pin])

  useEffect(() => {
    alive.current = true
    refresh()
    const t = window.setInterval(refresh, 5000)
    return () => { alive.current = false; window.clearInterval(t) }
  }, [refresh])
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => window.clearInterval(t)
  }, [])

  async function act(id: string, fn: () => Promise<{ result: string }>, done: string) {
    setBusyId(id); setMsg(null)
    try {
      const r = await fn()
      setMsg({ ok: true, t: r.result === 'noop' ? 'Already done earlier. Nothing changed.' : done })
      await refresh()
    } catch (e) {
      const ae = e as ApiError
      setMsg({ ok: false, t: ae.code === 'HOLD_EXPIRED' ? 'Too late: the hold expired and the beds were released.' : ae.message })
      await refresh()
    } finally {
      setBusyId('')
    }
  }

  if (fatal) {
    return (
      <div className="space-y-3">
        <p role="alert" className="rounded-lg border border-bad/50 bg-bad/10 p-3 text-sm text-bad">{fatal}</p>
        <button onClick={onOut} className="rounded-lg border border-line px-3 py-2">Back to sign-in</button>
      </div>
    )
  }
  if (!data) {
    return (
      <div className="space-y-3" aria-busy="true">
        <div className="h-40 animate-pulse rounded-2xl bg-panel" />
        <div className="h-32 animate-pulse rounded-2xl bg-panel" />
        {err && <p role="alert" className="text-sm text-bad">{err}</p>}
      </div>
    )
  }
  const serverNow = now + skew
  return (
    <div className="rise space-y-5">
      <header className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold leading-tight">{data.shelter.name}</h1>
          <p className="text-xs text-mute">{data.shelter.category} shelter · synthetic</p>
        </div>
        <button onClick={onOut} className="shrink-0 rounded-lg border border-line px-3 py-2 text-sm">Sign out</button>
      </header>
      <Capacity s={data.shelter} />
      {msg && <p role="status" className={`rounded-lg border px-3 py-2 text-sm ${msg.ok ? 'border-ok/50 bg-ok/10 text-ok' : 'border-bad/50 bg-bad/10 text-bad'}`}>{msg.t}</p>}
      <section aria-label="Incoming requests" className="space-y-3">
        <h2 className="font-semibold">Incoming requests</h2>
        {data.holds.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-line p-6 text-center text-sm text-mute">
            No requests right now. New ones appear here within 5 seconds.
          </div>
        ) : (
          data.holds.map((h) => (
            <HoldCard key={h.hold_id} h={h} left={h.expires_at - serverNow} busy={busyId === h.hold_id}
              onAccept={(id) => act(id, () => acceptHold(sid, pin, id), 'Confirmed. The volunteer can see it now.')}
              onDecline={(id, reason) => act(id, () => declineHold(sid, pin, id, reason), 'Declined. The beds were released and another shelter is being tried.')} />
          ))
        )}
      </section>
      {err && <p className="text-xs text-mute">Connection problem, retrying… ({err})</p>}
      <p className="text-xs text-mute">Updates every 5 seconds.</p>
    </div>
  )
}

export default function ShelterApp() {
  const [sess, setSess] = useState<{ sid: string; pin: string } | null>(() => {
    try { return JSON.parse(sessionStorage.getItem(SESSION_KEY) || 'null') } catch { return null }
  })
  const out = () => { sessionStorage.removeItem(SESSION_KEY); setSess(null) }
  if (!sess) return <Login onIn={(sid, pin) => { const s = { sid, pin }; sessionStorage.setItem(SESSION_KEY, JSON.stringify(s)); setSess(s) }} />
  return <InboxView sid={sess.sid} pin={sess.pin} onOut={out} />
}
