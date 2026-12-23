# Projetos que vão como código

Estes ficam em `/opt/workbench` para ler, continuar ou compilar com os seus
arquivos. Não viraram um comando porque dependem de um jogo que só você tem, ou
porque não rodam num Linux ARM64. O `repo-git NOME` traz o git de volta (os
complementos levam só os arquivos).

## Recompilação estática de jogos

Todos traduzem o executável do seu jogo para C antes de compilar. Nenhum traz
arquivo do jogo: sem a sua cópia não há o que compilar.

| Projeto                                   | Jogo                                 | Entra                                  | Sai                    | Situação dita pelo projeto          |
|-------------------------------------------|--------------------------------------|----------------------------------------|------------------------|-------------------------------------|
| d2recomp                                  | Diablo II: Lord of Destruction 1.13c | `Game.exe`, `D2*.dll`, `Storm.dll`…    | Linux e Android ARM64  | funciona no lançador Blizz4A        |
| saboteur-android                          | The Saboteur (GOG)                   | o executável de PC                     | Android ARM64          | só a documentação; em andamento     |
| Mewgatitos                                | Mewgenics 1.1.21239                  | `Mewgenics.exe` da Steam               | Android ARM64 (APK)    | jogável                             |
| tboi-recomp                               | Isaac: Repentance+ 1.9.7.20          | os arquivos da Steam                   | Android ARM64 (APK)    | jogável                             |
| the-browsing-of-isaac                     | Isaac: Repentance+                   | os arquivos da Steam                   | WebAssembly (navegador) | jogável                            |
| isaac-repentance-plus-native-aarch64      | Isaac: Repentance+ 1.9.7.20          | a pasta do jogo e o `.exe` sem DRM     | Linux ARM64 (PortMaster) | testado num aparelho só           |
| repentogxm                                | Isaac: Repentance                    | os arquivos de PC                      | PS Vita                | experimental                        |
| tboi-recomp-cleanroom                     | Isaac: Repentance+                   | —                                      | —                      | abandonado; virou o `tboi-recomp`   |

### Como começar

- **d2recomp:** `python3 tools/recomp.py PASTA_DO_JOGO gen` gera o C e `make`
  compila para o Linux. O `android/` tem o CMake do ARM64.
- **Mewgatitos:** o `tools/build.sh Mewgenics.exe` baixa as fontes fixadas e
  monta o APK. Foi feito para um Docker de PC com cerca de 20 GB livres. O celular
  não roda Docker.
- **the-browsing-of-isaac:** o passo a passo está em `docs/DEVELOPING.md`.
- **isaac-repentance-plus-native-aarch64:** em `BUILDING.md`, a seção
  "Linux / Docker".
- **repentogxm:** precisa do VitaSDK; veja `INSTALL.md`.

Para um jogo que não está aqui, o caminho parecido é o `N64Recomp` (Nintendo 64)
ou começar pelo Ghidra. Recompilar um jogo novo de PC é um projeto, não um
comando.

## Que não rodam num Linux ARM64

- **REPENTOGON:** extensão do Isaac para Windows. É uma DLL que entra no
  processo do jogo e só compila com o Visual Studio. Rode com o jogo no Winlator.
- **nxdumptool:** roda dentro de um Switch desbloqueado e copia os seus
  cartuchos e as suas chaves. O que ele gera entra no `nxextractor`, no `nsz` e no
  `nsc-builder` daqui.
- **SAK:** o repositório só tem programas de Windows, sem o código. O comando
  `sak` da bancada é outro programa: faz as mesmas funções com as ferramentas
  daqui.

## Material de estudo

- **linux-debugging:** guias curtos de GDB, bpftrace, rede e desempenho.
