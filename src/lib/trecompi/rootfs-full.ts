/**
 * Trecompi Studio: o que o `rootfs_status` diz da bancada completa, em texto
 * para a barra. A importação roda no RootfsService (Android) e escreve o
 * andamento em `rootfs.progress`; aqui só se lê.
 */

export interface RootfsProgress {
  /** `extract`: o rootfs do APK no primeiro boot; `import`: a bancada completa. */
  kind?: 'extract' | 'import'
  /**
   * Na importação: `pick` (partes escolhidas pela pessoa), `download` (direto
   * do GitHub) ou `addons` (os complementos, por cima da bancada instalada).
   */
  via?: 'pick' | 'download' | 'addons'
  /**
   * Nos complementos: `all` (baixa e instala), `download` (só baixa, e
   * termina em `staged`) ou `apply` (instala o que já veio).
   */
  mode?: 'all' | 'download' | 'apply'
  state: string
  done: number
  total: number
  version?: string
  error?: string
}

export interface RootfsStatus {
  ready: boolean
  /** O rootfs extraído é a bancada completa. */
  full: boolean
  /** Versão dos complementos aplicados por cima dela (só com `full`). */
  addons?: string | null
  version: string | null
  prootPresent: boolean
  progress: RootfsProgress | null
  /** Uma instalação dos complementos parou no meio e precisa terminar. */
  addonsPending?: boolean
  /** A última conferência dos complementos (`rootfsCheckAddons`). */
  addonsCheck?: AddonsCheck | null
  /** Algum processo do Linux embarcado está rodando agora. */
  busy?: boolean
}

/** O que o RootfsService achou ao conferir os complementos, sem baixar. */
export interface AddonsCheck {
  /** Quando conferiu (ms desde 1970). */
  checked: number
  /** A rede era de dados móveis (ou não havia rede). */
  metered: boolean
  state: 'ok' | 'no-bench' | 'error'
  error?: string
  tag?: string
  version?: string
  /** 1: o pacote inteiro; 2: em peças, só as que mudaram. */
  format?: number
  /** Os complementos são da bancada instalada. */
  baseMatches?: boolean
  /** Já estão instalados, inteiros. */
  current?: boolean
  failed?: string[]
  /** As peças que faltam. */
  pieces?: string[]
  /** Quanto falta baixar. */
  bytes?: number
  /** Já baixados, esperando para instalar. */
  staged?: boolean
}

/** O que fazer com os complementos agora. */
export type AddonsPlan =
  | { kind: 'none' }
  /** Já baixados: instalar com o Linux parado. */
  | { kind: 'install'; version: string }
  /** No Wi-Fi, com a atualização automática ligada: baixar sem perguntar. */
  | { kind: 'download'; version: string; bytes: number }
  /** Perguntar antes (dados móveis, automática desligada ou pacote inteiro). */
  | { kind: 'offer'; version: string; bytes: number; metered: boolean }

/**
 * Decide, pela última conferência e pelo estado da bancada, se há
 * complementos novos e o que fazer com eles. `auto`: "Atualizar sozinho no
 * Wi-Fi" ligado.
 */
export function addonsPlan(status: RootfsStatus | null, auto: boolean): AddonsPlan {
  const check = status?.addonsCheck
  if (!status?.full || !check || check.state !== 'ok' || !check.version || !check.baseMatches) return { kind: 'none' }
  const p = status.progress
  const installed = status.addons === check.version && !status.addonsPending
  if (check.current || installed) return { kind: 'none' }
  const piecewise = check.format === 2
  const staged =
    piecewise &&
    (check.staged === true || (p?.via === 'addons' && p.state === 'staged' && p.version === check.version))
  if (staged) return { kind: 'install', version: check.version }
  const bytes = Math.max(0, check.bytes ?? 0)
  if (piecewise && auto && !check.metered) return { kind: 'download', version: check.version, bytes }
  return { kind: 'offer', version: check.version, bytes, metered: check.metered }
}

/** `85 MB` ou `1,2 GB`. */
export function size(bytes: number): string {
  if (bytes >= 2 ** 30) return gb(bytes)
  return `${Math.max(1, Math.round(bytes / 2 ** 20))} MB`
}

const RUNNING: ReadonlyArray<string> = ['finding', 'downloading', 'verifying', 'extracting', 'applying', 'merging', 'cleaning']
/** Até a extração terminar dá para parar; a troca de rootfs e a aplicação dos complementos, não. */
const CANCELLABLE: ReadonlyArray<string> = ['finding', 'downloading', 'verifying', 'extracting']

/** Uma importação em andamento, pelo arquivo de progresso. */
export function importRunning(p: RootfsProgress | null | undefined): boolean {
  return p?.kind === 'import' && RUNNING.includes(p.state)
}

/** Uma importação que ainda aceita "Cancelar". */
export function importCancellable(p: RootfsProgress | null | undefined): boolean {
  return p?.kind === 'import' && CANCELLABLE.includes(p.state)
}

/** `done`, `error`, `cancelled` ou `staged` (complementos baixados, para instalar depois) de uma importação. */
export function importFinished(p: RootfsProgress | null | undefined): p is RootfsProgress {
  return (
    p?.kind === 'import' &&
    (p.state === 'done' || p.state === 'error' || p.state === 'cancelled' || p.state === 'staged')
  )
}

/** `5,3 GB`: o separador decimal do português. */
export function gb(bytes: number): string {
  return `${(bytes / 2 ** 30).toFixed(1).replace('.', ',')} GB`
}

function percent(p: RootfsProgress): string {
  if (!(p.total > 0)) return ''
  return ` ${Math.min(100, Math.floor((p.done * 100) / p.total))}%`
}

/** A linha da barra durante a importação. */
export function importText(p: RootfsProgress): string {
  if (p.via === 'addons') return addonsText(p)
  switch (p.state) {
    case 'finding':
      return 'Procurando a bancada completa nas releases do GitHub…'
    case 'downloading':
      return p.total > 0
        ? `Baixando a bancada completa…${percent(p)} (${gb(p.done)} de ${gb(p.total)})`
        : 'Baixando a bancada completa…'
    case 'verifying':
      return p.total > 0
        ? `Conferindo as partes (sha256)…${percent(p)} de ${gb(p.total)}`
        : 'Lendo o manifesto e as partes…'
    case 'extracting':
      return `Extraindo a bancada completa…${percent(p)} (${gb(p.done)} de ${gb(p.total)} compactados)`
    case 'merging':
      return 'Trazendo seus arquivos de /root, /home e /opt/workbench do Linux anterior…'
    case 'cleaning':
      return 'Apagando o Linux anterior…'
    default:
      return 'Importando a bancada completa…'
  }
}

/** A linha da barra com os complementos. */
function addonsText(p: RootfsProgress): string {
  const what = p.mode === 'download' ? 'a atualização dos complementos' : 'os complementos'
  switch (p.state) {
    case 'finding':
      return 'Procurando os complementos nas releases do GitHub…'
    case 'downloading':
      return p.total > 0
        ? `Baixando ${what}…${percent(p)} (${size(p.done)} de ${size(p.total)})`
        : `Baixando ${what}…`
    case 'applying':
      return `Instalando os complementos na bancada…${percent(p)} (não feche o app até o fim)`
    default:
      return 'Instalando os complementos…'
  }
}
