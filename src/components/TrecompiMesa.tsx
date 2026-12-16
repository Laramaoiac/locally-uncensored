/**
 * Trecompi Studio: a Mesa, a mesa de recompilação inteira no celular, sem a
 * máquina da nuvem e sem IA.
 *
 * "Abrir arquivo" copia o arquivo escolhido para um trabalho novo em
 * /workspace/mesa no Linux local. "Rodar o motor" passa o arquivo pelo motor
 * da bancada (motor.py): identifica o formato e o motor do jogo, extrai,
 * descompila ou faz o dump, reempacota e assina quando é APK, e escreve um
 * relatório dizendo o que saiu sozinho e o que fica com a pessoa. Cada etapa
 * aparece aqui enquanto roda (evento `trecompi://mesa`).
 *
 * O resultado sai como .zip (ou o APK assinado sozinho) para onde a pessoa
 * escolher, e o terminal abre na pasta do trabalho para continuar à mão.
 *
 * Os botões da bancada (completa, o que falta, complementos) são os mesmos da
 * barra do chat; a conferência automática dos complementos fica só lá.
 */
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { isTauri } from '../api/in-tauri'
import { isAndroid } from '../lib/device-kind'
import { cancelModelImport, on, remoteWatch, type ModelImportProgress } from '../lib/lu-native'
import {
  applyMotorEvent,
  duration,
  logLine,
  MESA_EVENT,
  resultText,
  runBlocker,
  size,
  STEP_TEXT,
  terminalDir,
  type MesaEvent,
  type MesaJob,
  type MesaReport,
  type MesaRun,
  type MesaStatus,
} from '../lib/trecompi/mesa'
import { TrecompiBenchLocal } from './TrecompiBenchLocal'
import { TrecompiFullBench } from './TrecompiFullBench'
import './TrecompiControlBar.css'
import './TrecompiMesa.css'

const TrecompiTerminal = lazy(() => import('./TrecompiTerminal'))

const WATCH_KEY = 'mesa'
/** Uma execução que começou antes de a tela abrir: confere quando acaba. */
const POLL_MS = 5000

export interface TrecompiMesaProps {
  onNotice: (text: string, tone?: 'default' | 'error') => void
}

async function call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<T>(cmd, args)
}

