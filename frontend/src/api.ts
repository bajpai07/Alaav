// Thin client for the deployed ALAAV API. The demo PIN header is NOT production auth (see README).
const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') ?? ''
const PIN = (import.meta.env.VITE_DEMO_VOLUNTEER_PIN as string | undefined) ?? ''

export type Relationship = 'family' | 'unrelated' | null

export interface ReportInput {
  men: number
  women: number
  children: number
  relationship: Relationship
  medical: boolean
  lat: number
  lng: number
  landmark: string
}

export interface HoldView {
  hold_id: string
  shelter_id: string
  shelter_name: string | null
  beds: number
  state: string
  expires_at: number
}
export interface RankedShelter {
  rank: number
  shelter_id: string
  name: string
  distance_km: number
  available: number
  explanation: string
}
export interface CaseEvent {
  type: string
  from_state?: string | null
  to_state?: string | null
  via?: string | null
  actor_role?: string | null
  shelter_id?: string | null
  hold_id?: string | null
  hold_version?: number | null
  reason?: string | null
  reasons?: string[] | null
  reviewer_note?: string | null
  beds?: number | null
  at: number
}
export interface Considered {
  shelter_id: string
  name: string
  eligible: boolean
  rank: number | null
  distance_km: number
  available: number
  stale: boolean
  explanation: string
}
export interface CaseDetail {
  case: { case_id: string; status: string; reroutes: number; tried_shelters: string[]; input: Record<string, unknown> }
  hold: HoldView | null
  plan: {
    decision: string
    explanation: string
    review_reasons: { code: string; text: string }[]
    ranked: RankedShelter[]
    considered?: Considered[]
  } | null
  extraction: { ok: boolean; failure: string | null; model?: string; attempts?: number } | null
  events: CaseEvent[]
}
export interface Shelter {
  shelter_id: string
  name: string
  category: string
  lat: number
  lng: number
  available: number
  capacity: number
  held: number
  occupied: number
  out_of_service: number
  updated_minutes_ago: number
}

export class ApiError extends Error {
  code: string
  status: number
  constructor(code: string, message: string, status: number) {
    super(message)
    this.code = code
    this.status = status
  }
}

type Auth = { role: string; pin: string }

async function call<T>(method: string, path: string, body?: unknown, key?: string, auth?: Auth): Promise<T> {
  const headers: Record<string, string> = { 'x-alaav-role': auth?.role ?? 'volunteer', 'x-alaav-pin': auth?.pin ?? PIN }
  if (body !== undefined) headers['content-type'] = 'application/json'
  if (key) headers['idempotency-key'] = key
  let res: Response
  try {
    res = await fetch(BASE + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
  } catch {
    throw new ApiError('NETWORK', 'Cannot reach the server. Check your connection and try again.', 0)
  }
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const e = (data as { error?: { code?: string; message?: string } }).error
    throw new ApiError(e?.code ?? 'ERROR', e?.message ?? `Request failed (${res.status})`, res.status)
  }
  return data as T
}

// getRandomValues (not randomUUID): randomUUID only exists in secure contexts, and the S3 website fallback is plain HTTP
export const newKey = () => 'v' + Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, '0')).join('')

export const submitStructured = (r: ReportInput, key: string) =>
  call<{ case_id: string }>('POST', '/cases', r, key)

export const submitText = (text: string, lat: number | null, lng: number | null, key: string) =>
  call<{ case_id: string }>('POST', '/cases', { text, ...(lat !== null ? { lat, lng } : {}) }, key)

export const getCase = (id: string, auth?: Auth) => call<CaseDetail>('GET', `/cases/${encodeURIComponent(id)}`, undefined, undefined, auth)

export const getShelters = (auth?: Auth) => call<{ shelters: Shelter[] }>('GET', '/shelters', undefined, undefined, auth)

// ---- shelter role (demo PIN, checked server-side per shelter)
export interface InboxHold {
  hold_id: string
  case_ref: string
  state: 'HELD' | 'CONFIRMED'
  beds: number
  expires_at: number
  expired: boolean
  men: number
  women: number
  children: number
  relationship: string | null
  medical: boolean
  distance_km: number | null
}
export interface Inbox {
  shelter: {
    shelter_id: string
    name: string
    category: string
    capacity: number
    available: number
    held: number
    occupied: number
    out_of_service: number
    last_updated: number
    invariant_ok: boolean
  }
  holds: InboxHold[]
  server_time: number
}
export const DECLINE_REASONS: { v: string; t: string }[] = [
  { v: 'FULL', t: 'No space after all' },
  { v: 'NO_STAFF', t: 'No staff available' },
  { v: 'NOT_SUITABLE', t: 'Not suitable for this group' },
  { v: 'OTHER', t: 'Other' },
]
export const getInbox = (sid: string, pin: string) =>
  call<Inbox>('GET', `/shelters/${encodeURIComponent(sid)}/inbox`, undefined, undefined, { role: 'shelter', pin })
export const acceptHold = (sid: string, pin: string, hold: string) =>
  call<{ result: string }>('POST', `/shelters/${sid}/holds/${hold}/accept`, undefined, undefined, { role: 'shelter', pin })
export const declineHold = (sid: string, pin: string, hold: string, reason: string) =>
  call<{ result: string }>('POST', `/shelters/${sid}/holds/${hold}/decline`, reason ? { reason } : undefined, undefined, {
    role: 'shelter',
    pin,
  })

// ---- control room role (demo PIN, server-checked)
export interface BoardCase {
  case_id: string
  status: string
  created_at: number
  reroutes: number
  men: number
  women: number
  children: number
  medical: boolean
  lat: number | null
  lng: number | null
  shelter_id: string | null
  shelter_name: string | null
  hold_state: string | null
  hold_expires_at: number | null
}
const ctl = (pin: string): Auth => ({ role: 'control', pin })
export const listCases = (pin: string) =>
  call<{ cases: BoardCase[]; server_time: number }>('GET', '/cases', undefined, undefined, ctl(pin))
export const ctlCase = (pin: string, id: string) => getCase(id, ctl(pin))
export const ctlShelters = (pin: string) => getShelters(ctl(pin))
export const resetNight = (pin: string) =>
  call<{ deleted: Record<string, number>; shelters_reset: number }>('POST', '/admin/reset-night', undefined, undefined, ctl(pin))

export interface Candidate {
  shelter_id: string
  name: string
  category: string
  available: number
  capacity: number
  out_of_service: number
  distance_km: number | null
  matcher_would_allow: boolean
  can_hold: boolean
  reasons: string[]
  problems: string[]
}
export const reviewCandidates = (pin: string, id: string) =>
  call<{ beds_needed: number; advisory_categories: string[]; candidates: Candidate[] }>(
    'GET', `/cases/${encodeURIComponent(id)}/candidates`, undefined, undefined, ctl(pin))
export const assignCase = (pin: string, id: string, shelterId: string, note: string) =>
  call<{ status: string }>('POST', `/cases/${encodeURIComponent(id)}/assign`,
    { shelter_id: shelterId, ...(note.trim() ? { note: note.trim() } : {}) }, undefined, ctl(pin))
