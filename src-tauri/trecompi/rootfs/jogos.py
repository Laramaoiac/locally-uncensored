"""Do jogo de PC para o APK.

`achar_jogo` olha um arquivo ou uma pasta e diz de que motor é o jogo;
`montar` põe o jogo no APK-modelo desse mesmo motor, com nome, pacote, ícone e
orientação do jogo, e assina. O código do jogo não muda: quem troca é o motor
de Windows/Linux pelo de Android.
"""

import configparser
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import urllib.parse
import zipfile
import zlib

import antigos
import apk
import formatos
import windows

AQUI = os.path.dirname(os.path.realpath(__file__))
MODELOS = os.environ.get("MOTOR_MODELOS", "/opt/bench/modelos")
MODELO_WINDOWS = os.environ.get("MOTOR_MODELO_WINDOWS", "/opt/bench/windows")  # grande: vem numa peça só dele
CACHE = os.environ.get("MOTOR_CACHE", os.path.expanduser("~/.cache/trecompi-motor"))
DIRPLAYER = os.environ.get("MOTOR_DIRPLAYER", "/opt/bench/dirplayer")
ONSCRIPTER = os.environ.get("MOTOR_ONSCRIPTER", "/opt/bench/onscripter")
RUFFLE_WEB = os.environ.get("MOTOR_RUFFLE_WEB", "/opt/bench/ruffle/web/selfhosted")
RENPY = os.environ.get("MOTOR_RENPY", "/opt/bench/renpy")
# ABIs que ficam no APK (vazio = todas as do modelo).
ABIS_APK = tuple(a for a in os.environ.get("MOTOR_ABIS", "arm64-v8a").split(",") if a)
LOVE_URL = "https://github.com/love2d/love-android/releases/download/{0}/love-{0}-android-embed-norecording.apk"
GODOT_URL = "https://github.com/godotengine/godot-builds/releases/download/{0}-stable/Godot_v{0}-stable_export_templates.tpz"
PAISAGEM, RETRATO, LIVRE, DE_QUEM_USA = 6, 7, 10, 13  # a última respeita a trava de rotação do aparelho
MOTORES_APK = {"renpy": "Ren'Py", "love": "LÖVE", "godot": "Godot", "web": "HTML5", "rpgmaker": "RPG Maker MV/MZ",
               "easyrpg": "RPG Maker 2000/2003", "gdevelop": "GDevelop", "j2me": "J2ME", "swf": "Flash", "director": "Director/Shockwave", "onscripter": "NScripter", "windows": "Windows"}


class SemModelo(Exception):
    """Falta o APK-modelo deste motor na bancada (e não deu para baixar)."""


class NaoDa(Exception):
    """O jogo foi reconhecido, mas não dá para montar o APK dele."""


class Jogo:
    def __init__(self, motor, raiz, nome, versao=(), orientacao=PAISAGEM, icone=None, inicio="index.html", teclas="",
                 avisos=()):
        self.motor, self.raiz, self.nome, self.versao = motor, raiz, nome, tuple(versao)
        self.orientacao, self.icone, self.inicio, self.teclas = orientacao, icone, inicio, teclas
        self.avisos = list(avisos)
        # A cópia de um site: o endereço dele, o nome do pacote, e se o APK abre o site de verdade.
        self.site, self.pacote, self.vivo = None, None, False

    @property
    def motor_nome(self):
        v = ".".join(map(str, self.versao))
        return (MOTORES_APK[self.motor].split(" MV")[0] if v else MOTORES_APK[self.motor]) + (f" {v}" if v else "")


def pacote_de(nome):
    base = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_")[:40].strip("_")
    if not base:
        base = f"jogo_{zlib.crc32(nome.encode()):08x}"
    return "org.trecompi." + (base if base[0].isalpha() else "j" + base)


def _filho(pasta, *nomes):
    """O caminho de PASTA/nome1/nome2 sem diferenciar maiúsculas, ou None."""
    for nome in nomes:
        try:
            achado = next((a for a in os.listdir(pasta) if a.lower() == nome.lower()), None)
        except OSError:
            return None
        if achado is None:
            return None
        pasta = os.path.join(pasta, achado)
    return pasta


def _ler(caminho, n=1 << 20):
    try:
        with open(caminho, "rb") as f:
            return f.read(n).decode("utf-8-sig", "replace")
    except OSError:
        return ""


def _json(caminho):
    try:
        d = json.loads(_ler(caminho, 64 << 20)) if caminho else {}
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _pastas(raiz, fundo=3):
    """RAIZ e as pastas dentro dela, de cima para baixo."""
    fila = [(raiz, 0)]
    while fila:
        p, n = fila.pop(0)
        yield p
        if n < fundo:
            try:
                subs = sorted(e.path for e in os.scandir(p) if e.is_dir(follow_symlinks=False))
            except OSError:
                subs = []
            fila += [(s, n + 1) for s in subs if os.path.basename(s).lower() not in ("node_modules", "locales", ".git")]


def _exe_do_jogo(pasta):
    ruins = ("unins", "setup", "crash", "notification", "dxwebsetup", "vcredist", "python", "pythonw", "zsync", "elevate")
    try:
        exes = [e for e in os.scandir(pasta) if e.is_file() and e.name.lower().endswith(".exe")
                and not e.name.lower().startswith(ruins)]
    except OSError:
        return None
    return max(exes, key=lambda e: e.stat().st_size).path if exes else None


def _icone(*caminhos):
    """O primeiro ícone que servir (PNG ou .exe), quadrado."""
    for c in caminhos:
        if not c or not os.path.isfile(c):
            continue
        d = formatos.icone_exe(c) if c.lower().endswith(".exe") else open(c, "rb").read() if c.lower().endswith(".png") else None
        d = d and formatos.quadrado(d)
        if d:
            return d
    return None


def _limpo(caminho):
    n = os.path.basename(caminho.rstrip("/"))
    n = re.sub(r"\.(exe|love|swf|dcr|dxr|dir|pck|zip|html?|asar|nw|jar|x86_64|x86|sh|7z|rar)$", "", n, flags=re.I)
    n = re.sub(r"[-_ ]?(v?\d+(\.\d+)+\w*)?[-_ ]?(pc|win(dows)?(32|64)?|linux|mac|market|x64|x86)?$", "", n, flags=re.I) or n
    return n.replace("_", " ").strip() or "Jogo"


# ─── reconhecer ─────────────────────────────────────────────────────────────


