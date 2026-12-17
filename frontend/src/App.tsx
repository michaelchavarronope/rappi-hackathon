import { useCallback, useEffect, useState } from 'react'
import type { ReactNode, SVGProps } from 'react'
import { api, fmtCompact, fmtDuration, fmtInt, fmtLocal } from './api'
import type { EventsPage, Filters, Meta, StateFilter, Summary, TopPeriods, Trends } from './api'
import { AvailabilityByDay, Empty, EvolutionChart, HourOfDayChart, StateDonut, TopPeriodsChart } from './components/Charts'
import Chat from './components/Chat'
import {
  IconAlert, IconBars, IconCalendar, IconChart, IconCheck, IconClock, IconFilter, IconHome, IconInfo,
  IconList, IconPie, IconReset, IconSparkles, IconStore, IconTrophy,
} from './components/Icons'

type Icon = (p: SVGProps<SVGSVGElement>) => ReactNode

const NAV: { id: string; label: string; icon: Icon }[] = [
  { id: 'resumen', label: 'Resumen', icon: IconHome },
  { id: 'tendencias', label: 'Tendencias', icon: IconChart },
  { id: 'interrupciones', label: 'Días con más caídas', icon: IconTrophy },
  { id: 'eventos', label: 'Historial de caídas', icon: IconList },
  { id: 'metodologia', label: 'Cómo leer el panel', icon: IconInfo },
]

const STATE_LABEL: Record<StateFilter, string> = {
  all: 'Todo el tiempo',
  online: 'Solo funcionando normal',
  degraded: 'Solo durante caídas',
}

const fmtDay = (iso: string) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString('es-CO', { day: 'numeric', month: 'short' })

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

function Panel({ id, title, subtitle, icon: I, children, right, className = '' }:
  { id?: string; title: string; subtitle?: string; icon?: Icon; children: ReactNode; right?: ReactNode; className?: string }) {
  return (
    <section id={id} className={`card p-4 sm:p-5 scroll-mt-28 ${className}`}>
      <div className="flex flex-wrap items-start gap-3 mb-4">
        <div className="flex items-start gap-3 flex-1 min-w-[240px]">
          {I && <span className="w-9 h-9 shrink-0 rounded-xl bg-brand-soft text-brand grid place-items-center"><I width={18} height={18} /></span>}
          <div className="min-w-0">
            <h2 className="text-[15px] font-bold leading-tight">{title}</h2>
            {subtitle && <p className="text-[13px] text-muted mt-0.5 leading-snug">{subtitle}</p>}
          </div>
        </div>
        {right && <div className="max-w-full overflow-x-auto no-scrollbar">{right}</div>}
      </div>
      {children}
    </section>
  )
}

function ErrorBox({ message, h }: { message: string; h: string }) {
  return (
    <div className={`${h} rounded-xl bg-bad-soft text-bad flex flex-col items-center justify-center gap-2 text-center p-4`}>
      <IconAlert />
      <div className="text-sm font-semibold">No pudimos cargar esta sección</div>
      <div className="text-xs opacity-80">{message}</div>
      <button onClick={() => window.location.reload()} className="mt-1 text-xs font-semibold underline underline-offset-2">Reintentar</button>
    </div>
  )
}

function Loader({ error, loading, children, h = 'h-60' }: { error: string | null; loading: boolean; children: ReactNode; h?: string }) {
  if (error) return <ErrorBox message={error} h={h} />
  if (loading) return <div className={`${h} rounded-xl bg-gradient-to-r from-canvas via-white to-canvas bg-[length:200%_100%] animate-pulse`} />
  return <>{children}</>
}

