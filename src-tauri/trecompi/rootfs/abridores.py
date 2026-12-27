"""As receitas que usam os abridores de fora: RPG Maker XP/VX/VX Ace, .jar de celular antigo, Lua compilada, HashLink, Director, visual novel,
instaladores de Windows, UPX, WebAssembly e PS2."""

import json
import os
import re
import shutil
import struct
import subprocess

import formatos
import jogos
from antigos import RGSS_DADOS, Marshal, para_json, rgss_indice, rgss_ler, rgss_scripts
from formatos import seguro
from identidade import INNO, nomes_da_pasta
from nucleo import Falha, achar, contar_arquivos, tem_arquivos


def _ler(c, n=-1):
    with open(c, "rb") as f:
        return f.read(n)


def e_instalador(c):
    """Um instalador que tem abridor próprio: Inno Setup ou InstallShield."""
    if not os.path.isfile(c):
        return False
    cab = _ler(c, 4 << 20)
    return cab[:4] == b"ISc(" or cab[:2] == b"MZ" and bool(INNO.search(cab))


def _gravar(pasta, nome, dados):
    dest = seguro(pasta, nome)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(dados)
    return dest


NOTAS = os.environ.get("MOTOR_NOTAS", "/opt/bench/notas")
NOTA_DO_MOTOR = {"unity": "unity", "unity_il2cpp": "unity", "unity_mono": "unity", "unreal": "unreal", "godot": "godot", "xamarin": "dotnet-xna"}


