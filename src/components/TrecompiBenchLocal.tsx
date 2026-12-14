/**
 * Trecompi Studio: completa a bancada no Linux local (Android).
 *
 * "Baixar o que falta" clona em /opt/workbench, dentro do Debian do app, os
 * repositórios da bancada completa que ainda não estão lá e instala as
 * ferramentas que ainda não deram ok no STATUS.txt (bench_local.rs roda o
 * rootfs/bench-local.sh no PRoot). Serve tanto para o Linux básico do APK
 * quanto para terminar uma bancada completa importada com etapas falhas.
 *
 * Os repositórios privados só baixam com um token do GitHub, que a pessoa
 * digita aqui e fica no cofre do Android (`trecompi.github`); o valor nunca
 * volta para a página. Sem ele os privados ficam de fora sem falhar.
 *
 * Enquanto roda, um serviço em primeiro plano (aviso na barra do Android)
 * segura o app: compilar a bancada toda leva horas.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { isTauri } from '../api/in-tauri'
import { remoteWatch } from '../lib/lu-native'
import {
  buttonText,
  failureText,
  GITHUB_KEY_REF,
  hasWork,
  logText,
  LOW_SPACE_MIB,
  progressText,
  reposMissing,
  summaryText,
  toolsMissing,
  type BenchEvent,
  type BenchStatus,
  type BenchSummary,
} from '../lib/trecompi/bench-local'

const WATCH_KEY = 'bench-local'
/** O app foi reaberto com uma execução no meio: confere quando ela acaba. */
const POLL_MS = 5000

export interface TrecompiBenchLocalProps {
  onNotice: (text: string, tone?: 'default' | 'error') => void
  /** As ferramentas rodam no Linux local: só então o botão aparece. */
  show: boolean
}

async function call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<T>(cmd, args)
}

function gb(mib: number): string {
  return `${(mib / 1024).toFixed(1).replace('.', ',')} GB`
}

