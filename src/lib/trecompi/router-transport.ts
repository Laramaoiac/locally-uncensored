/**
 * Trecompi Studio: a ponte entre o cliente OpenAI do locally-uncensored e o
 * roteador de perfis em Rust (src-tauri/src/profile_router.rs).
 *
 * O provedor "Trecompi" é uma entrada OpenAI-compatível comum com o endereço
 * reservado `http://trecompi.router/v1`. Esse host não existe na rede: o
 * `localFetch`/`localFetchStream` (api/backend.ts) desvia toda requisição
 * para ele até aqui, e daqui ela vai para o Rust por `router_chat_stream`.
 * Assim o chat inteiro do app (ferramentas, raciocínio, contagem de tokens,
 * parada) continua o mesmo código, e as chaves de API nunca passam pela
 * página: o Rust lê do Android Keystore.
 *
 * Failover:
 * - 402, 429, INSUFFICIENT_CU, recusa de GPU e túnel 127.0.0.1:11434 fora do
 *   ar acontecem antes do primeiro token. O Rust já pula para o próximo perfil
 *   da `fallback_chain` com o MESMO histórico, e o evento `start` traz as
 *   tentativas que falharam: cada uma vira um aviso discreto.
 * - Se a conexão cai depois do `start` e antes de qualquer texto, este módulo
 *   chama `trigger_failover` e reenvia a mensagem sozinho (até 4 vezes).
 * - Se cai no meio de uma resposta já visível, não há como desdizer o que foi
 *   mostrado: o perfil vai para a quarentena, o aviso diz para onde a próxima
 *   mensagem vai, e o chat mostra o erro como em qualquer queda de conexão.
 */
import { isTauri } from '../../api/in-tauri'

export const TRECOMPI_HOST = 'trecompi.router'
export const TRECOMPI_BASE = `http://${TRECOMPI_HOST}/v1`
/** O único "modelo" que o provedor lista: o roteador escolhe o real. */
export const TRECOMPI_MODEL_ID = 'auto'

const MAX_RESENDS = 4

export function isTrecompiUrl(url: string): boolean {
  try {
    return new URL(url).hostname === TRECOMPI_HOST
  } catch {
    return false
  }
}

// ── Avisos (a barra do chat transforma em toast) ──────────────────────────

export interface TrecompiNotice {
  text: string
  tone: 'default' | 'error'
}

type NoticeListener = (n: TrecompiNotice) => void
const listeners = new Set<NoticeListener>()

export function onTrecompiNotice(listener: NoticeListener): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

function notice(text: string, tone: TrecompiNotice['tone'] = 'default'): void {
  for (const l of listeners) l({ text, tone })
}

// ── Formas que vêm do Rust (serde) ────────────────────────────────────────

export type FailReason =
  | { kind: 'rateLimited' }
  | { kind: 'paymentRequired' }
  | { kind: 'unauthorized' }
  | { kind: 'serverError'; status: number }
  | { kind: 'unreachable'; detail: string }
  | { kind: 'modelUnavailable'; model: string }
  | { kind: 'contextTooLong' }
  | { kind: 'lowBalance'; balance: number }
  | { kind: 'gpuRefused' }
  | { kind: 'reported'; detail: string }

export interface RouterTarget {
  profileId: string
  label: string
  baseUrl: string
  model: string
}

export interface RouterAttempt {
  profileId: string
  outcome: { kind: 'skipped'; reason: { kind: string } } | { kind: 'failed'; reason: FailReason }
}

type RouteError =
  | { kind: 'exhausted'; attempts: RouterAttempt[] }
  | { kind: 'badRequest'; profile_id: string; status: number; body: string }
  | { kind: 'config'; detail: string }

type StreamEvent =
  | { type: 'start'; target: RouterTarget; attempts: RouterAttempt[] }
  | { type: 'chunk'; data: string }
  | { type: 'end' }
  | { type: 'cancelled' }
  | { type: 'error'; message: string }

interface FailoverAnswer {
  profileId: string
  target: RouterTarget
  notice: string
}

