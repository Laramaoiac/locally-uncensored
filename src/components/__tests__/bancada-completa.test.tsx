// @vitest-environment jsdom
/**
 * Trecompi (14.12.2026): "crie um app … instalando um Linux dentro dele, com
 * todos os repositórios instalados, para criar mesa de recompilação local sem
 * gargalos". A bancada completa vem em partes de uma release; o botão abre o
 * seletor, o RootfsService importa e a barra acompanha por `rootfs_status`.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { RootfsProgress, RootfsStatus } from '../../lib/trecompi/rootfs-full'

const picker = vi.hoisted(() => ({ answer: null as { files: number } | null, calls: 0 }))

vi.mock('../../api/in-tauri', () => ({ isTauri: () => true }))
vi.mock('../../lib/lu-native', () => ({
  rootfsImportFull: async () => {
    picker.calls += 1
    return picker.answer
  },
}))

let status: RootfsStatus
let statusCalls = 0

function fakeInvoke(cmd: string): Promise<unknown> {
  if (cmd === 'rootfs_status') {
    statusCalls += 1
    return Promise.resolve(structuredClone(status))
  }
  return Promise.reject(new Error(`comando inesperado ${cmd}`))
}

import { TrecompiFullBench } from '../TrecompiFullBench'

const BASE: RootfsStatus = { ready: true, full: false, version: '9ae7c7f7ed3de732', prootPresent: true, progress: null }
const GIB = 2 ** 30

function progress(p: Partial<RootfsProgress>): RootfsProgress {
  return { kind: 'import', state: 'verifying', done: 0, total: 0, version: '0123456789abcdef', ...p }
}

async function tick(ms = 2000) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

async function mount(show = true) {
  const notices: Array<[string, string | undefined]> = []
  render(<TrecompiFullBench onNotice={(t, tone) => notices.push([t, tone])} show={show} />)
  await tick(0)
  return notices
}

beforeEach(() => {
  vi.useFakeTimers()
  status = structuredClone(BASE)
  statusCalls = 0
  picker.answer = { files: 6 }
  picker.calls = 0
  ;(window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = { invoke: fakeInvoke, transformCallback: () => 0 }
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('Bancada completa no Linux local', () => {
  it('importa as partes escolhidas e acompanha até instalar', async () => {
    const notices = await mount()
    const button = screen.getByTestId('m-trecompi-full') as HTMLButtonElement
    expect(button.textContent).toBe('Bancada completa')
    expect(button.disabled).toBe(false)

    await act(async () => fireEvent.click(button))
    expect(picker.calls).toBe(1)
    expect(notices[0][0]).toContain('Importando 6 arquivos')
    expect(button.disabled).toBe(true)
    expect(button.textContent).toBe('Importando bancada…')

    status.progress = progress({ state: 'verifying', done: 5 * GIB, total: 10 * GIB })
    await tick()
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toBe('Conferindo as partes (sha256)… 50% de 10,0 GB')

    status.progress = progress({ state: 'extracting', done: 2.5 * GIB, total: 10 * GIB })
    await tick()
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toBe(
      'Extraindo a bancada completa… 25% (2,5 GB de 10,0 GB compactados)',
    )

    status.progress = progress({ state: 'merging' })
    await tick()
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toContain('/root, /home e /opt/workbench')

    status = { ...status, full: true, version: '0123456789abcdef', progress: progress({ state: 'done', done: 1, total: 1 }) }
    await tick()
    expect(notices.at(-1)?.[0]).toBe(
      'Bancada completa 0123456789abcdef instalada no Linux local. As partes baixadas já podem ser apagadas.',
    )
    expect(screen.queryByTestId('m-trecompi-full-line')).toBeNull()
    expect(screen.getByTestId('m-trecompi-full-ready').textContent).toBe('Bancada completa')
    expect(screen.getByTestId('m-trecompi-full').textContent).toBe('Atualizar bancada completa')

    // Terminou: não fica consultando o Rust à toa.
    const calls = statusCalls
    await tick(10_000)
    expect(statusCalls).toBe(calls)
  })

  it('mostra a falha do serviço e o rootfs antigo segue em uso', async () => {
    const notices = await mount()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full')))
    status.progress = progress({ state: 'extracting', done: 1, total: 10 })
    await tick()
    status.progress = progress({ state: 'error', error: 'falta espaço: a bancada completa precisa de 14,2 GB livres e há 3,1 GB' })
    await tick()

    const failure = screen.getByTestId('m-trecompi-full-failure')
    expect(failure.textContent).toContain('falta espaço')
    expect(notices.at(-1)).toEqual([
      'Bancada completa: falta espaço: a bancada completa precisa de 14,2 GB livres e há 3,1 GB',
      'error',
    ])
    expect((screen.getByTestId('m-trecompi-full') as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(screen.getByText('OK'))
    expect(screen.queryByTestId('m-trecompi-full-failure')).toBeNull()
  })

  it('um "done" de uma importação anterior não encerra a nova', async () => {
    status = { ...status, full: true, progress: progress({ state: 'done', done: 1, total: 1 }) }
    const notices = await mount()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full')))
    await tick()
    await tick()
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toBe('Esperando o serviço de importação…')
    expect(notices).toHaveLength(1)

    status.progress = progress({ state: 'verifying', version: 'fedcba9876543210' })
    await tick()
    status.progress = progress({ state: 'done', done: 1, total: 1, version: 'fedcba9876543210' })
    await tick()
    expect(notices.at(-1)?.[0]).toContain('fedcba9876543210 instalada')
  })

  it('reaberto no meio de uma importação, acompanha sem novo toque', async () => {
    status.progress = progress({ state: 'extracting', done: 3 * GIB, total: 6 * GIB })
    const notices = await mount(false)
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toContain('50%')
    status = { ...status, full: true, progress: progress({ state: 'done', done: 1, total: 1 }) }
    await tick()
    expect(notices.at(-1)?.[0]).toContain('instalada')
    expect(picker.calls).toBe(0)
  })

  it('seletor fechado: nada começa', async () => {
    picker.answer = null
    const notices = await mount()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full')))
    expect(notices).toHaveLength(0)
    expect((screen.getByTestId('m-trecompi-full') as HTMLButtonElement).disabled).toBe(false)
    expect(screen.queryByTestId('m-trecompi-full-line')).toBeNull()
  })

  it('espera o Linux do APK ficar pronto e some com as ferramentas na Nuvem', async () => {
    status = { ...status, ready: false, progress: { kind: 'extract', state: 'extracting', done: 1, total: 4 } }
    await mount()
    expect((screen.getByTestId('m-trecompi-full') as HTMLButtonElement).disabled).toBe(true)
    cleanup()
    status = structuredClone(BASE)
    await mount(false)
    expect(screen.queryByTestId('m-trecompi-full')).toBeNull()
  })
})
