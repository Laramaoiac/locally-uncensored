"""Converte jogos e programas em APK com o motor e abre cada APK num Android ligado por adb.

uso: python3 android.py PASTA [filtro...]     PASTA recebe as amostras, as saídas e uma foto de cada tela
Precisa do adb com um aparelho ou emulador. O caso que precisa de uma ferramenta que não há é pulado, e isso aparece no fim.

Cada amostra pinta a tela de uma cor ou escreve uma palavra: passa quem instala, abre, desenha isso e continua aberto.
Variáveis: RENPY_SDK (pasta do SDK), GODOT (programa do editor), RPG2000 (pasta de um jogo de RPG Maker 2000/2003),
TESTES_FOTOS=1 (escreve as fotos no log, em base64).
"""

import base64
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import zipfile
import zlib

import amostras
import velharias
import clonagem
import site_falso

MOTOR = os.path.join(amostras.ROOTFS, "motor.py")
PASTA = os.path.abspath(sys.argv[1])
AMBIENTE = {**os.environ, "MOTOR_CEREBRO": os.path.join(PASTA, "memoria"), "MOTOR_CHAVE": os.path.join(PASTA, "chave.json"), "MOTOR_SEM_ENV": "1"}
FONTES = ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf")
COR, HEXA, PALAVRA = (0, 128, 64), "#008040", "funcionou"
PAGINA = {"index.html": f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Pagina</title>'
                        f'<body style="margin:0;background:{HEXA};color:#fff"><h1 id="t">abrindo</h1><script src="js/jogo.js"></script>',
          "js/jogo.js": f"localStorage.x = 1; document.getElementById('t').textContent = '{PALAVRA}';"}
GODOT_JOGO = {
    "project.godot": 'config_version=5\n[application]\nconfig/name="Jogo Godot"\nrun/main_scene="res://main.tscn"\n[rendering]\n'
                     'renderer/rendering_method="gl_compatibility"\nrenderer/rendering_method.mobile="gl_compatibility"\n'
                     f'textures/vram_compression/import_etc2_astc=true\nenvironment/defaults/default_clear_color=Color(0, {128 / 255}, {64 / 255}, 1)\n',
    "main.tscn": '[gd_scene format=3]\n[node name="Main" type="Node2D"]\n[node name="L" type="Label" parent="."]\ntext = "funcionou"\n',
    "export_presets.cfg": '[preset.0]\nname="PC"\nplatform="Linux"\nrunnable=true\nexport_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\n'
                          'export_path="jogo.x86_64"\n[preset.0.options]\nbinary_format/architecture="x86_64"\n',
}


class Falhou(Exception):
    pass


class Pulado(Exception):
    pass


def exigir(ok, porque):
    if not ok:
        raise Falhou(porque)


def motor(*args):
    r = subprocess.run([sys.executable, "-I", MOTOR, *args], env=AMBIENTE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=1500)
    return r.returncode, r.stdout.decode(errors="replace")


