/**
 * Trecompi Studio: a bancada completa no Linux local (Android).
 *
 * A bancada completa é um Debian ARM64 com todos os repositórios da mesa de
 * recompilação e as ferramentas compiladas para ARM64. Ela não cabe no APK:
 * sai do CI em partes (`…-full.tar.zst.part-NN`) com um `…-full.manifest.json`,
 * numa release do bancada-workbench-apk. A pessoa baixa os arquivos, toca no
 * botão e escolhe todos de uma vez; o RootfsService confere cada parte pelo
 * sha256, extrai e troca o rootfs, levando junto o que ela tinha em /root,
 * /home e /opt/workbench. /workspace fica fora do rootfs e não muda.
 *
 * O andamento vem de `rootfs_status`, lido a cada 2 s enquanto a importação
 * roda. Ela continua com o app fechado (serviço em primeiro plano).
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { isTauri } from '../api/in-tauri'
import { rootfsImportFull } from '../lib/lu-native'
import { importFinished, importRunning, importText, type RootfsStatus } from '../lib/trecompi/rootfs-full'

const POLL_MS = 2000
/** Sem mudança no progresso por este tempo, um estado final já gravado vale. */
const UNCHANGED_MS = 20_000

export interface TrecompiFullBenchProps {
  onNotice: (text: string, tone?: 'default' | 'error') => void
  /** As ferramentas rodam no Linux local: só então o botão aparece. */
  show: boolean
}

async function call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<T>(cmd, args)
}

export function TrecompiFullBench({ onNotice, show }: TrecompiFullBenchProps) {
  const available = typeof rootfsImportFull === 'function'
  const [status, setStatus] = useState<RootfsStatus | null>(null)
  const [watching, setWatching] = useState(false)
  const [choosing, setChoosing] = useState(false)
  const [failure, setFailure] = useState('')
  const noticeRef = useRef(onNotice)
  noticeRef.current = onNotice
  // O progresso de antes do toque: um "done" ou "error" antigo não é o fim
  // desta importação.
  const snapshot = useRef('')
  const changed = useRef(false)
  const since = useRef(0)

  const refresh = useCallback(async () => {
    try {
      setStatus(await call<RootfsStatus>('rootfs_status'))
    } catch {
      // Sem o comando (outro build) ou sem resposta agora: tenta no próximo ciclo.
    }
  }, [])

  useEffect(() => {
    if (!isTauri() || !available) return
    void refresh()
  }, [available, refresh])

  const progress = status?.progress ?? null
  const running = importRunning(progress)

  // O app foi reaberto com uma importação no meio: acompanha até o fim.
  useEffect(() => {
    if (running && !watching) {
      changed.current = true
      setWatching(true)
    }
  }, [running, watching])

  useEffect(() => {
    if (!watching) return
    const timer = window.setInterval(() => void refresh(), POLL_MS)
    return () => window.clearInterval(timer)
  }, [watching, refresh])

  useEffect(() => {
    if (!watching) return
    if (JSON.stringify(progress) !== snapshot.current) changed.current = true
    if (!importFinished(progress)) return
    if (!changed.current && Date.now() - since.current < UNCHANGED_MS) return
    setWatching(false)
    if (progress.state === 'done') {
      const version = progress.version ? ` ${progress.version}` : ''
      noticeRef.current(`Bancada completa${version} instalada no Linux local. As partes baixadas já podem ser apagadas.`)
    } else {
      const text = `Bancada completa: ${progress.error || 'a importação falhou'}`
      setFailure(text)
      noticeRef.current(text, 'error')
    }
  }, [watching, progress])

  const start = async () => {
    if (!rootfsImportFull) return
    setChoosing(true)
    setFailure('')
    try {
      const answer = await rootfsImportFull()
      if (!answer) return
      snapshot.current = JSON.stringify(progress)
      changed.current = false
      since.current = Date.now()
      setWatching(true)
      onNotice(`Importando ${answer.files} arquivos. Pode sair do app: a importação continua com o aviso na barra do Android.`)
    } catch (e) {
      setFailure(`Bancada completa: ${String(e)}`)
    } finally {
      setChoosing(false)
    }
  }

  if (!available || !isTauri()) return null
  if (!show && !watching && !failure) return null

  const notReady = status !== null && !status.ready
  return (
    <>
      <div className="m-tcb-row">
        {status?.full && !watching ? (
          <span className="m-tcb-bench is-ready" data-testid="m-trecompi-full-ready">
            Bancada completa
          </span>
        ) : null}
        <button
          type="button"
          className="m-tcb-bench"
          onClick={() => void start()}
          disabled={watching || choosing || notReady}
          title={
            notReady
              ? 'Aguarde o Linux embarcado ficar pronto'
              : 'Escolha juntos o …-full.manifest.json e todas as partes …-full.tar.zst.part-NN baixados da release rootfs-full-arm64 do bancada-workbench-apk'
          }
          data-testid="m-trecompi-full"
        >
          {watching ? 'Importando bancada…' : status?.full ? 'Atualizar bancada completa' : 'Bancada completa'}
        </button>
      </div>
      {watching ? (
        <div className="m-tcb-line" data-testid="m-trecompi-full-line">
          {progress && running ? importText(progress) : 'Esperando o serviço de importação…'}
        </div>
      ) : null}
      {failure ? (
        <div className="m-tcb-fail" role="alert" data-testid="m-trecompi-full-failure">
          <span className="m-tcb-fail-text">{failure}</span>
          <button type="button" onClick={() => setFailure('')}>
            OK
          </button>
        </div>
      ) : null}
    </>
  )
}