export function TrecompiMesa({ onNotice }: TrecompiMesaProps) {
  const [status, setStatus] = useState<MesaStatus | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [run, setRun] = useState<MesaRun | null>(null)
  const [report, setReport] = useState<MesaReport | null>(null)
  const [completo, setCompleto] = useState(false)
  const [reempacotar, setReempacotar] = useState(true)
  const [importing, setImporting] = useState<ModelImportProgress | null>(null)
  const [busy, setBusy] = useState(false)
  const [saving, setSaving] = useState(false)
  const [armedDelete, setArmedDelete] = useState(false)
  const [terminal, setTerminal] = useState<string | null>(null)
  const [showText, setShowText] = useState(false)
  const [failure, setFailure] = useState('')
  const noticeRef = useRef(onNotice)
  noticeRef.current = onNotice
  const busyRef = useRef(false)
  busyRef.current = busy
  const terminalButton = useRef<HTMLButtonElement>(null)
  const available = isTauri() && isAndroid()

  const refresh = useCallback(async () => {
    try {
      const s = await call<MesaStatus>('mesa_status')
      setStatus(s)
      return s
    } catch {
      return null
    }
  }, [])

  const loadReport = useCallback(async (job: string) => {
    try {
      setReport(await call<MesaReport>('mesa_report', { job }))
    } catch {
      setReport(null)
    }
  }, [])

  useEffect(() => {
    if (!available) return
    void refresh().then((s) => {
      const first = s?.running ?? s?.jobs[0]?.id ?? null
      setSelected((cur) => cur ?? first)
    })
    let alive = true
    let off: (() => void) | undefined
    void import('@tauri-apps/api/event').then(async ({ listen }) => {
      const u = await listen<MesaEvent>(MESA_EVENT, ({ payload }) => {
        if (payload.kind === 'motor') {
          setRun((r) => applyMotorEvent(r && r.job === payload.job ? r : { job: payload.job, kind: null, steps: [], line: '' }, payload.event))
        } else if (payload.kind === 'log') {
          const line = logLine(payload.line)
          setRun((r) => (r && r.job === payload.job ? { ...r, line } : r))
        } else if (!busyRef.current) {
          // Execução que começou antes de a tela abrir: o fim chega só por aqui.
          if (payload.kind === 'finished') noticeRef.current(`Mesa: ${resultText(payload.result)}`)
          else noticeRef.current(`Mesa: ${payload.error}`, 'error')
          void refresh()
        }
      })
      if (alive) off = u
      else u()
    })
    return () => {
      alive = false
      off?.()
    }
  }, [available, refresh])

  useEffect(() => {
    if (!selected) {
      setReport(null)
      return
    }
    setArmedDelete(false)
    setShowText(false)
    void loadReport(selected)
  }, [selected, loadReport])

  const running = status?.running ?? null
  const active = busy || Boolean(running)
  const watching = useRef(false)

  useEffect(() => {
    if (!available || active === watching.current) return
    watching.current = active
    const req = active
      ? remoteWatch(true, 'O motor da Mesa está rodando no Linux local. Pode sair do app: continua.', {
          key: WATCH_KEY,
          title: 'Trecompi: Mesa',
          wake: true,
        })
      : remoteWatch(false, undefined, { key: WATCH_KEY })
    req.catch(() => undefined)
  }, [active, available])

  useEffect(() => {
    if (!running || busy) return
    const timer = window.setInterval(() => {
      void refresh().then((s) => {
        if (s && !s.running && selected) void loadReport(selected)
      })
    }, POLL_MS)
    return () => window.clearInterval(timer)
  }, [running, busy, refresh, selected, loadReport])

  const openFile = async () => {
    const id = `mesa-${Date.now().toString(36)}`
    setFailure('')
    setImporting({ id, fileName: '', receivedBytes: 0, totalBytes: 0 })
    let unlisten: () => void = () => {}
    try {
      unlisten = await on('model-import-progress', (p) => {
        if (p.id === id) setImporting(p)
      })
    } catch {
      // Sem o evento só não há barra de progresso.
    }
    try {
      const job = await call<MesaJob | null>('mesa_import', { id })
      if (job) {
        setSelected(job.id)
        setRun(null)
        onNotice(`${job.name ?? 'Arquivo'} está na Mesa (${size(job.bytes)}). Toque em Rodar o motor.`)
      }
    } catch (e) {
      const text = `Mesa: ${String(e)}`
      setFailure(text)
      onNotice(text, 'error')
    } finally {
      unlisten()
      setImporting(null)
      void refresh()
    }
  }

  const start = async (job: MesaJob) => {
    setBusy(true)
    setFailure('')
    setRun({ job: job.id, kind: null, steps: [], line: '' })
    setReport(null)
    setStatus((s) => (s ? { ...s, running: job.id } : s))
    try {
      const result = await call<string>('mesa_run', { job: job.id, completo, reempacotar })
      onNotice(`${job.name ?? 'Mesa'}: ${resultText(result)}`)
    } catch (e) {
      const text = `Mesa: ${String(e)}`
      setFailure(text)
      onNotice(text, 'error')
    } finally {
      setBusy(false)
      await refresh()
      void loadReport(job.id)
    }
  }

  const cancel = async () => {
    try {
      await call<boolean>('mesa_cancel')
      onNotice('Parando o motor: o relatório sai com o que já terminou.')
    } catch (e) {
      onNotice(`Mesa: ${String(e)}`, 'error')
    }
  }

  const exportZip = async (job: MesaJob) => {
    setSaving(true)
    try {
      const where = await call<string | null>('mesa_export', { job: job.id })
      if (where) onNotice('Resultado salvo como .zip.')
    } catch (e) {
      onNotice(`Mesa: ${String(e)}`, 'error')
    } finally {
      setSaving(false)
    }
  }

  const saveFile = async (job: MesaJob, path: string, name: string) => {
    setSaving(true)
    try {
      const where = await call<string | null>('mesa_save_file', { job: job.id, path })
      if (where) onNotice(`${name} salvo.`)
    } catch (e) {
      onNotice(`Mesa: ${String(e)}`, 'error')
    } finally {
      setSaving(false)
    }
  }

  const remove = async (job: MesaJob) => {
    if (!armedDelete) {
      setArmedDelete(true)
      return
    }
    setArmedDelete(false)
    try {
      await call('mesa_delete', { job: job.id })
      setSelected(null)
      setRun(null)
      const s = await refresh()
      setSelected(s?.jobs[0]?.id ?? null)
    } catch (e) {
      onNotice(`Mesa: ${String(e)}`, 'error')
    }
  }

  if (!available) {
    return (
      <div className="m-tcb m-mesa" data-testid="m-mesa">
        <p className="m-mesa-note">A Mesa usa o Linux local do Trecompi Studio no Android. Abra o app no celular.</p>
      </div>
    )
  }

  const job = status?.jobs.find((j) => j.id === selected) ?? null
  const jobRunning = Boolean(job && running === job.id)
  const shownRun = run && job && run.job === job.id && (jobRunning || busy) ? run : null
  const blocker = job ? runBlocker(status, job) : null
  const data = report?.data ?? null

  return (
    <div className="m-tcb m-mesa" data-testid="m-mesa">
      <section className="m-mesa-block" aria-label="Linux local e bancada">
        <div className="m-tcb-row">
          <span className="m-mesa-state" data-testid="m-mesa-linux">
            {!status
              ? 'Conferindo o Linux local…'
              : !status.ready
                ? 'Linux local sendo preparado'
                : status.blocked
                  ? 'Complementos sendo instalados'
                  : `Linux local pronto · motor revisão ${status.motorInstalled ?? status.motorBundled}`}
          </span>
          <button
            type="button"
            ref={terminalButton}
            onClick={() => setTerminal('/workspace/mesa')}
            disabled={!status?.ready}
            title="Abre o bash do Linux local na pasta da Mesa"
            data-testid="m-mesa-terminal"
          >
            Terminal
          </button>
        </div>
        <TrecompiFullBench onNotice={onNotice} show autoUpdate={false} />
        <TrecompiBenchLocal onNotice={onNotice} show />
      </section>

      {terminal ? (
        <Suspense fallback={<div className="m-tcb-line">Abrindo o terminal…</div>}>
          <TrecompiTerminal
            cwd={terminal}
            onClose={() => {
              setTerminal(null)
              requestAnimationFrame(() => terminalButton.current?.focus())
            }}
          />
        </Suspense>
      ) : null}

      <section className="m-mesa-block" aria-label="Arquivos na Mesa">
        <div className="m-tcb-row">
          {importing ? (
            <>
              <span className="m-tcb-line" data-testid="m-mesa-importing">
                {importing.totalBytes > 0
                  ? `Copiando ${importing.fileName}: ${Math.floor((importing.receivedBytes * 100) / importing.totalBytes)}%`
                  : importing.fileName
                    ? `Copiando ${importing.fileName}: ${size(importing.receivedBytes)}`
                    : 'Escolha o arquivo…'}
              </span>
              <button type="button" onClick={() => void cancelModelImport()} data-testid="m-mesa-import-cancel">
                Cancelar
              </button>
            </>
          ) : (
            <button
              type="button"
              className="m-tcb-bench m-mesa-primary"
              onClick={() => void openFile()}
              disabled={!status?.ready}
              title="Copia um APK, jogo, executável, pacote ou pasta compactada para a Mesa"
              data-testid="m-mesa-open"
            >
              Abrir arquivo
            </button>
          )}
          {status?.freeMib != null ? <span className="m-mesa-muted">{size(status.freeMib * 2 ** 20)} livres</span> : null}
        </div>

        {status && status.jobs.length > 0 ? (
          <ul className="m-mesa-jobs" data-testid="m-mesa-jobs">
            {status.jobs.map((j) => (
              <li key={j.id}>
                <button
                  type="button"
                  className={`m-mesa-job${j.id === selected ? ' is-on' : ''}`}
                  aria-pressed={j.id === selected}
                  onClick={() => setSelected(j.id)}
                  data-testid={`m-mesa-job-${j.id}`}
                >
                  <span className="m-mesa-job-name">{j.name ?? 'cópia incompleta'}</span>
                  <span className="m-mesa-muted">
                    {running === j.id ? 'rodando' : resultText(j.result)}
                    {j.engine ? ` · ${j.engine}` : j.kindName ? ` · ${j.kindName}` : ''}
                    {j.bytes ? ` · ${size(j.bytes)}` : ''}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        ) : status ? (
          <p className="m-mesa-note" data-testid="m-mesa-empty">
            Nenhum arquivo ainda. Abra um APK, XAPK, IPA, jogo (Unity, Godot, GameMaker, Ren&apos;Py, Clickteam, Flash), executável ou
            pacote: o motor identifica e faz o que der sozinho.
          </p>
        ) : null}
      </section>

      {job ? (
        <section className="m-mesa-block" aria-label={job.name ?? 'Trabalho'} data-testid="m-mesa-job">
          <div className="m-mesa-title">{job.name ?? 'Cópia incompleta'}</div>
          {data?.nome ? (
            <div className="m-mesa-muted">
              {data.nome}
              {data.motor_nome ? ` · ${data.motor_nome}` : ''}
            </div>
          ) : null}

          {jobRunning || (busy && run?.job === job.id) ? (
            <div className="m-tcb-row">
              <button type="button" className="m-tcb-bench" disabled data-testid="m-mesa-run">
                Motor rodando…
              </button>
              <button type="button" onClick={() => void cancel()} data-testid="m-mesa-cancel">
                Cancelar
              </button>
            </div>
          ) : (
            <>
              <label className="m-mesa-check">
                <input type="checkbox" checked={completo} onChange={(e) => setCompleto(e.target.checked)} data-testid="m-mesa-completo" />
                <span>Completo: inclui Cpp2IL, AssetRipper, blutter e Anaconda (bem mais lento)</span>
              </label>
              <label className="m-mesa-check">
                <input type="checkbox" checked={reempacotar} onChange={(e) => setReempacotar(e.target.checked)} data-testid="m-mesa-reempacotar" />
                <span>Reempacotar e assinar quando for APK</span>
              </label>
              <div className="m-tcb-row">
                <button
                  type="button"
                  className="m-tcb-bench m-mesa-primary"
                  onClick={() => void start(job)}
                  disabled={Boolean(blocker)}
                  title={blocker ?? (job.result ? 'Roda de novo; o resultado anterior é substituído' : 'Identifica, extrai, descompila e reempacota')}
                  data-testid="m-mesa-run"
                >
                  {job.result ? 'Rodar de novo' : 'Rodar o motor'}
                </button>
                <button
                  type="button"
                  onClick={() => setTerminal(terminalDir(job))}
                  disabled={!status?.ready}
                  title="Abre o terminal na pasta deste arquivo"
                  data-testid="m-mesa-job-terminal"
                >
                  Terminal aqui
                </button>
                <button type="button" onClick={() => void remove(job)} className={armedDelete ? 'm-mesa-danger' : undefined} data-testid="m-mesa-delete">
                  {armedDelete ? 'Confirmar: apagar' : 'Apagar'}
                </button>
              </div>
              {blocker && blocker !== 'O motor está rodando outro arquivo' ? <div className="m-mesa-muted">{blocker}</div> : null}
            </>
          )}

          {shownRun ? (
            <div className="m-mesa-run" aria-live="polite" data-testid="m-mesa-progress">
              {shownRun.kind ? <div className="m-mesa-muted">{shownRun.kind}</div> : null}
              <ol className="m-mesa-steps">
                {shownRun.steps.map((s) => (
                  <li key={s.n} className={`m-mesa-step is-${s.estado}`}>
                    <span className="m-mesa-step-state">{STEP_TEXT[s.estado]}</span> {s.titulo}
                    {s.segundos !== undefined ? <span className="m-mesa-muted"> ({duration(s.segundos)})</span> : null}
                    {s.resumo && s.estado !== 'rodando' ? <div className="m-mesa-muted">{s.resumo}</div> : null}
                  </li>
                ))}
              </ol>
              <div className="m-tcb-line">{shownRun.line || (shownRun.steps.length ? '' : 'Abrindo o Linux local…')}</div>
            </div>
          ) : null}

          {!shownRun && data ? (
            <div className="m-mesa-report" data-testid="m-mesa-report">
              <div className={`m-mesa-result is-${data.resultado ?? 'nada'}`}>{resultText(data.resultado)}</div>
              {data.segundos !== undefined ? (
                <div className="m-mesa-muted">
                  {duration(data.segundos)}
                  {data.completo ? ' · modo completo' : ''}
                </div>
              ) : null}
              {data.etapas?.length ? (
                <ol className="m-mesa-steps">
                  {data.etapas.map((s) => (
                    <li key={s.n} className={`m-mesa-step is-${s.estado}`}>
                      <span className="m-mesa-step-state">{STEP_TEXT[s.estado] ?? s.estado}</span> {s.titulo}
                      {s.resumo && s.resumo !== 'pronto' ? <div className="m-mesa-muted">{s.resumo}</div> : null}
                    </li>
                  ))}
                </ol>
              ) : null}
              {data.proximos?.length ? (
                <>
                  <div className="m-mesa-sub">Próximos passos</div>
                  <ul className="m-mesa-next">
                    {data.proximos.map((p, i) => (
                      <li key={i}>
                        {p.manual ? <strong>[manual] </strong> : null}
                        {p.texto}
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
              <div className="m-tcb-row">
                {report?.products.map((p) => (
                  <button
                    key={p.guestPath}
                    type="button"
                    className="m-tcb-bench"
                    onClick={() => void saveFile(job, p.guestPath, p.name)}
                    disabled={saving}
                    title={`Salva ${p.name} (${size(p.bytes)}) onde você escolher, para instalar`}
                    data-testid="m-mesa-save-apk"
                  >
                    Salvar {p.name}
                  </button>
                ))}
                <button type="button" onClick={() => void exportZip(job)} disabled={saving} data-testid="m-mesa-export">
                  {saving ? 'Salvando…' : 'Exportar resultado (.zip)'}
                </button>
                {report?.text ? (
                  <button type="button" onClick={() => setShowText((v) => !v)} aria-expanded={showText} data-testid="m-mesa-text-toggle">
                    {showText ? 'Fechar relatório' : 'Relatório completo'}
                  </button>
                ) : null}
              </div>
              {showText && report?.text ? <pre className="m-tcb-log">{report.text}</pre> : null}
              {report && report.files.length > 0 ? (
                <details className="m-mesa-files">
                  <summary>Pastas do resultado</summary>
                  <ul>
                    {report.files.map((f) => (
                      <li key={f.name}>
                        {f.name}
                        {f.dir ? '/' : ''} <span className="m-mesa-muted">{size(f.bytes)}</span>
                      </li>
                    ))}
                  </ul>
                </details>
              ) : null}
            </div>
          ) : null}
        </section>
      ) : null}

      {failure ? (
        <div className="m-tcb-fail" role="alert" data-testid="m-mesa-failure">
          <span className="m-tcb-fail-text">{failure}</span>
          <button type="button" onClick={() => setFailure('')}>
            OK
          </button>
        </div>
      ) : null}
    </div>
  )
}

export default TrecompiMesa
