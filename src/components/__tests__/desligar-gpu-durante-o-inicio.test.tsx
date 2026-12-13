// @vitest-environment jsdom
/**
 * Trecompi no S23 (13.12.2026): com "Ligar GPU" em andamento (até 40 min,
 * gastando Compute Units) o único botão ficava "Iniciando…" e travado. O
 * "Desligar GPU" agora existe durante o início, com a GPU ligada e quando o
 * Colab diz que há uma VM ativa (o app foi reinstalado com ela ligada).
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const calls: string[] = []
let activeAssignments = 0
let releaseStart: ((v: unknown) => void) | null = null
let failStart: ((e: unknown) => void) | null = null

vi.mock('../../api/in-tauri', () => ({ isTauri: () => true }))
vi.mock('../../lib/trecompi/provider-setup', () => ({ selectTrecompiModel: () => undefined }))
vi.mock('@tauri-apps/api/event', () => ({ listen: async () => () => undefined }))
// A ponte que o @tauri-apps/api/core real usa; um vi.mock do core não pega
// todos os import() simultâneos que o componente faz.
function fakeInvoke(cmd: string): Promise<unknown> {
  calls.push(cmd)
  switch (cmd) {
    case 'router_get_profiles':
      return Promise.resolve({ mode: 'paid' })
    case 'get_active_profile':
      return Promise.reject(new Error('nenhum perfil'))
    case 'colab_phase':
      return Promise.resolve({ phase: 'off' })
    case 'colab_check_usage':
      return Promise.resolve({ balance: 630.66, ratePerHour: 0, activeAssignments })
    case 'colab_start_gpu':
      return new Promise((resolve, reject) => {
        releaseStart = resolve
        failStart = reject
      })
    case 'colab_stop_gpu':
      failStart?.({ kind: 'cancelled' })
      return Promise.resolve(null)
    default:
      return Promise.resolve(null)
  }
}

import { TrecompiControlBar } from '../TrecompiControlBar'

beforeEach(() => {
  ;(window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = { invoke: fakeInvoke, transformCallback: () => 0 }
})

afterEach(() => {
  cleanup()
  calls.length = 0
  activeAssignments = 0
  releaseStart = null
  failStart = null
})

describe('Desligar GPU', () => {
  it('aparece e funciona enquanto a GPU ainda está iniciando', async () => {
    const notices: string[] = []
    render(<TrecompiControlBar onNotice={(t) => notices.push(t)} openUrl={async () => undefined} />)
    await waitFor(() => expect(screen.getByTestId('m-trecompi-power').textContent).toBe('Ligar GPU'))
    expect(screen.queryByTestId('m-trecompi-power-off')).toBeNull()

    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-power')))
    expect(screen.getByTestId('m-trecompi-power').textContent).toBe('Iniciando…')
    const off = screen.getByTestId('m-trecompi-power-off') as HTMLButtonElement
    expect(off.disabled).toBe(false)

    await act(async () => fireEvent.click(off))
    await waitFor(() => expect(calls).toContain('colab_stop_gpu'))
    await waitFor(() => expect(screen.getByTestId('m-trecompi-power').textContent).toBe('Ligar GPU'))
    expect(notices.some((n) => n.includes('GPU desligada'))).toBe(true)
    expect(notices.some((n) => n.includes('cancelado'))).toBe(false)
    expect(releaseStart).not.toBeNull()
  })

  it('aparece quando o Colab tem uma VM ativa que o app não ligou', async () => {
    activeAssignments = 1
    render(<TrecompiControlBar onNotice={() => undefined} openUrl={async () => undefined} />)
    await waitFor(() => expect(screen.getByTestId('m-trecompi-power-off')).toBeTruthy())
    expect(screen.getByTestId('m-trecompi-power').textContent).toBe('Ligar GPU')
  })
})
