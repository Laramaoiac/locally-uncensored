// @vitest-environment jsdom
/**
 * Trecompi (14.12.2026): "adicione um botão para baixar os repositórios
 * faltantes e instalá-los dentro do apk". O botão roda o bench-local.sh no
 * Linux do app (`bench_local_install`), mostra o andamento do evento
 * `trecompi://bench-local` e segura o app com o aviso na barra do Android.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { BenchEvent, BenchStatus, BenchSummary } from '../../lib/trecompi/bench-local'

const native = vi.hoisted(() => ({ watch: [] as Array<{ on: boolean; key?: string }> }))
const events = vi.hoisted(() => ({ handler: null as null | ((e: { payload: unknown }) => void) }))

vi.mock('../../api/in-tauri', () => ({ isTauri: () => true }))
vi.mock('../../lib/lu-native', () => ({
  remoteWatch: async (on: boolean, _text?: string, opts: { key?: string } = {}) => {
    native.watch.push({ on, key: opts.key })
    return true
  },
}))
vi.mock('@tauri-apps/api/event', () => ({
  listen: async (_name: string, handler: (e: { payload: unknown }) => void) => {
    events.handler = handler
    return () => {
      events.handler = null
    }
  },
}))

let status: BenchStatus
let hasKey = false
const calls: Array<[string, Record<string, unknown> | undefined]> = []
let finish: ((s: BenchSummary) => void) | null = null
let fail: ((e: unknown) => void) | null = null

function fakeInvoke(cmd: string, args?: Record<string, unknown>): Promise<unknown> {
  calls.push([cmd, args])
  switch (cmd) {
    case 'bench_local_status':
      return Promise.resolve(structuredClone(status))
    case 'trecompi_has_api_key':
      return Promise.resolve(hasKey)
    case 'trecompi_set_api_key':
      hasKey = true
      return Promise.resolve(null)
    case 'bench_local_cancel':
      return Promise.resolve(true)
    case 'bench_local_install':
      return new Promise((resolve, reject) => {
        finish = resolve as (s: BenchSummary) => void
        fail = reject
      })
    default:
      return Promise.reject(new Error(`comando inesperado ${cmd}`))
  }
}

import { TrecompiBenchLocal } from '../TrecompiBenchLocal'

const BASE: BenchStatus = {
  ready: true,
  running: false,
  reposTotal: 62,
  missingPublic: ['radare2', 'ghidra', 'SDL'],
  missingPrivate: ['pbdump.cpp', 'zorbie-engine-kt'],
  stepsTotal: 32,
  stepsOk: ['apt'],
  stepsFailed: ['cpp2il'],
  stepsPending: ['ghidra', 'jadx'],
  freeMib: 40_000,
}

const EMPTY: BenchSummary = { reposOk: [], reposFailed: [], reposPrivate: [], stepsOk: [], stepsFailed: [] }

// O componente carrega @tauri-apps/api/core e /event com import(): a
// primeira vez leva mais que algumas microtarefas.
async function flush() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 20))
  })
}

async function mount(show = true) {
  const notices: Array<[string, string | undefined]> = []
  render(<TrecompiBenchLocal onNotice={(t, tone) => notices.push([t, tone])} show={show} />)
  await flush()
  return notices
}

function emit(e: BenchEvent) {
  act(() => events.handler?.({ payload: e }))
}

beforeEach(() => {
  status = structuredClone(BASE)
  hasKey = false
  calls.length = 0
  native.watch.length = 0
  finish = fail = null
  ;(window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = { invoke: fakeInvoke, transformCallback: () => 0 }
})

afterEach(() => cleanup())

describe('Baixar o que falta no Linux local', () => {
  it('mostra o que falta, baixa, acompanha e resume', async () => {
    const notices = await mount()
    const button = screen.getByTestId('m-trecompi-local') as HTMLButtonElement
    // Sem token os privados não contam: 3 públicos; 1 falha + 2 pendentes.
    expect(button.textContent).toBe('Baixar o que falta (3 repositórios, 3 ferramentas)')

    await act(async () => fireEvent.click(button))
    expect(calls.some(([c, a]) => c === 'bench_local_install' && a?.mode === 'all')).toBe(true)
    expect(notices[0][0]).toContain('Baixando 3 repositórios e instalando 3 ferramentas')
    expect(screen.getByTestId('m-trecompi-local').textContent).toBe('Baixando a bancada…')
    expect(native.watch.at(-1)).toEqual({ on: true, key: 'bench-local' })

    emit({ kind: 'progress', phase: 'repos', index: 2, total: 3, name: 'ghidra' })
    expect(screen.getByTestId('m-trecompi-local-line').textContent).toBe('Baixando repositório 2 de 3: ghidra')
    emit({ kind: 'log', line: '[bancada] ghidra (2/3): ok' })
    expect(screen.getByTestId('m-trecompi-local-line').textContent).toBe('ghidra (2/3): ok')

    status = { ...BASE, missingPublic: [], stepsOk: ['apt', 'ghidra', 'jadx'], stepsFailed: ['cpp2il'], stepsPending: [] }
    await act(async () => {
      finish?.({ ...EMPTY, reposOk: ['radare2', 'ghidra', 'SDL'], reposPrivate: ['pbdump.cpp'], stepsOk: ['ghidra', 'jadx'], stepsFailed: ['cpp2il'] })
    })
    await flush()
    const done = notices.map(([t]) => t).find((t) => t.startsWith('Bancada local:'))
    expect(done).toBe('Bancada local: 3 repositórios baixados, 2 ferramentas instaladas. Privados sem token do GitHub: pbdump.cpp.')
    expect(screen.getByTestId('m-trecompi-local-failure').textContent).toContain('não instalaram: cpp2il')
    expect(native.watch.at(-1)).toEqual({ on: false, key: 'bench-local' })
    // O que sobrou (a etapa que falhou) continua no botão para tentar de novo.
    expect(screen.getByTestId('m-trecompi-local').textContent).toBe('Baixar o que falta (1 ferramenta)')
  })

  it('cancela e mostra o erro do Rust', async () => {
    const notices = await mount()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-local')))
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-local-cancel')))
    expect(calls.some(([c]) => c === 'bench_local_cancel')).toBe(true)
    await act(async () => fail?.('cancelado: o que já terminou ficou instalado; toque de novo para continuar'))
    await flush()
    expect(screen.getByTestId('m-trecompi-local-failure').textContent).toContain('cancelado')
    expect(notices.at(-1)).toEqual(['Bancada local: cancelado: o que já terminou ficou instalado; toque de novo para continuar', 'error'])
    expect(screen.getByTestId('m-trecompi-local').textContent).toBe('Baixar o que falta (3 repositórios, 3 ferramentas)')
  })

  it('guarda o token do GitHub no cofre e passa a contar os privados', async () => {
    await mount()
    fireEvent.click(screen.getByTestId('m-trecompi-local-token-toggle'))
    const input = screen.getByTestId('m-trecompi-local-token') as HTMLInputElement
    expect(input.type).toBe('password')
    fireEvent.change(input, { target: { value: '  segredo-de-teste  ' } })
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-local-token-save')))
    await flush()
    const set = calls.find(([c]) => c === 'trecompi_set_api_key')
    expect(set?.[1]).toEqual({ keyRef: 'trecompi.github', value: 'segredo-de-teste' })
    expect(screen.queryByTestId('m-trecompi-local-token')).toBeNull()
    expect(screen.queryByTestId('m-trecompi-local-token-toggle')).toBeNull()
    expect(screen.getByTestId('m-trecompi-local').textContent).toBe('Baixar o que falta (5 repositórios, 3 ferramentas)')
  })

  it('fica escondido com a bancada completa e com as ferramentas na nuvem', async () => {
    status = { ...BASE, missingPublic: [], missingPrivate: [], stepsOk: ['apt'], stepsFailed: [], stepsPending: [] }
    await mount()
    expect(screen.queryByTestId('m-trecompi-local')).toBeNull()
    cleanup()
    status = structuredClone(BASE)
    await mount(false)
    expect(screen.queryByTestId('m-trecompi-local')).toBeNull()
  })

  it('espera o Linux embarcado ficar pronto', async () => {
    status = { ...BASE, ready: false }
    await mount()
    expect((screen.getByTestId('m-trecompi-local') as HTMLButtonElement).disabled).toBe(true)
  })

  it('reaberto no meio, acompanha e mostra o fim pelo evento', async () => {
    status = { ...BASE, running: true }
    const notices = await mount(false)
    expect(screen.getByTestId('m-trecompi-local').textContent).toBe('Baixando a bancada…')
    expect(native.watch.at(-1)).toEqual({ on: true, key: 'bench-local' })
    status = { ...BASE, running: false, missingPublic: [], stepsFailed: [], stepsPending: [] }
    emit({ kind: 'finished', summary: { ...EMPTY, reposOk: ['radare2'], stepsOk: ['ghidra'] } })
    await flush()
    expect(notices.at(-1)?.[0]).toBe('Bancada local: 1 repositório baixado, 1 ferramenta instalada.')
    expect(native.watch.at(-1)).toEqual({ on: false, key: 'bench-local' })
  })
})
