# shellcheck shell=bash
# Complementos das listas novas da mesa: formatos, jogos, mídia e depuração.
# Lido pelo addons.sh, que roda cada função addon_* numa camada própria (uma
# peça do pacote). As ferramentas que só existiam para Windows têm o porte em
# portes/; as funções citam cada arquivo de lá pelo nome, que é como o
# addon_pieces.py sabe que uma peça mudou.

KSC_VERSION=0.11
KSC_SHA256=ff89389d9dc9e770d78a24af328763cb1f8e7b31ce7766c9edf10669a060f2a2
SASQUATCH_TAG=sasquatch-v4.5.1-5
declare -A SASQUATCH_SHA256=(
  [arm64]=edd1f9464469195061e7d254e7dcdb7cdae0ed6a55f2089d6d847bc3470cb145
  [amd64]=23191cb530bed01e9f00b9a28a74d03db057fb111e13ce5fb383356c1fdf7e6c
)
SSE2NEON_TAG=v1.9.1
NXFORMAT_REPO=https://github.com/fab918/nxformat.git
ZIG_VERSION=0.14.1
ZIG_TARGETS="aarch64-linux-musl x86_64-linux-musl x86_64-windows-gnu aarch64-macos x86_64-macos wasm32-wasi"
CTRANSLATE2_VERSION=4.9.4
SENTENCEPIECE_VERSION=0.2.3
NUMPY_VERSION=2.5.5
FONTTOOLS_VERSION=4.69.1
UNITYPY_VERSION=1.10.18
BROTLI_VERSION=1.2.1
PILLOW_VERSION=13.0.0
# O detector de voz Silero, tirado do pacote oficial do PyPI.
SILERO_URL=https://files.pythonhosted.org/packages/45/e4/5b8e7edbd7dd64c56a5f2b6794cef3479a9cf6953cd369386a94e5a45f21/silero_vad-6.3-py3-none-any.whl
SILERO_SHA256=4ac390372ab796e13051684f3f61bb87e2ee49ed947626285f4d55a19e6a3b90
# A prova do legendar: o menor Whisper e 11 s de um discurso em domínio público.
LLAMA_TAG=b13710
WHISPER_PROVA=Systran/faster-whisper-tiny@d90ca5fe260221311c53c58e660288d3deb8d356
DISCURSO_URL=https://huggingface.co/datasets/Xenova/transformers.js-docs/resolve/542437c29cc5273cfd29e25c77696f2b349badd7/jfk.wav
DISCURSO_SHA256=aa81c2552465568567e670f3823117e633900d16bd6202346a72f3c8464c74c8
LOVE_APK=11.5
LOVE_APK_SHA256=c9d28a1e603b6b6067bf5abf16239e566e1c492c034e7da6c05f1f14f4f9b117
# A release do bancada-workbench-apk com os modelos compilados lá.
MODELOS_TAG=modelos-android-4
declare -A MODELOS_SHA256=(
  [easyrpg-0.8.1.apk]=f8817237e037938c9a998b38c8567da206e5eaa3d23b2925cdc0422d955867f2
  [renpy-7.8.7.apk]=78d7460a40eecbebbc16654ee61c77bb33f1ddcce105d8b2f4d7424b91afb589
  [renpy-8.6.2.apk]=f0dea6d663966a3360cc9d9675dbf151deed0c9358fb0013cf8f601f3bde1a7e
)
# O motor dos jogos .jar de celular (J2ME Loader) e o conversor das classes deles.
MODELO_J2ME_TAG=modelo-j2me-1
declare -A MODELO_J2ME_SHA256=(
  [j2me-1.9.1.apk]=79916347670d2e7bc5d186c73ef84355234115b5c08380392d158689491ac77b
  [j2me-dex.jar]=d20b6df0c1508130f51317e492e27516bf2b6fae558d7180c4265e907d938d19
)
# O modelo dos jogos de Windows (modelo-windows/), compilado lá também.
MODELO_WINDOWS_TAG=modelo-windows-13
MODELO_WINDOWS=windows-11.3.1.apk
MODELO_WINDOWS_SHA256=e9e87787a94feed8306d40b0100280fa23177a5ae6a8500de6527e4219bd30b2

# ─── Pacotes que só a compilação usa ────────────────────────────────────────

# Instala pacotes do Debian para compilar. O build_deps_done tira tudo e
# devolve o dpkg como estava: a peça leva só o que a etapa instalou em /opt.
build_deps() {
  local d=/tmp/build-deps p sobe
  local -a have=()
  rm -rf "$d"
  mkdir -p "$d"
  apt-get update -qq
  for p in "$@"; do
    if apt-cache show "$p" >/dev/null 2>&1; then have+=("$p"); else echo "sem pacote $p no trixie"; fi
  done
  sobe=$(apt-get install -s --no-install-recommends "${have[@]}" | awk '$1 == "Inst" && $3 ~ /^\[/ { print $2 }')
  cp -a /var/lib/dpkg "$d/dpkg"
  cp -a /var/lib/apt/extended_states "$d/" 2>/dev/null || true
  dpkg-query -W -f '${binary:Package}\n' | sort >"$d/antes"
  if [[ -n $sobe ]]; then
    echo "com versão mais nova só durante a compilação:" $sobe
    # shellcheck disable=SC2086
    dpkg -L $sobe | sort -u | while IFS= read -r p; do
      if [[ -L $p || -f $p ]]; then printf '%s\n' "${p#/}"; fi
    done >"$d/lista"
    tar -C / --no-recursion -cf "$d/sobe.tar" -T "$d/lista"
  fi
  apt-get install -y -qq --no-install-recommends "${have[@]}"
  dpkg-query -W -f '${binary:Package}\n' | sort >"$d/depois"
  comm -13 "$d/antes" "$d/depois" >"$d/novos"
  : >"$d/arquivos"
  [[ ! -s $d/novos ]] || xargs -a "$d/novos" dpkg -L | sort -u >"$d/arquivos"
}

build_deps_done() {
  local d=/tmp/build-deps
  [[ ! -s $d/novos ]] || xargs -a "$d/novos" dpkg --purge --force-depends >/dev/null 2>&1 || true
  [[ ! -f $d/sobe.tar ]] || tar -C / -xpf "$d/sobe.tar"
  rsync -a --delete "$d/dpkg/" /var/lib/dpkg/
  [[ ! -f $d/extended_states ]] || cp -a "$d/extended_states" /var/lib/apt/
  ldconfig
  rm -rf "$d"
}

# Copia para DEST/lib as bibliotecas que os programas carregam e que vieram
# do build_deps: depois do build_deps_done elas não estão mais na bancada.
bundle_libs() { # DEST PROGRAMA|BIBLIOTECA...
  local dest=$1 so real
  shift
  mkdir -p "$dest/lib"
  { LD_LIBRARY_PATH="$dest/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" ldd "$@" 2>/dev/null || true; } |
    awk '$2 == "=>" && $3 ~ /^\// { print $3 }' | sort -u | while IFS= read -r so; do
    real=$(readlink -f "$so")
    if grep -qxF -e "$real" -e "${real#/usr}" -e "/usr$real" -e "$so" -e "/usr$so" /tmp/build-deps/arquivos; then
      install -m 644 "$real" "$dest/lib/${so##*/}"
      echo "leva ${so##*/}"
    fi
  done
}

# Um programa que não acha todas as bibliotecas derruba a etapa.
check_libs() { # DEST PROGRAMA...
  local dest=$1
  shift
  if LD_LIBRARY_PATH=$dest/lib ldd "$@" 2>/dev/null | grep 'not found'; then return 1; fi
}

# O programa abre e diz o que se espera dele (a ajuda de muitos sai com erro).
says() { # TEXTO PROGRAMA [ARGUMENTOS]
  local want=$1 out
  shift
  out=$("$@" 2>&1 </dev/null) || true
  grep -qiF -e "$want" <<<"$out" && return
  echo "'$*' não disse '$want':"
  sed -n 1,20p <<<"$out"
  return 1
}

# Baixa um repositório que só uma etapa usa (não vai para /opt/workbench).
clone_into() { # URL DESTINO [BRANCH|TAG]
  rm -rf "$2"
  git -c advice.detachedHead=false clone -q --depth 1 ${3:+--branch "$3"} "$1" "$2"
  git -C "$2" log -1 --format="$1 %h %cs"
}

# ─── Pacotes de execução ────────────────────────────────────────────────────

# O que as etapas abaixo usam para rodar. Fica fora do addon_apt para não
# refazer as peças que dependem dele.
addon_apt2() {
  apt-get update -qq
  local want=(
    # tela: o vídeo dos programas com janela, mostrado no navegador
    tigervnc-standalone-server tigervnc-tools novnc websockify openbox xterm fonts-dejavu-core
    x11-utils x11-xserver-utils xauth dbus-x11 mesa-utils xvfb
    # os extratores que o binwalk chama
    srecord sleuthkit cabextract lzop unyaffs device-tree-compiler cpio zstd lz4 unzip liblzo2-2
    # depuração
    gdb-multiarch gdbserver tmux libc6-dbg
    # Seer e PINCE
    libqt6widgets6 libqt6printsupport6 libqt6charts6 libqt6svg6 qt6-qpa-plugins python3-pyqt6
    # mídia e jogos
    libsdl2-2.0-0 libsdl3-0 libopenal1 libglu1-mesa
  )
  local have=() p
  for p in "${want[@]}"; do
    if apt-cache show "$p" >/dev/null 2>&1; then have+=("$p"); else echo "sem pacote $p no trixie"; fi
  done
  apt-get install -y -qq --no-install-recommends "${have[@]}"
  apt-get clean
}

# ─── Repositórios novos em /opt/workbench ───────────────────────────────────

# Os de MESA_REPOS que a bancada não tem, fora os de MESA_SO_PRONTOS. Só o
# código: sem o histórico do git (o repo-git traz de volta) e sem os binários de
# Windows. O commit é o que as outras etapas compilam.
addon_repos2() {
  local r dir n=0
  for r in "${MESA_REPOS[@]}"; do
    dir=/opt/workbench/$r
    [[ ! -e $dir && " ${MESA_SO_PRONTOS[*]} " != *" $r "* ]] || continue
    if [[ -n ${ADDON_REV[$r]:-} ]]; then
      scratch_copy "$r" >/dev/null
      mv "/tmp/src-$r" "$dir"
    else
      clone_repo "$r" "$dir" || { echo "não clonei $r (${REPO_SOURCE[$r]:-$GITHUB_OWNER/$r})"; return 1; }
    fi
    git -C "$dir" log -1 --format="$r %h %cs %s"
    printf '%s\n' "https://github.com/${REPO_SOURCE[$r]:-$GITHUB_OWNER/$r}.git" "$(git -C "$dir" rev-parse HEAD)" >"$dir/.origem"
    find "$dir" -name .git -prune -exec rm -rf {} +
    find "$dir" -type f \( -iname '*.exe' -o -iname '*.dll' -o -iname '*.lib' -o -iname '*.pdb' \) -delete
    # O pack_addons.py recusa chave privada, até a de teste, e programa de outro processador.
    rm -rf "$dir/mbedtls/tests/data_files"
    drop_foreign_elf "$dir"
    n=$((n + 1))
  done
  install -m 755 "$HERE/portes/repo-git.sh" /opt/bin/repo-git
  install -m 644 "$HERE/portes/PROJETOS.md" /opt/workbench/PROJETOS.md
  echo "repositórios novos: $n"
  du -sm /opt/workbench | cut -f1
}

# ─── Formatos: binwalk, Kaitai Struct, ImHex ────────────────────────────────

addon_binwalk() {
  need_repo binwalk
  local src arch dest=$BENCH/binwalk t=/tmp/src-binwalk-ext
  src=$(scratch_copy binwalk)
  # O gráfico de entropia pede o Kaleido, um Chromium que o Cargo baixa na
  # compilação. Aqui ele sai em HTML, que abre no navegador.
  python3 -I - "$src" <<'PY'
import sys
def troca(arq, *pares):
    s = open(arq, encoding="utf-8").read()
    for de, para in pares:
        if de not in s:
            sys.exit(f"{arq} mudou: não achei {de!r}")
        s = s.replace(de, para)
    open(arq, "w", encoding="utf-8").write(s)
d = sys.argv[1]
troca(d + "/Cargo.toml", (', features = ["kaleido", "kaleido_download"]', ''))
troca(d + "/src/entropy.rs", ("use plotly::{ImageFormat, Plot, Scatter};", "use plotly::{Plot, Scatter};"),
      ("plot.write_image(&out_file_name, ImageFormat::PNG, 2048, 1024, 1.0);", "plot.write_html(&out_file_name);"),
      ("None => plot.show(),", 'None => plot.write_html("entropia.html"),'))
PY
  (cd "$src" && RUSTUP_TOOLCHAIN=${RUSTUP_TOOLCHAIN:-stable} cargo build --release)
  rm -rf "$dest" "$t"
  mkdir -p "$dest/bin" "$t"
  install -m 755 "$CARGO_TARGET_DIR/release/binwalk" "$dest/bin/binwalk"

  # Os extratores que o Debian não tem.
  build_deps liblzo2-dev libucl-dev liblz4-dev libbz2-dev zlib1g-dev libssl-dev python3-dev
  clone_into https://github.com/askac/dumpifs.git "$t/dumpifs"
  make -B -C "$t/dumpifs" CC="clang -O2 -fsigned-char -w" dumpifs
  clone_into https://github.com/lzfse/lzfse.git "$t/lzfse"
  make -C "$t/lzfse" INSTALL_PREFIX="$t/inst" install
  clone_into https://github.com/Lekensteyn/dmg2img.git "$t/dmg2img"
  make -C "$t/dmg2img" CFLAGS="-O2 -fsigned-char -w -I$t/inst/include" LDFLAGS="-L$t/inst/lib" HAVE_LZFSE=1 dmg2img
  install -m 755 "$t/dumpifs/dumpifs" "$t/inst/bin/lzfse" "$t/dmg2img/dmg2img" "$dest/bin/"
  arch=$(dpkg --print-architecture)
  fetch "https://github.com/onekey-sec/sasquatch/releases/download/$SASQUATCH_TAG/sasquatch_1.0_$arch.deb" "$t/sasquatch.deb"
  sha_check "${SASQUATCH_SHA256[$arch]}" "$t/sasquatch.deb"
  dpkg -x "$t/sasquatch.deb" "$t/sasquatch"
  install -m 755 "$(find "$t/sasquatch" -type f -name sasquatch | sed -n 1p)" "$dest/bin/"
  # O 7zz extrai RAR com os mesmos argumentos que o binwalk passa ao unrar.
  ln -sf /opt/bin/7zz "$dest/bin/unrar"
  /opt/venv/bin/python3 -m venv "$dest/venv"
  "$dest/venv/bin/python3" -m pip install -q uefi_firmware jefferson ubi_reader lz4 zstandard \
    "vmlinux-to-elf @ git+https://github.com/marin-m/vmlinux-to-elf"
  drop_foreign_elf "$dest/venv"
  bundle_libs "$dest" "$dest"/bin/{dumpifs,lzfse,dmg2img}
  build_deps_done
  wrapper binwalk "LD_LIBRARY_PATH=$dest/lib PATH=$dest/bin:$dest/venv/bin:\$PATH exec $dest/bin/binwalk \"\$@\""
  # Uma imagem com SquashFS sai inteira.
  (cd "$t" && binwalk -q -e -d "$t/saida" "$src/tests/inputs/squashfs.bin" && [[ -n $(find "$t/saida" -type f | sed -n 1p) ]])
  (cd "$t" && binwalk -q -E "$src/tests/inputs/gzip.bin" && [[ -s entropia.html ]])
  rm -rf "$src" "$t"
}