def _renpy(p):
    eng, jogo = _filho(p, "renpy"), _filho(p, "game")
    if not eng or not jogo or not (os.path.isfile(os.path.join(eng, "__init__.py")) or os.path.isdir(os.path.join(eng, "common"))):
        return None
    versao = ()
    m = re.search(r"version\s*=\s*u?['\"](\d+)\.(\d+)\.(\d+)", _ler(os.path.join(eng, "vc_version.py")))
    m = m or re.search(r"version_tuple\s*=\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", _ler(os.path.join(eng, "__init__.py")))
    if m:
        versao = tuple(map(int, m.groups()))
    elif _filho(p, "lib"):  # py3-... desde o Ren'Py 8
        versao = (8,) if any("py3" in a for a in os.listdir(_filho(p, "lib"))) else (7,)
    nome = None
    m = re.search(r"config\.name\s*=\s*_?\(?\s*u?[\"'](.+?)[\"']\s*\)?\s*$", _ler(os.path.join(jogo, "options.rpy")), re.M)
    if m:
        nome = m.group(1)
    exe = _exe_do_jogo(p)
    if not nome:
        sh = [a for a in os.listdir(p) if a.lower().endswith((".sh", ".py"))]
        nome = os.path.splitext(sh[0])[0] if sh else _limpo(exe or p)
    w = _filho(jogo, "gui", "window_icon.png")
    larg = re.search(r"gui\.init\(\s*(\d+)\s*,\s*(\d+)", _ler(os.path.join(jogo, "gui.rpy")))
    ori = RETRATO if larg and int(larg[1]) < int(larg[2]) else PAISAGEM
    return Jogo("renpy", p, nome, versao, ori, _icone(w, exe))


def _web(p):
    ini = _filho(p, "index.html")
    if not ini:
        return None
    js = _filho(p, "js")
    exe = _exe_do_jogo(p) or _exe_do_jogo(os.path.dirname(p))
    if js and (_filho(js, "rpg_core.js") or _filho(js, "rmmz_core.js")):
        nome = _json(_filho(p, "data", "System.json")).get("gameTitle") or _limpo(exe or p)
        versao = ("MV",) if _filho(js, "rpg_core.js") else ("MZ",)
        return Jogo("rpgmaker", p, nome, versao, PAISAGEM, _icone(_filho(p, "icon", "icon.png"), exe),
                    os.path.basename(ini))
    j = _gdevelop(p, ini, exe)
    if j:
        return j
    pagina = _ler(ini)
    if re.search(r"""src\s*=\s*["'][^"']+\.(ts|tsx|jsx)["']""", pagina):
        return None  # código que ainda precisa ser montado: a página pronta está em dist/ ou não existe
    t = re.search(r"<title[^>]*>\s*([^<]+?)\s*</title>", pagina, re.I)
    pac = _json(_filho(p, "package.json"))
    jan = pac.get("window") if isinstance(pac.get("window"), dict) else {}
    nome = jan.get("title") or pac.get("productName") or (t and t.group(1)) or pac.get("name") or _limpo(exe or p)
    toque, tecla, lido = False, False, 0
    for raiz, dirs, arqs in os.walk(p):
        dirs[:] = [d for d in dirs if d != "node_modules"]
        for a in arqs:
            if a.lower().endswith((".js", ".html", ".mjs")) and lido < 40 << 20:
                with open(os.path.join(raiz, a), "rb") as f:
                    d = f.read(12 << 20)
                lido += len(d)
                toque = toque or b"touchstart" in d or b"pointerdown" in d
                tecla = tecla or b"keydown" in d
    larg, alt = jan.get("width"), jan.get("height")
    ori = LIVRE if not (isinstance(larg, int) and isinstance(alt, int)) else RETRATO if larg < alt else PAISAGEM
    return Jogo("web", p, nome, (), ori, _icone(_filho(p, "icon.png"), _filho(p, "icon", "icon.png"), exe),
                os.path.basename(ini), "Z X SPACE ENTER" if tecla and not toque else "")


_TECLAS_GD = {"Space": "SPACE", "Return": "ENTER", "LShift": "SHIFT", "RShift": "SHIFT", "Escape": "ESCAPE"}


def _gdevelop(p, ini, exe):
    dados = _filho(p, "data.js")
    d = antigos.gdevelop_dados(_ler(dados, 256 << 20)) if dados else None
    if not d:
        return None
    pr = d[0].get("properties") or {}
    ori = {"portrait": RETRATO, "landscape": PAISAGEM}.get(pr.get("orientation"), LIVRE)
    if ori == LIVRE and all(isinstance(pr.get(k), int) for k in ("windowWidth", "windowHeight")):
        ori = RETRATO if pr["windowWidth"] < pr["windowHeight"] else PAISAGEM
    codigo = "".join(_ler(e.path, 32 << 20) for e in sorted(os.scandir(p), key=lambda e: e.name) if re.fullmatch(r"code\d*\.js", e.name))
    tudo = json.dumps(d[0].get("layouts", []))
    toque = re.search(r"isMouseButton|TouchStarted|cursorOnObject|Multitouch|Joystick|PanelSpriteButton", codigo + tudo)
    pedidas = [_TECLAS_GD.get(t, t.upper()) for t in re.findall(r"""(?:isKeyPressed|wasKeyReleased|wasKeyJustPressed)\([^,()]+(?:\(\))?,\s*"(\w+)""", codigo)]
    if re.search(r"PlatformerObjectBehavior|TopDownMovementBehavior", tudo):
        pedidas.append("SPACE")
    teclas = " ".join(dict.fromkeys(t for t in pedidas if len(t) == 1 or t in _TECLAS_GD.values()))
    j = Jogo("gdevelop", p, pr.get("name") or _limpo(exe or p), (), ori, _icone(_filho(p, "icon.png"), exe), os.path.basename(ini),
             "" if toque else " ".join(teclas.split()[:6]) or ("Z X SPACE ENTER" if pedidas else ""))
    j.projeto = d[0]
    return j


def _j2me(caminho):
    """O jogo de celular antigo de um .jar, ou None."""
    try:
        mf, tela, icone = antigos.j2me_ler(caminho)
    except (KeyError, zipfile.BadZipFile, OSError, RuntimeError):
        return None
    if "MIDlet-1" not in mf:
        return None
    j = Jogo("j2me", caminho, mf.get("MIDlet-Name") or mf["MIDlet-1"].split(",")[0].strip() or _limpo(caminho), (), LIVRE if tela[0] <= tela[1] else PAISAGEM,
             icone and formatos.quadrado(icone))
    j.tela = tela
    v = mf.get("MIDlet-Version", "")
    j.numero = v if re.fullmatch(r"[\d.]{1,20}", v) else "1.0"
    return j


def _love(fonte, nome):
    """FONTE: função que lê um arquivo do jogo pelo nome (ou None)."""
    if fonte("main.lua") is None:
        return None
    conf = (fonte("conf.lua") or b"").decode("utf-8", "replace")
    v = re.search(r"\.version\s*=\s*[\"'](\d+)\.(\d+)", conf)
    t = re.search(r"(?:window\.|\.)title\s*=\s*[\"']([^\"']+)[\"']", conf)
    larg, alt = (re.search(rf"(?:window|screen)\.{k}\s*=\s*(\d+)", conf) for k in ("width", "height"))
    ori = RETRATO if larg and alt and int(larg[1]) < int(alt[1]) else PAISAGEM
    ic = re.search(r"\.icon\s*=\s*[\"']([^\"']+)[\"']", conf)
    ic = ic and fonte(ic[1])
    toque = b"love.touch" in (fonte("main.lua") or b"") or b"touchpressed" in (fonte("main.lua") or b"")
    return Jogo("love", None, t[1] if t else nome, (int(v[1]), int(v[2])) if v else (), ori, ic and formatos.quadrado(ic),
                avisos=[] if toque else ["O jogo pode precisar de teclado ou controle: o código não usa toque na tela."])


