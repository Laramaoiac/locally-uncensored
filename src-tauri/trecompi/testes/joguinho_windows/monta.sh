#!/bin/sh
# monta.sh DESTINO: compila o joguinho dos testes, com as pastas de um jogo em Unreal.
# VISUAL=vc_redist.x64.exe vai junto, como num jogo de verdade.
set -eu
AQUI=$(cd "$(dirname "$0")" && pwd); D=$1
CC=${CC_WIN:-x86_64-w64-mingw32-gcc}; WR=${WINDRES_WIN:-x86_64-w64-mingw32-windres}
rm -rf "$D"; mkdir -p "$D/Joguinho/Binaries/Win64" "$D/Joguinho/Content/Paks" "$D/Engine/Binaries/ThirdParty"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
python3 -I - "$T" <<'PY'
import struct, sys, zlib
t = sys.argv[1]
def png(n):
    linhas = b""
    for y in range(n):
        linhas += b"\0"
        for x in range(n):
            d = ((x - n / 2 + .5) ** 2 + (y - n / 2 + .5) ** 2) ** .5 / (n / 2)
            linhas += bytes((255, 200, 30, 255) if d < .62 else (18, 24, 60, 255) if d < .98 else (0, 0, 0, 0))
    def parte(nome, dados): return struct.pack(">I", len(dados)) + nome + dados + struct.pack(">I", zlib.crc32(nome + dados))
    return b"\x89PNG\r\n\x1a\n" + parte(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0)) + parte(b"IDAT", zlib.compress(linhas)) + parte(b"IEND", b"")
imagens = [(256, png(256)), (48, png(48))]
onde = 6 + 16 * len(imagens); topo = struct.pack("<HHH", 0, 1, len(imagens)); corpo = b""
for n, b in imagens:
    topo += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(b), onde + len(corpo)); corpo += b
open(t + "/icone.ico", "wb").write(topo + corpo)
open(t + "/onde.bin", "wb").write("Joguinho\\Binaries\\Win64\\Joguinho-Win64-Shipping.exe\0".encode("utf-16-le"))
open(t + "/nome.bin", "wb").write("Joguinho\0".encode("utf-16-le"))
versao = '''1 VERSIONINFO FILEVERSION 1,0,2,0 PRODUCTVERSION 1,0,2,0 { BLOCK "StringFileInfo" { BLOCK "040904b0" {
VALUE "ProductName", "Joguinho" VALUE "FileDescription", "%s" VALUE "ProductVersion", "1.0.2" } } BLOCK "VarFileInfo" { VALUE "Translation", 0x409, 1200 } }'''
open(t + "/abridor.rc", "w").write('1 ICON "%s/icone.ico"\n201 10 "%s/onde.bin"\n202 10 "%s/nome.bin"\n' % (t, t, t) + versao % "BootstrapPackagedGame")
open(t + "/jogo.rc", "w").write('1 ICON "%s/icone.ico"\n' % t + versao % "Joguinho")
PY
"$WR" "$T/abridor.rc" "$T/abridor.o"; "$WR" "$T/jogo.rc" "$T/jogo.o"
"$CC" -O2 -Wall -municode -mwindows -static -s -o "$D/Joguinho.exe" "$AQUI/abridor.c" "$T/abridor.o"
"$CC" -O2 -Wall -municode -mwindows -static -s -o "$D/Joguinho/Binaries/Win64/Joguinho-Win64-Shipping.exe" "$AQUI/jogo.c" "$T/jogo.o" \
  -ld3d11 -ldxgi -ld3dcompiler_47 -lgdi32 -lshell32 -luuid -lversion
# Dados que não encolhem, para a cópia da primeira vez ter o que mostrar.
python3 -I -c 'import random,sys; random.seed(7); open(sys.argv[1],"wb").write(random.randbytes(int(sys.argv[2])<<20))' \
  "$D/Joguinho/Content/Paks/Joguinho-Windows.ucas" "${MEGAS:-8}"
[ -z "${VISUAL:-}" ] || { mkdir -p "$D/Engine/Extras/Redist/en-us"; cp "$VISUAL" "$D/Engine/Extras/Redist/en-us/vc_redist.x64.exe"; }
echo "Joguinho em $D"