# kaitai ARQUIVO: reconhece o formato pelos bytes e mostra a estrutura toda.
# As descrições (.ksy) da biblioteca do Kaitai são compiladas para Python aqui.
addon_kaitai() {
  need_repo kaitai_struct
  local src dest=$BENCH/kaitai zip=/tmp/ksc.zip
  src=$(scratch_copy kaitai_struct)
  git -C "$src" submodule update -q --init --depth 1 formats runtime/python
  fetch "https://github.com/kaitai-io/kaitai_struct_compiler/releases/download/$KSC_VERSION/kaitai-struct-compiler-$KSC_VERSION.zip" "$zip"
  sha_check "$KSC_SHA256" "$zip"
  rm -rf "$dest"
  mkdir -p "$dest/py/kaitai_formatos"
  unzip -q "$zip" -d "$dest"
  mv "$dest/kaitai-struct-compiler-$KSC_VERSION" "$dest/compilador"
  rm -f "$zip" "$dest/compilador"/bin/*.bat
  cp -r "$src/formats" "$dest/formatos"
  rm -rf "$dest/formatos/.git"
  cp -r "$src/runtime/python/kaitaistruct.py" "$dest/py/"
  wrapper kaitai-struct-compiler "exec $dest/compilador/bin/kaitai-struct-compiler \"\$@\""
  /opt/venv/bin/python3 -m venv "$dest/venv"
  "$dest/venv/bin/python3" -m pip install -q pyyaml
  install -m 644 "$HERE/portes/kaitai/kaitai.py" "$dest/kaitai.py"
  "$dest/venv/bin/python3" -I "$dest/kaitai.py" --preparar
  wrapper kaitai "exec $dest/venv/bin/python3 -I $dest/kaitai.py \"\$@\""
  printf 'GIF89a\1\0\1\0\0\0\0;' >/tmp/kaitai.gif
  kaitai /tmp/kaitai.gif --json | grep -q '"formato": "gif"'
  kaitai /opt/bin/kaitai --json | grep -q '"formato": null'
  rm -rf "$src" /tmp/kaitai.gif
}

# ─── Unreal: repak e UEViewer ───────────────────────────────────────────────

# repak abre e refaz os .pak; o umodel (UEViewer) mostra e exporta modelos,
# texturas e sons. A Oodle, da Epic, não vem junto: o repak a baixa quando um
# pacote precisa, e o oodle-baixar faz o mesmo para o umodel.
addon_unreal() {
  need_repo repak
  need_repo UEViewer
  local src dest=$BENCH/unreal neon=/tmp/sse2neon.h lib t=/tmp/unreal-teste
  rm -rf "$dest" "$t"
  mkdir -p "$dest/bin" "$t"
  src=$(scratch_copy repak)
  (cd "$src" && RUSTUP_TOOLCHAIN=${RUSTUP_TOOLCHAIN:-stable} cargo build --release --locked -p repak_cli)
  install -m 755 "$CARGO_TARGET_DIR/release/repak" "$dest/bin/repak"
  # O arquivo, o endereço e o sha256 da Oodle são os que o próprio repak usa.
  /opt/venv/bin/python3 -I - "$src/oodle_loader/src/lib.rs" "$(uname -m)" >"$dest/oodle.txt" <<'PY'
import re, sys
s = open(sys.argv[1], encoding="utf-8").read()
v = re.search(r'OODLE_VERSION: &str = "([^"]+)"', s)[1]
u = re.search(r'OODLE_BASE_URL: &str = "([^"]+)"', s)[1].rstrip("/")
b = re.search(r'target_os = "linux", target_arch = "%s"\)\)\].*?path: "([^"]+)".*?name: "([^"]+)".*?hash: "([0-9a-f]{64})"' % sys.argv[2], s, re.S)
print(f"{u}/{v}/{b[1]}/{b[2]}", b[2], b[3], sep="\n")
PY
  lib=$(sed -n 2p "$dest/oodle.txt")
  cp "$src"/repak/tests/packs/pack_v11_compress.pak "$t/teste.pak"
  rm -rf "$src"
  wrapper repak "exec $dest/bin/repak \"\$@\""
  install -m 755 "$HERE/portes/ueviewer/oodle-baixar.sh" /opt/bin/oodle-baixar

  src=$(scratch_copy UEViewer)
  mkdir -p /tmp/porte-ueviewer
  cp "$HERE/portes/ueviewer/compilar.sh" "$HERE/portes/ueviewer/oodle2.h" /tmp/porte-ueviewer/
  fetch "https://raw.githubusercontent.com/DLTcollab/sse2neon/$SSE2NEON_TAG/sse2neon.h" "$neon"
  bash /tmp/porte-ueviewer/compilar.sh "$src" "$neon" "$dest/bin/$lib"
  install -m 755 "$src/umodel" "$dest/bin/umodel"
  cp "$src/LICENSE.txt" "$dest/UEViewer-LICENSE.txt" 2>/dev/null || true
  wrapper umodel "exec $dest/bin/umodel \"\$@\""
  check_libs "$dest" "$dest"/bin/{repak,umodel}

  repak list -s ../mount/point/root/ "$t/teste.pak" | tee "$t/lista"
  repak unpack -s ../mount/point/root/ -o "$t/fora" "$t/teste.pak"
  [[ $(find "$t/fora" -type f | wc -l) == $(wc -l <"$t/lista") ]]
  repak pack "$t/fora" "$t/volta.pak"
  repak list "$t/volta.pak" >/dev/null
  says 'Unreal Engine viewer' umodel -help
  rm -rf "$src" /tmp/porte-ueviewer "$neon" "$t"
}

# ─── Unreal 5 e o motor ─────────────────────────────────────────────────────

# Os pacotes .utoc/.ucas (retoc), o que há neles em formatos comuns (uexportar,
# sobre o CUE4Parse), a lógica dos blueprints, os jogos salvos, o mapa das
# classes, e o unreal-motor, que instala o motor da Epic e compila com ele.
addon_unreal5() {
  local r src b lib oodle trava dest=$BENCH/unreal5 t=/tmp/unreal5-teste rid=linux-arm64
  [[ $(uname -m) == x86_64 ]] && rid=linux-x64
  for r in repak retoc CUE4Parse kismet-analyzer uesave jmap marauder; do need_repo "$r"; done
  rm -rf "$dest" "$t"
  mkdir -p "$dest"/{bin,licencas} "$t"
  build_deps cmake
  for r in retoc:retoc_cli:retoc uesave:uesave_cli:uesave jmap:jmap_dumper:jmap_dumper; do
    src=$(scratch_copy "${r%%:*}")
    b=${r##*:} r=${r%:*} trava=--locked
    if [[ $b == retoc ]]; then
      # A Oodle que o retoc conhece é só a de PC; o oodle_loader do nosso repak tem também a de ARM64.
      oodle=$(scratch_copy repak)/oodle_loader trava=
      printf '\n[patch."https://github.com/trumank/repak.git"]\noodle_loader = { path = "%s" }\n' "$oodle" >>"$src/Cargo.toml"
      (cd "$src" && RUSTUP_TOOLCHAIN=${RUSTUP_TOOLCHAIN:-stable} cargo update -p oodle_loader)
    fi
    (cd "$src" && CARGO_PROFILE_RELEASE_DEBUG=0 RUSTUP_TOOLCHAIN=${RUSTUP_TOOLCHAIN:-stable} cargo build --release $trava -p "${r#*:}")
    install -m 755 "$CARGO_TARGET_DIR/release/$b" "$dest/bin/$b"
    strip "$dest/bin/$b"
    cp "$(find "$src" -maxdepth 2 -name 'LICENSE*' | head -n 1)" "$dest/licencas/${r%%:*}"
    rm -rf "$src" /tmp/src-repak "$CARGO_TARGET_DIR"
    wrapper "$b" "exec $dest/bin/$b \"\$@\""
  done
  # O retoc procura a Oodle ao lado dele: é a mesma do repak e do umodel.
  lib=$(sed -n 2p "$BENCH/unreal/oodle.txt")
  grep -qaF "$lib" "$dest/bin/retoc"
  ln -s "$BENCH/unreal/bin/$lib" "$dest/bin/$lib"

  # Do código nativo do CUE4Parse só as animações (ACL); o cabelo e o gerador de .usmap do Windows ficam de fora.
  src=$(scratch_copy CUE4Parse)
  rm -rf "$src"/CUE4Parse-Natives/{Alembic,UsmapGen}/external
  mkdir -p /tmp/porte-uexportar
  cp "$HERE/portes/uexportar/uexportar.csproj" "$HERE/portes/uexportar/Program.cs" /tmp/porte-uexportar/
  dotnet publish /tmp/porte-uexportar/uexportar.csproj -c Release -r "$rid" --self-contained false -o "$dest/uexportar" -p:Fonte="$src" -p:UseAppHost=false
  [[ -f $dest/uexportar/CUE4Parse-Natives.so ]]
  cp "$src/LICENSE" "$dest/licencas/CUE4Parse"
  cp "$src/NOTICE" "$dest/licencas/CUE4Parse-avisos"
  rm -rf "$src" /tmp/porte-uexportar

  src=$(scratch_copy kismet-analyzer)
  dotnet publish "$(find "$src" -maxdepth 2 -name kismet-analyzer.csproj | head -n 1)" -c Release -o "$dest/kismet-analyzer" -p:UseAppHost=false
  cp "$(find "$src" -maxdepth 1 -name 'LICENSE*' | head -n 1)" "$dest/licencas/kismet-analyzer"
  rm -rf "$src"
  find "$dest" -name '*.pdb' -delete
  for b in uexportar kismet-analyzer; do wrapper "$b" "DOTNET_ROLL_FORWARD=Major exec dotnet $dest/$b/$b.dll \"\$@\""; done

  src=$(scratch_copy marauder)
  /opt/venv/bin/python3 -m venv "$dest/marauder"
  "$dest/marauder/bin/python3" -m pip install -q "$src"
  cp "$src/LICENSE" "$dest/licencas/marauder"
  rm -rf "$src"
  wrapper marauder "exec $dest/marauder/bin/marauder \"\$@\""
  build_deps_done

  install -m 755 "$HERE/portes/unreal_motor.py" "$dest/unreal_motor.py"
  wrapper unreal-motor "exec /opt/venv/bin/python3 -I $dest/unreal_motor.py \"\$@\""
  check_libs "$dest" "$dest"/bin/{retoc,uesave,jmap_dumper}

  mkdir -p "$t/jogo/Jogo/Config" "$t/paks"
  echo '[/Script/Jogo]' >"$t/jogo/Jogo/Config/DefaultGame.ini"
  repak pack -q --version V11 "$t/jogo" "$t/paks/jogo.pak"
  uexportar "$t/paks" "$t/fora" --versao 5.6
  cmp "$t/jogo/Jogo/Config/DefaultGame.ini" "$t/fora/Jogo/Config/DefaultGame.ini"
  says 'to-legacy' retoc --help
  says 'to-json' uesave --help
  says 'usage' jmap_dumper --help
  says 'gen-cfg' kismet-analyzer --help
  says 'usage' marauder --help
  says 'uso' unreal-motor --help
  rm -rf "$t"
  du -sm "$dest" | cut -f1
}

# ─── Nintendo Switch ────────────────────────────────────────────────────────

# Para os jogos que você copiou do seu console: extrair, converter, comprimir.
# As chaves (prod.keys) são as do seu aparelho e não vêm aqui.
addon_switch() {
  local r src dest=$BENCH/switch t=/tmp/switch-teste
  for r in hactool nstool 4NXCI-2026 NxExtractor NSC_BUILDER nsz; do need_repo "$r"; done
  rm -rf "$dest" "$t"
  mkdir -p "$dest/bin" "$t"
  for r in hactool 4NXCI-2026; do
    src=$(scratch_copy "$r")
    cp "$src/config.mk.template" "$src/config.mk"
    # O char do ARM não tem sinal; o código conta com o do x86.
    make -C "$src" -j"$(nproc)" CC="gcc -fsigned-char"
  done
  install -m 755 /tmp/src-hactool/hactool "$dest/bin/"
  install -m 755 /tmp/src-4NXCI-2026/4nxci "$dest/bin/"
  src=$(scratch_copy nstool)
  make -C "$src" -j"$(nproc)" CC="gcc -fsigned-char" CXX="g++ -fsigned-char" deps
  make -C "$src" -j"$(nproc)" CC="gcc -fsigned-char" CXX="g++ -fsigned-char"
  install -m 755 "$src/bin/nstool" "$dest/bin/"
  for r in hactool 4nxci nstool; do wrapper "$r" "$(chaves_switch)"$'\n'"exec $dest/bin/$r \"\$@\""; done

  # NxExtractor é um programa de janelas do Windows: o núcleo dele roda aqui
  # com a linha de comando de portes/nxextractor e a biblioteca nxformat (a
  # mesma que ele usa, compilada para esta máquina).
  src=$(scratch_copy NxExtractor)
  mkdir -p /tmp/porte-nxextractor
  cp "$HERE/portes/nxextractor/nxextractor.csproj" "$HERE/portes/nxextractor/Program.cs" "$HERE/portes/nxextractor/Textos.cs" \
    /tmp/porte-nxextractor/
  grep -q 'throw new PlatformNotSupportedException("nxformat");' "$src/NxFormat.cs" || { echo "o NxFormat.cs do NxExtractor mudou"; return 1; }
  sed -i 's|throw new PlatformNotSupportedException("nxformat");|libPath = Path.Combine(AppContext.BaseDirectory, "libnxformat.so");|' "$src/NxFormat.cs"
  dotnet publish /tmp/porte-nxextractor/nxextractor.csproj -c Release -o "$dest/nxextractor" -p:Fonte="$src" -p:UseAppHost=false \
    -p:LibHacVersion="$(pacote_nuget "$src/NxExtractor.csproj" LibHac)" -p:ZstdSharpVersion="$(pacote_nuget "$src/NxExtractor.csproj" ZstdSharp.Port)"
  clone_into "$NXFORMAT_REPO" /tmp/src-nxformat
  cargo build --release --locked --manifest-path /tmp/src-nxformat/ffi/Cargo.toml
  install -m 755 "$CARGO_TARGET_DIR/release/libnxformat.so" "$dest/nxextractor/"
  wrapper nxextractor "exec dotnet $dest/nxextractor/nxextractor.dll \"\$@\""

  # nsz (NSP↔NSZ, XCI↔XCZ) e o NSC_BUILDER, os dois em Python.
  /opt/venv/bin/python3 -m venv "$dest/venv"
  src=$(scratch_copy nsz)
  "$dest/venv/bin/python3" -m pip install -q "$src"
  wrapper nsz "$(chaves_switch)"$'\n'"exec $dest/venv/bin/nsz \"\$@\""
  src=$(scratch_copy NSC_BUILDER)
  "$dest/venv/bin/python3" -m pip install -q urllib3 unidecode tqdm beautifulsoup4 requests Pillow pycryptodome chardet eel bottle \
    zstandard colorama google-auth-httplib2 google-auth-oauthlib oauth2client google-api-python-client pykakasi googletrans
  cp -r "$src/py" "$dest/nsc-builder"
  cp "$src/LICENSE" "$dest/nsc-builder/"
  find "$dest/nsc-builder" -type f \( -iname '*.exe' -o -iname '*.bat' -o -iname '*.dll' \) -delete
  install -m 755 "$HERE/portes/switch/nsc-builder.sh" /opt/bin/nsc-builder
  install -m 755 "$HERE/portes/switch/sak.py" "$dest/sak.py"
  wrapper sak "exec /opt/venv/bin/python3 -I $dest/sak.py \"\$@\""
  drop_foreign_elf "$dest/venv"
  # Os testes destas bibliotecas trazem chaves privadas, que o empacotamento recusa.
  rm -rf "$dest"/venv/lib/python3*/site-packages/{Crypto/SelfTest,future/backports/test,gevent/tests}

  # Sem chave nenhuma: um jogo inventado vai e volta inteiro pelo NUP.
  /opt/venv/bin/python3 -I "$HERE/portes/switch/jogo_falso.py" "$t/jogo"
  nxextractor converter "$t/jogo" --para nup -o "$t/saida"
  nxextractor extrair "$t"/saida/*.nup -o "$t/volta"
  diff -r "$t/jogo" "$t"/volta/*/
  says nstool nstool --help
  says hactool hactool --help
  says 4nxci 4nxci --help
  says 'usage: nsz' nsz --help
  says xci nsc-builder --help
  hactool -t pfs0 --outdir="$t/pfs0" "$t/jogo.pfs0"
  diff "$t/pfs0/a.txt" "$t/jogo/romfs/a.txt"
  says converter sak
  rm -rf /tmp/src-{hactool,4NXCI-2026,nstool,NxExtractor,nxformat,nsz,NSC_BUILDER} /tmp/porte-nxextractor "$t"
}

