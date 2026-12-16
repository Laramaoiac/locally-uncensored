/**
 * Trecompi Studio: a bancada completa no Linux local (Android).
 *
 * A bancada completa é um Debian ARM64 com todos os repositórios da mesa de
 * recompilação e as ferramentas compiladas para ARM64. Ela não cabe no APK:
 * sai do CI em partes (`…-full.tar.zst.part-NN`) com um `…-full.manifest.json`,
 * numa release do bancada-workbench-apk, que é privado.
 *
 * "Baixar bancada completa" é o pacote pronto para instalar: o RootfsService
 * acha a release mais nova, baixa as partes com o token do GitHub guardado no
 * cofre (retomando se a rede cair), confere cada uma pelo sha256, extrai e
 * troca o rootfs, levando junto o que a pessoa tinha em /root, /home e
 * /opt/workbench. /workspace fica fora do rootfs e não muda. "Já baixei as
 * partes" faz o mesmo com arquivos que ela baixou por conta própria.
 *
 * Com a bancada completa instalada aparece "Baixar complementos": os
 * repositórios que ela trazia só como código (Anaconda, blutter, GhidraMCP,
 * CTFAK 2.0, nuclearrt, Source Explorer, gdsdecomp, Ruffle, FEX), compilados
 * para ARM64 no CI. Vêm de uma release `rootfs-addons-arm64`, em peças, e
 * são aplicados por cima da bancada, sem trocar o rootfs. Uma vez por dia o
 * app confere se há peças novas: no Wi-Fi baixa sozinho só as que mudaram e
 * instala com o Linux parado; em dados móveis pergunta antes
 * (useAddonsAutoUpdate).
 *
 * O andamento vem de `rootfs_status`, lido a cada 2 s enquanto roda. Continua
 * com o app fechado (serviço em primeiro plano).
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { isTauri } from '../api/in-tauri'
import { useAddonsAutoUpdate } from '../hooks/useAddonsAutoUpdate'
import {
  rootfsCancel,
  rootfsCheckAddons,
  rootfsDownloadAddons,
  rootfsDownloadFull,
  rootfsImportFull,
  type AddonsRun,
} from '../lib/lu-native'
import { useGithubToken } from '../lib/trecompi/github-token'
import {
  importCancellable,
  importFinished,
  importRunning,
  importText,
  size,
  type RootfsStatus,
} from '../lib/trecompi/rootfs-full'
import { GithubTokenForm } from './TrecompiGithubToken'

const POLL_MS = 2000
/** Sem mudança no progresso por este tempo, um estado final já gravado vale. */
const UNCHANGED_MS = 20_000

export interface TrecompiFullBenchProps {
  onNotice: (text: string, tone?: 'default' | 'error') => void
  /** As ferramentas rodam no Linux local: só então o botão aparece. */
  show: boolean
  /**
   * Confere e baixa sozinho os complementos (useAddonsAutoUpdate). Só uma
   * instância na tela faz isso: a da barra do chat. A da Mesa só tem os botões.
   */
  autoUpdate?: boolean
}

async function call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<T>(cmd, args)
}

