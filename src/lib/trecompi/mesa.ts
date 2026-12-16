/**
 * Trecompi Studio: a Mesa, o motor da bancada no Linux local, sem nuvem e
 * sem IA (comandos `mesa_*` e evento `trecompi://mesa`,
 * src-tauri/src/mesa.rs; o motor é src-tauri/trecompi/rootfs/motor.py).
 */

export interface MesaJob {
  id: string
  /** O arquivo copiado; `null` se a cópia não terminou. */
  name: string | null
  bytes: number
  guestDir: string
  guestInput: string | null
  guestOutput: string
  result: MesaResult | null
  kindName: string | null
  engine: string | null
}

export interface MesaStatus {
  ready: boolean
  blocked: string | null
  motorInstalled: number | null
  motorBundled: number
  running: string | null
  freeMib: number | null
  jobs: MesaJob[]
}

export type MesaResult = 'automatico' | 'semiautomatico' | 'manual' | 'falhou' | 'cancelado'

export type StepState = 'rodando' | 'ok' | 'aviso' | 'falhou' | 'pulada' | 'cancelada'

export interface MesaStep {
  n: number
  id: string
  titulo: string
  estado: StepState
  resumo?: string
  segundos?: number
  saida?: string | null
}

/** Uma linha `MOTOR {json}` do motor. */
export type MotorEvent =
  | { ev: 'inicio'; revisao: number; arquivo: string; saida: string; completo: boolean }
  | { ev: 'tipo'; tipo: string; nome: string; motor_jogo: string | null; motor_nome: string | null; evidencias: string[] }
  | { ev: 'etapa'; n: number; id: string; titulo: string }
  | { ev: 'etapa_fim'; n: number; id: string; estado: StepState; resumo: string; segundos: number; saida: string | null }
  | { ev: 'fim'; resultado: MesaResult; relatorio: string; segundos: number }

export type MesaEvent =
  | { kind: 'log'; job: string; line: string }
  | { kind: 'motor'; job: string; event: MotorEvent }
  | { kind: 'finished'; job: string; result: MesaResult }
  | { kind: 'failed'; job: string; error: string }

export interface MesaEntry {
  name: string
  dir: boolean
  bytes: number
}

export interface MesaProduct {
  name: string
  guestPath: string
  bytes: number
}

export interface MesaReportData {
  tipo?: string
  nome?: string
  motor_nome?: string | null
  evidencias?: string[]
  etapas?: MesaStep[]
  proximos?: { texto: string; manual: boolean }[]
  resultado?: MesaResult
  segundos?: number
  completo?: boolean
}

export interface MesaReport {
  text: string | null
  data: MesaReportData | null
  files: MesaEntry[]
  products: MesaProduct[]
}

/** O que o motor está fazendo agora no trabalho que roda. */
export interface MesaRun {
  job: string
  kind: string | null
  steps: MesaStep[]
  line: string
}

export const RESULT_TEXT: Record<MesaResult, string> = {
  automatico: 'Automático: tudo rodou sozinho',
  semiautomatico: 'Semiautomático: parte rodou, veja os próximos passos',
  manual: 'Manual: o motor identificou, o trabalho é com você',
  falhou: 'Nada rodou',
  cancelado: 'Cancelado',
}

export const STEP_TEXT: Record<StepState, string> = {
  rodando: 'rodando',
  ok: 'ok',
  aviso: 'com aviso',
  falhou: 'falhou',
  pulada: 'pulada',
  cancelada: 'cancelada',
}

export function resultText(result: string | null | undefined): string {
  if (!result) return 'Ainda não rodou'
  return RESULT_TEXT[result as MesaResult] ?? result
}

/** Aplica um evento do motor ao que a tela mostra. Puro. */
export function applyMotorEvent(run: MesaRun, event: MotorEvent): MesaRun {
  switch (event.ev) {
    case 'inicio':
      return { ...run, steps: [], kind: null }
    case 'tipo':
      return { ...run, kind: event.motor_nome ? `${event.nome} · ${event.motor_nome}` : event.nome }
    case 'etapa': {
      const steps = run.steps.filter((s) => s.n !== event.n)
      steps.push({ n: event.n, id: event.id, titulo: event.titulo, estado: 'rodando' })
      return { ...run, steps: steps.sort((a, b) => a.n - b.n), line: '' }
    }
    case 'etapa_fim': {
      const known = run.steps.some((s) => s.n === event.n)
      const done: MesaStep = { n: event.n, id: event.id, titulo: event.id, estado: event.estado, resumo: event.resumo, segundos: event.segundos, saida: event.saida }
      const steps = known ? run.steps.map((s) => (s.n === event.n ? { ...done, titulo: s.titulo } : s)) : [...run.steps, done]
      return { ...run, steps: steps.sort((a, b) => a.n - b.n) }
    }
    case 'fim':
      return run
  }
}

/** A linha do log que vale mostrar embaixo da etapa que roda. */
export function logLine(line: string): string {
  const t = line.trim()
  return t.length > 160 ? `${t.slice(0, 157)}…` : t
}

/** "12 s", "3 min 4 s", "1 h 2 min". */
export function duration(seconds: number | undefined): string {
  if (seconds === undefined || !Number.isFinite(seconds)) return ''
  const s = Math.round(seconds)
  if (s < 60) return `${s} s`
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60} s`
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`
}

export function size(bytes: number): string {
  if (!(bytes > 0)) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  let v = bytes
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${i === 0 ? v : v.toFixed(1).replace('.', ',')} ${units[i]}`
}

/** Por que o botão de rodar está desligado, ou `null` se pode rodar. */
export function runBlocker(status: MesaStatus | null, job: MesaJob): string | null {
  if (!status) return 'Conferindo o Linux local…'
  if (!status.ready) return 'O Linux local ainda está sendo preparado'
  if (status.blocked) return status.blocked
  if (!job.guestInput) return 'O arquivo não terminou de copiar: abra de novo'
  if (status.running && status.running !== job.id) return 'O motor está rodando outro arquivo'
  return null
}

/** A pasta onde o terminal abre: o resultado, se já existe, senão o trabalho. */
export function terminalDir(job: MesaJob): string {
  return job.result ? job.guestOutput : job.guestDir
}

export const MESA_EVENT = 'trecompi://mesa'