# Os programas procuram as chaves em ~/.switch; na mesa elas ficam em
# /workspace/.switch, que não se perde quando a bancada é atualizada.
chaves_switch() {
  printf '%s\n' '[ -e "$HOME/.switch" ] || [ ! -d /workspace/.switch ] || ln -s /workspace/.switch "$HOME/.switch"'
}

# A versão de um pacote do NuGet num .csproj.
pacote_nuget() { sed -nE "s/.*Include=\"${2//./\\.}\" Version=\"([^\"]+)\".*/\1/p" "$1" | sed -n 1p; }

# ─── iOS: Assets.car, IPA e pasteboard ──────────────────────────────────────

addon_apple() {
  local r src dest=$BENCH/apple bin
  rm -rf "$dest"
  mkdir -p "$dest/bin"
  for r in carutil ipa-metadata; do
    need_repo "$r"
    src=$(scratch_copy "$r")
    (cd "$src" && cargo build --release)
    bin=$([[ $r == carutil ]] && echo carutil || echo ipa-parser)
    install -m 755 "$CARGO_TARGET_DIR/release/$bin" "$dest/bin/"
    wrapper "$bin" "exec $dest/bin/$bin \"\$@\""
    says usage "$bin" --help
    rm -rf "$src"
  done
}

# ─── Clickteam Fusion de iOS e Wallpaper Engine ─────────────────────────────

# pbdump abre os jogos de Clickteam Fusion para iOS (.cci, .ccn e o .ipa
# inteiro): imagens, sons, fases e a lógica dos eventos. O pbrender monta os
# GIFs e as folhas de animação do que saiu.
addon_pbdump() {
  need_repo pbdump.cpp
  local src dest=$BENCH/pbdump
  src=$(scratch_copy pbdump.cpp)
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS=-fsigned-char
  ninja -C "$src/_b"
  ctest --test-dir "$src/_b" --output-on-failure
  rm -rf "$dest"
  mkdir -p "$dest/bin"
  find "$src/_b" -maxdepth 2 -type f -executable -name 'pbdump*' -exec install -m 755 {} "$dest/bin/" \;
  cp -r "$src/tools" "$dest/"
  wrapper pbdump "exec $dest/bin/pbdump \"\$@\""
  wrapper pbrender "exec /opt/venv/bin/python3 $dest/tools/pbrender.py \"\$@\""
  says --app-dir pbdump --help
  rm -rf "$src"
}

# RePKG: pacotes e texturas do Wallpaper Engine. O programa é de .NET
# Framework 4.7; aqui compila para o .NET 8.
addon_repkg() {
  need_repo repkg
  local src dest=$BENCH/repkg
  src=$(scratch_copy repkg)
  sed -i 's/net472/net8.0/; /Microsoft.CSharp/d' "$src/RePKG/RePKG.csproj"
  rm -rf "$dest"
  dotnet publish "$src/RePKG/RePKG.csproj" -c Release -o "$dest" -p:UseAppHost=false
  wrapper repkg "exec dotnet $dest/RePKG.dll \"\$@\""
  says extract repkg help
  rm -rf "$src"
}

# ─── Áudio e vídeo ──────────────────────────────────────────────────────────

# O FFmpeg do fork com os codificadores que se usa para trocar formato; as
# bibliotecas dele servem também ao vgmstream e ao mpv.
addon_ffmpeg() {
  need_repo FFmpeg
  local src dest=$BENCH/ffmpeg f
  src=$(scratch_copy FFmpeg)
  build_deps nasm libx264-dev libx265-dev libvpx-dev libdav1d-dev libsvtav1enc-dev libmp3lame-dev libopus-dev libvorbis-dev \
    libtheora-dev libwebp-dev libass-dev libfreetype-dev libfontconfig-dev libfribidi-dev libharfbuzz-dev libxml2-dev \
    libbluray-dev libopenjp2-7-dev libzimg-dev libssl-dev zlib1g-dev libbz2-dev liblzma-dev
  rm -rf "$dest"
  (
    cd "$src"
    ./configure --prefix="$dest" --enable-shared --disable-static --enable-rpath --disable-doc --disable-debug --disable-ffplay \
      --enable-gpl --enable-version3 --enable-openssl --enable-libx264 --enable-libx265 --enable-libvpx --enable-libdav1d \
      --enable-libsvtav1 --enable-libmp3lame --enable-libopus --enable-libvorbis --enable-libtheora --enable-libwebp --enable-libass \
      --enable-libfreetype --enable-libfontconfig --enable-libfribidi --enable-libharfbuzz --enable-libxml2 --enable-libbluray \
      --enable-libopenjpeg --enable-libzimg
    make -j"$(nproc)"
    make install
  )
  bundle_libs "$dest" "$dest"/bin/ffmpeg "$dest"/lib/lib*.so
  build_deps_done
  for f in ffmpeg ffprobe; do lib_wrapper "$f" "$dest"; done
  check_libs "$dest" "$dest"/bin/ffmpeg
  ffmpeg -hide_banner -loglevel error -y -f lavfi -i testsrc=d=1:s=160x120 -f lavfi -i sine=d=1 -c:v libx264 -c:a aac /tmp/teste.mp4
  ffmpeg -hide_banner -loglevel error -y -i /tmp/teste.mp4 -vn -c:a libmp3lame /tmp/teste.mp3
  ffprobe -hide_banner /tmp/teste.mp3 2>&1 | grep -q 'Audio: mp3'
  rm -rf "$src" /tmp/teste.mp4 /tmp/teste.mp3
}

# vgmstream abre o áudio dos jogos (.fsb, .wem, .adx, .bnk, .acb…) e o Bento4
# mexe por dentro de MP4. O MediaInfo do fork é só o programa: as duas
# bibliotecas dele vêm do projeto original.
addon_midia() {
  local r src dest=$BENCH/midia t=/tmp/src-mediainfo ff=$BENCH/ffmpeg b tag
  for r in vgmstream Bento4 MediaInfo; do need_repo "$r"; done
  rm -rf "$dest" "$t"
  mkdir -p "$dest/bin" "$dest/lib" "$t"
  build_deps libmpg123-dev libvorbis-dev libspeex-dev zlib1g-dev libcurl4-openssl-dev libtool automake autoconf pkg-config
  src=$(scratch_copy vgmstream)
  # Com as bibliotecas da etapa ffmpeg, de que esta depende. O CELT (de alguns
  # .fsb antigos) vem do site da Xiph: se ele não responder, vai sem.
  for r in ON OFF; do
    rm -rf "$src/_b"
    if PKG_CONFIG_PATH=$ff/lib/pkgconfig cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_PREFIX_PATH="$ff" \
      -DUSE_CELT=$r -DBUILD_V123=OFF -DBUILD_AUDACIOUS=OFF -DCMAKE_C_FLAGS=-fsigned-char -DCMAKE_SKIP_BUILD_RPATH=ON; then break; fi
    [[ $r == ON ]] || return 1
  done
  LD_LIBRARY_PATH=$ff/lib ninja -C "$src/_b"
  install -m 755 "$(find "$src/_b" -type f -name vgmstream-cli | sed -n 1p)" "$dest/bin/vgmstream-cli"
  rm -rf "$src"

  src=$(scratch_copy Bento4)
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS=-fsigned-char
  ninja -C "$src/_b"
  for b in mp4info mp4dump mp4extract mp4edit mp4mux mp4split mp4fragment mp4decrypt mp4encrypt mp4iframeindex mp42aac mp42hls aac2mp4; do
    install -m 755 "$src/_b/$b" "$dest/bin/"
  done
  rm -rf "$src"

  src=$(scratch_copy MediaInfo)
  cp -a "$src" "$t/MediaInfo"
  rm -rf "$src"
  for r in ZenLib MediaInfoLib; do
    tag=$(git ls-remote --tags "https://github.com/MediaArea/$r.git" 'v[0-9]*' | sed 's|.*refs/tags/||; /\^{}/d' | sort -V | tail -n 1)
    clone_into "https://github.com/MediaArea/$r.git" "$t/$r" "$tag"
  done
  (cd "$t/ZenLib/Project/GNU/Library" && ./autogen.sh && ./configure --disable-shared --enable-static && make -j"$(nproc)")
  (cd "$t/MediaInfoLib/Project/GNU/Library" && ./autogen.sh && ./configure --disable-shared --enable-static && make -j"$(nproc)")
  (cd "$t/MediaInfo/Project/GNU/CLI" && ./autogen.sh && ./configure --enable-staticlibs && make -j"$(nproc)")
  install -m 755 "$t/MediaInfo/Project/GNU/CLI/mediainfo" "$dest/bin/"
  bundle_libs "$dest" "$dest"/bin/{vgmstream-cli,mediainfo}
  build_deps_done
  ln -sf "$ff"/lib/lib*.so.* "$dest/lib/"
  for b in "$dest"/bin/*; do lib_wrapper "${b##*/}" "$dest"; done
  check_libs "$dest" "$dest"/bin/*
  ffmpeg -hide_banner -loglevel error -y -f lavfi -i testsrc=d=1:s=160x120 -f lavfi -i sine=d=1 -c:v libx264 -c:a aac /tmp/teste.mp4
  mp4info /tmp/teste.mp4 | grep -q 'H.264'
  mediainfo /tmp/teste.mp4 | grep -q 'AVC'
  # Um .adx (CRI, comum em jogos) decodificado para WAV.
  ffmpeg -hide_banner -loglevel error -y -f lavfi -i sine=d=1 -ar 44100 -ac 1 /tmp/teste.adx
  vgmstream-cli -o /tmp/teste.wav /tmp/teste.adx
  [[ $(stat -c %s /tmp/teste.wav) -gt 80000 ]]
  rm -rf "$t" /tmp/teste.*
}

# legendar ARQUIVO|PASTA: ouve as falas (Whisper), traduz e escreve as legendas.
# traduzir TEXTO: de e para 101 línguas; o motor o usa nos textos de apps, jogos,
# sites e documentos. Tudo no próprio aparelho. Os modelos não vêm na peça: baixam
# do Hugging Face uma vez, para /workspace/.modelos, fora da bancada.
addon_legendas() {
  local dest=$BENCH/legendas t=/tmp/legendas-teste
  rm -rf "$dest" "$t"
  mkdir -p "$dest" "$t"
  /opt/venv/bin/python3 -m venv "$dest/venv"
  "$dest/venv/bin/python3" -m pip install -q --only-binary :all: \
    "ctranslate2==$CTRANSLATE2_VERSION" "sentencepiece==$SENTENCEPIECE_VERSION" "numpy==$NUMPY_VERSION"
  rm -rf "$dest"/venv/lib/python3*/site-packages/pip* "$dest"/venv/bin/pip*
  install -m 644 "$HERE/portes/legendas/legendar.py" "$HERE/portes/legendas/modelos.py" "$HERE/portes/legendas/ouvido.py" \
    "$HERE/portes/legendas/falas.py" "$HERE/portes/legendas/tradutor.py" "$HERE/portes/legendas/traduzir.py" "$HERE/idioma.py" "$dest/"
  # O tradutor maior roda no llama.cpp. O ggml vem numa variante para cada tipo de
  # processador, e o servidor escolhe ao abrir. A dos celulares não há no Linux: eles
  # têm as contas do i8mm, que dobram a leitura, e quase nunca o SVE.
  build_deps cmake ninja-build
  clone_into https://github.com/ggml-org/llama.cpp.git "$t/llama" "$LLAMA_TAG"
  sed -i 's/^\( *\)ggml_add_cpu_backend_variant(armv8\.6_1 .*/&\n\1ggml_add_cpu_backend_variant(celular DOTPROD FP16_VECTOR_ARITHMETIC MATMUL_INT8)/' "$t/llama/ggml/src/CMakeLists.txt"
  cmake -S "$t/llama" -B "$t/llama/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON -DGGML_OPENMP=OFF \
    -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_APP=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_OPENSSL=OFF \
    -DCMAKE_INSTALL_RPATH="\$ORIGIN" -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON
  cmake --build "$t/llama/_b" --target llama-server -j "$(nproc)"
  build_deps_done
  mkdir -p "$dest/llama"
  cp -a "$t/llama/_b/bin/llama-server" "$t"/llama/_b/bin/*.so* "$dest/llama/"
  find "$dest/llama" -type f -exec strip --strip-unneeded {} +
  ls "$dest"/llama/libggml-cpu-*
  [[ $(uname -m) != aarch64 || -f $dest/llama/libggml-cpu-celular.so ]]
  du -sh "$dest/llama"
  fetch "$SILERO_URL" "$t/silero.whl"
  sha_check "$SILERO_SHA256" "$t/silero.whl"
  unzip -q -p "$t/silero.whl" silero_vad/data/silero_vad_16k.safetensors >"$dest/voz.safetensors"
  wrapper legendar "exec $dest/venv/bin/python3 -I $dest/legendar.py \"\$@\""
  wrapper traduzir "exec $dest/venv/bin/python3 -I $dest/traduzir.py \"\$@\""
  legendar modelos
  # Uma fala de verdade, com o tempo de cada legenda.
  fetch "$DISCURSO_URL" "$t/discurso.wav"
  sha_check "$DISCURSO_SHA256" "$t/discurso.wav"
  export LEGENDAR_MODELOS=$t/modelos LEGENDAR_OUVIDO=$t/ouvido
  legendar "$t/discurso.wav" --modelo "$WHISPER_PROVA" --para nenhum --saida "$t/saida"
  # Uma frase com os dois tradutores: o rápido e o que sabe todas as línguas.
  export TRADUZIR_MEMORIA=$t/memoria.sqlite
  traduzir "The door is locked. Find the {key} first!" --para pt-BR --modelo leve | tee "$t/leve.txt"
  traduzir "The door is locked. Find the {key} first!" --para es --modelo forte | tee "$t/forte.txt"
  grep -qi 'porta.*{key}' "$t/leve.txt"
  grep -qi 'puerta.*{key}' "$t/forte.txt"
  unset LEGENDAR_MODELOS LEGENDAR_OUVIDO TRADUZIR_MEMORIA
  cat "$t/saida/discurso.en.srt"
  grep -q 'your country' "$t/saida/discurso.en.srt"
  grep -q '^00:00:0[0-9],[0-9]* --> 00:00:' "$t/saida/discurso.en.srt"
  rm -rf "$t"
}

# Clona o que está num endereço: um site, um repositório, uma biblioteca, um
# arquivo. Os programas das páginas rodam no Chromium sem tela do Debian, que no
# fim abre a cópia com a internet fechada e compara com o original.
addon_clonar() {
  local dest=$BENCH/clonar nav p
  build_deps chromium-headless-shell
  nav=$(dpkg -L chromium-headless-shell | while IFS= read -r p; do
    if [[ -f $p && ! -L $p && $(head -c 4 "$p" | tr -d '\0') == $'\x7fELF' && ${p##*/} != *.so* ]]; then echo "$p"; fi
  done | head -n 1)
  [[ -n $nav ]] || { dpkg -L chromium-headless-shell; return 1; }
  echo "navegador: $nav"
  rm -rf "$dest"
  mkdir -p "$dest/navegador" "$dest/lib"
  cp -aL "${nav%/*}/." "$dest/navegador/"
  # As línguas da interface: a janela não aparece.
  find "$dest/navegador" -path '*locales*' -name '*.pak*' ! -name 'en-US.pak*' ! -name 'pt-BR.pak*' -delete
  # A NSS abre estas pelo nome, então o ldd não as vê.
  for p in softokn3 freebl3 freeblpriv3 nssckbi nssdbm3; do
    find /usr/lib -name "lib$p.*" -exec cp -L {} "$dest/lib/" \;
  done
  bundle_libs "$dest" "$dest/navegador/${nav##*/}"
  build_deps_done
  check_libs "$dest" "$dest/navegador/${nav##*/}"
  printf '#!/bin/sh\nLD_LIBRARY_PATH=%s/lib exec %s/navegador/%s "$@"\n' "$dest" "$dest" "${nav##*/}" >"$dest/chrome-headless-shell"
  chmod 755 "$dest/chrome-headless-shell"
  install -m 644 "$HERE/portes/clonar/clonar.py" "$HERE/portes/clonar/navegador.py" "$HERE/portes/clonar/paginas.py" \
    "$HERE/portes/clonar/rede.py" "$HERE/portes/clonar/ponte.js" "$dest/"
  wrapper clonar "exec /opt/venv/bin/python3 -I $dest/clonar.py \"\$@\""
  du -sh "$dest" "$dest/navegador" "$dest/lib"
  clonar --provar
}