def zipar(nome, itens):
    c = os.path.join(PASTA, "amostras", nome)
    with zipfile.ZipFile(c, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in itens.items():
            z.writestr(n, d)
    return c


def gravar(nome, dados):
    c = os.path.join(PASTA, "amostras", nome)
    with open(c, "wb") as f:
        f.write(dados.encode() if isinstance(dados, str) else dados)
    return c


def precisa_do_modelo(nome):
    d = os.environ.get("MOTOR_MODELOS", "/opt/bench/modelos")
    if not os.path.isdir(d) or not any(n.startswith(nome + "-") for n in os.listdir(d)):
        raise Pulado(f"sem o modelo {nome}-*.apk")


# ── as amostras: cada função devolve o arquivo que o usuário abriria na Mesa ──


def pagina():
    return zipar("Pagina.zip", PAGINA)


def programa_c():
    if not shutil.which("zig"):
        raise Pulado("sem zig")
    return gravar("console.c", '#include <stdio.h>\nint main(void) {\n  char n[40];\n  printf("%s\\n", "' + PALAVRA + '");\n  scanf("%39s", n);\n  return 0;\n}\n')


def flash():
    if not os.path.isdir(os.environ.get("MOTOR_RUFFLE_WEB", "/opt/bench/ruffle/web/selfhosted")):
        raise Pulado("sem o Ruffle")
    return gravar("filme.swf", amostras.swf(cor=bytes(COR)))


def love():
    precisa_do_modelo("love")
    r, g, b = (c / 255 for c in COR)
    return zipar("Bolinha.love", {"main.lua": f'function love.draw()\n  love.graphics.clear({r}, {g}, {b})\n  love.graphics.print("{PALAVRA}", 40, 40, 0, 4)\nend\n',
                                  "conf.lua": 'function love.conf(t) t.version = "11.5" t.window.title = "Bolinha" end\n'})


def renpy():
    precisa_do_modelo("renpy")
    sdk = os.environ.get("RENPY_SDK", "/opt/bench/renpy-sdk")
    if not os.path.isfile(os.path.join(sdk, "renpy.sh")):
        raise Pulado("sem o SDK do Ren'Py")
    d = os.path.join(PASTA, "amostras", "MeuJogo-1.0-pc")
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(os.path.join(sdk, "the_question", "game"), os.path.join(d, "game"), ignore=shutil.ignore_patterns("*.rpyc", "cache", "saves", "tl"))
    os.makedirs(os.path.join(d, "renpy"))
    for n in ("__init__.py", "vc_version.py"):
        shutil.copy(os.path.join(sdk, "renpy", n), os.path.join(d, "renpy"))
    os.makedirs(os.path.join(d, "lib", "py3-linux-x86_64"))
    with open(os.path.join(d, "lib", "py3-linux-x86_64", "MeuJogo"), "wb") as f:
        f.write(b"\x7fELF")
    with open(os.path.join(d, "MeuJogo.py"), "w") as f:
        f.write("# Ren'Py\n")
    with open(os.path.join(d, "game", "script.rpy"), "w") as f:
        f.write(f'image fundo = Solid("{HEXA}")\nlabel main_menu:\n    return\nlabel start:\n    scene fundo\n    "{PALAVRA}"\n    return\n')
    return shutil.make_archive(d, "zip", os.path.dirname(d), os.path.basename(d))


def godot():
    editor = os.environ.get("GODOT") or shutil.which("godot")
    if not editor:
        raise Pulado("sem o Godot")
    d = os.path.join(PASTA, "amostras", "jogo-godot")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    for n, t in GODOT_JOGO.items():
        with open(os.path.join(d, n), "w") as f:
            f.write(t)
    c = os.path.join(PASTA, "amostras", "JogoGodot.pck")
    r = subprocess.run([editor, "--headless", "--path", d, "--export-pack", "PC", c], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    exigir(os.path.isfile(c), "o Godot não exportou o .pck: " + r.stdout.decode(errors="replace")[-600:])
    return c


def rpg_maker_2000():
    precisa_do_modelo("easyrpg")
    d = os.environ.get("RPG2000")
    if not d:
        raise Pulado("sem um jogo de RPG Maker 2000")
    return shutil.make_archive(os.path.join(PASTA, "amostras", "RpgMaker2000"), "zip", os.path.dirname(os.path.abspath(d)), os.path.basename(d))


def j2me():
    precisa_do_modelo("j2me")
    return velharias.jar(os.path.join(PASTA, "amostras", "Bola.jar"), COR)


def gdevelop():
    return zipar("Porta.zip", velharias.gdevelop(HEXA.lstrip("#"), PALAVRA))


def director():
    """Um filme do Director de verdade (ANIMATEM 1.0, de 1998), baixado na hora."""
    d = os.path.join(PASTA, "dirplayer")
    if not os.path.isdir(d):
        with open(os.path.join(amostras.ROOTFS, "ferramentas.sh"), encoding="utf-8") as f:
            v = dict(re.findall(r"^DIRPLAYER_(\w+)=(\S+)$", f.read(), re.M))
        z = baixar(f"https://github.com/igorlira/dirplayer-rs/releases/download/v{v['VERSAO']}/dirplayer-polyfill-{v['VERSAO']}.zip", v["SHA256"])
        with zipfile.ZipFile(z) as arq:
            arq.extractall(d)
    AMBIENTE["MOTOR_DIRPLAYER"] = d
    c = baixar("https://media.githubusercontent.com/media/lowkemedia/Libraries/HEAD/Director/Animatem/ANIMATEM_1_02.DIR",
               "af2e06311ac765301170d038eed3cc6101e17d9a9df5cf29e353fd7ac947b9d0")
    return shutil.copy(c, os.path.join(PASTA, "amostras", "Animatem.dir"))


def onscripter():
    d = os.path.join(PASTA, "onscripter")
    if not os.path.isdir(d):
        with open(os.path.join(amostras.ROOTFS, "ferramentas.sh"), encoding="utf-8") as f:
            v = dict(re.findall(r"^ONSCRIPTER_(\w+)=(\S+)$", f.read(), re.M))
        z = baixar(f"https://github.com/YuriSizuku/OnscripterYuri/releases/download/{v['VERSAO']}/onsyuri_{v['VERSAO']}_web.7z", v["SHA256"])
        subprocess.run(["7z", "x", "-y", "-o" + d + ".t", z], check=True, stdout=subprocess.DEVNULL)
        os.rename(os.path.join(d + ".t", "onsyuri_web"), d)
        shutil.copy(next(c for c in FONTES if os.path.isfile(c)), os.path.join(d, "default.ttf"))
    AMBIENTE["MOTOR_ONSCRIPTER"] = d
    return zipar("Uma Cena.zip", {"Uma Cena/" + n: x for n, x in velharias.nscripter(HEXA, PALAVRA).items()})


def baixar(url, sha):
    c = os.path.join(PASTA, sha)
    subprocess.run(["curl", "-fsSL", "--retry", "4", "-o", c, url], check=True)
    with open(c, "rb") as f:
        exigir(hashlib.sha256(f.read()).hexdigest() == sha, f"{url} mudou")
    return c


# ── o aparelho ──


def adb(*args, tempo=120):
    r = subprocess.run(["adb", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=tempo)
    return r.stdout


def shell(cmd, tempo=120):
    return adb("shell", cmd, tempo=tempo).decode(errors="replace").replace("\r", "")


def tela():
    """(largura, altura, pontos RGBA) do que está na tela."""
    d = adb("exec-out", "screencap")
    larg, alt = struct.unpack_from("<II", d)
    return larg, alt, memoryview(d)[len(d) - larg * alt * 4:]


def pontos(foto, passo=8):
    larg, alt, d = foto
    return [[bytes(d[(y * larg + x) * 4:(y * larg + x) * 4 + 3]) for x in range(0, larg, passo)] for y in range(0, alt, passo)]


def gravar_foto(nome, foto):
    linhas = pontos(foto, max(1, min(foto[0], foto[1]) // 270))

    def bloco(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    png = b"\x89PNG\r\n\x1a\n" + bloco(b"IHDR", struct.pack(">IIBBBBB", len(linhas[0]), len(linhas), 8, 2, 0, 0, 0)) + \
        bloco(b"IDAT", zlib.compress(b"".join(b"\0" + b"".join(x) for x in linhas), 9)) + bloco(b"IEND", b"")
    with open(os.path.join(PASTA, "fotos", nome + ".png"), "wb") as f:
        f.write(png)
    if os.environ.get("TESTES_FOTOS"):
        print(f"FOTO {nome} {base64.b64encode(png).decode()}", flush=True)


def cor(parte):
    """Passa quando PARTE da tela está na cor da amostra."""
    def f(foto, _texto):
        ps = [p for linha in pontos(foto, 24) for p in linha]
        n = sum(all(abs(a - b) <= 12 for a, b in zip(p, COR)) for p in ps) / len(ps)
        return n >= parte, f"{n * 100:.0f}% da tela na cor do jogo"
    return f


def fora_do_preto(parte, tons):
    """Passa quando PARTE da tela não está preta e há pelo menos TONS cores nela."""
    def f(foto, _texto):
        ps = [p for linha in pontos(foto, 12) for p in linha]
        n, c = sum(max(p) > 40 for p in ps) / len(ps), len(set(ps))
        return n >= parte and c >= tons, f"{n * 100:.0f}% da tela desenhada, {c} cores"
    return f


def palavra(certa=PALAVRA):
    def f(_foto, texto):
        return certa in texto(), f"a tela {'mostra' if certa in texto() else 'não mostra'} {certa!r}"
    return f


def com_dumper(foto, texto):
    ok, visto = palavra()(foto, texto)
    log = [x for x in shell("logcat -d -v raw -s Dumper-7").splitlines() if x.strip() and not x.startswith("-----")]
    return ok and bool(log), f"{visto}; o Dumper-7 escreveu: {' / '.join(log[:3]) or 'nada'}"


def toca(texto):
    """Toca no que a tela mostra com este texto."""
    m = re.search(r'(?:text|content-desc)="%s"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"' % re.escape(texto), shell("cat /sdcard/janela.xml"))
    exigir(m, f"a tela não tem {texto!r}")
    x, y, xx, yy = map(int, m.groups())
    shell(f"input tap {(x + xx) // 2} {(y + yy) // 2}")


def roteiro(*passos):
    """Passa quando a tela mostrou a palavra de cada passo; o que vem com ela leva ao seguinte."""
    falta = list(passos)

    def f(_foto, texto):
        if falta and falta[0][0] in texto():
            faz = falta.pop(0)[1]
            if faz:
                faz()
        return not falta, f"passo {len(passos) - len(falta)} de {len(passos)}" + (f", à espera de {falta[0][0]!r}" if falta else "")
    return f


def desenho(foto, _texto):
    """Passa quando a tela tem um desenho: várias cores, nenhuma sozinha tomando quase tudo."""
    ps = [bytes(c >> 4 for c in p) for linha in pontos(foto, 16) for p in linha]
    vezes = sorted((ps.count(c) for c in set(ps)), reverse=True)
    return len(vezes) >= 12 and vezes[0] < len(ps) * 0.9, f"{len(vezes)} cores, a maior com {vezes[0] * 100 // len(ps)}% da tela"


def texto_da_tela():
    shell("uiautomator dump /sdcard/janela.xml >/dev/null 2>&1", 60)
    return " ".join(re.findall(r'(?:text|content-desc)="([^"]+)"', shell("cat /sdcard/janela.xml")))


def abrir(nome, apk, olhar, limite=60):
    """Instala o APK, abre, espera a tela certa e confere que o app continua aberto."""
    antes = set(shell("pm list packages -3").split())
    r = adb("install", "-r", "-t", apk, tempo=300).decode(errors="replace")
    exigir("Success" in r, "não instalou: " + r.strip()[-300:])
    novo = set(shell("pm list packages -3").split()) - antes
    exigir(len(novo) == 1, f"pacotes novos: {novo}")
    pacote = novo.pop().split(":")[1]
    try:
        adb("logcat", "-b", "all", "-c")
        tela_app = shell(f"cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {pacote}").split()[-1]
        inicio = shell(f"am start -W -n {tela_app}", 90)
        exigir("Status: ok" in inicio, "não abriu: " + inicio.strip()[-300:])
        t0, visto = time.time(), "nada"
        while True:
            time.sleep(2)
            vivo = shell(f"pidof {pacote}").strip()
            foto = tela()
            ok, visto = olhar(foto, texto_da_tela)
            if ok and vivo or not vivo or time.time() - t0 > limite:
                break
        if ok and vivo:
            time.sleep(5)
            vivo = shell(f"pidof {pacote}").strip()
        gravar_foto(nome, foto)
        queda = "\n".join(adb("logcat", "-b", "crash", "-d", "-v", "raw").decode(errors="replace").strip().splitlines()[:25])
        exigir(vivo, f"o app fechou sozinho ({visto}): {queda}")
        exigir(ok, f"{visto} depois de {limite} s\n" + "\n".join(shell(f"logcat -d -v brief --pid={vivo.split()[0]}").splitlines()[-40:]))
        return f"{pacote}: {visto}, {time.time() - t0 - 5:.0f} s depois de abrir"
    finally:
        adb("uninstall", pacote)


# ── os casos ──


def converter(nome, alvo, para="apk"):
    """O APK que o motor entrega para ALVO."""
    saida = os.path.join(PASTA, "saidas", nome)
    shutil.rmtree(saida, ignore_errors=True)
    rc, texto = motor(alvo, "--para", para, "--saida", saida)
    return apk_de(saida, rc, texto, para)


def apk_de(saida, rc, texto, para="apk"):
    exigir(rc == 0, f"o motor saiu com {rc}: {texto[-1200:]}")
    with open(os.path.join(saida, "relatorio.json"), encoding="utf-8") as f:
        rel = json.load(f)
    c = next((p["caminho"] for p in rel["pronto"] if p["tipo"] == para), None)
    exigir(c, f"o motor não entregou o APK ({rel['resultado']}): " + "; ".join(f"{e['titulo']}: {e['estado']}, {e['resumo'][:160]}" for e in rel["etapas"]))
    return os.path.join(saida, c)


def editado():
    """Abre um APK pronto, muda uma linha do jogo e monta de novo, como o botão da Mesa faz."""
    if not shutil.which("apktool"):
        raise Pulado("sem apktool")
    base = converter("editado-base", pagina())
    saida = os.path.join(PASTA, "saidas", "editado")
    shutil.rmtree(saida, ignore_errors=True)
    apk_de(saida, *motor(base, "--saida", saida))
    c = os.path.join(saida, "apktool", "assets", "www", "js", "jogo.js")
    with open(c, encoding="utf-8") as f:
        t = f.read()
    exigir(PALAVRA in t, "o jogo aberto não é o da amostra")
    with open(c, "w", encoding="utf-8") as f:
        f.write(t.replace(PALAVRA, "mudei"))
    return apk_de(saida, *motor("recompilar", saida))


CASA, SOBRE, DE_APP = "feita só para conferir a cópia", "Olá do servidor", "Aplicativo montado no aparelho"
SITE = {}


def site(para):
    """O APK de um site: a cópia abre com o servidor desligado; o ao vivo pede ao servidor, e cai na cópia quando ele some."""
    if not shutil.which("clonar"):
        AMBIENTE["PATH"] = clonagem.programa(os.path.join(PASTA, "bin"), "exec " + " ".join(clonagem.comando()) + ' "$@"')
    a, _, pedidos, parar = site_falso.servidor(trabalhador=para != "aovivo")
    try:
        c = converter("site-" + para, a, para)
        if para == "aovivo":
            del pedidos[:]
            SITE.update(pedidos=pedidos, parar=parar)
            porta = a.rsplit(":", 1)[1]
            adb("reverse", f"tcp:{porta}", f"tcp:{porta}")
    finally:
        if para != "aovivo":
            parar()
    return c


def cai_a_rede():
    exigir(any(p[2] == "/" and "Mobile" in p[3] for p in SITE["pedidos"]), "o app não pediu nada ao servidor: " + str(SITE["pedidos"][:3]))
    SITE["parar"]()
    adb("reverse", "--remove-all")
    toca("Sobre")


def dumper7():
    """Um APK com cara de Unreal: o Dumper-7 entra nele e carrega quando o app abre."""
    if not os.path.isfile(os.path.join(os.environ.get("MOTOR_DUMPER7", "/opt/bench/dumper7"), "android-arm64", "libDumper-7.so")):
        raise Pulado("sem o Dumper-7")
    if AMBIENTE["MOTOR_ABIS"] != "arm64-v8a":
        raise Pulado("o Dumper-7 é só para ARM64")
    c = os.path.join(PASTA, "amostras", "Unreal.apk")
    shutil.copy(converter("dumper7-base", pagina()), c)
    with zipfile.ZipFile(c, "a") as z:
        z.writestr("lib/arm64-v8a/libUE4.so", amostras.elf())
    return converter("dumper7", c, "dumper7")


CASOS = [
    ("pagina", lambda: converter("pagina", pagina()), palavra()),
    ("pagina-cor", lambda: converter("pagina", pagina()), cor(0.5)),
    ("c", lambda: converter("c", programa_c()), palavra()),
    ("flash", lambda: converter("flash", flash()), cor(0.1)),
    ("love", lambda: converter("love", love()), cor(0.5)),
    ("renpy", lambda: converter("renpy", renpy()), cor(0.3)),
    ("godot", lambda: converter("godot", godot()), cor(0.5)),
    ("rpgmaker2000", lambda: converter("rpgmaker2000", rpg_maker_2000()), desenho),
    ("j2me", lambda: converter("j2me", j2me()), cor(0.5)),
    ("director", lambda: converter("director", director()), fora_do_preto(0.25, 40)),
    ("nscripter", lambda: converter("nscripter", onscripter()), cor(0.3)),
    ("gdevelop", lambda: converter("gdevelop", gdevelop()), cor(0.5)),
    ("editado", editado, palavra("mudei")),
    ("site", lambda: site("apk"), roteiro((CASA, lambda: toca("Sobre")), (SOBRE, lambda: shell("input keyevent 4")), (CASA, lambda: toca("Aplicativo")), (DE_APP, None))),
    ("site-aovivo", lambda: site("aovivo"), roteiro((CASA, cai_a_rede), (SOBRE, None))),
    ("dumper7", dumper7, com_dumper),
]


def main():
    filtro = sys.argv[2:]
    for d in ("amostras", "saidas", "fotos"):
        os.makedirs(os.path.join(PASTA, d), exist_ok=True)
    feitos = []
    abis = shell("getprop ro.product.cpu.abilist").strip().split(",")
    AMBIENTE.setdefault("MOTOR_ABIS", "arm64-v8a" if "arm64-v8a" in abis or not abis[0] else abis[0])  # o emulador do Google traduz ARM64
    print(f"Android {shell('getprop ro.build.version.release').strip()}, {','.join(abis)}: APKs para {AMBIENTE['MOTOR_ABIS']}", flush=True)
    for nome, fazer, olhar in CASOS:
        if filtro and nome not in filtro:
            continue
        t0 = time.time()
        try:
            estado, porque = "ok", abrir(nome, fazer(), olhar)
        except Pulado as x:
            estado, porque = "pulado", str(x)
        except (Falhou, OSError, ValueError, KeyError, IndexError, struct.error, subprocess.SubprocessError) as x:
            estado, porque = "ERRO", f"{'' if isinstance(x, Falhou) else type(x).__name__ + ' '}{x}"
        feitos.append(estado)
        print(f"{estado:<7}{nome:<14}{time.time() - t0:6.1f}s  {porque}", flush=True)
    print(f"{feitos.count('ok')} certos, {feitos.count('ERRO')} errados, {feitos.count('pulado')} pulados")
    return 1 if "ERRO" in feitos else 0


if __name__ == "__main__":
    sys.exit(main())
