"""O WapMap de Linux abre um nível de verdade, salva com outro nome e o que saiu é igual: python3 -I wapmap.py NIVEL.wwd...

Precisa do Xvfb e do xdotool; WAPMAP troca o programa testado. Os níveis de teste vêm com o libwap32 (tests/wwd_files).
"""

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib

PROGRAMA = os.environ.get("WAPMAP", "/opt/bench/wapmap/wapmap")
CAB = 1524
ESPERA = float(os.environ.get("WAPMAP_ESPERA", "5"))  # mais sob emulação


def ler(caminho):
    """(nome, partida, planos com nome, medidas e tijolos) de um .WWD."""
    with open(caminho, "rb") as f:
        d = f.read()
    if struct.unpack_from("<I", d, 8)[0] & 2:
        d = d[:CAB] + zlib.decompress(d[CAB:])
    n, ondes = struct.unpack_from("<2I", d, 0x2DC)
    planos = []
    for i in range(n):
        p = ondes + i * 160
        larg, alt = struct.unpack_from("<2I", d, p + 0x60)
        objetos, ini = struct.unpack_from("<2I", d, p + 0x80)
        planos.append((d[p + 16:p + 80].split(b"\0")[0], larg, alt, objetos, d[ini:ini + 4 * larg * alt]))
    return d[0x10:0x50].split(b"\0")[0], struct.unpack_from("<2I", d, 0x2D0), planos


def tecla(amb, *a):
    subprocess.run(["xdotool", *a], env=amb, check=True)


def confere(nivel, t, amb):
    casa = os.path.join(t, "casa")
    shutil.rmtree(casa, ignore_errors=True)
    os.makedirs(casa)
    copia, saida = os.path.join(t, "nivel.wwd"), os.path.join(casa, "saiu.wwd")
    shutil.copy(nivel, copia)
    p = subprocess.Popen([PROGRAMA, copia], env=dict(amb, HOME=casa, WAPMAP_DADOS=os.path.join(casa, "dados")),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(ESPERA)
        tecla(amb, "key", "ctrl+shift+s")
        time.sleep(2)
        tecla(amb, "type", "--delay", "120", "saiu")
        tecla(amb, "key", "Return")
        tamanho = -1
        for _ in range(int(ESPERA * 4)):  # até o arquivo parar de crescer
            time.sleep(.5 + ESPERA / 20)
            antes, tamanho = tamanho, os.path.getsize(saida) if os.path.isfile(saida) else -1
            if tamanho > 0 and tamanho == antes:
                break
        assert p.poll() is None, "o WapMap fechou sozinho"
        assert os.path.isfile(saida), "não salvou"
        a, b = ler(nivel), ler(saida)
        assert a[2] and sum(map(len, a[2][0][4:])) > 0, "o nível de teste não tem tijolos"
        assert a == b, "o nível salvo não é igual ao aberto"
    finally:
        p.kill()
        p.wait()
    return len(a[2]), sum(x[1] * x[2] for x in a[2]), sum(x[3] for x in a[2])


def main():
    t = tempfile.mkdtemp(prefix="wapmap-")
    amb = dict(os.environ, DISPLAY=f":{90 + os.getpid() % 100}", SDL_AUDIODRIVER="dummy")
    x = subprocess.Popen(["Xvfb", amb["DISPLAY"], "-screen", "0", "1280x800x24"], stderr=subprocess.DEVNULL)
    erros = 0
    try:
        time.sleep(1)
        for nivel in sys.argv[1:]:
            try:
                print("ok   %s: %d planos, %d tijolos, %d objetos" % (os.path.basename(nivel), *confere(nivel, t, amb)))
            except AssertionError as e:
                erros += 1
                print(f"ERRO {os.path.basename(nivel)}: {e}")
    finally:
        x.kill()
        x.wait()
        shutil.rmtree(t, ignore_errors=True)
    return 1 if erros or not sys.argv[1:] else 0


if __name__ == "__main__":
    sys.exit(main())
