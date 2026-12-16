/**
 * T1 Mesa. Route /mesa, tab root (Trecompi Studio).
 *
 * A mesa de recompilação sozinha, sem a máquina da nuvem e sem IA: o Linux
 * local, os botões da bancada, os arquivos abertos na Mesa e o motor que
 * passa cada um por todas as ferramentas (components/TrecompiMesa.tsx).
 */
import { TrecompiMesa } from '../../../components/TrecompiMesa'
import { RootPage, toast } from '../../ui'

export default function MesaPage() {
  return (
    <RootPage title="Mesa" screen="mesa">
      <TrecompiMesa onNotice={(text, tone) => toast(text, { tone })} />
    </RootPage>
  )
}
