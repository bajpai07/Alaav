import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiError, DECLINE_REASONS, acceptHold, declineHold, getInbox, getShelters,
  type Inbox, type InboxHold, type Shelter,
} from './api'
import { mmss } from './fmt'
import { AuthShell, Badge, Icon, Notice, Skeleton, SyntheticTag } from './ui'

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
    <AuthShell eyebrow="Shelter console" headline="Answer bed requests in seconds."
      points={['Requests for your shelter appear here within 5 seconds.', 'Accept to confirm the beds, or decline to release them.', 'A declined or unanswered request is re-routed automatically.']}>
    <form onSubmit={go} className="card w-full space-y-5 p-6 lg:border-0 lg:bg-transparent lg:p-0 lg:shadow-none">
      <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-amber/15 text-amber"><Icon name="home" className="h-6 w-6" /></div>
      <header>
        <h1 className="text-2xl font-extrabold">Shelter sign-in</h1>
        <p className="mt-1 text-base text-mute">Choose your shelter and enter its PIN to see incoming bed requests.</p>
      </header>
      {loadErr ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl border border-bad/45 bg-bad/10 p-3 text-sm text-bad">
          <span>Could not load shelters: {loadErr}</span>
          <button type="button" onClick={load} className="btn btn-secondary text-sm">Retry</button>
        </div>
      ) : !list ? (
        <Skeleton className="h-12" />
      ) : (
        <label className="block">
          <span className="text-sm font-semibold">Shelter</span>
          <select value={sid} onChange={(e) => setSid(e.target.value)} className="field mt-1">
            <option value="">Select a shelter…</option>
            {list.map((s) => <option key={s.shelter_id} value={s.shelter_id}>{s.name}</option>)}
          </select>
        </label>
      )}
      <label className="block">
        <span className="text-sm font-semibold">PIN</span>
        <input value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 8))}
          inputMode="numeric" autoComplete="off" type="password" placeholder="4-digit demo PIN"
          className="field mt-1 tracking-widest" />
      </label>
      <Notice tone="amber" icon="alert">
        <b>DEMO ONLY, NOT PRODUCTION AUTH.</b> These PINs are published seed data (see the repo). The PIN is checked on the server.
      </Notice>
      {err && <Notice tone="bad" icon="alert" role="alert">{err}</Notice>}
      {locked && <p className="text-sm text-amber">Try again in <span className="num">{Math.ceil((lockUntil - now) / 1000)}</span> s.</p>}
      <button disabled={!sid || !pin || busy || locked} className="btn btn-primary btn-lg w-full">
        {busy ? 'Checking…' : locked ? 'Locked' : 'Sign in'}
      </button>
    </form>
    </AuthShell>
  )
}

