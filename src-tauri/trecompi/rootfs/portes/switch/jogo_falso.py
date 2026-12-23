"""Um jogo de Switch inventado (sem nada cifrado), para o teste da etapa.

jogo_falso.py PASTA: PASTA/exefs e PASTA/romfs, e PASTA.pfs0 com um arquivo.
"""
import os
import struct
import sys

d = sys.argv[1]
os.makedirs(d + "/exefs")
os.makedirs(d + "/romfs/sub")
npdm = bytearray(0x100)
npdm[0:4] = b"META"
struct.pack_into("<I", npdm, 0x70, 0x80)
npdm[0x80:0x84] = b"ACI0"
struct.pack_into("<Q", npdm, 0x90, 0x0400000000010000)
texto = b"oi\n" * 5000
arquivos = {"exefs/main.npdm": bytes(npdm), "exefs/main": bytes(range(256)) * 300, "romfs/a.txt": texto,
            "romfs/sub/b.bin": bytes(range(255, -1, -1)) * 200}
for nome, corpo in arquivos.items():
    with open(f"{d}/{nome}", "wb") as f:
        f.write(corpo)
nomes = b"a.txt\0".ljust(0x20, b"\0")
with open(d + ".pfs0", "wb") as f:
    f.write(b"PFS0" + struct.pack("<III", 1, len(nomes), 0) + struct.pack("<QQII", 0, len(texto), 0, 0) + nomes + texto)