# mpv, com as bibliotecas do nosso FFmpeg. Sem tela e sem som no celular ele
# serve para conferir arquivos; com o `tela` ele abre a janela.
addon_mpv() {
  need_repo mpv
  local src dest=$BENCH/mpv ff=$BENCH/ffmpeg
  src=$(scratch_copy mpv)
  # O mpv novo pede um libplacebo que o Debian ainda não tem: compila junto.
  clone_into https://github.com/haasn/libplacebo.git "$src/subprojects/libplacebo" \
    "$(git ls-remote --tags https://github.com/haasn/libplacebo.git 'v7*' | sed 's|.*refs/tags/||; /\^{}/d; /-rc/d' | sort -V | tail -n 1)"
  git -C "$src/subprojects/libplacebo" submodule update -q --init --depth 1
  build_deps meson ninja-build pkg-config libass-dev libx11-dev libxss-dev libxext-dev libxrandr-dev libxpresent-dev \
    libxv-dev libegl-dev libgl-dev liblua5.2-dev libpulse-dev libasound2-dev libarchive-dev zlib1g-dev libjpeg-dev
  rm -rf "$dest"
  PKG_CONFIG_PATH=$ff/lib/pkgconfig meson setup "$src/_b" "$src" --prefix="$dest" --buildtype=release -Dlibmpv=false \
    -Dmanpage-build=disabled -Dhtml-build=disabled -Dwayland=disabled -Ddrm=disabled -Dgbm=disabled
  # A compilação também roda o mpv.
  LD_LIBRARY_PATH=$ff/lib meson compile -C "$src/_b" -j "$(nproc)"
  meson install -C "$src/_b" --no-rebuild >/dev/null
  LD_LIBRARY_PATH=$ff/lib bundle_libs "$dest" "$dest/bin/mpv"
  build_deps_done
  mkdir -p "$dest/lib"
  ln -sf "$ff"/lib/lib*.so.* "$dest/lib/"
  lib_wrapper mpv "$dest"
  check_libs "$dest" "$dest/bin/mpv"
  ffmpeg -hide_banner -loglevel error -y -f lavfi -i testsrc=d=1:s=160x120 -c:v libx264 /tmp/teste-mpv.mp4
  says 'End of file' mpv --no-config --vo=null --ao=null /tmp/teste-mpv.mp4
  rm -rf "$src" /tmp/teste-mpv.mp4
}

# ─── Depuração: GDB com telas melhores ──────────────────────────────────────

# pwndbg, GEF e gdb-dashboard mudam a cara do GDB (um de cada vez); o
# gdb-frontend o mostra no navegador do celular. O GDB dentro do PRoot não
# achava os nomes das funções: o proot.py, lido por todos, resolve.
addon_gdb() {
  local r src dest=$BENCH/gdb pt t=/tmp/gdb-teste
  for r in pwndbg gef gdb-dashboard gdb-frontend; do need_repo "$r"; done
  rm -rf "$dest" "$t"
  mkdir -p "$dest" "$t"
  install -m 644 "$HERE/portes/depurar/proot.py" "$dest/proot.py"
  grep -q bench/gdb/proot.py /etc/gdb/gdbinit || echo "source $dest/proot.py" >>/etc/gdb/gdbinit

  src=$(scratch_copy pwndbg)
  mkdir -p "$dest/pwndbg"
  cp -r "$src"/{pwndbg,gdbinit.py,pyproject.toml,LICENSE.md} "$dest/pwndbg/"
  # As versões do pyproject.toml, menos o que só serve a outros programas ou
  # para ele se atualizar sozinho (aqui quem atualiza é o pacote).
  /opt/venv/bin/python3 -m venv "$dest/pwndbg/venv"
  /opt/venv/bin/python3 -I - "$src/pyproject.toml" >"$t/requisitos" <<'PY'
import re, sys, tomllib
fora = {"ziglang", "decomp2dbg", "libbs", "uv"}
for d in tomllib.load(open(sys.argv[1], "rb"))["project"]["dependencies"]:
    if re.match(r"[\w.-]+", d)[0] not in fora:
        print(d)
PY
  cat "$t/requisitos"
  "$dest/pwndbg/venv/bin/python3" -m pip install -q -r "$t/requisitos"
  wrapper pwndbg "PWNDBG_VENV_PATH=$dest/pwndbg/venv PWNDBG_NO_AUTOUPDATE=1 exec gdb -q -x $dest/pwndbg/gdbinit.py \"\$@\""

  src=$(scratch_copy gef)
  mkdir -p "$dest/gef"
  cp "$src"/{gef.py,LICENSE} "$dest/gef/"
  wrapper gef "exec gdb -q -x $dest/gef/gef.py \"\$@\""
  src=$(scratch_copy gdb-dashboard)
  mkdir -p "$dest/dashboard"
  cp "$src/.gdbinit" "$src/LICENSE" "$dest/dashboard/"
  wrapper gdb-dashboard "exec gdb -q -x $dest/dashboard/.gdbinit \"\$@\""

  src=$(scratch_copy gdb-frontend)
  cp -r "$src" "$dest/frontend"
  rm -rf "$dest/frontend/.git"
  # Só este aparelho entra: o padrão dele já é 127.0.0.1.
  wrapper gdbfrontend "exec $dest/frontend/gdbfrontend \"\$@\""

  printf '%s\n' '#include <string.h>' 'int conta(int n) { char b[8]; memset(b, n, 8); return b[0] + n; }' \
    'int main(void) { int *p = 0; return conta(3) + *p; }' >"$t/t.c"
  gcc -g -O0 -o "$t/t" "$t/t.c"
  says 'conta' env TERM=xterm pwndbg -batch -ex 'break conta' -ex run -ex 'context code backtrace' "$t/t"
  says 'conta' env TERM=xterm gef -batch -ex 'break conta' -ex run -ex bt "$t/t"
  says 'conta' env TERM=xterm gdb-dashboard -batch -ex 'break conta' -ex run -ex dashboard "$t/t"
  says GDBFrontend gdbfrontend --help
  rm -rf /tmp/src-{pwndbg,gef,gdb-dashboard,gdb-frontend} "$t"
}

