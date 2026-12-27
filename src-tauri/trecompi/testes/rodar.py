"""Roda o motor de verdade em cada amostra e confere o que saiu.

uso: python3 rodar.py PASTA [filtro...]     PASTA recebe as amostras, as saídas e a memória do cérebro
Usa as ferramentas que achar no PATH; o caso que precisa de uma que não há é pulado, e isso aparece no fim.
"""

import concurrent.futures
import fcntl
import glob
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import time
import zipfile

import amostras
import clonagem
import escritorio
import legendas
import traducoes

MOTOR = os.path.join(amostras.ROOTFS, "motor.py")
PASTA = os.path.abspath(sys.argv[1])
AMBIENTE = {**os.environ, "MOTOR_CEREBRO": os.path.join(PASTA, "memoria"), "MOTOR_CHAVE": os.path.join(PASTA, "chave.json"), "MOTOR_SEM_ENV": "1"}
ARM = platform.machine() == "aarch64"
MODELOS = [n for d in (os.environ.get("MOTOR_MODELOS", "/opt/bench/modelos"), os.environ.get("MOTOR_MODELO_WINDOWS", "/opt/bench/windows")) if os.path.isdir(d) for n in os.listdir(d)]
# Com o modelo na bancada, o jogo de Windows sai em APK mesmo sem ninguém pedir.
JOGO_SOLTO = "semiautomatico" if any(n.startswith("windows-") for n in MODELOS) else "manual"


class Falhou(Exception):
    pass


def exigir(ok, porque):
    if not ok:
        raise Falhou(porque)


def executar(argv, entrada="", cwd=None, tempo=60):
    r = subprocess.run(argv, input=entrada.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, timeout=tempo)
    return r.returncode, r.stdout.decode(errors="replace")


def nomes(c):
    with zipfile.ZipFile(c) as z:
        return z.namelist()


# ── o que olhar em cada produto: recebem a pasta de saída, os prontos {tipo: caminho} e o relatório ──


def programa(entrada, espera, sufixo="-x86_64"):
    def f(saida, p, r):
        d = os.path.join(saida, "rodar")
        with zipfile.ZipFile(p["linux"]) as z:
            z.extractall(d)
        bins = [os.path.join(d, n) for n in os.listdir(d) if n.endswith("-arm64" if ARM else sufixo)]
        exigir(bins, f"não achei o programa em {os.listdir(d)}")
        os.chmod(bins[0], 0o755)
        rc, t = executar([bins[0]], entrada)
        exigir(espera in t, f"o programa saiu com {rc} e escreveu {t[-300:]!r}")
    return f


def teclado(teclas, espera):
    """Roda o programa num terminal de verdade e digita."""
    def f(saida, p, r):
        import pty
        import select
        d = os.path.join(saida, "rodar")
        with zipfile.ZipFile(p["linux"]) as z:
            z.extractall(d)
        c = next(os.path.join(d, n) for n in os.listdir(d) if n.endswith("-arm64" if ARM else "-x86_64"))
        os.chmod(c, 0o755)
        pid, fd = pty.fork()
        if not pid:
            os.environ["TERM"] = "xterm"
            os.execv(c, [c])
        t, fila, fim = b"", list(teclas), time.time() + 15
        while time.time() < fim:
            if select.select([fd], [], [], 0.15)[0]:
                try:
                    b = os.read(fd, 4096)
                except OSError:
                    break
                if not b:
                    break
                t += b
            elif fila:
                os.write(fd, fila.pop(0).encode())
        os.waitpid(pid, 0)
        exigir(espera.encode() in t, f"o programa escreveu {t[-300:]!r}")
    return f


def de_windows(exe, modo, quantos, visual=0):
    """O APK leva o jogo inteiro e diz à casca como abrir; o nome do pacote mudou até dentro dos programas; e o Visual C++
    que veio com o jogo vai para a pasta do Windows, na versão mais nova."""
    def f(saida, p, r):
        with zipfile.ZipFile(p["apk"]) as z:
            j = json.loads(z.read("assets/jogo.json"))
            dados = [n for n in z.namelist() if n.startswith("assets/jogo/")]
            velho = [n for n in z.namelist() if n.startswith("lib/") and b"/data/data/com.winlator" in z.read(n)]
            dlls = {n: z.read(n) for n in z.namelist() if n.startswith("assets/windows/")}
        exigir(j["exe"] == exe and j["modos"][0]["nome"] == modo and "assets/jogo/" + exe in dados, f"a casca recebeu {j}")
        exigir(len(dados) == quantos, f"foram {dados}")
        exigir(not velho, f"o nome antigo do pacote ficou em {velho}")
        exigir(len(dlls) == visual and bool(j.get("windows")) == bool(visual), f"do Visual C++ foram {list(dlls)}")
        exigir(all(amostras._larga("14.50.35719.0") in b for b in dlls.values()), "a versão do Visual C++ não é a mais nova")
    return f


def clonou(saida, p, r):
    """O clone tem outro pacote, também dentro do programa, e o nome das classes ficou."""
    sys.path.insert(0, amostras.ROOTFS)
    import apk
    with zipfile.ZipFile(p["clone"]) as z:
        m, lib, dex = apk.Manifesto(z.read("AndroidManifest.xml")), z.read("lib/arm64-v8a/libjogo.so"), z.read("classes.dex")
    novo = m.pacote.encode()
    exigir(len(novo) == 16 and novo != b"org.trecompi.web", f"o pacote ficou {novo}")
    exigir(b"\0/data/data/%b/files/a\0%b\0org.trecompi.web.Classe\0" % (novo, novo) in lib, f"no programa ficou {lib[-90:]}")
    # Textos trocados para longe na lista do DEX e trocados de volta: tem de dar o mesmo arquivo.
    import clone
    d = clone.Dex(dex)
    livres = [t for t in (d.bruto(i).decode("latin-1") for i in range(d.n)) if re.fullmatch(r"[a-z]\w*(\.\w+)+", t)][:5]
    exigir(livres, "o DEX da amostra não tem texto com jeito de nome")

    def trocar(b, de, para):
        nomes_ = type("Nomes", (), {"marcas": de, "__call__": lambda _, t: dict(zip(de, para)).get(t, t)})()
        e = clone.Dex(b)
        n = e.trocar(nomes_)
        exigir(n == len(de) and e.em_ordem(), f"trocou {n} de {len(de)}, em ordem: {e.em_ordem()}")
        return bytes(e.b)
    longe = ["~" + t[1:] for t in livres]
    exigir(trocar(trocar(dex, livres, longe), longe, livres) == dex, "a troca de ida e volta estragou o DEX")


