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
# Privados: só com um token; sem ele ficam de fora sem falhar.
FULL_PRIVATE=(pbdump.cpp zorbie-engine-kt android-compose-template antigravity-workbench-backup)
# Também privado: no CI entra com --repo-dir (o workflow roda dentro dele);
# no celular o bench-local.sh clona com o token, como os de cima.
EXTRA_PRIVATE=(bancada-workbench-apk)
# Clonados com submódulos (o build do N64Recomp e o do UndertaleModCli, que
# usa o Underanalyzer, precisam; o love-android é modelo).
SUBMODULE_REPOS=(N64Recomp UndertaleModTool love-android)
# Branch que a bancada usa quando não é a padrão.
declare -A REPO_BRANCH=([locally-uncensored]=trecompi-studio)
# Os que não têm fork em $GITHUB_OWNER: clonados do projeto original.
declare -A REPO_SOURCE=(
  [smk]=roarc0/smk [patool]=wummel/patool [7zip]=ip7z/7zip [zip4j]=srikanth-lingala/zip4j
  [commons-compress]=apache/commons-compress [minizip-ng]=zlib-ng/minizip-ng [libarchive]=libarchive/libarchive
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
