import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { api, fmtCompact, fmtDuration, fmtInt, fmtLocal } from './api'
import type { EventsPage, Filters, Meta, StateFilter, Summary, TopPeriods, Trends } from './api'
import { AvailabilityByDay, Empty, EvolutionChart, HourOfDayChart, StateDonut, TopPeriodsChart } from './components/Charts'
import Chat from './components/Chat'

const NAV = [
  { id: 'resumen', label: 'Resumen' },
  { id: 'tendencias', label: 'Tendencias' },
  { id: 'interrupciones', label: 'Interrupciones' },
  { id: 'eventos', label: 'Eventos' },
  { id: 'metodologia', label: 'Metodología' },
]

function useAsync<T>(fn: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    let alive = true
    setLoading(true)
    setError(null)
    fn().then(d => alive && setData(d)).catch(e => alive && setError(e.message)).finally(() => alive && setLoading(false))
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  return { data, error, loading }
}

function Panel({ id, title, subtitle, children, right, className = '' }:
  { id?: string; title: string; subtitle?: string; children: ReactNode; right?: ReactNode; className?: string }) {
  return (
    <section id={id} className={`card p-4 scroll-mt-24 ${className}`}>
      <div className="flex flex-wrap items-start gap-3 mb-3">
        <div>
          <h2 className="text-sm font-semibold">{title}</h2>
          {subtitle && <p className="text-xs text-muted mt-0.5">{subtitle}</p>}
        </div>
        <div className="ml-auto">{right}</div>
      </div>
      {children}
    </section>
  )
}

function Loader({ error, loading, children, h = 'h-60' }: { error: string | null; loading: boolean; children: ReactNode; h?: string }) {
  if (error) return <div className={`${h} grid place-items-center text-sm text-bad`}>Error: {error}</div>
  if (loading) return <div className={`${h} rounded-lg bg-canvas animate-pulse`} />
  return <>{children}</>
}

function Kpi({ label, value, hint, tone }: { label: string; value: string; hint?: string; tone?: 'ok' | 'bad' }) {
  return (
    <div className="card p-4">
      <div className="text-xs text-muted">{label}</div>
      <div className={`text-2xl font-semibold mt-1 tabular-nums ${tone === 'ok' ? 'text-ok' : tone === 'bad' ? 'text-bad' : ''}`}>{value}</div>
      {hint && <div className="text-[11px] text-muted mt-1 leading-snug">{hint}</div>}
    </div>
  )
}

function Seg<T extends string>({ value, options, onChange }: { value: T; options: [T, string][]; onChange: (v: T) => void }) {
  return (
    <div className="inline-flex rounded-lg border border-line p-0.5 bg-canvas text-xs">
      {options.map(([v, l]) => (
        <button key={v} onClick={() => onChange(v)}
          className={`px-2.5 py-1 rounded-md ${value === v ? 'bg-white shadow-sm font-medium' : 'text-muted'}`}>{l}</button>
      ))}
    </div>
  )
}

