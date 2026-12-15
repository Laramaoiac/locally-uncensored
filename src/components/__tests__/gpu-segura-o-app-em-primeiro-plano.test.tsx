// @vitest-environment jsdom
/**
 * Trecompi no S23 (13.12.2026): "Por que a sessão reinicia toda vez?". Fora
 * da tela o Android congelava o app e o `colab ssh` do preparo da VM caía;
 * ao voltar, o "Ligar GPU" começava do zero. Enquanto a GPU liga ou está
 * ligada, a barra segura o app com o serviço em primeiro plano.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const watch: Array<{ on: boolean; key?: string; wake?: boolean }> = []
const listeners = new Map<string, (e: { payload: unknown }) => void>()
let finishStart: ((url: string) => void) | null = null

vi.mock('../../api/in-tauri', () => ({ isTauri: () => true }))
vi.mock('../../lib/trecompi/provider-setup', () => ({ selectTrecompiModel: () => undefined }))
vi.mock('../../lib/lu-native', () => ({
  remoteWatch: async (on: boolean, _text?: string, opts: { key?: string; wake?: boolean } = {}) => {
    watch.push({ on, key: opts.key, wake: opts.wake })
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
function fakeInvoke(cmd: string): Promise<unknown> {
  switch (cmd) {
    case 'router_get_profiles':
      return Promise.resolve({ mode: 'paid' })
    case 'get_active_profile':
      return Promise.reject(new Error('nenhum perfil'))
    case 'colab_phase':
      return Promise.resolve({ phase: 'off' })
    case 'colab_check_usage':
      return Promise.resolve({ balance: 630.4, ratePerHour: 0, activeAssignments: 0 })
    case 'colab_start_gpu':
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
  watch.length = 0
  listeners.clear()
  finishStart = null
})

describe('GPU do Colab fora da tela', () => {
  it('segura o app com a CPU acordada enquanto liga, sem CPU quando ligada, e solta ao desligar', async () => {
    render(<TrecompiControlBar onNotice={() => undefined} openUrl={async () => undefined} />)
    await waitFor(() => expect(listeners.has('trecompi://colab')).toBe(true))
    expect(watch.some((w) => w.on)).toBe(false)

    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-power')))
    await waitFor(() => expect(watch.at(-1)).toEqual({ on: true, key: 'colab-gpu', wake: true }))

    emit({ phase: 'ready', gpu: 'L4', model: 'm', base_url: 'http://127.0.0.1:11434/v1' })
    await act(async () => finishStart?.('http://127.0.0.1:11434/v1'))
    await waitFor(() => expect(watch.at(-1)).toEqual({ on: true, key: 'colab-gpu', wake: false }))

    emit({ phase: 'off' })
    await waitFor(() => expect(watch.at(-1)).toEqual({ on: false, key: 'colab-gpu', wake: undefined }))
  })
})
