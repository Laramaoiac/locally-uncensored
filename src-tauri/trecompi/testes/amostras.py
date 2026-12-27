"""Cria um arquivo pequeno e verdadeiro de cada tipo que o motor converte.

uso: python3 -I amostras.py PASTA      (só usa o que está aqui; aapt2, javac, ffmpeg, repak, mkfs.ext4 ou mksquashfs, se houver)
"""

import base64
import glob
import hashlib
import io
import json
import lzma
import marshal
import os
import plistlib
import py_compile
import shutil
import struct
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
import zlib

AQUI = os.path.dirname(os.path.realpath(__file__))
ROOTFS = os.path.join(os.path.dirname(AQUI), "rootfs")
sys.path.insert(0, ROOTFS)
import formatos  # noqa: E402

import escritorio  # noqa: E402
import velharias  # noqa: E402

MODELO = os.path.join(ROOTFS, "modelo-web.apk")
# Uma fala de verdade, em domínio público: 11 s do discurso de posse do Kennedy, de 1961.
DISCURSO = ("https://huggingface.co/datasets/Xenova/transformers.js-docs/resolve/542437c29cc5273cfd29e25c77696f2b349badd7/jfk.wav",
            "aa81c2552465568567e670f3823117e633900d16bd6202346a72f3c8464c74c8")

OLA_C = r"""
#include <stdio.h>
int main(void) {
  char nome[40]; int a, b;
  printf("Nome: "); fflush(stdout);
  if (scanf("%39s", nome) != 1) return 1;
  printf("Dois numeros: "); fflush(stdout);
  if (scanf("%d %d", &a, &b) != 2) return 2;
  printf("Oi, %s! %d + %d = %d\n", nome, a, b, a + b);
  return 0;
}
"""

# Como se faz em aula no Windows: conio.h, gotoxy, cores, Sleep e system("cls").
CONIO_C = r"""
#include <stdio.h>
#include <stdlib.h>
#include <conio.h>
#include <windows.h>
void gotoxy(int x, int y) { COORD c; c.X = x; c.Y = y; SetConsoleCursorPosition(GetStdHandle(STD_OUTPUT_HANDLE), c); }
void cor(int c) { SetConsoleTextAttribute(GetStdHandle(STD_OUTPUT_HANDLE), c); }
int main() {
  int x = 10, tecla = 0;
  system("cls");
  cor(FOREGROUND_GREEN | FOREGROUND_INTENSITY);
  gotoxy(5, 2); printf("Use A e D, Q sai");
  while (tecla != 'q') {
    gotoxy(x, 5); printf("@");
    if (!_kbhit()) { Sleep(10); }
    tecla = _getch();
    gotoxy(x, 5); printf(" ");
    if (tecla == 'a') x--;
    if (tecla == 'd') x++;
  }
  cor(7);
  gotoxy(0, 8); printf("fim em x=%d\n", x);
  return 0;
}
"""

ANTIGO_C = """
#include <stdio.h>
soma(a, b) int a, b; { return a + b; }
main() { printf("%d\\n", soma(2, 3)); dobro(4); return 0; }
dobro(x) { printf("%d\\n", x * 2); }
"""

# Turbo C++ dos anos 90: iostream.h, void main e as funções de tela do Borland.
TURBO_CPP = """
#include <iostream.h>
#include <conio.h>
#include <dos.h>
class Conta { public: int t; Conta() { t = 0; } void mais(int n) { t += n; } };
void main() {
  clrscr(); textcolor(14); gotoxy(3, 2);
  Conta c;
  for (int i = 1; i <= 3; i++) { c.mais(i); delay(5); }
  cout << "total " << c.t << endl;
  getch();
}
"""

CPP = {
    "jogo/CMakeLists.txt": "cmake_minimum_required(VERSION 3.10)\nproject(jogo CXX)\nadd_executable(jogo src/main.cpp src/placar.cpp)\n",
    "jogo/include/jogo/placar.hpp": """#pragma once
#include <map>
#include <string>
class Placar {
 public:
  void soma(const std::string &nome, int pontos);
  int de(const std::string &nome) const;
  std::string melhor() const;
 private:
  std::map<std::string, int> pontos_;
};
""",
    "jogo/src/placar.cpp": """#include <stdexcept>
#include "jogo/placar.hpp"
void Placar::soma(const std::string &nome, int pontos) { pontos_[nome] += pontos; }
int Placar::de(const std::string &nome) const {
  auto i = pontos_.find(nome);
  if (i == pontos_.end()) throw std::runtime_error("sem " + nome);
  return i->second;
}
std::string Placar::melhor() const {
  std::string m; int p = -1;
  for (auto &[n, v] : pontos_) if (v > p) { m = n; p = v; }
  return m;
}
""",
    "jogo/src/main.cpp": """#include <iostream>
#include "jogo/placar.hpp"
int main() {
  Placar p; p.soma("ana", 3); p.soma("bia", 5); p.soma("ana", 4);
  std::cout << "melhor: " << p.melhor() << " com " << p.de(p.melhor()) << std::endl;
}
""",
    "jogo/tests/teste.cpp": "#include <gtest/gtest.h>\nint main() { return 0; }\n",
    "jogo/examples/exemplo.cpp": '#include <cstdio>\nint main() { puts("exemplo"); }\n',
}

JANELA_C = """
#include <windows.h>
int WINAPI WinMain(HINSTANCE h, HINSTANCE a, LPSTR c, int n) { MessageBoxA(0, "oi", "janela", 0); return 0; }
"""
SDL_C = "#include <SDL2/SDL.h>\nint main(int c, char **v) { SDL_Init(SDL_INIT_VIDEO); return 0; }\n"