def _love_zip(caminho):
    try:
        with zipfile.ZipFile(caminho) as z:
            nomes = set(z.namelist())
            j = _love(lambda n: z.read(n) if n in nomes else None, _limpo(caminho))
    except (zipfile.BadZipFile, OSError, RuntimeError):
        return None
    if j:
        j.raiz = caminho
        if caminho.lower().endswith(".exe") and not j.icone:
            j.icone = _icone(caminho)
    return j


def _icone_godot(k, nome):
    """O ícone do projeto: o próprio PNG, ou o que o Godot importou (.ctex/.stex) dele."""
    try:
        if nome in k.arquivos and nome.endswith(".png"):
            return formatos.quadrado(k.ler(nome))
        base = os.path.basename(nome)
        for n in sorted(k.arquivos):
            if os.path.basename(n).startswith(base + "-") and n.endswith((".ctex", ".stex")):
                d = k.ler(n)
                p = max(d.find(b"\x89PNG\r\n"), d.find(b"RIFF"))
                if p < 0:
                    continue
                if d[p:p + 4] == b"RIFF":
                    d = d[p:p + 8 + formatos.u32(d, p + 4)]
                    larg, alt = formatos.medida_webp(d)
                    return d if larg == alt and larg else None
                return formatos.quadrado(d[p:])
    except (formatos.Erro, formatos.struct.error, OSError):
        pass
    return None


def _godot(caminho):
    try:
        k = formatos.Pck(caminho)
    except (formatos.Erro, OSError, ValueError, IndexError, formatos.struct.error):
        return None
    pr = {} if k.cifrado else k.projeto()
    ori = pr.get("display/window/handheld/orientation", 0)
    if isinstance(ori, str):
        ori = {"portrait": 1, "sensor_landscape": 4, "sensor_portrait": 5, "sensor": 6}.get(ori, 0)
    exe = caminho if caminho.lower().endswith(".exe") else os.path.splitext(caminho)[0] + ".exe"
    ic = pr.get("application/config/icon", "")
    ic = _icone_godot(k, ic[6:]) if isinstance(ic, str) and ic.startswith("res://") and not k.cifrado else None
    j = Jogo("godot", caminho, pr.get("application/config/name") or _limpo(caminho), k.motor,
             {0: PAISAGEM, 1: RETRATO, 2: 8, 3: 9, 4: PAISAGEM, 5: RETRATO, 6: LIVRE}.get(ori, PAISAGEM), ic or _icone(exe))
    if k.cifrado or k.algum_cifrado():
        raise NaoDa("o .pck do jogo está cifrado: sem a chave do desenvolvedor o conteúdo não abre")
    nomes = k.arquivos
    if any(n.endswith(".dll") for n in nomes) or any(n.startswith((".mono/", ".godot/mono/")) for n in nomes):
        raise NaoDa("jogo Godot em C#: o modelo comum de Android não roda C#")
    if any(n.endswith((".gdextension", ".gdnlib")) for n in nomes):
        j.avisos.append("O jogo usa extensões nativas (.gdextension) do PC: elas não existem no Android e o jogo pode não abrir.")
    return j


def _easyrpg(p):
    ldb = _filho(p, "RPG_RT.ldb")
    if not ldb or not _filho(p, "RPG_RT.lmt"):
        return None
    cfg = configparser.ConfigParser(interpolation=None, strict=False)
    ini = _filho(p, "RPG_RT.ini")
    nome, completo = None, False
    if ini:
        with open(ini, "rb") as f:
            bruto = f.read(65536)
        for cod in ("utf-8", "cp932", "cp1252"):
            try:
                cfg.read_string(bruto.decode(cod))
                nome = cfg.get("RPG_RT", "GameTitle", fallback=None)
                completo = cfg.get("RPG_RT", "FullPackageFlag", fallback="0").strip() == "1"
                break
            except (UnicodeDecodeError, configparser.Error):
                continue
    return Jogo("easyrpg", p, nome or _limpo(p), (), PAISAGEM, _icone(_filho(p, "RPG_RT.exe")),
                avisos=[] if completo else ["O jogo pode precisar do RTP do RPG Maker (imagens e sons padrão): "
                                            "se faltar algo, copie o RTP para a pasta do jogo e rode de novo."])


