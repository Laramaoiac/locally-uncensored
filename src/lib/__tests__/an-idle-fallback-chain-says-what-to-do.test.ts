/**
 * Trecompi no S23 (13.12.2026): logado no Colab, o "Oi" voltou só com
 * "Kaggle: sem endereço; OpenRouter: sem chave…", primeiro no modo Grátis e
 * depois no Pago com a GPU parada. Quando nada respondeu porque nada estava
 * pronto, o erro diz o que tocar.
 */
import { describe, it, expect } from 'vitest'
import { exhaustedHint, type RouterAttempt } from '../trecompi/router-transport'

const skip = (profileId: string, kind: string): RouterAttempt =>
  ({ profileId, outcome: { kind: 'skipped', reason: { kind } } }) as RouterAttempt

const freeChain = [skip('kaggle', 'disabled'), skip('openrouter', 'missingKey'), skip('groq', 'missingKey'), skip('cerebras', 'missingKey')]

describe('fallback_chain sem nada pronto', () => {
  it('no modo Pago com a GPU parada, manda ligar a GPU', () => {
    expect(exhaustedHint([skip('colab', 'colabOff'), ...freeChain])).toContain('Ligar GPU')
  })

  it('com a GPU ainda iniciando, manda esperar em vez de ligar de novo', () => {
    const hint = exhaustedHint([skip('colab', 'colabOff'), ...freeChain], 'starting')
    expect(hint).toContain('ainda está iniciando')
    expect(hint).not.toContain('Toque em "Ligar GPU"')
  })

  it('com o início da GPU falho, aponta o motivo na barra em vez de mandar esperar', () => {
    const hint = exhaustedHint([skip('colab', 'colabOff'), ...freeChain], 'failed')
    expect(hint).toContain('Registro')
    expect(hint).not.toContain('ainda está iniciando')
  })

  it('no modo Grátis sem chaves, manda passar para o Colab', () => {
    expect(exhaustedHint(freeChain)).toContain('Grátis: Auto-Free')
  })

  it('não inventa conselho quando um provedor tentou e falhou', () => {
    const failed = { profileId: 'groq', outcome: { kind: 'failed', reason: { kind: 'rateLimited' } } } as unknown as RouterAttempt
    expect(exhaustedHint([...freeChain.slice(0, 3), failed])).toBeNull()
    expect(exhaustedHint([])).toBeNull()
  })
})
