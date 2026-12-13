// @vitest-environment jsdom
/**
 * Trecompi no S23 (13.12.2026): o "Ligar GPU" falhou depois de "VM L4
 * alocada", o motivo só passou num toast que o aviso do chat cobriu, e o modo
 * tinha virado "Grátis". Agora o motivo fica em vermelho na barra, com o
 * registro do Colab, e ligar a GPU já escolhe o modo Pago.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const calls: string[] = []
const listeners = new Map<string, (e: { payload: unknown }) => void>()
let failStart: ((e: unknown) => void) | null = null

vi.mock('../../api/in-tauri', () => ({ isTauri: () => true }))
vi.mock('../../lib/trecompi/provider-setup', () => ({ selectTrecompiModel: () => undefined }))
vi.mock('@tauri-apps/api/event', () => ({
  listen: async (channel: string, handler: (e: { payload: unknown }) => void) => {
    listeners.set(channel, handler)
    return () => listeners.delete(channel)
  },
}))
function fakeInvoke(cmd: string): Promise<unknown> {
  calls.push(cmd)
  switch (cmd) {
    case 'router_get_profiles':
      return Promise.resolve({ mode: 'free' })
    case 'get_active_profile':
      return Promise.reject(new Error('nenhum perfil'))
    case 'colab_phase':
      return Promise.resolve({ phase: 'off' })
    case 'colab_check_usage':
      return Promise.resolve({ balance: 630.66, ratePerHour: 0, activeAssignments: 0 })
    case 'colab_start_gpu':
      return new Promise((_resolve, reject) => {
        failStart = reject
      })
    default:
      return Promise.resolve(null)
  }
}

import { TrecompiControlBar } from '../TrecompiControlBar'

function emit(payload: unknown) {
  act(() => listeners.get('trecompi://colab')?.({ payload }))
}

beforeEach(() => {
  ;(window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = { invoke: fakeInvoke, transformCallback: () => 0 }
})

afterEach(() => {
  cleanup()
  calls.length = 0
  listeners.clear()
  failStart = null
})

describe('início da GPU', () => {
  it('no modo Grátis, "Ligar GPU" passa para o Pago antes de subir a VM e trava a troca de modo', async () => {
    render(<TrecompiControlBar onNotice={() => undefined} openUrl={async () => undefined} />)
    await waitFor(() => expect(screen.getByTestId('m-trecompi-mode').textContent).toBe('Grátis: Auto-Free'))

    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-power')))
    await waitFor(() => expect(calls).toContain('colab_start_gpu'))
    expect(calls.indexOf('set_active_profile')).toBeGreaterThanOrEqual(0)
    expect(calls.indexOf('set_active_profile')).toBeLessThan(calls.indexOf('colab_start_gpu'))
    expect(screen.getByTestId('m-trecompi-mode').textContent).toBe('Pago: Colab Qwen 4')
    expect((screen.getByTestId('m-trecompi-mode') as HTMLButtonElement).disabled).toBe(true)
  })

  it('uma falha fica escrita na barra, com o registro do Colab', async () => {
    render(<TrecompiControlBar onNotice={() => undefined} openUrl={async () => undefined} />)
    await waitFor(() => expect(listeners.has('trecompi://colab')).toBe(true))
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-power')))
    await waitFor(() => expect(failStart).not.toBeNull())

    emit({ event: 'log', line: 'VM L4 alocada' })
    emit({ event: 'log', line: 'Error: pull model manifest: file does not exist' })
    const error = { kind: 'bootstrap', code: 'ERRO_PULL', detail: 'pulling manifest\n[trecompi] ERRO_PULL: m:tag' }
    emit({ event: 'phase', phase: { phase: 'failed', error } })
    await act(async () => failStart?.(error))

    const failure = await screen.findByTestId('m-trecompi-failure')
    expect(failure.textContent).toContain('baixar o modelo')
    expect(failure.textContent).toContain('ERRO_PULL: m:tag')
    expect(screen.queryByTestId('m-trecompi-log')).toBeNull()

    fireEvent.click(screen.getByTestId('m-trecompi-log-toggle'))
    expect(screen.getByTestId('m-trecompi-log').textContent).toContain('file does not exist')
  })
})
