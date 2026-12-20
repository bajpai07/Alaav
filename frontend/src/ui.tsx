// Small shared UI pieces: icons (inline SVG, no icon library), status badges, countdown ring.
import type { ReactNode } from 'react'
import { mmss } from './fmt'

const PATHS: Record<string, ReactNode> = {
  check: <path d="M5 13l4 4L19 7" />,
  x: <path d="M6 6l12 12M18 6L6 18" />,
  clock: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>,
  hourglass: <path d="M6 3h12M6 21h12M7 3c0 5 5 6 5 9s-5 4-5 9M17 3c0 5-5 6-5 9s5 4 5 9" />,
  person: <><circle cx="12" cy="8" r="4" /><path d="M4 21c0-4 4-6 8-6s8 2 8 6" /></>,
  alert: <path d="M12 3l10 18H2L12 3zM12 10v5M12 18h.01" />,
  pin: <><path d="M12 21s-7-6.5-7-12a7 7 0 0114 0c0 5.5-7 12-7 12z" /><circle cx="12" cy="9" r="2.5" /></>,
  reroute: <path d="M3 12a9 9 0 0115-6.7L21 8M21 3v5h-5M21 12a9 9 0 01-15 6.7L3 16M3 21v-5h5" />,
  plus: <path d="M12 5v14M5 12h14" />,
  minus: <path d="M5 12h14" />,
  gps: <><circle cx="12" cy="12" r="3" /><circle cx="12" cy="12" r="8" /><path d="M12 1v3M12 20v3M1 12h3M20 12h3" /></>,
  medical: <path d="M10 3h4v7h7v4h-7v7h-4v-7H3v-4h7z" />,
  info: <><circle cx="12" cy="12" r="9" /><path d="M12 11v6M12 7.5h.01" /></>,
  lock: <><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V8a4 4 0 018 0v3" /></>,
  home: <path d="M3 11l9-8 9 8M5 10v10h14V10" />,
}

export function Icon({ name, className = 'h-4 w-4' }: { name: keyof typeof PATHS | string; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={`${className} shrink-0`} fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {PATHS[name]}
    </svg>
  )
}

export type Tone = 'amber' | 'ok' | 'bad' | 'grey'
export function Badge({ tone, icon, children, className = '' }: { tone: Tone; icon?: string; children: ReactNode; className?: string }) {
  return (
    <span className={`badge badge-${tone} ${className}`}>
      {icon && <Icon name={icon} className="h-3.5 w-3.5" />}
      {children}
    </span>
  )
}

/** Case / hold state -> one badge: colour + icon + words. */
export function StateBadge({ state, expired }: { state: string; expired?: boolean }) {
  const s = expired ? 'EXPIRED' : state
  switch (s) {
    case 'NEW': return <Badge tone="grey" icon="clock">New</Badge>
    case 'MATCHED': return <Badge tone="amber" icon="clock">Matched</Badge>
    case 'HELD': return <Badge tone="amber" icon="hourglass">Held, waiting</Badge>
    case 'CONFIRMED': return <Badge tone="ok" icon="check">Confirmed</Badge>
    case 'ARRIVED': case 'RESOLVED': return <Badge tone="ok" icon="check">Arrived</Badge>
    case 'EXPIRED': return <Badge tone="grey" icon="clock">Expired</Badge>
    case 'DECLINED': return <Badge tone="bad" icon="x">Declined</Badge>
    case 'NEEDS_REVIEW': return <Badge tone="bad" icon="person">Needs review</Badge>
    case 'IN_PROGRESS': return <Badge tone="amber" icon="hourglass">In progress</Badge>
    case 'FAILED': case 'CANCELLED': case 'RELEASED': return <Badge tone="grey" icon="x">{s === 'RELEASED' ? 'Released' : s === 'FAILED' ? 'Failed' : 'Cancelled'}</Badge>
    default: return <Badge tone="grey">{s}</Badge>
  }
}