export function TrecompiBenchLocal({ onNotice, show }: TrecompiBenchLocalProps) {
  const [status, setStatus] = useState<BenchStatus | null>(null)
  const [hasToken, setHasToken] = useState(false)
  const [busy, setBusy] = useState(false)
  const [line, setLine] = useState('')
  const [failure, setFailure] = useState('')
  const [tokenOpen, setTokenOpen] = useState(false)
  const [token, setToken] = useState('')
  const noticeRef = useRef(onNotice)
  noticeRef.current = onNotice
  const busyRef = useRef(false)
  busyRef.current = busy

  const refresh = useCallback(async () => {
    try {
      setStatus(await call<BenchStatus>('bench_local_status'))
    } catch {
      // Sem o comando (outro build) ou sem resposta agora.
    }
  }, [])

  useEffect(() => {
    if (!isTauri()) return
    void refresh()
    void call<boolean>('trecompi_has_api_key', { keyRef: GITHUB_KEY_REF })
      .then((v) => setHasToken(Boolean(v)))
      .catch(() => undefined)

    let alive = true
    let off: (() => void) | undefined
    void import('@tauri-apps/api/event').then(async ({ listen }) => {
      const u = await listen<BenchEvent>('trecompi://bench-local', ({ payload }) => {
        if (payload.kind === 'progress') setLine(progressText(payload))
        else if (payload.kind === 'log') setLine(logText(payload.line))
        else if (!busyRef.current) {
          // Execução que começou antes de a página abrir: o fim chega só por aqui.
          setLine('')
          if (payload.kind === 'finished') {
            noticeRef.current(summaryText(payload.summary))
            setFailure(failureText(payload.summary))
          } else {
            setFailure(`Bancada local: ${payload.error}`)
          }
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
  }, [refresh])

  const active = busy || Boolean(status?.running)
  // Só liga e desliga o aviso quando o estado muda: na abertura, sem nada
  // rodando, não há o que desligar.
  const watching = useRef(false)

  useEffect(() => {
    if (!isTauri() || active === watching.current) return
    watching.current = active
    const run = active
      ? remoteWatch(true, 'Baixando e instalando a bancada no Linux local. Pode sair do app: continua.', {
          key: WATCH_KEY,
          title: 'Trecompi: bancada local',
          wake: true,
        })
      : remoteWatch(false, undefined, { key: WATCH_KEY })
    run.catch(() => undefined)
  }, [active])

  useEffect(() => {
    if (!status?.running || busy) return
    const timer = window.setInterval(() => void refresh(), POLL_MS)
    return () => window.clearInterval(timer)
  }, [status?.running, busy, refresh])

  const start = async () => {
    if (!status) return
    setBusy(true)
    setFailure('')
    setLine('')
    const repos = reposMissing(status, hasToken)
    const tools = toolsMissing(status)
    const space =
      status.freeMib !== null && status.freeMib < LOW_SPACE_MIB
        ? ` Atenção: só ${gb(status.freeMib)} livres no celular; a bancada inteira ocupa bem mais.`
        : ''
    onNotice(
      `Baixando ${repos} repositórios e instalando ${tools} ferramentas no Linux local. Pode levar horas e vários GB: use Wi-Fi e deixe o celular carregando.${space}`,
    )
    try {
      const summary = await call<BenchSummary>('bench_local_install', { mode: 'all' })
      onNotice(summaryText(summary))
      setFailure(failureText(summary))
    } catch (e) {
      const text = `Bancada local: ${String(e)}`
      setFailure(text)
      onNotice(text, 'error')
    } finally {
      setBusy(false)
      setLine('')
      void refresh()
    }
  }

  const cancel = async () => {
    try {
      await call<boolean>('bench_local_cancel')
    } catch (e) {
      onNotice(`Bancada local: ${String(e)}`, 'error')
    }
  }

  const saveToken = async () => {
    const value = token.trim()
    if (!value) return
    try {
      await call('trecompi_set_api_key', { keyRef: GITHUB_KEY_REF, value })
      setHasToken(true)
      setTokenOpen(false)
      onNotice('Token do GitHub guardado no cofre do Android. Os repositórios privados entram no próximo download.')
    } catch (e) {
      onNotice(`Token do GitHub: ${String(e)}`, 'error')
    } finally {
      setToken('')
    }
  }

  if (!isTauri() || !status) return null
  const work = hasWork(status, hasToken)
  const needToken = status.missingPrivate.length > 0 && !hasToken
  if (!show && !active && !failure) return null
  if (!work && !needToken && !active && !failure) return null

  return (
    <>
      <div className="m-tcb-row">
        {active ? (
          <>
            <button type="button" className="m-tcb-bench" disabled data-testid="m-trecompi-local">
              Baixando a bancada…
            </button>
            <button type="button" onClick={() => void cancel()} data-testid="m-trecompi-local-cancel">
              Cancelar
            </button>
          </>
        ) : work ? (
          <button
            type="button"
            className="m-tcb-bench"
            onClick={() => void start()}
            disabled={!status.ready}
            title={
              status.ready
                ? 'Clona em /opt/workbench os repositórios que faltam e instala as ferramentas que faltam, dentro do Linux do app'
                : 'Aguarde o Linux embarcado ficar pronto'
            }
            data-testid="m-trecompi-local"
          >
            {buttonText(status, hasToken)}
          </button>
        ) : null}
        {needToken && !active ? (
          <button
            type="button"
            onClick={() => setTokenOpen((v) => !v)}
            aria-expanded={tokenOpen}
            title={`Privados: ${status.missingPrivate.join(', ')}`}
            data-testid="m-trecompi-local-token-toggle"
          >
            Token do GitHub ({status.missingPrivate.length} privados)
          </button>
        ) : null}
      </div>
      {tokenOpen && needToken && !active ? (
        <form
          className="m-tcb-row"
          onSubmit={(e) => {
            e.preventDefault()
            void saveToken()
          }}
        >
          <input
            type="password"
            autoComplete="off"
            spellCheck={false}
            placeholder="Token do GitHub (só leitura de conteúdo)"
            aria-label="Token do GitHub para os repositórios privados"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            data-testid="m-trecompi-local-token"
          />
          <button type="submit" disabled={!token.trim()} data-testid="m-trecompi-local-token-save">
            Guardar
          </button>
        </form>
      ) : null}
      {active ? (
        <div className="m-tcb-line" data-testid="m-trecompi-local-line">
          {line || 'Preparando o Linux local…'}
        </div>
      ) : null}
      {failure ? (
        <div className="m-tcb-fail" role="alert" data-testid="m-trecompi-local-failure">
          <span className="m-tcb-fail-text">{failure}</span>
          <button type="button" onClick={() => setFailure('')}>
            OK
          </button>
        </div>
      ) : null}
    </>
  )
}
