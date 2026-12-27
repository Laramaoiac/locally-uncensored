"""Código-fonte, páginas e mídia: compilar projetos pequenos, empacotar sites e converter imagem, som e vídeo."""

import base64
import concurrent.futures
import json
import os
import re
import shutil
import struct
import subprocess
import time
import urllib.parse
import zipfile

import apk
import destinos
import formatos
import jogos
import provas
from documentos import ABERTAS, CABEM, MIDIA, RAW
from formatos import seguro
from identidade import C_EXT, FORA_FONTE, H_EXT, MIDIAS, identificar, nomes_da_pasta, projeto_de
from nucleo import Falha, Rota, achar, contar_arquivos, dica_ferramenta, no_singular, tamanho_legivel, tem_arquivos

AQUI = os.path.dirname(os.path.realpath(__file__))
ZIG = {"linux-arm64": "aarch64-linux-musl", "linux-x86_64": "x86_64-linux-musl", "windows-x86_64": "x86_64-windows-gnu", "windows-arm64": "aarch64-windows-gnu",
       "macos-arm64": "aarch64-macos", "macos-x86_64": "x86_64-macos", "wasm32": "wasm32-wasi"}
NOME_ALVO = {"linux-arm64": "Linux ARM64", "linux-x86_64": "Linux de PC", "windows-x86_64": "Windows", "macos-arm64": "Mac Apple", "macos-x86_64": "Mac Intel",
             "wasm32": "WebAssembly"}
FORA_C = re.compile(r"(^|/)(examples?|samples?|demos?|bench(marks?)?|fuzz(ing)?|tools?|contrib)/", re.I)
FORA_JAVA = re.compile(r"(^|/)(\.[^/]+|__MACOSX)/|(^|/)src/test/|^([^/]+/)?(build|target|out|bin|test|tests)/", re.I)
MAIN = re.compile(rb"\b(?:int|void|auto|signed)\s+(?:WINAPI\s+|__cdecl\s+|APIENTRY\s+)?(main|wmain|_tmain|WinMain|wWinMain)\s*\("
                  rb"|^\s*(main)\s*\([^;(){]*\)\s*(?:[\w\s,*\[\]]+;\s*)*\{", re.M)
MAIN_VAZIO = re.compile(rb"\bvoid(\s+main\s*\()")
# Funções do conio.h do Borland, e as que quem programa costuma escrever por conta própria.
BORLAND = rb"clrscr|gotoxy|wherex|wherey|textcolor|textbackground|delay"
PROPRIAS = re.compile(rb"\b(" + BORLAND + rb"|Sleep|getch|getche|kbhit|putch|cputs|cprintf)\s*\([^;(){}]*\)\s*\{")
CHAMA_BORLAND = re.compile(rb"\b(" + BORLAND + rb")\s*\(")
ANTIGOS = {"iostream.h": "iostream", "fstream.h": "fstream", "iomanip.h": "iomanip", "strstream.h": "strstream"}  # C++ de antes de 1998
SEM_COMENTARIO = re.compile(rb"//[^\n]*|/\*.*?\*/", re.S)
INCLUI = re.compile(rb'^\s*#\s*include\s*([<"])([^>"]+)[>"]', re.M)
DO_WINDOWS = {"windows.h", "conio.h", "winbase.h", "winuser.h", "wincon.h", "tchar.h", "dos.h"}
# Bibliotecas que não vêm com o compilador.
DE_FORA = (("sdl", "SDL"), ("sfml/", "SFML"), ("raylib", "raylib"), ("gl/", "OpenGL"), ("glfw", "GLFW"), ("glew", "GLEW"), ("ncurses", "ncurses"),
           ("curses.h", "ncurses"), ("x11/", "X11"), ("gtk/", "GTK"), ("qapplication", "Qt"), ("qt", "Qt"), ("allegro", "Allegro"), ("boost/", "Boost"),
           ("curl/", "libcurl"), ("openssl/", "OpenSSL"), ("d3d", "DirectX"), ("ddraw", "DirectX"), ("graphics.h", "BGI (Turbo C)"), ("sqlite3.h", "SQLite"),
           ("gmp", "GMP"), ("opencv", "OpenCV"), ("glm/", "GLM"), ("nlohmann/", "nlohmann/json"), ("fmod", "FMOD"), ("al/", "OpenAL"))
SUAVE = ["-Wno-everything", "-Wno-implicit-function-declaration", "-Wno-implicit-int", "-Wno-int-conversion", "-Wno-incompatible-function-pointer-types",
         "-Wno-return-type", "-Wno-narrowing", "-Wno-register", "-Wno-dynamic-exception-spec", "-Wno-reserved-user-defined-literal"]
PADROES = {False: ("gnu17", "gnu89", "gnu23"), True: ("gnu++17", "gnu++20", "gnu++14", "gnu++98", "gnu++23")}
SEM_EXCECAO = b"""#include <cstdio>
#include <cstdlib>
extern "C" void *__cxa_allocate_exception(unsigned long n) { return std::malloc(n); }
extern "C" void __cxa_throw(void *, void *, void *) {
  std::fputs("\\nO programa lancou uma excecao de C++, que nao existe em WebAssembly.\\n", stderr);
  std::exit(1);
}
"""
SERVIDOR = """\
#!/bin/sh
# Abre a página num servidor só deste computador.
cd "$(dirname "$0")/www" || exit 1
porta=${1:-8080}
(sleep 1; xdg-open "http://127.0.0.1:$porta/" 2>/dev/null || echo "Abra http://127.0.0.1:$porta/ no navegador") &
exec python3 -m http.server --bind 127.0.0.1 "$porta"
"""
# A cópia de um site tem página de erro própria, e tipos de arquivo que o Python não conhece.
SERVIDOR_SITE = """\
#!/usr/bin/env python3
import http.server
import os
import sys


class Site(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".mjs": "text/javascript", ".wasm": "application/wasm",
                      ".webp": "image/webp", ".avif": "image/avif", ".woff": "font/woff", ".woff2": "font/woff2", ".html": "text/html; charset=utf-8"}

    def send_error(self, codigo, *resto):
        if codigo != 404 or not os.path.isfile("404.html"):
            return super().send_error(codigo, *resto)
        with open("404.html", "rb") as f:
            pagina = f.read()
        self.send_response(404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(pagina)))
        self.end_headers()
        self.wfile.write(pagina)

    def list_directory(self, _):
        return self.send_error(404)

    def log_message(self, *_):
        pass


os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), "www"))
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Site).serve_forever()
"""


def zipar(dest, itens):
    """Um zip com ITENS [(nome, bytes ou caminho, executável)]. Devolve quantos."""
    n = 0
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for nome, origem, executa in itens:
            i = zipfile.ZipInfo(nome, time.localtime()[:6])
            i.create_system, i.external_attr = 3, (0o100755 if executa else 0o100644) << 16
            i.compress_type = zipfile.ZIP_STORED if nome.lower().endswith(apk.SEM_COMPRESSAO) else zipfile.ZIP_DEFLATED
            with z.open(i, "w") as w:
                if isinstance(origem, bytes):
                    w.write(origem)
                else:
                    with open(origem, "rb") as f:
                        shutil.copyfileobj(f, w, 1 << 20)
            n += 1
    return n


def raiz_projeto(pasta):
    """Um pacote costuma trazer tudo dentro de uma pasta só: a raiz do projeto é ela."""
    while True:
        dentro = [n for n in os.listdir(pasta) if n not in ("__MACOSX", ".DS_Store", "desktop.ini", "Thumbs.db")]
        if len(dentro) != 1 or not os.path.isdir(os.path.join(pasta, dentro[0])):
            return pasta
        pasta = os.path.join(pasta, dentro[0])


