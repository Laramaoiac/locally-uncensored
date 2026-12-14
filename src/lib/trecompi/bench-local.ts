/**
 * Trecompi Studio: o que falta na bancada do Linux local (comandos
 * `bench_local_*` e evento `trecompi://bench-local`, src-tauri/src/bench_local.rs).
 */

export type BenchMode = 'repos' | 'tools' | 'all'

export interface BenchStatus {
  ready: boolean
  running: boolean
  reposTotal: number
  missingPublic: string[]
  missingPrivate: string[]
  stepsTotal: number
  stepsOk: string[]
  stepsFailed: string[]
  stepsPending: string[]
  freeMib: number | null
}

export interface BenchSummary {
  reposOk: string[]
  reposFailed: string[]
  reposPrivate: string[]
  stepsOk: string[]
  stepsFailed: string[]
}

export type BenchEvent =
  | { kind: 'log'; line: string }
  | { kind: 'progress'; phase: string; index: number; total: number; name: string }
  | { kind: 'finished'; summary: BenchSummary }
  | { kind: 'failed'; error: string }

/** Onde o token do GitHub dos repositórios privados fica no cofre do app. */
export const GITHUB_KEY_REF = 'trecompi.github'

/** Abaixo disto o botão avisa antes de começar. */
export const LOW_SPACE_MIB = 8 * 1024

/** Ferramentas que ainda não deram ok (nunca rodaram ou falharam). */
export function toolsMissing(s: BenchStatus): number {
  return s.stepsPending.length + s.stepsFailed.length
}

/** Repositórios que o botão consegue baixar agora. */
export function reposMissing(s: BenchStatus, hasToken: boolean): number {
  return s.missingPublic.length + (hasToken ? s.missingPrivate.length : 0)
}

export function hasWork(s: BenchStatus, hasToken: boolean): boolean {
  return reposMissing(s, hasToken) > 0 || toolsMissing(s) > 0
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`
}

export function buttonText(s: BenchStatus, hasToken: boolean): string {
  const parts: string[] = []
  const repos = reposMissing(s, hasToken)
  const tools = toolsMissing(s)
  if (repos > 0) parts.push(plural(repos, 'repositório', 'repositórios'))
  if (tools > 0) parts.push(plural(tools, 'ferramenta', 'ferramentas'))
  return `Baixar o que falta (${parts.join(', ')})`
}

export function progressText(e: Extract<BenchEvent, { kind: 'progress' }>): string {
  const verb = e.phase === 'repos' ? 'Baixando repositório' : 'Instalando ferramenta'
  return `${verb} ${e.index} de ${e.total}: ${e.name}`
}

/** A linha do registro sem o prefixo `[bancada]`. */
export function logText(line: string): string {
  return line.replace(/^\[bancada\]\s*/, '').slice(0, 120)
}

export function summaryText(s: BenchSummary): string {
  const done: string[] = []
  if (s.reposOk.length) done.push(`${plural(s.reposOk.length, 'repositório baixado', 'repositórios baixados')}`)
  if (s.stepsOk.length) done.push(`${plural(s.stepsOk.length, 'ferramenta instalada', 'ferramentas instaladas')}`)
  const head = done.length ? `Bancada local: ${done.join(', ')}.` : 'Bancada local: nada novo para instalar.'
  const tail: string[] = []
  if (s.reposPrivate.length) tail.push(`Privados sem token do GitHub: ${s.reposPrivate.join(', ')}.`)
  return [head, ...tail].join(' ')
}

/** Itens que falharam, para a caixa de erro; vazio quando tudo deu certo. */
export function failureText(s: BenchSummary): string {
  const parts: string[] = []
  if (s.reposFailed.length) parts.push(`não baixaram: ${s.reposFailed.join(', ')}`)
  if (s.stepsFailed.length) {
    parts.push(`não instalaram: ${s.stepsFailed.join(', ')} (logs em /opt/workbench/logs/completo)`)
  }
  return parts.length ? `Bancada local: ${parts.join('; ')}. Toque de novo para tentar só esses.` : ''
}
