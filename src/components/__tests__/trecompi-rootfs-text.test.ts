import { describe, expect, it } from 'vitest'
import { rootfsText } from '../TrecompiControlBar'

describe('rootfsText', () => {
  it('esconde a linha quando o Linux está pronto ou o estado ainda não chegou', () => {
    expect(rootfsText(null)).toBeNull()
    expect(rootfsText({ ready: true, prootPresent: true, progress: null })).toBeNull()
  })

  it('mostra a porcentagem durante a extração', () => {
    expect(
      rootfsText({ ready: false, prootPresent: true, progress: { state: 'extracting', done: 50, total: 200 } }),
    ).toBe('Preparando o Linux embarcado… 25%')
  })

  it('mostra o erro da extração', () => {
    expect(
      rootfsText({ ready: false, prootPresent: true, progress: { state: 'error', done: 0, total: 0, error: 'sem espaço' } }),
    ).toContain('sem espaço')
  })

  it('avisa quando o proot não veio no APK', () => {
    expect(rootfsText({ ready: false, prootPresent: false, progress: null })).toContain('libproot.so')
  })
})