function Kpi({ label, value, hint, tone, icon: I, chip }:
  { label: string; value: string; hint?: string; tone?: 'ok' | 'bad'; icon: Icon; chip?: { text: string; tone: 'ok' | 'bad' } }) {
  const badge = tone === 'ok' ? 'bg-ok-soft text-ok' : tone === 'bad' ? 'bg-bad-soft text-bad' : 'bg-brand-soft text-brand'
  return (
    <div className="card p-3.5 sm:p-5 flex flex-col gap-2.5 sm:gap-3">
      <div className="flex items-center gap-2.5">
        <span className={`w-9 h-9 rounded-xl grid place-items-center ${badge}`}><I width={18} height={18} /></span>
        <span className="text-xs sm:text-[13px] font-semibold text-muted leading-tight">{label}</span>
      </div>
      <div className="text-2xl sm:text-3xl font-extrabold tabular-nums tracking-tight leading-none">{value}</div>
      {chip && (
        <span className={`self-start text-[11px] font-semibold px-2 py-0.5 rounded-full ${chip.tone === 'ok' ? 'bg-ok-soft text-ok' : 'bg-bad-soft text-bad'}`}>{chip.text}</span>
      )}
      {hint && <div className="text-xs text-muted leading-snug">{hint}</div>}
    </div>
  )
}

