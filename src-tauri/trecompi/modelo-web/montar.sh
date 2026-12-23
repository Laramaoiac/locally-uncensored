#!/usr/bin/env bash
# Monta ../rootfs/modelo-web.apk, o APK-modelo dos jogos e apps web (sem
# assinatura: o motor assina depois de pôr o jogo). Rode de novo quando mudar
# algo aqui e commite o resultado. Precisa do SDK do Android e de um JDK.
set -euo pipefail
cd "$(dirname "$0")"
sdk=${ANDROID_HOME:-/opt/android-sdk}
bt=$(ls -d "$sdk"/build-tools/* | sort -V | tail -n 1)
jar=$(ls -d "$sdk"/platforms/android-*/android.jar | sort -V | tail -n 1)
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
mkdir -p "$t/res" "$t/classes" "$t/dex"
# O ícone padrão: um "play" num quadrado arredondado.
python3 - "$t/res" <<'PY'
import os, struct, sys, zlib
for nome, n in (("mdpi", 48), ("hdpi", 72), ("xhdpi", 96), ("xxhdpi", 144), ("xxxhdpi", 192)):
    linhas = b""
    for y in range(n):
        linhas += b"\0"
        for x in range(n):
            s = 0
            for i in range(9):  # 3x3 amostras por ponto
                u, v = (x + (i % 3 + .5) / 3) / n, (y + (i // 3 + .5) / 3) / n
                dx, dy = max(abs(u - .5) - .28, 0), max(abs(v - .5) - .28, 0)
                fundo = (dx * dx + dy * dy) ** .5 < .18
                play = .38 < u < .70 and abs(v - .5) < (.70 - u) * .62
                s += (1 if fundo else 0) + (16 if fundo and play else 0)
            a, p = (s & 15) * 255 // 9, (s >> 4)
            c = [(0x8B * (9 - p) + 0xF2 * p) // 9, (0x1E * (9 - p) + 0xF2 * p) // 9, (0x24 * (9 - p) + 0xF2 * p) // 9]
            linhas += bytes((*c, a))
    def bloco(tipo, d):
        return struct.pack(">I", len(d)) + tipo + d + struct.pack(">I", zlib.crc32(tipo + d))
    os.makedirs(f"{sys.argv[1]}/mipmap-{nome}", exist_ok=True)
    with open(f"{sys.argv[1]}/mipmap-{nome}/icone.png", "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + bloco(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
                + bloco(b"IDAT", zlib.compress(linhas, 9)) + bloco(b"IEND", b""))
PY
javac --release 8 -Xlint:-options -nowarn -cp "$jar" -d "$t/classes" src/org/trecompi/web/*.java
java -cp "$bt/lib/d8.jar" com.android.tools.r8.D8 --release --min-api 24 --lib "$jar" --output "$t/dex" $(find "$t/classes" -name '*.class')
"$bt/aapt2" compile --dir "$t/res" -o "$t/res.zip"
"$bt/aapt2" link -I "$jar" --manifest AndroidManifest.xml -o "$t/base.apk" "$t/res.zip"
python3 - ../rootfs "$t/base.apk" "$t/dex/classes.dex" ../rootfs/modelo-web.apk <<'PY'
import sys, zipfile
sys.path.insert(0, sys.argv[1])
import apk
w = apk.EscritorApk(sys.argv[4])
with zipfile.ZipFile(sys.argv[2]) as z:
    for i in sorted(z.infolist(), key=lambda i: i.filename):
        w.copiar(z, i)
w.por("classes.dex", sys.argv[3])
w.fechar()
apk.conferir(sys.argv[4])
PY
ls -la ../rootfs/modelo-web.apk