// ------------------------------------------------------------------ capacity
function Capacity({ s }: { s: Inbox['shelter'] }) {
  const cells: [string, number, string, string][] = [
    ['Available', s.available, 'text-ok', 'bg-ok'], ['Held', s.held, 'text-amber', 'bg-amber'],
    ['Occupied', s.occupied, 'text-slate-100', 'bg-slate-400'], ['Out of service', s.out_of_service, 'text-mute', 'bg-line'],
  ]
  const pct = (n: number) => `${(n / s.capacity) * 100}%`
  return (
    <section className="card p-4 lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,560px)] lg:items-center lg:gap-x-10 lg:p-6" aria-label="Capacity">
      <div>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-lg font-bold">Capacity: <span className="num">{s.capacity}</span> beds</h2>
        <Badge tone="amber" icon="info">occupancy simulated</Badge>
      </div>
      <div className="mt-3 flex h-3 overflow-hidden rounded-full bg-panel-2" role="img"
        aria-label={`${s.available} available, ${s.held} held, ${s.occupied} occupied, ${s.out_of_service} out of service`}>
        <span style={{ width: pct(s.occupied) }} className="bg-slate-400" />
        <span style={{ width: pct(s.held) }} className="bg-amber" />
        <span style={{ width: pct(s.out_of_service) }} className="bg-line" />
        <span style={{ width: pct(s.available) }} className="bg-ok" />
      </div>
      <p className={`mt-3 flex items-start gap-2 text-sm ${s.invariant_ok ? 'text-ok' : 'text-bad'}`}>
        <Icon name={s.invariant_ok ? 'check' : 'alert'} className="mt-0.5 h-4 w-4" />
        {s.invariant_ok
          ? 'Counts balance: available + held + occupied + out of service = capacity.'
          : 'WARNING: counts do not add up to capacity. Tell the control room.'}
      </p>
      </div>
      <dl className="mt-3 grid grid-cols-4 gap-2 text-center lg:mt-0 lg:gap-3">
        {cells.map(([k, v, c, dot]) => (
          <div key={k} className="card-soft px-1 py-2.5 lg:py-4">
            <dd className={`num text-2xl font-bold leading-none lg:text-4xl ${c}`}>{v}</dd>
            <dt className="mt-1.5 flex items-center justify-center gap-1 text-xs leading-tight text-mute"><span className={`h-2 w-2 shrink-0 rounded-full ${dot}`} aria-hidden="true" />{k}</dt>
          </div>
        ))}
      </dl>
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
  const tone = confirmed ? 'border-ok/70' : expired ? 'border-line opacity-80' : 'border-amber/70'
  const urgent = !confirmed && !expired && left <= 30
  return (
    <article className={`rise card border-2 p-4 ${tone}`}>
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="eyebrow">Case {h.case_ref}</div>
          <div className="mt-1 text-xl font-extrabold leading-tight sm:text-2xl"><span className="num">{h.beds}</span> bed{h.beds === 1 ? '' : 's'} requested</div>
        </div>
        {confirmed ? <Badge tone="ok" icon="check">Confirmed</Badge> : expired ? <Badge tone="grey" icon="clock">Expired</Badge> : <Badge tone="amber" icon="hourglass">Waiting for you</Badge>}
      </div>
      <p className="mt-2 flex items-center gap-2 text-lg"><Icon name="person" className="h-[18px] w-[18px] text-mute" />{group(h)}</p>
      <ul className="mt-2 space-y-1 text-sm text-mute">
        {h.distance_km !== null && <li>Approx. straight-line distance: {h.distance_km.toFixed(1)} km</li>}
        {h.relationship === 'family' && <li>Reported as one family</li>}
        {h.medical && <li className="flex items-center gap-1.5 font-semibold text-bad"><Icon name="medical" className="h-3.5 w-3.5" />Medical concern reported</li>}
      </ul>
      {!confirmed && (
        <div className={`mt-4 flex items-center gap-3 rounded-xl border px-3.5 py-3 ${expired ? 'border-line bg-panel-2' : urgent ? 'border-bad/50 bg-bad/10' : 'border-amber/40 bg-amber/10'}`} aria-live="off">
          {!expired && <span className={`num text-3xl font-extrabold leading-none ${urgent ? 'text-bad' : 'text-amber'}`} aria-hidden="true">{mmss(left)}</span>}
          <p className={`text-sm font-semibold leading-snug ${expired ? 'text-mute' : urgent ? 'text-bad' : 'text-amber'}`}>
            {expired ? 'This hold has expired. The beds are being released automatically.' : `Please answer: ${remaining(left)}`}
          </p>
        </div>
      )}
      {confirmed && <p className="mt-4 flex items-start gap-2 text-base text-ok"><Icon name="check" className="mt-1 h-4 w-4" />You confirmed these beds. Keep them free for arrival.</p>}

      {!confirmed && !expired && mode === 'idle' && (
        <div className="mt-4 grid grid-cols-2 gap-3">
          <button disabled={busy} onClick={() => setMode('decline')} className="btn btn-secondary btn-lg">Decline</button>
          <button disabled={busy} onClick={() => setMode('accept')} className="btn btn-ok btn-lg">Accept</button>
        </div>
      )}
      {mode === 'accept' && h.state === 'HELD' && !expired && (
        <div className="card-soft mt-4 space-y-3 p-3.5">
          <p className="text-base">Confirm {h.beds} bed{h.beds === 1 ? '' : 's'} for {group(h)}?</p>
          <div className="grid grid-cols-2 gap-3">
            <button onClick={() => setMode('idle')} className="btn btn-secondary">Back</button>
            <button disabled={busy} onClick={() => onAccept(h.hold_id)} className="btn btn-ok">
              {busy ? 'Confirming…' : 'Yes, confirm'}
            </button>
          </div>
        </div>
      )}
      {mode === 'decline' && h.state === 'HELD' && !expired && (
        <div className="card-soft mt-4 space-y-3 p-3.5">
          <label className="block text-sm font-semibold">
            Reason (optional)
            <select value={reason} onChange={(e) => setReason(e.target.value)} className="field mt-1 font-normal">
              <option value="">No reason given</option>
              {DECLINE_REASONS.map((r) => <option key={r.v} value={r.v}>{r.t}</option>)}
            </select>
          </label>
          <p className="text-sm text-mute">Declining releases the beds and the system looks for another shelter.</p>
          <div className="grid grid-cols-2 gap-3">
            <button onClick={() => setMode('idle')} className="btn btn-secondary">Back</button>
            <button disabled={busy} onClick={() => onDecline(h.hold_id, reason)} className="btn btn-danger">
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
        <Notice tone="bad" icon="alert" role="alert">{fatal}</Notice>
        <button onClick={onOut} className="btn btn-secondary">Back to sign-in</button>
      </div>
    )
  }
  if (!data) {
    return (
      <div className="space-y-3" aria-busy="true">
        <p className="sr-only">Loading your shelter…</p>
        <Skeleton className="h-44" />
        <Skeleton className="h-56" />
        {err && <Notice tone="bad" icon="alert" role="alert">{err}</Notice>}
      </div>
    )
  }
  const serverNow = now + skew
  return (
    <div className="rise space-y-5 lg:space-y-6">
      <header className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-extrabold leading-tight">{data.shelter.name}</h1>
          <p className="mt-1 text-sm text-mute">{data.shelter.category} shelter <SyntheticTag /></p>
        </div>
        <button onClick={onOut} className="btn btn-secondary shrink-0 text-sm">Sign out</button>
      </header>
      <Capacity s={data.shelter} />
      {msg && <Notice tone={msg.ok ? 'ok' : 'bad'} icon={msg.ok ? 'check' : 'alert'} role="status">{msg.t}</Notice>}
      <section aria-label="Incoming requests" className="space-y-3">
        <h2 className="text-lg font-bold">Incoming requests</h2>
        {data.holds.length === 0 ? (
          <div className="flex flex-col items-center gap-2 rounded-2xl border border-dashed border-line p-8 text-center text-base text-mute">
            <Icon name="check" className="h-6 w-6 text-ok" />
            No requests right now. New ones appear here within 5 seconds.
          </div>
        ) : (
          <div className="grid items-start gap-4 md:grid-cols-2 2xl:grid-cols-3">
          {data.holds.map((h) => (
            <HoldCard key={h.hold_id} h={h} left={h.expires_at - serverNow} busy={busyId === h.hold_id}
              onAccept={(id) => act(id, () => acceptHold(sid, pin, id), 'Confirmed. The volunteer can see it now.')}
              onDecline={(id, reason) => act(id, () => declineHold(sid, pin, id, reason), 'Declined. The beds were released and another shelter is being tried.')} />
          ))}
          </div>
        )}
      </section>
      {err && <p className="text-sm text-mute">Connection problem, retrying… ({err})</p>}
      <p className="text-sm text-mute">Updates every 5 seconds.</p>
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
