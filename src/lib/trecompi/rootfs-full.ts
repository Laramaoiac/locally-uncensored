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

/** `done`, `error` ou `cancelled` de uma importação. */
export function importFinished(p: RootfsProgress | null | undefined): p is RootfsProgress {
  return p?.kind === 'import' && (p.state === 'done' || p.state === 'error' || p.state === 'cancelled')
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
  switch (p.state) {
    case 'finding':
      return 'Procurando os complementos nas releases do GitHub…'
    case 'downloading':
      return p.total > 0
        ? `Baixando os complementos…${percent(p)} (${gb(p.done)} de ${gb(p.total)})`
        : 'Baixando os complementos…'
    case 'applying':
      return `Instalando os complementos na bancada…${percent(p)} (não feche o app até o fim)`
    default:
      return 'Instalando os complementos…'
  }
}
