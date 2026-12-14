/**
 * Trecompi Studio: barra fixa do chat (Android).
 *
 * - Chave de modo `[Pago: Colab Qwen 4]` ⇄ `[Grátis: Auto-Free]`:
 *   Pago = `set_active_profile('colab')` (Colab no topo da fallback_chain);
 *   Grátis = `router_set_mode('free')` (só perfis gratuitos são tentados).
 *   O perfil que de fato atende vem de `get_active_profile`.
 * - Botões de energia: "Ligar GPU" e "Ligar CPU" (`colab_start_gpu` com
 *   `cpu`; a VM sem GPU gasta menos Compute Units, roda as ferramentas da Nuvem
 *   e um modelo pequeno no chat) e "Desligar" (`colab_stop_gpu`), com o estado
 *   STOPPED / STARTING / RUNNING vindo do evento `trecompi://colab` e o saldo
 *   de Compute Units de `colab_check_usage`. Se o Colab pedir login, a barra
 *   abre a página do Google e pede o código (`colab_begin_login` /
 *   `colab_finish_login`).
 * - Destino das ferramentas do agente: Linux Local (PRoot) ⇄ Nuvem (Colab)
 *   (`tools_set_target`). Com o Linux local, a bancada completa
 *   ([TrecompiFullBench]) se importa das partes baixadas, e o que faltar
 *   nela se baixa e instala no próprio celular ([TrecompiBenchLocal]).
 * - Keep-alive: `colab_keepalive_tunnel` a cada 45 min enquanto a GPU está
 *   ligada. O Rust já renova o túnel aos 50 min; isto cobre o caso de o app
 *   ter ficado em segundo plano e o supervisor ter sido parado pelo sistema.
 *
 * Os avisos (troca de provedor, quedas) chegam por `onNotice`, que a tela
 * transforma em toast.
 */
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { isTauri } from '../api/in-tauri'
import { isAndroid } from '../lib/device-kind'
import { onTrecompiNotice, type FailReason } from '../lib/trecompi/router-transport'
import { selectTrecompiModel } from '../lib/trecompi/provider-setup'
import { remoteWatch } from '../lib/lu-native'
import { TrecompiBenchLocal } from './TrecompiBenchLocal'
import { TrecompiFullBench } from './TrecompiFullBench'
import './TrecompiControlBar.css'

// xterm.js só carrega quando o terminal abre.
const TrecompiTerminal = lazy(() => import('./TrecompiTerminal'))

type Mode = 'paid' | 'free'
type GpuState = 'STOPPED' | 'STARTING' | 'RUNNING'
type ExecTarget = 'local_proot' | 'cloud_colab'

const KEEPALIVE_MS = 45 * 60 * 1000
const EXEC_KEY = 'trecompi.execTarget'
const MIN_CU = 0.5
const LOG_LINES = 40
/** Dono do serviço que mantém o app vivo (o mesmo do computador pareado, com outra chave). */
const GPU_WATCH_KEY = 'colab-gpu'

/** O que cada código do bootstrap_qwen4.sh quer dizer. */
const BOOTSTRAP_CODES: Record<string, string> = {
  ERRO_SEM_GPU: 'a VM veio sem GPU',
  ERRO_INSTALL: 'o Ollama não instalou na VM',
  ERRO_SERVE: 'o Ollama não subiu na VM',
  ERRO_PULL: 'o Ollama não conseguiu baixar o modelo (confira o nome do modelo)',
  ERRO_LOAD: 'o modelo não carregou (pode não caber na memória)',
  TIMEOUT: 'passou de 40 min sem terminar',
  EXIT_255: 'a conexão SSH com a VM caiu ou foi recusada',
  VM_SEM_SSH: 'a VM do Colab não aceita mais SSH (foi encerrada ou trocada); toque em Ligar para pedir outra',
}

