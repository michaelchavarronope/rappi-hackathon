import {
  Area, Bar, BarChart, CartesianGrid, Cell, ComposedChart, Line, Pie, PieChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis, Legend,
} from 'recharts'
import type { HourPoint, TopPeriods, TrendPoint } from '../api'
import { fmtCompact, fmtDuration, fmtInt } from '../api'

const BRAND = '#ff4b26'
const OK = '#12a46b'
const BAD = '#e0402a'
const GRID = '#eef0f3'
const axis = { fontSize: 11, fill: '#6b7280' }

const bucketLabel = (b: string, gran: string) => {
  const [d, t] = b.split('T')
  const [, m, day] = d.split('-')
  return gran === 'day' ? `${day}/${m}` : `${day}/${m} ${t.slice(0, 2)}h`
}

export function Empty({ text = 'Sin datos para los filtros seleccionados' }: { text?: string }) {
  return <div className="h-full min-h-40 flex items-center justify-center text-sm text-muted">{text}</div>
}

export function EvolutionChart({ data }: { data: TrendPoint[] }) {
  if (!data.length) return <Empty />
  const rows = data.map(d => ({ ...d, label: bucketLabel(d.bucket, 'hour'), degraded_level: d.degraded_samples ? d.min_visible : null }))
  return (
    <ResponsiveContainer width="100%" height={280}>
      <ComposedChart data={rows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <defs>
          <linearGradient id="gVis" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={BRAND} stopOpacity={0.25} />
            <stop offset="100%" stopColor={BRAND} stopOpacity={0.02} />
          </linearGradient>
        </defs>
        <CartesianGrid stroke={GRID} vertical={false} />
        <XAxis dataKey="label" tick={axis} minTickGap={40} />
        <YAxis tick={axis} tickFormatter={fmtCompact} width={56} />
        <Tooltip formatter={(v, n) => [fmtInt(Number(v)), n]} labelStyle={{ fontWeight: 600 }} />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Area type="monotone" dataKey="avg_visible" name="Tiendas visibles (prom. hora)" stroke={BRAND} fill="url(#gVis)" strokeWidth={1.6} />
        <Line type="monotone" dataKey="min_visible" name="Mínimo de la hora" stroke="#9aa0aa" strokeDasharray="3 3" dot={false} strokeWidth={1} />
        <Bar dataKey="degraded_level" name="Hora con caída (mínimo)" fill={BAD} barSize={4} />
      </ComposedChart>
    </ResponsiveContainer>
  )
}

export function AvailabilityByDay({ data }: { data: TrendPoint[] }) {
  if (!data.length) return <Empty />
  const rows = data.map(d => ({ ...d, label: bucketLabel(d.bucket, 'day') }))
  const min = Math.min(...rows.map(r => r.availability_pct ?? 100))
  return (
    <ResponsiveContainer width="100%" height={240}>
      <BarChart data={rows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <CartesianGrid stroke={GRID} vertical={false} />
        <XAxis dataKey="label" tick={axis} />
        <YAxis tick={axis} domain={[Math.max(0, Math.floor(min - 2)), 100]} unit="%" width={48} />
        <Tooltip formatter={(v) => [`${Number(v).toFixed(2)} %`, 'Disponibilidad']} />
        <Bar dataKey="availability_pct" radius={[4, 4, 0, 0]}>
          {rows.map((r, i) => <Cell key={i} fill={(r.availability_pct ?? 100) < 100 ? BAD : OK} />)}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  )
}

export function HourOfDayChart({ data }: { data: HourPoint[] }) {
  if (!data.length) return <Empty />
  return (
    <ResponsiveContainer width="100%" height={240}>
      <ComposedChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <CartesianGrid stroke={GRID} vertical={false} />
        <XAxis dataKey="hour" tick={axis} tickFormatter={h => `${h}h`} />
        <YAxis yAxisId="l" tick={axis} tickFormatter={fmtCompact} width={56} />
        <YAxis yAxisId="r" orientation="right" tick={axis} unit="%" width={40} />
        <Tooltip formatter={(v, n) => [n === '% tiempo degradado' ? `${Number(v).toFixed(2)} %` : fmtInt(Number(v)), n]} labelFormatter={h => `${h}:00 – ${h}:59`} />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Area yAxisId="l" dataKey="avg_visible" name="Tiendas visibles (prom.)" stroke="#9aa0aa" fill="#eef0f3" />
        <Bar yAxisId="r" dataKey="degraded_pct" name="% tiempo degradado" fill={BAD} barSize={10} radius={[3, 3, 0, 0]} />
      </ComposedChart>
    </ResponsiveContainer>
  )
}

export function StateDonut({ data }: { data: { state: string; samples: number; pct: number }[] }) {
  if (!data.length) return <Empty />
  const label = (s: string) => (s === 'online' ? 'Online' : s === 'degraded' ? 'Degradado' : s)
  return (
    <div className="flex items-center gap-4">
      <ResponsiveContainer width="55%" height={180}>
        <PieChart>
          <Pie data={data} dataKey="samples" nameKey="state" innerRadius={52} outerRadius={78} paddingAngle={2}>
            {data.map((d, i) => <Cell key={i} fill={d.state === 'online' ? OK : BAD} />)}
          </Pie>
          <Tooltip formatter={(v, n) => [`${fmtInt(Number(v))} muestras`, label(String(n))]} />
        </PieChart>
      </ResponsiveContainer>
      <ul className="text-sm space-y-2">
        {data.map(d => (
          <li key={d.state} className="flex items-center gap-2">
            <span className="w-2.5 h-2.5 rounded-full" style={{ background: d.state === 'online' ? OK : BAD }} />
            <span className="text-muted">{label(d.state)}</span>
            <span className="font-semibold tabular-nums">{d.pct.toFixed(2)}%</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

export function TopPeriodsChart({ data, by }: { data: TopPeriods['items']; by: 'hour' | 'day' }) {
  if (!data.length) return <Empty text="No hubo interrupciones en el período" />
  const rows = data.map(d => ({ ...d, label: bucketLabel(d.period, by) }))
  return (
    <ResponsiveContainer width="100%" height={Math.max(160, rows.length * 34)}>
      <BarChart data={rows} layout="vertical" margin={{ top: 4, right: 16, left: 8, bottom: 0 }}>
        <CartesianGrid stroke={GRID} horizontal={false} />
        <XAxis type="number" tick={axis} tickFormatter={fmtCompact} />
        <YAxis type="category" dataKey="label" tick={axis} width={78} />
        <Tooltip
          content={({ active, payload }) => {
            if (!active || !payload?.length) return null
            const r = payload[0].payload as (typeof rows)[number]
            return (
              <div className="bg-white border border-line rounded-lg p-2 text-xs shadow">
                <div className="font-semibold mb-1">{r.label}</div>
                <div>Interrupciones: {r.incidents}</div>
                <div>Tiendas perdidas (máx. por evento, suma): {fmtInt(r.stores_lost)}</div>
                <div>Tiempo degradado: {fmtDuration(r.downtime_s)}</div>
                <div>Caída máxima: {r.max_drop_pct}%</div>
              </div>
            )
          }}
        />
        <Bar dataKey="stores_lost" fill={BRAND} radius={[0, 4, 4, 0]} barSize={16} />
      </BarChart>
    </ResponsiveContainer>
  )
}

