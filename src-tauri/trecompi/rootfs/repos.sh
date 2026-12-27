# shellcheck shell=bash disable=SC2034
# Repositórios da bancada completa e como cloná-los. Lido pelo
# build-rootfs-arm64.sh (CI) e pelo bench-local.sh (botão do app, no Debian do
# celular); o app também lê as listas daqui para mostrar o que falta.
# Precisa de `log` definida por quem lê.

GITHUB_OWNER=Laramaoiac

# A lista do regen-repo-archives (antigravity-workbench-backup) mais o
# claude-skills.
FULL_REPOS=(
  Anaconda AnacondaDecompiler CTFAK CTFAK2.0 NebulaFD SourceExplorer
  Cpp2IL Il2CppDumper AssetRipper gdsdecomp UndertaleModTool Dumper-7 ILSpy hermes-dec blutter
  jadx Apktool AntiSplit-M asar
  IPA-Decrypt ipadecrypt fairplay-decrypt FairPlayed unfair carutil ipa-metadata ipsw
  ghidra GhidraMCP radare2 rea LIEF frida craft-anything
  N64Recomp Vajra PortBridge
  box64 FEX winlator darling touchHLE
  nuclearrt ruffle renpy love-android
  cargo-ndk xbuild SDL tauri capacitor cordova-android bubblewrap buildozer briefcase python-for-android
  uber-apk-signer locally-uncensored claude-skills
  # WAP32 (Claw, Gruntz, Get Medieval): formatos, OpenClaw, vídeos Smacker,
  # DirectDraw para o Wine
  libwap32 OpenClaw WapMap libsmacker smk cnc-ddraw DDrawCompat winlator-app
  # Descompactadores
  unpackerr xt ouch patool 7zip zip4j commons-compress minizip-ng libarchive
)
# As listas novas da mesa: vêm nos complementos (etapa repos2), não na bancada.
MESA_REPOS=(
  # Formatos, jogos e mídia
  binwalk kaitai_struct ImHex ImHex-Patterns repak UEViewer pbdump.cpp repkg
  hactool nstool 4NXCI-2026 NSC_BUILDER NxExtractor nsz nxdumptool SAK
  FFmpeg vgmstream MediaInfo Bento4 mpv
  # Motores de jogo
  love Player scummvm RetroArch
  J2ME-Loader GDevelop luajit-decompiler-v2 unluac hlbc ProjectorRays dirplayer-rs msg-tool universal-modder
  OnscripterYuri vineflower ValveResourceFormat gb-recompiled
  # Unreal 4 e 5
  retoc CUE4Parse kismet-analyzer uesave jmap marauder
  # Projetos de recompilação, para estudar e continuar
  PS2Recomp d2recomp saboteur-android repentogxm REPENTOGON Mewgatitos tboi-recomp tboi-recomp-cleanroom
  the-browsing-of-isaac isaac-repentance-plus-native-aarch64
  # Depuração
  pwndbg gef gdb-dashboard gdb-frontend gf seer rr drgn ProcDump-Linux bpftrace bcc strace heaptrack tracy
  PINCE renderdoc apitrace linux-debugging
)
# Destes vai só o programa pronto, em /opt/bench: o código passa de 1 GB. O
# comando repo-git NOME traz o de qualquer um.
MESA_SO_PRONTOS=(
  scummvm RetroArch renderdoc FFmpeg NSC_BUILDER ImHex ImHex-Patterns love tracy pwndbg gdb-frontend bcc Player MediaInfo
  J2ME-Loader GDevelop luajit-decompiler-v2 unluac hlbc ProjectorRays dirplayer-rs msg-tool universal-modder PS2Recomp
  OnscripterYuri vineflower ValveResourceFormat gb-recompiled retoc CUE4Parse kismet-analyzer uesave jmap marauder
)
# Privados: só com um token; sem ele ficam de fora sem falhar.
FULL_PRIVATE=(zorbie-engine-kt android-compose-template antigravity-workbench-backup)
# Também privado: no CI entra com --repo-dir (o workflow roda dentro dele);
# no celular o bench-local.sh clona com o token, como os de cima.
EXTRA_PRIVATE=(bancada-workbench-apk)
# Clonados com submódulos (o build do N64Recomp e o do UndertaleModCli, que
# usa o Underanalyzer, precisam; o love-android é modelo).
SUBMODULE_REPOS=(N64Recomp UndertaleModTool love-android nstool CUE4Parse kismet-analyzer)
# Branch que a bancada usa quando não é a padrão.
declare -A REPO_BRANCH=([locally-uncensored]=trecompi-studio)
# Os que não têm fork em $GITHUB_OWNER: clonados do projeto original.
declare -A REPO_SOURCE=(
  [smk]=roarc0/smk [patool]=wummel/patool [7zip]=ip7z/7zip [zip4j]=srikanth-lingala/zip4j
  [commons-compress]=apache/commons-compress [minizip-ng]=zlib-ng/minizip-ng [libarchive]=libarchive/libarchive
  [nsz]=nicoboss/nsz [nxdumptool]=DarkMatterCore/nxdumptool [SAK]=dezem/SAK
  [pwndbg]=pwndbg/pwndbg [gef]=hugsy/gef [gdb-dashboard]=cyrus-and/gdb-dashboard [gdb-frontend]=rohanrhu/gdb-frontend
  [gf]=nakst/gf [seer]=epasveer/seer [rr]=rr-debugger/rr [drgn]=osandov/drgn [ProcDump-Linux]=microsoft/ProcDump-Linux
  [bpftrace]=bpftrace/bpftrace [bcc]=iovisor/bcc [strace]=strace/strace [heaptrack]=KDE/heaptrack [tracy]=wolfpld/tracy
  [PINCE]=korcankaraokcu/PINCE [renderdoc]=baldurk/renderdoc [apitrace]=apitrace/apitrace
  [linux-debugging]=kmille/linux-debugging
  # Só para as etapas dos complementos, sem cópia em /opt/workbench
  [unrpyc]=CensoredUsername/unrpyc [pycdc]=zrax/pycdc [bundletool]=google/bundletool
  [jpexs-decompiler]=jindrapetrik/jpexs-decompiler
  [luajit-decompiler-v2]=marsinator358/luajit-decompiler-v2 [unluac]=viruscamp/unluac [hlbc]=Gui-Yom/hlbc
  [ProjectorRays]=ProjectorRays/ProjectorRays [dirplayer-rs]=igorlira/dirplayer-rs [OnscripterYuri]=YuriSizuku/OnscripterYuri
  [vineflower]=Vineflower/vineflower [ValveResourceFormat]=ValveResourceFormat/ValveResourceFormat [gb-recompiled]=arcanite24/gb-recompiled
  [msg-tool]=lifegpc/msg-tool [PS2Recomp]=ran-j/PS2Recomp
  [retoc]=trumank/retoc [uesave]=trumank/uesave [jmap]=trumank/jmap [kismet-analyzer]=trumank/kismet-analyzer
  [CUE4Parse]=FabianFG/CUE4Parse [marauder]=anantoni/marauder
)
# Projetos de outros donos com versões numeradas: a etapa usa a versão mais nova
# que casa com o padrão, não a ponta do branch, que muda todo dia. Lido pelo
# addon_pieces.py.
declare -A REPO_TAG=(
  [pwndbg]='[0-9]*' [gef]='[0-9]*' [gdb-dashboard]='v[0-9]*' [gdb-frontend]='v[0-9]*' [seer]='v[0-9]*' [rr]='[0-9]*'
  [drgn]='v[0-9]*' [ProcDump-Linux]='[0-9]*' [bpftrace]='v[0-9]*' [bcc]='v[0-9]*' [strace]='v[0-9]*' [heaptrack]='v[0-9]*'
  [tracy]='v[0-9]*' [PINCE]='v[0-9]*' [renderdoc]='v[0-9]*' [nsz]='[0-9]*'
  [unrpyc]='v[0-9]*' [bundletool]='[0-9]*' [jpexs-decompiler]='version[0-9]*'
  [ProjectorRays]='v[0-9]*' [msg-tool]='v[0-9]*' [PS2Recomp]='v[0-9]*'
  [retoc]='v[0-9]*' [uesave]='v[0-9]*' [marauder]='v[0-9]*'
)
# Apagados logo depois do clone. A chave privada de teste do minizip-ng faria a
# conferência de segredos da bancada recusar o rootfs.
declare -A REPO_DROP=([minizip-ng]="test/test.pem")

