// @vitest-environment jsdom
/**
 * Trecompi (14.12.2026): "Tem que ter opção para ligar cpu". A VM sem GPU
 * gasta menos Compute Units, roda as ferramentas da Nuvem e um modelo pequeno
 * no chat. A barra mostra a escolha em todo lugar que antes dizia "GPU".
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const starts: unknown[] = []
const watchTitles: Array<string | undefined> = []
const listeners = new Map<string, (e: { payload: unknown }) => void>()
let finishStart: ((url: string) => void) | null = null

vi.mock('../../api/in-tauri', () => ({ isTauri: () => true }))
vi.mock('../../lib/trecompi/provider-setup', () => ({ selectTrecompiModel: () => undefined }))
vi.mock('../../lib/lu-native', () => ({
  remoteWatch: async (on: boolean, _text?: string, opts: { title?: string } = {}) => {
    if (on) watchTitles.push(opts.title)
    return true
  },
  rootfsImportFull: undefined,
  rootfsDownloadFull: undefined,
  rootfsDownloadAddons: undefined,
  rootfsCheckAddons: undefined,
  rootfsCancel: undefined,
}))
vi.mock('@tauri-apps/api/event', () => ({
  listen: async (channel: string, handler: (e: { payload: unknown }) => void) => {
    listeners.set(channel, handler)
    return () => listeners.delete(channel)
  },
}))
function fakeInvoke(cmd: string, args?: unknown): Promise<unknown> {
  switch (cmd) {
    case 'router_get_profiles':
      return Promise.resolve({ mode: 'paid' })
    case 'get_active_profile':
      return Promise.reject(new Error('nenhum perfil'))
    case 'colab_phase':
      return Promise.resolve({ phase: 'off' })
    case 'colab_check_usage':
      return Promise.resolve({ balance: 600, ratePerHour: 0, activeAssignments: 0 })
    case 'colab_start_gpu':
      starts.push(args)
      return new Promise((resolve) => {
        finishStart = resolve
      })
    default:
      return Promise.resolve(null)
  }
}

import { TrecompiControlBar } from '../TrecompiControlBar'

function emit(phase: unknown) {
  act(() => listeners.get('trecompi://colab')?.({ payload: { event: 'phase', phase } }))
}

beforeEach(() => {
  ;(window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = { invoke: fakeInvoke, transformCallback: () => 0 }
})

afterEach(() => {
  cleanup()
  starts.length = 0
  watchTitles.length = 0
  listeners.clear()
  finishStart = null
})

describe('Ligar CPU', () => {
  it('pede a VM sem GPU e a barra passa a falar de CPU', async () => {
    render(<TrecompiControlBar onNotice={() => undefined} openUrl={async () => undefined} />)
    await waitFor(() => expect(listeners.has('trecompi://colab')).toBe(true))

    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-power-cpu')))
    expect(starts).toEqual([expect.objectContaining({ cpu: true })])
    // Um início por vez: o botão de CPU some e o de GPU vira "Iniciando…".
    expect(screen.queryByTestId('m-trecompi-power-cpu')).toBeNull()
    expect(screen.getByTestId('m-trecompi-power').textContent).toBe('Iniciando…')

    emit({ phase: 'allocating', gpu: 'CPU' })
    expect(screen.getByTestId('m-trecompi-power-off').textContent).toBe('Desligar CPU')
    expect(screen.getByTestId('m-trecompi-mode').textContent).toBe('Pago: Colab CPU')

    emit({ phase: 'ready', gpu: 'CPU', model: 'qwen3:4b', base_url: 'http://127.0.0.1:11434/v1' })
    await act(async () => finishStart?.('http://127.0.0.1:11434/v1'))
    expect(screen.getByTestId('m-trecompi-gpu-state').textContent).toBe('RUNNING')
    expect(screen.getByTestId('m-trecompi-power-off').textContent).toBe('Desligar CPU')
    expect(watchTitles.at(-1)).toContain('CPU')
  })

  it('"Ligar GPU" continua pedindo a GPU', async () => {
    render(<TrecompiControlBar onNotice={() => undefined} openUrl={async () => undefined} />)
    await waitFor(() => expect(listeners.has('trecompi://colab')).toBe(true))

    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-power')))
    expect(starts).toEqual([expect.objectContaining({ cpu: false })])

    emit({ phase: 'ready', gpu: 'L4', model: 'qwen4', base_url: 'http://127.0.0.1:11434/v1' })
    await act(async () => finishStart?.('http://127.0.0.1:11434/v1'))
    expect(screen.getByTestId('m-trecompi-power-off').textContent).toBe('Desligar GPU')
    expect(screen.getByTestId('m-trecompi-mode').textContent).toBe('Pago: Colab Qwen 4')
  })
})