/** Texto curto, em português, para um motivo de falha. */
export function reasonText(r: FailReason, profileId?: string): string {
  switch (r.kind) {
    case 'rateLimited':
      return 'limite de requisições (429)'
    case 'paymentRequired':
      return 'sem crédito (402)'
    case 'unauthorized':
      return 'chave de API recusada'
    case 'serverError':
      return `erro do servidor (${r.status})`
    case 'unreachable':
      return profileId === 'colab' ? 'túnel 127.0.0.1:11434 fora do ar' : 'sem conexão'
    case 'modelUnavailable':
      return 'modelo indisponível'
    case 'contextTooLong':
      return 'conversa longa demais para o modelo'
    case 'lowBalance':
      return `saldo de CU baixo (${r.balance.toFixed(2)}, INSUFFICIENT_CU)`
    case 'gpuRefused':
      return 'GPU negada pelo Colab'
    case 'reported':
      return r.detail
  }
}

// ── Rótulos dos perfis (para os avisos) ───────────────────────────────────

let labelCache: Map<string, string> | null = null

/**
 * O rótulo do perfil Colab nomeia o modo Pago e o modelo da GPU ("Pago: Colab
 * Qwen 4"); num aviso sobre o provedor, e com a VM de CPU, ele engana.
 */
function providerName(profileId: string, label: string): string {
  return profileId === 'colab' ? 'Colab' : label
}

async function labelOf(id: string): Promise<string> {
  if (!labelCache) {
    try {
      const { invoke } = await import('@tauri-apps/api/core')
      const file = await invoke<{ profiles: { id: string; label: string }[] }>('router_get_profiles')
      labelCache = new Map(file.profiles.map((p) => [p.id, providerName(p.id, p.label)]))
    } catch {
      labelCache = new Map()
    }
  }
  return labelCache.get(id) ?? id
}

/** A tela de configurações chama isto depois de salvar outro profiles.json. */
export function forgetProfileLabels(): void {
  labelCache = null
}

async function announceAttempts(attempts: RouterAttempt[], served: RouterTarget): Promise<void> {
  for (const a of attempts) {
    if (a.outcome.kind !== 'failed') continue
    const from = await labelOf(a.profileId)
    notice(`${from}: ${reasonText(a.outcome.reason, a.profileId)}. Seguindo por ${providerName(served.profileId, served.label)}.`)
  }
}

// ── Respostas sintéticas ──────────────────────────────────────────────────

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

async function routeErrorResponse(err: unknown): Promise<Response> {
  const e = err as Partial<RouteError> | string
  if (typeof e === 'object' && e && e.kind === 'exhausted') {
    const parts: string[] = []
    for (const a of e.attempts ?? []) {
      const name = await labelOf(a.profileId)
      parts.push(a.outcome.kind === 'failed' ? `${name}: ${reasonText(a.outcome.reason, a.profileId)}` : `${name}: ${skipText(a.outcome.reason.kind)}`)
    }
    const hint = exhaustedHint(e.attempts ?? [], await colabPhase())
    const message = `Nenhum provedor da fallback_chain respondeu. ${parts.join('; ')}${hint ? `. ${hint}` : ''}`
    notice(hint ?? 'Todos os provedores falharam. Veja a mensagem no chat.', 'error')
    return jsonResponse(503, { error: { message, code: 'TRECOMPI_EXHAUSTED' } })
  }
  if (typeof e === 'object' && e && e.kind === 'badRequest') {
    let message = e.body ?? ''
    try {
      const parsed = JSON.parse(message) as { error?: { message?: string } }
      message = parsed.error?.message ?? message
    } catch {
      /* corpo não-JSON: vai como veio */
    }
    return jsonResponse(e.status ?? 400, { error: { message: `${await labelOf(e.profile_id ?? '')}: ${message}` } })
  }
  const detail = typeof e === 'object' && e && e.kind === 'config' ? e.detail : String(err)
  return jsonResponse(500, { error: { message: `Trecompi: ${detail}` } })
}

/** A VM do Colab está no meio do "Ligar GPU" ou "Ligar CPU". */
async function colabPhase(): Promise<ColabState> {
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    const p = await invoke<{ phase: string }>('colab_phase')
    if (['checking', 'allocating', 'bootstrapping', 'tunneling'].includes(p.phase)) return 'starting'
    return p.phase === 'failed' ? 'failed' : 'other'
  } catch {
    return 'other'
  }
}

