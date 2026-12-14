/**
 * Trecompi Studio: o campo do token do GitHub (senha, sem autocompletar).
 * O valor vai para o cofre do Android e o campo esvazia em seguida.
 */
import { useState } from 'react'
import { saveGithubToken } from '../lib/trecompi/github-token'

export interface GithubTokenFormProps {
  /** Prefixo dos data-testid: `<prefixo>-token` e `<prefixo>-token-save`. */
  testId: string
  label: string
  onNotice: (text: string, tone?: 'default' | 'error') => void
  /** Depois de guardar: o aviso a mostrar. */
  savedText: string
  onSaved?: () => void
}

export function GithubTokenForm({ testId, label, onNotice, savedText, onSaved }: GithubTokenFormProps) {
  const [token, setToken] = useState('')

  const save = async () => {
    const value = token.trim()
    if (!value) return
    try {
      await saveGithubToken(value)
      onNotice(savedText)
      onSaved?.()
    } catch (e) {
      onNotice(`Token do GitHub: ${String(e)}`, 'error')
    } finally {
      setToken('')
    }
  }

  return (
    <form
      className="m-tcb-row"
      onSubmit={(e) => {
        e.preventDefault()
        void save()
      }}
    >
      <input
        type="password"
        autoComplete="off"
        spellCheck={false}
        placeholder="Token do GitHub (só leitura de conteúdo)"
        aria-label={label}
        value={token}
        onChange={(e) => setToken(e.target.value)}
        data-testid={`${testId}-token`}
      />
      <button type="submit" disabled={!token.trim()} data-testid={`${testId}-token-save`}>
        Guardar
      </button>
    </form>
  )
}