function Seg<T extends string>({ value, options, onChange, label }: { value: T; options: [T, string][]; onChange: (v: T) => void; label?: string }) {
  return (
    <div className="inline-flex items-center gap-2">
      {label && <span className="text-xs text-muted font-medium">{label}</span>}
      <div className="inline-flex rounded-xl border border-line p-1 bg-canvas text-xs" role="tablist">
        {options.map(([v, l]) => (
          <button key={v} onClick={() => onChange(v)} role="tab" aria-selected={value === v}
            className={`px-3 py-1.5 rounded-lg font-semibold transition ${value === v ? 'bg-white shadow-sm text-ink' : 'text-muted hover:text-ink'}`}>{l}</button>
        ))}
      </div>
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
  const isDefault = !!(filters && meta.data && filters.start_date === meta.data.min_date && filters.end_date === meta.data.max_date && filters.state === 'all')

  const onChatFilters = useCallback((f: { start_date?: string; end_date?: string; state?: StateFilter }) => {
    const clean: Partial<Filters> = {}
    if (f.start_date) clean.start_date = f.start_date
    if (f.end_date) clean.end_date = f.end_date
    if (f.state) clean.state = f.state
    if (Object.keys(clean).length) {
      setFilters(prev => (prev ? { ...prev, ...clean } : prev))
      setEvPage(1)
      setSynced(true)
      setTimeout(() => setSynced(false), 3500)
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
  const periodText = filters ? (filters.start_date === filters.end_date ? fmtDay(filters.start_date) : `${fmtDay(filters.start_date)} – ${fmtDay(filters.end_date)}`) : ''

  return (
    <div className="min-h-screen flex">
      {/* Navegación lateral (escritorio) */}
      <aside className="hidden lg:flex w-60 shrink-0 flex-col bg-white border-r border-line sticky top-0 h-screen">
        <div className="px-5 py-5">
          <div className="flex items-center gap-2.5">
            <span className="w-10 h-10 rounded-2xl bg-brand text-white grid place-items-center shadow-sm"><IconStore width={20} height={20} /></span>
            <div>
              <div className="font-extrabold leading-tight">Disponibilidad</div>
              <div className="text-xs text-muted">Panel de tiendas con IA</div>
            </div>
          </div>
        </div>
        <nav className="px-3 space-y-1 text-sm" aria-label="Secciones">
          {NAV.map(({ id, label, icon: I }) => (
            <a key={id} href={`#${id}`} className="flex items-center gap-3 px-3 py-2.5 rounded-xl text-muted font-medium hover:bg-brand-soft hover:text-brand transition">
              <I width={18} height={18} />{label}
            </a>
          ))}
          <button onClick={() => setChatOpen(true)} className="xl:hidden w-full flex items-center gap-3 px-3 py-2.5 rounded-xl text-muted font-medium hover:bg-brand-soft hover:text-brand transition">
            <IconSparkles width={18} height={18} />Preguntar a la IA
          </button>
        </nav>
        <div className="mt-auto m-3 p-3 rounded-xl bg-canvas text-xs text-muted leading-relaxed">
          {meta.data
            ? <>Datos reales: <b className="text-ink">{fmtInt(meta.data.samples)}</b> mediciones de <b className="text-ink">{meta.data.files_ok}</b> archivos, del {fmtDay(meta.data.min_date)} al {fmtDay(meta.data.max_date)} de 2026.</>
            : 'Conectando con los datos…'}
        </div>
      </aside>

      <main className="flex-1 min-w-0">
        {/* Barra superior móvil */}
        <div className="lg:hidden sticky top-0 z-30 bg-white/95 backdrop-blur border-b border-line">
          <div className="px-4 pt-3 flex items-center gap-2.5">
            <span className="w-8 h-8 rounded-xl bg-brand text-white grid place-items-center"><IconStore width={16} height={16} /></span>
            <div className="font-extrabold">Disponibilidad</div>
          </div>
          <nav className="px-4 py-2 flex gap-2 overflow-x-auto no-scrollbar" aria-label="Secciones">
            {NAV.map(({ id, label, icon: I }) => (
              <a key={id} href={`#${id}`} className="shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-canvas text-xs font-semibold text-muted">
                <I width={14} height={14} />{label}
              </a>
            ))}
          </nav>
        </div>

        <div className="p-4 sm:p-6 space-y-5 max-w-[1500px]">
          {/* Encabezado */}
          <header className="space-y-1">
            <h1 className="text-2xl sm:text-[28px] font-extrabold tracking-tight">¿Cómo estuvo la disponibilidad de las tiendas?</h1>
            <p className="text-sm text-muted max-w-3xl">
              Cuántas tiendas estuvieron visibles para los usuarios en la app y cuándo hubo caídas. Elige un período o pregúntale a la IA en lenguaje natural.
            </p>
          </header>

          {/* Filtros */}
          {filters && meta.data && (
            <div className={`card p-4 2xl:sticky 2xl:top-3 z-20 transition ${synced ? 'ring-4 ring-brand/30 border-brand' : ''}`}>
              <div className="flex flex-wrap items-end gap-3">
                <div className="flex items-center gap-2 mr-1 self-center w-full sm:w-auto">
                  <span className="w-9 h-9 rounded-xl bg-brand-soft text-brand grid place-items-center"><IconFilter width={18} height={18} /></span>
                  <div>
                    <div className="text-sm font-bold leading-tight">Filtrar datos</div>
                    <div className="text-xs text-muted">Todo el panel se actualiza</div>
                  </div>
                </div>
                <label className="flex flex-col gap-1 flex-1 min-w-[140px] sm:flex-none">
                  <span className="text-xs font-semibold text-muted inline-flex items-center gap-1"><IconCalendar width={13} height={13} />Desde</span>
                  <input type="date" value={filters.start_date} min={meta.data.min_date} max={filters.end_date}
                    onChange={e => e.target.value && update({ start_date: e.target.value })} className="field w-full" />
                </label>
                <label className="flex flex-col gap-1 flex-1 min-w-[140px] sm:flex-none">
                  <span className="text-xs font-semibold text-muted inline-flex items-center gap-1"><IconCalendar width={13} height={13} />Hasta</span>
                  <input type="date" value={filters.end_date} min={filters.start_date} max={meta.data.max_date}
                    onChange={e => e.target.value && update({ end_date: e.target.value })} className="field w-full" />
                </label>
                <label className="flex flex-col gap-1 flex-1 min-w-[140px] sm:flex-none">
                  <span className="text-xs font-semibold text-muted">Mostrar</span>
                  <select value={filters.state} onChange={e => update({ state: e.target.value as StateFilter })} className="field w-full pr-8">
                    {(Object.keys(STATE_LABEL) as StateFilter[]).map(k => <option key={k} value={k}>{STATE_LABEL[k]}</option>)}
                  </select>
                </label>
                <label className="flex flex-col gap-1 flex-1 min-w-[140px] sm:flex-none" title="Los archivos de origen no traen el detalle de cada tienda">
                  <span className="text-xs font-semibold text-muted inline-flex items-center gap-1"><IconStore width={13} height={13} />Tienda</span>
                  <select disabled className="field w-full bg-canvas text-muted cursor-not-allowed">
                    <option>Todas (sin detalle por tienda)</option>
                  </select>
                </label>
                {!isDefault && (
                  <button onClick={reset} className="btn-ghost"><IconReset width={16} height={16} />Ver todo el período</button>
                )}
              </div>
              {synced && (
                <div className="mt-3 flex items-center gap-2 text-xs font-semibold text-brand">
                  <IconSparkles width={14} height={14} />La IA ajustó los filtros a {periodText} según tu pregunta.
                </div>
              )}
            </div>
          )}

          {meta.error && (
            <div className="card p-6 flex items-start gap-3">
              <span className="w-10 h-10 rounded-xl bg-bad-soft text-bad grid place-items-center shrink-0"><IconAlert /></span>
              <div>
                <div className="font-bold">No pudimos conectarnos con los datos</div>
                <div className="text-sm text-muted mt-0.5">Revisa tu conexión e inténtalo de nuevo. ({meta.error})</div>
                <button onClick={() => window.location.reload()} className="btn-primary mt-3">Reintentar</button>
              </div>
            </div>
          )}

          {/* KPIs */}
          <section id="resumen" className="scroll-mt-28" aria-label="Resumen">
            <div className="flex items-baseline justify-between mb-3">
              <h2 className="text-lg font-extrabold">Resumen {periodText && <span className="text-muted font-semibold text-sm">· {periodText}</span>}</h2>
            </div>
            <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,155px),1fr))] gap-3 sm:gap-4">
              {summary.error ? (
                <div className="col-span-full"><ErrorBox message={summary.error} h="h-32" /></div>
              ) : summary.loading && !s ? (
                [0, 1, 2, 3].map(i => <div key={i} className="card h-40 animate-pulse" />)
              ) : (
                <>
                  <Kpi icon={IconCheck} label="Disponibilidad" value={s?.availability_pct != null ? `${s.availability_pct.toFixed(2)} %` : '—'}
                    tone={s?.availability_pct != null && s.availability_pct < 99.5 ? 'bad' : 'ok'}
                    hint="Porcentaje del tiempo en que las tiendas estuvieron funcionando sin caídas." />
                  <Kpi icon={IconAlert} label="Caídas detectadas" value={fmtInt(s?.incidents)} tone={s?.incidents ? 'bad' : 'ok'}
                    chip={s ? (s.incidents ? { text: `La más grande: ${fmtCompact(s.max_stores_lost)} tiendas`, tone: 'bad' } : { text: 'Sin caídas', tone: 'ok' }) : undefined}
                    hint="Bajadas bruscas en la cantidad de tiendas visibles." />
                  <Kpi icon={IconClock} label="Tiempo con caídas" value={fmtDuration(s?.downtime_seconds)}
                    hint={s?.avg_incident_duration_s != null ? `Cada caída duró en promedio ${fmtDuration(Math.round(s.avg_incident_duration_s))}.` : 'No hubo caídas en este período.'} />
                  <Kpi icon={IconStore} label="Máximo de tiendas visibles" value={fmtCompact(s?.peak_visible_stores)}
                    hint={s ? `En promedio ${fmtCompact(s.avg_visible_stores)}. Última medición: ${fmtCompact(s.latest?.visible_stores)} (${fmtLocal(s.latest?.ts)}).` : undefined} />
                </>
              )}
            </div>
          </section>

          {/* Tendencias */}
          <div id="tendencias" className="grid grid-cols-1 2xl:grid-cols-3 gap-4 scroll-mt-28">
            <Panel icon={IconChart} title="Tiendas visibles a lo largo del tiempo"
              subtitle="Cada punto es el promedio de una hora. Las barras rojas marcan las horas en que hubo una caída." className="2xl:col-span-2">
              <Loader error={hourly.error} loading={hourly.loading}><EvolutionChart data={hourly.data?.series ?? []} /></Loader>
            </Panel>
            <Panel icon={IconPie} title="Tiempo funcionando vs. con caídas" subtitle="Qué parte del tiempo hubo problemas.">
              <Loader error={summary.error} loading={summary.loading} h="h-44"><StateDonut data={s?.state_distribution ?? []} /></Loader>
              {s && (
                <p className="text-xs text-muted mt-3 leading-relaxed">
                  {fmtInt(s.degraded_samples)} de {fmtInt(s.samples)} mediciones fueron tomadas durante una caída.
                </p>
              )}
            </Panel>
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
            <Panel icon={IconBars} title="Disponibilidad por día" subtitle="Verde: día sin caídas. Rojo: día con al menos una caída.">
              <Loader error={daily.error} loading={daily.loading}><AvailabilityByDay data={daily.data?.series ?? []} /></Loader>
            </Panel>
            <Panel icon={IconClock} title="¿A qué hora ocurren las caídas?" subtitle="Suma de todos los días, por hora (hora de Colombia).">
              <Loader error={hourly.error} loading={hourly.loading}><HourOfDayChart data={hourly.data?.hour_of_day ?? []} /></Loader>
            </Panel>
          </div>

          {/* Ranking */}
          <Panel id="interrupciones" icon={IconTrophy} title={topBy === 'day' ? 'Días con más caídas' : 'Horas con más caídas'}
            subtitle="Los momentos con mayor impacto. Pasa el cursor sobre una barra para ver el detalle."
            right={
              <div className="flex flex-wrap gap-2">
                <Seg value={topBy} onChange={setTopBy} options={[['day', 'Por día'], ['hour', 'Por hora']]} />
                <Seg label="Ordenar por" value={topOrder} onChange={setTopOrder} options={[['stores_lost', 'Tiendas afectadas'], ['downtime', 'Duración'], ['incidents', 'Cantidad']]} />
              </div>
            }>
            <Loader error={top.error} loading={top.loading} h="h-40"><TopPeriodsChart data={top.data?.items ?? []} by={topBy} /></Loader>
          </Panel>

          {/* Eventos */}
          <Panel id="eventos" icon={IconList} title="Historial de caídas" subtitle="Cada caída detectada, cuándo empezó, cuánto duró y cuántas tiendas dejaron de verse."
            right={<Seg value={evSort} onChange={v => { setEvSort(v); setEvPage(1) }} options={[['recent', 'Recientes'], ['drop', 'Más graves'], ['duration', 'Más largas']]} />}>
            <Loader error={events.error} loading={events.loading} h="h-40">
              {events.data && events.data.items.length ? (
                <>
                  {/* Pantallas anchas: tabla */}
                  <div className="hidden 2xl:block overflow-x-auto">
                    <table className="w-full text-sm">
                      <thead>
                        <tr className="text-left text-xs text-muted border-b border-line">
                          <th className="py-2.5 pr-3 font-semibold">Empezó</th><th className="pr-3 font-semibold">Terminó</th>
                          <th className="pr-3 font-semibold text-right">Duración</th><th className="pr-3 font-semibold text-right">Tiendas antes</th>
                          <th className="pr-3 font-semibold text-right">Punto más bajo</th><th className="pr-3 font-semibold text-right">Tiendas afectadas</th>
                          <th className="pr-3 font-semibold text-right">Caída</th><th className="font-semibold">Estado</th>
                        </tr>
                      </thead>
                      <tbody>
                        {events.data.items.map(e => (
                          <tr key={e.id} className="border-b border-line/70 last:border-0 hover:bg-canvas/60">
                            <td className="py-3 pr-3 whitespace-nowrap font-medium">{fmtLocal(e.start_ts)}</td>
                            <td className="pr-3 whitespace-nowrap text-muted">{fmtLocal(e.end_ts)}</td>
                            <td className="pr-3 text-right tabular-nums whitespace-nowrap">{fmtDuration(e.duration_s)}</td>
                            <td className="pr-3 text-right tabular-nums">{fmtInt(e.baseline)}</td>
                            <td className="pr-3 text-right tabular-nums">{fmtInt(e.min_value)}</td>
                            <td className="pr-3 text-right tabular-nums font-semibold">{fmtInt(e.stores_lost)}</td>
                            <td className="pr-3 text-right"><span className={`px-2 py-0.5 rounded-full text-xs font-bold ${e.drop_pct >= 40 ? 'bg-bad-soft text-bad' : 'bg-warn-soft text-warn'}`}>−{e.drop_pct}%</span></td>
                            <td className="text-xs font-semibold">{e.recovered ? <span className="inline-flex items-center gap-1 text-ok"><IconCheck width={14} height={14} />Recuperado</span> : <span className="text-bad">Sin recuperar</span>}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {/* Pantallas medianas y móvil: tarjetas */}
                  <ul className="2xl:hidden grid sm:grid-cols-2 gap-2.5">
                    {events.data.items.map(e => (
                      <li key={e.id} className="rounded-xl border border-line p-3">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-sm">{fmtLocal(e.start_ts)}</span>
                          <span className={`px-2 py-0.5 rounded-full text-xs font-bold ${e.drop_pct >= 40 ? 'bg-bad-soft text-bad' : 'bg-warn-soft text-warn'}`}>−{e.drop_pct}%</span>
                        </div>
                        <div className="mt-2 grid grid-cols-2 gap-y-1 text-xs">
                          <span className="text-muted">Duración</span><span className="text-right font-medium">{fmtDuration(e.duration_s)}</span>
                          <span className="text-muted">Tiendas afectadas</span><span className="text-right font-medium">{fmtInt(e.stores_lost)}</span>
                          <span className="text-muted">Estado</span><span className={`text-right font-semibold ${e.recovered ? 'text-ok' : 'text-bad'}`}>{e.recovered ? 'Recuperado' : 'Sin recuperar'}</span>
                        </div>
                      </li>
                    ))}
                  </ul>
                  <div className="flex flex-wrap items-center justify-between gap-2 mt-4 text-xs text-muted">
                    <span>{events.data.total} {events.data.total === 1 ? 'caída' : 'caídas'} · página {evPage} de {pages}</span>
                    <div className="flex gap-2">
                      <button disabled={evPage <= 1} onClick={() => setEvPage(p => p - 1)} className="h-9 px-3 rounded-xl border border-line font-semibold text-ink bg-white hover:bg-canvas disabled:opacity-40">← Anterior</button>
                      <button disabled={evPage >= pages} onClick={() => setEvPage(p => p + 1)} className="h-9 px-3 rounded-xl border border-line font-semibold text-ink bg-white hover:bg-canvas disabled:opacity-40">Siguiente →</button>
                    </div>
                  </div>
                </>
              ) : <Empty text="¡Buenas noticias! No hubo caídas en el período seleccionado." good />}
            </Loader>
          </Panel>

          {/* Metodología */}
          <Panel id="metodologia" icon={IconInfo} title="Cómo leer este panel" subtitle="Qué significa cada indicador y de dónde salen los datos.">
            <div className="grid sm:grid-cols-2 2xl:grid-cols-4 gap-3 text-[13px] leading-relaxed">
              {[
                ['Tiendas visibles', 'Cantidad total de tiendas que los usuarios podían ver en la app, medida cada 10 segundos.'],
                ['Caída', 'Cuando las tiendas visibles bajan 10 % o más frente a los 5 minutos anteriores. Termina cuando se recupera el 95 % del nivel previo.'],
                ['Disponibilidad', 'Porcentaje del tiempo medido en que no hubo ninguna caída activa.'],
                ['Horario sin datos', 'Entre ~00:06 y ~06:11 no hay mediciones; ese tiempo no cuenta ni como disponible ni como caída.'],
              ].map(([t, d]) => (
                <div key={t} className="rounded-xl bg-canvas p-3.5">
                  <div className="font-bold text-ink mb-1">{t}</div>
                  <div className="text-muted">{d}</div>
                </div>
              ))}
            </div>
            <p className="text-xs text-muted mt-4 leading-relaxed">
              Fuente: 201 archivos CSV de monitoreo (69.128 mediciones → 67.141 tras quitar 1.987 repetidas). Los datos muestran el total de tiendas, no el detalle de cada tienda,
              por eso los rankings son por día u hora.
            </p>
          </Panel>
        </div>
      </main>

      {/* Chat: fijo en pantallas grandes, panel deslizable en el resto */}
      <aside className="hidden xl:flex w-[390px] shrink-0 border-l border-line bg-white sticky top-0 h-screen flex-col">
        <Chat onFilters={onChatFilters} />
      </aside>
      {chatOpen && (
        <div className="xl:hidden fixed inset-0 z-40 bg-black/40" onClick={() => setChatOpen(false)}>
          <div className="absolute right-0 top-0 h-full w-full max-w-md bg-white shadow-2xl flex flex-col" onClick={e => e.stopPropagation()}>
            <Chat onFilters={onChatFilters} onClose={() => setChatOpen(false)} />
          </div>
        </div>
      )}
      {!chatOpen && (
        <button onClick={() => setChatOpen(true)}
          className="xl:hidden fixed bottom-5 right-5 z-30 btn-primary h-12 px-5 rounded-full shadow-lg shadow-brand/30">
          <IconSparkles width={18} height={18} />Pregúntale a la IA
        </button>
      )}
    </div>
  )
}