export default function App() {
  const meta = useAsync<Meta>(() => api.meta(), [])
  const [filters, setFilters] = useState<Filters | null>(null)
  const [chatOpen, setChatOpen] = useState(false)
  const [topBy, setTopBy] = useState<'day' | 'hour'>('day')
  const [topOrder, setTopOrder] = useState('stores_lost')
  const [evPage, setEvPage] = useState(1)
  const [evSort, setEvSort] = useState('recent')
  const [synced, setSynced] = useState(false)

  useEffect(() => {
    if (meta.data && !filters) setFilters({ start_date: meta.data.min_date, end_date: meta.data.max_date, state: 'all' })
  }, [meta.data, filters])

  const update = (p: Partial<Filters>) => { setFilters(f => (f ? { ...f, ...p } : f)); setEvPage(1) }
  const reset = () => meta.data && update({ start_date: meta.data.min_date, end_date: meta.data.max_date, state: 'all' })

  const onChatFilters = useCallback((f: { start_date?: string; end_date?: string; state?: StateFilter }) => {
    const clean: Partial<Filters> = {}
    if (f.start_date) clean.start_date = f.start_date
    if (f.end_date) clean.end_date = f.end_date
    if (f.state) clean.state = f.state
    if (Object.keys(clean).length) {
      setFilters(prev => (prev ? { ...prev, ...clean } : prev))
      setEvPage(1)
      setSynced(true)
      setTimeout(() => setSynced(false), 2500)
    }
  }, [])

  const key = JSON.stringify(filters)
  const ready = !!filters
  const summary = useAsync<Summary | null>(() => (ready ? api.summary(filters!) : Promise.resolve(null)), [key])
  const hourly = useAsync<Trends | null>(() => (ready ? api.trends(filters!, 'hour') : Promise.resolve(null)), [key])
  const daily = useAsync<Trends | null>(() => (ready ? api.trends(filters!, 'day') : Promise.resolve(null)), [key])
  const top = useAsync<TopPeriods | null>(() => (ready ? api.top(filters!, topBy, topOrder) : Promise.resolve(null)), [key, topBy, topOrder])
  const events = useAsync<EventsPage | null>(() => (ready ? api.events(filters!, evPage, evSort) : Promise.resolve(null)), [key, evPage, evSort])

  const s = summary.data
  const pages = events.data ? Math.max(1, Math.ceil(events.data.total / events.data.page_size)) : 1

  return (
    <div className="min-h-screen flex">
      <aside className="hidden lg:flex w-56 shrink-0 flex-col bg-ink text-white sticky top-0 h-screen">
        <div className="px-5 py-5 border-b border-white/10">
          <div className="flex items-center gap-2">
            <span className="w-8 h-8 rounded-lg bg-brand grid place-items-center font-black">R</span>
            <div>
              <div className="font-semibold leading-tight">Availability</div>
              <div className="text-[11px] text-white/50">AI-Powered Dashboard</div>
            </div>
          </div>
        </div>
        <nav className="p-3 space-y-0.5 text-sm">
          {NAV.map(n => (
            <a key={n.id} href={`#${n.id}`} className="block px-3 py-2 rounded-lg text-white/70 hover:bg-white/10 hover:text-white">{n.label}</a>
          ))}
          <button onClick={() => setChatOpen(true)} className="xl:hidden w-full text-left px-3 py-2 rounded-lg text-white/70 hover:bg-white/10">Asistente IA</button>
        </nav>
        <div className="mt-auto p-4 text-[11px] text-white/40 leading-relaxed">
          {meta.data ? <>Fuente: {meta.data.files_ok}/{meta.data.files_total} CSV · {fmtInt(meta.data.samples)} muestras · PostgreSQL</> : 'Conectando…'}
        </div>
      </aside>

      <main className="flex-1 min-w-0">
        <header className="sticky top-0 z-20 bg-canvas/90 backdrop-blur border-b border-line">
          <div className="px-4 lg:px-6 py-3 flex flex-wrap items-center gap-3">
            <div className="mr-auto">
              <h1 className="text-lg font-semibold">Disponibilidad de tiendas</h1>
              <p className="text-xs text-muted">Métrica <code>synthetic_monitoring_visible_stores</code> · muestras cada 10 s · hora Colombia</p>
            </div>
            {filters && meta.data && (
              <div className={`flex flex-wrap items-center gap-2 text-sm rounded-xl p-1 transition ${synced ? 'ring-2 ring-brand bg-brand-soft' : ''}`}>
                <label className="text-xs text-muted">Desde</label>
                <input type="date" value={filters.start_date} min={meta.data.min_date} max={filters.end_date}
                  onChange={e => e.target.value && update({ start_date: e.target.value })} className="px-2 py-1.5 rounded-lg border border-line bg-white text-sm" />
                <label className="text-xs text-muted">Hasta</label>
                <input type="date" value={filters.end_date} min={filters.start_date} max={meta.data.max_date}
                  onChange={e => e.target.value && update({ end_date: e.target.value })} className="px-2 py-1.5 rounded-lg border border-line bg-white text-sm" />
                <select value={filters.state} onChange={e => update({ state: e.target.value as StateFilter })}
                  className="px-2 py-1.5 rounded-lg border border-line bg-white text-sm" title="Estado de la muestra">
                  <option value="all">Todos los estados</option>
                  <option value="online">Solo online</option>
                  <option value="degraded">Solo degradado</option>
                </select>
                <select disabled title="Los CSV no contienen identificador de tienda" className="px-2 py-1.5 rounded-lg border border-line bg-canvas text-sm text-muted cursor-not-allowed">
                  <option>Tienda: agregado (sin ID en fuente)</option>
                </select>
                <button onClick={reset} className="text-xs text-muted hover:text-ink px-2">Restablecer</button>
              </div>
            )}
          </div>
          {synced && <div className="px-6 pb-2 text-xs text-brand">Filtros actualizados por el asistente IA</div>}
        </header>

        {meta.error && (
          <div className="m-6 card p-6 text-sm">
            <div className="font-semibold text-bad mb-1">No se pudo conectar con el backend</div>
            <div className="text-muted">{meta.error}</div>
          </div>
        )}

        <div className="p-4 lg:p-6 space-y-4">
          <div id="resumen" className="grid grid-cols-2 xl:grid-cols-4 gap-3 scroll-mt-24">
            <Loader error={summary.error} loading={summary.loading && !s} h="h-24">
              <Kpi label="Tiendas visibles (pico del período)" value={fmtCompact(s?.peak_visible_stores)}
                hint={s ? `Promedio ${fmtCompact(s.avg_visible_stores)} · último ${fmtCompact(s.latest?.visible_stores)} (${fmtLocal(s.latest?.ts)})` : undefined} />
              <Kpi label="Disponibilidad" value={s?.availability_pct != null ? `${s.availability_pct.toFixed(2)}%` : '—'}
                tone={s?.availability_pct != null && s.availability_pct < 99.5 ? 'bad' : 'ok'}
                hint="% del tiempo observado fuera de eventos de caída (≥10% vs. mediana 5 min)" />
              <Kpi label="Eventos de indisponibilidad" value={fmtInt(s?.incidents)} tone={s?.incidents ? 'bad' : 'ok'}
                hint={s ? `Caída máx.: ${fmtCompact(s.max_stores_lost)} tiendas · ${s.nightly_window_cuts} cortes nocturnos excluidos` : undefined} />
              <Kpi label="Tiempo degradado" value={fmtDuration(s?.downtime_seconds)}
                hint={s ? `Prom. ${fmtDuration(s.avg_incident_duration_s != null ? Math.round(s.avg_incident_duration_s) : null)} · máx. ${fmtDuration(s.max_incident_duration_s)} · ${s.observed_hours} h observadas` : undefined} />
            </Loader>
          </div>

          <div id="tendencias" className="grid grid-cols-1 2xl:grid-cols-3 gap-4 scroll-mt-24">
            <Panel title="Evolución histórica de tiendas visibles" subtitle="Promedio y mínimo por hora; en rojo las horas con eventos de caída" className="2xl:col-span-2">
              <Loader error={hourly.error} loading={hourly.loading}><EvolutionChart data={hourly.data?.series ?? []} /></Loader>
            </Panel>
            <Panel title="Distribución de estados" subtitle="Muestras de 10 s online vs. degradadas">
              <Loader error={summary.error} loading={summary.loading} h="h-44"><StateDonut data={s?.state_distribution ?? []} /></Loader>
              {s && (
                <p className="text-[11px] text-muted mt-3 leading-relaxed">
                  {fmtInt(s.degraded_samples)} de {fmtInt(s.samples)} muestras en estado degradado.
                </p>
              )}
            </Panel>
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
            <Panel title="Disponibilidad por día" subtitle="% del tiempo observado sin eventos de caída">
              <Loader error={daily.error} loading={daily.loading}><AvailabilityByDay data={daily.data?.series ?? []} /></Loader>
            </Panel>
            <Panel title="Patrón por hora del día" subtitle="¿En qué horarios se concentran los estados degradados?">
              <Loader error={hourly.error} loading={hourly.loading}><HourOfDayChart data={hourly.data?.hour_of_day ?? []} /></Loader>
            </Panel>
          </div>

          <Panel id="interrupciones" title="Ranking de períodos con más interrupciones"
            subtitle={top.data?.note ?? 'Los datos fuente no traen identificador de tienda'}
            right={
              <div className="flex flex-wrap gap-2">
                <Seg value={topBy} onChange={setTopBy} options={[['day', 'Día'], ['hour', 'Hora']]} />
                <Seg value={topOrder} onChange={setTopOrder} options={[['stores_lost', 'Tiendas perdidas'], ['downtime', 'Duración'], ['incidents', 'N.º eventos']]} />
              </div>
            }>
            <Loader error={top.error} loading={top.loading} h="h-40"><TopPeriodsChart data={top.data?.items ?? []} by={topBy} /></Loader>
          </Panel>

          <Panel id="eventos" title="Historial de eventos de caída" subtitle="Detectados automáticamente en el ETL a partir de la serie de 10 s"
            right={<Seg value={evSort} onChange={v => { setEvSort(v); setEvPage(1) }} options={[['recent', 'Recientes'], ['drop', 'Mayor caída'], ['duration', 'Mayor duración']]} />}>
            <Loader error={events.error} loading={events.loading} h="h-40">
              {events.data && events.data.items.length ? (
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="text-left text-xs text-muted border-b border-line">
                        <th className="py-2 pr-3 font-medium">Inicio</th><th className="pr-3 font-medium">Fin</th>
                        <th className="pr-3 font-medium text-right">Duración</th><th className="pr-3 font-medium text-right">Nivel previo</th>
                        <th className="pr-3 font-medium text-right">Mínimo</th><th className="pr-3 font-medium text-right">Tiendas perdidas</th>
                        <th className="pr-3 font-medium text-right">Caída</th><th className="font-medium">Estado</th>
                      </tr>
                    </thead>
                    <tbody>
                      {events.data.items.map(e => (
                        <tr key={e.id} className="border-b border-line/60 last:border-0">
                          <td className="py-2 pr-3 whitespace-nowrap">{fmtLocal(e.start_ts)}</td>
                          <td className="pr-3 whitespace-nowrap">{fmtLocal(e.end_ts)}</td>
                          <td className="pr-3 text-right tabular-nums">{fmtDuration(e.duration_s)}</td>
                          <td className="pr-3 text-right tabular-nums">{fmtInt(e.baseline)}</td>
                          <td className="pr-3 text-right tabular-nums">{fmtInt(e.min_value)}</td>
                          <td className="pr-3 text-right tabular-nums">{fmtInt(e.stores_lost)}</td>
                          <td className="pr-3 text-right"><span className={`px-1.5 py-0.5 rounded text-xs font-medium ${e.drop_pct >= 40 ? 'bg-red-100 text-bad' : 'bg-orange-50 text-orange-700'}`}>−{e.drop_pct}%</span></td>
                          <td className="text-xs">{e.recovered ? <span className="text-ok">Recuperado</span> : <span className="text-bad">Sin recuperar</span>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <div className="flex items-center justify-end gap-2 mt-3 text-xs text-muted">
                    <span>{events.data.total} eventos · página {evPage} de {pages}</span>
                    <button disabled={evPage <= 1} onClick={() => setEvPage(p => p - 1)} className="px-2 py-1 border border-line rounded disabled:opacity-40">Anterior</button>
                    <button disabled={evPage >= pages} onClick={() => setEvPage(p => p + 1)} className="px-2 py-1 border border-line rounded disabled:opacity-40">Siguiente</button>
                  </div>
                </div>
              ) : <Empty text="No hubo eventos de caída en el período seleccionado" />}
            </Loader>
          </Panel>

          <Panel id="metodologia" title="Metodología y limitaciones">
            <ul className="text-xs text-muted space-y-1.5 leading-relaxed list-disc pl-4">
              <li>201 CSV de monitoreo sintético (1 serie por archivo, formato ancho) → 69.128 mediciones → 67.141 tras eliminar 1.987 duplicados por (métrica, timestamp), sin conflictos de valor.</li>
              <li><b>Evento de caída</b>: el valor cae ≥10% respecto a la mediana de los 5 min previos; termina al recuperar el 95% del nivel previo. La duración es medible porque la serie es continua cada 10 s.</li>
              <li><b>Disponibilidad</b> = % de muestras fuera de eventos de caída. La rampa nocturna antes del hueco de datos se clasifica como fin de ventana de monitoreo, no como caída.</li>
              <li>Los datos <b>no incluyen identificador de tienda</b>: no es posible un ranking por tienda individual; se rankean períodos.</li>
              <li>No hay datos entre ~00:06 y ~06:11 cada día: esas horas no cuentan como disponibles ni indisponibles.</li>
            </ul>
          </Panel>
        </div>
      </main>

      <aside className="hidden xl:flex w-[380px] shrink-0 border-l border-line bg-white sticky top-0 h-screen flex-col">
        <Chat onFilters={onChatFilters} />
      </aside>
      {chatOpen && (
        <div className="xl:hidden fixed inset-0 z-40 bg-black/30" onClick={() => setChatOpen(false)}>
          <div className="absolute right-0 top-0 h-full w-full max-w-md bg-white" onClick={e => e.stopPropagation()}>
            <button className="absolute top-3 right-3 text-muted text-sm z-10" onClick={() => setChatOpen(false)}>Cerrar ✕</button>
            <Chat onFilters={onChatFilters} />
          </div>
        </div>
      )}
      <button onClick={() => setChatOpen(true)}
        className="xl:hidden fixed bottom-5 right-5 z-30 bg-brand text-white rounded-full px-4 py-3 shadow-lg text-sm font-medium">
        Preguntar a la IA
      </button>
    </div>
  )
}