# Os depuradores de janela: gf (leve, com linha do tempo) e Seer (Qt). Abrem
# com `tela gf2 PROGRAMA` e `tela seergdb PROGRAMA`.
addon_gdbgui() {
  local src dest=$BENCH/gdbgui
  need_repo gf
  need_repo seer
  rm -rf "$dest"
  mkdir -p "$dest/bin"
  build_deps libx11-dev libfreetype-dev qt6-base-dev qt6-charts-dev qt6-svg-dev libgl-dev libvulkan-dev cmake ninja-build
  src=$(scratch_copy gf)
  g++ "$src/gf2.cpp" -o "$dest/bin/gf2" -O2 -w -fsigned-char -DUI_FREETYPE -I/usr/include/freetype2 -lX11 -lfreetype -pthread
  cp "$src/LICENSE" "$dest/gf-LICENSE" 2>/dev/null || true
  rm -rf "$src"
  src=$(scratch_copy seer)
  cmake -S "$src/src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DQTVERSION=QT6
  ninja -C "$src/_b" -j "$(nproc)"
  install -m 755 "$src/_b/seergdb" "$dest/bin/"
  cp "$src/LICENSE" "$dest/seer-LICENSE"
  rm -rf "$src"
  bundle_libs "$dest" "$dest"/bin/*
  build_deps_done
  lib_wrapper gf2 "$dest"
  lib_wrapper seergdb "$dest"
  check_libs "$dest" "$dest"/bin/*
  says seergdb env QT_QPA_PLATFORM=offscreen seergdb --help
}

# ─── Depuração: rastrear, memória e desempenho ──────────────────────────────

addon_rastreio() {
  local r src b dest=$BENCH/rastreio t=/tmp/rastreio-teste
  for r in strace heaptrack ProcDump-Linux tracy; do need_repo "$r"; done
  rm -rf "$dest" "$t"
  mkdir -p "$dest/bin" "$t"
  build_deps autoconf automake gawk libunwind-dev libdw-dev libelf-dev libboost-iostreams-dev libboost-program-options-dev \
    libboost-filesystem-dev libboost-system-dev libboost-container-dev libzstd-dev zlib1g-dev libglfw3-dev libfreetype-dev \
    libcapstone-dev libdbus-1-dev libgl-dev pkg-config cmake ninja-build

  src=$(scratch_copy strace)
  (cd "$src" && ./bootstrap && ./configure --prefix="$dest" --disable-gcc-Werror --enable-mpers=no && make -j"$(nproc)" && make install)
  rm -rf "$src"
  gcc -O2 -Wall -o "$dest/bin/semfiltro" "$HERE/portes/depurar/semfiltro.c"
  install -m 755 "$HERE/portes/depurar/strace.sh" /opt/bin/strace

  src=$(scratch_copy heaptrack)
  # Para o GCC 14 é erro o ponteiro que o teste da libunwind do heaptrack passa: volta a ser aviso.
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest/heaptrack" -DHEAPTRACK_BUILD_GUI=OFF \
    -DCMAKE_C_FLAGS=-Wno-error=incompatible-pointer-types
  ninja -C "$src/_b" -j "$(nproc)" install
  rm -rf "$src"
  for b in heaptrack heaptrack_print; do
    wrapper "$b" "LD_LIBRARY_PATH=$dest/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH} exec $dest/heaptrack/bin/$b \"\$@\""
  done

  src=$(scratch_copy ProcDump-Linux)
  (cd "$src" && RUSTUP_TOOLCHAIN=${RUSTUP_TOOLCHAIN:-stable} cargo build --release --locked -p procdump-cli)
  install -m 755 "$CARGO_TARGET_DIR/release/procdump" "$dest/bin/"
  rm -rf "$src"
  wrapper procdump "exec $dest/bin/procdump \"\$@\""

  # O programa que recebe as medições e, em share/tracy, a biblioteca que o seu
  # programa leva (TracyClient.cpp).
  src=$(scratch_copy tracy)
  # Sem a janela de escolher arquivo, que pede serviços de um PC: o arquivo vai
  # na linha de comando (tela tracy-profiler ARQ.tracy).
  for b in capture csvexport profiler; do
    cmake -S "$src/$b" -B "$src/_$b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DNO_ISA_EXTENSIONS=ON -DLEGACY=ON -DNO_FILESELECTOR=ON
    ninja -C "$src/_$b" -j "$(nproc)"
    install -m 755 "$src/_$b/tracy-$b" "$dest/bin/"
    lib_wrapper "tracy-$b" "$dest"
  done
  mkdir -p "$dest/share/tracy"
  cp -a "$src/public/." "$src/LICENSE" "$dest/share/tracy/"
  rm -rf "$src"
  local -a progs=("$dest"/bin/* "$dest"/heaptrack/bin/* "$dest"/heaptrack/lib/heaptrack/libexec/* "$dest"/heaptrack/lib/heaptrack/*.so)
  bundle_libs "$dest" "${progs[@]}"
  build_deps_done
  check_libs "$dest" "${progs[@]}"

  printf '%s\n' '#include <stdlib.h>' 'int main(void) { for (int i = 0; i < 100; i++) malloc(1000); return 0; }' >"$t/t.c"
  gcc -g -O0 -o "$t/t" "$t/t.c"
  (cd "$t" && strace -c -o "$t/conta" ./t && grep -q execve "$t/conta")
  (cd "$t" && "$dest/bin/semfiltro" strace -o "$t/conta2" ./t && grep -q execve "$t/conta2")
  (cd "$t" && heaptrack -o "$t/h" ./t >/dev/null && heaptrack_print "$(find "$t" -name 'h*' | sed -n 1p)" | grep -q 'total memory leaked: 100')
  says procdump procdump --help
  says tracy tracy-capture -h
  rm -rf "$t"
}

# O comando depurar: roda um programa no GDB, no heaptrack e no strace e
# explica em português o que deu errado.
addon_depurar() {
  local dest=$BENCH/depurar t=/tmp/depurar-teste
  rm -rf "$dest" "$t"
  mkdir -p "$dest" "$t"
  install -m 644 "$HERE/portes/depurar/depurar.py" "$dest/depurar.py"
  install -m 644 "$HERE/portes/depurar/relato.py" "$dest/relato.py"
  install -m 644 "$HERE/portes/depurar/proot.py" "$dest/proot.py"
  wrapper depurar "exec /usr/bin/python3 -I $dest/depurar.py \"\$@\""
  printf '%s\n' '#include <stdio.h>' '#include <stdlib.h>' 'int main(int c, char **v) {' \
    '  for (int i = 0; i < 100; i++) if (!malloc(5000)) return 9;' '  if (!fopen("fase1.dat", "rb")) puts("sem fase");' \
    '  int *p = c > 1 ? &c : 0;' '  return *p;' '}' >"$t/t.c"
  gcc -g -O0 -w -o "$t/t" "$t/t.c"
  (
    cd "$t"
    depurar --tempo 60 ./t >cai.txt || true
    { grep -q 'O programa CAIU (SIGSEGV)' cai.txt && grep -q 'Parou em main, em .*t\.c:7' cai.txt && grep -q 'fase1\.dat' cai.txt; } ||
      { cat cai.txt; exit 1; }
    depurar --tempo 60 --so memoria ./t bem >bem.txt || true
    grep -q '500.00K em 100 pedidos: main' bem.txt || { cat bem.txt; exit 1; }
  )
  rm -rf "$t"
}

# ─── A tela: programas com janela no navegador do celular ───────────────────

# tela PROGRAMA: abre o programa numa tela virtual e mostra o endereço, que só
# este aparelho alcança.
addon_tela() {
  local dest=$BENCH/tela t=/tmp/tela-teste
  rm -rf "$dest" "$t"
  mkdir -p "$dest" "$t"
  install -m 644 "$HERE/portes/tela/tela.py" "$dest/tela.py"
  install -m 644 "$HERE/portes/tela/openbox.xml" "$dest/openbox.xml"
  wrapper tela "exec /usr/bin/python3 -I $dest/tela.py \"\$@\""
  (
    cd "$t"
    export HOME=$t
    tela xterm -e true >aberta.txt
    grep -q 'http://127.0.0.1:' aberta.txt
    curl -fsS -o pagina.html "$(sed -nE 's|.*(http://127\.0\.0\.1:[0-9]+/[^#? ]*).*|\1|p' aberta.txt | sed -n 1p)"
    grep -qi vnc pagina.html
    tela estado
    tela parar
  )
  rm -rf "$t"
}

# ─── Depuração de jogos: PINCE, RenderDoc, apitrace ─────────────────────────

# PINCE: procura e muda valores na memória de um jogo (o Cheat Engine do
# Linux). No celular ele não pode se prender a um programa já aberto: use
# "Create process". O libmemscan é em Zig, na versão que o install.sh pede.
addon_pince() {
  need_repo PINCE
  local src dest=$BENCH/pince zig=/tmp/zig-pince v
  src=$(scratch_copy PINCE)
  git -C "$src" submodule update -q --init --recursive --depth 1 libmemscan
  v=$(sed -nE 's|.*ziglang.org/download/([0-9.]+)/.*|\1|p' "$src/install.sh" | sed -n 1p)
  build_deps qt6-l10n-tools python3-dev
  rm -rf "$dest" "$zig"
  /opt/venv/bin/python3 -m venv "$zig"
  "$zig/bin/python3" -m pip install -q "ziglang==$v"
  (cd "$src/libmemscan" && ZIG_GLOBAL_CACHE_DIR=/tmp/zig-cache "$zig/bin/python3" -m ziglang build -Doptimize=ReleaseFast)
  mkdir -p "$src/libpince/libmemscan" "$src/i18n/qm" "$src/libpince/libmono_collector"
  cp "$src/libmemscan/zig-out/lib/libmemscan.so" "$src/libmemscan/memscan.py" "$src/libpince/libmemscan/"
  # O coletor do Mono entra no jogo: um para cada tipo de programa.
  (
    cd "$src/mono_collector"
    export ZIG_GLOBAL_CACHE_DIR=/tmp/zig-cache
    "$zig/bin/python3" -m ziglang build -Doptimize=ReleaseFast -Dtarget=x86_64-windows-gnu
    cp zig-out/bin/mono_collector.dll ../libpince/libmono_collector/mono_collector_wine_x64.dll
    "$zig/bin/python3" -m ziglang build -Doptimize=ReleaseFast -Dtarget=x86-windows-gnu
    cp zig-out/bin/mono_collector.dll ../libpince/libmono_collector/mono_collector_wine_x86.dll
  ) || echo "PINCE: sem o coletor do Mono"
  /usr/lib/qt6/bin/lrelease "$src"/i18n/ts/*.ts >/dev/null
  mv "$src"/i18n/ts/*.qm "$src/i18n/qm/"
  mkdir -p "$dest"
  rm -rf "$src"/{.git,libmemscan,mono_collector,ci,docs}
  cp -a "$src/." "$dest/"
  /opt/venv/bin/python3 -m venv "$dest/.venv"
  # O keystone não tem pacote pronto para esta máquina: compila do fonte.
  "$dest/.venv/bin/python3" -m pip install -q -r "$src/requirements.txt"
  build_deps_done
  wrapper pince "cd $dest && exec .venv/bin/python3 PINCE.py \"\$@\""
  (cd "$dest" && QT_QPA_PLATFORM=offscreen .venv/bin/python3 -c 'import PyQt6.QtWidgets, capstone, keystone, pygdbmi, libpince.debugcore; print("PINCE ok")')
  rm -rf "$src" "$zig" /tmp/zig-cache
}

# RenderDoc e apitrace gravam os quadros de um jogo OpenGL/Vulkan. O RenderDoc
# só é oficial em x86-64 no Linux: aqui vai a parte de linha de comando.
addon_graficos() {
  local src b dest=$BENCH/graficos
  need_repo renderdoc
  need_repo apitrace
  rm -rf "$dest"
  mkdir -p "$dest"
  build_deps cmake ninja-build pkg-config python3-dev libx11-dev libx11-xcb-dev libxcb1-dev libxcb-keysyms1-dev libgl-dev libegl-dev \
    libxext-dev libwaffle-dev libproc2-dev bison autoconf automake
  src=$(scratch_copy apitrace)
  git -C "$src" submodule update -q --init --recursive --depth 1
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest/apitrace" -DENABLE_GUI=OFF \
    -DBUILD_TESTING=OFF -DCMAKE_C_FLAGS=-fsigned-char -DCMAKE_CXX_FLAGS=-fsigned-char
  ninja -C "$src/_b" -j "$(nproc)" install
  rm -rf "$src"
  src=$(scratch_copy renderdoc)
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest/renderdoc" -DENABLE_QRENDERDOC=OFF \
    -DENABLE_PYRENDERDOC=OFF
  ninja -C "$src/_b" -j "$(nproc)" install
  rm -rf "$src"
  bundle_libs "$dest" "$dest"/apitrace/bin/* "$dest"/apitrace/lib/apitrace/wrappers/*.so "$dest"/renderdoc/bin/renderdoccmd \
    "$dest"/renderdoc/lib/librenderdoc.so
  build_deps_done
  for b in apitrace glretrace eglretrace; do
    wrapper "$b" "LD_LIBRARY_PATH=$dest/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH} exec $dest/apitrace/bin/$b \"\$@\""
  done
  wrapper renderdoccmd "LD_LIBRARY_PATH=$dest/lib:$dest/renderdoc/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH} exec $dest/renderdoc/bin/renderdoccmd \"\$@\""
  says 'usage: apitrace' apitrace help
  says renderdoc renderdoccmd --help
}

# ─── Os que pedem root e contadores do processador ──────────────────────────

# rr grava uma execução e volta no tempo; bpftrace e bcc olham o kernel; drgn
# lê a memória dele. Num celular sem root nada disso é permitido: os comandos
# existem (para um PC, um Colab ou um aparelho com root) e avisam o que usar.
addon_rr() {
  need_repo rr
  local src dest=$BENCH/rr
  src=$(scratch_copy rr)
  build_deps capnproto libcapnp-dev pkg-config cmake ninja-build python3-pexpect zlib1g-dev libzstd-dev
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest" -Ddisable32bit=ON -DBUILD_TESTS=OFF \
    -Dstrip=ON
  ninja -C "$src/_b" -j "$(nproc)" install
  bundle_libs "$dest" "$dest/bin/rr"
  build_deps_done
  install -m 755 "$HERE/portes/depurar/precisa-root.sh" "$dest/precisa-root.sh"
  wrapper rr "$dest/precisa-root.sh rr || exit 1
LD_LIBRARY_PATH=$dest/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH} exec $dest/bin/rr \"\$@\""
  check_libs "$dest" "$dest/bin/rr"
  LD_LIBRARY_PATH=$dest/lib "$dest/bin/rr" --version
  rm -rf "$src"
}

addon_bpf() {
  local src v dest=$BENCH/bpf
  need_repo bcc
  need_repo bpftrace
  need_repo drgn
  rm -rf "$dest"
  mkdir -p "$dest"
  apt-get update -qq
  v=$(apt-cache show llvm-dev | sed -nE 's/^Depends:.*llvm-([0-9]+)-dev.*/\1/p' | sed -n 1p)
  build_deps cmake ninja-build pkg-config bison flex "llvm-$v-dev" "libclang-$v-dev" "clang-$v" "libpolly-$v-dev" libelf-dev libdw-dev \
    libbpf-dev libcereal-dev binutils-dev libpcap-dev zlib1g-dev liblzma-dev libdebuginfod-dev python3-dev python3-setuptools \
    autoconf automake libtool libjson-c-dev libkdumpfile-dev libpcre2-dev systemtap-sdt-dev xxd libzstd-dev libedit-dev
  src=$(scratch_copy bcc)
  git -C "$src" submodule update -q --init --recursive --depth 1
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest" -DENABLE_LLVM_SHARED=ON \
    -DENABLE_EXAMPLES=OFF -DENABLE_TESTS=OFF -DENABLE_MAN=OFF -DPYTHON_CMD=python3 -DPY_SKIP_DEB_LAYOUT=1 -DLLVM_DIR="/usr/lib/llvm-$v/lib/cmake/llvm"
  ninja -C "$src/_b" -j "$(nproc)" install
  rm -rf "$src"
  src=$(scratch_copy bpftrace)
  git -C "$src" submodule update -q --init --recursive --depth 1
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest" -DCMAKE_PREFIX_PATH="$dest" -DBUILD_TESTING=OFF \
    -DLLVM_DIR="/usr/lib/llvm-$v/lib/cmake/llvm" -DENABLE_MAN=OFF
  ninja -C "$src/_b" -j "$(nproc)" install
  rm -rf "$src"
  src=$(scratch_copy drgn)
  /opt/venv/bin/python3 -m venv "$dest/venv"
  "$dest/venv/bin/python3" -m pip install -q setuptools
  "$dest/venv/bin/python3" -m pip install -q --no-build-isolation "$src"
  rm -rf "$src"
  bundle_libs "$dest" "$dest/bin/bpftrace" "$dest"/lib/libbcc*.so "$(find "$dest/venv" -name '_drgn*.so' | sed -n 1p)"
  build_deps_done
  install -m 755 "$HERE/portes/depurar/precisa-root.sh" "$dest/precisa-root.sh"
  wrapper bpftrace "$dest/precisa-root.sh bpftrace || exit 1
LD_LIBRARY_PATH=$dest/lib exec $dest/bin/bpftrace \"\$@\""
  wrapper drgn "$dest/precisa-root.sh drgn || exit 1
LD_LIBRARY_PATH=$dest/lib exec $dest/venv/bin/drgn \"\$@\""
  wrapper bcc "[ \$# -gt 0 ] || { ls $dest/share/bcc/tools | grep -v '\\.\\|^doc\$\\|^lib\$'; exit 0; }
$dest/precisa-root.sh bcc || exit 1
t=\$1; shift; LD_LIBRARY_PATH=$dest/lib PYTHONPATH=$dest/lib/python3/dist-packages exec /usr/bin/python3 $dest/share/bcc/tools/\$t \"\$@\""
  LD_LIBRARY_PATH=$dest/lib "$dest/bin/bpftrace" --version
  LD_LIBRARY_PATH=$dest/lib "$dest/venv/bin/drgn" --version
  bcc | grep -q execsnoop
}

# ─── ImHex ──────────────────────────────────────────────────────────────────