class ProjetoC:
    """Um arquivo .c/.cpp ou uma pasta com eles: o que compilar e o que ele pede."""

    def __init__(self, raiz):
        self.raiz = raiz if os.path.isdir(raiz) else os.path.dirname(raiz)
        todos = [raiz] if os.path.isfile(raiz) else sorted(os.path.join(r, a) for r, _, fs in os.walk(raiz) for a in fs)
        rel = {c: os.path.relpath(c, self.raiz).replace(os.sep, "/") for c in todos}
        uteis = [c for c in todos if not FORA_FONTE.search(rel[c])] or todos
        # Exemplos e medições têm main próprio: só valem se não houver mais nada.
        sem = [c for c in uteis if not FORA_C.search(rel[c])]
        uteis = sem if any(c.lower().endswith(C_EXT) for c in sem) else uteis
        self.unidades = [c for c in uteis if c.lower().endswith(C_EXT)]
        if not self.unidades:
            raise Falha("não achei arquivos .c ou .cpp")
        if len(self.unidades) > 800:
            raise Falha(f"{len(self.unidades)} arquivos: um projeto deste tamanho precisa do próprio sistema de build (CMake ou make)")
        cab = {rel[c]: c for c in uteis if c.lower().endswith(H_EXT + C_EXT)}
        self.cpp, self.janela, self.windows, self.compat, pastas, faltam, usa = False, False, False, False, {self.raiz}, set(), {}
        mains, self.bytes, self.proprias, borland = [], 0, set(), set()
        for c in [*self.unidades, *(c for c in cab.values() if c.lower().endswith(H_EXT))]:
            with open(c, "rb") as f:
                t = f.read()
            limpo = SEM_COMENTARIO.sub(b" ", t)
            if c in self.unidades:
                self.bytes += len(t)
                self.cpp |= not c.lower().endswith(".c")
                m = MAIN.search(limpo)
                if m:
                    mains.append(c)
                    self.janela |= b"WinMain" in (m[1] or b"")
            self.proprias |= {n.decode() for n in PROPRIAS.findall(limpo)}
            borland |= {n.decode() for n in CHAMA_BORLAND.findall(limpo)}
            self.compat |= bool(re.search(rb'system\s*\(\s*"(cls|pause|color|title|mode|timeout)', limpo, re.I))
            for aspas, nome in INCLUI.findall(limpo):
                nome = nome.decode("utf-8", "replace").strip().replace("\\", "/")
                low = nome.lower()
                if low in DO_WINDOWS:
                    self.windows = True
                    self.compat = True
                    continue
                if os.path.isfile(os.path.join(os.path.dirname(c), nome)):
                    continue
                # Um cabeçalho do projeto que está em outra pasta: a pasta entra no -I.
                achados = [r for r in cab if r == nome or r.endswith("/" + nome)]
                if achados:
                    pastas.add(os.path.join(self.raiz, min(achados, key=len)[:-len(nome)]))
                elif aspas == b'"':
                    faltam.add(nome)
                if not achados:
                    for ini, lib in DE_FORA:
                        if low.startswith(ini):
                            usa[lib] = nome
                            break
        self.borland = bool(borland - self.proprias)
        if not mains:
            raise Falha("nenhum arquivo tem a função main: parece uma biblioteca, não um programa")
        # Mais de um main: cada um é um programa; vale o mais perto da raiz.
        nome = os.path.basename(self.raiz.rstrip("/")).lower()
        self.main = min(mains, key=lambda c: (rel[c].count("/"), os.path.splitext(os.path.basename(c))[0].lower() not in ("main", nome), rel[c]))
        self.unidades = [c for c in self.unidades if c == self.main or c not in mains]
        self.outros = [rel[c] for c in mains if c != self.main]
        self.pastas, self.faltam, self.usa, self.rel = sorted(pastas), sorted(faltam), usa, rel


