/**
 * Trecompi Studio: os complementos da bancada completa se atualizam sozinhos.
 *
 * Ao abrir o app (e ao voltar para ele), se a última conferência tem mais de
 * um dia, o RootfsService confere a release mais nova sem baixar nada. Com
 * peças novas:
 * - no Wi-Fi, com "Atualizar sozinho no Wi-Fi" ligado, baixa só as peças que
 *   mudaram, parando se a rede virar dados móveis;
 * - em dados móveis (ou com a opção desligada), pergunta, mostrando o tamanho.
 * O que foi baixado é instalado quando o Linux embarcado está parado: a
 * instalação muda o rootfs, e um programa rodando nele veria arquivos
 * trocados no meio.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { AddonsRun } from '../lib/lu-native'
import { rootfsCheckAddons } from '../lib/lu-native'
import { addonsPlan, type AddonsPlan, type RootfsStatus } from '../lib/trecompi/rootfs-full'

const AUTO_KEY = 'trecompi.addons.autoWifi'
const DISMISS_KEY = 'trecompi.addons.dismissed'
const DAY_MS = 24 * 60 * 60 * 1000
/** Uma conferência que falhou, ou feita em dados móveis, é repetida antes. */
const RETRY_MS = 60 * 60 * 1000
const CHECK_POLL_MS = 3000
const CHECK_WAIT_MS = 90_000
/** Com a atualização baixada e o Linux em uso: de quanto em quanto tempo olhar de novo. */
const BUSY_POLL_MS = 15_000

export interface AddonsAutoUpdateArgs {
  /** Tauri no Android, com o token do GitHub guardado. */
  enabled: boolean
  status: RootfsStatus | null
  refresh: () => Promise<void>
  /** Nada sendo baixado ou instalado agora. */
  idle: boolean
  /** Dispara o RootfsService e passa a acompanhar. Devolve se começou. */
  start: (run: AddonsRun) => Promise<boolean>
  onNotice: (text: string, tone?: 'default' | 'error') => void
}

export interface AddonsAutoUpdate {
  plan: AddonsPlan
  /** "Atualizar sozinho no Wi-Fi". */
  auto: boolean
  setAuto: (on: boolean) => void
  /** "Agora não": esta versão não é oferecida de novo. */
  dismiss: () => void
  /** A oferta desta versão foi recusada. */
  dismissed: boolean
}

function readAuto(): boolean {
  try {
    return localStorage.getItem(AUTO_KEY) !== '0'
  } catch {
    return true
  }
}

function readDismissed(): string {
  try {
    return localStorage.getItem(DISMISS_KEY) ?? ''
  } catch {
    return ''
  }
}

/** A conferência gravada está velha (ou não existe) e precisa ser refeita. */
export function checkDue(status: RootfsStatus | null, now: number): boolean {
  if (!status?.full) return false
  const check = status.addonsCheck
  if (!check || !(check.checked > 0)) return true
  const age = now - check.checked
  if (age < 0) return true
  if (check.state === 'error' || check.metered) return age > RETRY_MS
  return age > DAY_MS
}

export function useAddonsAutoUpdate({
  enabled,
  status,
  refresh,
  idle,
  start,
  onNotice,
}: AddonsAutoUpdateArgs): AddonsAutoUpdate {
  const [auto, setAutoState] = useState(readAuto)
  const [dismissedVersion, setDismissedVersion] = useState(readDismissed)
  const [resumed, setResumed] = useState(0)
  const asked = useRef(0)
  const pendingAsked = useRef(false)
  const checking = useRef(false)
  const timer = useRef(0)
  const started = useRef(new Set<string>())
  const statusRef = useRef(status)
  const noticeRef = useRef(onNotice)
  useEffect(() => {
    statusRef.current = status
    noticeRef.current = onNotice
  }, [status, onNotice])
  useEffect(() => () => window.clearTimeout(timer.current), [])

  const plan = useMemo(() => addonsPlan(status, auto), [status, auto])
  const full = status?.full === true
  const canCheck = enabled && typeof rootfsCheckAddons === 'function'

  // Voltar ao app conta como abrir: a conferência diária vale também aí.
  useEffect(() => {
    if (!canCheck) return
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return
      setResumed((n) => n + 1)
      void refresh()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [canCheck, refresh])

  useEffect(() => {
    if (!canCheck || !full || !idle || checking.current) return
    const now = Date.now()
    // Uma instalação interrompida termina na primeira abertura, sem esperar o dia.
    const interrupted = status?.addonsPending === true && !pendingAsked.current
    if (!interrupted && (!checkDue(status, now) || now - asked.current < RETRY_MS)) return
    pendingAsked.current = true
    asked.current = now
    checking.current = true
    // A resposta chega em `rootfs.addons.check`: lê até ela aparecer.
    const step = () => {
      const checked = statusRef.current?.addonsCheck?.checked ?? 0
      if (checked >= now - 1000 || Date.now() - now > CHECK_WAIT_MS) {
        checking.current = false
        return
      }
      void refresh()
      timer.current = window.setTimeout(step, CHECK_POLL_MS)
    }
    void (rootfsCheckAddons?.() ?? Promise.resolve()).then(
      () => {
        timer.current = window.setTimeout(step, CHECK_POLL_MS)
      },
      () => {
        checking.current = false
      },
    )
  }, [canCheck, full, idle, status, refresh, resumed])

  const waitingForIdle = canCheck && idle && plan.kind === 'install' && status?.busy === true
  useEffect(() => {
    if (!waitingForIdle) return
    const timer = window.setInterval(() => void refresh(), BUSY_POLL_MS)
    return () => window.clearInterval(timer)
  }, [waitingForIdle, refresh])

  useEffect(() => {
    if (!canCheck || !idle) return
    if (plan.kind === 'install') {
      if (status?.busy) return
      const key = `install:${plan.version}`
      if (started.current.has(key)) return
      started.current.add(key)
      void start({ mode: 'apply' }).then((ok) => {
        if (ok) noticeRef.current(`Instalando a atualização dos complementos ${plan.version} na bancada…`)
      })
    } else if (plan.kind === 'download') {
      const key = `download:${plan.version}`
      if (started.current.has(key)) return
      started.current.add(key)
      void start({ mode: 'download', wifiOnly: true }).then((ok) => {
        if (ok) {
          noticeRef.current(
            `Complementos novos (${plan.version}): baixando só o que mudou no Wi-Fi. Instalam sozinhos quando o Linux estiver parado.`,
          )
        }
      })
    }
  }, [canCheck, idle, plan, status?.busy, start])

  const setAuto = useCallback((on: boolean) => {
    setAutoState(on)
    try {
      localStorage.setItem(AUTO_KEY, on ? '1' : '0')
    } catch {
      // Sem armazenamento: vale só nesta sessão.
    }
  }, [])

  const offered = plan.kind === 'offer' ? plan.version : ''
  const dismiss = useCallback(() => {
    if (!offered) return
    setDismissedVersion(offered)
    try {
      localStorage.setItem(DISMISS_KEY, offered)
    } catch {
      // Sem armazenamento: vale só nesta sessão.
    }
  }, [offered])

  return { plan, auto, setAuto, dismiss, dismissed: offered !== '' && offered === dismissedVersion }
}