export function TrecompiFullBench({ onNotice, show, autoUpdate = true }: TrecompiFullBenchProps) {
  const canDownload = typeof rootfsDownloadFull === 'function'
  const canPick = typeof rootfsImportFull === 'function'
  const canAddons = typeof rootfsDownloadAddons === 'function'
  const available = canDownload || canPick
  const [status, setStatus] = useState<RootfsStatus | null>(null)
  const [watching, setWatching] = useState(false)
  const [starting, setStarting] = useState(false)
  const [failure, setFailure] = useState('')
  const [tokenOpen, setTokenOpen] = useState(false)
  const { hasToken } = useGithubToken(isTauri() && canDownload)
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
    const downloaded = progress.via === 'download'
    if (progress.via === 'addons') {
      const version = progress.version ? ` ${progress.version}` : ''
      const background = progress.mode === 'download' || progress.mode === 'apply'
      if (progress.state === 'done') {
        noticeRef.current(
          `Complementos${version} instalados na bancada. O que cada um compilou está em /opt/workbench/COMPLEMENTOS.txt.`,
        )
      } else if (progress.state === 'staged') {
        noticeRef.current(
          `Atualização dos complementos${version} baixada. Ela instala sozinha quando o Linux estiver parado (sem terminal aberto nem tarefa rodando).`,
        )
      } else if (background) {
        noticeRef.current(
          `Complementos: ${progress.error || (progress.state === 'cancelled' ? 'atualização parada' : 'a atualização falhou')}`,
          progress.state === 'error' ? 'error' : 'default',
        )
      } else if (progress.state === 'cancelled') {
        noticeRef.current(
          'Download dos complementos parado. O que já veio fica guardado: "Baixar complementos" continua de onde parou.',
        )
      } else {
        const text = `Complementos: ${progress.error || 'a instalação falhou'}`
        setFailure(text)
        noticeRef.current(text, 'error')
      }
      return
    }
    if (progress.state === 'done') {
      const version = progress.version ? ` ${progress.version}` : ''
      noticeRef.current(
        downloaded
          ? `Bancada completa${version} baixada e instalada no Linux local.`
          : `Bancada completa${version} instalada no Linux local. As partes baixadas já podem ser apagadas.`,
      )
    } else if (progress.state === 'cancelled') {
      noticeRef.current(
        downloaded
          ? 'Download da bancada completa parado. O que já veio fica guardado: "Baixar bancada completa" continua de onde parou.'
          : 'Importação da bancada completa cancelada. O Linux anterior segue em uso.',
      )
    } else {
      const text = `Bancada completa: ${progress.error || (downloaded ? 'o download falhou' : 'a importação falhou')}`
      setFailure(text)
      noticeRef.current(text, 'error')
    }
  }, [watching, progress])

  const follow = () => {
    snapshot.current = JSON.stringify(progress)
    changed.current = false
    since.current = Date.now()
    setWatching(true)
  }

  const download = async () => {
    if (!rootfsDownloadFull) return
    setFailure('')
    if (!hasToken) {
      setTokenOpen(true)
      onNotice('A bancada completa fica numa release privada: guarde antes um token do GitHub com leitura do bancada-workbench-apk.')
      return
    }
    setStarting(true)
    try {
      await rootfsDownloadFull()
      follow()
      onNotice(
        'Baixando a bancada completa do GitHub. São vários GB: use Wi-Fi e deixe o celular carregando. Pode sair do app: o download continua com o aviso na barra do Android.',
      )
    } catch (e) {
      setFailure(`Bancada completa: ${String(e)}`)
    } finally {
      setStarting(false)
    }
  }

  const downloadAddons = async () => {
    if (!rootfsDownloadAddons) return
    setFailure('')
    if (!hasToken) {
      setTokenOpen(true)
      onNotice('Os complementos ficam numa release privada: guarde antes um token do GitHub com leitura do bancada-workbench-apk.')
      return
    }
    setStarting(true)
    try {
      await rootfsDownloadAddons()
      follow()
      onNotice(
        'Baixando os complementos da bancada. Pode sair do app: o download continua com o aviso na barra do Android; só a instalação, no fim, precisa terminar sem o app ser fechado.',
      )
    } catch (e) {
      setFailure(`Complementos: ${String(e)}`)
    } finally {
      setStarting(false)
    }
  }

  const pick = async () => {
    if (!rootfsImportFull) return
    setStarting(true)
    setFailure('')
    try {
      const answer = await rootfsImportFull()
      if (!answer) return
      follow()
      onNotice(`Importando ${answer.files} arquivos. Pode sair do app: a importação continua com o aviso na barra do Android.`)
    } catch (e) {
      setFailure(`Bancada completa: ${String(e)}`)
    } finally {
      setStarting(false)
    }
  }

  const startAddons = useCallback(
    async (run: AddonsRun) => {
      if (!rootfsDownloadAddons) return false
      setStarting(true)
      try {
        await rootfsDownloadAddons(run)
        follow()
        return true
      } catch (e) {
        noticeRef.current(`Complementos: ${String(e)}`, 'error')
        return false
      } finally {
        setStarting(false)
      }
    },
    // follow só lê refs e o progresso do momento.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [progress],
  )

  const updates = useAddonsAutoUpdate({
    enabled: autoUpdate && isTauri() && canAddons && typeof rootfsCheckAddons === 'function' && hasToken,
    status,
    refresh,
    idle: !watching && !starting,
    start: startAddons,
    onNotice,
  })
  const plan = updates.plan

  const cancel = async () => {
    try {
      await rootfsCancel?.()
    } catch (e) {
      onNotice(`Bancada completa: ${String(e)}`, 'error')
    }
  }

  if (!available || !isTauri()) return null
  if (!show && !watching && !failure) return null

  const offer = plan.kind === 'offer' && !updates.dismissed && !watching && !starting ? plan : null
  const waiting = plan.kind === 'install' && status?.busy === true && !watching ? plan : null

  const notReady = status !== null && !status.ready
  const busy = watching || starting
  const downloading = progress?.via === 'download'
  const addonsRunning = watching && progress?.via === 'addons'
  return (
    <>
      <div className="m-tcb-row">
        {status?.full && !watching ? (
          <span className="m-tcb-bench is-ready" data-testid="m-trecompi-full-ready">
            Bancada completa
          </span>
        ) : null}
        {canDownload ? (
          <button
            type="button"
            className="m-tcb-bench"
            onClick={() => void download()}
            disabled={busy || notReady}
            title={
              notReady
                ? 'Aguarde o Linux embarcado ficar pronto'
                : 'Baixa da release mais nova do bancada-workbench-apk o pacote pronto (Debian, repositórios e ferramentas compiladas), confere e instala'
            }
            data-testid="m-trecompi-full-download"
          >
            {watching && !addonsRunning
              ? downloading
                ? 'Baixando bancada…'
                : 'Importando bancada…'
              : status?.full
                ? 'Atualizar bancada completa'
                : 'Baixar bancada completa'}
          </button>
        ) : null}
        {canPick && !watching ? (
          <button
            type="button"
            className={canDownload ? undefined : 'm-tcb-bench'}
            onClick={() => void pick()}
            disabled={busy || notReady}
            title={
              notReady
                ? 'Aguarde o Linux embarcado ficar pronto'
                : 'Escolha juntos o …-full.manifest.json e todas as partes …-full.tar.zst.part-NN baixados da release rootfs-full-arm64 do bancada-workbench-apk'
            }
            data-testid="m-trecompi-full"
          >
            {canDownload ? 'Já baixei as partes' : status?.full ? 'Atualizar bancada completa' : 'Bancada completa'}
          </button>
        ) : null}
        {canAddons && (status?.full || addonsRunning) ? (
          <button
            type="button"
            className="m-tcb-bench"
            onClick={() => void downloadAddons()}
            disabled={busy || notReady}
            title="Baixa da release mais nova do bancada-workbench-apk os repositórios que a bancada só trazia como código, já compilados para ARM64, e instala por cima da bancada"
            data-testid="m-trecompi-addons-download"
          >
            {addonsRunning
              ? progress?.state === 'applying'
                ? 'Instalando complementos…'
                : 'Baixando complementos…'
              : status?.addons
                ? 'Atualizar complementos'
                : 'Baixar complementos'}
          </button>
        ) : null}
        {watching && importCancellable(progress) && rootfsCancel ? (
          <button type="button" onClick={() => void cancel()} data-testid="m-trecompi-full-cancel">
            {downloading || addonsRunning ? 'Parar download' : 'Cancelar'}
          </button>
        ) : null}
        {canAddons && rootfsCheckAddons && status?.full && hasToken ? (
          <label className="m-tcb-check" title="Uma vez por dia confere se há complementos novos; no Wi-Fi baixa só o que mudou e instala com o Linux parado. Em dados móveis pergunta antes.">
            <input
              type="checkbox"
              checked={updates.auto}
              onChange={(e) => updates.setAuto(e.target.checked)}
              data-testid="m-trecompi-addons-auto"
            />
            Atualizar sozinho no Wi-Fi
          </label>
        ) : null}
        {canDownload && !hasToken && !watching ? (
          <button
            type="button"
            onClick={() => setTokenOpen((v) => !v)}
            aria-expanded={tokenOpen}
            data-testid="m-trecompi-full-token-toggle"
          >
            Token do GitHub
          </button>
        ) : null}
      </div>
      {tokenOpen && !hasToken && !watching ? (
        <GithubTokenForm
          testId="m-trecompi-full"
          label="Token do GitHub para baixar a bancada completa"
          onNotice={onNotice}
          savedText='Token do GitHub guardado no cofre do Android. Toque em "Baixar bancada completa".'
          onSaved={() => setTokenOpen(false)}
        />
      ) : null}
      {offer ? (
        <div className="m-tcb-offer" data-testid="m-trecompi-addons-offer">
          <span>
            {`Complementos novos (${offer.version}): ${size(offer.bytes)} para baixar.`}
            {offer.metered ? ' Você está em dados móveis.' : ''}
          </span>{' '}
          <button
            type="button"
            onClick={() => void startAddons(status?.addonsCheck?.format === 2 ? { mode: 'download' } : { mode: 'all' })}
            data-testid="m-trecompi-addons-offer-yes"
          >
            Atualizar
          </button>{' '}
          <button type="button" onClick={updates.dismiss} data-testid="m-trecompi-addons-offer-no">
            Agora não
          </button>
        </div>
      ) : null}
      {waiting ? (
        <div className="m-tcb-wait" data-testid="m-trecompi-addons-waiting">
          {`Atualização dos complementos ${waiting.version} baixada: instala sozinha quando o Linux estiver parado. Feche o terminal e espere as tarefas acabarem.`}
        </div>
      ) : null}
      {watching ? (
        <div className="m-tcb-line" data-testid="m-trecompi-full-line">
          {progress && running ? importText(progress) : 'Esperando o serviço do Linux…'}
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