def _swf(caminho):
    with open(caminho, "rb") as f:
        d = f.read(64)
    larg = alt = 0
    if d[:3] == b"FWS" and len(d) > 21:
        n = d[8] >> 3
        bits = "".join(f"{b:08b}" for b in d[8:8 + (5 + 4 * n + 7) // 8])
        v = [int(bits[5 + i * n:5 + (i + 1) * n] or "0", 2) for i in range(4)]
        larg, alt = v[1] - v[0], v[3] - v[2]
    return Jogo("swf", caminho, _limpo(caminho), (d[3],), RETRATO if larg and larg < alt else PAISAGEM,
                teclas="Z X SPACE ENTER")


def roteiro_ns(p):
    """O roteiro de um jogo NScripter que está na pasta P, em texto (bytes), ou None."""
    for n in ("0.txt", "00.txt", "nscript.dat"):
        c = _filho(p, n)
        if c and os.path.isfile(c):
            with open(c, "rb") as f:
                d = f.read(64 << 20)
            if n.endswith(".dat"):
                d = bytes(b ^ 0x84 for b in d)
            if re.search(rb"(?m)^[ \t]*\*define\b", d) and re.search(rb"(?m)^[ \t]*\*start\b|^[ \t:]*game\b", d):
                return d
    return None


def _onscripter(p):
    d = roteiro_ns(p)
    if d is None:
        return None
    try:
        d.decode("utf-8")
        cod = "utf8"
    except UnicodeDecodeError:
        cod = "sjis"
        for c in ("cp932", "gbk"):
            try:
                d.decode(c)
                cod = {"cp932": "sjis", "gbk": "gbk"}[c]
                break
            except UnicodeDecodeError:
                continue
    j = Jogo("onscripter", p, _limpo(p), (), PAISAGEM, _icone(_exe_do_jogo(p)), "onsyuri.html", teclas="ENTER CTRL ESC")
    j.codificacao = cod
    return j


def filme_director(caminho):
    """Um filme do Director (.dir, .dxr, .dcr), e não um elenco (.cst, .cxt, .cct)."""
    with open(caminho, "rb") as f:
        cab = f.read(12)
    return cab[:4] in (b"RIFX", b"XFIR") and cab[8:] in (b"MV93", b"39VM", b"FGDM", b"MDGF")


def _director(caminho, pasta=None):
    j = Jogo("director", caminho, _limpo(caminho), (), PAISAGEM, teclas="SPACE ENTER",
                avisos=["O filme roda no DirPlayer, que ainda não faz tudo do Shockwave: abra e confira cada parte do jogo."])
    j.pasta = pasta
    return j


def _pasta(p, soltar):
    """O jogo que está em P (sem olhar subpastas), ou None."""
    j = _renpy(p) or _easyrpg(p)
    if j:
        return j
    asar = _filho(p, "resources", "app.asar") or _filho(p, "app.asar")
    if asar:
        dest = soltar("asar")
        formatos.abrir_asar(asar, lambda n, b: _gravar(dest, n, b))
        j = achar_jogo(dest, soltar)
        if j and j.motor in ("web", "rpgmaker", "gdevelop"):
            j.icone = j.icone or _icone(_exe_do_jogo(p))
            j.avisos.append("App Electron: funciona se o jogo não usar o Node.js (arquivos e janelas do PC).")
            return j
    nw = _filho(p, "package.nw")
    if nw and zipfile.is_zipfile(nw):
        dest = soltar("nw")
        _abrir_zip(nw, dest)
        j = achar_jogo(dest, soltar)
        if j:
            return j
    j = _web(p) or _onscripter(p)
    if j:
        return j
    if os.path.isfile(os.path.join(p, "main.lua")):
        def fonte(n):
            c = os.path.join(p, n)
            return open(c, "rb").read() if os.path.isfile(c) else None
        j = _love(fonte, _limpo(p))
        if j:
            j.raiz = p
            return j
    arqs = sorted((e for e in os.scandir(p) if e.is_file()), key=lambda e: -e.stat().st_size)
    for e in arqs:
        low = e.name.lower()
        if low.endswith(".pck"):
            j = _godot(e.path)
        elif low.endswith(".love"):
            j = _love_zip(e.path)
        elif low.endswith((".exe", ".x86_64", ".x86", ".appimage")):
            j = _de_programa(e.path)
        if j:
            return j
    filmes = [e.path for e in arqs if e.name.lower().endswith((".dir", ".dxr", ".dcr")) and filme_director(e.path)]
    if filmes:
        # O que abre o jogo costuma ter um destes nomes; senão, o maior.
        return _director(next((c for c in filmes if re.match(r"(start|main|index|launch|load|intro|menu|inicio)", os.path.basename(c), re.I)), filmes[0]), p)
    swfs = [e.path for e in arqs if e.name.lower().endswith(".swf")]
    if swfs:
        return _swf(swfs[0])
    return None


def _de_programa(caminho):
    """Um jogo fundido no executável: Godot com o .pck dentro ou LÖVE com o .love."""
    with open(caminho, "rb") as f:
        f.seek(0, 2)
        if f.tell() < 64:
            return None
        f.seek(-4, 2)
        if f.read(4) == b"GDPC":
            return _godot(caminho)
    return _love_zip(caminho) if zipfile.is_zipfile(caminho) else None


def achar_jogo(caminho, soltar):
    """O Jogo de um arquivo ou pasta, ou None. SOLTAR(nome) dá uma pasta para abrir pacotes."""
    if os.path.isdir(caminho):
        for p in _pastas(caminho):
            j = _pasta(p, soltar)
            if j:
                return j
        return None
    low = caminho.lower()
    with open(caminho, "rb") as f:
        cab = f.read(16)
    if cab[:4] == b"GDPC":
        return _godot(caminho)
    if cab[:3] in (b"FWS", b"CWS", b"ZWS"):
        return _swf(caminho)
    if filme_director(caminho):
        return _director(caminho)
    if cab[:2] == b"MZ" or cab[:4] == b"\x7fELF":
        return _de_programa(caminho)
    if low.endswith((".html", ".htm")):
        dest = soltar("html")
        shutil.copy(caminho, os.path.join(dest, "index.html"))
        j = _web(dest)
        j.nome = _limpo(caminho) if j.nome == _limpo(dest) else j.nome
        return j
    if low.endswith(".asar"):
        dest = soltar("asar")
        formatos.abrir_asar(caminho, lambda n, b: _gravar(dest, n, b))
        return achar_jogo(dest, soltar)
    if zipfile.is_zipfile(caminho):
        return _j2me(caminho) or _love_zip(caminho)
    return None


def _gravar(pasta, nome, dados):
    partes = [x for x in nome.replace("\\", "/").split("/") if x not in ("", ".")]
    if not partes or ".." in partes:
        return
    dest = os.path.join(pasta, *partes)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(dados)


def _abrir_zip(arq, pasta):
    with zipfile.ZipFile(arq) as z:
        for i in z.infolist():
            if not i.is_dir():
                _gravar(pasta, i.filename, z.read(i))


# ─── modelos ────────────────────────────────────────────────────────────────


def _versao(t):
    return tuple(int(x) for x in re.findall(r"\d+", t)[:3])


def na_bancada(prefixo, maior=None):
    """Os APKs-modelo PREFIXO-<versão>.apk da bancada e do cache, o mais novo primeiro."""
    achados = []
    for pasta in (MODELOS, MODELO_WINDOWS, CACHE):
        try:
            nomes = os.listdir(pasta)
        except OSError:
            continue
        for n in nomes:
            m = re.fullmatch(re.escape(prefixo) + r"-([\d.]+)\.apk", n)
            if m and (maior is None or _versao(m[1])[0] == maior):
                achados.append((_versao(m[1]), os.path.join(pasta, n)))
    return sorted(achados, reverse=True)


def _baixar(url, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with formatos.pedir(url) as r, open(dest + ".parcial", "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    apk.conferir(dest + ".parcial")
    os.replace(dest + ".parcial", dest)


def modelo_love(versao, dizer):
    maior = versao[0] if versao else 11
    if maior not in (0, 11):
        raise NaoDa(f"LÖVE {'.'.join(map(str, versao))}: o APK-modelo só existe para o LÖVE 11")
    if maior == 0:
        raise NaoDa(f"o jogo é do LÖVE {'.'.join(map(str, versao))}, e o Android só tem o 11: as funções mudaram e ele não abriria")
    ok = na_bancada("love", 11)
    if ok:
        return ok[0][1]
    dest = os.path.join(CACHE, "love-11.5.apk")
    dizer("baixando o modelo do LÖVE 11.5 (7 MB)")
    try:
        _baixar(LOVE_URL.format("11.5"), dest)
    except (OSError, apk.ErroApk) as x:
        raise SemModelo(f"o modelo do LÖVE não está na bancada e não deu para baixar ({x})") from x
    return dest


def modelo_godot(versao, dizer):
    a, b, c = (tuple(versao) + (0, 0, 0))[:3]
    if a < 3:
        raise NaoDa(f"Godot {a}.{b}: antigo demais, o Android atual não roda")
    v = f"{a}.{b}" + (f".{c}" if c else "")
    for pasta in (MODELOS, CACHE):
        p = os.path.join(pasta, f"godot-{v}.apk")
        if os.path.isfile(p):
            return p
    dest = os.path.join(CACHE, f"godot-{v}.apk")
    dizer(f"baixando o modelo do Godot {v} (só a parte do Android)")
    try:
        with zipfile.ZipFile(io.BufferedReader(formatos.NaRede(GODOT_URL.format(v)), 1 << 20)) as z:
            nome = next(n for n in z.namelist() if n.endswith("android_release.apk"))
            os.makedirs(CACHE, exist_ok=True)
            with z.open(nome) as f, open(dest + ".parcial", "wb") as g:
                shutil.copyfileobj(f, g, 1 << 20)
        apk.conferir(dest + ".parcial")
        os.replace(dest + ".parcial", dest)
    except StopIteration:
        raise NaoDa(f"os modelos do Godot {v} não trazem o do Android") from None
    except (OSError, zipfile.BadZipFile, formatos.Erro, apk.ErroApk) as x:
        raise SemModelo(f"o modelo do Godot {v} não está na bancada e não deu para baixar ({x})") from x
    return dest


def modelo_renpy(versao):
    maior = 8 if not versao or versao[0] >= 8 else 7
    ok = na_bancada("renpy", maior)
    if not ok:
        raise SemModelo(f"falta o modelo do Ren'Py {maior}")
    # O modelo mais velho que ainda seja da versão do jogo ou mais novo: menos mudanças.
    servem = [x for x in ok if x[0] >= tuple(versao)]
    return (servem[-1] if servem else ok[0])[1]


def modelo_windows():
    ok = na_bancada("windows")
    if not ok:
        raise SemModelo('falta o modelo dos jogos de Windows: toque em "Baixar complementos" no app')
    return ok[0][1]


def modelo_easyrpg():
    ok = na_bancada("easyrpg")
    if not ok:
        raise SemModelo("falta o modelo do EasyRPG")
    return ok[0][1]


# ─── montar ─────────────────────────────────────────────────────────────────


class Montador:
    """Copia um APK-modelo trocando a identidade e pondo o jogo dentro."""

    def __init__(self, modelo, dest, tirar=()):
        self.z = zipfile.ZipFile(modelo)
        self.m = apk.Manifesto(self.z.read("AndroidManifest.xml"))
        self.tab = apk.Tabela(self.z.read("resources.arsc"))
        self.dest, self.tirar, self.trocas = dest, tuple(tirar), {}
        self.w = apk.EscritorApk(dest + ".parcial")

    def identidade(self, jogo, versao="1.0", codigo=1):
        pacote = jogo.pacote or pacote_de(jogo.nome)
        velho = self.m.renomear_pacote(pacote)
        self.tab.renomear_pacote(velho, pacote)
        self.m.rotular(jogo.nome)
        self.m.versao(versao, codigo)
        self.m.orientar(jogo.orientacao)
        self.m.sdk_minimo(apk.MIN_SDK_V2)
        if jogo.site:
            self.m.aplicacao.tirar("appCategory")  # o modelo se diz jogo
        if jogo.icone:
            self.icone(jogo.icone)
        return pacote

    def icone(self, png):
        for no in [self.m.aplicacao, *self.m.lancadores()]:
            no.tirar("roundIcon")
            a = no.atr("icon")
            if a is None or a.tipo != apk.REFERENCIA:
                continue
            self.tab.so_imagens(a.dado)
            for arq in self.tab.arquivos(a.dado):
                if arq.lower().endswith((".png", ".webp")):
                    self.trocas[arq] = png

    def por(self, nome, origem, comprimir=None):
        self.w.por(nome, origem, comprimir)

    def terminar(self, chave):
        try:
            self.w.por("AndroidManifest.xml", self.m.gravar(), True)
            self.w.por("resources.arsc", self.tab.gravar(), False)
            for nome, dados in self.trocas.items():
                self.w.por(nome, dados, False)
            abis = {i.split("/")[1] for i in self.z.namelist() if i.startswith("lib/") and i.count("/") > 1}
            ficam = [a for a in ABIS_APK if a in abis] or list(abis)
            for i in self.z.infolist():
                n = i.filename
                if n in self.w.nomes or n.endswith("/") or n.startswith(self.tirar) or \
                        (n.startswith("META-INF/") and re.search(r"\.(SF|RSA|DSA|EC|MF)$", n)) or \
                        (n.startswith("lib/") and n.count("/") > 1 and n.split("/")[1] not in ficam):
                    continue
                self.w.copiar(self.z, i)
            self.w.fechar()
        except BaseException:
            self.w.abortar()
            os.remove(self.dest + ".parcial")
            raise
        finally:
            self.z.close()
        os.replace(self.dest + ".parcial", self.dest)
        apk.assinar(self.dest, chave)


# O que não vai para dentro de uma página publicada: o motor de PC, o que é do desenvolvedor e o que é segredo.
FORA_WEB = re.compile(r"^save/|(^|/)limpa\.json$|(^|/)(node_modules|\.git|\.github|\.vscode|\.idea|locales|swiftshader)/|\.(exe|dll|pdb|so|dylib|pak|bin\.br|lnk)$|"
                      r"(^|/)(icudtl\.dat|natives_blob\.bin|snapshot_blob\.bin|v8_context_snapshot\.bin|debug\.log)$|"
                      r"(^|/)(\.env[^/]*|\.npmrc|\.htpasswd|id_(rsa|dsa|ecdsa|ed25519)[^/]*|credentials[^/]*|secrets?\.[^/]*)$|\.(pem|p12|pfx|jks|keystore)$", re.I)


def arquivos(pasta, fora=None):
    """(caminho relativo, caminho) de cada arquivo de PASTA, sem os que FORA casa."""
    for raiz, dirs, arqs in os.walk(pasta):
        dirs.sort()
        for a in sorted(arqs):
            c = os.path.join(raiz, a)
            rel = os.path.relpath(c, pasta).replace(os.sep, "/")
            if os.path.isfile(c) and not (fora and fora.search(rel)):
                yield rel, c


def arquivos_web(jogo):
    """({caminho: arquivo ou bytes} da página, avisos)."""
    if jogo.site:  # tudo ali foi o próprio site que entregou
        return dict(arquivos(jogo.raiz)), []
    if jogo.motor == "director":
        return arquivos_director(jogo), []
    if jogo.motor == "onscripter":
        return arquivos_onscripter(jogo)
    if jogo.motor != "swf":
        achados = dict(arquivos(jogo.raiz, FORA_WEB))
        fora = [r for r, _ in arquivos(jogo.raiz) if r not in achados and re.search(r"(^|/)(\.env|id_|credentials|secrets?\.)|\.(pem|p12|pfx|jks|keystore)$", r, re.I)]
        return achados, [f"Deixei de fora o que parece segredo: {', '.join(fora[:5])}."] if fora else []
    if not os.path.isfile(os.path.join(RUFFLE_WEB, "ruffle.js")):
        raise SemModelo("falta o Ruffle para web")
    nome = json.dumps(jogo.nome, ensure_ascii=False)[1:-1].replace("<", "&lt;")
    r = {"index.html": PAGINA_SWF.replace("{nome}", nome).encode(), "jogo.swf": jogo.raiz}
    for rel, c in arquivos(RUFFLE_WEB, re.compile(r"\.(map|md|d\.ts)$|package\.json$")):
        r["ruffle/" + rel] = c
    # Um jogo em vários .swf carrega os outros pelo nome, da mesma pasta.
    for e in os.scandir(os.path.dirname(jogo.raiz)):
        if e.is_file() and e.path != jogo.raiz and e.name.lower().endswith((".swf", ".xml", ".mp3", ".flv", ".txt")):
            r[e.name] = e.path
    return r, []


def arquivos_director(jogo):
    if not os.path.isfile(os.path.join(DIRPLAYER, "dirplayer-polyfill.js")):
        raise SemModelo("falta o DirPlayer")
    filme = os.path.basename(jogo.raiz)
    r = {"index.html": PAGINA_DIRECTOR.replace("{nome}", html.escape(jogo.nome)).replace("{filme}", html.escape(urllib.parse.quote(filme))).encode(), filme: jogo.raiz}
    for rel, c in arquivos(DIRPLAYER, re.compile(r"\.map$|package\.json$|(^|/)index\.html$|\.py$")):
        r[rel] = c
    # Os elencos, os outros filmes e o que o Lingo abre pelo nome ficam na mesma pasta.
    for rel, c in arquivos(jogo.pasta) if jogo.pasta else ():
        if rel not in r and re.search(r"\.(dir|dxr|dcr|cst|cxt|cct|w3d|swf|txt|xml|ini|mp3|wav|aif+|swa|png|jpe?g|gif|bmp)$", rel, re.I):
            r[rel] = c
    return r


def arquivos_onscripter(jogo):
    if not os.path.isfile(os.path.join(ONSCRIPTER, "onsyuri.wasm")):
        raise SemModelo("falta o OnscripterYuri")
    r, avisos = {}, []
    for rel, c in arquivos(jogo.raiz, re.compile(r"(^|/)(envdata|gloval\.sav|global\.sav|save\d+\.dat)$|\.(exe|dll|bat|lnk)$", re.I)):
        r[rel] = c
    if not any(n.lower() == "default.ttf" for n in r):
        fonte = next((c for n, c in r.items() if "/" not in n and n.lower().endswith((".ttf", ".ttc", ".otf"))), os.path.join(ONSCRIPTER, "default.ttf"))
        r["default.ttf"] = fonte
        avisos.append("O jogo não traz a letra dele (default.ttf): usei uma livre, então o texto pode ficar com outro desenho.")
    indice = {"title": jogo.nome, "gamedir": "/onsyuri/jogo", "savedir": "/onsyuri_save/jogo", "args": [f"--enc:{jogo.codificacao}"], "lazyload": True,
              "files": [{"path": n, "url": "jogo/" + urllib.parse.quote(n)} for n in sorted(r)]}
    pagina = _ler(os.path.join(ONSCRIPTER, "onsyuri.html"))
    # Tudo roda sem internet; o JSZip de fora só servia para copiar os saves para o computador.
    pagina = re.sub(r"<script[^>]*src=\"https?://[^>]*></script>", "", pagina)
    pagina = re.sub(r"<title>.*?</title>", lambda _: f'<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no"><title>{html.escape(jogo.nome)}</title>', pagina)
    fora = {"jogo/" + n: c for n, c in r.items()}
    fora.update({n: os.path.join(ONSCRIPTER, n) for n in ("onsyuri.js", "onsyuri.wasm")})
    fora.update({"onsyuri.html": pagina.encode(), "onsyuri_index.json": json.dumps(indice, ensure_ascii=False).encode()})
    return fora, avisos


def _montar_web(jogo, dest, chave, dizer, soltar):
    lista, avisos = arquivos_web(jogo)
    jogo.avisos += avisos
    m = Montador(os.path.join(AQUI, "modelo-web.apk"), dest)
    m.identidade(jogo)
    for rel, origem in lista.items():
        m.por("assets/www/" + rel, origem)
    m.por("assets/trecompi-arquivos.txt", "\n".join(lista).encode() + b"\n")
    m.por("assets/trecompi.properties", (f"inicio={'index.html' if jogo.motor in ('swf', 'director') else jogo.inicio}\nteclas={jogo.teclas}\n" + ("site=1\n" if jogo.site else "") +
                                         (f"aovivo={jogo.site}\n" if jogo.vivo else "")).encode())
    m.terminar(chave)
    return len(lista)


PAGINA_DIRECTOR = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no">
<title>{nome}</title>
<style>html,body{margin:0;height:100%;background:#000;overflow:hidden}embed,[data-dirplayer-mount]{display:block;width:100vw;height:100vh}</style>
</head>
<body>
<embed src="{filme}" type="application/x-director" width="100vw" height="100vh">
<script src="dirplayer-polyfill.js"></script>
<script>
// O DirPlayer desenha o palco no tamanho original. A página fica com a largura em que ele cabe
// inteiro, e o navegador a aumenta ou encolhe até a tela: assim o toque cai no lugar certo.
var usada = 0;
setInterval(function () {
  var c = document.querySelector("canvas[data-dp-stage]");
  if (!c || !c.width || !c.height) return;
  var deitada = matchMedia("(orientation: landscape)").matches, w = screen.width, h = screen.height;
  if (deitada !== w > h) { var t = w; w = h; h = t; }
  var larg = Math.ceil(Math.max(c.width, c.height * w / h));
  if (larg === usada) return;
  usada = larg;
  document.querySelector("meta[name=viewport]").content = "width=" + larg + ",user-scalable=no";
}, 300);
</script>
</body>
</html>
"""

PAGINA_SWF = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no">
<title>{nome}</title>
<style>html,body{margin:0;height:100%;background:#000;overflow:hidden}ruffle-player,ruffle-object,#jogo{width:100vw;height:100vh;display:block}</style>
</head>
<body>
<div id="jogo"></div>
<script>
window.RufflePlayer = window.RufflePlayer || {};
window.RufflePlayer.config = {autoplay: "on", unmuteOverlay: "hidden", letterbox: "on", contextMenu: "off",
  splashScreen: false, warnOnUnsupportedContent: false, allowScriptAccess: true, scale: "showAll", publicPath: "ruffle/"};
// Há placas de vídeo em que o desenho principal do Ruffle não abre. Na primeira falha antes de o filme
// começar, a página troca de desenho, recarrega e lembra a escolha neste aparelho.
var DESENHOS = [null, "webgl", "canvas"], vez = +localStorage.getItem("desenho") || 0, comecou = false;
if (DESENHOS[vez]) window.RufflePlayer.config.preferredRenderer = DESENHOS[vez];
function falhou() {
  if (comecou || vez + 1 >= DESENHOS.length) return;
  comecou = true;
  localStorage.setItem("desenho", vez + 1);
  location.reload();
}
window.addEventListener("error", falhou);
window.addEventListener("unhandledrejection", falhou);
</script>
<script src="ruffle/ruffle.js"></script>
<script>
window.addEventListener("load", function () {
  var p = window.RufflePlayer.newest().createPlayer();
  document.getElementById("jogo").appendChild(p);
  p.addEventListener("loadeddata", function () { setTimeout(function () { comecou = true; }, 3000); });
  p.load({url: "jogo.swf"}).catch(falhou);
  setInterval(function () { if (p.shadowRoot && p.shadowRoot.getElementById("panic")) falhou(); }, 500);
  p.setAttribute("tabindex", "0");
  p.focus();
  document.addEventListener("pointerup", function () { p.focus(); });
});
</script>
</body>
</html>
"""

FORA_RENPY = re.compile(r"^(saves|cache)/|\.(bak|orig)$|~$|(^|/)(thumbs\.db|\.ds_store|desktop\.ini)$|^(log|errors|traceback|files)\.txt$", re.I)


def _arquivos_renpy(jogo, soltar):
    """Os arquivos do jogo {caminho: arquivo}, com os .rpa abertos.

    De dentro do APK o Ren'Py só lê arquivo solto: um .rpa ali ficaria invisível.
    """
    game = _filho(jogo.raiz, "game")
    soltos = dict(arquivos(game, FORA_RENPY))
    arqs, fechados = {k: v for k, v in soltos.items() if not k.lower().endswith((".rpa", ".rpi"))}, []
    pacotes = sorted((k for k in soltos if k.lower().endswith(".rpa")), reverse=True)
    for n, rel in enumerate(pacotes):
        pasta = os.path.join(soltar("rpa"), str(n))
        try:
            formatos.extrair_rpa(soltos[rel], pasta)
        except (formatos.Erro, ValueError, OSError, zlib.error, formatos.pickle.UnpicklingError, EOFError):
            fechados.append(rel)
            continue
        for r, c in arquivos(pasta, FORA_RENPY):
            arqs.setdefault(r, c)  # o solto vale mais que o do pacote, e o primeiro pacote mais que o seguinte
    if fechados:
        jogo.avisos.append(f"{', '.join(fechados[:3])}: pacote num formato próprio do jogo, que não abriu. O que estiver "
                           "só nele vai faltar no APK.")
    return arqs


def _scripts_renpy(jogo, arqs):
    """Os .rpy sem .rpyc e os que mudaram depois de compilados: o APK só lê .rpyc."""
    motor = _ler(os.path.join(_filho(jogo.raiz, "renpy"), "script.py"))
    m = re.search(r"RPYC_MAGIC\s*=\s*b[\"']([^\"']*)[\"']", motor)
    sal = m[1].encode() if m else b""  # o Ren'Py junta isto ao .rpy antes do md5 que grava no .rpyc
    faltam, velhos = [], []
    for rel, c in arqs.items():
        if not rel.endswith(".rpy"):
            continue
        feito = arqs.get(rel + "c")
        if not feito:
            faltam.append(rel)
            continue
        with open(c, "rb") as f:
            fonte = f.read()
        with open(feito, "rb") as f:
            f.seek(-16, 2)
            marca = f.read()
        if motor and hashlib.md5(fonte + sal).digest() != marca:
            velhos.append(rel)
    return faltam, velhos


def _compilar_renpy(jogo, arqs, soltar, dizer):
    """Compila os .rpy com o Ren'Py da bancada, numa cópia. Devolve os arquivos com os .rpyc novos."""
    maior = 8 if not jogo.versao or jogo.versao[0] >= 8 else 7
    sdk = next((c for c in (os.path.join(RENPY, str(maior), "renpy.sh"), os.path.join(os.environ.get("RENPY_SDK", "/opt/bench/renpy-sdk"), "renpy.sh"))
                if os.path.isfile(c) and (maior == 8 or c.startswith(RENPY))), None)
    if not sdk:
        raise SemModelo(f"falta o Ren'Py {maior} da bancada para compilar os scripts")
    base = soltar("compilar")
    game = os.path.join(base, "game")
    for rel, c in arqs.items():
        dest = os.path.join(game, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if rel.endswith((".rpy", ".rpyc", ".rpym", ".rpymc", ".py")):
            shutil.copy(c, dest)
        else:
            os.symlink(os.path.abspath(c), dest)
    dizer("compilando os scripts com o Ren'Py da bancada")
    r = subprocess.run([sdk, base, "compile", "--keep-orphan-rpyc", "--savedir", os.path.join(base, "saves")], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       timeout=3600, env={**os.environ, "SDL_VIDEODRIVER": "dummy", "SDL_AUDIODRIVER": "dummy"})
    novos = {rel: c for rel, c in arquivos(game, FORA_RENPY)}
    faltam = [rel for rel in arqs if rel.endswith(".rpy") and rel + "c" not in novos]
    if faltam:
        fim = _ler(os.path.join(base, "errors.txt"), 2000) or (r.stdout + r.stderr)[-600:]
        raise NaoDa(f"o Ren'Py não compilou {faltam[0]}: {' '.join(fim.split())[:400]}")
    return novos


def _montar_renpy(jogo, dest, chave, dizer, soltar):
    modelo = modelo_renpy(jogo.versao)
    arqs = _arquivos_renpy(jogo, soltar)
    faltam, velhos = _scripts_renpy(jogo, arqs)
    if faltam or velhos:
        try:
            arqs = _compilar_renpy(jogo, arqs, soltar, dizer)
        except SemModelo:
            if faltam and not any(a.endswith(".rpyc") for a in arqs):
                raise
            if faltam:
                jogo.avisos.append(f"{len(faltam)} scripts só existem em .rpy ({faltam[0]}) e o APK precisa deles compilados: "
                                   "abra o jogo uma vez no PC, ou instale o Ren'Py da bancada.")
            if velhos:
                jogo.avisos.append(f"{len(velhos)} scripts .rpy foram editados depois de compilados ({velhos[0]}): sem o Ren'Py da "
                                   "bancada o APK usa a versão antiga.")
    if not any(a.endswith((".rpyc", ".rpymc")) for a in arqs):
        raise NaoDa("não achei nenhum script compilado (.rpyc) no jogo")
    m = Montador(modelo, dest, tirar=("assets/x-game/",))
    m.identidade(jogo)
    for rel, c in arqs.items():
        # O Ren'Py de Android põe "x-" em cada parte do caminho e lê direto do APK.
        m.por("assets/x-game/" + "/".join("x-" + p for p in rel.split("/")), c, False)
    m.terminar(chave)
    vm = re.search(r"renpy-([\d.]+)\.apk", modelo)[1]
    if jogo.versao and _versao(vm)[:2] != jogo.versao[:2]:
        jogo.avisos.append(f"O jogo é do Ren'Py {'.'.join(map(str, jogo.versao))} e o APK usa o {vm}: jogos antigos costumam abrir "
                           "no mais novo, mas confira as telas.")
    return len(arqs)


def _montar_love(jogo, dest, chave, dizer, soltar):
    # Embutido, o LÖVE 11.5 abre os arquivos soltos: com um assets/game.love ele cai na tela "no game".
    # O modelo traz um jogo de amostra em assets/, que sai inteiro.
    m = Montador(modelo_love(jogo.versao, dizer), dest, tirar=("assets/",))
    m.identidade(jogo)
    if os.path.isdir(jogo.raiz):
        for rel, c in arquivos(jogo.raiz, re.compile(r"(^|/)\.git/|\.(exe|dll|love)$", re.I)):
            m.por("assets/" + rel, c)
    else:
        with zipfile.ZipFile(jogo.raiz) as z:  # solto ou no fim do .exe
            for i in z.infolist():
                nome = "assets/" + i.filename.replace("\\", "/")
                if nome.endswith("/") or ".." in nome.split("/") or nome in m.w.nomes:
                    continue
                som = nome.lower().endswith(apk.SEM_COMPRESSAO)  # o LÖVE lê o som aos pedaços
                if i.compress_type == 0 or i.compress_type == 8 and not som:
                    m.w.copiar(z, i, nome)
                else:
                    m.por(nome, z.read(i), not som)
    n = len(m.w.entradas)
    m.terminar(chave)
    return n


def _montar_godot(jogo, dest, chave, dizer, soltar):
    k = formatos.Pck(jogo.raiz)
    m = Montador(modelo_godot(jogo.versao, dizer), dest)
    m.identidade(jogo)
    for i, t in enumerate(m.tab.pool.textos):
        if t.startswith("godot-project-name"):
            m.tab.pool.textos[i] = jogo.nome
    # Tela cheia sem barras: o Godot trocou o nome da opção no 4.x e ignora a que não conhece.
    op = ["--use_immersive", "--fullscreen"] if jogo.versao[0] >= 4 else ["--use_immersive"]
    m.por("assets/_cl_", formatos.struct.pack("<I", len(op)) + b"".join(
        formatos.struct.pack("<I", len(o)) + o.encode() for o in op), True)
    for nome in k.arquivos:
        d = k.ler(nome)
        guarda = nome.lower().endswith((*apk.SEM_COMPRESSAO, ".cfb", ".scn", ".ctex", ".stex")) or d[:4] == b"RSCC"
        m.por("assets/" + nome, d, not guarda)
    m.terminar(chave)
    return len(k.arquivos)


def _montar_easyrpg(jogo, dest, chave, dizer, soltar):
    m = Montador(modelo_easyrpg(), dest)
    m.identidade(jogo)
    pac = dest + ".zip"
    w = apk.EscritorApk(pac)
    for rel, c in arquivos(jogo.raiz, re.compile(r"\.(exe|dll|lsd)$|(^|/)(thumbs\.db|desktop\.ini)$", re.I)):
        w.por(rel, c, True)
    n = len(w.entradas)
    w.fechar()
    m.por("assets/game.zip", pac, False)
    os.remove(pac)
    m.terminar(chave)
    return n


def _montar_j2me(jogo, dest, chave, dizer, soltar):
    """O jogo entra no J2ME Loader já convertido: as classes num .dex e o resto do .jar em MIDLET-RES/."""
    ok = na_bancada("j2me")
    conversor = os.path.join(os.path.dirname(ok[0][1]), "j2me-dex.jar") if ok else ""
    if not ok or not os.path.isfile(conversor):
        raise SemModelo("falta o motor J2ME de Android")
    java = shutil.which("java")
    if not java:
        raise SemModelo("falta o Java para converter as classes do jogo")
    dizer("convertendo as classes do jogo")
    dex = os.path.join(soltar("j2me"), "jogo.dex")
    r = subprocess.run([java, "-jar", conversor, "--no-optimize", "--core-library", "--output=" + dex, os.path.abspath(jogo.raiz)], capture_output=True, stdin=subprocess.DEVNULL, timeout=1800)
    if r.returncode or not os.path.isfile(dex):
        raise NaoDa("o conversor recusou as classes do jogo: " + (r.stderr or r.stdout).decode("utf-8", "replace").strip()[-300:])
    m = Montador(ok[0][1], dest, tirar=("MIDLET-META-INF/", "MIDLET-RES/"))
    m.identidade(jogo, jogo.numero)
    n = 2
    while f"classes{n}.dex" in m.z.namelist():
        n += 1
    m.por(f"classes{n}.dex", dex)
    m.por("MIDLET-META-INF/tela", "{}x{}".format(*jogo.tela).encode())
    total = 0
    with zipfile.ZipFile(jogo.raiz) as z:
        for i in z.infolist():
            nome = i.filename.replace("\\", "/").lstrip("/")
            if i.is_dir() or ".." in nome.split("/") or nome.lower().endswith(".class") or "MIDLET-RES/" + nome in m.w.nomes:
                continue
            dados = z.read(i)
            if nome.upper() == "META-INF/MANIFEST.MF":
                m.por("MIDLET-META-INF/MANIFEST.MF", dados)
            m.por("MIDLET-RES/" + nome, dados)
            total += 1
    m.terminar(chave)
    return total


def de_windows(achado, arquivo=""):
    """O Jogo de um programa que o `windows` achou. ARQUIVO é o nome do pacote de onde ele veio."""
    arquivo = arquivo if arquivo.lower().endswith(".zip") else ""  # é o que o app sabe abrir
    lista = windows.arquivos(achado)
    j = Jogo("windows", achado["raiz"], achado["nome"], (), PAISAGEM, _icone(achado["exe"]))
    j.pacote, j.lista, j.perfil, j.achado = windows.pacote(j.nome), lista, windows.perfil(achado, lista, arquivo), achado
    j.numero = achado["versao"].replace(", ", ".").replace(",", ".") or "1.0"
    if not j.perfil["dentro"]:
        j.avisos.append(f"O jogo tem {j.perfil['tamanho'] / 1e9:.1f} GB e ficou fora do APK, para não ocupar três vezes o espaço. Deixe em Download "
                        f"{'o ' + arquivo if arquivo else 'a pasta do jogo, ou um .zip dela'}: o app acha sozinho, só na primeira vez.")
    return j


def _montar_windows(jogo, dest, chave, dizer, soltar):
    m = Montador(modelo_windows(), dest)
    velho = m.m.pacote
    pacote = m.identidade(jogo, jogo.numero)
    # As bibliotecas têm a pasta do app escrita dentro; o que sai dos pacotes de assets/ o próprio app troca.
    de, para = (f"/data/data/{p}".encode() for p in (velho, pacote))
    if len(de) != len(para):
        raise NaoDa(f"o nome de pacote {pacote} não cabe no lugar de {velho}")
    for nome in m.z.namelist():
        if nome.startswith("lib/") and de in (d := m.z.read(nome)):
            m.trocas[nome] = d.replace(de, para)
    falta = windows.faltam(jogo.achado, json.loads(m.z.read("assets/common_dlls.json")))
    if falta:
        jogo.avisos.append(f"O jogo pede {', '.join(falta[:5])} para abrir, e o Windows de dentro do APK não tem: pode não abrir. Ponha essa DLL ao lado do programa do jogo e rode de novo.")
    with tempfile.TemporaryDirectory(prefix=".visual-", dir=os.path.dirname(os.path.abspath(dest))) as solto:
        visual = windows.do_visual(jogo.achado, solto)
        if visual:
            dizer(f"O Visual C++ que veio com o jogo vai junto: {len(visual)} DLLs")
            jogo.perfil["windows"] = windows.marca_de(visual)[0]
        m.por("assets/jogo.json", json.dumps(jogo.perfil, ensure_ascii=False).encode())
        for rel, c in visual.items():
            m.por("assets/windows/" + rel, c)
        if jogo.perfil["dentro"]:
            for rel, c in jogo.lista.items():
                m.por("assets/jogo/" + rel, c)
        m.terminar(chave)
    return len(jogo.lista)


def montar(jogo, dest, chave, soltar, dizer=lambda t: None):
    """Monta e assina o APK de JOGO em DEST. Devolve (arquivos do jogo, pacote)."""
    func = {"renpy": _montar_renpy, "love": _montar_love, "godot": _montar_godot, "easyrpg": _montar_easyrpg, "j2me": _montar_j2me, "windows": _montar_windows}
    n = func.get(jogo.motor, _montar_web)(jogo, dest, chave, dizer, soltar)
    m = apk.conferir(dest)
    if not apk.assinado(dest):
        raise apk.ErroApk("o APK saiu sem assinatura")
    return n, m.pacote