class Fontes:
    """As receitas de código-fonte, páginas e mídia (parte do Motor)."""

    def projeto_fonte(self, pasta, dentro):
        """Se PASTA é um projeto que dá para compilar aqui, compila. Devolve True se era."""
        pasta = raiz_projeto(pasta)
        i = projeto_de(nomes_da_pasta(pasta), lambda n: ler_bytes(os.path.join(pasta, n)))
        if not i:
            return False
        self.conhecer(i, dentro)
        self.receita(pasta, i, 1)
        return True

    # ── C e C++ ──

    def r_fonte_c(self, alvo, ident, prof):
        p = {}

        def ler():
            p["p"] = x = ProjetoC(alvo)
            if x.usa:
                raise Falha("o programa usa " + ", ".join(f"{k} ({v})" for k, v in x.usa.items()) + ", que não vem com o compilador da bancada")
            if x.faltam:
                raise Falha("faltam cabeçalhos do próprio projeto: " + ", ".join(x.faltam[:6]))
            return f"{len(x.unidades)} arquivos {'C++' if x.cpp else 'C'}, programa em {x.rel[x.main]}" + \
                (f" (deixei de fora {', '.join(x.outros[:4])}, que são outros programas)" if x.outros else "")
        if not self.interna("projeto", "Ler o projeto C/C++", ler):
            return self.manual("O projeto não compila sozinho aqui. O plano em plano/ diz o que falta.")
        p = p["p"]
        nome = self.nome_base()
        quer = [d for d in ("linux", "windows", "web", "apk", "wasm", "macos") if (d == self.destino if self.destino else d not in ("wasm", "macos") or self.completo)]
        if p.janela and set(quer) - {"windows"}:
            quer = [d for d in quer if d == "windows"]
            self.manual("O programa abre janelas do Windows (WinMain): aqui ele só compila para Windows. Para o celular, o desenho e a entrada têm de passar para a SDL.")
        obj = self.soltar("objetos")
        perfil = self.perfil_c(p, quer, obj) if quer else None

        def feito(alvos, montar):
            """Compila ALVOS e, se todos saírem, MONTAR junta o arquivo final."""
            bins = {}
            for a in alvos:
                dest = os.path.join(self.dir("programa"), nome + "-" + a + {"windows-x86_64": ".exe", "wasm32": ".wasm"}.get(a, ""))
                if not self.interna("compilar-" + a, f"Compilar para {NOME_ALVO[a]} (zig)", lambda log, a=a, d=dest: self.compilar(p, a, d, perfil, obj, log),
                                    saida="programa", principal=True, precisa=["zig"], com_log=True):
                    return False
                bins[a] = dest
            return montar(bins)
        if "linux" in quer:
            def linux(b):
                dest = os.path.join(self.dir("pronto"), nome + "-linux.zip")
                zipar(dest, [(os.path.basename(c), c, True) for c in b.values()] + [("compilacao.json", self.prova_c(p, b), False)])
                return self.saiu("linux", dest)
            feito(["linux-arm64", "linux-x86_64"], linux)
        if "windows" in quer:
            def windows(b):
                dest = shutil.copy(b["windows-x86_64"], os.path.join(self.dir("pronto"), nome + ".exe"))
                return self.saiu("windows", dest, "windows-x86_64")
            feito(["windows-x86_64"], windows)
        if "macos" in quer:
            def macos(b):
                junto = os.path.join(self.dir("programa"), nome + "-macos")
                universal(b.values(), junto)
                dest = os.path.join(self.dir("pronto"), nome + "-macos.zip")
                zipar(dest, [(nome, junto, True), ("compilacao.json", self.prova_c(p, b), False)])
                self.proximo("No Mac, na primeira vez: botão direito no programa, Abrir. Ele não tem a assinatura da Apple.")
                return self.saiu("macos", dest)
            feito(["macos-arm64", "macos-x86_64"], macos)
        if {"web", "apk", "wasm"} & set(quer):
            def web(b):
                wasm = b["wasm32"]
                if "wasm" in quer:
                    self.saiu("wasm", shutil.copy(wasm, os.path.join(self.dir("pronto"), nome + ".wasm")), "wasm32")
                self.wasm_em_pagina(wasm, nome)
            feito(["wasm32"], web)

    def perfil_c(self, p, quer, obj):
        """Mede O2 contra Os num projeto pequeno; num grande, O2 direto."""
        base = {"o": "-O2"}
        if len(p.unidades) > 12 or p.bytes > 512 << 10 or not achar("zig"):
            return base
        alvo = {"linux": "linux-arm64", "windows": "windows-x86_64", "macos": "macos-arm64"}.get(quer[0], "wasm32")

        def provar(v):
            dest = os.path.join(obj, "medida" + v["o"])
            self.compilar(p, alvo, dest, v, obj, os.path.join(self.saida, "logs", "medidas.log"))
            provas.programa(dest, alvo)
            n = os.path.getsize(dest)
            # O2 roda mais rápido: Os só ganha se o programa ficar bem menor.
            return -n * (1.25 if v["o"] == "-Os" else 1), tamanho_legivel(n)
        try:
            return self.comparar("perfil-c", base, {"menor": {"o": "-Os"}}, provar, {"base": "O2 (mais rápido)", "menor": "Os (menor)"}) or base
        except Falha:
            return base

    def compilar(self, p, alvo, dest, perfil, obj, log):
        """Compila cada unidade (trocando o padrão da linguagem se precisar) e liga o programa."""
        pasta = os.path.join(obj, alvo + perfil["o"])
        os.makedirs(pasta, exist_ok=True)
        inc = [f"-I{d}" for d in p.pastas]
        extra, falso, no_windows = [], os.path.join(pasta, "falsos"), alvo.startswith("windows")
        if not os.path.isdir(falso):
            os.makedirs(falso)
            shutil.copy(os.path.join(AQUI, "compat.h"), os.path.join(falso, "trecompi-compat.h"))
            itens = {h: f"#include <{novo}>\nusing namespace std;\n" for h, novo in ANTIGOS.items()}
            if not no_windows:
                itens.update({h: '#include "trecompi-compat.h"\n' for h in (*DO_WINDOWS, "Windows.h", "Conio.h", "WinBase.h", "WinUser.h")})
            for h, t in itens.items():
                with open(os.path.join(falso, h), "w") as f:
                    f.write(t)
        inc.append(f"-I{falso}")
        if p.borland if no_windows else p.compat or p.borland:
            extra = ["-include", "trecompi-compat.h", *(f"-DTRC_SEM_{n}" for n in sorted(p.proprias))]
        unidades = list(p.unidades)
        t = ler_bytes(p.main, 1 << 24)
        if MAIN_VAZIO.search(t):  # void main() só o compilador antigo aceitava
            novo = os.path.join(pasta, "main-" + os.path.basename(p.main))
            with open(novo, "wb") as f:
                f.write(MAIN_VAZIO.sub(rb"int\1", t))
            unidades[unidades.index(p.main)] = novo
            inc += ["-iquote", os.path.dirname(p.main)]
        if alvo == "wasm32" and p.cpp:
            stub = os.path.join(pasta, "sem-excecao.cpp")
            with open(stub, "wb") as f:
                f.write(SEM_EXCECAO)
            unidades.append(stub)
        amb = {**os.environ, "ZIG_GLOBAL_CACHE_DIR": os.environ.get("ZIG_GLOBAL_CACHE_DIR") or os.path.expanduser("~/.cache/zig")}
        amb.setdefault("ZIG_LOCAL_CACHE_DIR", amb["ZIG_GLOBAL_CACHE_DIR"])

        def rodar(argv):
            r = subprocess.run([achar("zig"), *argv], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=amb, cwd=pasta, timeout=1800)
            return r.returncode, r.stdout.decode(errors="replace")

        def unidade(par):
            i, c = par
            cpp = not c.lower().endswith(".c")
            o = os.path.join(pasta, f"{i:03d}.o")
            primeiro = ""
            for padrao in PADROES[cpp]:
                rc, t = rodar(["c++" if cpp else "cc", "-target", ZIG[alvo], perfil["o"], "-fno-sanitize=undefined", f"-std={padrao}", *SUAVE, *inc, *extra, "-c", c, "-o", o])
                if not rc:
                    return o, c, padrao, t
                primeiro = primeiro or t
            return None, c, None, primeiro
        with open(log, "a") as g, concurrent.futures.ThreadPoolExecutor(self.fios()) as ex:
            r = list(ex.map(unidade, enumerate(unidades)))
            for o, c, padrao, t in r:
                g.write(f"== {p.rel.get(c, os.path.basename(c))} [{alvo} {perfil['o']}]: {padrao or 'não compilou'}\n{t}")
            ruins = [(c, t) for o, c, _, t in r if not o]
            if ruins:
                raise Falha(f"{len(ruins)} de {len(r)} arquivos não compilaram; {p.rel.get(ruins[0][0], ruins[0][0])}: {explicar_c(ruins[0][1])}")
            libs = ["-lm"] if not alvo.startswith("windows") else \
                ["-luser32", "-lgdi32", "-lwinmm", "-lws2_32", "-lshell32", "-ladvapi32"] + (["-Wl,--subsystem,windows"] if p.janela else [])
            if alvo.startswith("linux"):
                libs.append("-lpthread")
            rc, t = rodar(["c++" if p.cpp else "cc", "-target", ZIG[alvo], perfil["o"], "-s", *[o for o, *_ in r], "-o", dest, *libs])
            g.write(f"== ligar [{alvo}]: {rc}\n{t}")
        if rc:
            raise Falha("não ligou: " + explicar_c(t))
        feito = provas.programa(dest, alvo)
        outros = sorted({x[2] for x in r} - {PADROES[False][0], PADROES[True][0]})
        return f"{tamanho_legivel(os.path.getsize(dest))}, {', '.join(feito)}" + (f"; parte do código pediu {', '.join(outros)}" if outros else "")

    def prova_c(self, p, bins):
        """O registro que acompanha o programa: de que código ele saiu e o SHA-256 de cada arquivo."""
        return json.dumps({"origem_sha256": provas.impressao(self.alvo), "unidades": [p.rel[c] for c in p.unidades],
                           "sha256": {os.path.basename(c): provas.sha256(c) for c in bins.values()}}, ensure_ascii=False, indent=1).encode()

    def r_wasm(self, alvo, ident, prof):
        b = ler_bytes(alvo, 1 << 30)
        self.wasm_legivel(alvo)
        if self.destino == "codigo":
            return
        if b"_start" not in b or b"wasi_snapshot_preview1" not in b:
            self.manual("Este módulo WebAssembly não é um programa de console (WASI): ele depende da página de onde veio. Rode o motor na pasta com o index.html.")
        elif self.quer("web", "apk"):
            self.wasm_em_pagina(alvo, self.nome_base())

    def wasm_em_pagina(self, wasm, nome):
        """Um programa WebAssembly de console vira uma página, e a página vira um APK."""
        pasta = self.dir("web")

        def pagina():
            with open(wasm, "rb") as f:
                b = f.read()
            with open(os.path.join(AQUI, "console.html"), encoding="utf-8") as f:
                t = f.read().replace("{nome}", nome.replace("&", "&amp;").replace("<", "&lt;"))
            with open(os.path.join(pasta, "index.html"), "w", encoding="utf-8") as f:
                f.write(t)
            with open(os.path.join(pasta, "programa.js"), "w") as f:
                f.write('window.PROGRAMA = "' + base64.b64encode(b).decode() + '";\n')
            return "página de console em web/"
        if self.interna("pagina", "Montar a página do programa", pagina, saida="web", principal=True):
            self.jogo_em_apk(pasta, jogos.Jogo("web", pasta, nome, (), jogos.LIVRE))

    # ── Java e Python ──

    def r_fonte_java(self, alvo, ident, prof):
        if not self.quer("jar"):
            return
        fontes = [alvo] if os.path.isfile(alvo) else [os.path.join(r, a) for r, _, fs in os.walk(alvo) for a in sorted(fs) if a.endswith(".java")
                                                     and not FORA_JAVA.search(os.path.relpath(os.path.join(r, a), alvo).replace(os.sep, "/"))]
        raiz = os.path.dirname(alvo) if os.path.isfile(alvo) else alvo
        libs = [os.path.join(r, a) for r, _, fs in os.walk(raiz) for a in fs if a.endswith(".jar")] if os.path.isdir(alvo) else []
        classes, principal = self.dir("java/classes"), []
        for c in fontes:
            with open(c, "rb") as f:
                t = SEM_COMENTARIO.sub(b" ", f.read())
            if re.search(rb"\bstatic\s+(?:final\s+)?(?:public\s+)?(?:static\s+)?void\s+main\s*\(", t):
                pac = re.search(rb"^\s*package\s+([\w.]+)\s*;", t, re.M)
                principal.append(((pac[1].decode() + ".") if pac else "") + os.path.splitext(os.path.basename(c))[0])

        def javac(*extra, nome="javac"):
            return self.externa(nome, "Compilar o Java (javac)", ["javac", "-nowarn", "-proc:none", "-d", classes, *extra, *(["-cp", ":".join(libs)] if libs else []),
                                *fontes], precisa=["javac"], saida=classes, sucesso=lambda: self.etapas[-1].rc == 0 and tem_arquivos(classes, ".class"),
                                resumo_ok=lambda: f"{contar_arquivos(classes, '.class')} classes")
        if not self.resolver("javac", [Rota("normal", "o Java atual", lambda: javac("-encoding", "UTF-8"), 2),
                                       Rota("latin1", "arquivos em Latin-1", lambda: javac("-encoding", "ISO-8859-1", nome="javac-latin1"), 0, {"entrada": 0.6}),
                                       Rota("java8", "a linguagem do Java 8", lambda: javac("--release", "8", "-encoding", "ISO-8859-1", nome="javac-8"), 0, {"versao": 1})]):
            return self.manual("O Java não compilou. Se faltarem bibliotecas (.jar), ponha-as na pasta do projeto e rode de novo.")

        def montar():
            dest = os.path.join(self.dir("pronto"), self.nome_base() + ".jar")
            mf = "Manifest-Version: 1.0\r\nCreated-By: Trecompi Studio\r\n" + (f"Main-Class: {principal[0]}\r\n" if principal else "") + "\r\n"
            itens = [("META-INF/MANIFEST.MF", mf.encode(), False)]
            for base, so in ((classes, None), (raiz if os.path.isdir(alvo) else None, (".java", ".class", ".jar"))):
                for r, _, fs in os.walk(base) if base else ():
                    for a in sorted(fs):
                        rel = os.path.relpath(os.path.join(r, a), base).replace(os.sep, "/")
                        if not (so and (a.endswith(so) or FORA_JAVA.search(rel) or rel.startswith("."))):
                            itens.append((re.sub(r"^(src/main/resources|src/main/java|src|resources)/", "", rel) if so else rel, os.path.join(r, a), False))
            zipar(dest, {n: (n, o, e) for n, o, e in itens}.values())
            self.saiu("jar", dest)
            return (f"abre com java -jar; começa em {principal[0]}" if principal else "biblioteca: nenhuma classe tem main")
        self.interna("jar", "Montar o .jar", montar, saida="pronto", principal=True)

    def r_fonte_py(self, alvo, ident, prof):
        if not self.quer("linux", "codigo"):
            return
        raiz = os.path.dirname(alvo) if os.path.isfile(alvo) else alvo
        arqs = {os.path.basename(alvo): alvo} if os.path.isfile(alvo) else dict(jogos.arquivos(raiz, FORA_FONTE))

        def montar():
            entrada = next((n for n in ("__main__.py", "main.py", "app.py", "run.py", "game.py", "jogo.py") if n in arqs), None) or next(
                (n for n in sorted(arqs, key=lambda n: (n.count("/"), n)) if n.endswith(".py") and b"__main__" in ler_bytes(arqs[n])), None) or \
                (os.path.basename(alvo) if os.path.isfile(alvo) else None)
            if not entrada:
                raise Falha("não achei por onde o programa começa (um main.py)")
            ruins = []
            for n, c in arqs.items():
                if n.endswith(".py"):
                    try:
                        compile(ler_bytes(c), n, "exec", dont_inherit=True)
                    except (SyntaxError, ValueError) as x:
                        ruins.append(f"{n}, linha {getattr(x, 'lineno', '?')}: {getattr(x, 'msg', x)}")
            if entrada in {r.split(",")[0] for r in ruins}:
                raise Falha("o programa tem erro de sintaxe para o Python 3: " + ruins[0])
            itens = [(f"{self.nome_base()}/{n}", c, False) for n, c in arqs.items()]
            itens.append(("rodar.sh", f'#!/bin/sh\ncd "$(dirname "$0")/{self.nome_base()}" && exec python3 {entrada} "$@"\n'.encode(), True))
            dest = os.path.join(self.dir("pronto"), self.nome_base() + "-linux.zip")
            zipar(dest, itens)
            self.saiu("linux", dest)
            return f"abre com rodar.sh; começa em {entrada}" + (f"; {len(ruins)} arquivos com erro de sintaxe" if ruins else "")
        self.interna("python-zip", "Empacotar o programa Python", montar, saida="pronto", principal=True)
        usa = {m.decode() for c in arqs.values() if c.endswith(".py") for m in re.findall(rb"^\s*(?:import|from)\s+(pygame|kivy|tkinter|PyQt\d|PySide\d)\b", ler_bytes(c), re.M)}
        if "kivy" in usa:
            self.proximo("O programa usa o Kivy: vira APK com o buildozer da bancada (buildozer android debug), que baixa o SDK e o NDK na primeira vez.")
        elif usa:
            self.proximo(f"O programa usa {', '.join(sorted(usa))}: instale com pip no computador onde for rodar.")

    def r_fonte_node(self, alvo, ident, prof):
        """Um site que ainda precisa ser montado (Vite, webpack...)."""
        if not self.destino:  # montar roda programas do próprio projeto: só quando pedem
            return self.proximo('É o código de um site: escolha "Converter em" (página, APK, Linux ou Xcode) para montá-lo com o npm.')
        if not self.quer("web", "apk", "linux", "ios"):
            return None
        raiz = os.path.join(self.soltar("site"), "site")
        shutil.copytree(alvo, raiz, ignore=shutil.ignore_patterns("node_modules", ".git"))
        trava = os.path.exists(os.path.join(raiz, "package-lock.json"))
        if self.externa("npm", "Baixar o que o site usa (npm)", ["npm", "ci" if trava else "install", "--no-audit", "--no-fund"], precisa=["npm"], cwd=raiz, principal=False,
                        rede="o npm baixa as bibliotecas do site", dica_falha="Precisa de internet.") and \
                self.externa("npm-build", "Montar o site (npm run build)", ["npm", "run", "build"], precisa=["npm"], cwd=raiz):
            jogo = self.achar_jogo(raiz)
            if jogo:
                return self.jogo_em_apk(raiz, jogo)
            return self.manual("O site foi montado, mas não achei a página pronta (dist/ ou build/ com index.html).")
        return None

    def r_fonte_android(self, alvo, ident, prof):
        """Um projeto do Android Studio, montado com o Gradle dele e o aapt2 da bancada."""
        if not self.destino:  # montar roda programas do próprio projeto: só quando pedem
            return self.proximo('É um projeto do Android Studio: escolha "Converter em" APK para montá-lo com o Gradle.')
        if not self.quer("apk"):
            return None
        raiz = os.path.join(self.soltar("android"), "projeto")
        shutil.copytree(alvo, raiz, ignore=shutil.ignore_patterns(".gradle", ".git", ".idea"))
        gw = next((os.path.join(r, "gradlew") for r, _, fs in os.walk(raiz) if "gradlew" in fs), None)
        cwd = os.path.dirname(gw) if gw else raiz
        sdk = os.environ.get("ANDROID_HOME") or "/opt/android-sdk"
        with open(os.path.join(cwd, "local.properties"), "w") as f:
            f.write(f"sdk.dir={sdk}\n")
        aapt2 = achar("aapt2")
        argv = ["sh", gw] if gw else ["gradle"]
        if self.externa("gradle", "Montar o projeto Android (Gradle)", [*argv, "--no-daemon", "assembleDebug", *([f"-Pandroid.aapt2FromMavenOverride={aapt2}"] if aapt2 else [])],
                        precisa=["aapt2"] if gw else ["gradle", "aapt2"], cwd=cwd, sucesso=lambda: bool(apks_de(cwd)),
                        rede="o Gradle baixa as bibliotecas do projeto",
                        dica_falha="Na primeira vez o Gradle baixa o Android Gradle Plugin e as bibliotecas: precisa de internet."):
            dest = os.path.join(self.dir("pronto"), self.nome_base() + ".apk")
            shutil.copy(max(apks_de(cwd), key=os.path.getsize), dest)
            self.saiu("apk", dest)
        return None

    def r_fonte_unreal(self, alvo, ident, prof):
        """Um projeto da Unreal, montado com o motor oficial instalado na mesa."""
        if not self.destino:  # montar roda programas do próprio projeto: só quando pedem
            return self.proximo('É um projeto da Unreal: escolha "Converter em" APK ou Linux para compilá-lo com o motor instalado.')
        if not achar("unreal-motor"):
            return self.manual(dica_ferramenta("unreal-motor")[0].upper() + dica_ferramenta("unreal-motor")[1:] + ".")
        sabe = subprocess.run([achar("unreal-motor"), "estado"], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
        for para in {"apk": ("apk",), "linux": ("linux-arm64", "linux") if "LinuxArm64" in sabe else ("linux",)}.get(self.destino, ()):
            out = self.dir("unreal-" + para)

            def apks():
                return [os.path.join(r, n) for r, _, fs in os.walk(out) for n in fs if n.endswith(".apk") and not n.startswith("AFS_")]
            projeto = os.path.join(alvo, ident["evidencias"][0]) if os.path.isdir(alvo) else alvo
            if not self.externa("unreal-" + para, f"Compilar o projeto da Unreal ({'APK' if para == 'apk' else NOME_ALVO['linux-arm64' if para == 'linux-arm64' else 'linux-x86_64']})",
                                ["unreal-motor", "compilar", projeto, "--para", para, "--saida", out], precisa=["unreal-motor"], saida=out,
                                sucesso=lambda: self.etapas[-1].rc == 0 and (bool(apks()) if para == "apk" else tem_arquivos(out))):
                continue
            if para == "apk":
                dest = os.path.join(self.dir("pronto"), self.nome_base() + ".apk")
                shutil.copy(max(apks(), key=os.path.getsize), dest)
                self.saiu("apk", dest)
            else:
                self.rendeu("linux", "unreal-" + para)
        return None

    # ── páginas ──

    def raiz_web(self, jogo):
        """Entre a pasta da página e as de saída (dist, build...), a que tem tudo o que pede."""
        base = jogo.raiz
        outras = {n: {"raiz": os.path.join(base, n)} for n in ("dist", "build", "out", "public", "www", "docs") if os.path.isfile(os.path.join(base, n, "index.html"))}
        if not outras:
            return jogo
        v = self.comparar("raiz-web", {"raiz": base}, outras, lambda v: medir_pagina(v["raiz"]), {"base": "a pasta principal"})
        if v and v["raiz"] != base:
            jogo.raiz = v["raiz"]
        return jogo

    def site(self, jogo):
        """A página pronta para abrir no navegador, no Linux e no Xcode."""
        try:
            itens, avisos = jogos.arquivos_web(jogo)
        except jogos.SemModelo as x:
            self.interna("site", "Empacotar a página", lambda x=x: (_ for _ in ()).throw(x), principal=True)
            return
        for a in avisos:
            self.proximo(a)
        nome, servir = self.nome_base(), [("abrir.sh", SERVIDOR.encode(), True)]
        if jogo.site:
            servir = [("abrir.sh", SERVIDOR.replace("/www\"", '"').replace("-m http.server --bind 127.0.0.1", "servidor.py").encode(), True), ("servidor.py", SERVIDOR_SITE.encode(), True)]

        def fazer(destino, sufixo, titulo, extras, prefixo):
            def f():
                dest = os.path.join(self.dir("pronto"), nome + sufixo)
                n = zipar(dest, [*extras, *((prefixo + r, o, False) for r, o in itens.items())])
                self.saiu(destino, dest)
                return f"{n} arquivos em pronto/{nome}{sufixo}"
            self.interna("site-" + destino, titulo, f, saida="pronto", principal=self.destino == destino)
        if self.destino == "web" or self.destino is None:
            fazer("web", "-web.zip", "Empacotar a página", [], "")
        if self.destino == "linux":
            fazer("linux", "-linux.zip", "Empacotar a página para o Linux", servir, "www/")
        if self.destino == "ios":
            fazer("ios", "-ios.zip", "Montar o projeto do Xcode", projeto_ios(jogo, nome), f"{nome}/www/")
            self.proximo("O projeto abre no Xcode, num Mac: escolha a sua conta em Signing & Capabilities e aperte Run.")

    # ── endereços da internet ──

    def r_endereco(self, alvo, ident, prof):
        """Copia o que há no endereço (clonar) e segue com o que veio."""
        url, pasta = ident["endereco"], self.dir("clone")
        ficha = os.path.join(pasta, "clone.json")
        # Ao vivo, a cópia é só para quando falta internet.
        limites = {"aovivo": (25, 200, 5, 5)}.get(self.destino) or ((1500, 3000, 60, 90) if self.completo else (150, 400, 4 if self.esforco.id == "N0" else 10, 20))

        def ler():
            with open(ficha, encoding="utf-8") as f:
                return json.load(f)

        def resumo():
            c = ler()
            if c["especie"] != "site":
                return f"{c['titulo']}, {tamanho_legivel(c['bytes'])}"
            iguais = [p["texto"] for p in c["provadas"]]
            return f"{c['paginas']} páginas e {c['arquivos']} arquivos ({tamanho_legivel(c['bytes'])})" + \
                (f"; {len(iguais)} páginas abertas sem internet, com {sum(iguais) * 100 // len(iguais):.0f}% do texto do original" if iguais else "")

        def porque():
            linhas = [x for x in ler_bytes(os.path.join(self.saida, self.etapas[-1].log)).decode("utf-8", "replace").split("\n") if x.startswith("erro: ")]
            return linhas[-1][6:].capitalize() if linhas else None
        if self.tabela is not None and os.path.isfile(ficha) and ler()["especie"] == "site":  # só os textos mudaram: a cópia é a mesma
            self.voltar_ao_original()
            return self.site_clonado(ler(), 0)
        if not self.externa("clonar", f"Copiar o que há em {url}", ["clonar", url, "--saida", pasta, *(x for p in zip(("--paginas", "--megas", "--navegador", "--minutos"), map(str, limites)) for x in p)],
                            precisa=["clonar"], cwd=self.saida, saida=pasta, sucesso=lambda: self.etapas[-1].rc in (0, 3) and os.path.isfile(ficha), aceita_rc=True,
                            resumo_ok=resumo, dica_falha=porque, rede="o clonar copia o que há no endereço"):
            if self.etapas[-1].estado == "falhou":
                self.manual("Nada veio desse endereço: confira se ele abre no navegador e rode de novo.")
            return None
        c = ler()
        if c["especie"] == "site":
            return self.site_clonado(c, self.etapas[-1].rc)
        caminho = c["caminho"]
        self.nome = re.sub(r'[\\/:*?"<>|\x00-\x1f ]+', "-", c["titulo"] if c["especie"] != "arquivo" else os.path.splitext(c["titulo"])[0]).strip("-")[:80]
        if c["especie"] == "biblioteca":
            return self.biblioteca(c)
        i = identificar(caminho, self.cerebro)
        self.conhecer(i, "de " + urllib.parse.urlsplit(url).netloc)
        if c["especie"] == "repositorio":
            self.rendeu("codigo", caminho)
            if self.destino == "codigo":
                return None
        return self.receita(caminho, i, prof + 1)

    def biblioteca(self, c):
        """O pacote de uma loja de bibliotecas, aberto."""
        i = identificar(c["caminho"], self.cerebro)
        self.conhecer(i, f"{c['titulo']}, de {c['loja']}")
        if i["tipo"] == "jar":
            self.receita(c["caminho"], i, 1)
        else:
            pasta = self.dir("codigo")
            if not self.abrir_pacote(c["caminho"], pasta):
                return self.trancado("O pacote da biblioteca não abriu.")
            if c["loja"] == "gem":  # um .gem é um tar com outro dentro
                dentro = os.path.join(pasta, "data.tar.gz")
                if not os.path.isfile(dentro) or not self.abrir_pacote(dentro, os.path.join(pasta, "data")):
                    return self.manual("O pacote do RubyGems abriu, mas o código de dentro dele não.")
            self.rendeu("codigo", "codigo")
        if c["repositorio"]:
            self.proximo(f"O projeto inteiro dela, com testes e histórico, está em {c['repositorio']}: esse endereço também dá para clonar.")
        return None

    def site_clonado(self, c, rc):
        """A cópia de um site vira APK, página, pacote para Linux e projeto do Xcode."""
        host = urllib.parse.urlsplit(c["site"]).hostname.removeprefix("www.")
        jogo = jogos.Jogo("web", c["caminho"], nome_do_site(c["titulo"], host), (), jogos.DE_QUEM_USA, self.icone_do_site(c), c["inicio"].lstrip("/"))
        jogo.site, jogo.pacote, self.nome = c["site"], jogos.pacote_de(host), host
        self.conhecer({**self.ident, "nome": f"Site: {jogo.nome}", "evidencias": [f"{c['paginas']} páginas"] + (["o navegador executou os programas da página"] if c["programa"] else [])})
        if self.destino == "limpa":
            return self.do_zero(jogo.raiz)
        self.pasta_traduzida(jogo.raiz)
        self.rendeu("codigo", jogo.raiz)
        if self.falando:
            self.rendeu("traduz", jogo.raiz)
        self.jogo_em_apk(jogo.raiz, jogo)
        if c["fica_no_servidor"]:
            self.proximo(f"Fica no servidor do original, e a cópia não tem: {'; '.join(c['fica_no_servidor'])}. O APK do site ao vivo tem.")
        for quantos, texto in ((c["na_fila"], "Faltaram {} páginas, pelo limite: ligue Completo para copiar mais."), (
                c["barreiras"], "O site barrou robôs em {} páginas, e eu não passo por cima disso: use o APK do site ao vivo."),
                (c["barradas_pelo_robots"], "{} páginas ficaram de fora porque o site pede para robôs não lerem."), (
                c["n_nao_vieram"], "{} arquivos do site não vieram: a lista está em clone/clone.json.")):
            if quantos:
                self.proximo(no_singular(texto.format(quantos)))
        if rc:
            self.manual("A cópia ficou incompleta. Rode de novo com Completo ligado, ou use o APK do site ao vivo.")
        return None

    def icone_do_site(self, c):
        """O ícone do site em PNG, ou None para o do modelo."""
        arq = c["icone"] and os.path.join(c["caminho"], c["icone"])
        if not arq or not os.path.isfile(arq):
            return None
        b = ler_bytes(arq)
        if b[:4] == b"\0\0\1\0":
            b = formatos.icone_ico(b) or b""
        elif b[:4] != b"\x89PNG" or b[24:25] != b"\x08":
            try:
                b = subprocess.run([achar("ffmpeg") or "ffmpeg", "-loglevel", "error", "-i", arq, "-frames:v", "1", "-pix_fmt", "rgba", "-c:v", "png", "-f", "image2pipe", "-"],
                                   capture_output=True, timeout=60, stdin=subprocess.DEVNULL).stdout
            except (OSError, subprocess.SubprocessError):
                return None
        return formatos.quadrado(b) if b[:4] == b"\x89PNG" and min(formatos.medida_png(b)) >= 32 else None

    # ── mídia ──

    def r_comum(self, alvo, ident, prof):
        tipo = ident.get("midia")
        if tipo in ABERTAS or tipo == "imagem" and self.destino in ("pdf", "txt", "docx"):
            d = self.destino or next((d["id"] for d in destinos.listar(ident, alvo, self.cerebro)), None)
            return self.tirar_imagens(alvo, ident) if d == "recursos" else self.converter_aberto(alvo, ident, d)
        if "GIF" in ident["nome"] and self.destino in ("mp4", "webm") or ident["nome"] == "GIF animado" and self.destino is None:
            tipo = "video"
        alvos = [d for d, (t, _, _) in MIDIA.items() if (d == self.destino if self.destino else t == tipo and not alvo.lower().endswith("." + d))]
        if tipo == "video" and self.destino and MIDIA[self.destino][0] == "som":
            tipo = "som"
        if tipo in ("som", "video") and self.destino is None:
            ficha = os.path.join(self.saida, "ficha.txt")
            self.externa("mediainfo", "Ficha técnica (MediaInfo)", ["mediainfo", "--LogFile=" + ficha, alvo], precisa=["mediainfo"], principal=False,
                         sucesso=lambda: os.path.isfile(ficha) and os.path.getsize(ficha) > 40)
        if not tipo:
            self.estrutura(alvo)
        if not tipo or not alvos:
            return self.proximo("É um formato aberto: abre direto no celular.")
        if self.destino is None:
            alvos = alvos[:1]
        for d in alvos:
            if MIDIA[d][0] != tipo:
                self.manual(f"{ident['nome']} não vira {d.upper()}.")
                continue
            self.converter_midia(alvo, d)
        return None

    def lote(self, pasta):
        """Converte toda a mídia de PASTA para o destino pedido."""
        d = self.destino
        tipo, opcoes, _ = MIDIA[d]
        exts = MIDIAS[tipo] + (MIDIAS["video"] if tipo == "som" else ())
        arqs = [n for n in nomes_da_pasta(pasta) if n.lower().endswith(exts)]

        def converter(log):
            if not arqs:
                raise Falha(f"não há o que passar para {d.upper()} aí dentro")

            def um(n):
                dest = seguro(self.dir("convertido"), os.path.splitext(n)[0] + "." + d)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                r = subprocess.run([achar("ffmpeg"), "-y", "-hide_banner", "-nostdin", "-loglevel", "error", "-i", os.path.join(pasta, n), *opcoes, dest],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=7200)
                if r.returncode == 0 and os.path.isfile(dest) and os.path.getsize(dest) > 40:
                    return None
                if os.path.exists(dest):
                    os.remove(dest)
                return f"== {n}\n{r.stdout.decode(errors='replace')}\n"
            with open(log, "a") as g, concurrent.futures.ThreadPoolExecutor(self.fios()) as ex:
                ruins = [t for t in ex.map(um, arqs) if t]
                g.writelines(ruins)
            if len(ruins) == len(arqs):
                raise Falha("o ffmpeg não converteu nenhum: " + ruins[0].strip().split("\n")[-1][:200])
            return f"{len(arqs) - len(ruins)} de {len(arqs)} arquivos em convertido/"
        if self.interna("lote", f"Converter tudo para {d.upper()} (ffmpeg)", converter, saida="convertido", principal=True, precisa=["ffmpeg"], com_log=True):
            self.rendeu(d, "convertido")

    def converter_midia(self, alvo, d):
        dest = os.path.join(self.dir("pronto"), self.nome_base() + "." + d)
        (tipo, recodificar, trocar), dentro = MIDIA[d], codecs(alvo)
        if tipo == "som" and dentro and "audio" not in dentro:
            def procurar():
                raise Falha("este vídeo não tem som")
            return self.interna("som", "Procurar o som do vídeo", procurar, principal=True)
        cabe = CABEM.get(d) if dentro else None  # sem saber o que há dentro, tenta
        trocar = trocar if cabe is None or all(c in cabe for t in (("audio",) if tipo == "som" else ("video", "audio")) for c in dentro.get(t, ())) else None

        def ffmpeg(opcoes, nome):
            return self.externa(nome, f"Converter para {d.upper()} (ffmpeg)", ["ffmpeg", "-y", "-hide_banner", "-nostdin", "-i", alvo, *opcoes, dest], precisa=["ffmpeg"],
                                sucesso=lambda: self.etapas[-1].rc == 0 and os.path.getsize(dest) > 100, resumo_ok=lambda: tamanho_legivel(os.path.getsize(dest)))
        def magick():
            return self.externa("magick", f"Converter para {d.upper()} (ImageMagick)", ["magick", alvo, "-auto-orient", "-flatten", dest], precisa=["magick"],
                                sucesso=lambda: self.etapas[-1].rc == 0 and os.path.getsize(dest) > 100, resumo_ok=lambda: tamanho_legivel(os.path.getsize(dest)))
        if self.resolver("midia-" + d, [
                Rota("trocar", "só trocar o recipiente, sem perder qualidade", lambda: ffmpeg(trocar, "ffmpeg-copia"), 0.5, serve=bool(trocar)),
                Rota("recodificar", "recodificar", lambda: ffmpeg(recodificar, "ffmpeg"), 0, {"entrada": 1, "versao": 1, "interno": 1}),
                Rota("magick", "o ImageMagick", magick, 1 if os.path.splitext(alvo)[1].lower()[1:] in RAW else -1, {"entrada": 1, "versao": 1, "interno": 1},
                     serve=tipo == "imagem")]):
            self.saiu(d, dest)


def codecs(alvo):
    """O que há num som ou vídeo: {"video": [codecs], "audio": [codecs]}; None se não dá para saber."""
    programa = achar("ffprobe")
    if not programa:
        return None
    r = subprocess.run([programa, "-v", "error", "-show_entries", "stream=codec_type,codec_name:stream_disposition=attached_pic", "-of", "json", alvo],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=120)
    achei = {}
    for s in json.loads(r.stdout or b"{}").get("streams", ()):
        if not s.get("disposition", {}).get("attached_pic"):  # a capa do disco não é vídeo
            achei.setdefault(s.get("codec_type"), []).append(s.get("codec_name"))
    return achei or None


def nome_do_site(titulo, host):
    """O nome curto de um site: a parte do título que lembra o endereço dele, ou a primeira."""
    def limpo(t):
        return re.sub(r"[\W_]", "", t).lower()
    partes = [p.strip() for p in re.split(r"\s+[|–—·•:»-]+\s+|:\s+", titulo) if p.strip()]
    chave = limpo(max(host.split(".")[:-1] or [host], key=len))
    nome = ([p for p in partes if len(limpo(p)) > 2 and (chave in limpo(p) or limpo(p) in chave)] or partes or [host])[0]
    return nome if len(nome) <= 40 else host


def ler_bytes(c, limite=-1):
    with open(c, "rb") as f:
        return f.read(limite)


def apks_de(raiz):
    return [os.path.join(r, a) for r, _, fs in os.walk(raiz) if "/build/outputs/" in r for a in fs if a.endswith(".apk")]


def explicar_c(t):
    """O primeiro erro do compilador, em português."""
    for padrao, texto in ((r"'([^']+)' file not found", "falta o cabeçalho {}"), (r"undefined symbol: (\S+)", "a função {} não está em nenhum arquivo do projeto"),
                          (r"duplicate symbol: (\S+)", "{} está definida em mais de um arquivo"), (r"use of undeclared identifier '([^']+)'", "{} não foi declarado"),
                          (r"unknown type name '([^']+)'", "o tipo {} não existe aqui")):
        m = re.search(padrao, t)
        if m:
            return texto.format(m[1])
    m = re.search(r"error: (.+)", t)
    return m[1][:160] if m else "veja o log"


def universal(caminhos, dest):
    """Um Mach-O universal com os programas de cada processador."""
    partes, o = [], 1 << 14
    for c in caminhos:
        b = ler_bytes(c)
        cpu, sub = struct.unpack_from("<Ii", b, 4)
        partes.append((cpu, sub & 0xFFFFFFFF, o, b))
        o += len(b) + (-len(b) % (1 << 14))
    with open(dest, "wb") as f:
        f.write(struct.pack(">II", 0xCAFEBABE, len(partes)))
        for cpu, sub, p, b in partes:
            f.write(struct.pack(">IIIII", cpu, sub, p, len(b), 14))
        for _, _, p, b in partes:
            f.write(b"\0" * (p - f.tell()) + b)


def medir_pagina(raiz):
    """Nota de uma pasta de página: quantos arquivos ela pede e não tem."""
    faltam, fora, vistos = set(), 0, set()
    fila = ["index.html"]
    while fila:
        rel = fila.pop()
        if rel in vistos:
            continue
        vistos.add(rel)
        c = os.path.join(raiz, rel)
        if not os.path.isfile(c):
            faltam.add(rel)
            continue
        if not rel.lower().endswith((".html", ".htm", ".css")):
            continue
        t = ler_bytes(c).decode("utf-8", "replace")
        for r in re.findall(r"""(?:src|href)\s*=\s*["']([^"'#?]+)|url\(\s*["']?([^"')#?]+)""", t):
            u = r[0] or r[1]
            if re.match(r"(https?:)?//", u):
                fora += 1
            elif not re.match(r"[a-z]+:", u):
                if re.search(r"\.(ts|tsx|jsx|vue|svelte)$", u):
                    raise provas.Reprovado("ainda precisa ser montada (npm run build)")
                v = os.path.normpath(u.lstrip("/") if u.startswith("/") else os.path.join(os.path.dirname(rel), u))
                if not v.startswith("..") and not os.path.isdir(os.path.join(raiz, v)):
                    fila.append(v)
    return -100 * len(faltam) - fora, f"{len(vistos) - len(faltam)} arquivos, {len(faltam)} faltando"


# ─── projeto do Xcode ───────────────────────────────────────────────────────

SWIFT = """\
import SwiftUI
import WebKit

@main
struct Aplicativo: App {
    var body: some Scene {
        WindowGroup { Pagina().ignoresSafeArea().statusBarHidden() }
    }
}

struct Pagina: UIViewRepresentable {
    func makeUIView(context: Context) -> WKWebView {
        let c = WKWebViewConfiguration()
        c.setURLSchemeHandler(Arquivos(), forURLScheme: "jogo")
        c.allowsInlineMediaPlayback = true
        c.mediaTypesRequiringUserActionForPlayback = []
        let v = WKWebView(frame: .zero, configuration: c)
        v.scrollView.bounces = false
        v.isOpaque = false
        v.backgroundColor = .black
        v.load(URLRequest(url: URL(string: "jogo://local/INICIO")!))
        return v
    }
    func updateUIView(_ v: WKWebView, context: Context) {}
}

/// Entrega a pasta www por um endereço próprio: assim fetch e WebAssembly funcionam.
final class Arquivos: NSObject, WKURLSchemeHandler {
    private let raiz = Bundle.main.bundleURL.appendingPathComponent("www").standardizedFileURL
    private let tipos = ["html": "text/html", "js": "text/javascript", "mjs": "text/javascript", "css": "text/css", "json": "application/json",
                         "wasm": "application/wasm", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
                         "webp": "image/webp", "svg": "image/svg+xml", "mp3": "audio/mpeg", "ogg": "audio/ogg", "wav": "audio/wav", "m4a": "audio/mp4", "mp4": "video/mp4"]

    func webView(_ v: WKWebView, start tarefa: WKURLSchemeTask) {
        guard let url = tarefa.request.url else { return }
        var arquivo = raiz.appendingPathComponent(url.path.isEmpty || url.path == "/" ? "/INICIO" : url.path).standardizedFileURL
        var pasta: ObjCBool = false
        if FileManager.default.fileExists(atPath: arquivo.path, isDirectory: &pasta), pasta.boolValue {
            arquivo.appendPathComponent("index.html")
        }
        var codigo = 200
        if !FileManager.default.fileExists(atPath: arquivo.path) {
            arquivo = raiz.appendingPathComponent("404.html")
            codigo = 404
        }
        guard arquivo.path.hasPrefix(raiz.path), let dados = try? Data(contentsOf: arquivo) else {
            tarefa.didFailWithError(URLError(.fileDoesNotExist))
            return
        }
        let tipo = tipos[arquivo.pathExtension.lowercased()] ?? "application/octet-stream"
        tarefa.didReceive(HTTPURLResponse(url: url, statusCode: codigo, httpVersion: "HTTP/1.1",
                                          headerFields: ["Content-Type": tipo, "Content-Length": String(dados.count)])!)
        tarefa.didReceive(dados)
        tarefa.didFinish()
    }
    func webView(_ v: WKWebView, stop tarefa: WKURLSchemeTask) {}
}
"""
PBXPROJ = """\
// !$*UTF8*$!
{
	archiveVersion = 1;
	classes = {};
	objectVersion = 56;
	objects = {
		A00000000000000000000001 = {isa = PBXProject; attributes = {LastUpgradeCheck = 1600;}; buildConfigurationList = A00000000000000000000010; compatibilityVersion = "Xcode 14.0"; developmentRegion = "pt-BR"; hasScannedForEncodings = 0; knownRegions = ("pt-BR", Base); mainGroup = A00000000000000000000002; productRefGroup = A00000000000000000000003; projectDirPath = ""; projectRoot = ""; targets = (A00000000000000000000004);};
		A00000000000000000000002 = {isa = PBXGroup; children = (A00000000000000000000005, A00000000000000000000006, A00000000000000000000003); sourceTree = "<group>";};
		A00000000000000000000003 = {isa = PBXGroup; children = (A00000000000000000000007); name = Products; sourceTree = "<group>";};
		A00000000000000000000004 = {isa = PBXNativeTarget; buildConfigurationList = A00000000000000000000011; buildPhases = (A00000000000000000000008, A00000000000000000000009); buildRules = (); dependencies = (); name = App; productName = App; productReference = A00000000000000000000007; productType = "com.apple.product-type.application";};
		A00000000000000000000005 = {isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = App.swift; sourceTree = "<group>";};
		A00000000000000000000006 = {isa = PBXFileReference; lastKnownFileType = folder; path = www; sourceTree = "<group>";};
		A00000000000000000000007 = {isa = PBXFileReference; explicitFileType = wrapper.application; includeInIndex = 0; path = App.app; sourceTree = BUILT_PRODUCTS_DIR;};
		A00000000000000000000008 = {isa = PBXSourcesBuildPhase; buildActionMask = 2147483647; files = (A00000000000000000000012); runOnlyForDeploymentPostprocessing = 0;};
		A00000000000000000000009 = {isa = PBXResourcesBuildPhase; buildActionMask = 2147483647; files = (A00000000000000000000013); runOnlyForDeploymentPostprocessing = 0;};
		A00000000000000000000010 = {isa = XCConfigurationList; buildConfigurations = (A00000000000000000000014, A00000000000000000000015); defaultConfigurationIsVisible = 0; defaultConfigurationName = Release;};
		A00000000000000000000011 = {isa = XCConfigurationList; buildConfigurations = (A00000000000000000000016, A00000000000000000000017); defaultConfigurationIsVisible = 0; defaultConfigurationName = Release;};
		A00000000000000000000012 = {isa = PBXBuildFile; fileRef = A00000000000000000000005;};
		A00000000000000000000013 = {isa = PBXBuildFile; fileRef = A00000000000000000000006;};
		A00000000000000000000014 = {isa = XCBuildConfiguration; buildSettings = {IPHONEOS_DEPLOYMENT_TARGET = 16.0; ONLY_ACTIVE_ARCH = YES; SDKROOT = iphoneos; SWIFT_OPTIMIZATION_LEVEL = "-Onone";}; name = Debug;};
		A00000000000000000000015 = {isa = XCBuildConfiguration; buildSettings = {IPHONEOS_DEPLOYMENT_TARGET = 16.0; SDKROOT = iphoneos; SWIFT_COMPILATION_MODE = wholemodule;}; name = Release;};
		A00000000000000000000016 = {isa = XCBuildConfiguration; buildSettings = {AJUSTES}; name = Debug;};
		A00000000000000000000017 = {isa = XCBuildConfiguration; buildSettings = {AJUSTES}; name = Release;};
	};
	rootObject = A00000000000000000000001;
}
"""


def projeto_ios(jogo, nome):
    """Os arquivos de um projeto do Xcode que mostra a página de www/ em tela cheia."""
    ori = {jogos.PAISAGEM: "UIInterfaceOrientationLandscapeLeft UIInterfaceOrientationLandscapeRight", jogos.RETRATO: "UIInterfaceOrientationPortrait"}.get(
        jogo.orientacao, "UIInterfaceOrientationPortrait UIInterfaceOrientationLandscapeLeft UIInterfaceOrientationLandscapeRight")
    rotulo = json.dumps(jogo.nome, ensure_ascii=False)
    pacote = jogos.pacote_de(jogo.nome).replace("_", "-")
    ajustes = (f'CODE_SIGN_STYLE = Automatic; CURRENT_PROJECT_VERSION = 1; GENERATE_INFOPLIST_FILE = YES; INFOPLIST_KEY_CFBundleDisplayName = {rotulo}; '
               f'INFOPLIST_KEY_UILaunchScreen_Generation = YES; INFOPLIST_KEY_UISupportedInterfaceOrientations = "{ori}"; '
               f'INFOPLIST_KEY_UISupportedInterfaceOrientations_iPad = "{ori}"; MARKETING_VERSION = 1.0; PRODUCT_BUNDLE_IDENTIFIER = "{pacote}"; '
               'PRODUCT_NAME = "$(TARGET_NAME)"; SWIFT_VERSION = 5.0; TARGETED_DEVICE_FAMILY = "1,2";')
    codigo = SWIFT.replace("INICIO", "index.html" if jogo.motor in ("swf", "director") else jogo.inicio or "index.html")
    if jogo.site:  # um site rola, volta com o dedo e deixa a barra do aparelho à vista
        codigo = codigo.replace(".ignoresSafeArea().statusBarHidden()", ".ignoresSafeArea(edges: .bottom)").replace(
            "v.scrollView.bounces = false", "v.allowsBackForwardNavigationGestures = true").replace("v.isOpaque = false", "v.isOpaque = true").replace(".black", ".systemBackground")
    return [(f"{nome}/App.swift", codigo.encode(), False),
            (f"{nome}/App.xcodeproj/project.pbxproj", PBXPROJ.replace("AJUSTES", ajustes).encode(), False)]


__all__ = ["Fontes", "ProjetoC", "seguro"]
