// @vitest-environment jsdom
/**
 * Trecompi (14.12.2026): "crie um app … instalando um Linux dentro dele, com
 * todos os repositórios instalados, para criar mesa de recompilação local sem
 * gargalos". A bancada completa vem em partes de uma release; o botão abre o
 * seletor, o RootfsService importa e a barra acompanha por `rootfs_status`.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { AddonsRun } from '../../lib/lu-native'
import type { AddonsCheck, RootfsProgress, RootfsStatus } from '../../lib/trecompi/rootfs-full'

const picker = vi.hoisted(() => ({ answer: null as { files: number } | null, calls: 0 }))
const gh = vi.hoisted(() => ({
  downloads: 0,
  addons: 0,
  cancels: 0,
  checks: 0,
  fail: '',
  runs: [] as Array<AddonsRun | undefined>,
  // O que o RootfsService grava em rootfs.addons.check ao conferir.
  check: null as null | ((now: number) => AddonsCheck),
}))

vi.mock('../../api/in-tauri', () => ({ isTauri: () => true }))
vi.mock('../../lib/lu-native', () => ({
  rootfsImportFull: async () => {
    picker.calls += 1
    return picker.answer
  },
  rootfsDownloadFull: async () => {
    if (gh.fail) throw new Error(gh.fail)
    gh.downloads += 1
  },
  rootfsDownloadAddons: async (run?: AddonsRun) => {
    if (gh.fail) throw new Error(gh.fail)
    gh.addons += 1
    gh.runs.push(run)
  },
  rootfsCheckAddons: async () => {
    gh.checks += 1
    status.addonsCheck = gh.check
      ? gh.check(Date.now())
      : { checked: Date.now(), metered: false, state: 'ok', version: 'fedcba9876543210', format: 2, baseMatches: true, current: true }
  },
  rootfsCancel: async () => {
    gh.cancels += 1
  },
}))

let status: RootfsStatus
let statusCalls = 0
let hasToken = false
const saved: string[] = []

function fakeInvoke(cmd: string, args?: Record<string, unknown>): Promise<unknown> {
  if (cmd === 'rootfs_status') {
    statusCalls += 1
    return Promise.resolve(structuredClone(status))
  }
  if (cmd === 'trecompi_has_api_key') {
    expect(args).toEqual({ keyRef: 'trecompi.github' })
    return Promise.resolve(hasToken)
  }
  if (cmd === 'trecompi_set_api_key') {
    saved.push(String(args?.value))
    hasToken = true
    return Promise.resolve(null)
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
  gh.downloads = 0
  gh.addons = 0
  gh.cancels = 0
  gh.checks = 0
  gh.fail = ''
  gh.runs = []
  gh.check = null
  localStorage.clear()
  hasToken = true
  saved.length = 0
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
    expect(button.textContent).toBe('Já baixei as partes')
    expect(button.disabled).toBe(false)

    await act(async () => fireEvent.click(button))
    expect(picker.calls).toBe(1)
    expect(notices[0][0]).toContain('Importando 6 arquivos')
    expect(screen.queryByTestId('m-trecompi-full')).toBeNull()
    const main = screen.getByTestId('m-trecompi-full-download') as HTMLButtonElement
    expect(main.disabled).toBe(true)
    expect(main.textContent).toBe('Importando bancada…')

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
    expect(screen.getByTestId('m-trecompi-full-download').textContent).toBe('Atualizar bancada completa')
    expect(screen.getByTestId('m-trecompi-full').textContent).toBe('Já baixei as partes')

    // Terminou: lê uma vez a conferência diária dos complementos e não fica
    // consultando o Rust à toa.
    await tick(3000)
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
    expect(screen.queryByTestId('m-trecompi-full-cancel')).toBeNull()
    fireEvent.click(screen.getByText('OK'))
    expect(screen.queryByTestId('m-trecompi-full-failure')).toBeNull()
  })

  it('um "done" de uma importação anterior não encerra a nova', async () => {
    status = { ...status, full: true, progress: progress({ state: 'done', done: 1, total: 1 }) }
    const notices = await mount()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full')))
    await tick()
    await tick()
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toBe('Esperando o serviço do Linux…')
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
    expect((screen.getByTestId('m-trecompi-full-download') as HTMLButtonElement).disabled).toBe(true)
    cleanup()
    status = structuredClone(BASE)
    await mount(false)
    expect(screen.queryByTestId('m-trecompi-full')).toBeNull()
    expect(screen.queryByTestId('m-trecompi-full-download')).toBeNull()
  })
})

describe('"Tipo uma zip para instalar": a bancada pronta direto do GitHub', () => {
  it('baixa, acompanha e instala sem escolher arquivos', async () => {
    const notices = await mount()
    const button = screen.getByTestId('m-trecompi-full-download') as HTMLButtonElement
    expect(button.textContent).toBe('Baixar bancada completa')
    expect(screen.queryByTestId('m-trecompi-full-token-toggle')).toBeNull()

    await act(async () => fireEvent.click(button))
    expect(gh.downloads).toBe(1)
    expect(picker.calls).toBe(0)
    expect(notices[0][0]).toContain('Baixando a bancada completa do GitHub')
    expect(button.disabled).toBe(true)

    status.progress = progress({ via: 'download', state: 'finding' })
    await tick()
    expect(button.textContent).toBe('Baixando bancada…')
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toBe('Procurando a bancada completa nas releases do GitHub…')

    status.progress = progress({ via: 'download', state: 'downloading', done: 1.5 * GIB, total: 6 * GIB })
    await tick()
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toBe('Baixando a bancada completa… 25% (1,5 GB de 6,0 GB)')
    expect(screen.getByTestId('m-trecompi-full-cancel').textContent).toBe('Parar download')

    status.progress = progress({ via: 'download', state: 'extracting', done: 3 * GIB, total: 6 * GIB })
    await tick()
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toContain('Extraindo a bancada completa… 50%')

    // A troca de rootfs não para no meio: sem "Cancelar".
    status.progress = progress({ via: 'download', state: 'merging' })
    await tick()
    expect(screen.queryByTestId('m-trecompi-full-cancel')).toBeNull()

    status = { ...status, full: true, version: '0123456789abcdef', progress: progress({ via: 'download', state: 'done', done: 1, total: 1 }) }
    await tick()
    expect(notices.at(-1)?.[0]).toBe('Bancada completa 0123456789abcdef baixada e instalada no Linux local.')
    expect(button.textContent).toBe('Atualizar bancada completa')
    expect(screen.queryByTestId('m-trecompi-full-line')).toBeNull()
  })

  it('sem token, pede um, guarda no cofre e então baixa', async () => {
    hasToken = false
    const notices = await mount()
    expect(screen.getByTestId('m-trecompi-full-token-toggle')).toBeTruthy()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full-download')))
    expect(gh.downloads).toBe(0)
    expect(notices.at(-1)?.[0]).toContain('release privada')

    const input = screen.getByTestId('m-trecompi-full-token') as HTMLInputElement
    expect(input.type).toBe('password')
    fireEvent.change(input, { target: { value: '  github_pat_teste  ' } })
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full-token-save')))
    await tick(0)
    expect(saved).toEqual(['github_pat_teste'])
    expect(screen.queryByTestId('m-trecompi-full-token')).toBeNull()
    expect(screen.queryByTestId('m-trecompi-full-token-toggle')).toBeNull()
    // O valor nunca aparece em aviso nenhum.
    expect(notices.some(([t]) => t.includes('github_pat_teste'))).toBe(false)

    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full-download')))
    expect(gh.downloads).toBe(1)
  })

  it('parar o download avisa que o que veio fica guardado', async () => {
    const notices = await mount()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full-download')))
    status.progress = progress({ via: 'download', state: 'downloading', done: 1, total: 10 })
    await tick()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full-cancel')))
    expect(gh.cancels).toBe(1)
    status.progress = progress({ via: 'download', state: 'cancelled', error: 'cancelado' })
    await tick()
    expect(notices.at(-1)).toEqual([
      'Download da bancada completa parado. O que já veio fica guardado: "Baixar bancada completa" continua de onde parou.',
      undefined,
    ])
    expect(screen.queryByTestId('m-trecompi-full-failure')).toBeNull()
    expect((screen.getByTestId('m-trecompi-full-download') as HTMLButtonElement).disabled).toBe(false)
  })

  it('mostra o erro do GitHub e o do plugin', async () => {
    const notices = await mount()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full-download')))
    status.progress = progress({ via: 'download', state: 'finding' })
    await tick()
    status.progress = progress({
      via: 'download',
      state: 'error',
      error: 'o token não tem acesso a a lista de releases em Laramaoiac/bancada-workbench-apk (HTTP 404)',
    })
    await tick()
    expect(screen.getByTestId('m-trecompi-full-failure').textContent).toContain('HTTP 404')
    expect(notices.at(-1)?.[1]).toBe('error')

    fireEvent.click(screen.getByText('OK'))
    gh.fail = 'O download não começou: este app não tem o serviço do Linux embarcado'
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full-download')))
    expect(screen.getByTestId('m-trecompi-full-failure').textContent).toContain('O download não começou')
    expect(screen.queryByTestId('m-trecompi-full-line')).toBeNull()
  })
})

describe('Complementos: os repositórios que a bancada só trazia como código', () => {
  it('só aparecem com a bancada completa instalada', async () => {
    await mount()
    expect(screen.queryByTestId('m-trecompi-addons-download')).toBeNull()
    cleanup()
    status = { ...status, full: true }
    await mount()
    expect(screen.getByTestId('m-trecompi-addons-download').textContent).toBe('Baixar complementos')
  })

  it('baixa, instala por cima da bancada e passa a oferecer a atualização', async () => {
    status = { ...status, full: true }
    const notices = await mount()
    const button = screen.getByTestId('m-trecompi-addons-download') as HTMLButtonElement
    await act(async () => fireEvent.click(button))
    expect(gh.addons).toBe(1)
    expect(gh.downloads).toBe(0)
    expect(notices[0][0]).toContain('Baixando os complementos')

    status.progress = progress({ via: 'addons', state: 'downloading', done: 1 * GIB, total: 4 * GIB })
    await tick()
    expect(button.textContent).toBe('Baixando complementos…')
    expect(button.disabled).toBe(true)
    expect((screen.getByTestId('m-trecompi-full-download') as HTMLButtonElement).textContent).toBe('Atualizar bancada completa')
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toBe('Baixando os complementos… 25% (1,0 GB de 4,0 GB)')
    expect(screen.getByTestId('m-trecompi-full-cancel').textContent).toBe('Parar download')

    // Aplicar por cima da bancada não para no meio.
    status.progress = progress({ via: 'addons', state: 'applying', done: 1, total: 2 })
    await tick()
    expect(button.textContent).toBe('Instalando complementos…')
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toContain('Instalando os complementos na bancada… 50%')
    expect(screen.queryByTestId('m-trecompi-full-cancel')).toBeNull()

    status = { ...status, addons: 'fedcba9876543210', progress: progress({ via: 'addons', state: 'done', version: 'fedcba9876543210' }) }
    await tick()
    expect(notices.at(-1)?.[0]).toContain('Complementos fedcba9876543210 instalados na bancada.')
    expect(button.textContent).toBe('Atualizar complementos')
    expect(button.disabled).toBe(false)
    expect(screen.queryByTestId('m-trecompi-full-line')).toBeNull()
  })

  it('sem token, pede um antes de baixar', async () => {
    status = { ...status, full: true }
    hasToken = false
    const notices = await mount()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-addons-download')))
    expect(gh.addons).toBe(0)
    expect(notices.at(-1)?.[0]).toContain('release privada')
    expect(screen.getByTestId('m-trecompi-full-token')).toBeTruthy()
  })

  it('parado ou com erro, a bancada segue como estava', async () => {
    status = { ...status, full: true }
    const notices = await mount()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-addons-download')))
    status.progress = progress({ via: 'addons', state: 'downloading', done: 1, total: 10 })
    await tick()
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-full-cancel')))
    expect(gh.cancels).toBe(1)
    status.progress = progress({ via: 'addons', state: 'cancelled', error: 'cancelado' })
    await tick()
    expect(notices.at(-1)?.[0]).toContain('Download dos complementos parado')
    expect(screen.queryByTestId('m-trecompi-full-failure')).toBeNull()

    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-addons-download')))
    status.progress = progress({ via: 'addons', state: 'finding' })
    await tick()
    status.progress = progress({
      via: 'addons',
      state: 'error',
      error: 'os complementos são para a bancada 1111111111111111; a instalada é 0123456789abcdef',
    })
    await tick()
    expect(screen.getByTestId('m-trecompi-full-failure').textContent).toContain('Complementos: os complementos são para a bancada')
    expect(notices.at(-1)?.[1]).toBe('error')
    expect(screen.getByTestId('m-trecompi-addons-download').textContent).toBe('Baixar complementos')
  })
})

describe('Complementos: conferência diária e atualização sozinha', () => {
  const MIB = 2 ** 20
  const NEW = '00aa11bb22cc33dd'

  function newer(over: Partial<AddonsCheck> = {}) {
    return (now: number): AddonsCheck => ({
      checked: now,
      metered: false,
      state: 'ok',
      tag: 'rootfs-addons-arm64-9',
      version: NEW,
      format: 2,
      baseMatches: true,
      current: false,
      failed: [],
      pieces: ['anaconda', 'estado'],
      bytes: 50 * MIB,
      staged: false,
      ...over,
    })
  }

  beforeEach(() => {
    status = { ...status, full: true, addons: 'fedcba9876543210', busy: false }
  })

  it('no Wi-Fi baixa só o que mudou e instala quando o Linux para', async () => {
    gh.check = newer()
    const notices = await mount()
    expect(gh.checks).toBe(1)
    await tick(3000)
    expect(gh.runs).toEqual([{ mode: 'download', wifiOnly: true }])
    expect(notices.at(-1)?.[0]).toContain('baixando só o que mudou no Wi-Fi')

    status.progress = progress({ via: 'addons', mode: 'download', state: 'downloading', done: 25 * MIB, total: 50 * MIB })
    await tick()
    expect(screen.getByTestId('m-trecompi-full-line').textContent).toBe(
      'Baixando a atualização dos complementos… 50% (25 MB de 50 MB)',
    )

    // Baixou com um terminal aberto: espera o Linux parar.
    status = { ...status, busy: true, progress: progress({ via: 'addons', mode: 'download', state: 'staged', version: NEW }) }
    await tick()
    expect(notices.at(-1)?.[0]).toContain(`Atualização dos complementos ${NEW} baixada`)
    expect(screen.getByTestId('m-trecompi-addons-waiting').textContent).toContain('Feche o terminal')
    await tick(30_000)
    expect(gh.runs).toHaveLength(1)

    status = { ...status, busy: false }
    await tick(15_000)
    expect(gh.runs.at(-1)).toEqual({ mode: 'apply' })
    expect(screen.queryByTestId('m-trecompi-addons-waiting')).toBeNull()

    status = { ...status, addons: NEW, progress: progress({ via: 'addons', mode: 'apply', state: 'done', version: NEW }) }
    await tick()
    expect(notices.at(-1)?.[0]).toContain(`Complementos ${NEW} instalados na bancada.`)
    await tick(60_000)
    expect(gh.runs).toHaveLength(2)
    expect(gh.checks).toBe(1)
  })

  it('em dados móveis pergunta antes, mostrando o tamanho', async () => {
    gh.check = newer({ metered: true })
    await mount()
    await tick(3000)
    expect(gh.runs).toHaveLength(0)
    expect(screen.getByTestId('m-trecompi-addons-offer').textContent).toContain(
      `Complementos novos (${NEW}): 50 MB para baixar. Você está em dados móveis.`,
    )
    await act(async () => fireEvent.click(screen.getByTestId('m-trecompi-addons-offer-yes')))
    expect(gh.runs).toEqual([{ mode: 'download' }])
    expect(screen.queryByTestId('m-trecompi-addons-offer')).toBeNull()
  })

  it('"Agora não" guarda a recusa desta versão', async () => {
    gh.check = newer({ metered: true })
    await mount()
    await tick(3000)
    fireEvent.click(screen.getByTestId('m-trecompi-addons-offer-no'))
    expect(screen.queryByTestId('m-trecompi-addons-offer')).toBeNull()
    cleanup()
    await mount()
    await tick(3000)
    expect(screen.queryByTestId('m-trecompi-addons-offer')).toBeNull()
    expect(gh.runs).toHaveLength(0)
  })

  it('com "Atualizar sozinho no Wi-Fi" desligado também pergunta no Wi-Fi', async () => {
    gh.check = newer()
    localStorage.setItem('trecompi.addons.autoWifi', '0')
    await mount()
    await tick(3000)
    expect(gh.runs).toHaveLength(0)
    const toggle = screen.getByTestId('m-trecompi-addons-auto') as HTMLInputElement
    expect(toggle.checked).toBe(false)
    expect(screen.getByTestId('m-trecompi-addons-offer').textContent).not.toContain('dados móveis')

    fireEvent.click(toggle)
    await tick(0)
    expect(localStorage.getItem('trecompi.addons.autoWifi')).toBe('1')
    expect(gh.runs).toEqual([{ mode: 'download', wifiOnly: true }])
  })

  it('uma conferência de menos de um dia não é refeita', async () => {
    status.addonsCheck = newer({ current: true })(Date.now() - 2 * 60 * 60 * 1000)
    await mount()
    await tick(10_000)
    expect(gh.checks).toBe(0)
    expect(gh.runs).toHaveLength(0)

    status.addonsCheck = newer({ current: true })(Date.now() - 25 * 60 * 60 * 1000)
    cleanup()
    await mount()
    expect(gh.checks).toBe(1)
  })
})