# O editor hexadecimal: no celular, a versão web do próprio projeto (comando
# imhex); e o plcli, compilado do fork, que aplica um padrão a um arquivo pela
# linha de comando e devolve JSON — é o que o motor usa.
addon_imhex() {
  local src v dest=$BENCH/imhex cxx=g++
  need_repo ImHex
  need_repo ImHex-Patterns
  src=$(scratch_copy ImHex)
  git -C "$src" submodule update -q --init --depth 1 lib/external/pattern_language
  git -C "$src/lib/external/pattern_language" submodule update -q --init --recursive --depth 1
  command -v g++-14 >/dev/null && cxx=g++-14
  cmake -S "$src/lib/external/pattern_language" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER="$cxx" \
    -DLIBPL_BUILD_CLI_AS_EXECUTABLE=ON -DLIBPL_ENABLE_TESTS=OFF -DLIBPL_ENABLE_EXAMPLE=OFF
  ninja -C "$src/_b" -j "$(nproc)" plcli
  rm -rf "$dest"
  mkdir -p "$dest/bin" "$dest/padroes" "$dest/web"
  install -m 755 "$src/_b/cli/plcli" "$dest/bin/"
  cp "$src/LICENSE" "$dest/"
  rm -rf "$src"
  src=$(scratch_copy ImHex-Patterns)
  cp -r "$src"/{patterns,includes,LICENSE} "$dest/padroes/"
  rm -rf "$src"
  v=$(git ls-remote --tags https://github.com/WerWolv/ImHex.git 'v[0-9]*' | sed 's|.*refs/tags/v||; /\^{}/d' | sort -V | tail -n 1)
  fetch "https://github.com/WerWolv/ImHex/releases/download/v$v/imhex-$v-Web.zip" /tmp/imhex-web.zip
  unzip -q /tmp/imhex-web.zip -d "$dest/web"
  [[ -s $dest/web/imhex.wasm && -s $dest/web/wasm-config.js ]]
  rm -f /tmp/imhex-web.zip
  install -m 644 "$HERE/portes/imhex/imhex.py" "$dest/imhex.py"
  wrapper imhex "exec /usr/bin/python3 -I $dest/imhex.py \"\$@\""
  wrapper plcli "exec $dest/bin/plcli \"\$@\""
  # Um BMP de 2×2 lido pelo padrão da biblioteca.
  printf 'BM\x46\0\0\0\0\0\0\0\x36\0\0\0\x28\0\0\0\2\0\0\0\2\0\0\0\1\0\x18\0\0\0\0\0\x10\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0' >/tmp/teste.bmp
  printf '\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0' >>/tmp/teste.bmp
  plcli format -i /tmp/teste.bmp -p "$dest/padroes/patterns/bmp.hexpat" -I "$dest/padroes/includes" -o /tmp/teste.json
  grep -q -i width /tmp/teste.json
  rm -f /tmp/teste.bmp /tmp/teste.json
}

# ─── Motores de jogo, para abrir e testar jogos aqui ────────────────────────

# Abrem com `tela love JOGO.love`, `tela easyrpg-player`, `tela scummvm` e
# `tela retroarch`. O LÖVE e o EasyRPG usam o SDL3 que a bancada compilou.
addon_love() {
  need_repo love
  local src dest=$BENCH/love
  src=$(scratch_copy love)
  build_deps cmake ninja-build libfreetype-dev libharfbuzz-dev libopenal-dev libmodplug-dev libtheora-dev libvorbis-dev \
    libogg-dev libluajit-5.1-dev zlib1g-dev
  rm -rf "$dest"
  mkdir -p "$dest/lib"
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest" -DCMAKE_PREFIX_PATH="$BENCH/sdl3" \
    -DCMAKE_SKIP_INSTALL_RPATH=ON
  ninja -C "$src/_b" -j "$(nproc)" install
  ln -s "$BENCH/sdl3/lib/libSDL3.so.0" "$dest/lib/"
  bundle_libs "$dest" "$dest"/bin/love "$dest"/lib/liblove*.so
  build_deps_done
  lib_wrapper love "$dest"
  check_libs "$dest" "$dest/bin/love"
  love --version
  rm -rf "$src"
}

addon_easyrpg() {
  need_repo Player
  local src dest=$BENCH/easyrpg
  src=$(scratch_copy Player)
  build_deps cmake ninja-build libpixman-1-dev libpng-dev libfmt-dev zlib1g-dev libexpat1-dev libicu-dev libfreetype-dev \
    libharfbuzz-dev libmpg123-dev libsndfile1-dev libvorbis-dev libopusfile-dev libspeexdsp-dev nlohmann-json3-dev liblhasa-dev \
    libwildmidi-dev libxmp-dev libinih-dev
  rm -rf "$dest"
  mkdir -p "$dest/lib"
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$dest" -DCMAKE_PREFIX_PATH="$BENCH/sdl3" \
    -DPLAYER_BUILD_LIBLCF=ON -DPLAYER_WITH_FLUIDSYNTH=OFF -DPLAYER_WITH_FLUIDLITE=OFF -DBUILD_SHARED_LIBS=OFF -DCMAKE_CXX_FLAGS=-fsigned-char -DCMAKE_SKIP_INSTALL_RPATH=ON
  ninja -C "$src/_b" -j "$(nproc)" install
  ln -s "$BENCH/sdl3/lib/libSDL3.so.0" "$dest/lib/"
  bundle_libs "$dest" "$dest/bin/easyrpg-player"
  build_deps_done
  lib_wrapper easyrpg-player "$dest"
  check_libs "$dest" "$dest/bin/easyrpg-player"
  says EasyRPG easyrpg-player --version
  rm -rf "$src"
}

# ─── WapMap: o editor de mapas do Captain Claw, que só existia para Windows ──
# O porte (portes/wapmap) troca Direct3D 9, BASS e a API do Windows por SDL2 e
# código próprio. Os patches só valem para estes commits, por isso são fixos.
# Abre com `tela wapmap [NIVEL.wwd]`; sem DISPLAY o comando já faz isso.
WAPMAP_FONTES=(
  "WapMap=Zax37/WapMap@e3089d78b8ebf2c2704fbe4edd82882d4a8160bc"
  "hge=Zax37/hge@f003112e7e6759e78ead6e6e7d43894d600f71b5"
  "lua=lua/lua@6443185167c77adcc8552a3fee7edab7895db1a9"
  "stb=nothings/stb@21866938dc8288aec83f31bb02e655a0d3847cd7"
)
addon_wapmap() {
  local f n r c src=/tmp/src-wapmap dest=$BENCH/wapmap t=/tmp/wapmap-teste try i
  rm -rf "$src" "$dest" "$t"
  mkdir -p "$src" "$dest/recursos/cursores" "$dest/licencas" "$t"
  for f in "${WAPMAP_FONTES[@]}"; do
    n=${f%%=*} r=${f#*=} c=${f##*@} r=${r%@*}
    for try in 1 2 3; do
      rm -rf "${src:?}/$n"
      git init -q "$src/$n" && git -C "$src/$n" fetch -q --depth 1 "https://github.com/$r.git" "$c" &&
        git -C "$src/$n" -c advice.detachedHead=false checkout -q FETCH_HEAD && break
      [[ $try == 3 ]] && return 1
      sleep $((try * 10))
    done
  done
  # Fim de linha de Windows: os patches são em LF.
  find "$src/WapMap/WapMap" "$src/WapMap/shared" "$src/WapMap/incl" "$src/hge/src/helpers" -name '*.[ch]*' -type f -exec sed -i 's/\r$//' {} +
  patch -s -d "$src/WapMap" -p1 <"$HERE/portes/wapmap/wapmap.patch"
  patch -s -d "$src/hge" -p1 <"$HERE/portes/wapmap/hge.patch"
  cp -r "$HERE/portes/wapmap" "$src/porte"
  cmake -S "$src/porte" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DFONTES="$src/WapMap" -DHGE="$src/hge" -DLUA="$src/lua" -DSTB="$src/stb"
  ninja -C "$src/_b" -j "$(nproc)"
  install -m 755 "$src/_b/wapmap" "$dest/wapmap"
  strip "$dest/wapmap"
  cp -r "$src"/WapMap/res/copy/{brush,lang,data.sfs,logo.png,Changelog.html} "$dest/recursos/"
  i=102
  for f in HAND GRAB ZOOM_IN ZOOM_OUT; do
    cp "$src/WapMap/res/$f.cur" "$dest/recursos/cursores/$i.cur"
    i=$((i + 1))
  done
  cp "$src/WapMap/LICENSE" "$dest/licencas/WapMap"
  cp "$src/hge/license.txt" "$dest/licencas/hge"
  cp "$src/stb/LICENSE" "$dest/licencas/stb"
  tail -n 25 "$src/lua/lua.h" >"$dest/licencas/lua"
  grep -q 'Permission is hereby granted' "$dest/licencas/lua"
  wrapper wapmap "if [ -z \"\${DISPLAY:-}\${WAYLAND_DISPLAY:-}\${SDL_VIDEODRIVER:-}\" ] && command -v tela >/dev/null; then exec tela wapmap \"\$@\"; fi
exec $dest/wapmap \"\$@\""
  check_libs "$dest" "$dest/wapmap"
  # Abre sem vídeo nem som, prepara os dados dele e continua de pé até o tempo acabar.
  i=0
  SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy WAPMAP_DADOS=$t HOME=$t timeout 8 "$dest/wapmap" || i=$?
  [[ $i == 124 && -s $t/data.sfs && -s $t/settings.cfg ]]
  rm -rf "$src" "$t"
}

# ScummVM reconhece os jogos de aventura de todos os motores dele (scummvm
# --detect) e roda os dos motores mais usados. Todos os motores juntos passam
# de 300 MB e de uma hora de compilação.
addon_scummvm() {
  need_repo scummvm
  local src dest=$BENCH/scummvm
  src=$(scratch_copy scummvm)
  build_deps libsdl2-dev libfreetype-dev libpng-dev libjpeg-dev libvorbis-dev libflac-dev libmad0-dev libtheora-dev zlib1g-dev \
    libfluidsynth-dev libfribidi-dev libfaad-dev libgif-dev pkg-config
  rm -rf "$dest"
  (
    cd "$src"
    # shellcheck disable=SC2046
    ./configure --prefix="$dest" --enable-release --disable-all-engines --enable-detection-full \
      $(printf -- '--enable-engine=%s ' scumm scumm-7-8 he sci sci32 agi ags agos sky queen touche kyra lure gob groovie tinsel sword1 sword2 \
        parallaction cine cruise drascula made saga toon tucker wintermute director mohawk myst riven dreamweb hopkins neverhood prince \
        mortevielle voyeur zvision composer cge cge2 access avalanche bbvs titanic glk)
    make -j"$(nproc)"
    make install
  )
  bundle_libs "$dest" "$dest/bin/scummvm"
  build_deps_done
  lib_wrapper scummvm "$dest"
  check_libs "$dest" "$dest/bin/scummvm"
  says ScummVM scummvm --version
  scummvm --list-engines | grep -qi scumm
  rm -rf "$src"
}

addon_retroarch() {
  need_repo RetroArch
  local src dest=$BENCH/retroarch
  src=$(scratch_copy RetroArch)
  build_deps pkg-config libsdl2-dev libx11-dev libxext-dev libxxf86vm-dev libxkbcommon-dev libxkbcommon-x11-dev libgl-dev libegl-dev \
    libfreetype-dev libfontconfig-dev libasound2-dev libpulse-dev zlib1g-dev libssl-dev
  rm -rf "$dest"
  (cd "$src" && ./configure --prefix="$dest" --disable-qt --disable-wayland --disable-kms --disable-ffmpeg --disable-vulkan --disable-udev &&
    make -j"$(nproc)" && make install)
  bundle_libs "$dest" "$dest/bin/retroarch"
  build_deps_done
  lib_wrapper retroarch "$dest"
  check_libs "$dest" "$dest/bin/retroarch"
  says RetroArch retroarch --version
  rm -rf "$src"
}

# ─── Para o motor: compilar, descompilar e juntar ───────────────────────────

# A versão (tag) do commit fixado de NOME; à mão, sem ADDON_REVS, a mais nova.
tag_of() { # NOME
  local url="https://github.com/${REPO_SOURCE[$1]:-$GITHUB_OWNER/$1}.git"
  git ls-remote --tags "$url" "refs/tags/${REPO_TAG[$1]}" | awk -v rev="${ADDON_REV[$1]:-}" '
    { sub(/refs\/tags\//, "", $2); sub(/\^\{\}$/, "", $2) }
    rev == "" && $2 !~ /rc|alpha|beta|pre|dev/ || rev != "" && $1 == rev { print $2 }' | sort -V | tail -n 1
}

# O Zig, usado como compilador de C e C++ para Linux, Windows, macOS e
# WebAssembly. O cache vai pronto: montar a libc e a libc++ de cada alvo leva
# minutos num celular.
addon_zig() {
  local dest=$BENCH/zig t=/tmp/zig-teste alvo o
  local -a extra
  rm -rf "$dest" "$t"
  mkdir -p "$dest" "$t"
  /opt/venv/bin/python3 -m pip download -q --no-deps --only-binary :all: -d "$t" "ziglang==$ZIG_VERSION"
  unzip -q "$t"/ziglang-*.whl 'ziglang/*' -d "$t"
  mv "$t/ziglang/zig" "$t/ziglang/lib" "$dest/"
  chmod 755 "$dest/zig"
  wrapper zig "export ZIG_GLOBAL_CACHE_DIR=$dest/cache
exec $dest/zig \"\$@\""
  zig version
  printf '%s\n' '#include <math.h>' '#include <stdio.h>' '#include <stdlib.h>' \
    'int main(int c, char **v) { printf("oi %d %.1f\n", c, sqrt(atof("16"))); return 0; }' >"$t/a.c"
  printf '%s\n' '#include <algorithm>' '#include <iostream>' '#include <map>' '#include <string>' '#include <vector>' \
    'int main() { std::map<std::string, int> m{{"oi", 7}}; std::vector<int> v{3, 1, 2}; std::sort(v.begin(), v.end());' \
    '  for (auto &p : m) std::cout << p.first << " " << p.second << " " << v[0] << "\n"; }' >"$t/b.cpp"
  export ZIG_LOCAL_CACHE_DIR=$t/local
  # Os alvos e as opções do fontes.py do motor.
  for alvo in $ZIG_TARGETS; do
    for o in -O2 -Os; do
      [[ $o == -O2 || $alvo == aarch64-linux-musl || $alvo == wasm32-wasi ]] || continue
      extra=(-lm)
      [[ $alvo != wasm32-wasi ]] || extra=(-lm -fno-exceptions)
      zig cc -target "$alvo" "$o" -s "$t/a.c" -o "$t/a-$alvo" "${extra[@]}"
      zig c++ -target "$alvo" "$o" -s "$t/b.cpp" -o "$t/b-$alvo" "${extra[@]}"
    done
  done
  file "$t"/[ab]-*
  [[ $("$t/a-$(uname -m)-linux-musl") == "oi 1 4.0" && $("$t/b-$(uname -m)-linux-musl") == "oi 7 1" ]]
  unset ZIG_LOCAL_CACHE_DIR
  rm -rf "$t"
  du -sm "$dest" "$dest/cache"
}

# Python e Ren'Py: do bytecode de volta ao código.
addon_decompilar() {
  local src dest=$BENCH/decompilar t=/tmp/decompilar-teste
  need_repo pycdc
  need_repo unrpyc
  rm -rf "$dest" "$t"
  mkdir -p "$dest/bin" "$dest/unrpyc" "$t"
  src=$(scratch_copy pycdc)
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release
  ninja -C "$src/_b" -j "$(nproc)" pycdc pycdas
  install -m 755 "$src/_b/pycdc" "$src/_b/pycdas" "$dest/bin/"
  cp "$src/LICENSE" "$dest/pycdc-LICENSE"
  wrapper pycdc "exec $dest/bin/pycdc \"\$@\""
  wrapper pycdas "exec $dest/bin/pycdas \"\$@\""
  pycdc "$(find "$src/tests/compiled" -name 'if_elif_else.*.pyc' | sort -V | tail -n 1)" >"$t/a.py"
  grep -q elif "$t/a.py"
  rm -rf "$src"
  src=$(scratch_copy unrpyc)
  cp -r "$src"/{unrpyc.py,deobfuscate.py,decompiler,LICENSE} "$dest/unrpyc/"
  # -E -s: só o Python do sistema e a pasta do próprio unrpyc.
  wrapper unrpyc "exec /usr/bin/python3 -E -s $dest/unrpyc/unrpyc.py \"\$@\""
  cp "$(find "$src/testcases/compiled" -name script.rpyc | sort -V | tail -n 1)" "$t/"
  unrpyc --clobber "$t/script.rpyc"
  grep -q '^label ' "$t/script.rpy"
  rm -rf "$src" "$t"
}

# Os motores mais antigos e menos comuns: LuaJIT (ljd) e Lua (unluac), HashLink
# (hlbc), Director (projectorrays), instaladores (innoextract, unshield), WebAssembly (wabt) e o UPX.
addon_abridores() {
  local r src b dest=$BENCH/abridores t=/tmp/abridores-teste
  for r in luajit-decompiler-v2 unluac hlbc ProjectorRays; do need_repo "$r"; done
  rm -rf "$dest" "$t"
  mkdir -p "$dest"/{bin,licencas} "$t"
  build_deps innoextract unshield wabt upx-ucl libboost-dev libmpg123-dev zlib1g-dev cmake ninja-build pkg-config luajit lua5.1
  export JAVA_HOME
  JAVA_HOME=$(jdk21_home)

  # O ljd só existia para Windows: a entrada é nossa, e as poucas funções do
  # Windows que ele chama estão em portes/luajit/win.
  src=$(scratch_copy luajit-decompiler-v2)
  rm "$src/main.cpp"
  install -m 644 "$HERE/portes/luajit/principal.cpp" "$src/"
  mkdir "$src/win"
  install -m 644 "$HERE/portes/luajit/win/windows.h" "$HERE/portes/luajit/win/conio.h" "$HERE/portes/luajit/win/fileapi.h" "$HERE/portes/luajit/win/shlwapi.h" "$src/win/"
  find "$src" -name '*.h' -o -name '*.cpp' | xargs sed -i '/^#include "/s/\\/\//g'
  sed -i 's/^\tstruct Local;/public:\n\tstruct Local;/; s/^\tstruct SlotScope;/\tstruct SlotScope;\nprivate:/' "$src/ast/ast.h"
  (cd "$src" && g++ -std=c++20 -O2 -w -fpermissive -funsigned-char -D_CHAR_UNSIGNED -Iwin -I. -o "$dest/bin/ljd" principal.cpp bytecode/*.cpp ast/ast.cpp lua/lua.cpp -lpthread)
  cp "$src/LICENSE" "$dest/licencas/ljd"
  rm -rf "$src"

  src=$(scratch_copy unluac)
  mkdir "$t/unluac"
  find "$src/src" -name '*.java' -print0 | xargs -0 "$JAVA_HOME/bin/javac" --release 11 -nowarn -encoding UTF-8 -d "$t/unluac"
  "$JAVA_HOME/bin/jar" --create --file "$dest/unluac.jar" --main-class unluac.Main -C "$t/unluac" .
  cp "$src"/[Ll][Ii][Cc][Ee][Nn][Ss][Ee]* "$dest/licencas/unluac"
  wrapper unluac "exec java -jar $dest/unluac.jar \"\$@\""
  rm -rf "$src"

  # Só o programa de terminal: a janela dele pede uma biblioteca que não está no repositório.
  src=$(scratch_copy hlbc)
  sed -i '/"crates\/gui",/d; /^egui_ui_refresh/d' "$src/Cargo.toml"
  echo 'fn main() {}' >"$src/crates/cli/build.rs"
  (cd "$src" && RUSTUP_TOOLCHAIN=${RUSTUP_TOOLCHAIN:-stable} cargo build --release -p hlbc-cli --no-default-features)
  install -m 755 "$CARGO_TARGET_DIR/release/hlbc" "$dest/bin/"
  cp "$src"/LICENSE* "$dest/licencas/hlbc"
  rm -rf "$src"

  src=$(scratch_copy ProjectorRays)
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release
  ninja -C "$src/_b" -j "$(nproc)" projectorrays
  install -m 755 "$(find "$src/_b" -name projectorrays -type f | head -n 1)" "$dest/bin/"
  cp "$src/LICENSE" "$dest/licencas/projectorrays"
  rm -rf "$src"

  for b in innoextract unshield wasm-decompile wasm2wat wat2wasm wasm-objdump wasm2c wasm-strip upx; do
    install -m 755 "$(readlink -f "/usr/bin/$b")" "$dest/bin/$b"
  done
  for b in innoextract unshield wabt upx-ucl; do cp "/usr/share/doc/$b/copyright" "$dest/licencas/$b"; done
  cp /usr/bin/true "$t/verdade"
  # Os bytecodes da prova, antes de o luajit e o luac saírem com o build_deps.
  printf '%s\n' 'local vidas = 3' 'print("vidas", vidas * 2)' >"$t/a.lua"
  luajit -b "$t/a.lua" "$t/jit.luac"
  luac5.1 -o "$t/lua51.luac" "$t/a.lua"
  bundle_libs "$dest" "$dest"/bin/*
  build_deps_done
  for b in "$dest"/bin/*; do lib_wrapper "${b##*/}" "$dest"; done
  check_libs "$dest" "$dest"/bin/*

  ljd "$t/jit.luac" "$t/ljd"
  grep -r '"vidas"' "$t/ljd"
  unluac "$t/lua51.luac" | grep '"vidas"'
  printf '%s\n' '(module (func (export "soma") (param i32 i32) (result i32) local.get 0 local.get 1 i32.add))' >"$t/a.wat"
  wat2wasm "$t/a.wat" -o "$t/a.wasm"
  wasm-decompile "$t/a.wasm" | grep soma
  upx -q -o "$t/menor" "$t/verdade" || echo "o upx não comprime este programa"
  says 'usage' hlbc --help
  says 'decompile' projectorrays --help
  says 'innoextract' innoextract --version
  says 'unshield' unshield -V
  rm -rf "$t"
  du -sm "$dest" | cut -f1
}

# Pacotes e roteiros de visual novels.
addon_novela() {
  local src b dest=$BENCH/novela
  need_repo msg-tool
  rm -rf "$dest"
  mkdir -p "$dest"/{bin,licencas}
  build_deps cmake ninja-build pkg-config nasm clang libclang-dev
  src=$(scratch_copy msg-tool)
  (cd "$src" && RUSTUP_TOOLCHAIN=${RUSTUP_TOOLCHAIN:-stable} cargo build --release)
  install -m 755 "$CARGO_TARGET_DIR/release/msg_tool" "$dest/bin/msg-tool"
  cp "$src"/LICENSE* "$dest/licencas/msg-tool"
  rm -rf "$src"

  bundle_libs "$dest" "$dest"/bin/*
  build_deps_done
  for b in "$dest"/bin/*; do lib_wrapper "${b##*/}" "$dest"; done
  check_libs "$dest" "$dest"/bin/*
  says 'unpack' msg-tool --help
  du -sm "$dest" | cut -f1
}

# Programas de PlayStation 2 em C++.
addon_ps2() {
  local src b dest=$BENCH/ps2
  need_repo PS2Recomp
  rm -rf "$dest"
  mkdir -p "$dest"/{bin,licencas}
  build_deps cmake ninja-build pkg-config
  # Os dois programas que traduzem; o runtime (ps2xRuntime) entra em cada port.
  src=$(scratch_copy PS2Recomp)
  # As bibliotecas são presas por commit: um clone raso não chega nele depois que o branch anda.
  grep -rl GIT_SHALLOW "$src" --include=CMakeLists.txt | xargs -r sed -i '/GIT_SHALLOW/d'
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release -DPS2X_BUILD_RUNTIME=OFF -DPS2X_BUILD_TEST=OFF -DPS2X_BUILD_STUDIO=OFF
  ninja -C "$src/_b" -j "$(nproc)" ps2_recomp ps2_analyzer
  for b in ps2_recomp ps2_analyzer; do install -m 755 "$(find "$src/_b" -name "$b" -type f | head -n 1)" "$dest/bin/"; done
  cp "$src"/LICENSE* "$dest/licencas/ps2recomp"
  rm -rf "$src"

  bundle_libs "$dest" "$dest"/bin/*
  build_deps_done
  for b in "$dest"/bin/*; do lib_wrapper "${b##*/}" "$dest"; done
  check_libs "$dest" "$dest"/bin/*
  says 'config.toml' ps2_recomp
  says 'input_elf' ps2_analyzer
  du -sm "$dest" | cut -f1
}

# O DirPlayer roda filmes do Director/Shockwave numa página: o motor o põe no
# APK, e dirplayer ARQUIVO|PASTA abre no navegador. Vem compilado do projeto dele.
DIRPLAYER_VERSAO=0.8.1
DIRPLAYER_SHA256=6f5000412c50833345a630ade25fb70359dc4e1aae66352c80de7da77542162c
addon_dirplayer() {
  local dest=$BENCH/dirplayer u=https://github.com/igorlira/dirplayer-rs z=/tmp/dirplayer.zip
  fetch "$u/releases/download/v$DIRPLAYER_VERSAO/dirplayer-polyfill-$DIRPLAYER_VERSAO.zip" "$z"
  sha_check "$DIRPLAYER_SHA256" "$z"
  rm -rf "$dest"
  mkdir -p "$dest"
  python3 -I -m zipfile -e "$z" "$dest"
  fetch "https://raw.githubusercontent.com/igorlira/dirplayer-rs/v$DIRPLAYER_VERSAO/LICENSE" "$dest/LICENSE.txt"
  echo "DirPlayer $DIRPLAYER_VERSAO, GPL-3.0. Código: $u" >"$dest/LEIA-ME.txt"
  find "$dest" -name '*.map' -delete
  install -m 644 "$HERE/portes/dirplayer.py" "$dest/dirplayer.py"
  wrapper dirplayer "exec /usr/bin/python3 -I $dest/dirplayer.py \"\$@\""
  test -s "$dest/dirplayer-polyfill.js"
  says 'uso: dirplayer' dirplayer --help
  rm -f "$z"
  du -sm "$dest" | cut -f1
}

# O que vem compilado dos próprios projetos: OnscripterYuri (visual novels
# NScripter numa página), Vineflower (Java) e Source 2 Viewer (.vpk da Valve).
ONSCRIPTER_VERSAO=v0.7.7beta
ONSCRIPTER_SHA256=7463f26534a42017f4a015eea342e88c3743b0dac44b4b512d94ba5e06da6e77
VINEFLOWER_VERSAO=1.12.0
VINEFLOWER_SHA256=1dfcfe974395734fa467ce620661c7623d05ba83670de0529b1fbd63ff548b9d
SOURCE2_VERSAO=21.2
SOURCE2_SHA256=d87e721c74e72f8f16bd0fa43e8020412602f24ff063ea5cadcc5f8f66af0df7
addon_prontas() {
  local t=/tmp/prontas g=https://github.com o=$BENCH/onscripter v=$BENCH/vineflower s=$BENCH/source2viewer
  rm -rf "$t" "$o" "$v" "$s"
  mkdir -p "$t" "$o" "$v" "$s"

  fetch "$g/YuriSizuku/OnscripterYuri/releases/download/$ONSCRIPTER_VERSAO/onsyuri_${ONSCRIPTER_VERSAO}_web.7z" "$t/o.7z"
  sha_check "$ONSCRIPTER_SHA256" "$t/o.7z"
  7z x -y -o"$t" "$t/o.7z" >/dev/null
  install -m 644 "$t"/onsyuri_web/onsyuri.{html,js,wasm} "$o/"
  fetch "https://raw.githubusercontent.com/YuriSizuku/OnscripterYuri/$ONSCRIPTER_VERSAO/LICENSE" "$o/LICENSE.txt"
  echo "OnscripterYuri $ONSCRIPTER_VERSAO, GPL-2.0. Código: $g/YuriSizuku/OnscripterYuri" >"$o/LEIA-ME.txt"
  # A letra japonesa dos jogos que não trazem a deles.
  apt-get update -qq
  (cd "$t" && apt-get download -qq fonts-vlgothic && dpkg-deb -x fonts-vlgothic_*.deb f)
  install -m 644 "$(find "$t/f" -name 'VL-Gothic-Regular.ttf' | head -n 1)" "$o/default.ttf"
  cp "$t/f/usr/share/doc/fonts-vlgothic/copyright" "$o/LICENCA-default.ttf.txt"
  install -m 644 "$HERE/portes/dirplayer.py" "$o/dirplayer.py"
  wrapper onscripter "exec /usr/bin/python3 -I $o/dirplayer.py \"\$@\""

  fetch "$g/Vineflower/vineflower/releases/download/$VINEFLOWER_VERSAO/vineflower-$VINEFLOWER_VERSAO.jar" "$v/vineflower.jar"
  sha_check "$VINEFLOWER_SHA256" "$v/vineflower.jar"
  wrapper vineflower "exec java -jar $v/vineflower.jar \"\$@\""

  fetch "$g/ValveResourceFormat/ValveResourceFormat/releases/download/$SOURCE2_VERSAO/cli-linux-arm64.zip" "$t/s.zip"
  sha_check "$SOURCE2_SHA256" "$t/s.zip"
  python3 -I -m zipfile -e "$t/s.zip" "$s"
  chmod 755 "$s/Source2Viewer-CLI"
  wrapper source2viewer "exec env DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 $s/Source2Viewer-CLI \"\$@\""

  says 'uso: dirplayer' onscripter --help
  says 'Vineflower' vineflower --help
  if [[ $(uname -m) == aarch64 ]]; then
    mkdir "$t/p"
    echo ola >"$t/p/ola.txt"
    source2viewer -i "$t/p" --vpk_create "$t/p.vpk"
    source2viewer -i "$t/p.vpk" -l | grep ola.txt
  fi
  rm -rf "$t"
  du -sm "$o" "$v" "$s" | cut -f1
}

# O GB Recompiled traduz jogos de Game Boy para C.
addon_gameboy() {
  local src dest=$BENCH/gameboy
  need_repo gb-recompiled
  src=$(scratch_copy gb-recompiled)
  rm -rf "$dest"
  mkdir -p "$dest"
  build_deps cmake ninja-build
  cmake -S "$src" -B "$src/_b" -G Ninja -DCMAKE_BUILD_TYPE=Release
  ninja -C "$src/_b" -j "$(nproc)" gbrecomp
  build_deps_done
  install -m 755 "$src/_b/bin/gbrecomp" "$dest/"
  # Cada projeto que ele cria leva uma cópia do runtime.
  cp -r "$src/runtime" "$src/LICENSE" "$dest/"
  wrapper gbrecomp "exec $dest/gbrecomp \"\$@\""
  says 'usage' gbrecomp --help
  rm -rf "$src"
}

# O que já se sabe de cada motor e de cada jogo: as notas do universal-modder
# (MIT), que o comando notas procura e o motor põe junto do resultado.
addon_notas() {
  local src dest=$BENCH/notas
  need_repo universal-modder
  src=$(scratch_copy universal-modder)
  rm -rf "$dest"
  mkdir -p "$dest"
  cp -r "$src/knowledge/games" "$src/knowledge/techniques" "$src/knowledge/index.json" "$src/LICENSE" "$dest/"
  cp -r "$src/skills/mod-any-game/references/engines" "$dest/motores"
  find "$dest" -type f ! -name '*.md' ! -name index.json ! -name LICENSE -delete
  install -m 644 "$HERE/portes/notas/notas.py" "$dest/"
  wrapper notas "exec /usr/bin/python3 -I $dest/notas.py \"\$@\""
  notas unity | grep '^motores/unity.md'
  notas --ler motores/unity.md | head -n 1
  rm -rf "$src"
  du -sm "$dest" | cut -f1
}

# O aapt2 da bancada fica no build-tools, fora do PATH das etapas.
com_aapt2() {
  PATH=$(printf '%s\n' "${ANDROID_HOME:-/opt/android-sdk}"/build-tools/*/ | sort -V | tail -n 1):$PATH
  aapt2 version
}

# APKs divididos e AABs: o bundletool (AAB em APK) e o juntar-apks (os APKs de
# um XAPK ou APKS num só, com a ARSCLib que vem no AntiSplit-M).
addon_apks() {
  local dest=$BENCH/apks t=/tmp/apks-teste v jar base
  need_repo AntiSplit-M
  export JAVA_HOME
  JAVA_HOME=$(jdk21_home)
  com_aapt2
  rm -rf "$dest" "$t"
  mkdir -p "$dest/juntar"
  v=$(tag_of bundletool)
  [[ -n $v ]]
  fetch "https://github.com/google/bundletool/releases/download/$v/bundletool-all-$v.jar" "$dest/bundletool.jar"
  wrapper bundletool "exec java -jar $dest/bundletool.jar \"\$@\""
  [[ $(bundletool version) == "$v" ]]
  jar=$(find "$(scratch_copy AntiSplit-M)/app/libs" -name 'ARSCLib-*.jar' | sort -V | tail -n 1)
  install -m 644 "$jar" "$dest/juntar/ARSCLib.jar"
  "$JAVA_HOME/bin/javac" -encoding UTF-8 -cp "$dest/juntar/ARSCLib.jar" -d "$dest/juntar" "$HERE/portes/juntar/JuntarApks.java"
  wrapper juntar-apks "exec java -Dstdout.encoding=UTF-8 -Dstderr.encoding=UTF-8 -cp '$dest/juntar:$dest/juntar/ARSCLib.jar' JuntarApks \"\$@\""

  # Um aplicativo de mentira dividido por idioma, tela e processador, e a volta.
  base=$(find "${ANDROID_HOME:-/opt/android-sdk}/platforms" -name android.jar | sort -V | tail -n 1)
  mkdir -p "$t"/{res/values,res/values-pt,res/drawable-mdpi,res/drawable-xxhdpi,base/manifest,base/lib/arm64-v8a}
  printf '%s\n' '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="org.trecompi.prova" android:versionCode="3" android:versionName="1">' \
    '<uses-sdk android:minSdkVersion="24" android:targetSdkVersion="34"/>' \
    '<application android:label="@string/nome" android:icon="@drawable/i" android:hasCode="false"/></manifest>' >"$t/AndroidManifest.xml"
  echo '<resources><string name="nome">Test</string></resources>' >"$t/res/values/s.xml"
  echo '<resources><string name="nome">Prova</string></resources>' >"$t/res/values-pt/s.xml"
  base64 -d >"$t/res/drawable-mdpi/i.png" <<<'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='
  cp "$t/res/drawable-mdpi/i.png" "$t/res/drawable-xxhdpi/i.png"
  (
    cd "$t"
    aapt2 compile --dir res -o res.zip
    aapt2 link --proto-format -o base.apk -I "$base" --manifest AndroidManifest.xml res.zip --auto-add-overlay
    unzip -q base.apk -d base
    mv base/AndroidManifest.xml base/manifest/
    gcc -shared -o base/lib/arm64-v8a/libprova.so -x c /dev/null
    (cd base && zip -q -r ../base.zip .)
    bundletool build-bundle --modules=base.zip --output=prova.aab
    bundletool build-apks --bundle=prova.aab --output=prova.apks --aapt2="$(command -v aapt2)"
    unzip -q prova.apks -d divididos
    mkdir varios
    mv divididos/splits/*.apk varios/
    ls varios
    juntar-apks varios junto.apk
    aapt2 dump badging junto.apk >cracha.txt
    grep "locales: .*'pt'" cracha.txt
    grep "densities: .*'480'" cracha.txt
    grep "native-code: .*'arm64-v8a'" cracha.txt
    aapt2 dump xmltree --file AndroidManifest.xml junto.apk >manifesto.txt
    if grep -i split manifesto.txt; then exit 1; fi
  )
  rm -rf "$t" /tmp/src-AntiSplit-M
}

# O JPEXS (FFDec): ActionScript, imagens e sons de um SWF.
addon_ffdec() {
  local dest=$BENCH/ffdec t=/tmp/ffdec-teste v
  rm -rf "$dest" "$t"
  mkdir -p "$dest" "$t"
  v=$(tag_of jpexs-decompiler)
  [[ -n $v ]]
  fetch "https://github.com/jindrapetrik/jpexs-decompiler/releases/download/$v/ffdec_${v#version}.zip" "$t/ffdec.zip"
  unzip -q "$t/ffdec.zip" -d "$dest" -x '*.exe' '*.bat' '*.icns' '*.ico'
  wrapper ffdec "exec java -Djava.awt.headless=true -jar $dest/ffdec-cli.jar \"\$@\""
  # Um SWF 6 com trace("oi") no primeiro quadro.
  printf 'FWS\006\035\0\0\0\010\0\0\014\001\0\011\003\226\004\0\0oi\0\046\0\100\0\0\0' >"$t/a.swf"
  (cd "$t" && ffdec -cli -format script:as -export script "$t/saida" "$t/a.swf")
  grep -rq 'trace("oi")' "$t/saida"
  rm -rf "$t"
}

# Os APKs-modelo em que o motor põe um jogo de PC. O do LÖVE é o oficial; os do
# Ren'Py, do EasyRPG e do J2ME saem do workflow build-modelos-android do
# bancada-workbench-apk, e o dos complementos os deixa em modelos/.
addon_modelos() {
  local dest=$BENCH/modelos f
  com_aapt2
  rm -rf "$dest"
  mkdir -p "$dest"
  fetch "https://github.com/love2d/love-android/releases/download/$LOVE_APK/love-$LOVE_APK-android-embed-norecording.apk" "$dest/love-$LOVE_APK.apk"
  sha_check "$LOVE_APK_SHA256" "$dest/love-$LOVE_APK.apk"
  for f in "${!MODELOS_SHA256[@]}"; do
    [[ -f $HERE/modelos/$f ]] || { echo "falta modelos/$f (release $MODELOS_TAG do bancada-workbench-apk)"; return 1; }
    sha_check "${MODELOS_SHA256[$f]}" "$HERE/modelos/$f"
    install -m 644 "$HERE/modelos/$f" "$dest/"
  done
  for f in "${!MODELO_J2ME_SHA256[@]}"; do
    [[ -f $HERE/modelos/$f ]] || { echo "falta modelos/$f (release $MODELO_J2ME_TAG do bancada-workbench-apk)"; return 1; }
    sha_check "${MODELO_J2ME_SHA256[$f]}" "$HERE/modelos/$f"
    install -m 644 "$HERE/modelos/$f" "$dest/"
  done
  for f in "$dest"/*.apk; do aapt2 dump badging "$f" | sed -n 's/^package: //p'; done
  ls -la "$dest"
}

# Os arquivos do dia a dia: o LibreOffice sem janela, o Pandoc, o MuPDF, o
# Tesseract, o Assimp e companhia, todos do Debian. A peça é o que a
# instalação deles muda. O fonte.py troca o formato das fontes de letra.
addon_documentos() {
  local dest=$BENCH/documentos t=/tmp/documentos-teste
  rm -rf "$dest" "$t"
  mkdir -p "$dest/py" "$t"
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends \
    libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui libreoffice-draw-nogui libreoffice-base-drivers \
    pandoc mupdf-tools djvulibre-bin ghostscript librsvg2-bin imagemagick libmagickcore-7.q16-10-extra libheif-plugin-libde265 libheif-plugin-dav1d \
    tesseract-ocr tesseract-ocr-por tesseract-ocr-eng assimp-utils mdbtools fluidsynth timgm6mb-soundfont openmpt123 \
    fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea
  apt-get clean
  /opt/venv/bin/python3 -m pip install -q --no-cache-dir --only-binary :all: --target "$dest/py" \
    "fonttools==$FONTTOOLS_VERSION" "brotli==$BROTLI_VERSION" "pillow==$PILLOW_VERSION"
  rm -rf "$dest/py/bin" "$dest/py/share"
  install -m 644 "$HERE/portes/documentos/fonte.py" "$dest/"
  wrapper fonte "exec /opt/venv/bin/python3 -I $dest/fonte.py \"\$@\""
  # Um texto vira DOCX, PDF, foto e texto de novo.
  printf '# Relatório\n\nAção, coração e **pão**.\n' >"$t/a.md"
  pandoc "$t/a.md" -o "$t/a.docx"
  soffice "-env:UserInstallation=file://$t/perfil" --headless --convert-to pdf --outdir "$t" "$t/a.docx"
  mutool draw -q -F txt -o - "$t/a.pdf" | grep 'Ação, coração e pão'
  mutool draw -q -r 200 -o "$t/a.png" "$t/a.pdf" 1
  OMP_THREAD_LIMIT=1 tesseract "$t/a.png" - -l por+eng | grep 'coração'
  magick "$t/a.png" "$t/a.webp"
  fonte /usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf "$t/a.woff2"
  assimp version | head -n 4
  # As que os casos do rodar.py usam, e quanto a peça ocupa.
  command -v rsvg-convert ddjvu gs fluidsynth openmpt123 mdb-export assimp
  rm -rf "$t"
  du -sh "$dest" /usr/lib/libreoffice /usr/bin/pandoc /usr/share/tesseract-ocr
}

# O unity-textos abre os arquivos de um jogo Unity e troca os textos deles.
addon_unity() {
  local dest=$BENCH/unity
  rm -rf "$dest"
  mkdir -p "$dest/py"
  /opt/venv/bin/python3 -m pip install -q --no-cache-dir --only-binary :all: --target "$dest/py" "UnityPy==$UNITYPY_VERSION"
  rm -rf "$dest/py/bin" "$dest/py/share" "$dest/py/UnityPy/lib"  # a lib é o FMOD, que só serve para os sons
  install -m 644 "$HERE/portes/unity/unity.py" "$HERE/portes/unity/codigo.py" "$HERE/portes/unity/frases-do-motor.bin" "$dest/"
  wrapper unity-textos "exec /opt/venv/bin/python3 -I $dest/unity.py \"\$@\""
  (cd "$dest" && /opt/venv/bin/python3 -I -c 'import sys; sys.path.insert(0, "'"$dest"'"); import unity, codigo; assert len(codigo.do_motor()) > 20000')
  du -sh "$dest"
}

# O letras completa a fonte de um jogo com as letras de outra língua. As Noto e
# a Droid (licenças OFL e Apache) dão os acentos e os alfabetos que ela não tem.
addon_letras() {
  local dest=$BENCH/letras t=/tmp/letras-teste e p
  rm -rf "$dest" "$t"
  mkdir -p "$dest/py" "$dest/fontes" "$t"
  build_deps fonts-noto-core fonts-droid-fallback
  for e in "" Arabic Devanagari Thai Hebrew Bengali Tamil Telugu Gujarati Gurmukhi Kannada Malayalam Oriya Sinhala Khmer Lao Myanmar Ethiopic Armenian Georgian; do
    for p in Regular Bold; do install -m 644 "/usr/share/fonts/truetype/noto/NotoSans$e-$p.ttf" "$dest/fontes/"; done
  done
  install -m 644 /usr/share/fonts/truetype/noto/NotoSerifTibetan-{Regular,Bold}.ttf /usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf "$dest/fontes/"
  for p in fonts-noto-core fonts-droid-fallback; do install -m 644 "/usr/share/doc/$p/copyright" "$dest/fontes/LICENCA-$p.txt"; done
  build_deps_done
  /opt/venv/bin/python3 -m pip install -q --no-cache-dir --only-binary :all: --target "$dest/py" "fonttools==$FONTTOOLS_VERSION" "brotli==$BROTLI_VERSION"
  rm -rf "$dest/py/bin" "$dest/py/share"
  install -m 644 "$HERE/portes/letras/letras.py" "$dest/"
  wrapper letras "exec /opt/venv/bin/python3 -I $dest/letras.py \"\$@\""
  # Uma fonte só com o alfabeto inglês ganha os acentos, e depois outro alfabeto.
  PYTHONPATH=$dest/py /opt/venv/bin/python3 -m fontTools.subset "$dest/fontes/NotoSans-Regular.ttf" --unicodes=20-7e --output-file="$t/a.ttf"
  printf '{"usa": "ação é", "antes": "action", "fontes": [["%s/a.ttf", "%s/b.ttf"]]}' "$t" "$t" >"$t/pt.json"
  printf '{"usa": "यह दरवाज़ा बंद है पहले चाबी ढूँढो", "antes": "action", "fontes": [["%s/a.ttf", "%s/c.ttf"]]}' "$t" "$t" >"$t/hi.json"
  letras "$t/pt.json" | tee "$t/pt.txt"
  grep '3 letras (ã ç é) montadas' "$t/pt.txt"
  letras "$t/hi.json" | grep NotoSansDevanagari
  [[ -s $t/b.ttf && -s $t/c.ttf ]]
  rm -rf "$t"
  du -sh "$dest" "$dest/fontes"
}

# O APK-modelo dos jogos de Windows, com o Wine e o Box64 dentro: é grande e
# muda pouco, por isso tem a peça dele. Sai do testar-jogos-windows do
# bancada-workbench-apk, só depois de passar nos testes no Android.
addon_windows() {
  local dest=$BENCH/windows
  com_aapt2
  rm -rf "$dest"
  mkdir -p "$dest"
  [[ -f $HERE/modelos/$MODELO_WINDOWS ]] || { echo "falta modelos/$MODELO_WINDOWS (release $MODELO_WINDOWS_TAG do bancada-workbench-apk)"; return 1; }
  sha_check "$MODELO_WINDOWS_SHA256" "$HERE/modelos/$MODELO_WINDOWS"
  install -m 644 "$HERE/modelos/$MODELO_WINDOWS" "$dest/"
  aapt2 dump badging "$dest/$MODELO_WINDOWS" | sed -n 's/^package: //p'
  ls -la "$dest"
}