type ColabState = 'starting' | 'failed' | 'other'

/** O que fazer quando nada respondeu porque nada estava pronto. */
export function exhaustedHint(attempts: RouterAttempt[], colab: ColabState = 'other'): string | null {
  const skipped = (kind: string) => attempts.some((a) => a.outcome.kind === 'skipped' && a.outcome.reason.kind === kind)
  if (skipped('colabOff') && colab === 'starting') {
    return 'A VM do Colab ainda está iniciando: espere aparecer RUNNING e mande a mensagem de novo.'
  }
  if (skipped('colabOff') && colab === 'failed') {
    return 'A VM do Colab não conseguiu iniciar: o motivo está em vermelho na barra (toque em "Registro" para ver os detalhes).'
  }
  if (skipped('colabOff')) {
    return 'Toque em "Ligar GPU" (ou em "Ligar CPU", mais barata e mais lenta) e espere aparecer RUNNING (a primeira vez leva alguns minutos); depois mande a mensagem de novo.'
  }
  const unconfigured = attempts.every(
    (a) => a.outcome.kind === 'skipped' && (a.outcome.reason.kind === 'missingKey' || a.outcome.reason.kind === 'disabled'),
  )
  if (attempts.length > 0 && unconfigured) {
    return 'O modo Grátis não tem nenhum provedor configurado: toque em "Grátis: Auto-Free" para usar o Colab e depois em "Ligar GPU".'
  }
  return null
}

function skipText(kind: string): string {
  switch (kind) {
    case 'colabOff':
      return 'VM do Colab desligada ou ainda iniciando'
    case 'missingKey':
      return 'sem chave de API'
    case 'disabled':
      return 'sem endereço configurado'
    case 'coolingDown':
      return 'em quarentena'
    case 'noModel':
      return 'nenhum modelo encontrado'
    default:
      return kind
  }
}

let seq = 0
function newStreamId(): string {
  seq += 1
  return `trecompi-${Date.now().toString(36)}-${seq}`
}

// ── Chat ──────────────────────────────────────────────────────────────────

interface FetchInit {
  method?: string
  body?: string
  headers?: Record<string, string>
  signal?: AbortSignal
}

function splitBody(raw: string | undefined): { messages: unknown[]; params: Record<string, unknown>; stream: boolean } {
  const body = (raw ? JSON.parse(raw) : {}) as Record<string, unknown>
  const messages = Array.isArray(body.messages) ? body.messages : []
  const stream = body.stream === true
  const params: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(body)) {
    if (k !== 'model' && k !== 'messages' && k !== 'stream') params[k] = v
  }
  return { messages, params, stream }
}

async function chatOnce(messages: unknown[], params: Record<string, unknown>): Promise<Response> {
  const { invoke } = await import('@tauri-apps/api/core')
  try {
    const reply = await invoke<{ target: RouterTarget; body: unknown; attempts: RouterAttempt[] }>('router_chat', { messages, params })
    void announceAttempts(reply.attempts, reply.target)
    return jsonResponse(200, reply.body)
  } catch (err) {
    return routeErrorResponse(err)
  }
}