type ColabError =
  | { kind: 'needsLogin' }
  | { kind: 'lowBalance'; balance: number; minimum: number }
  | { kind: 'gpuRefused'; gpu: string; detail: string }
  | { kind: 'bootstrap'; code: string; detail: string }
  | { kind: 'tunnel'; detail: string }
  | { kind: 'spawn'; detail: string }
  | { kind: 'cli'; command: string; exit: number | null; detail: string }
  | { kind: 'bench'; detail: string }
  | { kind: 'busy' }
  | { kind: 'cancelled' }

type ColabPhase =
  | { phase: 'off' }
  | { phase: 'awaitingLogin'; url: string }
  | { phase: 'checking' }
  | { phase: 'allocating'; gpu: string }
  | { phase: 'bootstrapping'; gpu: string; model: string }
  | { phase: 'tunneling' }
  | { phase: 'ready'; gpu: string; model: string; base_url: string }
  | { phase: 'stopping' }
  | { phase: 'failed'; error: ColabError }

interface ColabUsage {
  balance: number
  ratePerHour: number
  activeAssignments: number
}

type ColabEvent =
  | { event: 'phase'; phase: ColabPhase }
  | { event: 'log'; line: string }
  | { event: 'usage'; usage: ColabUsage }
  | { event: 'tunnelRenewed'; reason: string }

type RouterEvent =
  | { event: 'modeChanged'; mode: Mode }
  | { event: 'cooledDown'; profile_id: string; reason: FailReason; secs: number }
  | { event: 'switched'; from: string | null; to: string }

interface ActiveProfile {
  mode: Mode
  profileId: string
  target: { label: string; model: string }
}

export interface TrecompiControlBarProps {
  /** Mostra um aviso curto (toast). */
  onNotice: (text: string, tone?: 'default' | 'error') => void
  /** Abre uma URL fora do app (login do Google). */
  openUrl: (url: string) => Promise<unknown>
}

const STARTING_PHASES: ReadonlyArray<ColabPhase['phase']> = ['checking', 'allocating', 'bootstrapping', 'tunneling']

function gpuStateOf(p: ColabPhase): GpuState {
  switch (p.phase) {
    case 'ready':
      return 'RUNNING'
    case 'checking':
    case 'allocating':
    case 'bootstrapping':
    case 'tunneling':
    case 'awaitingLogin':
    case 'stopping':
      return 'STARTING'
    default:
      return 'STOPPED'
  }
}

function phaseText(p: ColabPhase): string {
  switch (p.phase) {
    case 'checking':
      return 'Conferindo saldo e sessão do Colab…'
    case 'allocating':
      return `Alocando ${p.gpu}…`
    case 'bootstrapping':
      return `Carregando ${modelName(p.model)} na ${p.gpu}…`
    case 'tunneling':
      return 'Abrindo túnel 127.0.0.1:11434…'
    case 'awaitingLogin':
      return 'Aguardando login no Google…'
    case 'stopping':
      return 'Desligando…'
    case 'ready':
      return `${p.gpu} pronta`
    default:
      return ''
  }
}

/** `huihui_ai/qwen3-abliterated:4b` → `qwen3-abliterated:4b`. */
function modelName(model: string): string {
  return model.split('/').pop() || model
}

/** A VM em jogo é de CPU: pelo que o backend diz da fase, ou pelo que foi pedido. */
function isCpuPhase(p: ColabPhase, requestedCpu: boolean): boolean {
  if (p.phase === 'allocating' || p.phase === 'bootstrapping' || p.phase === 'ready') return p.gpu === 'CPU'
  return requestedCpu
}