/** Circular countdown. left/total in seconds. Text is the visual centre; the ring is decoration (aria-hidden). */
export function CountdownRing({ left, total, tone = 'amber' }: { left: number; total: number; tone?: 'amber' | 'ok' }) {
  const r = 52
  const c = 2 * Math.PI * r
  const frac = total > 0 ? Math.min(1, Math.max(0, left / total)) : 0
  const stroke = tone === 'ok' ? 'var(--color-ok)' : left < 30 ? 'var(--color-bad)' : 'var(--color-amber)'
  return (
    <div className="relative h-36 w-36 shrink-0 xl:h-48 xl:w-48">
      <svg viewBox="0 0 120 120" className="h-full w-full" aria-hidden="true">
        <circle cx="60" cy="60" r={r} fill="none" stroke="var(--color-line)" strokeWidth="9" />
        <circle cx="60" cy="60" r={r} fill="none" stroke={stroke} strokeWidth="9" strokeLinecap="round"
          strokeDasharray={c} strokeDashoffset={c * (1 - frac)} transform="rotate(-90 60 60)" className="ring-progress"
          style={{ transition: 'stroke-dashoffset 1s linear, stroke .3s' }} />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="num text-3xl font-bold leading-none xl:text-5xl">{mmss(left)}</span>
        <span className="mt-1 text-xs text-mute xl:text-sm">to answer</span>
      </div>
    </div>
  )
}

export function Skeleton({ className = '' }: { className?: string }) {
  return <div className={`skeleton ${className}`} />
}

export function Notice({ tone, icon, children, role }: { tone: 'amber' | 'bad' | 'ok' | 'grey'; icon?: string; children: ReactNode; role?: 'alert' | 'status' }) {
  const cls = {
    amber: 'border-amber/40 bg-amber/10 text-amber',
    bad: 'border-bad/45 bg-bad/10 text-bad',
    ok: 'border-ok/40 bg-ok/10 text-ok',
    grey: 'border-line bg-panel text-mute',
  }[tone]
  return (
    <p role={role} className={`flex items-start gap-2.5 rounded-xl border px-3.5 py-3 text-sm leading-snug ${cls}`}>
      {icon && <Icon name={icon} className="mt-0.5 h-4 w-4" />}
      <span>{children}</span>
    </p>
  )
}

export function SyntheticTag() {
  return <span className="ml-1.5 rounded border border-line px-1.5 py-px align-middle text-[11px] font-semibold uppercase tracking-wide text-mute">synthetic</span>
}

export function Logo({ className = 'h-9 w-9' }: { className?: string }) {
  // a bed under a roof line: shelter. Inline SVG, no external asset.
  return (
    <svg viewBox="0 0 32 32" className={`${className} shrink-0`} aria-hidden="true">
      <rect width="32" height="32" rx="9" fill="#ffb02e" />
      <path d="M7 15l9-7 9 7" fill="none" stroke="#1b1200" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M9 24v-6h14v6M9 21h14" fill="none" stroke="#1b1200" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

/** Sign-in layout: on desktop a side panel (what this role does) next to the form; on mobile just the form. */
export function AuthShell({ eyebrow, headline, points, children }: { eyebrow: string; headline: string; points: string[]; children: ReactNode }) {
  return (
    <div className="rise mx-auto max-w-5xl lg:mt-6 lg:grid lg:grid-cols-[1.05fr_1fr] lg:overflow-hidden lg:rounded-3xl lg:border lg:border-line lg:bg-panel lg:shadow-[0_30px_80px_-40px_rgba(0,0,0,.9)]">
      <aside className="relative hidden flex-col justify-between gap-10 overflow-hidden bg-gradient-to-br from-[#1c2d55] via-[#14213d] to-[#0f1a30] p-10 lg:flex">
        <svg className="pointer-events-none absolute -bottom-32 -right-32 h-[440px] w-[440px] opacity-30" viewBox="0 0 200 200" fill="none" aria-hidden="true">
          <circle cx="100" cy="100" r="95" stroke="#ffb02e" strokeWidth="1" />
          <circle cx="100" cy="100" r="70" stroke="#ffb02e" strokeWidth="1" strokeDasharray="3 5" />
          <circle cx="100" cy="100" r="45" stroke="#34d3be" strokeWidth="1" />
          <circle cx="100" cy="100" r="6" fill="#ffb02e" />
        </svg>
        <div className="relative">
          <div className="flex items-center gap-3"><Logo /><span className="text-lg font-extrabold tracking-[.22em] text-amber">ALAAV</span></div>
          <p className="eyebrow mt-10">{eyebrow}</p>
          <h2 className="mt-2 max-w-md text-3xl font-extrabold leading-tight">{headline}</h2>
          <ul className="mt-6 max-w-md space-y-3 text-base text-slate-200">
            {points.map((p) => <li key={p} className="flex gap-3"><Icon name="check" className="mt-1 h-4 w-4 text-ok" />{p}</li>)}
          </ul>
        </div>
        <p className="relative max-w-md text-sm text-mute">Demo environment: shelters are synthetic and occupancy is simulated.</p>
      </aside>
      <div className="mx-auto w-full max-w-lg lg:flex lg:max-w-none lg:items-center lg:p-10"><div className="w-full">{children}</div></div>
    </div>
  )
}
