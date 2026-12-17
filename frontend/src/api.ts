export const API_URL = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') || 'http://localhost:8000'

export type StateFilter = 'all' | 'online' | 'degraded'
export interface Filters { start_date: string; end_date: string; state: StateFilter }

export interface Meta { min_date: string; max_date: string; samples: number; files_ok: number; files_total: number }

export interface Summary {
  period: { start: string; end: string }
  samples: number
  observed_hours: number
  peak_visible_stores: number | null
  min_visible_stores: number | null
  avg_visible_stores: number | null
  latest: { ts: string; visible_stores: number } | null
  availability_pct: number | null
  degraded_samples: number
  incidents: number
  unrecovered_incidents: number
  nightly_window_cuts: number
  downtime_seconds: number
  avg_incident_duration_s: number | null
  max_incident_duration_s: number | null
  max_stores_lost: number | null
  state_distribution: { state: string; samples: number; pct: number; seconds: number }[]
}

export interface TrendPoint {
  bucket: string; samples: number; avg_visible: number; min_visible: number; max_visible: number
  online_samples: number; degraded_samples: number; availability_pct: number | null; incidents: number; downtime_s: number
}
export interface HourPoint { hour: number; samples: number; avg_visible: number; degraded_pct: number | null; incidents: number; downtime_s: number }
export interface Trends { granularity: string; series: TrendPoint[]; hour_of_day: HourPoint[] }

export interface TopPeriods {
  store_level_available: boolean; note: string
  items: { period: string; incidents: number; downtime_s: number; stores_lost: number; max_drop_pct: number }[]
}

export interface Incident {
  id: number; start_ts: string; end_ts: string | null; duration_s: number | null; baseline: number; min_value: number
  stores_lost: number; drop_pct: number; recovered: boolean; cause_hint: string
}
export interface EventsPage { total: number; page: number; page_size: number; items: Incident[] }

export interface ChatMsg { role: 'user' | 'assistant'; content: string }
export interface ChatResponse {
  answer: string
  tool_calls: { name: string; input: Record<string, unknown> }[]
  filters: { start_date?: string; end_date?: string; state?: StateFilter } | null
  engine?: string
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { ...init, headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) } })
  if (!res.ok) {
    let detail = `Error ${res.status}`
    try {
      const body = await res.json()
      if (typeof body.detail === 'string') detail = body.detail
    } catch { /* noop */ }
    throw new Error(detail)
  }
  return res.json() as Promise<T>
}

const qs = (o: Record<string, string | number | boolean | undefined>) =>
  new URLSearchParams(Object.entries(o).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => [k, String(v)])).toString()

export const api = {
  meta: () => request<Meta>('/api/meta'),
  summary: (f: Filters) => request<Summary>(`/api/dashboard/summary?${qs({ ...f })}`),
  trends: (f: Filters, granularity: 'hour' | 'day') => request<Trends>(`/api/dashboard/trends?${qs({ ...f, granularity })}`),
  top: (f: Filters, by: 'hour' | 'day', order: string) =>
    request<TopPeriods>(`/api/dashboard/top-stores?${qs({ start_date: f.start_date, end_date: f.end_date, by, order, limit: 8 })}`),
  events: (f: Filters, page: number, sort: string) =>
    request<EventsPage>(`/api/dashboard/events?${qs({ start_date: f.start_date, end_date: f.end_date, page, page_size: 8, sort, cause: 'drop' })}`),
  chat: (messages: ChatMsg[]) => request<ChatResponse>('/api/chat', { method: 'POST', body: JSON.stringify({ messages }) }),
}

export const fmtInt = (n: number | null | undefined) => (n == null ? '—' : n.toLocaleString('es-CO'))
export const fmtCompact = (n: number | null | undefined) =>
  n == null ? '—' : new Intl.NumberFormat('es-CO', { notation: 'compact', maximumFractionDigits: 2 }).format(n)
export const fmtDuration = (s: number | null | undefined) => {
  if (s == null) return '—'
  if (s < 60) return `${s} s`
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60)
  return h ? `${h} h ${m} min` : `${m} min`
}
/** Timestamps vienen en UTC; Colombia es UTC-5 fijo. */
export const fmtLocal = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString('es-CO', { timeZone: 'America/Bogota', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }) : '—'