function colabErrorText(e: unknown): string {
  const err = e as Partial<ColabError>
  switch (err?.kind) {
    case 'needsLogin':
      return 'É preciso entrar na conta Google do Colab.'
    case 'lowBalance':
      return `Saldo ${err.balance?.toFixed(2)} CU, abaixo de ${err.minimum?.toFixed(2)} CU (INSUFFICIENT_CU).`
    case 'gpuRefused':
      return `O Colab negou a GPU ${err.gpu}: ${err.detail}`
    case 'bootstrap': {
      const what = BOOTSTRAP_CODES[err.code ?? ''] ?? `código ${err.code}`
      const last = lastLine(err.detail)
      return `Falha ao preparar o Ollama: ${what}.${last ? ` Última linha: ${last}` : ''}`
    }
    case 'tunnel':
      return `Túnel: ${err.detail}`
    case 'spawn':
      return `Linux embarcado indisponível: ${err.detail}`
    case 'bench':
      return `Bancada na VM: ${err.detail}`
    case 'cli':
      return `colab ${err.command}: ${err.detail}`
    case 'busy':
      return 'Já há uma operação da GPU em andamento.'
    case 'cancelled':
      return 'O início da VM do Colab foi cancelado.'
    default:
      return String(e)
  }
}

function lastLine(text: string | undefined): string {
  const lines = (text ?? '').split('\n').map((l) => l.trim()).filter(Boolean)
  return (lines[lines.length - 1] ?? '').slice(0, 160)
}

async function call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<T>(cmd, args)
}

function readExecTarget(): ExecTarget {
  try {
    return localStorage.getItem(EXEC_KEY) === 'cloud_colab' ? 'cloud_colab' : 'local_proot'
  } catch {
    return 'local_proot'
  }
}

