// @vitest-environment jsdom
/**
 * Trecompi (14.12.2026): "Consigo utilizar minha mesa de recompilação nele?"
 * Com a VM ligada, "Instalar bancada" roda o bootstrap_workbench.sh do
 * antigravity-workbench-backup na VM e acompanha os blocos na barra.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const listeners = new Map<string, (e: { payload: unknown }) => void>()
let benchCalls = 0
let finishBench: { resolve: () => void; reject: (e: unknown) => void } | null = null

vi.mock('../../api/in-tauri', () => ({ isTauri: () => true }))
vi.mock('../../lib/trecompi/provider-setup', () => ({ selectTrecompiModel: () => undefined }))
vi.mock('../../lib/lu-native', () => ({
  remoteWatch: async () => true,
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
      return Promise.resolve({ phase: 'ready', gpu: 'CPU', model: 'qwen3:4b', base_url: 'http://127.0.0.1:11434/v1' })
    case 'colab_check_usage':
      return Promise.resolve({ balance: 600, ratePerHour: 0.08, activeAssignments: 1 })
    case 'colab_install_bench':
      benchCalls += 1
      return new Promise((resolve, reject) => {
        finishBench = { resolve: () => resolve(null), reject }
      })
    default:
      return Promise.resolve(null)
  }
}

import { TrecompiControlBar } from '../TrecompiControlBar'

function log(line: string) {
  act(() => listeners.get('trecompi://colab')?.({ payload: { event: 'log', line } }))
}

async function ready() {
  const notices: string[] = []
  render(<TrecompiControlBar onNotice={(t) => notices.push(t)} openUrl={async () => undefined} />)
  await waitFor(() => expect(screen.getByTestId('m-trecompi-gpu-state').textContent).toBe('RUNNING'))
  return notices
}

beforeEach(() => {
  ;(window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = { invoke: fakeInvoke, transformCallback: () => 0 }
})

afterEach(() => {
  cleanup()
  listeners.clear()
  benchCalls = 0
  finishBench = null
})

describe('Instalar bancada', () => {
  it('instala na VM ligada, mostra o bloco em andamento e depois "Bancada pronta"', async () => {
    const notices = await ready()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-bench')))
    expect(benchCalls).toBe(1)
    expect(screen.getByTestId('m-trecompi-bench').textContent).toBe('Instalando bancada…')
    expect((screen.getByTestId('m-trecompi-bench') as HTMLButtonElement).disabled).toBe(true)

    log('=== [Block 1.3b] Ghidra 12.2 Headless linked to isolated JDK 25 ===')
    expect(screen.getByTestId('m-trecompi-bench-line').textContent).toContain('Ghidra 12.2')

    await act(async () => finishBench?.resolve())
    expect(screen.getByTestId('m-trecompi-bench-ready').textContent).toBe('Bancada pronta')
    expect(screen.queryByTestId('m-trecompi-bench')).toBeNull()
    expect(notices.at(-1)).toContain('Nuvem (Colab)')
  })

  it('uma falha diz onde parou e deixa tentar de novo', async () => {
    await ready()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-bench')))
    log('[bancada] rodando o bootstrap_workbench.sh do antigravity-workbench-backup')
    await act(async () =>
      finishBench?.reject({ kind: 'bench', detail: 'parou em [Block 2.3] storytold/craft-anything (saída 1); toque em Instalar bancada para continuar de onde parou' }),
    )
    expect(screen.getByTestId('m-trecompi-bench-failure').textContent).toContain('Bancada na VM: parou em [Block 2.3]')
    fireEvent.click(screen.getByTestId('m-trecompi-bench-log-toggle'))
    expect(screen.getByTestId('m-trecompi-log').textContent).toContain('rodando o bootstrap_workbench.sh')

    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-bench')))
    expect(benchCalls).toBe(2)
  })

  it('não aparece com a VM desligada', async () => {
    render(<TrecompiControlBar onNotice={() => undefined} openUrl={async () => undefined} />)
    await waitFor(() => expect(screen.getByTestId('m-trecompi-gpu-state').textContent).toBe('RUNNING'))
    act(() => listeners.get('trecompi://colab')?.({ payload: { event: 'phase', phase: { phase: 'off' } } }))
    expect(screen.queryByTestId('m-trecompi-bench')).toBeNull()
  })
})
