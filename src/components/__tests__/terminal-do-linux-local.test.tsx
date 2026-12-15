// @vitest-environment jsdom
/**
 * Trecompi (14.12.2026): "Aparentemente ele precisa de um terminal".
 * Com o Linux local escolhido, o botão Terminal abre um bash do Debian:
 * o que se digita vai para term_write, a saída do shell aparece na tela,
 * a barra de teclas manda Ctrl+letra e Fechar encerra a sessão.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

type Call = { cmd: string; args: Record<string, unknown> }
const calls: Call[] = []
let channelCallback: ((raw: unknown) => void) | null = null
let typed: ((data: string) => void) | null = null
const written: string[] = []

vi.mock('../../api/in-tauri', () => ({ isTauri: () => true }))
let android = true
vi.mock('../../lib/device-kind', async (real) => ({
  ...(await real<typeof import('../../lib/device-kind')>()),
  isAndroid: () => android,
}))
vi.mock('../../lib/trecompi/provider-setup', () => ({ selectTrecompiModel: () => undefined }))
vi.mock('../../lib/lu-native', () => ({
  remoteWatch: async () => true,
  rootfsImportFull: undefined,
  rootfsDownloadFull: undefined,
  rootfsDownloadAddons: undefined,
  rootfsCheckAddons: undefined,
  rootfsCancel: undefined,
}))
vi.mock('@tauri-apps/api/event', () => ({ listen: async () => () => undefined }))
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit() {} } }))
vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    cols = 100
    rows = 30
    loadAddon() {}
    open() {}
    focus() {}
    attachCustomKeyEventHandler() {}
    onData(cb: (data: string) => void) {
      typed = cb
      return { dispose: () => { typed = null } }
    }
    write(data: string | Uint8Array) {
      written.push(typeof data === 'string' ? data : new TextDecoder().decode(data))
    }
    dispose() {}
  },
}))

function fakeInvoke(cmd: string, args: Record<string, unknown>): Promise<unknown> {
  calls.push({ cmd, args })
  switch (cmd) {
    case 'router_get_profiles':
      return Promise.resolve({ mode: 'free' })
    case 'get_active_profile':
      return Promise.reject(new Error('nenhum perfil'))
    case 'colab_phase':
      return Promise.resolve({ phase: 'idle' })
    default:
      return Promise.resolve(null)
  }
}

import { TrecompiControlBar } from '../TrecompiControlBar'
import { withCtrl } from '../TrecompiTerminal'

function shell(raw: object) {
  act(() => channelCallback?.(raw))
}

function sent(cmd: string) {
  return calls.filter((c) => c.cmd === cmd).map((c) => c.args)
}

beforeEach(() => {
  localStorage.setItem('trecompi.execTarget', 'local_proot')
  ;(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
    observe() {}
    disconnect() {}
  }
  ;(window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = {
    invoke: fakeInvoke,
    transformCallback: (cb: (raw: unknown) => void) => {
      channelCallback = cb
      return 7
    },
    unregisterCallback: () => undefined,
  }
})

afterEach(() => {
  cleanup()
  localStorage.clear()
  calls.length = 0
  written.length = 0
  channelCallback = null
  typed = null
  android = true
})

describe('Terminal do Linux local', () => {
  it('abre o bash, mostra a saída, manda o que se digita e fecha a sessão', async () => {
    render(<TrecompiControlBar onNotice={() => undefined} openUrl={async () => undefined} />)
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-terminal-open')))
    await waitFor(() => expect(sent('term_open')).toHaveLength(1))
    const open = sent('term_open')[0]
    expect(open).toMatchObject({ cols: 100, rows: 30, cwd: null })
    const id = open.id as string
    await waitFor(() => expect(screen.getByTestId('m-trecompi-terminal-status').textContent).toBe(''))

    shell({ index: 0, message: { type: 'output', data: btoa('root@trecompi:/workspace# ') } })
    expect(written.join('')).toContain('root@trecompi:/workspace# ')

    act(() => typed?.('ls\r'))
    await waitFor(() => expect(sent('term_write')).toContainEqual({ id, data: 'ls\r' }))

    fireEvent.click(screen.getByRole('button', { name: 'Control: vale para a próxima tecla' }))
    act(() => typed?.('c'))
    await waitFor(() => expect(sent('term_write')).toContainEqual({ id, data: '\x03' }))

    fireEvent.click(screen.getByRole('button', { name: 'Seta para cima' }))
    await waitFor(() => expect(sent('term_write')).toContainEqual({ id, data: '\x1b[A' }))

    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-terminal-close')))
    await waitFor(() => expect(sent('term_close')).toContainEqual({ id }))
    expect(screen.queryByTestId('m-trecompi-terminal-open')).toBeTruthy()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('avisa quando o shell termina e deixa abrir de novo', async () => {
    render(<TrecompiControlBar onNotice={() => undefined} openUrl={async () => undefined} />)
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-terminal-open')))
    await waitFor(() => expect(sent('term_open')).toHaveLength(1))

    shell({ index: 0, message: { type: 'exit', code: null, note: 'O Linux parou o shell: a RAM livre acabou.' } })
    expect(screen.getByTestId('m-trecompi-terminal-status').textContent).toContain('RAM')
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-terminal-again')))
    await waitFor(() => expect(sent('term_open')).toHaveLength(2))
    expect(sent('term_open')[1].id).not.toBe(sent('term_open')[0].id)
  })

  it('só aparece com o Linux local escolhido', async () => {
    localStorage.setItem('trecompi.execTarget', 'cloud_colab')
    render(<TrecompiControlBar onNotice={() => undefined} openUrl={async () => undefined} />)
    await waitFor(() => expect(screen.getByTestId('m-trecompi-exec-cloud').getAttribute('aria-checked')).toBe('true'))
    expect(screen.queryByTestId('m-trecompi-terminal-open')).toBeNull()
  })

  it('não aparece no iPhone, que não tem o Linux', async () => {
    android = false
    render(<TrecompiControlBar onNotice={() => undefined} openUrl={async () => undefined} />)
    await waitFor(() => expect(screen.getByTestId('m-trecompi-exec-local').getAttribute('aria-checked')).toBe('true'))
    expect(screen.queryByTestId('m-trecompi-terminal-open')).toBeNull()
  })
})

describe('withCtrl', () => {
  it('vira o código de controle da letra e deixa o resto como está', () => {
    expect(withCtrl('c')).toBe('\x03')
    expect(withCtrl('D')).toBe('\x04')
    expect(withCtrl('[')).toBe('\x1b')
    expect(withCtrl('1')).toBe('1')
    expect(withCtrl('\x1b[A')).toBe('\x1b[A')
  })
})
