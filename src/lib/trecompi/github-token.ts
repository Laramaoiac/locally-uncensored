/**
 * Trecompi Studio: o token do GitHub do Linux local, guardado no cofre do
 * Android (`trecompi.github`). Serve aos repositórios privados de "Baixar o
 * que falta" e ao download da bancada completa (release privada). A página
 * só sabe se ele existe; o valor nunca volta para ela.
 */
import { useCallback, useEffect, useState } from 'react'

/** Onde o token do GitHub fica no cofre do app. */
export const GITHUB_KEY_REF = 'trecompi.github'

const listeners = new Set<(has: boolean) => void>()

async function call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<T>(cmd, args)
}

/** Guarda o token e avisa todos os componentes que o usam. */
export async function saveGithubToken(value: string): Promise<void> {
  await call('trecompi_set_api_key', { keyRef: GITHUB_KEY_REF, value: value.trim() })
  for (const l of listeners) l(true)
}

/** Se há token guardado, e como guardar um, igual em todos os botões. */
export function useGithubToken(enabled = true): { hasToken: boolean; save: (value: string) => Promise<void> } {
  const [hasToken, setHasToken] = useState(false)

  useEffect(() => {
    if (!enabled) return
    let alive = true
    const update = (v: boolean) => {
      if (alive) setHasToken(v)
    }
    listeners.add(update)
    void call<boolean>('trecompi_has_api_key', { keyRef: GITHUB_KEY_REF })
      .then((v) => update(Boolean(v)))
      .catch(() => undefined)
    return () => {
      alive = false
      listeners.delete(update)
    }
  }, [enabled])

  const save = useCallback((value: string) => saveGithubToken(value), [])
  return { hasToken, save }
}
