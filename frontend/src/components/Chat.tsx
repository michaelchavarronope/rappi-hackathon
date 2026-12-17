import { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api } from '../api'
import type { ChatMsg, ChatResponse } from '../api'

const SUGGESTED = [
  '¿Cuál es el porcentaje de disponibilidad?',
  '¿Qué días presentan más interrupciones?',
  '¿En qué horarios se presentan más estados offline?',
  '¿Cómo ha evolucionado la disponibilidad día a día?',
  '¿Cuál fue la caída más larga y cuánto duró?',
  'Compara la disponibilidad del 1–5 feb vs 6–11 feb',
]

interface UiMsg extends ChatMsg { tools?: string[]; error?: boolean; engine?: string }

export default function Chat({ onFilters }: { onFilters: (f: NonNullable<ChatResponse['filters']>) => void }) {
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
      setMsgs([...next, { role: 'assistant', content: `No pude responder: ${(e as Error).message}`, error: true }])
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="flex flex-col h-full">
      <div className="px-4 py-3 border-b border-line flex items-center gap-2">
        <span className="w-7 h-7 rounded-lg bg-brand text-white grid place-items-center text-sm font-bold">AI</span>
        <div>
          <div className="text-sm font-semibold">Analista de disponibilidad</div>
          <div className="text-[11px] text-muted">Interpreta tu pregunta y consulta la base de datos real</div>
        </div>
        {msgs.length > 0 && (
          <button className="ml-auto text-xs text-muted hover:text-ink" onClick={() => setMsgs([])}>Limpiar</button>
        )}
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-3">
        {msgs.length === 0 && (
          <div className="space-y-2">
            <p className="text-sm text-muted">Pregunta en lenguaje natural. Si la pregunta menciona fechas, el dashboard se sincroniza con ese período.</p>
            {SUGGESTED.map(s => (
              <button key={s} onClick={() => send(s)}
                className="block w-full text-left text-sm px-3 py-2 rounded-lg border border-line hover:border-brand hover:bg-brand-soft transition">
                {s}
              </button>
            ))}
          </div>
        )}
        {msgs.map((m, i) => (
          <div key={i} className={m.role === 'user' ? 'flex justify-end' : ''}>
            <div className={
              m.role === 'user'
                ? 'bg-ink text-white text-sm rounded-2xl rounded-br-sm px-3 py-2 max-w-[85%]'
                : `text-sm rounded-2xl rounded-bl-sm px-3 py-2 border ${m.error ? 'border-bad/40 bg-red-50 text-bad' : 'border-line bg-white'} md overflow-x-auto`
            }>
              {m.role === 'assistant' ? <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown> : m.content}
              {m.tools && m.tools.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1">
                  {m.tools.map((t, j) => <span key={j} className="text-[10px] font-mono bg-canvas text-muted px-1.5 py-0.5 rounded">{t}()</span>)}
                  {m.engine && <span className="text-[10px] text-muted px-1.5 py-0.5">· {m.engine === 'local' ? 'analista semántico local' : m.engine}</span>}
                </div>
              )}
            </div>
          </div>
        ))}
        {loading && (
          <div className="flex items-center gap-2 text-sm text-muted">
            <span className="flex gap-1">
              {[0, 1, 2].map(i => <span key={i} className="w-1.5 h-1.5 rounded-full bg-brand animate-bounce" style={{ animationDelay: `${i * 120}ms` }} />)}
            </span>
            Consultando datos…
          </div>
        )}
        <div ref={endRef} />
      </div>

      <form className="p-3 border-t border-line flex gap-2" onSubmit={e => { e.preventDefault(); send(input) }}>
        <input value={input} onChange={e => setInput(e.target.value)} maxLength={1000} placeholder="Ej. ¿Qué pasó el 10 de febrero?"
          className="flex-1 text-sm px-3 py-2 rounded-lg border border-line focus:outline-none focus:border-brand" />
        <button disabled={loading || !input.trim()} className="px-3 py-2 rounded-lg bg-brand text-white text-sm font-medium disabled:opacity-40">Enviar</button>
      </form>
    </div>
  )
}