export function TrecompiControlBar({ onNotice, openUrl }: TrecompiControlBarProps) {
  const [mode, setMode] = useState<Mode>('paid')
  const [active, setActive] = useState<ActiveProfile | null>(null)
  const [phase, setPhase] = useState<ColabPhase>({ phase: 'off' })
  const [usage, setUsage] = useState<ColabUsage | null>(null)
  const [needsLogin, setNeedsLogin] = useState(false)
  const [code, setCode] = useState('')
  const [lastLog, setLastLog] = useState('')
  const [logLines, setLogLines] = useState<string[]>([])
  const [showLog, setShowLog] = useState(false)
  const [execTarget, setExecTarget] = useState<ExecTarget>(readExecTarget)
  const [terminal, setTerminal] = useState(false)
  const terminalButton = useRef<HTMLButtonElement>(null)
  const [busy, setBusy] = useState(false)
  // Ligar e desligar têm estado próprio: "Desligar GPU" precisa funcionar
  // enquanto o "Ligar GPU" ainda está no meio.
  const [powering, setPowering] = useState(false)
  const [requestedCpu, setRequestedCpu] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [loggingIn, setLoggingIn] = useState(false)
  const [bench, setBench] = useState<'idle' | 'installing' | 'ready' | 'failed'>('idle')
  const [benchError, setBenchError] = useState('')
  const noticeRef = useRef(onNotice)
  noticeRef.current = onNotice
  const gpu = gpuStateOf(phase)
  const starting = (powering && phase.phase !== 'ready') || STARTING_PHASES.includes(phase.phase)
  const shuttingDown = stopping || phase.phase === 'stopping'
  const hw = isCpuPhase(phase, requestedCpu) ? 'CPU' : 'GPU'
  // O código só vale para o processo `colab` que gerou a URL: depois de uma
  // tentativa (certa ou errada) o backend volta para `off` e é preciso abrir
  // o login de novo.
  const loginOpen = phase.phase === 'awaitingLogin'

  const refreshActive = useCallback(async () => {
    try {
      const file = await call<{ mode: Mode }>('router_get_profiles')
      setMode(file.mode)
      setActive(await call<ActiveProfile>('get_active_profile'))
    } catch {
      // Nenhum perfil utilizável agora (GPU desligada no modo Pago, sem chaves...).
      setActive(null)
    }
  }, [])

  const refreshUsage = useCallback(async () => {
    try {
      setUsage(await call<ColabUsage>('colab_check_usage'))
      setNeedsLogin(false)
    } catch (e) {
      if ((e as Partial<ColabError>)?.kind === 'needsLogin') setNeedsLogin(true)
    }
  }, [])

  // Primeira montagem: entrada do provedor, estado e eventos.
  useEffect(() => {
    if (!isTauri()) return
    selectTrecompiModel(false)
    void refreshActive()
    void call<ColabPhase>('colab_phase').then(setPhase).catch(() => undefined)
    void refreshUsage()
    void call('tools_set_target', { target: readExecTarget() }).catch(() => undefined)

    const offNotice = onTrecompiNotice((n) => noticeRef.current(n.text, n.tone))
    const unlisten: Array<() => void> = []
    let alive = true
    void import('@tauri-apps/api/event').then(async ({ listen }) => {
      const a = await listen<ColabEvent>('trecompi://colab', ({ payload }) => {
        if (payload.event === 'phase') {
          setPhase(payload.phase)
          if (payload.phase.phase === 'ready' || payload.phase.phase === 'off') void refreshActive()
          if (payload.phase.phase === 'failed') noticeRef.current(colabErrorText(payload.phase.error), 'error')
        } else if (payload.event === 'usage') {
          setUsage(payload.usage)
        } else if (payload.event === 'log') {
          setLastLog(payload.line.replace(/^\[(trecompi|bancada)\]\s*/, '').slice(0, 90))
          setLogLines((prev) => [...prev, payload.line].slice(-LOG_LINES))
        }
      })
      const b = await listen<RouterEvent>('trecompi://router', ({ payload }) => {
        if (payload.event === 'modeChanged') {
          setMode(payload.mode)
          void refreshActive()
        } else if (payload.event === 'switched') {
          void refreshActive()
        }
      })
      if (alive) unlisten.push(a, b)
      else {
        a()
        b()
      }
    })
    return () => {
      alive = false
      offNotice()
      unlisten.forEach((u) => u())
    }
  }, [refreshActive, refreshUsage])

  // O Android congela ou encerra um app fora da tela, e com ele o `colab ssh`
  // que prepara a VM: ao voltar, o "Ligar GPU" começava do zero. Um serviço
  // em primeiro plano (aviso fixo na barra do Android) segura o app enquanto
  // a VM liga, com o processador do celular acordado, e enquanto ela está ligada.
  const watch = starting ? 'starting' : gpu === 'RUNNING' ? 'running' : 'off'
  useEffect(() => {
    if (!isTauri()) return
    const run =
      watch === 'off'
        ? remoteWatch(false, undefined, { key: GPU_WATCH_KEY })
        : remoteWatch(
            true,
            watch === 'starting'
              ? `Ligando a ${hw} do Colab. Pode sair do app: ela continua ligando.`
              : `${hw} ligada, gastando Compute Units. Desligue no app quando terminar.`,
            { key: GPU_WATCH_KEY, title: `Trecompi: ${hw} do Colab`, wake: watch === 'starting' },
          )
    run.catch(() => undefined)
  }, [watch, hw])

  // Keep-alive do túnel a cada 45 min enquanto a GPU está ligada.
  useEffect(() => {
    if (gpu !== 'RUNNING') return
    const timer = window.setInterval(() => {
      call<string>('colab_keepalive_tunnel').catch((e) => noticeRef.current(`Túnel do Colab: ${colabErrorText(e)}`, 'error'))
    }, KEEPALIVE_MS)
    return () => window.clearInterval(timer)
  }, [gpu])

  const toggleMode = async () => {
    setBusy(true)
    try {
      if (mode === 'paid') {
        await call('router_set_mode', { mode: 'free' })
        setMode('free')
      } else {
        await call('set_active_profile', { profileId: 'colab' })
        setMode('paid')
      }
      selectTrecompiModel(true)
      await refreshActive()
    } catch (e) {
      onNotice(`Não foi possível trocar o modo: ${String(e)}`, 'error')
    } finally {
      setBusy(false)
    }
  }

  const startLogin = async (): Promise<boolean> => {
    setLoggingIn(true)
    setCode('')
    try {
      const url = await call<string | null>('colab_begin_login')
      if (!url) {
        setNeedsLogin(false)
        return true
      }
      setNeedsLogin(true)
      await openUrl(url)
      onNotice('Entre na conta Google, copie o código e cole aqui.')
      return false
    } catch (e) {
      onNotice(colabErrorText(e), 'error')
      return false
    } finally {
      setLoggingIn(false)
    }
  }

  const finishLogin = async () => {
    if (!code.trim() || !loginOpen) return
    setBusy(true)
    try {
      const u = await call<ColabUsage>('colab_finish_login', { code: code.trim() })
      setUsage(u)
      setNeedsLogin(false)
      setCode('')
      onNotice(`Colab conectado. Saldo ${u.balance.toFixed(2)} CU.`)
    } catch (e) {
      // O código já foi consumido: limpa para não reenviar o mesmo.
      setCode('')
      onNotice(colabErrorText(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  const powerOn = async (cpu: boolean) => {
    setPowering(true)
    setRequestedCpu(cpu)
    setShowLog(false)
    setLogLines([])
    try {
      // Ligar a VM é escolher o Colab: o chat passa a esperar por ela em vez
      // de tentar os perfis grátis enquanto ela sobe.
      if (mode !== 'paid') {
        await call('set_active_profile', { profileId: 'colab' })
        setMode('paid')
      }
      await call<string>('colab_start_gpu', { cpu })
      selectTrecompiModel(true)
      void refreshUsage()
    } catch (e) {
      const err = e as Partial<ColabError>
      if (err?.kind === 'cancelled') {
        // Quem cancelou foi o "Desligar GPU", que já avisa.
      } else if (err?.kind === 'needsLogin') {
        await startLogin()
      } else if (err?.kind === 'lowBalance' || err?.kind === 'gpuRefused') {
        // Sem saldo ou sem GPU: o Colab sai da frente e o chat segue pelo próximo perfil.
        try {
          const reason = err.kind === 'lowBalance' ? `low_balance:${err.balance ?? 0}` : 'gpu_refused'
          const answer = await call<{ notice: string }>('trigger_failover', { failedProfileId: 'colab', reason })
          onNotice(`${colabErrorText(e)} ${answer.notice}`)
        } catch (f) {
          onNotice(`${colabErrorText(e)} Failover: ${String(f)}`, 'error')
        }
        await refreshActive()
      } else {
        onNotice(colabErrorText(e), 'error')
      }
    } finally {
      setPowering(false)
    }
  }

  const powerOff = async () => {
    setStopping(true)
    try {
      await call('colab_stop_gpu')
      onNotice(`${hw} desligada. O consumo de Compute Units parou.`)
      void refreshUsage()
      await refreshActive()
    } catch (e) {
      onNotice(colabErrorText(e), 'error')
    } finally {
      setStopping(false)
    }
  }

  // A bancada é de cada VM: outra VM começa sem ela.
  useEffect(() => {
    if (gpu !== 'RUNNING') setBench((b) => (b === 'installing' ? b : 'idle'))
  }, [gpu])

  const installBench = async () => {
    setBench('installing')
    setShowLog(false)
    setLogLines([])
    setLastLog('')
    try {
      await call('colab_install_bench')
      setBench('ready')
      onNotice(
        execTarget === 'cloud_colab'
          ? 'Bancada pronta na VM: o agente já tem jadx, Ghidra, radare2, .NET e Il2CppDumper nas ferramentas da Nuvem.'
          : 'Bancada pronta na VM. Escolha "Nuvem (Colab)" para o agente usar jadx, Ghidra, radare2, .NET e Il2CppDumper.',
      )
    } catch (e) {
      setBench('failed')
      setBenchError(colabErrorText(e))
    }
  }

  const chooseExec = async (next: ExecTarget) => {
    if (next === execTarget) return
    try {
      await call('tools_set_target', { target: next })
      setExecTarget(next)
      try {
        localStorage.setItem(EXEC_KEY, next)
      } catch {
        /* armazenamento indisponível: vale só nesta sessão */
      }
      if (next === 'cloud_colab' && gpu !== 'RUNNING') onNotice('Ferramentas na Nuvem precisam da VM do Colab ligada (GPU ou CPU).')
    } catch (e) {
      onNotice(`Destino das ferramentas: ${String(e)}`, 'error')
    }
  }

  const lowCu = usage !== null && usage.balance < MIN_CU
  const via = active && !(mode === 'paid' && active.profileId === 'colab') ? `via ${active.target.label}` : null

  return (
    <div className="m-tcb" data-testid="m-trecompi-bar">
      <div className="m-tcb-row">
        <button
          type="button"
          className={`m-tcb-mode ${mode === 'paid' ? 'is-paid' : 'is-free'}`}
          onClick={() => void toggleMode()}
          disabled={busy || starting || shuttingDown}
          data-testid="m-trecompi-mode"
        >
          {mode === 'free' ? 'Grátis: Auto-Free' : hw === 'CPU' && (starting || gpu === 'RUNNING') ? 'Pago: Colab CPU' : 'Pago: Colab Qwen 4'}
        </button>

        <div className="m-tcb-gpu">
          <span className={`m-tcb-state is-${gpu.toLowerCase()}`} data-testid="m-trecompi-gpu-state">
            {gpu}
          </span>
          <span className={`m-tcb-cu ${lowCu ? 'is-low' : ''}`} title="Compute Units">
            {usage ? `${usage.balance.toFixed(2)} CU` : needsLogin ? 'sem login' : '— CU'}
          </span>
          {gpu !== 'RUNNING' ? (
            <button
              type="button"
              className="m-tcb-power"
              onClick={() => void powerOn(false)}
              disabled={busy || starting || shuttingDown || phase.phase === 'awaitingLogin'}
              data-testid="m-trecompi-power"
            >
              {starting ? 'Iniciando…' : 'Ligar GPU'}
            </button>
          ) : null}
          {gpu !== 'RUNNING' && !starting ? (
            <button
              type="button"
              className="m-tcb-power is-cpu"
              onClick={() => void powerOn(true)}
              disabled={busy || shuttingDown || phase.phase === 'awaitingLogin'}
              title="VM sem GPU: menos Compute Units, ferramentas da Nuvem e um modelo pequeno no chat"
              data-testid="m-trecompi-power-cpu"
            >
              Ligar CPU
            </button>
          ) : null}
          {gpu === 'RUNNING' || starting || shuttingDown || (usage?.activeAssignments ?? 0) > 0 ? (
            <button
              type="button"
              className="m-tcb-power is-on"
              onClick={() => void powerOff()}
              disabled={shuttingDown}
              data-testid="m-trecompi-power-off"
            >
              {shuttingDown ? 'Desligando…' : `Desligar ${hw}`}
            </button>
          ) : null}
        </div>
      </div>

      <div className="m-tcb-row">
        <div className="m-tcb-seg" role="radiogroup" aria-label="Onde as ferramentas rodam">
          <button
            type="button"
            role="radio"
            aria-checked={execTarget === 'local_proot'}
            className={execTarget === 'local_proot' ? 'is-on' : ''}
            onClick={() => void chooseExec('local_proot')}
            data-testid="m-trecompi-exec-local"
          >
            Linux Local (PRoot)
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={execTarget === 'cloud_colab'}
            className={execTarget === 'cloud_colab' ? 'is-on' : ''}
            onClick={() => void chooseExec('cloud_colab')}
            data-testid="m-trecompi-exec-cloud"
          >
            Nuvem (Colab)
          </button>
        </div>
        {execTarget === 'local_proot' && isTauri() && isAndroid() ? (
          <button
            type="button"
            ref={terminalButton}
            onClick={() => setTerminal(true)}
            title="Abre o bash do Debian deste app, o mesmo Linux que a IA usa"
            data-testid="m-trecompi-terminal-open"
          >
            Terminal
          </button>
        ) : null}
        {gpu === 'RUNNING' && bench === 'ready' ? (
          <span className="m-tcb-bench is-ready" data-testid="m-trecompi-bench-ready">
            Bancada pronta
          </span>
        ) : null}
        {gpu === 'RUNNING' && bench !== 'ready' ? (
          <button
            type="button"
            className="m-tcb-bench"
            onClick={() => void installBench()}
            disabled={bench === 'installing' || shuttingDown}
            title="Roda o bootstrap_workbench.sh do antigravity-workbench-backup na VM: jadx, Ghidra, radare2, .NET, Il2CppDumper e o resto da bancada"
            data-testid="m-trecompi-bench"
          >
            {bench === 'installing' ? 'Instalando bancada…' : 'Instalar bancada'}
          </button>
        ) : null}
        {via ? <span className="m-tcb-via">{via}</span> : null}
      </div>

      <TrecompiFullBench onNotice={onNotice} show={execTarget === 'local_proot'} />
      <TrecompiBenchLocal onNotice={onNotice} show={execTarget === 'local_proot'} />
      {terminal ? (
        <Suspense fallback={<div className="m-tcb-line">Abrindo o terminal…</div>}>
          <TrecompiTerminal
            onClose={() => {
              setTerminal(false)
              requestAnimationFrame(() => terminalButton.current?.focus())
            }}
          />
        </Suspense>
      ) : null}

      {starting || shuttingDown ? <div className="m-tcb-line">{lastLog || phaseText(phase)}</div> : null}
      {bench === 'installing' && !starting && !shuttingDown ? (
        <div className="m-tcb-line" data-testid="m-trecompi-bench-line">
          {lastLog || 'Enviando a bancada para a VM…'}
        </div>
      ) : null}
      {bench === 'failed' && gpu === 'RUNNING' ? (
        <div className="m-tcb-fail" role="alert" data-testid="m-trecompi-bench-failure">
          <span className="m-tcb-fail-text">{benchError}</span>
          {logLines.length > 0 ? (
            <button type="button" onClick={() => setShowLog((v) => !v)} aria-expanded={showLog} data-testid="m-trecompi-bench-log-toggle">
              {showLog ? 'Fechar registro' : 'Registro'}
            </button>
          ) : null}
        </div>
      ) : null}

      {phase.phase === 'failed' && !starting ? (
        <div className="m-tcb-fail" role="alert" data-testid="m-trecompi-failure">
          <span className="m-tcb-fail-text">{colabErrorText(phase.error)}</span>
          {logLines.length > 0 ? (
            <button type="button" onClick={() => setShowLog((v) => !v)} aria-expanded={showLog} data-testid="m-trecompi-log-toggle">
              {showLog ? 'Fechar registro' : 'Registro'}
            </button>
          ) : null}
        </div>
      ) : null}
      {showLog && (phase.phase === 'failed' || bench === 'failed') ? (
        <pre className="m-tcb-log" data-testid="m-trecompi-log">
          {logLines.join('\n')}
        </pre>
      ) : null}

      {needsLogin && phase.phase !== 'ready' ? (
        <div className="m-tcb-login">
          <input
            className="m-tcb-code"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            placeholder={loginOpen ? 'Código de autorização do Google' : 'Toque em "Abrir login" primeiro'}
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            data-testid="m-trecompi-code"
          />
          <button type="button" onClick={() => void finishLogin()} disabled={busy || loggingIn || !loginOpen || !code.trim()}>
            Entrar
          </button>
          <button type="button" onClick={() => void startLogin()} disabled={busy || loggingIn}>
            {loginOpen ? 'Novo código' : 'Abrir login'}
          </button>
        </div>
      ) : null}
    </div>
  )
}
