import { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api } from '../api'
import type { ChatMsg, ChatResponse } from '../api'
import { IconReset, IconSend, IconSparkles, IconX } from './Icons'

const SUGGESTED: [string, string][] = [
  ['📊', '¿Cuál es el porcentaje de disponibilidad?'],
  ['📅', '¿Qué días presentan más interrupciones?'],
  ['🕒', '¿En qué horarios se presentan más estados offline?'],
  ['📈', '¿Cómo ha evolucionado la disponibilidad día a día?'],
  ['⏱️', '¿Cuál fue la caída más larga y cuánto duró?'],
  ['⚖️', 'Compara la disponibilidad del 1–5 feb vs 6–11 feb'],
]

const TOOL_LABEL: Record<string, string> = {
  get_availability: 'Disponibilidad',
  get_stores: 'Tiendas visibles',
  get_downtime: 'Caídas',
  get_trends: 'Tendencias',
  compare_periods: 'Comparación',
}

interface UiMsg extends ChatMsg { tools?: string[]; error?: boolean; engine?: string }

export default function Chat({ onFilters, onClose }: { onFilters: (f: NonNullable<ChatResponse['filters']>) => void; onClose?: () => void }) {
  const [msgs, setMsgs] = useState<UiMsg[]>([])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [msgs, loading])

  async function send(text: string) {
    const q = text.trim()
    if (!q || loading) return
    const next: UiMsg[] = [...msgs, { role: 'user', content: q }]
    setMsgs(next)
    setInput('')
    setLoading(true)
    try {
      const history = next.filter(m => !m.error).map(({ role, content }) => ({ role, content }))
      const res = await api.chat(history)
      setMsgs([...next, { role: 'assistant', content: res.answer, tools: res.tool_calls.map(t => t.name), engine: res.engine }])
      if (res.filters) onFilters(res.filters)
    } catch (e) {
      setMsgs([...next, { role: 'assistant', content: `No pude responder en este momento. Intenta de nuevo en unos segundos.\n\n> Detalle: ${(e as Error).message}`, error: true }])
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="flex flex-col h-full bg-white">
      <div className="px-4 py-3.5 border-b border-line flex items-center gap-3">
        <span className="w-10 h-10 rounded-2xl bg-brand text-white grid place-items-center shadow-sm shadow-brand/30"><IconSparkles width={20} height={20} /></span>
        <div className="min-w-0">
          <div className="text-[15px] font-bold leading-tight">Pregúntale a la IA</div>
          <div className="text-xs text-muted flex items-center gap-1.5"><span className="w-1.5 h-1.5 rounded-full bg-ok" />Responde con los datos reales del panel</div>
        </div>
        <div className="ml-auto flex items-center gap-1">
          {msgs.length > 0 && (
            <button className="btn-ghost h-9 px-2.5 text-xs" onClick={() => setMsgs([])} title="Empezar una conversación nueva">
              <IconReset width={14} height={14} />Nueva
            </button>
          )}
          {onClose && (
            <button className="btn-ghost h-9 w-9 px-0 justify-center" onClick={onClose} aria-label="Cerrar chat"><IconX width={18} height={18} /></button>
          )}
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-3 bg-canvas/50">
        {msgs.length === 0 && (
          <div className="space-y-3">
            <div className="rounded-2xl bg-brand-soft p-4">
              <div className="font-bold text-sm">👋 ¡Hola! Pregúntame lo que quieras sobre la disponibilidad.</div>
              <p className="text-[13px] text-muted mt-1 leading-relaxed">
                Escribe como le hablarías a una persona. Si mencionas fechas, los gráficos del panel se ajustan solos a ese período.
              </p>
            </div>
            <div className="text-xs font-semibold text-muted px-1">Prueba con una de estas preguntas:</div>
            {SUGGESTED.map(([icon, q]) => (
              <button key={q} onClick={() => send(q)}
                className="flex w-full items-center gap-3 text-left text-sm px-3 py-2.5 rounded-xl bg-white border border-line hover:border-brand hover:bg-brand-soft hover:-translate-y-px transition">
                <span className="text-base" aria-hidden>{icon}</span>
                <span className="font-medium">{q}</span>
              </button>
            ))}
          </div>
        )}
        {msgs.map((m, i) => (
          <div key={i} className={m.role === 'user' ? 'flex justify-end' : 'flex gap-2'}>
            {m.role === 'assistant' && (
              <span className={`w-7 h-7 shrink-0 rounded-xl grid place-items-center ${m.error ? 'bg-bad-soft text-bad' : 'bg-brand text-white'}`}><IconSparkles width={14} height={14} /></span>
            )}
            <div className={
              m.role === 'user'
                ? 'bg-brand text-white text-sm rounded-2xl rounded-br-md px-3.5 py-2.5 max-w-[85%] shadow-sm'
                : `text-sm rounded-2xl rounded-tl-md px-3.5 py-2.5 border min-w-0 ${m.error ? 'border-bad/30 bg-bad-soft text-bad' : 'border-line bg-white'} md overflow-x-auto`
            }>
              {m.role === 'assistant' ? <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown> : m.content}
              {m.tools && m.tools.length > 0 && (
                <div className="mt-2 pt-2 border-t border-line flex flex-wrap items-center gap-1">
                  <span className="text-[10px] text-muted mr-0.5">Consultó:</span>
                  {m.tools.map((t, j) => (
                    <span key={j} title={`${t}()`} className="text-[10px] font-semibold bg-canvas text-muted px-1.5 py-0.5 rounded-md">{TOOL_LABEL[t] ?? t}</span>
                  ))}
                  {m.engine && <span className="text-[10px] text-muted px-1">· {m.engine === 'local' ? 'analista local' : m.engine.replace(/^llm:/, '')}</span>}
                </div>
              )}
            </div>
          </div>
        ))}
        {loading && (
          <div className="flex items-center gap-2">
            <span className="w-7 h-7 rounded-xl bg-brand text-white grid place-items-center"><IconSparkles width={14} height={14} /></span>
            <div className="flex items-center gap-2 text-sm text-muted bg-white border border-line rounded-2xl px-3.5 py-2.5">
              <span className="flex gap-1">
                {[0, 1, 2].map(i => <span key={i} className="w-1.5 h-1.5 rounded-full bg-brand animate-bounce" style={{ animationDelay: `${i * 120}ms` }} />)}
              </span>
              Revisando los datos…
            </div>
          </div>
        )}
        <div ref={endRef} />
      </div>

      <form className="p-3 border-t border-line flex gap-2 bg-white" onSubmit={e => { e.preventDefault(); send(input) }}>
        <input value={input} onChange={e => setInput(e.target.value)} maxLength={1000} placeholder="Ej.: ¿qué pasó el 10 de febrero?"
          aria-label="Tu pregunta" className="field flex-1 min-w-0 h-11" />
        <button disabled={loading || !input.trim()} className="btn-primary h-11 px-4" aria-label="Enviar pregunta">
          <IconSend width={18} height={18} /><span className="hidden sm:inline">Enviar</span>
        </button>
      </form>
    </div>
  )
}