JAVA = {
    "loja/src/main/java/com/exemplo/loja/App.java": """package com.exemplo.loja;
import java.io.*;
public class App {
  public static void main(String[] a) throws IOException {
    try (BufferedReader r = new BufferedReader(new InputStreamReader(App.class.getResourceAsStream("/precos.txt"), "UTF-8"))) {
      System.out.println("total " + new Caixa().soma(r));
    }
  }
}
""",
    "loja/src/main/java/com/exemplo/loja/Caixa.java": """package com.exemplo.loja;
import java.io.*;
class Caixa {
  int soma(BufferedReader r) throws IOException { int t = 0; for (String s; (s = r.readLine()) != null;) t += Integer.parseInt(s.trim()); return t; }
}
""",
    "loja/src/main/resources/precos.txt": "10\n20\n12\n",
    "loja/pom.xml": "<project/>\n",
}

PY = {"agenda/main.py": 'import contatos\n\nif __name__ == "__main__":\n    print("contatos:", len(contatos.TODOS))\n', "agenda/contatos.py": 'TODOS = ["ana", "bia"]\n'}

SITE = {
    "index.html": '<!doctype html><meta charset="utf-8"><title>Clique</title><link rel="stylesheet" href="css/a.css"><img src="img/bola.png" id="b">'
                  '<p id="p">0</p><script src="js/jogo.js"></script>',
    "css/a.css": "body{background:#222;color:#eee}",
    "js/jogo.js": 'let n = 0; document.getElementById("b").onclick = () => { document.getElementById("p").textContent = ++n; };'
                  'fetch("dados.json").then(r => r.json()).then(d => { document.title = d.titulo; });',
    "dados.json": '{"titulo": "Clique na bola"}',
    ".env": "SENHA=naodeveir",
}


def bola():
    p = b"".join(bytes((255, 80, 80, 255)) if (x - 16) ** 2 + (y - 16) ** 2 < 200 else bytes(4) for y in range(32) for x in range(32))
    return formatos.png(32, 32, p)


