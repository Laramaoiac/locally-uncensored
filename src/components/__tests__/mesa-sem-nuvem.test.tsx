// @vitest-environment jsdom
/**
 * Trecompi (16.12.2026): "É possível criar uma interface apenas para a mesa
 * de recompilação? Sem a necessidade do uso da máquina na nuvem?" A aba Mesa
 * abre um arquivo no Linux local, roda o motor da bancada (`mesa_run`),
 * mostra cada etapa do evento `trecompi://mesa`, segura o app enquanto roda e
 * entrega o relatório, o APK assinado e o .zip do resultado.
 *
 * Trecompi (23.12.2026): "apenas apresentando um arquivo, convertendo em
 * outro". A tela mostra em que o arquivo pode virar (`mesa_options`), converte
 * só para o destino escolhido, conta o que o cérebro decidiu, entrega cada
 * arquivo pronto e monta de novo um APK editado (`mesa_rebuild`).
 *
 * Do PDF "Pipeline de Port v2.2" (23.12.2026): o esforço que a pessoa escolhe
 * e o trabalho que parou no meio e continua (`mesa_continue`).
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import {
  applyMotorEvent,
  duration,
  newRun,
  resultText,
  runBlocker,
  size,
  terminalDir,
  type MesaEvent,
  type MesaJob,
  type MesaOptions,
  type MesaReport,
  type MesaRun,
  type MesaStatus,
} from '../../lib/trecompi/mesa'

const native = vi.hoisted(() => ({
  watch: [] as Array<{ on: boolean; key?: string }>,
  progress: null as null | ((p: unknown) => void),
  cancelled: 0,
  android: true,
}))
const events = vi.hoisted(() => ({ handler: null as null | ((e: { payload: unknown }) => void) }))

vi.mock('../../api/in-tauri', () => ({ isTauri: () => true }))
vi.mock('../../lib/device-kind', async (real) => ({
  ...(await real<typeof import('../../lib/device-kind')>()),
  isAndroid: () => native.android,
}))
vi.mock('../../lib/lu-native', () => ({
  remoteWatch: async (on: boolean, _text?: string, opts: { key?: string } = {}) => {
    native.watch.push({ on, key: opts.key })
    return true
  },
  on: async (_name: string, handler: (p: unknown) => void) => {
    native.progress = handler
    return () => {
      native.progress = null
    }
  },
  cancelModelImport: async () => {
    native.cancelled++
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
// Os botões da bancada têm testes próprios; aqui só ocupam o lugar.
vi.mock('../TrecompiFullBench', () => ({ TrecompiFullBench: (p: { autoUpdate?: boolean }) => <div data-testid="full-bench" data-auto={String(p.autoUpdate)} /> }))
vi.mock('../TrecompiBenchLocal', () => ({ TrecompiBenchLocal: () => <div data-testid="bench-local" /> }))
vi.mock('../TrecompiTerminal', () => ({
  default: ({ cwd, onClose }: { cwd?: string; onClose: () => void }) => (
    <button type="button" data-testid="terminal" data-cwd={cwd} onClick={onClose}>
      terminal
    </button>
  ),
}))

const JOB: MesaJob = {
  id: '20261216-101500-ab12-jogo-apk',
  name: 'jogo.apk',
  bytes: 3 * 2 ** 20,
  guestDir: '/workspace/mesa/20261216-101500-ab12-jogo-apk',
  guestInput: '/workspace/mesa/20261216-101500-ab12-jogo-apk/entrada/jogo.apk',
  guestOutput: '/workspace/mesa/20261216-101500-ab12-jogo-apk/saida',
  result: null,
  kindName: null,
  engine: null,
  resumable: false,
}

const REPORT: MesaReport = {
  text: 'Motor da bancada do Trecompi (revisão 2)\nResultado: semiautomático',
  data: {
    nome: 'APK Android',
    motor_nome: 'Unity (IL2CPP)',
    resultado: 'semiautomatico',
    segundos: 83,
    etapas: [
      { n: 1, id: 'apktool', titulo: 'Recursos e manifesto (apktool)', estado: 'ok', resumo: 'pronto' },
      { n: 2, id: 'il2cpp', titulo: 'Dump do IL2CPP', estado: 'pulada', resumo: 'il2cppdumper não está instalado' },
    ],
    decisoes: [{ n: 1, texto: 'Pela experiência aqui, começo pelo Il2CppDumper.' }],
    refazer: { pasta: 'apktool' },
    proximos: [{ texto: 'Instale a bancada completa para o Il2CppDumper', manual: false }],
  },
  files: [{ name: 'reempacotado', dir: true, bytes: 2048 }],
  products: [
    {
      name: 'jogo-assinado.apk',
      guestPath: `${JOB.guestOutput}/reempacotado/jogo-assinado.apk`,
      bytes: 2048,
      label: 'APK para instalar',
      checks: ['assinatura v2', 'alinhado'],
    },
  ],
}

const OPTIONS: MesaOptions = {
  tipo: 'apk',
  nome: 'APK Android',
  motor_nome: 'Unity (IL2CPP)',
  destinos: [
    { id: 'codigo', nome: 'Código-fonte', descricao: 'um .zip com o código legível', estado: 'pronto', motivo: null },
    { id: 'apk', nome: 'APK para instalar', descricao: 'um arquivo .apk assinado', estado: 'pronto', motivo: null },
    { id: 'projeto', nome: 'Projeto editável', descricao: 'um .zip que abre no editor do motor', estado: 'falta', motivo: 'falta o AssetRipper' },
  ],
}

let status: MesaStatus
const calls: Array<[string, Record<string, unknown> | undefined]> = []
let finishRun: ((r: string) => void) | null = null
let finishImport: ((j: MesaJob | null) => void) | null = null
let optionsReply: () => Promise<MesaOptions> = () => Promise.resolve(structuredClone(OPTIONS))

function fakeInvoke(cmd: string, args?: Record<string, unknown>): Promise<unknown> {
  calls.push([cmd, args])
  switch (cmd) {
    case 'mesa_status':
      return Promise.resolve(structuredClone(status))
    case 'mesa_report':
      return Promise.resolve(status.jobs.find((j) => j.id === args?.job)?.result ? structuredClone(REPORT) : { text: null, data: null, files: [], products: [] })
    case 'mesa_import':
      return new Promise((resolve) => {
        finishImport = resolve as (j: MesaJob | null) => void
      })
    case 'mesa_address': {
      if (args?.address === 'nada') return Promise.reject('isso não parece um endereço')
      status = { ...status, jobs: [{ ...JOB, id: '20261225-120000-aaaa-exemplo-com', name: 'exemplo.com.url', bytes: 44, engine: null, kindName: null }, ...status.jobs] }
      return Promise.resolve(structuredClone(status.jobs[0]))
    }
    case 'mesa_options':
      return optionsReply()
    case 'mesa_rebuild':
    case 'mesa_continue':
    case 'mesa_run':
      return new Promise((resolve) => {
        finishRun = resolve as (r: string) => void
      })
    case 'mesa_cancel':
      return Promise.resolve(true)
    case 'mesa_save_file':
    case 'mesa_export':
      return Promise.resolve('content://salvo')
    case 'mesa_delete':
      status = { ...status, jobs: status.jobs.filter((j) => j.id !== args?.job) }
      return Promise.resolve(null)
    default:
      return Promise.reject(new Error(`comando inesperado ${cmd}`))
  }
}

import { TrecompiMesa } from '../TrecompiMesa'

const BASE: MesaStatus = { ready: true, blocked: null, motorInstalled: null, motorBundled: 2, running: null, freeMib: 20_000, jobs: [] }

async function flush() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 20))
  })
}

async function mount() {
  const notices: Array<[string, string | undefined]> = []
  render(<TrecompiMesa onNotice={(t, tone) => notices.push([t, tone])} />)
  await flush()
  return notices
}

function emit(e: MesaEvent) {
  act(() => events.handler?.({ payload: e }))
}

beforeEach(() => {
  status = structuredClone(BASE)
  calls.length = 0
  native.watch.length = 0
  native.progress = null
  native.cancelled = 0
  native.android = true
  finishRun = finishImport = null
  optionsReply = () => Promise.resolve(structuredClone(OPTIONS))
  ;(window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = { invoke: fakeInvoke, transformCallback: () => 0 }
})

afterEach(() => cleanup())

describe('a aba Mesa', () => {
  it('põe um endereço na Mesa para clonar', async () => {
    optionsReply = () =>
      Promise.resolve({
        tipo: 'endereco',
        nome: 'Site',
        motor_nome: null,
        destinos: [{ id: 'aovivo', nome: 'APK do site ao vivo', descricao: 'abre o site de verdade', estado: 'baixa', motivo: 'precisa de internet' }],
      })
    const notices = await mount()
    const campo = screen.getByTestId('m-mesa-address') as HTMLInputElement
    const botao = screen.getByTestId('m-mesa-address-open') as HTMLButtonElement
    expect(botao.disabled).toBe(true)

    fireEvent.change(campo, { target: { value: 'nada' } })
    await act(async () => fireEvent.click(botao))
    expect(notices.at(-1)).toEqual(['Mesa: isso não parece um endereço', 'error'])
    expect(campo.value).toBe('nada')

    fireEvent.change(campo, { target: { value: 'exemplo.com' } })
    await act(async () => fireEvent.submit(campo.form!))
    await flush()
    expect(calls.find(([c, a]) => c === 'mesa_address' && a?.address === 'exemplo.com')).toBeTruthy()
    expect(campo.value).toBe('')
    expect(screen.getByTestId('m-mesa-job').getAttribute('aria-label')).toBe('exemplo.com')
    expect(screen.getByTestId('m-mesa-para-aovivo')).toBeTruthy()
    expect(screen.queryByTestId('m-mesa-reempacotar')).toBeNull()
  })

  it('abre um arquivo, roda o motor, acompanha as etapas e entrega o resultado', async () => {
    const notices = await mount()
    expect(screen.getByTestId('m-mesa-linux').textContent).toBe('Linux local pronto · motor revisão 2')
    expect(screen.getByTestId('m-mesa-empty')).toBeTruthy()
    // A conferência automática dos complementos fica só na barra do chat.
    expect(screen.getByTestId('full-bench').dataset.auto).toBe('false')

    await act(async () => fireEvent.click(screen.getByTestId('m-mesa-open')))
    const importId = calls.find(([c]) => c === 'mesa_import')?.[1]?.id as string
    expect(importId).toMatch(/^mesa-/)
    act(() => native.progress?.({ id: importId, fileName: 'jogo.apk', receivedBytes: 512, totalBytes: 1024 }))
    expect(screen.getByTestId('m-mesa-importing').textContent).toBe('Copiando jogo.apk: 50%')
    act(() => native.progress?.({ id: 'outro', fileName: 'x', receivedBytes: 1, totalBytes: 1 }))
    expect(screen.getByTestId('m-mesa-importing').textContent).toBe('Copiando jogo.apk: 50%')

    status = { ...BASE, jobs: [JOB] }
    await act(async () => finishImport?.(structuredClone(JOB)))
    await flush()
    expect(notices.at(-1)?.[0]).toBe('jogo.apk está na Mesa (3,0 MB). Toque em Rodar o motor.')
    expect(screen.getByTestId(`m-mesa-job-${JOB.id}`).getAttribute('aria-pressed')).toBe('true')

    fireEvent.click(screen.getByTestId('m-mesa-completo'))
    fireEvent.click(screen.getByTestId('m-mesa-reempacotar'))
    fireEvent.click(screen.getByTestId('m-mesa-completo'))
    await act(async () => fireEvent.click(screen.getByTestId('m-mesa-run')))
    expect(calls.find(([c]) => c === 'mesa_run')?.[1]).toEqual({ job: JOB.id, completo: false, reempacotar: false, para: null, esforco: null })
    expect(screen.getByTestId('m-mesa-run').textContent).toBe('Motor rodando…')
    expect(native.watch.at(-1)).toEqual({ on: true, key: 'mesa' })

    emit({ kind: 'motor', job: JOB.id, event: { ev: 'inicio', revisao: 2, arquivo: JOB.guestInput!, saida: JOB.guestOutput, completo: false } })
    emit({ kind: 'motor', job: JOB.id, event: { ev: 'tipo', tipo: 'apk', nome: 'APK Android', motor_jogo: 'unity_il2cpp', motor_nome: 'Unity (IL2CPP)', evidencias: [] } })
    emit({ kind: 'motor', job: JOB.id, event: { ev: 'etapa', n: 1, id: 'apktool', titulo: 'Recursos e manifesto (apktool)' } })
    emit({ kind: 'log', job: JOB.id, line: 'I: Decoding AndroidManifest.xml' })
    let progress = screen.getByTestId('m-mesa-progress').textContent ?? ''
    expect(screen.getByTestId('m-mesa-kind').textContent).toBe('APK Android · Unity (IL2CPP)')
    expect(progress).toContain('rodando Recursos e manifesto (apktool)')
    expect(progress).toContain('I: Decoding AndroidManifest.xml')
    emit({ kind: 'motor', job: JOB.id, event: { ev: 'etapa_fim', n: 1, id: 'apktool', estado: 'ok', resumo: 'pronto', segundos: 3, saida: null } })
    emit({ kind: 'motor', job: JOB.id, event: { ev: 'cerebro', n: 1, texto: 'O log diz: faltou memória (81%). Tento de outro jeito: jadx com menos linhas.' } })
    emit({ kind: 'motor', job: JOB.id, event: { ev: 'etapa', n: 2, id: 'jadx', titulo: 'Código Java (jadx)' } })
    progress = screen.getByTestId('m-mesa-progress').textContent ?? ''
    expect(progress).toContain('ok Recursos e manifesto (apktool) (3 s)')
    expect(progress).toContain('rodando Código Java (jadx)')
    // A decisão aparece entre a etapa que falhou e a que veio depois dela.
    expect(progress.indexOf('faltou memória')).toBeGreaterThan(progress.indexOf('Recursos e manifesto'))
    expect(progress.indexOf('faltou memória')).toBeLessThan(progress.indexOf('Código Java'))

    await act(async () => fireEvent.click(screen.getByTestId('m-mesa-cancel')))
    expect(calls.some(([c]) => c === 'mesa_cancel')).toBe(true)

    status = { ...BASE, jobs: [{ ...JOB, result: 'semiautomatico', kindName: 'APK Android', engine: 'Unity (IL2CPP)' }] }
    await act(async () => finishRun?.('semiautomatico'))
    await flush()
    expect(notices.at(-1)?.[0]).toBe('jogo.apk: Semiautomático: parte rodou, veja os próximos passos')
    expect(native.watch.at(-1)).toEqual({ on: false, key: 'mesa' })
    const report = screen.getByTestId('m-mesa-report').textContent ?? ''
    expect(report).toContain('Semiautomático')
    expect(report).toContain('1 min 23 s')
    expect(report).toContain('pulada Dump do IL2CPP')
    expect(report).toContain('Pela experiência aqui, começo pelo Il2CppDumper.')
    expect(report).toContain('APK para instalar · 2,0 KB')
    expect(report).toContain('Conferido: assinatura v2, alinhado')
    expect(report).toContain('Instale a bancada completa para o Il2CppDumper')
    expect(screen.getByTestId('m-mesa-run').textContent).toBe('Rodar de novo')

    await act(async () => fireEvent.click(screen.getByTestId('m-mesa-save-apk')))
    expect(calls.find(([c]) => c === 'mesa_save_file')?.[1]).toEqual({ job: JOB.id, path: `${JOB.guestOutput}/reempacotado/jogo-assinado.apk` })
    expect(notices.at(-1)?.[0]).toBe('jogo-assinado.apk salvo.')
    await act(async () => fireEvent.click(screen.getByTestId('m-mesa-export')))
    expect(calls.some(([c, a]) => c === 'mesa_export' && a?.job === JOB.id)).toBe(true)

    fireEvent.click(screen.getByTestId('m-mesa-text-toggle'))
    expect(screen.getByText(/Resultado: semiautomático/)).toBeTruthy()
  })

  it('mostra em que o arquivo pode virar e converte só para o destino escolhido', async () => {
    status = { ...BASE, jobs: [JOB] }
    await mount()
    expect(calls.filter(([c]) => c === 'mesa_options')).toEqual([['mesa_options', { job: JOB.id }]])
    expect(screen.getByTestId('m-mesa-kind').textContent).toBe('APK Android · Unity (IL2CPP)')
    expect((screen.getByTestId('m-mesa-para-tudo') as HTMLInputElement).checked).toBe(true)
    const missing = screen.getByTestId('m-mesa-para-projeto') as HTMLInputElement
    expect(missing.disabled).toBe(true)
    expect(screen.getByTestId('m-mesa-options').textContent).toContain('falta o AssetRipper')

    fireEvent.click(screen.getByTestId('m-mesa-para-codigo'))
    expect(screen.getByTestId('m-mesa-run').textContent).toBe('Converter: Código-fonte')
    expect(screen.queryByTestId('m-mesa-reempacotar')).toBeNull()
    await act(async () => fireEvent.click(screen.getByTestId('m-mesa-run')))
    expect(calls.find(([c]) => c === 'mesa_run')?.[1]).toMatchObject({ job: JOB.id, para: 'codigo' })
    await act(async () => finishRun?.('automatico'))
    await flush()
    // A lista não é pedida de novo a cada execução.
    expect(calls.filter(([c]) => c === 'mesa_options')).toHaveLength(1)
  })

  it('só oferece reempacotar quando o arquivo é um APK', async () => {
    optionsReply = () => Promise.resolve({ ...OPTIONS, tipo: 'ipa', nome: 'App de iPhone (IPA)' })
    status = { ...BASE, jobs: [JOB] }
    await mount()
    expect(screen.getByTestId('m-mesa-completo')).toBeTruthy()
    expect(screen.queryByTestId('m-mesa-reempacotar')).toBeNull()
  })

  it('sem a lista de destinos ainda dá para rodar tudo', async () => {
    optionsReply = () => Promise.reject(new Error('o motor não reconheceu o arquivo'))
    status = { ...BASE, jobs: [JOB] }
    await mount()
    expect(screen.queryByTestId('m-mesa-options')).toBeNull()
    expect(screen.getByTestId('m-mesa-job').textContent).toContain('o motor não reconheceu o arquivo')
    expect((screen.getByTestId('m-mesa-run') as HTMLButtonElement).disabled).toBe(false)
  })

  it('continua o trabalho que parou no meio, com o esforço escolhido', async () => {
    status = { ...BASE, jobs: [{ ...JOB, resumable: true }] }
    await mount()
    expect(screen.getByTestId(`m-mesa-job-${JOB.id}`).textContent).toContain('Parou no meio: dá para continuar')
    // Começar de novo continua possível, mas não é o botão principal.
    expect(screen.getByTestId('m-mesa-run').textContent).toBe('Rodar de novo')
    expect(screen.getByTestId('m-mesa-run').className).not.toContain('m-mesa-primary')

    fireEvent.change(screen.getByTestId('m-mesa-esforco'), { target: { value: 'N0' } })
    expect(screen.getByTestId('m-mesa-job').textContent).toContain('esquenta menos')
    await act(async () => fireEvent.click(screen.getByTestId('m-mesa-continue')))
    expect(calls.find(([c]) => c === 'mesa_continue')?.[1]).toEqual({ job: JOB.id, esforco: 'N0' })
    expect(calls.some(([c]) => c === 'mesa_run')).toBe(false)
    status = { ...BASE, jobs: [{ ...JOB, result: 'automatico' }] }
    await act(async () => finishRun?.('automatico'))
    await flush()
    expect(screen.queryByTestId('m-mesa-resume')).toBeNull()

    await act(async () => fireEvent.click(screen.getByTestId('m-mesa-run')))
    expect(calls.find(([c]) => c === 'mesa_run')?.[1]).toMatchObject({ job: JOB.id, esforco: 'N0' })
    await act(async () => finishRun?.('automatico'))
  })

  it('monta de novo o APK editado sem apagar o que a pessoa mudou', async () => {
    status = { ...BASE, jobs: [{ ...JOB, result: 'automatico' }] }
    await mount()
    fireEvent.click(screen.getByTestId('m-mesa-edit'))
    await flush()
    expect(screen.getByTestId('terminal').dataset.cwd).toBe(`${JOB.guestOutput}/apktool`)
    fireEvent.click(screen.getByTestId('terminal'))

    await act(async () => fireEvent.click(screen.getByTestId('m-mesa-rebuild')))
    expect(calls.find(([c]) => c === 'mesa_rebuild')?.[1]).toEqual({ job: JOB.id })
    expect(calls.some(([c]) => c === 'mesa_run')).toBe(false)
    expect(screen.getByTestId('m-mesa-run').textContent).toBe('Motor rodando…')
    await act(async () => finishRun?.('automatico'))
    await flush()
    expect(screen.getByTestId('m-mesa-products')).toBeTruthy()
  })

  it('abre o terminal na pasta do resultado e apaga só com a confirmação', async () => {
    status = { ...BASE, jobs: [{ ...JOB, result: 'automatico' }] }
    await mount()
    fireEvent.click(screen.getByTestId('m-mesa-job-terminal'))
    await flush()
    expect(screen.getByTestId('terminal').dataset.cwd).toBe(JOB.guestOutput)
    fireEvent.click(screen.getByTestId('terminal'))

    await act(async () => fireEvent.click(screen.getByTestId('m-mesa-delete')))
    expect(calls.some(([c]) => c === 'mesa_delete')).toBe(false)
    expect(screen.getByTestId('m-mesa-delete').textContent).toBe('Confirmar: apagar')
    await act(async () => fireEvent.click(screen.getByTestId('m-mesa-delete')))
    await flush()
    expect(calls.some(([c, a]) => c === 'mesa_delete' && a?.job === JOB.id)).toBe(true)
    expect(screen.queryByTestId('m-mesa-job')).toBeNull()
    expect(screen.getByTestId('m-mesa-empty')).toBeTruthy()
  })

  it('um motor que já rodava antes de abrir a tela avisa quando termina', async () => {
    status = { ...BASE, running: JOB.id, jobs: [JOB] }
    const notices = await mount()
    expect(screen.getByTestId('m-mesa-run').textContent).toBe('Motor rodando…')
    expect(native.watch.at(-1)).toEqual({ on: true, key: 'mesa' })
    status = { ...BASE, jobs: [{ ...JOB, result: 'automatico' }] }
    emit({ kind: 'finished', job: JOB.id, result: 'automatico' })
    await flush()
    expect(notices.at(-1)?.[0]).toBe('Mesa: Automático: tudo rodou sozinho')
  })

  it('sem o Linux local pronto não deixa abrir nem rodar', async () => {
    status = { ...BASE, ready: false, jobs: [JOB] }
    await mount()
    expect((screen.getByTestId('m-mesa-open') as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByTestId('m-mesa-run') as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByTestId('m-mesa-linux').textContent).toBe('Linux local sendo preparado')
  })

  it('fora do Android só explica', async () => {
    native.android = false
    await mount()
    expect(screen.getByTestId('m-mesa').textContent).toContain('Linux local do Trecompi Studio no Android')
    expect(calls).toEqual([])
  })
})

describe('o que a tela calcula', () => {
  it('aplica os eventos do motor na ordem das etapas', () => {
    let run: MesaRun = { ...newRun('j'), line: 'velha' }
    run = applyMotorEvent(run, { ev: 'etapa', n: 2, id: 'b', titulo: 'B' })
    run = applyMotorEvent(run, { ev: 'etapa', n: 1, id: 'a', titulo: 'A' })
    expect(run.steps.map((s) => s.n)).toEqual([1, 2])
    expect(run.line).toBe('')
    // O motor marca de novo uma etapa antiga (o retry do apktool b): vira aviso, o título fica.
    run = applyMotorEvent(run, { ev: 'etapa_fim', n: 1, id: 'a', estado: 'aviso', resumo: 'renomeei 40 recursos', segundos: 2, saida: null })
    expect(run.steps[0]).toMatchObject({ titulo: 'A', estado: 'aviso', resumo: 'renomeei 40 recursos' })
    run = applyMotorEvent(run, { ev: 'etapa_fim', n: 3, id: 'c', estado: 'ok', resumo: 'pronto', segundos: 1, saida: null })
    expect(run.steps.map((s) => s.id)).toEqual(['a', 'b', 'c'])
    run = applyMotorEvent(run, { ev: 'cerebro', n: 2, texto: 'Tento de outro jeito.' })
    expect(run.decisions).toEqual([{ n: 2, texto: 'Tento de outro jeito.' }])
    expect(applyMotorEvent(run, { ev: 'inicio', revisao: 2, arquivo: 'x', saida: 'y', completo: false })).toMatchObject({ steps: [], decisions: [] })
  })

  it('textos de tempo, tamanho e resultado', () => {
    expect(duration(12.4)).toBe('12 s')
    expect(duration(185)).toBe('3 min 5 s')
    expect(duration(3720)).toBe('1 h 2 min')
    expect(duration(undefined)).toBe('')
    expect(size(0)).toBe('0 B')
    expect(size(1536)).toBe('1,5 KB')
    expect(size(3 * 2 ** 30)).toBe('3,0 GB')
    expect(resultText(null)).toBe('Ainda não rodou')
    expect(resultText('manual')).toBe('Manual: o motor identificou, o trabalho é com você')
  })

  it('diz por que não dá para rodar', () => {
    expect(runBlocker(null, JOB)).toBe('Conferindo o Linux local…')
    expect(runBlocker({ ...BASE, blocked: 'complementos instalando' }, JOB)).toBe('complementos instalando')
    expect(runBlocker(BASE, { ...JOB, guestInput: null })).toContain('não terminou de copiar')
    expect(runBlocker({ ...BASE, running: 'outro' }, JOB)).toBe('O motor está rodando outro arquivo')
    expect(runBlocker(BASE, JOB)).toBeNull()
    expect(terminalDir(JOB)).toBe(JOB.guestDir)
    expect(terminalDir({ ...JOB, result: 'manual' })).toBe(JOB.guestOutput)
    expect(terminalDir({ ...JOB, resumable: true })).toBe(JOB.guestOutput)
  })
})
