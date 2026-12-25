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
  /** Parou no meio (cancelado, ou o app fechou) e dá para continuar. */
  resumable: boolean
}

/** Um endereço da internet entra como atalho `.url`; na tela vai só o endereço. */
export function jobName(job: Pick<MesaJob, 'name'>): string | null {
  return job.name?.replace(/\.url$/, '') ?? null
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

/** O que o cérebro decidiu, e depois de qual etapa. */
export interface MesaDecision {
  n: number
  texto: string
}

/** Uma linha `MOTOR {json}` do motor. */
export type MotorEvent =
  | { ev: 'inicio'; revisao: number; arquivo: string; saida: string; completo: boolean; destino?: string | null }
  | { ev: 'tipo'; tipo: string; nome: string; motor_jogo: string | null; motor_nome: string | null; evidencias: string[] }
  | { ev: 'etapa'; n: number; id: string; titulo: string }
  | { ev: 'etapa_fim'; n: number; id: string; estado: StepState; resumo: string; segundos: number; saida: string | null }
  | ({ ev: 'cerebro' } & MesaDecision)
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

/** Um arquivo pronto, já conferido pelo motor. */
export interface MesaProduct {
  name: string
  guestPath: string
  bytes: number
  label: string | null
  checks: string[]
}

/** Uma conversão que serve para o arquivo (`motor destinos --json`). */
export interface MesaOption {
  id: string
  nome: string
  descricao: string
  /** `baixa`: dá certo, mas busca algo na internet na primeira vez. */
  estado: 'pronto' | 'baixa' | 'falta'
  motivo: string | null
}

export interface MesaOptions {
  tipo: string
  nome: string
  motor_nome: string | null
  destinos: MesaOption[]
}

export interface MesaReportData {
  tipo?: string
  nome?: string
  motor_nome?: string | null
  evidencias?: string[]
  etapas?: MesaStep[]
  decisoes?: MesaDecision[]
  proximos?: { texto: string; manual: boolean }[]
  /** O APK está aberto nesta pasta de `saida/` e dá para montar de novo. */
  refazer?: { pasta: string } | null
  resultado?: MesaResult
  segundos?: number
  completo?: boolean
  esforco?: { nivel: string; nome: string; nucleos: number }
  /** Comandos que a rodada interrompida já tinha terminado. */
  aproveitados?: number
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
  decisions: MesaDecision[]
  line: string
}

export function newRun(job: string): MesaRun {
  return { job, kind: null, steps: [], decisions: [], line: '' }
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

/** Como o trabalho está, na lista. */
export function jobText(job: MesaJob): string {
  if (!job.resumable) return resultText(job.result)
  return job.result === 'cancelado' ? 'Cancelado: dá para continuar' : 'Parou no meio: dá para continuar'
}

/** Quanto o motor pode gastar do celular; vazio deixa ele medir. */
export const EFFORTS: { id: string; nome: string; texto: string }[] = [
  { id: '', nome: 'Automático', texto: 'mede o celular e diminui se ele esquentar' },
  { id: 'N0', nome: 'Leve', texto: 'esquenta menos e deixa o celular livre; demora mais' },
  { id: 'N1', nome: 'Médio', texto: 'metade dos núcleos' },
  { id: 'N2', nome: 'Forte', texto: 'todos os núcleos que a memória aguenta' },
  { id: 'N3', nome: 'Máximo', texto: 'tenta todos os jeitos e espera cada etapa por até 12 h' },
]

/** Aplica um evento do motor ao que a tela mostra. Puro. */
export function applyMotorEvent(run: MesaRun, event: MotorEvent): MesaRun {
  switch (event.ev) {
    case 'inicio':
      return { ...run, steps: [], decisions: [], kind: null }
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
    case 'cerebro':
      return { ...run, decisions: [...run.decisions, { n: event.n, texto: event.texto }] }
    default:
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

/** O texto do botão principal. */
export function runLabel(job: MesaJob, option: MesaOption | null): string {
  if (option) return `Converter: ${option.nome}`
  return job.result || job.resumable ? 'Rodar de novo' : 'Rodar o motor'
}

/** A pasta onde o terminal abre: o resultado, se já existe, senão o trabalho. */
export function terminalDir(job: MesaJob): string {
  return job.result || job.resumable ? job.guestOutput : job.guestDir
}

export const MESA_EVENT = 'trecompi://mesa'