def comando(tipo, argv, espera):
    def f(saida, p, r):
        rc, t = executar([a.replace("{}", p[tipo]) for a in argv])
        exigir(espera in t, f"saiu com {rc} e escreveu {t[-300:]!r}")
    return f


def rodar_sh(espera):
    def f(saida, p, r):
        d = os.path.join(saida, "rodar")
        with zipfile.ZipFile(p["linux"]) as z:
            z.extractall(d)
        rc, t = executar(["sh", os.path.join(d, "rodar.sh")])
        exigir(espera in t, f"saiu com {rc} e escreveu {t[-300:]!r}")
    return f


def tem(tipo, *dentro, sem=()):
    """O zip pronto do TIPO tem todos os nomes DENTRO (o começo basta) e nenhum de SEM."""
    def f(saida, p, r):
        ns = nomes(p[tipo])
        for d in dentro:
            exigir(any(n.startswith(d) for n in ns), f"falta {d} em {os.path.basename(p[tipo])}: {ns[:20]}")
        for s in sem:
            exigir(not any(s in n for n in ns), f"{s} não devia estar em {os.path.basename(p[tipo])}")
    return f


def pasta(*arquivos):
    def f(saida, p, r):
        for a in arquivos:
            exigir(os.path.exists(os.path.join(saida, a)), f"falta {a}")
    return f


def conteudo(arquivo, texto):
    def f(saida, p, r):
        with open(os.path.join(saida, arquivo), encoding="utf-8") as g:
            exigir(texto in g.read(), f"{arquivo} sem {texto!r}")
    return f


def etapa(ident, estado, texto=""):
    def f(saida, p, r):
        e = [e for e in r["etapas"] if e["id"] == ident]
        exigir(e and e[-1]["estado"] == estado and texto in e[-1]["resumo"], f"etapa {ident}: {[(x['estado'], x['resumo']) for x in e]}")
    return f


def junto(*fs):
    def f(*a):
        for g in fs:
            g(*a)
    return f


def manual(texto):
    def f(saida, p, r):
        exigir(any(texto in x["texto"] for x in r["proximos"]), f"faltou avisar {texto!r}: {[x['texto'] for x in r['proximos']]}")
    return f


def legendou(*nomes_, frase="seu país"):
    """Cada legenda de NOMES existe, no pronto ou no zip dele, e está em português do Brasil."""
    def f(saida, p, r):
        feitos = [os.path.join(saida, x["caminho"]) for x in r["pronto"]]
        for n in nomes_:
            if feitos[0].endswith(".zip"):
                with zipfile.ZipFile(feitos[0]) as z:
                    exigir(n in z.namelist(), f"falta {n}: {z.namelist()}")
                    t = z.read(n).decode()
            else:
                c = next((c for c in feitos if os.path.basename(c) == n), None)
                exigir(c, f"falta {n}: {feitos}")
                with open(c, encoding="utf-8") as g:
                    t = g.read()
            exigir(frase in t.replace("\n", " "), f"{n} sem {frase!r}: {t[:400]}")
    return f


def faixas(*linguas):
    """O vídeo pronto tem estas faixas de legenda dentro, nesta ordem."""
    def f(saida, p, r):
        v = next(os.path.join(saida, x["caminho"]) for x in r["pronto"] if ".legendado." in x["caminho"])
        _, t = executar(["ffprobe", "-v", "error", "-select_streams", "s", "-show_entries", "stream_tags=language", "-of", "csv=p=0", v])
        exigir(t.split() == list(linguas), f"faixas de {os.path.basename(v)}: {t.split()}")
    return f


def ficha(*dentro, sem=()):
    """O "Refazer do zero": a ficha diz DENTRO, nada do original (SEM) vaza para ela, e o projeto novo veio junto."""
    def f(saida, p, r):
        tem("limpa", "ficha/OBSERVAR.md", "ficha/REGRAS.md", "projeto/index.html", "projeto/base.js", "projeto/limpa.json")(saida, p, r)
        with open(os.path.join(saida, "ficha", "FICHA.md"), encoding="utf-8") as g:
            t = g.read()
        disse(*dentro, sem=sem)(r, t.split("\n", 1)[1])
    return f