function chatStream(messages: unknown[], params: Record<string, unknown>, signal?: AbortSignal): Promise<Response> {
  return new Promise<Response>((resolve, reject) => {
    void (async () => {
      const { invoke, Channel } = await import('@tauri-apps/api/core')
      const encoder = new TextEncoder()
      let ctrl: ReadableStreamDefaultController<Uint8Array> | null = null
      let finished = false
      let delivered = false
      let currentId = ''
      let settled = false

      const cancelUpstream = () => {
        if (currentId) void invoke('router_chat_cancel', { streamId: currentId }).catch(() => undefined)
      }
      const finish = (error?: Error) => {
        if (finished) return
        finished = true
        try {
          if (error) ctrl?.error(error)
          else ctrl?.close()
        } catch {
          /* já fechado */
        }
      }
      const body = new ReadableStream<Uint8Array>({
        start(c) {
          ctrl = c
        },
        cancel() {
          finished = true
          cancelUpstream()
        },
      })
      const settle = (res: Response) => {
        if (settled) return
        settled = true
        resolve(res)
      }

      if (signal?.aborted) {
        reject(new DOMException('Aborted', 'AbortError'))
        return
      }
      signal?.addEventListener(
        'abort',
        () => {
          cancelUpstream()
          if (!settled) {
            settled = true
            reject(new DOMException('Aborted', 'AbortError'))
          }
          finish(new DOMException('Aborted', 'AbortError') as unknown as Error)
        },
        { once: true },
      )

      const midStreamFailure = async (message: string, target: RouterTarget, round: number) => {
        let next = 'o próximo perfil'
        try {
          const answer = await invoke<FailoverAnswer>('trigger_failover', { failedProfileId: target.profileId, reason: 'unreachable' })
          next = providerName(answer.target.profileId, answer.target.label)
        } catch {
          next = 'nenhum outro perfil disponível'
        }
        if (!delivered && round < MAX_RESENDS && !signal?.aborted) {
          notice(`${providerName(target.profileId, target.label)}: ${target.profileId === 'colab' ? 'túnel 127.0.0.1:11434 caiu' : 'conexão caiu'}. Reenviando por ${next}.`)
          void attempt(round + 1)
          return
        }
        notice(`${providerName(target.profileId, target.label)} caiu no meio da resposta. A próxima mensagem vai por ${next}.`, 'error')
        finish(new Error(`Trecompi: a conexão com ${providerName(target.profileId, target.label)} caiu no meio da resposta (${message}).`))
      }

      const attempt = async (round: number): Promise<void> => {
        if (finished) return
        const channel = new Channel<StreamEvent>()
        currentId = newStreamId()
        let target: RouterTarget | null = null
        channel.onmessage = (ev) => {
          if (finished) return
          switch (ev.type) {
            case 'start':
              target = ev.target
              void announceAttempts(ev.attempts, ev.target)
              settle(new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }))
              break
            case 'chunk':
              delivered = true
              ctrl?.enqueue(encoder.encode(ev.data))
              break
            case 'end':
            case 'cancelled':
              finish()
              break
            case 'error':
              if (target) void midStreamFailure(ev.message, target, round)
              else finish(new Error(ev.message))
              break
          }
        }
        try {
          await invoke('router_chat_stream', { messages, params, streamId: currentId, onEvent: channel })
        } catch (err) {
          // A cadeia inteira falhou antes do primeiro token (ou a requisição é inválida).
          const res = await routeErrorResponse(err)
          if (!settled) settle(res)
          else finish(new Error('Trecompi: o reenvio também falhou; nenhum perfil da fallback_chain respondeu.'))
        }
      }

      await attempt(0)
    })().catch((err) => reject(err instanceof Error ? err : new Error(String(err))))
  })
}

/**
 * O `fetch` do host reservado. `/models` lista o modelo `auto`; `POST
 * /chat/completions` vai para o roteador; o resto responde 404 (as sondas
 * opcionais do cliente OpenAI tratam isso como "não suportado").
 */
export async function trecompiFetch(url: string, init: FetchInit = {}): Promise<Response> {
  if (!isTauri()) {
    return jsonResponse(503, { error: { message: 'Trecompi: o roteador só existe no app (Tauri).' } })
  }
  const path = new URL(url).pathname.replace(/^\/v1/, '').replace(/\/+$/, '')
  const method = (init.method ?? 'GET').toUpperCase()
  if (path === '/models' && method === 'GET') {
    return jsonResponse(200, { object: 'list', data: [{ id: TRECOMPI_MODEL_ID, object: 'model', owned_by: 'trecompi' }] })
  }
  if (path === '/chat/completions' && method === 'POST') {
    let parts: ReturnType<typeof splitBody>
    try {
      parts = splitBody(init.body)
    } catch {
      return jsonResponse(400, { error: { message: 'Trecompi: corpo da requisição não é JSON.' } })
    }
    return parts.stream ? chatStream(parts.messages, parts.params, init.signal) : chatOnce(parts.messages, parts.params)
  }
  return jsonResponse(404, { error: { message: `Trecompi: rota não suportada (${method} ${path || '/'})` } })
}
