"""Roda o motor de verdade em cada amostra e confere o que saiu.

uso: python3 rodar.py PASTA [filtro...]     PASTA recebe as amostras, as saídas e a memória do cérebro
Usa as ferramentas que achar no PATH; o caso que precisa de uma que não há é pulado, e isso aparece no fim.
"""

import concurrent.futures
import fcntl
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

MOTOR = os.path.join(amostras.ROOTFS, "motor.py")
PASTA = os.path.abspath(sys.argv[1])
AMBIENTE = {**os.environ, "MOTOR_CEREBRO": os.path.join(PASTA, "memoria"), "MOTOR_CHAVE": os.path.join(PASTA, "chave.json"), "MOTOR_SEM_ENV": "1"}
ARM = platform.machine() == "aarch64"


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
    ("apito.wav", "mp3", "automatico", None, "ffmpeg"),
    ("apito.wav", "ogg", "automatico", None, "ffmpeg"),
    ("clipe.avi", "mp4", "automatico", None, "ffmpeg"),
    ("clipe.avi", "webm", "automatico", None, "ffmpeg"),
    ("clipe.avi", "mp3", "automatico", None, "ffmpeg"),
    ("animado.gif", "mp4", "automatico", None, "ffmpeg"),
    ("fotos.zip", "jpg", "automatico", tem("jpg", "fotos/0.jpg"), "ffmpeg"),
    ("som.adx", None, "automatico", pasta("som/som.wav"), "ffmpeg vgmstream-cli"),
    ("som.adx", "mp3", "automatico", None, "ffmpeg vgmstream-cli"),
    ("som.adx", "wav", "automatico", None, "ffmpeg vgmstream-cli"),
    ("sons", None, "automatico", pasta("som/fase1.wav", "som/efeitos/pulo.wav"), "ffmpeg vgmstream-cli"),
    ("sons", "ogg", "automatico", None, "ffmpeg vgmstream-cli"),
    ("papel.pkg", "recursos", "automatico", pasta("papel-de-parede/materials/gota.png"), "repkg"),
    ("jogo.pak", "recursos", "automatico", pasta("unreal/arquivos/Jogo/Config/DefaultGame.ini"), "repak"),
    ("cifrado.pak", None, "manual", manual("chave AES"), "repak"),
    ("unreal-pc.zip", None, "automatico", pasta("unreal/arquivos/Jogo/Content/Textos/pt.txt"), "repak extrair"),
    ("unreal-obb.xapk", "recursos", "automatico", pasta("unreal/arquivos/Jogo/Config/DefaultGame.ini"), "repak apktool"),
    ("jogo.nsp", None, "manual", manual("seu próprio console"), ""),
    ("resources.gpak", "recursos", "automatico", conteudo("recursos/data/classes.gon", "vida 30"), ""),
    ("cortado.gpak", None, "manual", etapa("gpak", "falhou", "cortado"), ""),
    ("jogo-gpak", None, "semiautomatico", conteudo("recursos/data/classes.gon", "vida 30"), ""),
    ("roteador.img", "recursos", "automatico", pasta("extraido/etc/hostname"), "extrair"),
    ("captura.pcap", None, "semiautomatico", pasta("estrutura.txt"), "kaitai"),
    ("pasta-do-isaac", None, "semiautomatico", manual("tboi-recomp"), "r2"),
    ("escondido-xor.bin", None, "automatico", etapa("abrir", "ok", "5ac31190"), ""),
    ("escondido.b64", None, "automatico", None, ""),
    ("save.dat", None, "automatico", None, ""),
    ("ruido.bin", None, "falhou", None, ""),
    ("notas.txt", None, "manual", None, ""),
    ("nada.wasm", "web", "manual", None, ""),
]


def ha(precisa):
    for f in precisa.split():
        if f == "sem-rede":
            ok = True
        elif f == "@ruffle":
            ok = os.path.isdir(os.environ.get("MOTOR_RUFFLE_WEB", "/opt/bench/ruffle/web/selfhosted"))
        elif f == "@sdk":
            ok = os.path.isfile(os.path.join(os.environ.get("RENPY_SDK", "/opt/bench/renpy-sdk"), "renpy.sh"))
        elif f == "@dumper7":
            ok = os.path.isfile(os.path.join(os.environ.get("MOTOR_DUMPER7", "/opt/bench/dumper7"), "android-arm64/libDumper-7.so"))
        elif f[0] == "@":
            d = os.environ.get("MOTOR_MODELOS", "/opt/bench/modelos")
            ok = os.path.isdir(d) and any(n.startswith(f[1:] + "-") for n in os.listdir(d))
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
    r = subprocess.run([sys.executable, "-I", MOTOR, alvo, *(["--para", para] if para else []), *(["--sem-rede"] if "sem-rede" in precisa else []),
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
        exigir(not para or espera != "automatico" or para in prontos, f"não entregou {para}: {resumo}")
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


def main():
    filtro = sys.argv[2:]
    if not os.path.isdir(os.path.join(PASTA, "amostras")):
        amostras.criar(os.path.join(PASTA, "amostras"))
    casos = [c for c in CASOS if not filtro or any(f in c[0] or f == c[1] for f in filtro)]
    with concurrent.futures.ThreadPoolExecutor(int(os.environ.get("TESTES_JUNTOS", os.cpu_count() or 2))) as ex:
        parada = ex.submit(cancelar) if not filtro or "cancelar" in filtro else None
        vigias = ex.submit(vigia) if not filtro or "vigia" in filtro else None
        r = list(ex.map(caso, casos)) + ([parada.result()] if parada else []) + (vigias.result() if vigias else [])
    for nome, estado, porque, t in r:
        if estado != "ok" or os.environ.get("TESTES_TUDO"):
            print(f"{estado:<7}{nome:<32}{t:5.1f}s  {porque}")
    ruins = sum(e == "ERRO" for _, e, _, _ in r)
    print(f"{sum(e == 'ok' for _, e, _, _ in r)} certos, {ruins} errados, {sum(e == 'pulado' for _, e, _, _ in r)} pulados")
    return 1 if ruins else 0


if __name__ == "__main__":
    sys.exit(main())