APK = ("AndroidManifest.xml", "classes.dex")
CASOS = [  # amostra, destino pedido, resultado, conferência, ferramentas de que precisa
    ("ola.c", "linux", "automatico", programa("Ana\n2 3\n", "Oi, Ana! 2 + 3 = 5"), "zig"),
    ("ola.c", "windows", "automatico", None, "zig"),
    ("ola.c", "macos", "automatico", tem("macos", "ola", "compilacao.json"), "zig"),
    ("ola.c", "wasm", "automatico", None, "zig"),
    ("ola.c", "apk", "automatico", tem("apk", *APK, "assets/www/programa.js"), "zig"),
    ("conio.c", "linux", "automatico", teclado("ddaq", "fim em x=11"), "zig"),
    ("conio.c", "windows", "automatico", None, "zig"),
    ("conio.c", "web", "automatico", tem("web", "index.html", "programa.js"), "zig"),
    ("antigo.c", "linux", "automatico", programa("", "5\n8"), "zig"),
    ("turbo.cpp", "linux", "automatico", teclado("x", "total 6"), "zig"),
    ("turbo.cpp", "windows", "automatico", None, "zig"),
    ("placar.zip", "linux", "automatico", programa("", "melhor: ana com 7"), "zig"),
    ("placar.zip", "web", "automatico", tem("web", "index.html", "programa.js"), "zig"),
    ("janela.c", "windows", "automatico", None, "zig"),
    ("janela.c", "apk", "manual", manual("abre janelas do Windows"), "zig"),
    ("com-sdl.c", "linux", "manual", etapa("projeto", "falhou", "SDL"), "zig"),
    ("loja.zip", "jar", "automatico", comando("jar", ["java", "-jar", "{}"], "total 42"), "javac java"),
    ("Ola.java", None, "automatico", comando("jar", ["java", "-jar", "{}"], "ola java"), "javac java"),
    ("agenda.zip", "linux", "automatico", rodar_sh("contatos: 2"), ""),
    ("conta.py", "linux", "automatico", rodar_sh("42"), ""),
    ("site.zip", "apk", "automatico", tem("apk", *APK, "assets/www/index.html", "assets/www/js/jogo.js", sem=(".env",)), ""),
    ("site.zip", "web", "automatico", tem("web", "index.html", "img/bola.png", sem=(".env",)), ""),
    ("site.zip", "linux", "automatico", tem("linux", "abrir.sh", "www/index.html", sem=(".env",)), ""),
    ("site.zip", "ios", "automatico", tem("ios", "site/", sem=(".env",)), ""),
    ("site.tar.gz", "apk", "automatico", tem("apk", "assets/www/js/jogo.js"), ""),
    ("pasta-do-site", "apk", "automatico", tem("apk", "assets/www/js/jogo.js"), ""),
    ("site-react.zip", "web", "automatico", tem("web", "index.html", sem=("main.tsx",)), "npm"),
    ("site-react.zip", "apk", "semiautomatico", manual("precisa de internet"), "npm sem-rede"),
    ("site-com-dist.zip", "apk", "automatico", tem("apk", "assets/www/index.html", "assets/www/app.js", sem=("src/", "dist/")), ""),
    ("app.asar", "apk", "automatico", tem("apk", "assets/www/js/jogo.js"), ""),
    ("rpgmaker-mv.zip", "apk", "automatico", tem("apk", "assets/www/js/rpg_core.js"), ""),
    ("jogo.love", "apk", "automatico", tem("apk", "assets/main.lua", "assets/conf.lua", sem=("assets/game.love", "assets/a/main.lua")), "@love"),
    ("jogo.love", "codigo", "automatico", None, ""),
    ("jogo.pck", "recursos", "automatico", None, ""),
    ("dados.rpa", "recursos", "automatico", None, ""),
    ("renpy-pc.zip", "apk", "automatico", tem("apk", "assets/x-game/x-script.rpyc"), "@renpy @sdk"),
    ("filme.swf", "apk", "automatico", tem("apk", "assets/www/"), "@ruffle"),
    ("filme.swf", "web", "automatico", None, "@ruffle"),
    ("Uma Cena", "apk", "automatico", tem("apk", *APK, "assets/www/jogo/0.txt", "assets/www/onsyuri.wasm"), "onscripter"),
    ("Uma Cena", "codigo", "automatico", conteudo("roteiro/0.txt", "funcionou"), ""),
    ("bola.gb", "codigo", "automatico", pasta("gameboy/CMakeLists.txt", "gameboy/runtime"), "gbrecomp"),
    ("pak01_dir.vpk", "recursos", "automatico", conteudo("vpk/cfg/jogo.txt", "vida 30"), "source2viewer"),
    ("filme.dcr", "apk", "automatico", tem("apk", *APK, "assets/www/filme.dcr", "assets/www/dirplayer-polyfill.js"), "dirplayer"),
    ("bola.jar", "apk", "automatico", tem("apk", *APK, "MIDLET-META-INF/MANIFEST.MF", "MIDLET-META-INF/tela", "MIDLET-RES/res/cor.bin", "classes5.dex", sem=(".class",)), "@j2me java"),
    ("bola.jar", None, "automatico", pasta("java/sources"), "@j2me java jadx"),
    ("porta-vxace.zip", "apk", "automatico", tem("apk", "assets/jogo/Game.rgss3a", "assets/jogo/Game.exe"), "@windows"),
    ("porta-vxace.zip", "codigo", "automatico", junto(conteudo("codigo/scripts/000 Scene_Title.rb", 'print "ola"'), conteudo("codigo/dados/Map001.json", "Someone locked it")), ""),
    ("porta-xp", None, "semiautomatico", junto(pasta("rpgmaker/Graphics/Pictures/Door_Picture.png"), manual("precisa do Game.exe")), ""),
    ("so-o-pacote.rgss3a", "recursos", "automatico", tem("recursos", "Graphics/Pictures/Door_Picture.png"), ""),
    ("porta-gdevelop.zip", "apk", "automatico", tem("apk", *APK, "assets/www/data.js", "assets/www/code0.js"), ""),
    ("porta-gdevelop.zip", "projeto", "automatico", conteudo("gdevelop/game.json", '"name": "A Porta"'), ""),
    ("vida51.luac", "codigo", "automatico", conteudo("lua/vida51.lua", "+"), "unluac ljd"),
    ("vidajit.lua", "codigo", "automatico", conteudo("lua/vidajit.lua", '"vidas"'), "unluac ljd"),
    ("compilado.love", "codigo", "automatico", conteudo("lua/main.lua", '"vidas"'), "unluac ljd"),
    ("vida.hl", "codigo", "automatico", conteudo("haxe/Test.hx", "vida de"), "hlbc"),
    ("cena.xp3", "recursos", "automatico", pasta("novela/bg/fundo.png"), "msg-tool"),
    ("soma.wasm", "codigo", "automatico", conteudo("wasm/soma.wat", "i32.add"), "wasm2wat wasm-decompile"),
    ("simples.apk", None, "automatico", tem("apk", *APK), "apktool aapt2 jadx"),
    ("simples.apk", "apk", "automatico", tem("apk", *APK, "assets/www/index.html"), "apktool aapt2"),
    ("simples.apk", "codigo", "automatico", None, "jadx"),
    ("simples.apk", "recursos", "automatico", pasta("apktool/res", "apktool/assets/www/index.html"), "apktool"),
    ("unreal.apk", "dumper7", "automatico", tem("dumper7", "classes2.dex", "lib/arm64-v8a/libDumper-7.so"), "@dumper7"),
    ("cordova.apk", "web", "automatico", tem("web", "index.html"), ""),
    ("godot.apk", "recursos", "automatico", None, ""),
    ("renpy.apk", "recursos", "automatico", pasta("renpy/game/script.rpy"), ""),
    ("love.apk", "codigo", "automatico", None, ""),
    ("dividido.xapk", "apk", "automatico", tem("apk", *APK), ""),
    ("codigo.dex", "codigo", "automatico", None, "jadx"),
    ("loja.aab", "apk", "automatico", tem("apk", *APK), "aapt2"),
    ("app.ipa", "recursos", "automatico", None, ""),
    ("ola.jar", "codigo", "automatico", None, "jadx"),
    ("modulo.pyc", "codigo", "automatico", None, "pycdc"),
    ("placar-pyinstaller", None, "automatico", pasta("python/placar.pyc", "python/modulos/regras.pyc", "python-codigo/modulos"), "pycdc pycdas"),
    ("cocos.apk", "codigo", "automatico", conteudo("cocos/src/main.lua", "vidas = 3"), "jadx"),
    ("xamarin.apk", "codigo", "automatico", pasta("dotnet/Jogo.dll"), "mcs ilspycmd jadx"),
    ("bola.png", "jpg", "automatico", None, "ffmpeg"),
    ("bola.png", "webp", "automatico", None, "ffmpeg"),
    ("apito.wav", "mp3", "automatico", None, "ffmpeg"),
    ("apito.wav", "ogg", "automatico", None, "ffmpeg"),
    ("apito.wav", "flac", "automatico", None, "ffmpeg"),
    ("apito.wav", "m4a", "automatico", None, "ffmpeg"),
    ("clipe.avi", "mp4", "automatico", None, "ffmpeg"),
    ("clipe.avi", "webm", "automatico", None, "ffmpeg"),
    ("clipe.avi", "mp3", "automatico", None, "ffmpeg"),
    ("clipe.avi", "gif", "automatico", None, "ffmpeg"),
    ("mudo.avi", "mp3", "falhou", etapa("som", "falhou", "não tem som"), "ffmpeg"),
    ("animado.gif", "mp4", "automatico", None, "ffmpeg"),
    ("animado.gif", None, "automatico", None, "ffmpeg"),
    ("fotos.zip", "jpg", "automatico", tem("jpg", "fotos/0.jpg"), "ffmpeg"),
    ("som.adx", None, "automatico", pasta("som/som.wav"), "ffmpeg vgmstream-cli"),
    ("som.adx", "mp3", "automatico", None, "ffmpeg vgmstream-cli"),
    ("som.adx", "wav", "automatico", None, "ffmpeg vgmstream-cli"),
    ("sons", None, "automatico", pasta("som/fase1.wav", "som/efeitos/pulo.wav"), "ffmpeg vgmstream-cli"),
    ("sons", "ogg", "automatico", None, "ffmpeg vgmstream-cli"),
    ("discurso.wav", "legenda", "automatico", legendou("discurso.pt-BR.srt"), "ffmpeg legendar"),
    ("discurso.mp4", "legenda", "automatico", junto(legendou("discurso.pt-BR.srt"), faixas("por", "eng")), "ffmpeg legendar"),
    ("jogo-falado", "legenda", "automatico", legendou("recursos/audio/posse.pt-BR.srt", "som/cena1.pt-BR.srt", "jogo-falado/vozes/solta.pt-BR.srt", "legendas.csv", "legendas.txt"),
     "ffmpeg legendar vgmstream-cli"),
    ("apito.wav", "legenda", "automatico", manual("nenhuma fala"), "ffmpeg legendar"),
    ("papel.pkg", "recursos", "automatico", pasta("papel-de-parede/materials/gota.png"), "repkg"),
    ("jogo.pak", "recursos", "automatico", pasta("unreal/arquivos/Jogo/Config/DefaultGame.ini"), "repak"),
    ("projeto-unreal", None, "manual", None, ""),
    ("projeto-unreal", "apk", "manual", manual("motor da Unreal"), ""),
    ("vaga1.sav", "recursos", "automatico", conteudo("save/vaga1.json", "30"), "uesave"),
    ("cifrado.pak", None, "manual", manual("chave AES"), "repak"),
    ("unreal-pc.zip", None, "automatico", pasta("unreal/arquivos/Jogo/Content/Textos/pt.txt"), "repak extrair"),
    ("unreal-obb.xapk", "recursos", "automatico", pasta("unreal/arquivos/Jogo/Config/DefaultGame.ini"), "repak apktool"),
    ("jogo.nsp", None, "manual", manual("seu próprio console"), ""),
    ("resources.gpak", "recursos", "automatico", conteudo("recursos/data/classes.gon", "vida 30"), ""),
    ("cortado.gpak", None, "manual", etapa("gpak", "falhou", "cortado"), ""),
    ("jogo-gpak", None, "semiautomatico", conteudo("recursos/data/classes.gon", "vida 30"), ""),
    ("roteador.img", "recursos", "automatico", pasta("extraido/etc/hostname"), "extrair"),
    ("captura.pcap", None, "semiautomatico", pasta("estrutura.txt"), "kaitai"),
    ("pasta-do-isaac", None, "manual", manual("tboi-recomp"), "r2"),
    ("serve.exe", None, JOGO_SOLTO, junto(etapa("porte", "ok", "já tem as 3"), manual("Porte de verdade")), "r2"),
    ("falta.exe", None, "manual", junto(etapa("porte", "ok", "só tem 1 das 3"), manual("as 2 funções que faltam"), conteudo("porte.json", "CreateWindowExW")), "r2"),
    ("direct3d.exe", None, JOGO_SOLTO, etapa("porte", "ok", "não serve: usa d3d11"), "r2"),
    ("cifrado.exe", None, "manual", etapa("porte", "ok", "cifrado ou comprimido"), "r2"),
    ("jogo-de-windows.zip", "apk", "automatico", de_windows("aventura.exe", "DirectX pelo Vulkan", 2), "@windows"),
    ("unity-pc", "apk", "automatico", de_windows("MeuJogo.exe", "DirectX pelo Vulkan", 5, 2), "@windows"),
    ("abridor.exe", "apk", "manual", manual("é só o abridor: o jogo é Queda/Binaries/Win64/Queda-Win64-Shipping.exe"), ""),
    ("jogo-com-dll", None, "manual", etapa("porte", "ok", "não serve: depende de motor.dll"), "r2"),
    ("escondido-xor.bin", None, "automatico", etapa("abrir", "ok", "5ac31190"), ""),
    ("escondido.b64", None, "automatico", None, ""),
    ("escondido.txt", None, "automatico", pasta("achados"), ""),
    ("save.dat", None, "automatico", None, ""),
    ("ruido.bin", None, "falhou", None, ""),
    ("notas.txt", None, "automatico", None, "soffice"),
    ("nada.wasm", "web", "manual", None, ""),
    ("rpgmaker-mv.zip", "limpa", "automatico", ficha("jogo RPG Maker MV/MZ", "| 32x32 ", sem=("rpg_core", "bola.png")), ""),
    ("jogo-gpak", "limpa", "automatico", ficha("Pasta · recursos de jogo (.gpak)", "| animação |", "| 320x240 |", sem=("classes", "gato", "30")), ""),
    ("jogo.love", "limpa", "automatico", ficha("LÖVE"), ""),
    ("filme.swf", "limpa", "automatico", ficha("| 320x240 |"), ""),
    ("simples.apk", "limpa", "automatico", ficha(), ""),
    ("clonavel.apk", "clone", "automatico", clonou, ""),
    *escritorio.CASOS,
]


