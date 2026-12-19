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
  shelter_id?: string | null
  reasons?: unknown
  at: number
}
export interface CaseDetail {
  case: { case_id: string; status: string; reroutes: number; tried_shelters: string[]; input: Record<string, unknown> }
  hold: HoldView | null
  plan: {
    decision: string
    explanation: string
    review_reasons: { code: string; text: string }[]
    ranked: RankedShelter[]
  } | null
  extraction: { ok: boolean; failure: string | null } | null
  events: CaseEvent[]
}
export interface Shelter {
  shelter_id: string
  name: string
  category: string
  lat: number
  lng: number
  available: number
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

async function call<T>(method: string, path: string, body?: unknown, key?: string): Promise<T> {
  const headers: Record<string, string> = { 'x-alaav-role': 'volunteer', 'x-alaav-pin': PIN }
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

export const newKey = () => 'v' + crypto.randomUUID().replace(/-/g, '').slice(0, 24)

export const submitStructured = (r: ReportInput, key: string) =>
  call<{ case_id: string }>('POST', '/cases', r, key)

export const submitText = (text: string, lat: number | null, lng: number | null, key: string) =>
  call<{ case_id: string }>('POST', '/cases', { text, ...(lat !== null ? { lat, lng } : {}) }, key)

export const getCase = (id: string) => call<CaseDetail>('GET', `/cases/${encodeURIComponent(id)}`)

export const getShelters = () => call<{ shelters: Shelter[] }>('GET', '/shelters')
