#!/usr/bin/env bash
# Confere a bancada completa: roda cada ferramenta e mostra a versão, ou o
# erro. Não para na primeira falha; sai com o número de ferramentas que
# falharam. O resultado do build está em /opt/workbench/STATUS.txt.
# shellcheck source=env.sh
. /opt/workbench/scripts/env.sh

fails=0
check() {
  local name=$1 out
  shift
  if out=$(timeout 120 "$@" 2>&1); then
    printf 'ok     %-16s %s\n' "$name" "$(printf '%s\n' "$out" | sed -n '/[^[:space:]]/{s/^[[:space:]]*//;p;q}' | cut -c1-90)"
  else
    printf 'FALHA  %-16s %s\n' "$name" "$(printf '%s\n' "$out" | grep -v '^[[:space:]]*$' | tail -n 1 | cut -c1-90)"
    fails=$((fails + 1))
  fi
}

check java java -version
check javac javac -version
check jdk-25 "${GHIDRA_JAVA_HOME:-/opt/jdk-25}/bin/java" -version
check ghidra test -x /opt/ghidra/support/analyzeHeadless
check ghidra-arm64 sh -c 'ls /opt/ghidra/Ghidra/Features/Decompiler/os/linux_arm_64/decompile'
check sdkmanager sdkmanager --version
check aapt2 aapt2 version
check apktool apktool --version
check jadx jadx --version
check radare2 r2 -v
check python3 python3 --version
check lief python3 -c 'import lief; print(lief.__version__)'
check frida frida --version
check buildozer sh -c 'command -v buildozer'
check briefcase briefcase --version
check p4a sh -c 'command -v p4a'
check node node --version
check rea sh -c 'command -v rea'
check capacitor cap --version
check cordova env CI=true cordova --version --no-telemetry
check bubblewrap sh -c 'command -v bubblewrap'
check asar asar --version
check rustc rustc -V
check cargo-ndk cargo ndk --version
check cargo-tauri cargo tauri --version
check xbuild sh -c 'command -v x'
check craft-anything craft-anything-cli --version
check go go version
check ipsw ipsw version
check dotnet dotnet --list-sdks
check il2cppdumper sh -c 'command -v il2cppdumper'
check ilspycmd ilspycmd --version
check cpp2il sh -c 'command -v cpp2il'
check undertalemod sh -c 'command -v undertalemodcli'
check assetripper sh -c 'command -v assetripper'
check nebula sh -c 'command -v nebula'
check box64 box64 --version
check sdl3 pkg-config --modversion sdl3
check N64Recomp sh -c 'command -v N64Recomp'
check renpy sh -c 'command -v renpy'
check adb adb version

# Complementos (Linux → Baixar complementos): só os que compilaram.
done=/opt/workbench/COMPLEMENTOS.txt
addon() { [ -f "$done" ] && grep -qx "compilado $1" "$done"; }
addon AnacondaDecompiler && check anaconda sh -c 'command -v anaconda-decompile && /opt/bin/python2 --version'
addon blutter && check blutter sh -c 'command -v blutter'
addon GhidraMCP && check ghidra-mcp sh -c 'ghidra-mcp --help >/dev/null && ls -d /opt/ghidra/Ghidra/Extensions/GhidraMCP'
addon CTFAK2.0 && check ctfak sh -c 'command -v ctfak'
addon nuclearrt && check nuclearrt sh -c 'command -v nuclearrt-build'
addon SourceExplorer && check source-explorer sh -c 'command -v source-explorer'
addon gdsdecomp && check gdre-tools /opt/bench/gdre/godot --headless --version
addon ruffle && check ruffle sh -c 'ruffle-scanner --help >/dev/null && command -v ruffle-web'
addon FEX && check fex sh -c 'command -v FEX || command -v FEXInterpreter'

echo
[ -f /opt/workbench/STATUS.txt ] && cat /opt/workbench/STATUS.txt
[ -f "$done" ] && { echo; cat "$done"; }
exit "$fails"
