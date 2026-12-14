/**
 * Trecompi Studio: terminal do Linux local (Android).
 *
 * O desenho do pyxtermjs: o xterm.js na tela e um bash num pseudo-terminal
 * do outro lado (src-tauri/src/proot_terminal.rs). A ponte é o IPC do app
 * (`term_open` com um Channel, `term_write`, `term_resize`, `term_close`),
 * não um servidor: no celular qualquer app poderia abrir um terminal servido
 * em 127.0.0.1, como o do gotty ou do pyxtermjs.
 *
 * O teclado do Android não tem Esc, Tab, Ctrl nem setas: a barra embaixo
 * manda essas teclas. Ctrl fica armado para a próxima tecla digitada.
 * Tab e Esc vão para o shell, então num teclado físico F6 tira o foco do
 * terminal e leva ao botão Fechar.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import './TrecompiTerminal.css'

type TermMessage = { type: 'output'; data: string } | { type: 'exit'; code: number | null; note: string | null }

interface Props {
  onClose: () => void
  /** Pasta onde o shell abre, um caminho do Linux. Sem ela: /workspace. */
  cwd?: string
}

/** Teclas que o teclado do Android não tem. */
const KEYS: { label: string; name: string; data: string }[] = [
  { label: 'Esc', name: 'Escape', data: '\x1b' },
  { label: 'Tab', name: 'Tab', data: '\t' },
  { label: '↑', name: 'Seta para cima', data: '\x1b[A' },
  { label: '↓', name: 'Seta para baixo', data: '\x1b[B' },
  { label: '←', name: 'Seta para a esquerda', data: '\x1b[D' },
  { label: '→', name: 'Seta para a direita', data: '\x1b[C' },
  { label: '^C', name: 'Control C, interromper', data: '\x03' },
  { label: '^D', name: 'Control D, fim da entrada', data: '\x04' },
  { label: '|', name: 'Barra vertical', data: '|' },
  { label: '~', name: 'Til', data: '~' },
  { label: '/', name: 'Barra', data: '/' },
  { label: '-', name: 'Hífen', data: '-' },
]

async function call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<T>(cmd, args)
}

function fromBase64(data: string): Uint8Array {
  const raw = atob(data)
  const out = new Uint8Array(raw.length)
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i)
  return out
}

/** Ctrl + letra: o código de controle que o terminal espera (Ctrl+C = 0x03). */
export function withCtrl(data: string): string {
  if (data.length !== 1) return data
  const c = data.toUpperCase().charCodeAt(0)
  if (c >= 64 && c <= 95) return String.fromCharCode(c - 64)
  return data
}

export function TrecompiTerminal({ onClose, cwd }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const closeButton = useRef<HTMLButtonElement>(null)
  const term = useRef<Terminal | null>(null)
  const id = useRef('')
  const ctrlArmed = useRef(false)
  const [ctrl, setCtrl] = useState(false)
  const [state, setState] = useState<'opening' | 'open' | 'ended'>('opening')
  const [status, setStatus] = useState('Abrindo o terminal…')
  const [round, setRound] = useState(0)

  const send = useCallback((data: string) => {
    if (!id.current) return
    void call('term_write', { id: id.current, data }).catch(() => undefined)
  }, [])

  useEffect(() => {
    const el = host.current
    if (!el) return
    const t = new Terminal({
      cursorBlink: true,
      fontSize: 13,
      fontFamily: 'ui-monospace, "DejaVu Sans Mono", "Roboto Mono", monospace',
      scrollback: 5000,
      convertEol: false,
      screenReaderMode: true,
      theme: { background: '#0d1117', foreground: '#e6edf3', cursor: '#e6edf3' },
    })
    const fit = new FitAddon()
    t.loadAddon(fit)
    t.open(el)
    fit.fit()
    term.current = t
    const me = `term-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`
    id.current = me
    let alive = true

    t.attachCustomKeyEventHandler((e) => {
      if (e.key !== 'F6') return true
      if (e.type === 'keydown') closeButton.current?.focus()
      return false
    })

    const input = t.onData((data) => {
      if (ctrlArmed.current) {
        ctrlArmed.current = false
        setCtrl(false)
        send(withCtrl(data))
      } else {
        send(data)
      }
    })

    const open = async () => {
      const { Channel } = await import('@tauri-apps/api/core')
      const channel = new Channel<TermMessage>()
      channel.onmessage = (m) => {
        if (!alive) return
        if (m.type === 'output') {
          t.write(fromBase64(m.data))
        } else {
          const why = m.note ? ` ${m.note}` : ''
          t.write(`\r\n[o shell terminou${m.code !== null ? ` com código ${m.code}` : ''}.${why}]\r\n`)
          setState('ended')
          setStatus(m.note ?? 'O shell terminou.')
        }
      }
      await call('term_open', { id: me, cols: t.cols, rows: t.rows, cwd: cwd ?? null, onEvent: channel })
      if (!alive) {
        void call('term_close', { id: me }).catch(() => undefined)
        return
      }
      setState('open')
      setStatus('')
      t.focus()
    }
    open().catch((err: unknown) => {
      if (!alive) return
      const text = err instanceof Error ? err.message : String(err)
      t.write(`\r\n[não foi possível abrir o terminal: ${text}]\r\n`)
      setState('ended')
      setStatus(text)
    })

    const resize = new ResizeObserver(() => {
      try {
        fit.fit()
      } catch {
        return
      }
      if (id.current) void call('term_resize', { id: id.current, cols: t.cols, rows: t.rows }).catch(() => undefined)
    })
    resize.observe(el)

    return () => {
      alive = false
      resize.disconnect()
      input.dispose()
      void call('term_close', { id: me }).catch(() => undefined)
      id.current = ''
      term.current = null
      t.dispose()
    }
  }, [cwd, round, send])

  const press = (data: string) => {
    if (ctrlArmed.current) {
      ctrlArmed.current = false
      setCtrl(false)
      send(withCtrl(data))
    } else {
      send(data)
    }
    term.current?.focus()
  }

  const toggleCtrl = () => {
    ctrlArmed.current = !ctrlArmed.current
    setCtrl(ctrlArmed.current)
    term.current?.focus()
  }

  return (
    <div className="m-term" role="dialog" aria-modal="true" aria-label="Terminal do Linux local" data-testid="m-trecompi-terminal">
      <div className="m-term-head">
        <span className="m-term-title">Terminal · Debian (PRoot)</span>
        {state === 'ended' ? (
          <button type="button" onClick={() => { setState('opening'); setStatus('Abrindo o terminal…'); setRound((n) => n + 1) }} data-testid="m-trecompi-terminal-again">
            Abrir de novo
          </button>
        ) : null}
        <button type="button" ref={closeButton} onClick={onClose} data-testid="m-trecompi-terminal-close">
          Fechar
        </button>
      </div>
      <div className="m-term-status" role="status" aria-live="polite" data-testid="m-trecompi-terminal-status">
        {status}
      </div>
      <div className="m-term-screen" ref={host} aria-label="Shell; F6 sai do terminal" />
      <div className="m-term-keys" role="toolbar" aria-label="Teclas especiais">
        <button type="button" aria-pressed={ctrl} aria-label="Control: vale para a próxima tecla" className={ctrl ? 'is-on' : ''} onClick={toggleCtrl}>
          Ctrl
        </button>
        {KEYS.map((k) => (
          <button key={k.label} type="button" aria-label={k.name} onClick={() => press(k.data)}>
            {k.label}
          </button>
        ))}
      </div>
    </div>
  )
}

export default TrecompiTerminal