class Abridores:
    def notas(self):
        """Põe junto do resultado o que já se sabe deste motor e deste jogo."""
        if self.destino not in (None, "codigo", "recursos", "projeto") or not os.path.isfile(os.path.join(NOTAS, "index.json")):
            return
        motor = NOTA_DO_MOTOR.get(self.ident["motor_jogo"]) or {"pe_dotnet": "dotnet-xna", "unreal_pak": "unreal", "unreal_pkg": "unreal"}.get(self.ident["tipo"])

        def limpo(t):
            return re.sub(r"[^a-z0-9]+", "", str(t).lower())
        nome = limpo(re.sub(r"(?i)[ _.-]*(v?\d+(\.\d+)+.*|windows|win(32|64)?|pc|portable|setup)$", "", os.path.splitext(os.path.basename(self.alvo))[0]))
        with open(os.path.join(NOTAS, "index.json"), encoding="utf-8") as f:
            do_jogo = [x["path"] for x in json.load(f) if len(nome) > 3 and nome in map(limpo, [x.get("game"), *(x.get("games_also") or [])])]
        quais = ([f"motores/{motor}.md"] if motor else []) + do_jogo[:12]

        def copiar():
            for n in quais:
                _gravar(self.dir("notas"), n.replace("/", "-"), _ler(os.path.join(NOTAS, n)))
            return f"{len(quais)} em notas/, em inglês" + (f": {len(do_jogo)} deste jogo" if do_jogo else "")
        if quais and self.interna("notas", "O que já se sabe deste motor" + (" e deste jogo" if do_jogo else ""), copiar, saida="notas"):
            self.proximo("notas/ traz o que outras pessoas já descobriram sobre abrir e mexer neste motor" + (" e neste jogo" if do_jogo else "") + ".")

    def r_j2me(self, alvo, ident, prof):
        if self.quer("codigo", "recursos"):
            self.java(alvo, "Código Java (jadx)", recursos=True)
            self.rendeu("recursos", "java/resources")
        self.jogo_em_apk(alvo)

    # ── RPG Maker XP/VX/VX Ace ──

    def r_rgss(self, alvo, ident, prof):
        """Um .rgssad/.rgss2a/.rgss3a sozinho."""
        if self.destino == "traduz":
            return self.traduzir_pasta(os.path.dirname(os.path.abspath(alvo)))
        self.abrir_rgss([alvo], os.path.dirname(os.path.abspath(alvo)))
        if self.quer("apk"):
            self.proximo("Para o APK, rode a mesa na pasta inteira do jogo (ou num .zip dela), com o Game.exe junto.")

    def abrir_rgss(self, pacotes, raiz):
        out = self.dir("rpgmaker")

        def abrir():
            n = 0
            for p in pacotes:
                b = _ler(p)
                for nome, onde in rgss_indice(b).items():
                    _gravar(out, nome, rgss_ler(b, onde))
                    n += 1
            return f"{n} arquivos em {self.rel(out)}/"
        if pacotes and self.quer("recursos", "codigo", "projeto") and self.interna("rgss", "Abrir o pacote do RPG Maker", abrir, saida=out, principal=True):
            self.rendeu("recursos", "rpgmaker")
        base = out if pacotes else raiz

        def scripts():
            r = 0
            for n in nomes_da_pasta(base):
                if not RGSS_DADOS.search("/" + n):
                    continue
                with open(os.path.join(base, n), "rb") as f:
                    b = f.read()
                tronco = os.path.splitext(os.path.basename(n))[0]
                if tronco.lower() == "scripts":
                    for i, (nome, fonte) in enumerate(rgss_scripts(b)):
                        if fonte.strip():
                            _gravar(self.dir("codigo"), f"scripts/{i:03} {re.sub(r'[^\w .()-]+', '_', nome).strip() or 'sem nome'}.rb", fonte)
                            r += 1
                else:
                    try:
                        d = para_json(Marshal(b).ler())
                    except (formatos.Erro, ValueError, IndexError, struct.error):
                        continue
                    _gravar(self.dir("codigo"), f"dados/{tronco}.json", json.dumps(d, ensure_ascii=False, indent=1).encode())
                    r += 1
            if not r:
                raise Falha("não achei scripts nem dados do RPG Maker")
            return f"{r} arquivos: scripts em Ruby e dados em JSON"
        if self.quer("codigo") and self.interna("rgss-codigo", "Scripts em Ruby e dados legíveis", scripts, saida=self.dir("codigo"), principal=True):
            self.rendeu("codigo", "codigo")

    def pasta_rgss(self, pasta, por):
        """Uma pasta de jogo do RPG Maker XP/VX/VX Ace. O APK sai pelo Windows de dentro dele."""
        self.abrir_rgss(por.get("rgss", []), pasta)
        if self.quer("apk"):
            if "exe" not in por:
                self.manual("Para o APK, a pasta precisa do Game.exe do jogo.")
            else:
                ini = next((os.path.join(pasta, n) for n in nomes_da_pasta(pasta) if n.lower().rsplit("/", 1)[-1] == "game.ini"), None)
                if ini:
                    with open(ini, "rb") as f:
                        m = re.search(rb"^RTP1?=[ \t]*([^\r\n]+)", f.read(1 << 16), re.M | re.I)
                    if m and m[1].strip():
                        self.proximo(f"O jogo usa o RTP {m[1].decode('latin-1').strip()} do RPG Maker (imagens e sons padrão). Se faltar algo, copie as pastas "
                                     "Graphics e Audio do RTP para dentro da pasta do jogo e rode de novo.")

    # ── Lua, HashLink, Director, visual novel ──

    def r_lua(self, alvo, ident, prof):
        self.lua_compilada([alvo])

    def lua_da_pasta(self, pasta):
        """O que já vem compilado entre os scripts Lua de PASTA."""
        if self.quer("codigo"):
            arqs = [os.path.join(pasta, n) for n in nomes_da_pasta(pasta) if n.lower().endswith((".lua", ".luac", ".luajit", ".ljbc", ".bytes"))]
            arqs = [a for a in arqs if _ler(a, 3) in (b"\x1bLJ", b"\x1bLu")]
            if arqs:
                self.lua_compilada(arqs, pasta)

    def lua_compilada(self, arqs, base=None):
        """Bytecode de Lua de volta a código: o ljd abre LuaJIT e o unluac, a Lua comum."""
        if not self.quer("codigo"):
            return
        out = self.dir("lua")

        def f(log):
            certos, erros = 0, 0
            with open(log, "ab") as reg:
                for a in arqs:
                    rel = os.path.splitext(os.path.relpath(a, base) if base else os.path.basename(a))[0] + ".lua"
                    dest = seguro(out, rel.replace(os.sep, "/"))
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    with open(a, "rb") as x:
                        jit = x.read(3) == b"\x1bLJ"
                    if jit:
                        with open(a, "rb") as x:
                            sol = _gravar(self.soltar("lua"), "a.luac", x.read())
                        r = subprocess.run([achar("ljd"), sol, os.path.dirname(dest)], stdout=reg, stderr=reg, stdin=subprocess.DEVNULL, timeout=600)
                        feito = os.path.join(os.path.dirname(dest), "a.lua")
                        ok = r.returncode == 0 and os.path.isfile(feito)
                        if ok:
                            os.replace(feito, dest)
                    else:
                        r = subprocess.run([achar("unluac"), a], stdout=subprocess.PIPE, stderr=reg, stdin=subprocess.DEVNULL, timeout=600)
                        ok = r.returncode == 0 and r.stdout.strip()
                        if ok:
                            with open(dest, "wb") as x:
                                x.write(r.stdout)
                    certos, erros = certos + bool(ok), erros + (not ok)
            if not certos:
                raise Falha("nenhum script abriu: o jogo pode usar uma Lua modificada")
            return f"{certos} scripts legíveis em lua/" + (f"; {erros} não abriram" if erros else "")
        if self.interna("lua", "Código Lua legível", f, saida=out, principal=True, precisa=["ljd", "unluac"], com_log=True):
            self.rendeu("codigo", "lua")

    def r_hashlink(self, alvo, ident, prof):
        """As classes de um jogo em Haxe (HashLink)."""
        if not self.quer("codigo"):
            return
        out = self.dir("haxe")

        def f(log):
            def hlbc(*ordens):
                with open(log, "ab") as reg:
                    r = subprocess.run([achar("hlbc"), alvo], input="\n".join((*ordens, "exit", "")).encode(), stdout=subprocess.PIPE, stderr=reg, timeout=3600)
                return r.stdout.decode("utf-8", "replace")
            m = re.search(r"ntypes:\s*(\d+)", hlbc("info"))
            if not m:
                raise Falha("o hlbc não abriu este bytecode")
            n = 0
            total = int(m[1])
            for ini in range(0, total, 400):  # aos poucos: uma classe que derruba o programa não leva as outras
                for pedaco in re.split(r"^(?:> )?Dumping type@", hlbc(*(f"decompt {i}" for i in range(ini, min(total, ini + 400)))), flags=re.M)[1:]:
                    cab, _, corpo = pedaco.partition("\n")
                    nome = re.sub(r"[^\w.$]", "_", cab.split(" : ", 1)[-1].strip()).lstrip("$")
                    corpo = re.split(r"^> ", corpo, maxsplit=1, flags=re.M)[0].strip()
                    if corpo and nome and not nome.startswith(("hl.", "haxe.")):
                        c = seguro(out, nome.replace(".", "/") + ".hx")
                        os.makedirs(os.path.dirname(c), exist_ok=True)
                        with open(c, "a", encoding="utf-8") as x:
                            x.write(corpo + "\n")
                        n += 1
            if not n:
                raise Falha("o hlbc não tirou nenhuma classe")
            return f"{n} classes em haxe/ (aproximadas: o compilador apagou parte dos nomes)"
        if self.interna("hlbc", "Classes em Haxe (hlbc)", f, saida=out, principal=True, precisa=["hlbc"], com_log=True):
            self.rendeu("codigo", "haxe")

    def r_director(self, alvo, ident, prof):
        self.abrir_director(alvo)
        if jogos.filme_director(alvo):
            self.jogo_em_apk(alvo)

    def abrir_director(self, alvo):
        out = self.dir("director")
        if self.quer("codigo", "projeto", "recursos") and self.externa(
                "projectorrays", "Filme do Director aberto, com os scripts Lingo", ["projectorrays", "decompile", alvo, "-o", os.path.join(out, self.nome_base() + ".dir"), "--dump-scripts"],
                precisa=["projectorrays"], saida=out, cwd=out, sucesso=lambda: tem_arquivos(out), resumo_ok=lambda: f"{contar_arquivos(out)} arquivos em director/"):
            for d in ("codigo", "projeto", "recursos"):
                self.rendeu(d, "director")

    def r_novela(self, alvo, ident, prof):
        """Um pacote de visual novel (.xp3 e parentes)."""
        out = self.dir("novela")
        if self.quer("recursos", "codigo") and self.externa(
                "msg-tool", "Abrir o pacote da visual novel (msg-tool)", ["msg-tool", "unpack", alvo, out], precisa=["msg-tool"], saida=out,
                sucesso=lambda: tem_arquivos(out), resumo_ok=lambda: f"{contar_arquivos(out)} arquivos em novela/"):
            self.rendeu("recursos", "novela")
            self.rendeu("codigo", "novela")

    # ── instaladores, UPX, WebAssembly e PS2 ──

    def instalador_aberto(self, alvo, pasta):
        """Os arquivos de um instalador Inno Setup ou InstallShield, sem rodar o instalador."""
        def f(log):
            shutil.rmtree(pasta, ignore_errors=True)
            os.makedirs(pasta)
            self.ultimo_instalador = pasta
            ordem = [achar("unshield"), "-d", pasta, "x", alvo] if alvo.lower().endswith((".cab", ".hdr")) else [achar("innoextract"), "-e", "-s", "-d", pasta, alvo]
            with open(log, "ab") as reg:
                r = subprocess.run(ordem, stdout=reg, stderr=reg, stdin=subprocess.DEVNULL)
            app = os.path.join(pasta, "app")
            if r.returncode or not tem_arquivos(pasta):
                raise Falha(f"o {os.path.basename(ordem[0])} não abriu este instalador (saída {r.returncode})")
            if os.path.isdir(app) and len(os.listdir(pasta)) == 1:  # o que ele poria em Arquivos de Programas
                for n in os.listdir(app):
                    os.rename(os.path.join(app, n), os.path.join(pasta, ".." + n if n == "app" else n))
                os.rmdir(app)
            return f"{contar_arquivos(pasta)} arquivos em {self.rel(pasta)}/"
        return self.interna("instalador", "Tirar os arquivos do instalador", f, saida=pasta, principal=True, com_log=True,
                            precisa=["unshield" if alvo.lower().endswith((".cab", ".hdr")) else "innoextract"])

    def sem_upx(self, alvo):
        """ALVO sem a compressão do UPX, numa cópia; ou o próprio ALVO."""
        with open(alvo, "rb") as f:
            cab = f.read(4096)
        if b"UPX!" not in cab and b"UPX0" not in cab:
            return alvo
        dest = os.path.join(self.dir("sem-upx"), os.path.basename(alvo))

        def f(log):
            with open(log, "ab") as reg:
                r = subprocess.run([achar("upx"), "-d", "-f", "-o", dest, alvo], stdout=reg, stderr=reg, stdin=subprocess.DEVNULL, timeout=600)
            if r.returncode or not os.path.isfile(dest):
                raise Falha("o upx não descomprimiu (o programa pode ter sido mexido depois)")
            return f"{os.path.getsize(alvo)} → {os.path.getsize(dest)} bytes em {self.rel(dest)}"
        return dest if self.interna("upx", "Descomprimir o programa (UPX)", f, saida=dest, precisa=["upx"], com_log=True) else alvo

    def wasm_legivel(self, alvo):
        if not self.quer("codigo"):
            return
        out = self.dir("wasm")

        def f(log):
            feitos = []
            with open(log, "ab") as reg:
                for prog, ext in (("wasm-decompile", ".dcmp"), ("wasm2wat", ".wat")):
                    d = os.path.join(out, self.nome_base() + ext)
                    r = subprocess.run([achar(prog), "--enable-all", alvo, "-o", d], stdout=reg, stderr=reg, stdin=subprocess.DEVNULL, timeout=1800)
                    if r.returncode == 0 and os.path.isfile(d):
                        feitos.append(os.path.basename(d))
            if not feitos:
                raise Falha("o wabt não abriu este módulo")
            return " e ".join(feitos)
        if self.interna("wabt", "WebAssembly legível (wabt)", f, saida=out, principal=self.destino == "codigo", precisa=["wasm-decompile", "wasm2wat"], com_log=True):
            self.rendeu("codigo", "wasm")

    def roteiro_nscripter(self, jogo):
        def f():
            d = jogos.roteiro_ns(jogo.raiz).decode({"sjis": "cp932", "gbk": "gbk"}.get(jogo.codificacao, "utf-8"), "replace")
            _gravar(self.dir("roteiro"), "0.txt", d.encode())
            return f"{d.count(chr(10)) + 1} linhas em roteiro/0.txt"
        if self.quer("codigo") and self.interna("roteiro", "Roteiro do jogo NScripter em texto", f, saida="roteiro", principal=True):
            self.rendeu("codigo", "roteiro")

    def r_vpk(self, alvo, ident, prof):
        """Um .vpk da Valve: os arquivos dele, com os do Source 2 já convertidos."""
        out = self.dir("vpk")
        # O índice (_dir.vpk) é que sabe o que há nas partes numeradas.
        indice = re.sub(r"_\d{3}\.vpk$", "_dir.vpk", alvo)
        if self.quer("recursos") and self.externa(
                "source2viewer", "Abrir o pacote da Valve (Source 2 Viewer)", ["source2viewer", "-i", indice if os.path.isfile(indice) else alvo, "-o", out + os.sep, "-d", "--threads", self.fios, "-q"],
                precisa=["source2viewer"], saida=out, aceita_rc=True, sucesso=lambda: tem_arquivos(out), resumo_ok=lambda: f"{contar_arquivos(out)} arquivos em vpk/"):
            self.rendeu("recursos", "vpk")

    def r_gameboy(self, alvo, ident, prof):
        """Um jogo de Game Boy traduzido para C, com o motor de tela, som e controle junto."""
        out = self.dir("gameboy")
        if self.quer("codigo") and self.externa(
                "gbrecomp", "Traduzir o jogo de Game Boy para C (GB Recompiled)", ["gbrecomp", alvo, "-o", out], precisa=["gbrecomp"], saida=out,
                sucesso=lambda: os.path.isfile(os.path.join(out, "CMakeLists.txt")), resumo_ok=lambda: f"{contar_arquivos(out, '.c')} arquivos .c em gameboy/"):
            self.rendeu("codigo", "gameboy")
            self.proximo("Para rodar: cmake -G Ninja -S gameboy -B gameboy/b && ninja -C gameboy/b (pede o SDL2 de desenvolvimento).")

    def r_ps2(self, alvo, ident, prof):
        """Um programa de PS2 traduzido para C++ pelo PS2Recomp."""
        if not self.quer("codigo"):
            return
        out = self.dir("ps2")
        toml = os.path.join(out, "config.toml")
        if self.externa("ps2-analisar", "Achar as funções do programa de PS2", ["ps2_analyzer", alvo, toml], precisa=["ps2_analyzer"], saida=out,
                        sucesso=lambda: os.path.isfile(toml)) and \
                self.externa("ps2-recomp", "Traduzir o programa de PS2 para C++ (PS2Recomp)", ["ps2_recomp", toml], precisa=["ps2_recomp"], saida=out, cwd=out,
                             sucesso=lambda: contar_arquivos(out, ".cpp") > 0, resumo_ok=lambda: f"{contar_arquivos(out, '.cpp')} arquivos .cpp em ps2/"):
            self.rendeu("codigo", "ps2")
            self.proximo("O C++ de ps2/ é o começo de um port: falta ligar ao ps2xRuntime do PS2Recomp e completar o que o jogo pede do console.")