def ha(precisa):
    for f in precisa.split():
        if f in ("sem-rede", "duas-barras"):
            ok = True
        elif f == "@ruffle":
            ok = os.path.isdir(os.environ.get("MOTOR_RUFFLE_WEB", "/opt/bench/ruffle/web/selfhosted"))
        elif f == "@sdk":
            ok = os.path.isfile(os.path.join(os.environ.get("RENPY_SDK", "/opt/bench/renpy-sdk"), "renpy.sh"))
        elif f == "@dumper7":
            ok = os.path.isfile(os.path.join(os.environ.get("MOTOR_DUMPER7", "/opt/bench/dumper7"), "android-arm64/libDumper-7.so"))
        elif f[0] == "@":
            ok = any(n.startswith(f[1:] + "-") for n in MODELOS)
        elif f == "aapt2":  # na bancada ele só existe dentro do SDK, e o motor sabe disso
            ok = bool(shutil.which(f) or glob.glob("/opt/android-sdk/build-tools/*/aapt2"))
        else:
            ok = bool(shutil.which(f))
        if not ok:
            return f
    return None


def caso(c):
    amostra, para, espera, olhar, precisa = c
    nome = amostra + (f" → {para}" if para else "")
    alvo = os.path.join(PASTA, "amostras", amostra)
    falta = ha(precisa) or (None if os.path.exists(alvo) else amostra)
    if falta:
        return nome, "pulado", f"sem {falta}", 0
    saida = os.path.join(PASTA, "saidas", re.sub(r"\W+", "-", nome))
    shutil.rmtree(saida, ignore_errors=True)
    t0 = time.time()
    r = subprocess.run([sys.executable, "-I", MOTOR, "/" * ("duas-barras" in precisa) + alvo, *(["--para", para] if para else []), *(["--sem-rede"] if "sem-rede" in precisa else []),
                        "--saida", saida], env=AMBIENTE, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=900)
    t = time.time() - t0
    try:
        exigir(r.returncode == 0, "o motor saiu com %d: %s" % (r.returncode, r.stdout.decode(errors="replace")[-1500:]))
        with open(os.path.join(saida, "relatorio.json"), encoding="utf-8") as f:
            rel = json.load(f)
        exigir(not os.path.exists(os.path.join(saida, "logs", "motor-erro.log")), "erro interno do motor")
        prontos = {p["tipo"]: os.path.join(saida, p["caminho"]) for p in rel["pronto"]}
        resumo = "; ".join(f"{e['id']}: {e['estado']} ({e['resumo'][:200]})" for e in rel["etapas"])
        exigir(rel["resultado"] == espera, f"deu {rel['resultado']}, esperava {espera}: {resumo}")
        exigir(not para or espera != "automatico" or para in prontos or rel["vazio"], f"não entregou {para}: {resumo}")
        if olhar:
            olhar(saida, prontos, rel)
    except (Falhou, OSError, ValueError, KeyError, StopIteration, subprocess.SubprocessError) as x:
        return nome, "ERRO", f"{type(x).__name__ if not isinstance(x, Falhou) else ''} {x}".strip(), t
    return nome, "ok", "", t