def pasta_de_recursos(recursos, base):
    """A seção .rsrc de {tipo: {número: bytes}}, que vai ficar no endereço BASE."""
    achatado = [(t, i, b) for t, itens in sorted(recursos.items()) for i, b in sorted(itens.items())]

    def nivel(itens):
        return struct.pack("<12xHH", 0, len(itens)) + b"".join(struct.pack("<II", *x) for x in itens)
    onde_num = 16 + 8 * len(recursos)
    onde_lingua = onde_num + sum(16 + 8 * len(v) for v in recursos.values())
    onde_ficha = onde_lingua + 24 * len(achatado)
    onde_dados = onde_ficha + 16 * len(achatado)
    raiz, nums, linguas, fichas, dados, n = [], b"", b"", b"", b"", 0
    for t, itens in sorted(recursos.items()):
        raiz.append((t, 1 << 31 | onde_num + len(nums)))
        nums += nivel([(i, 1 << 31 | onde_lingua + 24 * (n + k)) for k, i in enumerate(sorted(itens))])
        for i in sorted(itens):
            linguas += nivel([(1033, onde_ficha + 16 * n)])
            fichas += struct.pack("<4I", base + onde_dados + len(dados), len(itens[i]), 0, 0)
            dados += itens[i].ljust(-len(itens[i]) // 4 * -4, b"\0")
            n += 1
    return nivel(raiz) + nums + linguas + fichas + dados


def pe64(dlls, codigo=b"\xc3" * 64, recursos=None, janela=False, maquina=0x8664):
    """Um .exe de 64 bits com o cabeçalho, o CODIGO, a tabela de importação e os RECURSOS. Não roda: serve para ser lido."""
    base, d = 0x100000, bytearray(20 * (len(dlls) + 1))
    for i, (dll, funcs) in enumerate(dlls.items()):
        nomes = []
        for f in funcs:
            nomes.append(base + len(d))
            d += b"\0\0" + f.encode() + b"\0"
        lista = base + len(d)
        d += struct.pack(f"<{len(nomes) + 1}Q", *nomes, 0)
        struct.pack_into("<5I", d, 20 * i, lista, 0, 0, base + len(d), lista)
        d += dll.encode() + b"\0"
    pdata = base + len(d)
    d += struct.pack("<3I", 0x1000, 0x1000 + len(codigo), 0)
    pastas = [0] * 32
    pastas[2:4], pastas[6:8] = (base, 20 * len(dlls) + 20), (pdata, 12)
    rsrc = pasta_de_recursos(recursos, 0x200000) if recursos else b""
    pastas[4:6] = (0x200000, len(rsrc)) if rsrc else (0, 0)
    secoes = [(b".text", 0x1000, codigo, 0x400, 0x60000020), (b".rdata", base, d, 0x400 + len(codigo), 0x40000040)]
    if rsrc:
        secoes.append((b".rsrc", 0x200000, rsrc, 0x400 + len(codigo) + len(d), 0x40000040))
    cab = b"MZ" + b"\0" * 58 + struct.pack("<I", 64) + b"PE\0\0" + struct.pack("<HHIIIHH", maquina, len(secoes), 0, 0, 0, 240, 0x22)
    cab += struct.pack("<H", 0x20B) + b"\0" * 14 + struct.pack("<I", 0x1000) + b"\0" * 4 + struct.pack("<Q", 0x140000000)
    cab += b"\0" * 36 + struct.pack("<H", 2 if janela else 3) + b"\0" * 38 + struct.pack("<I32I", 16, *pastas)
    for nome, va, dados, onde, tipo in secoes:
        cab += struct.pack("<8s4I12xI", nome, len(dados), va, len(dados), onde, tipo)
    return cab.ljust(0x400, b"\0") + codigo + bytes(d) + rsrc


def _larga(t):
    return t.encode("utf-16-le") + b"\0\0"


def versao(**campos):
    """O recurso com o que aparece em Propriedades, no Windows."""
    r = b""
    for k, t in campos.items():
        r += _larga(k)
        r = r.ljust(-len(r) // 4 * -4, b"\0") + _larga(t)
    return {1: r}


def cab(arquivos):
    """Um .cab sem compressão."""
    fichas, dados = b"", b"".join(arquivos.values())
    for nome, b in arquivos.items():
        fichas += struct.pack("<IIHHHH", len(b), sum(map(len, list(arquivos.values())[:list(arquivos).index(nome)])), 0, 0x5A21, 0, 0x20) + nome.encode() + b"\0"
    blocos = [dados[i:i + 32768] for i in range(0, len(dados), 32768)]
    corpo = b"".join(struct.pack("<IHH", 0, len(b), len(b)) + b for b in blocos)
    inicio = 44 + len(fichas)
    return struct.pack("<4s5I2B5HIHH", b"MSCF", 0, inicio + len(corpo), 0, 44, 0, 3, 1, 1, len(arquivos), 0, 0, 0, inicio, len(blocos), 0) + fichas + corpo


def _visual(v):
    return {n: pe64({"KERNEL32.dll": ["ExitProcess"]}, recursos={16: versao(ProductVersion=v)}) for n in ("msvcp140.dll_amd64", "vcruntime140_1.dll_amd64")}


# Como o vc_redist da Microsoft: um programa com dois .cab no fim, o da tela e o dos pacotes, que têm outros .cab dentro.
VC_REDIST = pe64({"USER32.dll": ["MessageBoxW"]}, janela=True) + cab({"0": b"tela", "u1": b"licenca"}) + cab({
    "a0": b"\xd0\xcf\x11\xe0 um .msi", "a1": cab(_visual("14.50.35719.0")), "a2": cab(_visual("14.38.33135.0")),
    "a3": cab({"msvcp140.dll_x86": pe64({}, maquina=0x14C), "mfc140.dll_amd64": pe64({})})})
UNITY_PC = {"MeuJogo.exe": pe64({"KERNEL32.dll": ["ExitProcess"], "UnityPlayer.dll": ["UnityMain"]}, janela=True), "UnityPlayer.dll": b"MZ" + b"\0" * 62,
            "UnityCrashHandler64.exe": pe64({"USER32.dll": ["MessageBoxW"]}, janela=True), "MeuJogo_Data/app.info": "Empresa\nMeu Jogo", "MeuJogo_Data/level0": b"\0" * 99}
UNREAL_ABRIDOR = pe64({"KERNEL32.dll": ["CreateProcessW"]}, janela=True, recursos={
    10: {201: _larga("Queda\\Binaries\\Win64\\Queda-Win64-Shipping.exe"), 202: _larga("Queda")}, 16: versao(ProductName="BootstrapPackagedGame")})
UNREAL_PC = {"Queda.exe": UNREAL_ABRIDOR, "Queda/Content/Paks/Queda-Windows.utoc": b"\0" * 64 + b"ShaderArchive-Global-PCD3D_SM6\0", "Queda/Content/Paks/Queda-Windows.ucas": b"x" * 999,
             "Queda/Binaries/Win64/Queda-Win64-Shipping.exe": pe64({"d3d11.dll": ["D3D11CreateDevice"], "d3d12.dll": ["#101"]}, janela=True,
                                                                  recursos={16: versao(ProductName="A Queda", ProductVersion="1.2.3")}),
             "Engine/Extras/Redist/en-us/UEPrereqSetup_x64.exe": pe64({"USER32.dll": ["MessageBoxW"]}, janela=True)}


def gpak(arquivos):
    itens = [(n.encode(), d.encode() if isinstance(d, str) else d) for n, d in arquivos.items()]
    return struct.pack("<I", len(itens)) + b"".join(struct.pack("<H", len(n)) + n + struct.pack("<I", len(d)) for n, d in itens) + b"".join(d for _, d in itens)


def swf(largura=320, altura=240, cor=b"\x20\x40\xa0"):
    """Um SWF 6 de um quadro: só o fundo."""
    def bits(n, *vs):
        t = f"{n:05b}" + "".join(f"{v & (1 << n) - 1:0{n}b}" for v in vs)
        t += "0" * (-len(t) % 8)
        return int(t, 2).to_bytes(len(t) // 8, "big")
    corpo = bits(15, 0, largura * 20, 0, altura * 20) + struct.pack("<HH", 24 << 8, 1)
    corpo += struct.pack("<H", 9 << 6 | 3) + cor + struct.pack("<H", 1 << 6) + b"\0\0"
    return b"CWS\x06" + struct.pack("<I", 8 + len(corpo)) + zlib.compress(corpo)


def pck(arquivos, versao=(4, 3, 0)):
    """Pacote Godot 4 (formato 2)."""
    import hashlib
    cab = b"GDPC" + struct.pack("<5I", 2, *versao, 0)
    ind, dados = b"", b""
    for n, d in arquivos.items():
        p = ("res://" + n).encode()
        p += b"\0" * (-len(p) % 4)
        ind += struct.pack("<I", len(p)) + p + struct.pack("<QQ", len(dados), len(d)) + hashlib.md5(d).digest() + struct.pack("<I", 0)
        dados += d + b"\0" * (-len(d) % 16)
    base = len(cab) + 8 + 64 + 4 + len(ind)
    base += -base % 16
    r = cab + struct.pack("<Q", base) + b"\0" * 64 + struct.pack("<I", len(arquivos)) + ind
    return r + b"\0" * (base - len(r)) + dados


def rpa(arquivos, chave=0x42):
    import pickle
    corpo, indice = io.BytesIO(b"\0" * 34), {}
    corpo.seek(34)
    for n, d in arquivos.items():
        indice[n] = [(corpo.tell() ^ chave, len(d) ^ chave, b"")]
        corpo.write(d)
    off = corpo.tell()
    corpo.write(zlib.compress(pickle.dumps(indice, protocol=2)))
    b = bytearray(corpo.getvalue())
    b[:34] = f"RPA-3.0 {off:016x} {chave:08x}\n".encode()
    return bytes(b)


def asar(arquivos):
    arvore, dados = {"files": {}}, b""
    for n, d in arquivos.items():
        no = arvore
        *pastas, nome = n.split("/")
        for p in pastas:
            no = no["files"].setdefault(p, {"files": {}})
        no["files"][nome] = {"size": len(d), "offset": str(len(dados))}
        dados += d
    j = json.dumps(arvore).encode()
    pad = j + b"\0" * (-len(j) % 4)
    return struct.pack("<4I", 4, len(pad) + 8, len(pad) + 4, len(j)) + pad + dados


def elf(maquina=183, bits64=True, tipo=3):
    """O cabeçalho de uma biblioteca, para o que só olha a arquitetura."""
    return b"\x7fELF" + bytes((2 if bits64 else 1, 1, 1)) + b"\0" * 9 + struct.pack("<HHI", tipo, maquina, 1) + b"\0" * 44


def papel_de_parede(arquivos):
    """Um .pkg do Wallpaper Engine: a lista (nome, posição, tamanho) e os arquivos em seguida."""
    def texto(t):
        return struct.pack("<I", len(t)) + t.encode()
    lista, corpo = texto("PKGV0001") + struct.pack("<I", len(arquivos)), b""
    for n, d in arquivos.items():
        lista += texto(n) + struct.pack("<II", len(corpo), len(d))
        corpo += d
    return lista + corpo


def pfs0(arquivos):
    """O recipiente de um .nsp de Switch, com arquivos que não são jogo nenhum."""
    nomes, lista, corpo = b"", b"", b""
    for n, d in arquivos.items():
        lista += struct.pack("<QQII", len(corpo), len(d), len(nomes), 0)
        nomes += n.encode() + b"\0"
        corpo += d
    nomes += b"\0" * (-len(nomes) % 32)
    return b"PFS0" + struct.pack("<III", len(arquivos), len(nomes), 0) + lista + nomes + corpo


def pyinstaller(script, modulos):
    """Um programa do PyInstaller: o script principal e um PYZ com os MODULOS {nome: código}."""
    def codigo(nome, fonte):
        return marshal.dumps(compile(fonte, nome + ".py", "exec"))
    ver = sys.version_info[:2]
    magia = formatos.cab_pyc(ver)
    corpo, indice = b"", []
    for n, fonte in modulos.items():
        d = zlib.compress(codigo(n, fonte))
        indice.append((n, (0, 17 + len(corpo), len(d))))
        corpo += d
    pyz = b"PYZ\0" + magia[:4] + struct.pack(">i", 17 + len(corpo)) + b"\0" * 5 + corpo + marshal.dumps(indice)
    lista, dados = b"", b""
    for nome, d, tipo in (("pyiboot01_bootstrap", codigo("pyiboot01_bootstrap", "pass"), b"s"), ("placar", codigo("placar", script), b"s"), ("PYZ-00.pyz", pyz, b"z")):
        n = nome.encode() + b"\0"
        n += b"\0" * (-(18 + len(n)) % 16)
        z = zlib.compress(d)
        lista += struct.pack(">iIIIBc", 18 + len(n), len(dados), len(z), len(d), 1, tipo) + n
        dados += z
    biblioteca = f"libpython{ver[0]}.{ver[1]}.so.1.0".encode().ljust(64, b"\0")
    return elf(62, tipo=2) + b"\0" * 4096 + dados + lista + struct.pack(">8s4i64s", b"MEI\x0c\x0b\x0a\x0b\x0e", len(dados) + len(lista) + 88, len(dados), len(lista),
                                                                         ver[0] * 100 + ver[1], biblioteca)


def xxtea(dados, chave):
    """Cifra como o Cocos2d-x: XXTEA com o tamanho no fim."""
    v = list(struct.unpack(f"<{-(-len(dados) // 4)}I", dados + b"\0" * (-len(dados) % 4))) + [len(dados)]
    k, n, soma, z = struct.unpack("<4I", chave.ljust(16, b"\0")), len(v), 0, v[-1]
    for _ in range(6 + 52 // n):
        soma = soma + 0x9E3779B9 & 0xFFFFFFFF
        for p in range(n):
            y = v[(p + 1) % n]
            z = v[p] = v[p] + (((z >> 5 ^ y << 2) + (y >> 3 ^ z << 4)) ^ ((soma ^ y) + (k[p & 3 ^ soma >> 2 & 3] ^ z))) & 0xFFFFFFFF
    return struct.pack(f"<{n}I", *v)


def xalz(dll):
    """Uma DLL dentro do assemblies.blob do Xamarin: um bloco LZ4 só de literais."""
    n, resto = min(len(dll), 15), len(dll) - 15
    return b"XALZ" + struct.pack("<II", 0, len(dll)) + bytes([n << 4]) + (b"\xff" * (resto // 255) + bytes([resto % 255]) if resto >= 0 else b"") + dll


def discurso():
    """O WAV da fala, ou None sem internet."""
    try:
        with urllib.request.urlopen(DISCURSO[0], timeout=60) as r:
            b = r.read()
    except OSError:
        return None
    return b if hashlib.sha256(b).hexdigest() == DISCURSO[1] else None


def criar(pasta):
    os.makedirs(pasta, exist_ok=True)

    def j(n):
        return os.path.join(pasta, n)

    def grava(n, d):
        os.makedirs(os.path.dirname(j(n)), exist_ok=True)
        with open(j(n), "wb") as f:
            f.write(d.encode() if isinstance(d, str) else d)

    def zipa(n, itens, modo="w"):
        with zipfile.ZipFile(j(n), modo, zipfile.ZIP_DEFLATED) as z:
            for k, v in itens.items():
                z.writestr(k, v)

    def solta(n, itens):
        for k, v in itens.items():
            grava(f"{n}/{k}", v)

    grava("ola.c", OLA_C)
    grava("conio.c", CONIO_C)
    grava("antigo.c", ANTIGO_C)
    grava("turbo.cpp", TURBO_CPP)
    grava("janela.c", JANELA_C)
    grava("com-sdl.c", SDL_C)
    zipa("placar.zip", CPP)
    zipa("loja.zip", JAVA)
    grava("Ola.java", 'public class Ola { public static void main(String[] a) { System.out.println("ola java"); } }')
    zipa("agenda.zip", PY)
    grava("conta.py", "print(6 * 7)\n")
    site = {**SITE, "img/bola.png": bola()}
    zipa("site.zip", site)
    zipa("site-react.zip", {"app/package.json": json.dumps({"name": "app", "version": "1.0.0", "scripts": {
        "build": "node -e \"const f=require('fs');f.mkdirSync('dist');f.writeFileSync('dist/index.html','<!doctype html><title>pronto</title><h1>oi</h1>')\""}}),
        "app/index.html": '<!doctype html><script type="module" src="/src/main.tsx"></script>', "app/src/main.tsx": "export {}"})
    zipa("site-com-dist.zip", {"jogo/index.html": '<!doctype html><title>Dev</title><script type="module" src="src/principal.ts"></script><link rel="stylesheet" href="src/estilo.css">',
                               "jogo/dist/index.html": '<!doctype html><title>Pronto</title><script src="app.js"></script>', "jogo/dist/app.js": "document.title = 'ok';"})
    grava("app.asar", asar({"package.json": b'{"name":"mini","main":"main.js"}', "main.js": b"require('electron')", **{k: v.encode() if isinstance(v, str) else v for k, v in site.items()}}))
    zipa("jogo.love", {"main.lua": 'function love.draw() love.graphics.print("oi", 10, 10) end',
                       "conf.lua": 'function love.conf(t)\n  t.identity = "bola"\n  t.version = "11.5"\n  t.window.title = "Bola"\n  t.window.width = 480\n  t.window.height = 800\nend'})
    grava("jogo.pck", pck({"project.binary": b"ECFG" + struct.pack("<I", 0), "main.tscn": b"[gd_scene format=3]\n"}))
    grava("dados.rpa", rpa({"script.rpy": b"label start:\n    return\n", "images/bg.png": bola()}))
    renpy = {"meujogo.py": "# Ren'Py\n", "renpy/__init__.py": "", "renpy/vc_version.py": 'version = "8.3.4.24120703"\n', "game/script.rpy": 'label start:\n    "Oi."\n    return\n',
             "game/options.rpy": 'define config.name = _("Meu Jogo")\ndefine config.version = "1.2"\n', "lib/py3-linux-x86_64/meujogo": b"\x7fELF"}
    zipa("renpy-pc.zip", {"MeuJogo-1.2-pc/" + k: v for k, v in renpy.items()})
    mv = {"www/index.html": '<!doctype html><title>Vila</title><script src="js/rpg_core.js"></script>', "www/js/rpg_core.js": "Utils.RPGMAKER_VERSION = '1.6.2';",
          "www/js/rpg_managers.js": "//", "www/js/main.js": "//", "www/js/plugins.js": "var $plugins = [];", "www/data/System.json": '{"gameTitle": "Vila", "hasEncryptedImages": false}',
          "www/img/titles1/Vila.png": bola(), "www/save/.keep": "", "Game.exe": b"MZ" + b"\0" * 62, "package.json": '{"name": "Vila", "main": "www/index.html"}'}
    zipa("rpgmaker-mv.zip", mv)
    grava("filme.swf", swf())
    grava("bola.gb", velharias.gameboy())
    grava("pak01_dir.vpk", velharias.vpk({"cfg/jogo.txt": b"vida 30\n", "scripts/fala.txt": b"ola\n"}))
    grava("Uma Cena/0.txt", velharias.nscripter()["0.txt"])
    grava("filme.dcr", b"XFIR\x14\0\0\0MDGF" + bytes(16))
    velharias.jar(j("bola.jar"), (0, 128, 64))
    janela = pe64({"user32.dll": ["CreateWindowExW"], "d3d9.dll": ["Direct3DCreate9"]}, janela=True)
    zipa("porta-vxace.zip", velharias.rgss(True, janela))
    solta("porta-xp", velharias.rgss(False))
    grava("so-o-pacote.rgss3a", velharias.rgss(True)["Porta/Game.rgss3a"])
    zipa("porta-gdevelop.zip", velharias.gdevelop())
    grava("vida51.luac", base64.b64decode(velharias.LUA51))
    grava("vidajit.lua", base64.b64decode(velharias.LUAJIT))
    zipa("compilado.love", {"main.lua": base64.b64decode(velharias.LUAJIT), "conf.lua": 'function love.conf(t) t.window.title = "Compilado" end'})
    with open(os.path.join(AQUI, "vida.hl.xz"), "rb") as f:
        grava("vida.hl", lzma.decompress(f.read()))
    grava("cena.xp3", velharias.xp3({"inicio.ks": "[cm]\nOla da novela.[p]\n".encode("utf-16"), "bg/fundo.png": bola()}))
    grava("soma.wasm", velharias.wasm_puro())

    # APKs: um de verdade (o modelo de página), com as peças de cada motor de jogo.
    def apk(n, extra):
        shutil.copy(MODELO, j(n))
        with zipfile.ZipFile(j(n), "a", zipfile.ZIP_DEFLATED) as z:
            for k, v in extra.items():
                z.writestr(k, v)
    apk("simples.apk", {"assets/www/index.html": "<!doctype html>oi"})
    apk("unreal.apk", {"lib/arm64-v8a/libUE4.so": elf(), "assets/UE4CommandLine.txt": "../../../Jogo/Jogo.uproject"})
    apk("cordova.apk", {"assets/www/index.html": SITE["index.html"], "assets/www/cordova.js": "//", "assets/www/js/jogo.js": SITE["js/jogo.js"]})
    apk("renpy.apk", {"assets/x-game/x-script.rpy": "label start:\n", "assets/x-game/x-images/x-bg.png": bola(), "lib/arm64-v8a/librenpython.so": elf()})
    apk("godot.apk", {"assets/project.binary": b"ECFG" + struct.pack("<I", 0), "assets/main.tscn": "[gd_scene format=3]\n", "lib/arm64-v8a/libgodot_android.so": elf()})
    apk("love.apk", {"assets/game.love": open(j("jogo.love"), "rb").read(), "lib/arm64-v8a/liblove.so": elf()})
    apk("base.apk", {})
    # O pacote (org.trecompi.web) onde ele é o endereço do app, e parecido com ele onde não é.
    apk("clonavel.apk", {"lib/arm64-v8a/libjogo.so": elf() + b"\0/data/data/org.trecompi.web/files/a\0org.trecompi.web\0org.trecompi.web.Classe\0"})
    zipa("config.arm64_v8a.apk", {"lib/arm64-v8a/libjogo.so": elf()})
    with zipfile.ZipFile(j("dividido.xapk"), "w") as z:
        z.writestr("manifest.json", '{"package_name": "org.trecompi.web"}')
        z.write(j("base.apk"), "base.apk")
        z.write(j("config.arm64_v8a.apk"), "config.arm64_v8a.apk")
    os.remove(j("config.arm64_v8a.apk"))
    with zipfile.ZipFile(MODELO) as z:
        grava("codigo.dex", z.read("classes.dex"))
    aapt2 = [shutil.which("aapt2"), *glob.glob("/opt/android-sdk/build-tools/*/aapt2")]  # na bancada, só dentro do SDK
    aapt2 = next(filter(None, aapt2), None)
    if aapt2:
        proto = j("proto.apk")
        subprocess.run([aapt2, "convert", "--output-format", "proto", "-o", proto, MODELO], check=True)
        with zipfile.ZipFile(proto) as z:
            aab = {"BundleConfig.pb": b"\x0a\x08\x12\x061.18.3"}
            for i in z.namelist():
                aab[{"AndroidManifest.xml": "base/manifest/AndroidManifest.xml", "classes.dex": "base/dex/classes.dex"}.get(i, "base/" + i)] = z.read(i)
        with zipfile.ZipFile(MODELO) as z:
            aab["base/dex/classes.dex"] = z.read("classes.dex")
        os.remove(proto)
        zipa("loja.aab", aab)
    info = plistlib.dumps({"CFBundleIdentifier": "org.exemplo.app", "CFBundleExecutable": "App", "CFBundleName": "App", "MinimumOSVersion": "13.0",
                          "CFBundleShortVersionString": "1.2", "CFBundleVersion": "7"}, fmt=plistlib.FMT_BINARY)
    macho = struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, 2, 0, 0, 0, 0) + b"\0" * 64
    zipa("app.ipa", {"Payload/App.app/Info.plist": info, "Payload/App.app/App": macho, "Payload/App.app/main.jsbundle": "var __DEV__=false;", "Payload/App.app/icone.png": bola()})

    fonte = j("modulo.py")
    grava("modulo.py", 'def dobro(x):\n    """dobra"""\n    return x * 2\n')
    py_compile.compile(fonte, cfile=j("modulo.pyc"), doraise=True)
    os.remove(fonte)
    grava("placar-pyinstaller", pyinstaller("import regras\nprint('placar', regras.somar([3, 4, 5]))\n",
                                            {"regras": "def somar(lista):\n    return sum(lista)\n", "json.decoder": "x = 1\n"}))
    lua, sinal, chave = b"local vidas = 3\nprint('vidas', vidas)\n", b"JOGOX", b"segredo-do-jogo"
    apk("cocos.apk", {"lib/arm64-v8a/libcocos2dlua.so": elf() + b"\0cocos2d-x\0" + sinal + b"\0" + chave + b"\0",
                      "assets/src/main.luac": sinal + xxtea(lua, chave), "assets/src/vida.luac": sinal + xxtea(lua * 9, chave)})
    if shutil.which("mcs"):
        grava("Jogo.cs", 'public class Vila { public static int Vidas() { return 3; } }')
        subprocess.run(["mcs", "-target:library", "-out:" + j("Jogo.dll"), j("Jogo.cs")], check=True)
        with open(j("Jogo.dll"), "rb") as f:
            apk("xamarin.apk", {"lib/arm64-v8a/libmonodroid.so": elf(), "lib/arm64-v8a/libmonosgen-2.0.so": elf(),
                                "assemblies/assemblies.blob": b"XABA" + b"\0" * 60 + xalz(f.read())})
        os.remove(j("Jogo.cs"))
        os.remove(j("Jogo.dll"))
    # Por trás de outra coisa.
    grava("escondido-xor.bin", formatos.xor(bola(), b"\x5a\xc3\x11\x90"))
    grava("escondido.b64", __import__("base64").encodebytes(bola()))
    grava("escondido.txt", __import__("base64").b64encode(bola()))
    grava("save.dat", b"JOGO\1\0\0\0" + zlib.compress(b'{"fase": 3, "vidas": 2, "itens": ["chave", "mapa", "lanterna"]}' * 4))
    grava("notas.txt", "Só um texto.\nCom acento.\n")
    grava("ruido.bin", os.urandom(5000))
    zipa("fotos.zip", {f"fotos/{i}.png": bola() for i in range(3)})
    with tarfile.open(j("site.tar.gz"), "w:gz") as t:
        for k, v in site.items():
            v = v.encode() if isinstance(v, str) else v
            i = tarfile.TarInfo("meusite/" + k)
            i.size = len(v)
            t.addfile(i, io.BytesIO(v))
    solta("pasta-do-site", site)
    grava("bola.png", bola())
    escritorio.criar(pasta, bola())
    grava("apito.wav", formatos.wav(b"".join(struct.pack("<h", int(12000 * (1 if i // 25 % 2 else -1))) for i in range(22050))))
    grava("nada.wasm", b"\0asm\1\0\0\0")
    if shutil.which("ffmpeg"):
        for n, v in (("clipe.avi", ["-c:v", "mpeg4", "-c:a", "mp3"]), ("animado.gif", ["-an"]), ("mudo.avi", ["-c:v", "mpeg4", "-an"])):
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=1", "-f", "lavfi", "-i",
                            "sine=frequency=440:duration=1", *v, j(n)], check=True, stdin=subprocess.DEVNULL)
        for n in ("som.adx", "sons/fase1.adx", "sons/efeitos/pulo.adx"):
            os.makedirs(os.path.dirname(j(n)), exist_ok=True)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-ac", "2", "-c:a", "adpcm_adx", j(n)], check=True,
                           stdin=subprocess.DEVNULL)
        grava("sons/leia.txt", "sons do jogo")
    fala = discurso() if shutil.which("ffmpeg") and shutil.which("legendar") else None
    if fala:
        def grava_som(n, *como):
            os.makedirs(os.path.dirname(j(n)), exist_ok=True)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *como, j(n)], check=True, stdin=subprocess.DEVNULL)
        grava("discurso.wav", fala)
        grava_som("discurso.mp4", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=11", "-i", j("discurso.wav"), "-c:v", "mpeg4", "-c:a", "aac")
        grava_som("jogo-falado/voz.ogg", "-i", j("discurso.wav"))
        with open(j("jogo-falado/voz.ogg"), "rb") as f:
            voz = f.read()
        grava("jogo-falado/resources.gpak", gpak({"audio/posse.ogg": voz, "data/fala.txt": "", "audio/apito.wav": formatos.wav(b"\0\x20\0\xe0" * 22050)}))
        # O mesmo discurso no formato de som de console, que só o vgmstream abre.
        grava_som("jogo-falado/vozes/cena1.adx", "-i", j("discurso.wav"), "-c:a", "adpcm_adx")
        shutil.move(j("jogo-falado/voz.ogg"), j("jogo-falado/vozes/solta.ogg"))
        grava("jogo-falado/leia.ts", "export const fala = 1\n")
    grava("papel.pkg", papel_de_parede({"project.json": b'{"title": "Chuva"}', "scene.json": b"{}", "materials/gota.png": bola()}))
    grava("jogo.nsp", pfs0({"0123456789abcdef0123456789abcdef.nca": os.urandom(4096), "a.tik": os.urandom(704)}))
    # Uma captura de rede de verdade, com um pacote: o motor não converte, mas descreve.
    grava("captura.pcap", struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1) + struct.pack("<IIII", 1700000000, 0, 14, 14) + b"\xff" * 6 + b"\2" * 6 + b"\x08\x06")
    recursos = gpak({"data\\classes.gon": "vida 30\n", "swfs/gato.swf": swf(), "vazio.txt": ""})
    grava("resources.gpak", recursos)
    grava("cortado.gpak", recursos[:-20])
    solta("jogo-gpak", {"Mewgenics.exe": b"MZ" + b"\0" * 62, "resources.gpak": recursos})
    solta("pasta-do-isaac", {"isaac-ng.exe": b"MZ" + b"\0" * 62, "resources/leia.txt": "dados"})
    # Programas de Windows para a triagem do porte: um que serve, um a que faltam funções e três que não servem.
    grava("serve.exe", pe64({"KERNEL32.dll": ["ExitProcess", "GetProcAddress"], "OPENGL32.dll": ["wglGetProcAddress"]}))
    grava("falta.exe", pe64({"KERNEL32.dll": ["ExitProcess"], "USER32.dll": ["CreateWindowExW", "DefWindowProcW"]}))
    grava("direct3d.exe", pe64({"KERNEL32.dll": ["ExitProcess"], "d3d11.dll": ["D3D11CreateDevice"]}))
    grava("cifrado.exe", pe64({"KERNEL32.dll": ["ExitProcess"]}, os.urandom(1 << 16)))
    solta("jogo-com-dll", {"Jogo.exe": pe64({"KERNEL32.dll": ["ExitProcess"], "motor.dll": ["Comecar"]}), "Motor.dll": b"MZ" + b"\0" * 62, "dados.txt": "fase"})
    # Jogos de Windows como eles vêm: o programa certo no meio de instaladores, abridores e ferramentas.
    solta("unity-pc", {**{f"Meu Jogo/{n}": b for n, b in UNITY_PC.items()}, "Meu Jogo/_CommonRedist/vcredist_x64.exe": VC_REDIST})
    zipa("jogo-de-windows.zip", {f"Aventura/{n}": b for n, b in {
        "aventura.exe": pe64({"KERNEL32.dll": ["ExitProcess"], "d3d9.dll": ["Direct3DCreate9"]}, janela=True, recursos={3: {1: formatos.png(48, 48, bytes((200, 40, 40, 255)) * 2304)}}),
        "unins000.exe": pe64({"USER32.dll": ["MessageBoxW"]}, janela=True), "dados/fase1.bin": os.urandom(5000)}.items()})
    grava("abridor.exe", UNREAL_ABRIDOR)
    solta("projeto-unreal", {"Queda/Queda.uproject": '{"FileVersion": 3, "EngineAssociation": "5.4"}', "Queda/Config/DefaultEngine.ini": "[/Script/Engine]\n",
                             "Queda/Source/Queda/Queda.cpp": '#include "Queda.h"\n'})

    def fs(t):
        return struct.pack("<i", len(t) + 1) + t.encode() + b"\0"
    grava("vaga1.sav", b"GVAS" + struct.pack("<IIHHHI", 2, 522, 4, 27, 2, 0) + fs("++UE4+Release-4.27") + struct.pack("<II", 3, 0) + fs("/Script/Queda.Vaga")
          + fs("Moedas") + fs("IntProperty") + struct.pack("<IIBi", 4, 0, 0, 30) + fs("None") + struct.pack("<I", 0))
    if shutil.which("repak"):
        solta("jogo-unreal", {"Jogo/Content/Textos/pt.txt": "Olá", "Jogo/Config/DefaultGame.ini": "[/Script/Jogo]\nVida=3\n"})
        subprocess.run(["repak", "pack", "-q", "--version", "V11", j("jogo-unreal"), j("jogo.pak")], check=True, stdout=subprocess.DEVNULL)
        shutil.rmtree(j("jogo-unreal"))
        with open(j("jogo.pak"), "rb") as f:
            pak = f.read()
        grava("cifrado.pak", pak[:-205] + b"\1" + pak[-204:])  # o aviso de que o índice está cifrado
        zipa("unreal-pc.zip", {"Jogo.exe": b"MZ" + b"\0" * 62, "Jogo/Content/Paks/Jogo-WindowsNoEditor.pak": pak})
        zipa("main.1.org.trecompi.web.obb", {"Jogo/Content/Paks/Jogo-Android_ASTC.pak": pak})
        with zipfile.ZipFile(j("unreal-obb.xapk"), "w") as z:
            z.writestr("manifest.json", '{"package_name": "org.trecompi.web"}')
            z.write(j("unreal.apk"), "org.trecompi.web.apk")
            z.write(j("main.1.org.trecompi.web.obb"), "Android/obb/org.trecompi.web/main.1.org.trecompi.web.obb")
        os.remove(j("main.1.org.trecompi.web.obb"))
    # A bancada não tem o mkfs.ext4, mas tem o do SquashFS, o outro formato comum em roteador.
    disco = {"mkfs.ext4": ["-q", "-d", j("raiz"), j("roteador.img"), "2M"], "mksquashfs": [j("raiz"), j("roteador.img"), "-quiet", "-noappend"]}
    faz = next(filter(shutil.which, disco), None)
    if faz:
        solta("raiz", {"etc/hostname": "aparelho\n", "www/index.html": "<!doctype html>roteador"})
        subprocess.run([faz, *disco[faz]], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(j("raiz"))
    if shutil.which("javac"):
        dest = j("classes")
        subprocess.run(["javac", "-d", dest, j("Ola.java")], check=True)
        with open(os.path.join(dest, "Ola.class"), "rb") as f:
            zipa("ola.jar", {"META-INF/MANIFEST.MF": "Manifest-Version: 1.0\nMain-Class: Ola\n", "Ola.class": f.read()})
        shutil.rmtree(dest)


if __name__ == "__main__":
    criar(sys.argv[1])
    print("\n".join(sorted(os.listdir(sys.argv[1]))))
