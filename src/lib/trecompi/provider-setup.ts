/**
 * Trecompi Studio: garante a entrada "Trecompi" na lista de provedores
 * OpenAI-compatíveis e escolhe o modelo dela para o chat.
 *
 * A entrada aponta para o host reservado de router-transport.ts; o modelo é
 * `openai:<entryId>::auto` (api/providers/model-name.ts), e quem decide o
 * modelo real é o roteador em Rust.
 */
import { prefixModelName } from '../../api/providers/model-name'
import { useModelStore } from '../../stores/modelStore'
import { useProviderStore } from '../../stores/providerStore'
import { TRECOMPI_BASE, TRECOMPI_MODEL_ID } from './router-transport'

/** A entrada do Trecompi (criada se faltar, religada se estiver desligada). */
export function ensureTrecompiEntry(): string {
  const store = useProviderStore.getState()
  const found = store.openaiEntries.find((e) => e.baseUrl === TRECOMPI_BASE && typeof e.entryId === 'string')
  if (found?.entryId) {
    if (!found.enabled) store.updateOpenAIEntry(found.entryId, { enabled: true, disabledByUser: false })
    return found.entryId
  }
  return store.addOpenAIEntry({ name: 'Trecompi', baseUrl: TRECOMPI_BASE, isLocal: false })
}

export function trecompiModelName(entryId: string): string {
  return prefixModelName('openai', TRECOMPI_MODEL_ID, entryId)
}

export function isTrecompiModel(name: string | null | undefined): boolean {
  if (!name) return false
  const entry = useProviderStore.getState().openaiEntries.find((e) => e.baseUrl === TRECOMPI_BASE)
  return !!entry?.entryId && name === trecompiModelName(entry.entryId)
}

/**
 * Põe o Trecompi como modelo do chat. Sem `force`, só quando não há modelo
 * escolhido: no Android não existe mais o motor local, então um chat sem
 * modelo cai aqui, mas uma escolha do usuário por outro provedor fica.
 */
export function selectTrecompiModel(force: boolean): string {
  const name = trecompiModelName(ensureTrecompiEntry())
  const models = useModelStore.getState()
  if (force || !models.activeModel) models.setActiveModel(name)
  return name
}