def cancelar():
    """O pedido de parar chega com o motor preso no meio de um print; ainda assim o relatório diz cancelado."""
    saida, t0 = os.path.join(PASTA, "saidas", "cancelar"), time.time()
    shutil.rmtree(saida, ignore_errors=True)
    le, escreve = os.pipe()
    os.write(escreve, b"\n" * fcntl.fcntl(escreve, fcntl.F_SETPIPE_SZ, 4096))  # com o cano cheio, o primeiro print espera
    p = subprocess.Popen([sys.executable, "-I", MOTOR, os.path.join(PASTA, "amostras", "ola.c"), "--saida", saida, "--eventos"], env=AMBIENTE,
                         stdout=escreve, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    os.close(escreve)
    quieto = 0
    while quieto < 5 and time.time() - t0 < 60:
        time.sleep(0.1)
        with open(f"/proc/{p.pid}/stat") as f:
            quieto = quieto + 1 if os.path.isdir(os.path.join(saida, "logs")) and f.read().rsplit(")", 1)[1].split()[0] == "S" else 0
    p.send_signal(signal.SIGTERM)
    with open(le, "rb") as f:
        texto = f.read().decode(errors="replace")
    try:
        exigir(p.wait(60) == 130, f"o motor saiu com {p.returncode}: {texto.strip()[-800:]}")
        with open(os.path.join(saida, "relatorio.json"), encoding="utf-8") as f:
            exigir(json.load(f)["resultado"] == "cancelado", "o relatório não diz cancelado")
        exigir('"resultado": "cancelado"' in texto, "a tela não recebeu o fim")
    except (Falhou, OSError, ValueError, KeyError, subprocess.SubprocessError) as x:
        return "cancelar", "ERRO", f"{type(x).__name__} {x}", time.time() - t0
    return "cancelar", "ok", "", time.time() - t0


def reconhecer():
    """Em pastas de jogo como elas vêm, qual é o programa certo e como ele abre."""
    sys.path.insert(0, amostras.ROOTFS)
    import windows
    base, t0 = os.path.join(PASTA, "saidas", "windows"), time.time()
    dll, caixa = {"KERNEL32.dll": ["ExitProcess"]}, amostras.pe64({"USER32.dll": ["MessageBoxW"]}, janela=True)

    def usa(*dlls, **mais):
        return amostras.pe64({**dll, **{d + ".dll": ["x"] for d in dlls}}, janela=True, **mais)
    casos = (
        ("unreal", amostras.UNREAL_PC, "Queda/Binaries/Win64/Queda-Win64-Shipping.exe", "A Queda", "1.2.3", "DirectX 12 -dx12"),
        ("unreal-sem-abridor", {k: v for k, v in amostras.UNREAL_PC.items() if k != "Queda.exe"}, "Queda/Binaries/Win64/Queda-Win64-Shipping.exe", "A Queda", "1.2.3", "DirectX 12 -dx12"),
        ("unity", amostras.UNITY_PC, "MeuJogo.exe", "Meu Jogo", "", "DirectX pelo Vulkan; DirectX pelo OpenGL; OpenGL -force-glcore"),
        ("gamemaker", {"meu_jogo.exe": usa("d3d11", "som"), "som.dll": usa("fmod"), "data.win": b"FORM", "options.ini": "", "crashpad_handler.exe": caixa}, "meu_jogo.exe", "meu jogo", "", "DirectX pelo Vulkan; DirectX pelo OpenGL"),
        ("antigo", {"JOGO.EXE": usa("ddraw", "dsound", maquina=0x14C), "SETUP.EXE": caixa, "dados/a.dat": b"1"}, "JOGO.EXE", "Antigo", "", "DirectDraw; DirectX pelo OpenGL"),
        ("extraido", {"Meu_Jogo/game.exe": usa("d3d9"), "Meu_Jogo/launcher.exe": usa("d3d9")}, "Meu_Jogo/game.exe", "Meu Jogo", "", "DirectX pelo Vulkan"),
        ("extraido-1", {"game.exe": usa("d3d9")}, "game.exe", "Nome do Zip", "", "DirectX pelo Vulkan"),
        ("numa-pasta", {"Leia.txt": "", "bin/nave.exe": usa("opengl32", "SDL2"), "bin/SDL2.dll": b"MZ", "nave-config.exe": usa()}, "bin/nave.exe", "nave", "", "OpenGL"),
        ("so-ferramenta", {"conta.exe": amostras.pe64(dll), "leia.txt": ""}, None, "", "", ""),
        ("so-instalador", {"setup.exe": caixa}, None, "", "", ""),
    )
    erros = []
    for nome, itens, exe, titulo, versao, modos in casos:
        d = os.path.join(base, "Antigo" if nome == "antigo" else nome)
        shutil.rmtree(d, ignore_errors=True)
        for n, b in itens.items():
            os.makedirs(os.path.dirname(os.path.join(d, n)), exist_ok=True)
            with open(os.path.join(d, n), "wb") as f:
                f.write(b.encode() if isinstance(b, str) else b)
        j = windows.achar(d, "Nome do Zip")
        visto = j and (os.path.relpath(j["exe"], d), j["nome"], j["versao"], "; ".join(f"{m['nome']} {m.get('argumentos', '')}".strip() for m in windows.modos(j)))
        if exe is None and j or exe and (not j or visto[:3] != (exe, titulo, versao) or not visto[3].startswith(modos)):
            erros.append(f"{nome}: achou {visto}")
        if j and (len(windows.pacote(j["nome"])) != windows.CASA or any("Redist" in a for a in windows.arquivos(j))):
            erros.append(f"{nome}: pacote {windows.pacote(j['nome'])}, arquivos {sorted(windows.arquivos(j))}")
        falta = windows.faltam(j, {"system32": ["kernel32.dll", "dsound.dll"], "syswow64": ["kernel32.dll"]}) if j else []
        if falta != {"antigo": ["dsound.dll"], "gamemaker": ["fmod.dll"]}.get(nome, []):
            erros.append(f"{nome}: diz que faltam {falta}")
        if nome == "numa-pasta" and "Leia.txt" not in windows.arquivos(j):
            erros.append("numa-pasta: ficou de fora o que está ao lado de bin/")
    return "windows", "ERRO" if erros else "ok", " | ".join(erros), time.time() - t0


JADX_FALSO = r"""#!/bin/sh
while [ "$1" != -d ]; do shift; done
n=$(nproc)
echo "rodei com $n nucleos"
case "$JADX_FALSO" in
  memoria) [ $n -gt $CABE ] && kill -9 $$ ;;
  parado) [ $n -gt $CABE ] && sleep 1000 ;;
  teimoso) trap '' TERM; while :; do :; done ;;
  esquenta) echo 3 >"$MOTOR_CALOR"; sleep 1; echo "agora $(nproc)"; echo 0 >"$MOTOR_CALOR"; sleep 1; echo "depois $(nproc)" ;;
esac
mkdir -p "$2/sources" && echo 'class A {}' >"$2/sources/A.java"
"""


def vigiado(nome, modo, espera, olhar, calor=None, **amb):
    """O motor com um jadx de mentira que dá trabalho. OLHAR recebe o relatório e o texto dos logs."""
    pasta, t0 = os.path.join(PASTA, "saidas", "vigia-" + nome), time.time()
    shutil.rmtree(pasta, ignore_errors=True)
    os.makedirs(os.path.join(pasta, "bin"))
    with open(os.path.join(pasta, "bin", "jadx"), "w") as f:
        f.write(JADX_FALSO)
    os.chmod(os.path.join(pasta, "bin", "jadx"), 0o755)
    arq_calor = os.path.join(pasta, "calor")
    if calor is not None:
        with open(arq_calor, "w") as f:
            f.write(str(calor))
    saida = os.path.join(pasta, "saida")
    env = {**AMBIENTE, "PATH": os.path.join(pasta, "bin") + ":" + AMBIENTE["PATH"], "MOTOR_CEREBRO": os.path.join(pasta, "memoria"), "MOTOR_PASSO": "0.2",
           "MOTOR_CALOR": arq_calor, "JADX_FALSO": modo, "CABE": "1", **amb}
    try:
        p = subprocess.Popen([sys.executable, "-I", MOTOR, os.path.join(PASTA, "amostras", "codigo.dex"), "--para", "codigo", "--saida", saida], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        if modo == "esfria":
            time.sleep(1.5)
            with open(arq_calor, "w") as f:
                f.write("0")
        texto = p.communicate(timeout=60)[0].decode(errors="replace")
        with open(os.path.join(saida, "relatorio.json"), encoding="utf-8") as f:
            r = json.load(f)
        exigir(r["resultado"] == espera, f"deu {r['resultado']}, esperava {espera}: {texto[-900:]}")
        logs = [n + "\n" + open(os.path.join(saida, "logs", n), encoding="utf-8", errors="replace").read() for n in sorted(os.listdir(os.path.join(saida, "logs")))]
        olhar(r, "\n".join(logs) + texto)
    except (Falhou, OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as x:
        return "vigia " + nome, "ERRO", f"{type(x).__name__} {x}", time.time() - t0
    return "vigia " + nome, "ok", "", time.time() - t0


def disse(*textos, sem=()):
    def f(r, t):
        for x in textos:
            exigir(x in t, f"faltou {x!r} em: {t[-1500:]}")
        for x in sem:
            exigir(x not in t, f"não devia ter {x!r}")
    return f


def vigia():
    """O motor cuidando de um comando: sem memória, travado, fora do tempo, aparelho quente. Precisa de 4 núcleos."""
    if len(os.sched_getaffinity(0)) < 4:
        return [("vigia", "pulado", "menos de 4 núcleos", 0)]
    casos = [
        ("memória", "memoria", "automatico", disse("rodei com 4", "rodei com 2", "rodei com 1 ", "com menos esforço"), None, {}),
        ("travado", "parado", "automatico", disse("sem trabalhar nem escrever nada", "rodei com 1 "), None, {"MOTOR_PARADO": "1"}),
        ("teimoso", "teimoso", "falhou", disse("parado pelo motor: passou de"), None, {"MOTOR_TEMPO_MAX": "1"}),
        ("quente", "", "automatico", disse("O aparelho está quente: sigo com 2 núcleos", "rodei com 2"), 2, {}),
        ("esquenta", "esquenta", "automatico", disse("rodei com 4", "muito quente: sigo com 1 núcleo.", "agora 1", "depois 4"), 0, {}),
        ("esfria", "esfria", "automatico", disse("espero esfriar", "rodei com 4"), 3, {}),
    ]
    return [vigiado(*c[:4], calor=c[4], **c[5]) for c in casos]


SEGREDO = "o dragao de vidro so acorda quando a ultima vela da torre norte apaga sozinha"  # 77 letras do original


def parede():
    """O projeto do "Refazer do zero" só vira APK sem nada do original dentro."""
    base = os.path.join(PASTA, "saidas", "parede")
    shutil.rmtree(base, ignore_errors=True)
    original = os.path.join(base, "original")
    os.makedirs(os.path.join(original, "dados"))
    shutil.copy(os.path.join(PASTA, "amostras", "bola.png"), original)
    with open(os.path.join(original, "dados", "falas.json"), "w") as f:
        json.dump({"falas": [f"fala numero {n} de enchimento" for n in range(300)] + [SEGREDO]}, f)
    with open(os.path.join(original, "motor.js"), "w") as f:
        f.write("/* biblioteca livre que o original tambem usa */ function soma(a, b) { return a + b }\n" * 3)

    def motor(alvo, para, saida):
        r = subprocess.run([sys.executable, "-I", MOTOR, alvo, "--para", para, "--saida", os.path.join(base, saida)], env=AMBIENTE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=60)
        with open(os.path.join(base, saida, "relatorio.json"), encoding="utf-8") as f:
            return json.load(f), r.stdout.decode(errors="replace")

    def por(nome, conteudo):
        def f(d):
            with open(os.path.join(d, nome), "wb") as g:
                g.write(conteudo)
        return f

    def copiar(nome, novo):
        return lambda d: shutil.copy(os.path.join(original, nome), os.path.join(d, novo))

    def livre(d):
        copiar("motor.js", "motor.js")(d)
        with open(os.path.join(d, "limpa.json"), encoding="utf-8") as f:
            j = json.load(f)
        with open(os.path.join(d, "limpa.json"), "w", encoding="utf-8") as f:
            json.dump({**j, "livres": ["motor.js"]}, f)

    casos = [
        ("limpo", lambda d: None, "automatico", ("nada do original no projeto", "trecho a trecho")),
        ("arquivo igual", copiar("bola.png", "heroi.png"), "manual", ("heroi.png: arquivo igual, byte a byte",)),
        ("trecho igual", por("falas.js", f'"use strict";\nconst x = 1; // {SEGREDO[2:-8]}!\n'.encode()), "manual", ("falas.js: linha 2: 67 letras seguidas iguais",)),
        ("trecho curto", por("falas.js", f"const x = 1; // {SEGREDO[5:60]}!\n".encode()), "automatico", ()),
        ("descompilado", por("dano.js", b"// de FUN_140012340\nfunction dano(a) { return a }\n"), "manual", ("dano.js: linha 1: saída do Ghidra",)),
        ("livre", livre, "automatico", ("não comparados: motor.js",)),
        ("biblioteca sem avisar", copiar("motor.js", "motor.js"), "manual", ("motor.js: arquivo igual", '"livres"')),
        ("página limpa", lambda d: None, "automatico", ("nada do original no projeto",), "web"),
        ("página com arquivo igual", copiar("bola.png", "heroi.png"), "manual", ("heroi.png: arquivo igual, byte a byte",), "web"),
    ]
    r = []

    def um(nome, mexer, espera, textos, para="apk", projeto="original.saida/projeto"):
        t0, d = time.time(), os.path.join(base, re.sub(r"\W", "-", nome))
        saida = f"{os.path.basename(d)}.{para}.saida"
        try:
            shutil.copytree(os.path.join(base, projeto), d)
            mexer(d)
            rel, t = motor(d, para, saida)
            exigir(rel["resultado"] == espera, f"deu {rel['resultado']}, esperava {espera}: {t[-900:]}")
            disse(*textos)(rel, t)
            exigir(bool(rel["pronto"]) == (espera == "automatico"), f"pronto: {rel['pronto']}")
            for p in rel["pronto"]:
                ns = nomes(os.path.join(base, saida, p["caminho"]))
                exigir(any(n.endswith("jogo.js") for n in ns) and not any("limpa.json" in n for n in ns), f"dentro do resultado: {ns}")
        except (Falhou, OSError, ValueError, KeyError, subprocess.SubprocessError) as x:
            r.append(("parede " + nome, "ERRO", f"{type(x).__name__} {x}", time.time() - t0))
        else:
            r.append(("parede " + nome, "ok", "", time.time() - t0))
    try:
        motor(original, "limpa", "original.saida")
    except (OSError, ValueError, subprocess.SubprocessError) as x:
        return [("parede", "ERRO", f"{type(x).__name__} {x}", 0)]
    for c in casos:
        um(*c)

    # pelo terminal, um projeto que não nasceu aqui: a pasta e o zip dela, com o original na mão
    solto = os.path.join(base, "solto")
    os.makedirs(solto)
    por("jogo.js", b"const meu = 'nada de ninguem aqui, so meu';")(solto)
    for nome, mexer, espera, texto in (("solto limpo", lambda: None, 0, "LIMPO"), ("solto com cópia", lambda: copiar("bola.png", "b.png")(solto), 1, "b.png: arquivo igual")):
        mexer()
        shutil.make_archive(os.path.join(base, "solto"), "zip", solto)
        for alvo in (solto, solto + ".zip"):
            t0 = time.time()
            rc, t = executar([sys.executable, "-I", MOTOR, "conferir", alvo, original])
            r.append((f"parede {nome} {os.path.basename(alvo)}", *(("ok", "") if rc == espera and texto in t else ("ERRO", f"saiu com {rc}: {t}")), time.time() - t0))
    os.rename(original, original + "-mudou")
    um("sem o original", lambda d: None, "automatico", ("não achei o original",))
    return r


def main():
    filtro = sys.argv[2:]
    if not os.path.isdir(os.path.join(PASTA, "amostras")):
        amostras.criar(os.path.join(PASTA, "amostras"))
    casos = [c for c in CASOS if not filtro or any(f in c[0] or f == c[1] for f in filtro)]
    with concurrent.futures.ThreadPoolExecutor(int(os.environ.get("TESTES_JUNTOS", os.cpu_count() or 2))) as ex:
        parada = ex.submit(cancelar) if not filtro or "cancelar" in filtro else None
        vigias = ex.submit(vigia) if not filtro or "vigia" in filtro else None
        paredes = ex.submit(parede) if not filtro or "parede" in filtro else None
        achados = ex.submit(reconhecer) if not filtro or "windows" in filtro else None
        r = list(ex.map(caso, casos)) + ([parada.result()] if parada else []) + (vigias.result() if vigias else []) + (paredes.result() if paredes else []) + \
            ([achados.result()] if achados else [])
    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        for feitos in [ex.submit(m.tudo) for m, f in ((legendas, "legenda"), (clonagem, "clonar"), (traducoes, "traduz")) if not filtro or f in filtro]:
            r += feitos.result()
    for nome, estado, porque, t in r:
        if estado != "ok" or os.environ.get("TESTES_TUDO"):
            print(f"{estado:<7}{nome:<32}{t:5.1f}s  {porque}")
    ruins = sum(e == "ERRO" for _, e, _, _ in r)
    print(f"{sum(e == 'ok' for _, e, _, _ in r)} certos, {ruins} errados, {sum(e == 'pulado' for _, e, _, _ in r)} pulados")
    return 1 if ruins else 0


if __name__ == "__main__":
    sys.exit(main())