clone_repo() { # nome destino
  local r=$1 dst=$2 b=${REPO_BRANCH[$1]:-} try
  local url="https://github.com/${REPO_SOURCE[$1]:-$GITHUB_OWNER/$1}.git"
  local -a args=(-q --depth 1)
  [[ " ${SUBMODULE_REPOS[*]} " == *" $r "* ]] && args+=(--recurse-submodules --shallow-submodules --jobs 4)
  for try in 1 2 3; do
    rm -rf "$dst"
    if [[ -n $b ]] && git clone "${args[@]}" --branch "$b" "$url" "$dst"; then
      drop_files "$r" "$dst"
      return 0
    fi
    rm -rf "$dst"
    if git clone "${args[@]}" "$url" "$dst"; then
      drop_files "$r" "$dst"
      return 0
    fi
    log "  tentativa $try de $r falhou"
    sleep $((try * 15))
  done
  rm -rf "$dst"
  return 1
}

drop_files() { # nome destino
  local f
  for f in ${REPO_DROP[$1]:-}; do rm -f "$2/$f"; done
}

# Clone de repositório privado com o WORKBENCH_TOKEN só no ambiente do git:
# nada vai para o .git/config do clone (que o finalize_rootfs.py também confere).
private_clone() { # nome destino
  local auth
  auth=$(printf 'x-access-token:%s' "$WORKBENCH_TOKEN" | base64 -w0)
  rm -rf "$2"
  GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.https://github.com/.extraheader \
    GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $auth" \
    git clone -q --depth 1 "https://github.com/$GITHUB_OWNER/$1.git" "$2" 2>/dev/null && return 0
  rm -rf "$2"
  return 1
}
