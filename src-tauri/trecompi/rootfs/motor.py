#!/usr/bin/env python3
"""motor: o motor de recompilação da bancada do Trecompi, sem IA.

    motor ARQUIVO [--saida PASTA] [--completo] [--sem-reempacotar] [--eventos]
    motor identificar ARQUIVO [--json]
    motor ferramentas [--json]
    motor receitas
    motor --versao

Identifica o ARQUIVO (ou uma pasta) pelo conteúdo e roda a receita da
bancada para ele: extrair, descompilar ou fazer o dump, reempacotar e
assinar, e no fim um relatório (RELATORIO.txt e relatorio.json na saída).
Cada etapa grava o log em logs/. Uma etapa cuja ferramenta falta é pulada
com o botão do app que a instala; o que não dá para fazer sozinho vira
"próximo passo" no relatório.

Com --completo entram as etapas pesadas (Cpp2IL, AssetRipper, blutter,
Anaconda). Com --eventos cada passo também sai numa linha "MOTOR {json}",
que o app lê.

Sai com 0 quando a receita rodou (mesmo com etapas puladas ou que falharam),
1 quando não deu para começar e 2 quando o uso está errado.
"""

import io
import json
import lzma
import os
import pickle
import plistlib
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib

MOTOR_REVISAO = 2
PROTOCOLO = 1

ENV_SH = "/opt/workbench/scripts/env.sh"
HERMES_DEC = os.environ.get("MOTOR_HERMES_DEC", "/opt/workbench/hermes-dec")
DUMPER7 = "/opt/bench/dumper7"
BANCADA = "Baixar bancada completa"
COMPLEMENTOS = "Baixar complementos"
HERMES_MAGIC = struct.pack("<Q", 0x1F1903C103BC1FC6)
TEMPO_PADRAO = int(os.environ.get("MOTOR_TEMPO_MAX", 4 * 3600))
ABIS = ("arm64-v8a", "armeabi-v7a", "x86_64", "x86")

# Ferramenta: como achar, o botão que instala e para que serve.
FERRAMENTAS = {
    "apktool": ("apktool", None, "abrir e reempacotar APK"),
    "uber-apk-signer": ("uber-apk-signer", None, "assinar APK"),
    "zipalign": ("@zipalign", BANCADA, "alinhar APK"),
    "aapt2": ("@aapt2", BANCADA, "reempacotar APK (aapt2 ARM64)"),
    "jadx": ("jadx", BANCADA, "código Java/Kotlin"),
    "il2cppdumper": ("il2cppdumper", BANCADA, "dump de jogos Unity IL2CPP"),
    "cpp2il": ("cpp2il", BANCADA, "C# de jogos Unity IL2CPP"),
    "assetripper": ("assetripper", BANCADA, "projeto Unity com cenas e recursos"),
    "ilspycmd": ("ilspycmd", BANCADA, "C# de DLLs .NET e Unity Mono"),
    "undertalemodcli": ("undertalemodcli", BANCADA, "jogos GameMaker"),
    "hermes-dec": ("@hermes-dec", BANCADA, "React Native (Hermes)"),
    "r2": ("r2", BANCADA, "informações de binários"),
    "ctfak": ("ctfak", COMPLEMENTOS, "jogos Clickteam Fusion"),
    "anaconda-decompile": ("anaconda-decompile", COMPLEMENTOS, "jogos Clickteam antigos"),
    "gdre-tools": ("gdre-tools", COMPLEMENTOS, "jogos Godot"),
    "blutter": ("blutter", COMPLEMENTOS, "apps Flutter"),
    "ruffle-exporter": ("ruffle-exporter", COMPLEMENTOS, "quadros de SWF em PNG"),
    "extrair": ("extrair", COMPLEMENTOS, "descompactar com segurança"),
    "wwd2html": ("wwd2html", COMPLEMENTOS, "níveis WAP32 (.WWD)"),
    "smk-extract": ("smk-extract", COMPLEMENTOS, "vídeos Smacker"),
}

MOTORES = {
    "unity_il2cpp": "Unity (IL2CPP)",
    "unity_mono": "Unity (Mono)",
    "unity": "Unity",
    "flutter": "Flutter",
    "hermes": "React Native (Hermes)",
    "react_native": "React Native (JavaScript)",
    "unreal": "Unreal Engine",
    "godot": "Godot",
    "gamemaker": "GameMaker",
    "clickteam": "Clickteam Fusion",
    "renpy": "Ren'Py",
    "cordova": "Cordova",
    "capacitor": "Capacitor",
    "xamarin": ".NET MAUI / Xamarin",
    "kivy": "Python (Kivy)",
    "love": "LÖVE (Lua)",
    "cocos": "Cocos2d-x",
    "nativo": "Java/Kotlin",
}

RECEITAS = """\
O que o motor faz sozinho, por formato (A = automático, S = semiautomático,
M = manual: o motor identifica e diz o que fazer):

  APK, XAPK, APKS/APKM      A  apktool + jadx, reempacota e assina
    Unity IL2CPP            A  Il2CppDumper; Completo: Cpp2IL e AssetRipper
    Unity Mono              A  ILSpy (C#); Completo: AssetRipper
    Flutter                 S  libapp.so e assets; Completo: blutter
    React Native (Hermes)   A  hermes-dec (JavaScript)
    Godot                   A  gdre-tools (projeto recuperado)
    GameMaker               A  UndertaleModCli (código, textos, imagens)
    Clickteam Fusion        A  CTFAK 2.0 (recursos e projeto .mfa)
    Ren'Py                  S  jogo e .rpa extraídos (os .rpyc ficam compilados)
    Cordova/Capacitor       A  o app web (HTML/JS)
    Xamarin/.NET MAUI       S  DLLs e ILSpy (assemblies.blob: manual)
    Kivy, LÖVE              A  código Python/Lua
    Unreal Engine           M  Dumper-7 com o jogo rodando
  AAB                       S  jadx (instalar precisa do bundletool)
  IPA                       S  Info.plist, Unity e Hermes; cifrado: manual
  JAR / J2ME                A  jadx
  EXE .NET / Unity (pasta)  A  ILSpy ou Il2CppDumper
  EXE Clickteam / .ccn      A  CTFAK 2.0; Completo: Anaconda
  EXE Godot / .pck          A  gdre-tools
  Instalador NSIS/Inno, 7z, rar, zip, tar...
                            A  extrai e roda a receita do que achar dentro
  data.win (GameMaker)      A  UndertaleModCli
  .rpa (Ren'Py)             A  extraído pelo próprio motor
  SWF (Flash)               A  imagens, sons, ActionScript (.abc) e quadros
  Hermes (.hbc)             A  hermes-dec
  Unity bundle (UnityFS)    A  AssetRipper
  .WWD / .smk (WAP32)       A  wwd2html, smk-extract
  ELF, Mach-O, EXE nativo   M  informações (radare2); análise no Ghidra
  ROM N64, EBOOT PS3        M  N64Recomp / Vajra precisam de configuração por jogo
"""


class Falha(Exception):
    pass


class Pulada(Exception):
    pass


# ─── utilidades ─────────────────────────────────────────────────────────────


def carregar_env():
    """Aplica o env.sh da bancada (PATH, JAVA_HOME, APKTOOL_JAR...)."""
    if os.environ.get("MOTOR_SEM_ENV") or not os.path.isfile(ENV_SH):
        return
    try:
        r = subprocess.run(["bash", "-c", f"set +u; . {ENV_SH} >/dev/null 2>&1; env -0"],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return
    for item in r.stdout.split(b"\0"):
        k, sep, v = item.partition(b"=")
        if sep and k:
            os.environ[k.decode(errors="replace")] = v.decode(errors="replace")


def achar(nome):
    espec = FERRAMENTAS.get(nome, (nome, None, ""))[0]
    if espec == "@hermes-dec":
        p = os.path.join(HERMES_DEC, "hbc-decompiler")
        return p if os.path.isfile(p) else None
    if espec in ("@aapt2", "@zipalign"):
        b = espec[1:]
        if shutil.which(b):
            return shutil.which(b)
        sdk = os.environ.get("ANDROID_HOME") or "/opt/android-sdk"
        bt = os.path.join(sdk, "build-tools")
        try:
            versoes = sorted(os.listdir(bt), key=chave_versao, reverse=True)
        except OSError:
            versoes = []
        for v in versoes:
            p = os.path.join(bt, v, b)
            if os.access(p, os.X_OK):
                return p
        return None
    return shutil.which(espec)


def chave_versao(v):
    return [int(p) if p.isdigit() else -1 for p in v.replace("-", ".").split(".")]


def dica_ferramenta(nome):
    botao = FERRAMENTAS.get(nome, (None, None, ""))[1]
    if botao:
        return f'falta {nome}: toque em "{botao}" no app'
    return f"falta {nome} no Linux local"


def python3():
    return "/opt/venv/bin/python3" if os.access("/opt/venv/bin/python3", os.X_OK) else sys.executable


def tamanho_legivel(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}".replace(".", ",")
        n /= 1024
    return str(n)


def duracao(s):
    if s < 60:
        return f"{s:.0f} s"
    if s < 3600:
        return f"{s / 60:.0f} min"
    return f"{s / 3600:.1f} h".replace(".", ",")


def seguro(base, nome):
    """O caminho de NOME dentro de BASE, ou Falha se ele sairia de lá."""
    partes = [p for p in nome.replace("\\", "/").split("/") if p not in ("", ".")]
    if not partes or any(p == ".." for p in partes) or ":" in partes[0]:
        raise Falha(f"caminho recusado: {nome!r}")
    alvo = os.path.join(base, *partes)
    b = os.path.realpath(base)
    if not os.path.realpath(alvo).startswith(b + os.sep):
        raise Falha(f"caminho recusado: {nome!r}")
    return alvo


def contar_arquivos(pasta, sufixo=None, limite=10**9):
    n = 0
    for _, _, arqs in os.walk(pasta):
        for a in arqs:
            if sufixo is None or a.lower().endswith(sufixo):
                n += 1
                if n >= limite:
                    return n
    return n


def tem_arquivos(pasta, sufixo=None):
    return os.path.isdir(pasta) and contar_arquivos(pasta, sufixo, 1) > 0


def extrair_zip_seguro(arq, pasta, filtro=None, renomear=None):
    n = 0
    with zipfile.ZipFile(arq) as z:
        for info in z.infolist():
            if info.is_dir() or (filtro and not filtro(info.filename)):
                continue
            nome = renomear(info.filename) if renomear else info.filename
            if not nome:
                continue
            dest = seguro(pasta, nome)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            n += 1
    return n


def extrair_tar_seguro(arq, pasta):
    n = 0
    with tarfile.open(arq) as t:
        for m in t:
            if not m.isfile():
                continue
            dest = seguro(pasta, m.name)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with t.extractfile(m) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            n += 1
    return n


def threads():
    cpus = os.cpu_count() or 2
    try:
        with open("/proc/meminfo") as f:
            livre = next(int(x.split()[1]) for x in f if x.startswith("MemAvailable:")) // (1024 * 1024)
    except (OSError, StopIteration, ValueError):
        livre = 2
    return max(1, min(cpus, livre, int(os.environ.get("MOTOR_THREADS", 8))))


def porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


# ─── identificação ──────────────────────────────────────────────────────────


def ler_cabeca(caminho, n=0x8010):
    with open(caminho, "rb") as f:
        return f.read(n)


def prioridade_abi(nome):
    for i, a in enumerate(ABIS):
        if f"/{a}/" in nome:
            return i
    return len(ABIS)


def motor_do_apk(nomes, ler):
    """O motor de jogo/app de um APK pela lista de entradas (de todas as partes)."""
    conjunto = set(nomes)

    def lib(nome):
        return [n for n in nomes if n.startswith("lib/") and n.endswith("/" + nome)]

    def com(prefixo):
        return [n for n in nomes if n.startswith(prefixo)]

    il2cpp = lib("libil2cpp.so")
    meta = [n for n in nomes if n.endswith("Metadata/global-metadata.dat")]
    if il2cpp or meta:
        return "unity_il2cpp", (il2cpp + meta)[:3]
    managed = [n for n in com("assets/bin/Data/Managed/") if n.endswith(".dll")]
    if managed:
        return "unity_mono", [n for n in managed if "Assembly-CSharp" in n][:2] or managed[:2]
    if lib("libunity.so"):
        return "unity", lib("libunity.so")[:1]
    if lib("libflutter.so") or lib("libapp.so"):
        return "flutter", (lib("libapp.so") + lib("libflutter.so"))[:2]
    if "assets/index.android.bundle" in conjunto:
        cab = ler("assets/index.android.bundle", 8)
        if cab == HERMES_MAGIC:
            return "hermes", ["assets/index.android.bundle (bytecode Hermes)"]
        return "react_native", ["assets/index.android.bundle (JavaScript)"]
    ue = lib("libUE4.so") + lib("libUnreal.so")
    if ue:
        return "unreal", ue[:1]
    godot = lib("libgodot_android.so") + [n for n in com("assets/") if n.endswith(".pck")]
    if godot:
        return "godot", godot[:2]
    if "assets/game.droid" in conjunto:
        return "gamemaker", ["assets/game.droid"]
    ccn = [n for n in nomes if n.endswith("application.ccn")]
    if ccn:
        return "clickteam", ccn[:1]
    renpy = com("assets/x-game/") + com("assets/x-renpy/")
    if renpy:
        return "renpy", renpy[:2]
    if "assets/www/index.html" in conjunto and ("assets/www/cordova.js" in conjunto or com("assets/www/cordova")):
        return "cordova", ["assets/www/cordova.js"]
    if "assets/capacitor.config.json" in conjunto or "assets/public/index.html" in conjunto:
        return "capacitor", [n for n in ("assets/capacitor.config.json", "assets/public/index.html") if n in conjunto]
    xam = com("assemblies/") + lib("libmonodroid.so") + lib("libxamarin-app.so") + \
        [n for n in nomes if "/libassemblies." in n]
    if xam:
        return "xamarin", xam[:2]
    kivy = [n for n in ("assets/private.tar", "assets/private.mp3") if n in conjunto] + lib("libpybundle.so")
    if kivy:
        return "kivy", kivy[:1]
    if "assets/game.love" in conjunto or lib("liblove.so"):
        return "love", ["assets/game.love"] if "assets/game.love" in conjunto else lib("liblove.so")[:1]
    cocos = lib("libcocos2dcpp.so") + lib("libcocos2djs.so") + lib("libcocos2dlua.so") + lib("libcocos.so")
    if cocos:
        return "cocos", cocos[:1]
    return "nativo", [n for n in nomes if n.startswith("classes") and n.endswith(".dex")][:2]


def ler_entrada(z, nome, n):
    try:
        with z.open(nome) as f:
            return f.read(n)
    except (KeyError, OSError, zipfile.BadZipFile, RuntimeError):
        return b""


def identificar(caminho):
    caminho = os.path.abspath(caminho)
    if os.path.isdir(caminho):
        return {"tipo": "pasta", "nome": "Pasta", "motor_jogo": None,
                "evidencias": [f"{len(analisar_pasta(caminho))} arquivos conhecidos dentro"]}
    cab = ler_cabeca(caminho)
    ext = os.path.splitext(caminho)[1].lower()
    tam = os.path.getsize(caminho)
    r = {"tipo": "desconhecido", "nome": "Desconhecido", "motor_jogo": None, "evidencias": []}

    if cab[:2] != b"MZ" and zipfile.is_zipfile(caminho):
        try:
            return identificar_zip(caminho, ext)
        except (zipfile.BadZipFile, OSError, RuntimeError) as e:
            r["evidencias"].append(f"zip ilegível: {e}")
            return r
    if cab[:2] == b"MZ":
        return identificar_pe(caminho, cab, tam)
    if cab[:4] == b"\x7fELF":
        r.update(tipo="elf", nome="Binário ELF (Linux/Android)")
        bits = {1: "32 bits", 2: "64 bits"}.get(cab[4], "?")
        maq = {0x28: "ARM", 0xB7: "ARM64", 0x3E: "x86-64", 0x03: "x86"}.get(u16(cab, 18), hex(u16(cab, 18)))
        r["evidencias"].append(f"ELF {bits}, {maq}")
        base = os.path.basename(caminho)
        if base in ("libil2cpp.so", "libapp.so", "libUE4.so", "libUnreal.so"):
            r["evidencias"].append(f"{base}: parte de um jogo/app, o motor precisa do APK inteiro")
        return r
    if cab[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe") or (cab[:4] == b"\xca\xfe\xba\xbe" and len(cab) >= 8
                                                           and struct.unpack(">I", cab[4:8])[0] < 30):
        r.update(tipo="macho", nome="Binário Mach-O (iOS/macOS)")
        cif = macho_cifrado(caminho)
        r["evidencias"].append("cifrado (FairPlay)" if cif else "sem cifra" if cif is False else "Mach-O")
        return r
    if cab[:4] == b"\xca\xfe\xba\xbe":
        r.update(tipo="jar", nome="Classe Java")
        r["evidencias"].append("cabeçalho CAFEBABE de classe Java")
        return r
    if cab[:4] == b"FORM" and cab[8:12] == b"GEN8":
        r.update(tipo="gamemaker", nome="Dados de jogo GameMaker", motor_jogo="gamemaker")
        r["evidencias"].append("FORM/GEN8 (data.win)")
        return r
    if cab[:4] == b"GDPC":
        r.update(tipo="godot", nome="Pacote Godot (.pck)", motor_jogo="godot")
        r["evidencias"].append("cabeçalho GDPC")
        return r
    if cab[:8] in (b"RPA-3.0 ", b"RPA-2.0 ", b"RPA-3.2 "):
        r.update(tipo="rpa", nome="Arquivo Ren'Py (.rpa)", motor_jogo="renpy")
        r["evidencias"].append(cab[:7].decode())
        return r
    if cab[:3] in (b"FWS", b"CWS", b"ZWS"):
        r.update(tipo="swf", nome=f"Flash SWF (versão {cab[3]})")
        r["evidencias"].append({b"FWS": "sem compressão", b"CWS": "zlib", b"ZWS": "LZMA"}[cab[:3]])
        return r
    if cab[:8] == HERMES_MAGIC:
        r.update(tipo="hermes", nome="Bytecode Hermes (React Native)", motor_jogo="hermes")
        r["evidencias"].append(f"bytecode versão {u32(cab, 8)}")
        return r
    if cab[:7] == b"UnityFS" or cab[:8] == b"UnityWeb" or cab[:8] == b"UnityRaw":
        r.update(tipo="unity_bundle", nome="Pacote de assets Unity", motor_jogo="unity")
        r["evidencias"].append(cab[:7].decode(errors="replace"))
        return r
    if cab[:4] in (b"PAMU", b"PAME") or ext in (".ccn", ".ccj", ".cci"):
        r.update(tipo="clickteam", nome="Jogo Clickteam Fusion", motor_jogo="clickteam")
        r["evidencias"].append(cab[:4].decode(errors="replace") if cab[:4] in (b"PAMU", b"PAME") else ext)
        return r
    n64 = {b"\x80\x37\x12\x40": "z64", b"\x37\x80\x40\x12": "v64", b"\x40\x12\x37\x80": "n64"}.get(cab[:4])
    if n64:
        r.update(tipo="n64", nome="ROM de Nintendo 64")
        r["evidencias"].append(f"formato .{n64}, {rom_n64(cab)}")
        return r
    if cab[:4] == b"SCE\0":
        r.update(tipo="ps3", nome="Executável de PS3 (SELF/EBOOT)")
        r["evidencias"].append("cabeçalho SCE")
        return r
    if cab[:4] in (b"SMK2", b"SMK4"):
        r.update(tipo="smk", nome="Vídeo Smacker")
        r["evidencias"].append(cab[:4].decode())
        return r
    if ext == ".wwd":
        r.update(tipo="wwd", nome="Nível WAP32 (.WWD)")
        r["evidencias"].append("extensão .wwd")
        return r
    for pos, magia, nome in ((0, b"7z\xbc\xaf\x27\x1c", "7z"), (0, b"Rar!\x1a\x07", "RAR"), (0, b"\x1f\x8b", "gzip"),
                             (0, b"\xfd7zXZ\x00", "xz"), (0, b"BZh", "bzip2"), (0, b"\x28\xb5\x2f\xfd", "zstd"),
                             (257, b"ustar", "tar"), (0, b"MSCF", "cab"), (0x8001, b"CD001", "ISO"),
                             (0, b"\x04\x22\x4d\x18", "lz4")):
        if cab[pos:pos + len(magia)] == magia:
            r.update(tipo="arquivo", nome=f"Arquivo compactado ({nome})")
            r["evidencias"].append(nome)
            return r
    r["evidencias"].append(f"início: {cab[:16].hex(' ')}")
    return r


def identificar_zip(caminho, ext):
    with zipfile.ZipFile(caminho) as z:
        nomes = z.namelist()
        conjunto = set(nomes)
        r = {"tipo": "zip", "nome": "Arquivo zip", "motor_jogo": None, "evidencias": []}
        apks = [n for n in nomes if n.lower().endswith(".apk")]
        if "AndroidManifest.xml" in conjunto:
            r.update(tipo="apk", nome="APK Android")
            r["motor_jogo"], ev = motor_do_apk(nomes, lambda n, k: ler_entrada(z, n, k))
        elif apks and ("manifest.json" in conjunto or "info.json" in conjunto or ext in (".xapk", ".apks", ".apkm")
                       or any(os.path.basename(a) == "base.apk" for a in apks)):
            r.update(tipo="xapk" if "manifest.json" in conjunto else "apks",
                     nome="Pacote XAPK" if "manifest.json" in conjunto else "Pacote de APKs divididos (APKS/APKM)")
            todos = []
            leitores = {}
            for a in apks:
                try:
                    interno = zipfile.ZipFile(z.open(a))
                except (zipfile.BadZipFile, OSError, RuntimeError):
                    continue
                for n in interno.namelist():
                    todos.append(n)
                    leitores.setdefault(n, interno)
            r["motor_jogo"], ev = motor_do_apk(todos, lambda n, k: ler_entrada(leitores[n], n, k))
            ev = [f"{len(apks)} APKs dentro"] + ev
            if any(n.endswith(".obb") for n in nomes):
                ev.append("traz OBB")
        elif "base/manifest/AndroidManifest.xml" in conjunto or "BundleConfig.pb" in conjunto:
            r.update(tipo="aab", nome="Android App Bundle (AAB)")
            ev = ["BundleConfig.pb"]
        elif any(n.startswith("Payload/") and ".app/" in n for n in nomes):
            r.update(tipo="ipa", nome="App de iOS (IPA)")
            ev = [next(n for n in nomes if n.startswith("Payload/")).split("/")[1]]
            if any(n.endswith("UnityFramework.framework/UnityFramework") for n in nomes):
                r["motor_jogo"] = "unity_il2cpp"
            elif any(n.endswith("Flutter.framework/Flutter") for n in nomes):
                r["motor_jogo"] = "flutter"
            elif any(n.endswith("main.jsbundle") for n in nomes):
                r["motor_jogo"] = "react_native"
        elif "META-INF/MANIFEST.MF" in conjunto and any(n.endswith(".class") for n in nomes):
            mf = ler_entrada(z, "META-INF/MANIFEST.MF", 65536)
            if b"MIDlet-1" in mf:
                r.update(tipo="jar", nome="Jogo/app J2ME (JAR)")
                ev = ["MIDlet-1 no MANIFEST.MF"]
            else:
                r.update(tipo="jar", nome="Java (JAR)")
                ev = ["META-INF/MANIFEST.MF"]
        elif "main.lua" in conjunto or "conf.lua" in conjunto:
            r.update(tipo="love", nome="Jogo LÖVE (.love)", motor_jogo="love")
            ev = ["main.lua"]
        else:
            ev = [f"{len(nomes)} entradas"]
        r["evidencias"] = ev
        return r


def ler_pe(caminho):
    """Cabeçalho PE: máquina, .NET, fim das seções (o overlay) e se é DLL."""
    with open(caminho, "rb") as f:
        cab = f.read(4096)
        if len(cab) < 0x40:
            return None
        e = u32(cab, 0x3C)
        f.seek(e)
        pe = f.read(24 + 240)
        if pe[:4] != b"PE\0\0":
            return None
        maquina, nsec = u16(pe, 4), u16(pe, 6)
        opt_tam, carac = u16(pe, 20), u16(pe, 22)
        opt = pe[24:]
        magic = u16(opt, 0) if len(opt) >= 2 else 0
        clr = 0
        if magic in (0x10B, 0x20B):
            base = 96 if magic == 0x10B else 112
            ndirs = u32(opt, base - 4) if len(opt) >= base else 0
            if ndirs > 14 and len(opt) >= base + 15 * 8:
                clr = u32(opt, base + 14 * 8)
        f.seek(e + 24 + opt_tam)
        secs = f.read(40 * min(nsec, 96))
        fim = 0
        for i in range(len(secs) // 40):
            tam, ptr = u32(secs, i * 40 + 16), u32(secs, i * 40 + 20)
            fim = max(fim, ptr + tam)
    return {"maquina": {0x14C: "x86", 0x8664: "x64", 0xAA64: "ARM64", 0x1C4: "ARM"}.get(maquina, hex(maquina)),
            "dotnet": clr != 0, "overlay": fim, "dll": bool(carac & 0x2000)}


def identificar_pe(caminho, cab, tam):
    r = {"tipo": "pe", "nome": "Programa de Windows (EXE/DLL)", "motor_jogo": None, "evidencias": []}
    pe = ler_pe(caminho)
    if not pe:
        r["evidencias"].append("MZ sem cabeçalho PE (DOS?)")
        return r
    r["evidencias"].append(f"{'DLL' if pe['dll'] else 'EXE'} {pe['maquina']}")
    if pe["dotnet"]:
        r.update(tipo="pe_dotnet", nome="Programa .NET (C#)")
        r["evidencias"].append("cabeçalho CLR (.NET)")
        return r
    with open(caminho, "rb") as f:
        f.seek(max(0, tam - 4096))
        cauda = f.read()
        ov = b""
        if 0 < pe["overlay"] < tam:
            f.seek(pe["overlay"])
            ov = f.read(16 << 20)
    if cauda[-4:] == b"GDPC":
        r.update(tipo="godot", nome="Jogo Godot (EXE com .pck embutido)", motor_jogo="godot")
        r["evidencias"].append("GDPC no fim do arquivo")
    elif b"PAMU" in ov or b"PAME" in ov:
        r.update(tipo="clickteam", nome="Jogo Clickteam Fusion (EXE)", motor_jogo="clickteam")
        r["evidencias"].append("dados PAMU/PAME depois do programa")
    elif b"MEI\x0c\x0b\x0a\x0b\x0e" in cauda:
        r.update(tipo="pyinstaller", nome="Programa Python empacotado (PyInstaller)")
        r["evidencias"].append("marca MEI do PyInstaller no fim")
    elif b"NullsoftInst" in ov[:1 << 20]:
        r.update(tipo="instalador", nome="Instalador NSIS")
        r["evidencias"].append("NullsoftInst")
    elif b"Inno Setup" in cab or b"Inno Setup" in ov[:1 << 20]:
        r.update(tipo="instalador", nome="Instalador Inno Setup")
        r["evidencias"].append("Inno Setup")
    elif ov[:2] == b"PK" or ov[:6] == b"7z\xbc\xaf\x27\x1c" or ov[:4] == b"Rar!":
        r.update(tipo="instalador", nome="Arquivo autoextraível")
        r["evidencias"].append("arquivo compactado depois do programa")
    return r


def macho_cifrado(caminho):
    """True se o Mach-O (a fatia ARM64) está cifrado, False se não, None se ilegível."""
    try:
        with open(caminho, "rb") as f:
            cab = f.read(4096)
            base = 0
            if cab[:4] == b"\xca\xfe\xba\xbe":
                n = struct.unpack(">I", cab[4:8])[0]
                fatias = [struct.unpack_from(">iiIII", cab, 8 + i * 20) for i in range(min(n, 30))]
                arm64 = [s for s in fatias if s[0] == 0x0100000C]
                base = (arm64 or fatias)[0][2]
                f.seek(base)
                cab = f.read(4096)
            if cab[:4] == b"\xcf\xfa\xed\xfe":
                tam_cab = 32
            elif cab[:4] == b"\xce\xfa\xed\xfe":
                tam_cab = 28
            else:
                return None
            ncmds, sizeof = u32(cab, 16), u32(cab, 20)
            f.seek(base + tam_cab)
            cmds = f.read(min(sizeof, 1 << 20))
        o = 0
        for _ in range(ncmds):
            if o + 8 > len(cmds):
                break
            cmd, tam = u32(cmds, o), u32(cmds, o + 4)
            if cmd in (0x21, 0x2C) and o + 20 <= len(cmds):
                return u32(cmds, o + 16) != 0
            if tam < 8:
                break
            o += tam
        return False
    except (OSError, struct.error, IndexError):
        return None


def rom_n64(cab):
    tipo = cab[:4]
    if tipo == b"\x37\x80\x40\x12":
        cab = bytes(b for i in range(0, 0x40, 2) for b in (cab[i + 1], cab[i]))
    elif tipo == b"\x40\x12\x37\x80":
        cab = b"".join(cab[i:i + 4][::-1] for i in range(0, 0x40, 4))
    titulo = cab[0x20:0x34].decode("ascii", "replace").strip()
    codigo = cab[0x3B:0x3F].decode("ascii", "replace")
    return f'"{titulo}" ({codigo})'


def analisar_pasta(pasta, limite=50000):
    """Os arquivos conhecidos de uma pasta: [(tipo, caminho)]."""
    achados = []
    n = 0
    for raiz, dirs, arqs in os.walk(pasta):
        dirs.sort()
        for a in sorted(arqs):
            n += 1
            if n > limite:
                return achados
            c = os.path.join(raiz, a)
            low = a.lower()
            tipo = None
            if low == "global-metadata.dat":
                tipo = "unity_il2cpp"
            elif low == "assembly-csharp.dll" and os.path.basename(raiz).lower() == "managed":
                tipo = "unity_mono"
            elif low in ("data.win", "game.unx", "game.droid", "game.ios"):
                tipo = "gamemaker"
            elif low.endswith(".pck"):
                tipo = "godot"
            elif low.endswith(".rpa"):
                tipo = "rpa"
            elif low.endswith((".apk", ".xapk", ".apks", ".apkm")):
                tipo = "apk"
            elif low.endswith(".swf"):
                tipo = "swf"
            elif low.endswith((".ccn", ".ccj")):
                tipo = "clickteam"
            elif low.endswith(".exe"):
                tipo = "exe"
            elif low.endswith(".love"):
                tipo = "love"
            elif low.endswith((".z64", ".n64", ".v64")):
                tipo = "n64"
            elif low in ("index.android.bundle", "main.jsbundle"):
                tipo = "bundle_js"
            elif low.endswith(".wwd"):
                tipo = "wwd"
            if tipo:
                achados.append((tipo, c))
    return achados


# ─── Ren'Py (.rpa) e Xamarin (XALZ) ─────────────────────────────────────────


def _bytes_latin1(texto, codificacao="latin-1"):
    if isinstance(texto, str) and codificacao in ("latin1", "latin-1"):
        return texto.encode("latin-1")
    raise pickle.UnpicklingError("_codecs.encode só com texto em latin-1")


def _bytes_simples(*args):
    if not args:
        return b""
    if len(args) == 1 and isinstance(args[0], (bytes, bytearray)):
        return bytes(args[0])
    raise pickle.UnpicklingError("bytes() só sem argumentos ou com bytes")


class _SemClasses(pickle.Unpickler):
    """O índice de um .rpa é um pickle: aqui ele só pode ter dados, nunca objetos.

    O Python 3 grava bytes no protocolo 2 como _codecs.encode(texto, "latin1")
    ou bytes(): só esses dois, em versões que não fazem mais nada.
    """

    def find_class(self, modulo, nome):
        if (modulo, nome) == ("_codecs", "encode"):
            return _bytes_latin1
        if (modulo, nome) in (("builtins", "bytes"), ("__builtin__", "bytes")):
            return _bytes_simples
        raise pickle.UnpicklingError(f"o índice pede {modulo}.{nome}: recusado")


def _texto_rpa(n):
    if isinstance(n, bytes):
        return n.decode("utf-8", "replace")
    try:
        return n.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return n


def extrair_rpa(arq, pasta):
    with open(arq, "rb") as f:
        partes = f.readline(512).split()
        versao = partes[0].decode("ascii", "replace") if partes else ""
        if versao not in ("RPA-2.0", "RPA-3.0", "RPA-3.2") or len(partes) < 2:
            raise Falha(f"{os.path.basename(arq)}: formato {versao or '?'} que o motor não conhece")
        offset = int(partes[1], 16)
        chave = 0
        for sub in partes[3:] if versao == "RPA-3.2" else partes[2:] if versao == "RPA-3.0" else []:
            chave ^= int(sub, 16)
        f.seek(offset)
        d = zlib.decompressobj()
        dados = d.decompress(f.read(), 512 << 20)
        indice = _SemClasses(io.BytesIO(dados), encoding="latin-1").load()
        if not isinstance(indice, dict):
            raise Falha("índice do .rpa inválido")
        n = 0
        for nome, pedacos in indice.items():
            dest = seguro(pasta, _texto_rpa(nome))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as out:
                for p in pedacos:
                    off, tam = int(p[0]) ^ chave, int(p[1]) ^ chave
                    prefixo = p[2] if len(p) > 2 else b""
                    if isinstance(prefixo, str):
                        prefixo = prefixo.encode("latin-1")
                    out.write(prefixo)
                    f.seek(off)
                    resto = tam - len(prefixo)
                    while resto > 0:
                        bloco = f.read(min(resto, 1 << 20))
                        if not bloco:
                            raise Falha(f"{nome}: .rpa truncado")
                        out.write(bloco)
                        resto -= len(bloco)
            n += 1
    return n


def lz4_bloco(src, tamanho):
    dst = bytearray()
    i, n = 0, len(src)
    while i < n:
        tok = src[i]
        i += 1
        lit = tok >> 4
        if lit == 15:
            while True:
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        dst += src[i:i + lit]
        i += lit
        if i >= n:
            break
        off = src[i] | src[i + 1] << 8
        i += 2
        ml = tok & 15
        if ml == 15:
            while True:
                b = src[i]
                i += 1
                ml += b
                if b != 255:
                    break
        ml += 4
        ini = len(dst) - off
        if off == 0 or ini < 0 or len(dst) + ml > tamanho:
            raise Falha("LZ4 inválido")
        if off >= ml:
            dst += dst[ini:ini + ml]
        else:
            for k in range(ml):
                dst.append(dst[ini + k])
    return bytes(dst)


def dll_xamarin(dados):
    if dados[:4] == b"XALZ":
        return lz4_bloco(dados[12:], u32(dados, 8))
    return dados


# ─── SWF ────────────────────────────────────────────────────────────────────


SINGULAR = {"imagens": "imagem", "sons": "som", "binarios": "binario", "actionscript": "abc"}


def corpo_swf(dados):
    sig = dados[:3]
    if sig == b"FWS":
        return dados[8:]
    if sig == b"CWS":
        return zlib.decompressobj().decompress(dados[8:], 1 << 30)
    if sig == b"ZWS":
        props = dados[12:17]
        lc, resto = props[0] % 9, props[0] // 9
        lp, pb = resto % 5, resto // 5
        filtro = {"id": lzma.FILTER_LZMA1, "dict_size": u32(props, 1), "lc": lc, "lp": lp, "pb": pb}
        d = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=[filtro])
        return d.decompress(dados[17:], u32(dados, 4) - 8)
    raise Falha("não é SWF")


def recursos_swf(arq, pasta):
    with open(arq, "rb") as f:
        dados = f.read()
    corpo = corpo_swf(dados)
    nbits = corpo[0] >> 3
    rect = (5 + 4 * nbits + 7) // 8
    fps = u16(corpo, rect) / 256
    quadros = u16(corpo, rect + 2)
    o = rect + 4
    nomes, achados, contagem = {}, [], {}
    while o + 2 <= len(corpo):
        cl = u16(corpo, o)
        o += 2
        cod, tam = cl >> 6, cl & 0x3F
        if tam == 0x3F:
            tam = u32(corpo, o)
            o += 4
        t = corpo[o:o + tam]
        o += tam
        contagem[cod] = contagem.get(cod, 0) + 1
        if cod == 0:
            break
        if cod == 76:  # SymbolClass
            n, p = u16(t, 0), 2
            for _ in range(n):
                cid = u16(t, p)
                fim = t.index(b"\0", p + 2)
                nomes[cid] = t[p + 2:fim].decode("utf-8", "replace")
                p = fim + 1
        elif cod in (21, 35, 90) and len(t) > 6:
            cid = u16(t, 0)
            img = t[2:] if cod == 21 else t[6:6 + u32(t, 2)] if cod == 35 else t[8:8 + u32(t, 2)]
            if img[:4] == b"\xff\xd9\xff\xd8":
                img = img[4:]
            ext = ".png" if img[:4] == b"\x89PNG" else ".gif" if img[:3] == b"GIF" else ".jpg"
            achados.append(("imagens", cid, ext, img))
        elif cod == 14 and len(t) > 9 and t[2] >> 4 == 2:  # DefineSound em MP3
            achados.append(("sons", u16(t, 0), ".mp3", t[9:]))
        elif cod == 87 and len(t) > 6:  # DefineBinaryData
            achados.append(("binarios", u16(t, 0), ".bin", t[6:]))
        elif cod in (72, 82):  # DoABC
            if cod == 82:
                fim = t.index(b"\0", 4)
                nome, abc = t[4:fim].decode("utf-8", "replace").removesuffix(".abc") or "abc", t[fim + 1:]
            else:
                nome, abc = "abc", t
            achados.append(("actionscript", len(achados), ".abc", abc, nome))
    gravados = 0
    for item in achados:
        sub, cid, ext, conteudo = item[:4]
        base = item[4] if len(item) > 4 else nomes.get(cid, f"{SINGULAR[sub]}-{cid}")
        base = "".join(c if c.isalnum() or c in "._-" else "_" for c in base)[:120] or str(cid)
        dest = seguro(pasta, f"{sub}/{base}{ext}")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.exists(dest):
            dest = dest[:-len(ext)] + f"-{cid}{ext}"
        with open(dest, "wb") as out:
            out.write(conteudo)
        gravados += 1
    with open(os.path.join(pasta, "info.txt"), "w") as out:
        out.write(f"SWF versão {dados[3]}, {quadros} quadros a {fps:g} fps, {len(corpo)} bytes descomprimidos\n")
        out.write(f"{contagem.get(39, 0)} sprites, {sum(contagem.get(c, 0) for c in (6, 21, 35, 36, 20, 90))} imagens, "
                  f"{contagem.get(14, 0)} sons, {contagem.get(82, 0) + contagem.get(72, 0)} blocos ActionScript 3, "
                  f"{contagem.get(12, 0)} ações AS1/2\n")
        if nomes:
            out.write("\nClasses exportadas:\n" + "".join(f"  {k}: {v}\n" for k, v in sorted(nomes.items())))
    return gravados, quadros


# ─── o motor ────────────────────────────────────────────────────────────────


class Etapa:
    def __init__(self, n, ident, titulo, principal):
        self.n, self.id, self.titulo, self.principal = n, ident, titulo, principal
        self.estado, self.resumo, self.segundos, self.saida, self.log = None, "", 0.0, None, None

    def json(self):
        return {"n": self.n, "id": self.id, "titulo": self.titulo, "estado": self.estado, "resumo": self.resumo,
                "segundos": round(self.segundos, 1), "saida": self.saida, "log": self.log, "principal": self.principal}


class Motor:
    def __init__(self, alvo, saida, completo, reempacotar, eventos):
        self.alvo, self.saida = alvo, saida
        self.completo, self.reemp, self.eventos = completo, reempacotar, eventos
        self.etapas, self.proximos, self.manuais = [], [], 0
        self.filho = None
        self.ident = None
        self.inicio = time.time()
        os.makedirs(os.path.join(saida, "logs"), exist_ok=True)

    # ── saída para a tela e para o app ──

    def evento(self, ev, **campos):
        if self.eventos:
            print("MOTOR " + json.dumps({"ev": ev, **campos}, ensure_ascii=False), flush=True)

    def dizer(self, texto):
        print(texto, flush=True)

    def dir(self, rel):
        p = os.path.join(self.saida, rel)
        os.makedirs(p, exist_ok=True)
        return p

    def proximo(self, texto, manual=False):
        if texto not in [t for t, _ in self.proximos]:
            self.proximos.append((texto, manual))
            if manual:
                self.manuais += 1

    def manual(self, texto):
        self.proximo(texto, manual=True)

    # ── etapas ──

    def abrir(self, ident, titulo, principal):
        e = Etapa(len(self.etapas) + 1, ident, titulo, principal)
        e.log = f"logs/{e.n:02d}-{ident}.log"
        self.etapas.append(e)
        self.evento("etapa", n=e.n, id=ident, titulo=titulo)
        self.dizer(f"\n[{e.n}] {titulo}")
        return e

    def fechar(self, e, estado, resumo, t0, saida=None):
        e.estado, e.resumo, e.segundos = estado, resumo, time.time() - t0
        if saida:
            e.saida = os.path.relpath(saida, self.saida) if os.path.isabs(saida) else saida
        if not os.path.exists(os.path.join(self.saida, e.log)):
            e.log = None
        self.evento("etapa_fim", n=e.n, id=e.id, estado=estado, resumo=resumo, segundos=round(e.segundos, 1),
                    saida=e.saida)
        self.dizer(f"    {estado}: {resumo} ({duracao(e.segundos)})")
        return estado in ("ok", "aviso")

    def faltando(self, precisa):
        return [p for p in precisa if not achar(p)]

    def externa(self, ident, titulo, argv, *, precisa=(), saida=None, sucesso=None, cwd=None, principal=True,
                tempo=None, dica_falha=None, resumo_ok=None, aceita_rc=False):
        """Roda um comando da bancada; o log vai para logs/NN-ident.log."""
        e = self.abrir(ident, titulo, principal)
        t0 = time.time()
        falta = self.faltando(precisa)
        if falta:
            return self.fechar(e, "pulada", "; ".join(dica_ferramenta(f) for f in falta), t0)
        if saida:
            os.makedirs(saida, exist_ok=True)
        argv = [achar(argv[0]) or argv[0]] + [str(a) for a in argv[1:]]
        rc = self.executar(argv, os.path.join(self.saida, e.log), cwd or saida or self.saida, tempo or TEMPO_PADRAO)
        ok = sucesso() if sucesso else rc == 0
        if ok:
            resumo = resumo_ok() if resumo_ok else "pronto"
            if rc != 0 and not aceita_rc:
                return self.fechar(e, "aviso", f"{resumo}; o comando saiu com {rc} (veja o log)", t0, saida)
            return self.fechar(e, "ok", resumo, t0, saida)
        resumo = f"falhou (saída {rc}); veja {e.log}"
        if rc == -9 or rc == 137:
            resumo = f"interrompido (tempo ou memória); veja {e.log}"
        if dica_falha:
            resumo += ". " + dica_falha
        return self.fechar(e, "falhou", resumo, t0, saida)

    def interna(self, ident, titulo, func, *, saida=None, principal=False, precisa=(), com_log=False):
        """Uma etapa feita pelo próprio motor; func() (ou func(log)) devolve o resumo."""
        e = self.abrir(ident, titulo, principal)
        t0 = time.time()
        falta = self.faltando(precisa)
        if falta:
            return self.fechar(e, "pulada", "; ".join(dica_ferramenta(f) for f in falta), t0)
        try:
            resumo = func(os.path.join(self.saida, e.log)) if com_log else func()
            return self.fechar(e, "ok", resumo or "pronto", t0, saida)
        except Pulada as x:
            return self.fechar(e, "pulada", str(x), t0)
        except (Falha, OSError, ValueError, KeyError, IndexError, EOFError, struct.error, zipfile.BadZipFile,
                tarfile.TarError, lzma.LZMAError, zlib.error, pickle.UnpicklingError, urllib.error.URLError) as x:
            return self.fechar(e, "falhou", str(x) or x.__class__.__name__, t0, saida)

    def executar(self, argv, log, cwd, tempo):
        os.makedirs(cwd, exist_ok=True)
        with open(log, "ab") as f:
            f.write(("$ " + " ".join(argv) + "\n").encode())
            f.flush()
            try:
                p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     cwd=cwd, start_new_session=True)
            except OSError as x:
                f.write(f"não deu para rodar: {x}\n".encode())
                return 127
            self.filho = p
            vigia = threading.Timer(tempo, self.matar_filho)
            vigia.daemon = True
            vigia.start()
            ultimo = 0.0
            try:
                for linha in p.stdout:
                    f.write(linha)
                    agora = time.time()
                    texto = linha.decode(errors="replace").rstrip()
                    # Para a tela, no máximo umas linhas por segundo; o log tem tudo.
                    if texto and agora - ultimo > 0.25:
                        ultimo = agora
                        self.dizer("    | " + texto[:300])
                rc = p.wait()
            finally:
                vigia.cancel()
                self.filho = None
        return rc

    def matar_filho(self):
        p = self.filho
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass

    # ── o roteiro ──

    def rodar(self):
        self.evento("inicio", revisao=MOTOR_REVISAO, protocolo=PROTOCOLO, arquivo=self.alvo, saida=self.saida,
                    completo=self.completo, pid=os.getpid())
        self.dizer(f"Motor da bancada (revisão {MOTOR_REVISAO}): {self.alvo}")
        self.ident = ident = identificar(self.alvo)
        self.evento("tipo", tipo=ident["tipo"], nome=ident["nome"], motor_jogo=ident["motor_jogo"],
                    motor_nome=MOTORES.get(ident["motor_jogo"]), evidencias=ident["evidencias"])
        motor_txt = f" · {MOTORES[ident['motor_jogo']]}" if ident["motor_jogo"] else ""
        self.dizer(f"Tipo: {ident['nome']}{motor_txt} ({'; '.join(ident['evidencias'])})")
        self.receita(self.alvo, ident, 0)
        return self.relatorio()

    def receita(self, alvo, ident, prof):
        t = ident["tipo"]
        if t in ("apk", "xapk", "apks"):
            self.receita_apk(alvo, ident)
        elif t == "aab":
            self.externa("jadx", "Código Java/Kotlin (jadx)", ["jadx", "--no-res", "-j", threads(), "-d",
                         self.dir("java"), alvo], precisa=["jadx"], saida=self.dir("java"),
                         sucesso=lambda: tem_arquivos(self.dir("java"), ".java"), resumo_ok=self.resumo_java, aceita_rc=True)
            self.proximo("Para instalar um AAB é preciso gerar os APKs com o bundletool (não está na bancada); "
                         "se tiver o APK ou XAPK do mesmo app, rode o motor nele.")
        elif t == "ipa":
            self.receita_ipa(alvo)
        elif t == "jar":
            self.externa("jadx", "Código Java (jadx)", ["jadx", "-j", threads(), "-d", self.dir("java"), alvo],
                         precisa=["jadx"], saida=self.dir("java"),
                         sucesso=lambda: tem_arquivos(self.dir("java"), ".java"), resumo_ok=self.resumo_java, aceita_rc=True)
            if "J2ME" in ident["nome"]:
                self.proximo("Para jogar no Android, abra o JAR no J2ME Loader (app à parte).")
        elif t == "love":
            self.interna("love", "Extrair o jogo LÖVE (Lua)", lambda: f"{extrair_zip_seguro(alvo, self.dir('love'))} "
                         "arquivos; o código .lua já é legível", saida="love", principal=True)
        elif t == "pe_dotnet":
            self.ilspy(alvo, self.dir("csharp"), "csharp")
        elif t == "clickteam":
            self.clickteam(alvo, "ccn" if not alvo.lower().endswith(".exe") else "exe")
        elif t == "godot":
            self.godot(alvo)
        elif t == "gamemaker":
            self.gamemaker(alvo)
        elif t == "rpa":
            self.interna("rpa", "Extrair o .rpa (Ren'Py)", lambda: f"{extrair_rpa(alvo, self.dir('renpy'))} arquivos",
                         saida="renpy", principal=True)
            self.nota_renpy()
        elif t == "swf":
            self.swf(alvo)
        elif t == "hermes":
            self.hermes(alvo, self.dir("react-native"))
        elif t == "unity_bundle":
            self.assetripper(alvo, self.dir("unity/projeto"), principal=True)
        elif t == "wwd":
            out = os.path.join(self.dir("wwd"), os.path.splitext(os.path.basename(alvo))[0] + ".html")
            self.externa("wwd2html", "Nível WAP32 em HTML (wwd2html)", ["wwd2html", alvo, out], precisa=["wwd2html"],
                         saida=self.dir("wwd"), sucesso=lambda: os.path.isfile(out))
            self.proximo("O HTML usa as imagens de CLAW/, extraídas do CLAW.REZ do jogo.")
        elif t == "smk":
            self.externa("smk-extract", "Quadros e som do vídeo Smacker", ["smk-extract", alvo, self.dir("smk")],
                         precisa=["smk-extract"], saida=self.dir("smk"), sucesso=lambda: tem_arquivos(self.dir("smk")))
        elif t in ("zip", "arquivo", "instalador") and prof < 2:
            self.extrair_e_seguir(alvo, prof)
        elif t == "pasta" and prof < 2:
            self.receita_pasta(alvo, prof)
        elif t in ("elf", "macho", "pe"):
            self.binario(alvo, ident)
        elif t == "pyinstaller":
            self.binario(alvo, ident)
            self.manual("Programa Python empacotado com o PyInstaller: extraia com o pyinstxtractor e "
                        "descompile os .pyc (as ferramentas não estão na bancada).")
        elif t == "n64":
            self.manual("ROM de N64: o N64Recomp precisa de um arquivo .toml do jogo (funções e endereços) e do "
                        "runtime N64ModernRuntime; não há receita genérica. Comece por N64Recomp --help na bancada.")
        elif t == "ps3":
            self.manual("Executável de PS3: o Vajra/ps3recomp precisa do EBOOT.ELF decifrado do jogo e de "
                        "configuração por jogo.")
        else:
            self.interna("file", "Olhar o arquivo (file)", self.info_file, principal=False)
            self.manual("O motor não reconheceu o formato. Abra no terminal da Mesa e investigue com file, "
                        "xxd, strings, r2 ou extrair.")

    # ── APK ──

    def receita_apk(self, alvo, ident):
        motor = ident["motor_jogo"]
        if ident["tipo"] == "apk":
            partes, base = [alvo], alvo
        else:
            pasta = self.dir("apks")
            self.interna("separar", "Separar os APKs do pacote", lambda: self.separar_apks(alvo, pasta),
                         saida="apks", principal=True)
            partes = sorted(os.path.join(pasta, a) for a in os.listdir(pasta) if a.lower().endswith(".apk"))
            if not partes:
                return
            base = escolher_base(partes)
        pac = Pacote(partes)
        self.interna("info", "Ler o APK", lambda: self.info_apk(pac, base, ident), saida="info.txt")
        out = os.path.join(self.saida, "apktool")
        self.externa("apktool", "Abrir o APK e os recursos (apktool)", ["apktool", "d", "-f", "-o", out, base],
                     precisa=["apktool"], cwd=self.saida, saida=out,
                     sucesso=lambda: os.path.isfile(os.path.join(out, "AndroidManifest.xml")),
                     resumo_ok=lambda: self.resumo_apktool(out))
        java = self.dir("java")
        self.externa("jadx", "Código Java/Kotlin (jadx)", ["jadx", "--no-res", "-j", threads(), "-d", java, base],
                     precisa=["jadx"], saida=java, sucesso=lambda: tem_arquivos(java, ".java"),
                     resumo_ok=self.resumo_java, principal=motor == "nativo", aceita_rc=True)
        passo = getattr(self, "apk_" + (motor or "nativo"), None)
        if passo:
            passo(pac, alvo, base)
        if self.reemp:
            self.reempacotar(base, partes)
        else:
            self.proximo("Reempacotar foi desligado (--sem-reempacotar).")

    def separar_apks(self, alvo, pasta):
        n = 0
        with zipfile.ZipFile(alvo) as z:
            for info in z.infolist():
                low = info.filename.lower()
                if info.is_dir() or not (low.endswith(".apk") or low.endswith(".obb")):
                    continue
                sub = "obb" if low.endswith(".obb") else ""
                dest = seguro(pasta, os.path.join(sub, os.path.basename(info.filename)))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with z.open(info) as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                n += 1
        return f"{n} arquivos (APKs e OBBs) em apks/"

    def info_apk(self, pac, base, ident):
        abis = sorted({n.split("/")[1] for n in pac.todos() if n.startswith("lib/") and n.count("/") >= 2})
        dex = len([n for n in pac.todos() if n.startswith("classes") and n.endswith(".dex")])
        linhas = [f"Arquivo: {self.alvo}", f"Tipo: {ident['nome']}",
                  f"Motor/linguagem: {MOTORES.get(ident['motor_jogo'], '?')}",
                  "Evidências: " + "; ".join(ident["evidencias"]),
                  f"APK base: {os.path.basename(base)}",
                  "Partes: " + ", ".join(f"{os.path.basename(p)} ({tamanho_legivel(os.path.getsize(p))})" for p in pac.zips),
                  "ABIs: " + (", ".join(abis) or "nenhuma (só Java/Kotlin)"),
                  f"Arquivos .dex: {dex}"]
        if abis and "arm64-v8a" not in abis:
            linhas.append("Aviso: sem arm64-v8a; num celular de 64 bits só roda se ele aceitar 32 bits.")
        with open(os.path.join(self.saida, "info.txt"), "w") as f:
            f.write("\n".join(linhas) + "\n")
        return f"ABIs: {', '.join(abis) or 'nenhuma'}; {dex} dex"

    def resumo_apktool(self, out):
        try:
            with open(os.path.join(out, "AndroidManifest.xml"), errors="replace") as f:
                m = f.read(8192)
            i = m.find('package="')
            if i >= 0:
                return "pacote " + m[i + 9:m.index('"', i + 9)]
        except (OSError, ValueError):
            pass
        return "pronto"

    def resumo_java(self):
        texto = f"{contar_arquivos(self.dir('java'), '.java')} arquivos .java"
        log = self.etapas[-1].log if self.etapas else None
        try:
            with open(os.path.join(self.saida, log), errors="replace") as f:
                fim = f.read()[-4000:]
            i = fim.rfind("finished with errors, count:")
            if i >= 0:
                n = fim[i + 28:].split()[0]
                texto += f"; {n} classes ou métodos não descompilaram (normal; ficam como comentário)"
        except (OSError, TypeError, IndexError):
            pass
        return texto

    def apk_unity_il2cpp(self, pac, alvo, base):
        libs = pac.achar(lambda n: n.startswith("lib/") and n.endswith("/libil2cpp.so"))
        metas = pac.achar(lambda n: n.endswith("Metadata/global-metadata.dat"))
        if not libs or not metas:
            self.manual("O APK não traz a libil2cpp.so ou o global-metadata.dat (podem estar num OBB, num pacote de "
                        "assets ou cifrados). Com o jogo aberto, tire os dois da memória e rode o il2cppdumper neles.")
        else:
            pasta = self.dir("unity")
            lib, meta = os.path.join(pasta, "libil2cpp.so"), os.path.join(pasta, "global-metadata.dat")

            def tirar():
                pac.extrair(*libs[0], lib)
                pac.extrair(*metas[0], meta)
                return f"{libs[0][1]} e o metadata em unity/"
            if self.interna("unity-arquivos", "Tirar a libil2cpp.so e o global-metadata.dat", tirar, saida="unity"):
                self.il2cppdumper(lib, meta, os.path.join(pasta, "il2cpp"))
        self.unity_completo(alvo, il2cpp=True)

    def apk_unity_mono(self, pac, alvo, base):
        pasta = self.dir("unity/Managed")
        dlls = pac.achar(lambda n: n.startswith("assets/bin/Data/Managed/") and n.endswith(".dll"))

        def tirar():
            for z, n in dlls:
                pac.extrair(z, n, seguro(pasta, os.path.basename(n)))
            return f"{len(dlls)} DLLs em unity/Managed/"
        if self.interna("unity-dlls", "Tirar as DLLs do jogo", tirar, saida="unity/Managed"):
            self.ilspy_jogo(pasta)
        self.unity_completo(alvo, il2cpp=False)

    def apk_unity(self, pac, alvo, base):
        self.manual("Jogo Unity sem as DLLs nem o IL2CPP no APK: o código deve estar num OBB ou baixado depois. "
                    "Se tiver o OBB (Android/obb/<pacote>), rode o motor numa pasta com o APK e o OBB.")
        self.unity_completo(alvo, il2cpp=False)

    def unity_completo(self, alvo, il2cpp):
        if not self.completo:
            extra = "o Cpp2IL (C# aproximado dos métodos) e " if il2cpp else ""
            self.proximo(f'Com "Completo" ligado o motor também roda {extra}o AssetRipper (projeto Unity com '
                         "cenas, imagens, sons e modelos). Pode demorar e usar bastante memória.")
            return
        if il2cpp:
            out = self.dir("unity/cpp2il")
            self.externa("cpp2il", "C# reconstruído (Cpp2IL)", ["cpp2il", "--game-path", alvo, "--output-as",
                         "diffable-cs", "--output-to", out], precisa=["cpp2il"], saida=out,
                         sucesso=lambda: tem_arquivos(out), principal=False)
        self.assetripper(alvo, self.dir("unity/projeto"))

    def apk_flutter(self, pac, alvo, base):
        pasta = self.dir("flutter")
        libs = os.path.join(pasta, "lib")

        def tirar():
            app = pac.achar(lambda n: n.startswith("lib/") and n.endswith("/libapp.so"))
            if not app:
                raise Falha("sem libapp.so (o código Dart compilado)")
            abi = app[0][1].split("/")[1]
            fl = pac.achar(lambda n: n == f"lib/{abi}/libflutter.so")
            os.makedirs(libs, exist_ok=True)
            pac.extrair(*app[0], os.path.join(libs, "libapp.so"))
            if fl:
                pac.extrair(*fl[0], os.path.join(libs, "libflutter.so"))
            n = pac.extrair_prefixo("assets/flutter_assets/", os.path.join(pasta, "flutter_assets"))
            return f"libapp.so ({abi}) e {n} arquivos de flutter_assets/"
        ok = self.interna("flutter-arquivos", "Tirar o código Dart compilado e os assets", tirar, saida="flutter",
                          principal=True)
        if ok and self.completo:
            out = self.dir("flutter/blutter")
            self.externa("blutter", "Recuperar classes e funções Dart (blutter)", ["blutter", libs, out],
                         precisa=["blutter"], saida=out, sucesso=lambda: tem_arquivos(out),
                         dica_falha="Na primeira vez o blutter baixa e compila o Dart da versão do app: precisa de internet.")
        elif ok:
            self.proximo('Com "Completo" ligado o motor roda o blutter (classes, funções e um script do Frida). Na '
                         "primeira vez para cada versão do Dart ele baixa e compila o Dart: precisa de internet e demora.")

    def apk_hermes(self, pac, alvo, base):
        pasta = self.dir("react-native")
        bundle = os.path.join(pasta, "index.android.bundle")
        achado = pac.achar(lambda n: n == "assets/index.android.bundle")
        if self.interna("rn-bundle", "Tirar o bundle do React Native", lambda: (pac.extrair(*achado[0], bundle), "pronto")[1],
                        saida="react-native"):
            self.hermes(bundle, pasta)

    def apk_react_native(self, pac, alvo, base):
        pasta = self.dir("react-native")
        achado = pac.achar(lambda n: n == "assets/index.android.bundle")
        self.interna("rn-bundle", "Tirar o JavaScript do React Native",
                     lambda: (pac.extrair(*achado[0], os.path.join(pasta, "index.android.bundle")),
                              "JavaScript legível em react-native/index.android.bundle")[1],
                     saida="react-native", principal=True)

    def apk_godot(self, pac, alvo, base):
        self.godot(base)

    def apk_gamemaker(self, pac, alvo, base):
        dest = os.path.join(self.dir("gamemaker"), "game.droid")
        achado = pac.achar(lambda n: n == "assets/game.droid")
        if self.interna("gm-dados", "Tirar o game.droid", lambda: (pac.extrair(*achado[0], dest), "pronto")[1],
                        saida="gamemaker"):
            self.gamemaker(dest)

    def apk_clickteam(self, pac, alvo, base):
        self.clickteam(base, "apk")

    def apk_renpy(self, pac, alvo, base):
        pasta = self.dir("renpy")

        def tirar():
            def sem_x(rel):
                return "/".join(p[2:] if p.startswith("x-") else p for p in rel.split("/"))
            n = pac.extrair_prefixo("assets/", pasta, filtro=lambda r: r.startswith(("x-game/", "x-renpy/")), renomear=sem_x)
            return f"{n} arquivos em renpy/"
        if self.interna("renpy", "Tirar o jogo Ren'Py", tirar, saida="renpy", principal=True):
            self.rpas(pasta)
        self.nota_renpy()

    def apk_cordova(self, pac, alvo, base):
        self.interna("web", "Tirar o app web (HTML/JS)", lambda: f"{pac.extrair_prefixo('assets/www/', self.dir('web'))} "
                     "arquivos em web/", saida="web", principal=True)

    def apk_capacitor(self, pac, alvo, base):
        self.interna("web", "Tirar o app web (HTML/JS)", lambda: f"{pac.extrair_prefixo('assets/public/', self.dir('web'))} "
                     "arquivos em web/", saida="web", principal=True)

    def apk_xamarin(self, pac, alvo, base):
        pasta = self.dir("dotnet")
        blob = pac.achar(lambda n: n.startswith("assemblies/") and n.endswith(".blob") or "/libassemblies." in n)
        dlls = pac.achar(lambda n: n.startswith("assemblies/") and n.endswith(".dll"))

        def tirar():
            n = 0
            for z, nome in dlls:
                with zipfile.ZipFile(z) as f:
                    dados = dll_xamarin(f.read(nome))
                dest = seguro(pasta, nome[len("assemblies/"):])
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as out:
                    out.write(dados)
                n += 1
            if not n:
                raise Pulada("as DLLs estão no assemblies.blob")
            return f"{n} DLLs em dotnet/"
        if dlls and self.interna("dotnet-dlls", "Tirar as DLLs do app", tirar, saida="dotnet", principal=True):
            self.ilspy_jogo(pasta)
        if blob and not dlls:
            self.manual("As DLLs .NET estão no assemblies.blob (formato do .NET 6+). Extraia com o pyxamstore "
                        "(não está na bancada) e rode o ilspycmd nelas.")

    def apk_kivy(self, pac, alvo, base):
        pasta = self.dir("python")
        achado = pac.achar(lambda n: n in ("assets/private.tar", "assets/private.mp3"))
        if not achado:
            return self.manual("App Python (python-for-android) sem o private.tar: o código está em outra parte.")

        def tirar():
            tar = os.path.join(pasta, "private.tar")
            pac.extrair(*achado[0], tar)
            n = extrair_tar_seguro(tar, os.path.join(pasta, "app"))
            os.remove(tar)
            return f"{n} arquivos em python/app/"
        self.interna("python", "Tirar o código Python", tirar, saida="python", principal=True)
        self.proximo("Arquivos .pyc precisam de um descompilador de Python (não está na bancada); os .py já são legíveis.")

    def apk_love(self, pac, alvo, base):
        pasta = self.dir("love")
        achado = pac.achar(lambda n: n == "assets/game.love")
        if not achado:
            return self.manual("Jogo LÖVE sem o assets/game.love: o jogo deve estar embutido de outro jeito.")

        def tirar():
            arq = os.path.join(pasta, "game.love")
            pac.extrair(*achado[0], arq)
            return f"{extrair_zip_seguro(arq, os.path.join(pasta, 'jogo'))} arquivos em love/jogo/"
        self.interna("love", "Tirar o jogo LÖVE (Lua)", tirar, saida="love", principal=True)

    def apk_unreal(self, pac, alvo, base):
        self.manual("Jogo Unreal Engine: o SDK (classes, offsets, .usmap) sai do Dumper-7 com o jogo rodando. "
                    f"Leia {DUMPER7}/LEIA-ME.txt (sem root: pôr a libDumper-7.so no APK aberto pelo apktool, "
                    "reempacotar e assinar). Os .pak/.utoc ficam no OBB e abrem no FModel com o .usmap.")

    def apk_cocos(self, pac, alvo, base):
        self.manual("Jogo Cocos2d-x: os scripts ficam em assets/ (.lua/.luac/.js/.jsc), quase sempre cifrados "
                    "com XXTEA; a chave fica na lib nativa (procure com r2 ou Ghidra).")

    def apk_nativo(self, pac, alvo, base):
        pass

    def reempacotar(self, base, partes):
        orig = os.path.join(self.saida, "apktool")
        if not os.path.isfile(os.path.join(orig, "apktool.yml")):
            return
        aapt2 = achar("aapt2")
        pasta = self.dir("reempacotado")
        nome = os.path.splitext(os.path.basename(base))[0] + "-reempacotado.apk"
        dest = os.path.join(pasta, nome)
        argv = ["apktool", "b", "-f", "-o", dest, orig] + (["--aapt", aapt2] if aapt2 else [])
        dica = "Se o erro for de recurso, edite apktool/ e rode de novo no terminal."
        ok = self.externa("apktool-b", "Reempacotar o APK (apktool b)", argv, precisa=["apktool", "aapt2"],
                          cwd=self.saida, saida=pasta, sucesso=lambda: os.path.isfile(dest), principal=False,
                          dica_falha=dica)
        primeira = self.etapas[-1]
        log = os.path.join(self.saida, primeira.log or "")
        if not ok and os.path.isfile(log) and recurso_com_cifrao(log):
            # O aapt2 do SDK (o ARM64 da bancada) recusa os recursos "$nome" que o
            # AGP gera; o aapt2 que vem no apktool aceita, mas é só x86.
            if self.interna("cifrao", "Renomear os recursos $ para o aapt2 do SDK",
                            lambda: f"{renomear_cifrao(orig)} recursos renomeados em apktool/res/", saida="apktool"):
                ok = self.externa("apktool-b2", "Reempacotar o APK de novo (apktool b)", argv,
                                  precisa=["apktool", "aapt2"], cwd=self.saida, saida=pasta,
                                  sucesso=lambda: os.path.isfile(dest), principal=False, dica_falha=dica)
                if ok:
                    primeira.estado = "aviso"
                    primeira.resumo = "o aapt2 recusou os recursos $; refeito depois de renomear"
                    self.evento("etapa_fim", n=primeira.n, id=primeira.id, estado=primeira.estado,
                                resumo=primeira.resumo, segundos=round(primeira.segundos, 1), saida=None)
        if not ok:
            return
        for p in partes:
            if p != base:
                shutil.copy(p, os.path.join(pasta, os.path.basename(p)))
        za = achar("zipalign")
        argv = ["uber-apk-signer", "-a", pasta, "--allowResign", "--overwrite"] + \
            (["--zipAlignPath", za] if za else ["--skipZipAlign"])
        if self.externa("assinar", "Alinhar e assinar (uber-apk-signer)", argv, precisa=["uber-apk-signer"],
                        saida=pasta, principal=False, resumo_ok=lambda: f"{nome} assinado com a chave de teste"):
            if len(partes) > 1:
                self.proximo("Os APKs em reempacotado/ foram assinados juntos: instale todos de uma vez com um "
                             "instalador de APKs divididos (SAI).")
            self.proximo("O APK reempacotado usa outra assinatura: desinstale o original antes de instalar.")

    # ── outras receitas ──

    def il2cppdumper(self, binario, meta, out):
        self.externa("il2cppdumper", "Dump do IL2CPP (Il2CppDumper)", ["il2cppdumper", binario, meta, out],
                     precisa=["il2cppdumper"], saida=out, aceita_rc=True,
                     sucesso=lambda: os.path.isfile(os.path.join(out, "dump.cs")),
                     resumo_ok=lambda: "dump.cs, script.json, il2cpp.h e DummyDll/ em " + os.path.relpath(out, self.saida),
                     dica_falha="Se o metadata estiver cifrado ou protegido, tire o global-metadata.dat da memória "
                     "com o jogo rodando.")

    def ilspy(self, dll, out, rotulo, principal=True):
        return self.externa("ilspy-" + rotulo, f"C# de {os.path.basename(dll)} (ILSpy)",
                            ["ilspycmd", "-p", "-o", out, dll], precisa=["ilspycmd"], saida=out,
                            sucesso=lambda: tem_arquivos(out, ".cs"), principal=principal,
                            resumo_ok=lambda: f"{contar_arquivos(out, '.cs')} arquivos .cs")

    def ilspy_jogo(self, pasta):
        nomes = sorted(os.listdir(pasta))
        alvo = [n for n in nomes if n.startswith(("Assembly-CSharp", "Assembly-UnityScript"))]
        if not alvo:
            ignorar = ("System", "Microsoft", "Mono", "Xamarin", "mscorlib", "netstandard", "Unity", "Java.Interop",
                       "_Microsoft", "Newtonsoft", "Google")
            alvo = [n for n in nomes if n.endswith(".dll") and not n.startswith(ignorar)][:8]
        for n in alvo:
            self.ilspy(os.path.join(pasta, n), os.path.join(self.dir("csharp"), os.path.splitext(n)[0]),
                       os.path.splitext(n)[0])

    def assetripper(self, entrada, out, principal=False):
        def rodar(log):
            porta = porta_livre()
            with open(log, "ab") as f:
                p = subprocess.Popen([achar("assetripper"), "--port", str(porta), "--headless", "--log", "false"],
                                     stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     cwd=os.path.dirname(out), start_new_session=True)
            self.filho = p
            abre = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            url = f"http://127.0.0.1:{porta}"
            try:
                limite = time.time() + 300
                while True:
                    if p.poll() is not None:
                        raise Falha(f"o AssetRipper fechou ao abrir (saída {p.returncode})")
                    try:
                        abre.open(url + "/", timeout=5).close()
                        break
                    except urllib.error.HTTPError:
                        break
                    except OSError:
                        if time.time() > limite:
                            raise Falha("o AssetRipper não abriu em 5 min") from None
                        time.sleep(1)
                for rota, caminho in (("/LoadFile", entrada), ("/Export/UnityProject", out)):
                    dados = urllib.parse.urlencode({"Path": caminho}).encode()
                    try:
                        abre.open(urllib.request.Request(url + rota, data=dados), timeout=6 * 3600).close()
                    except urllib.error.HTTPError as x:
                        if x.code >= 400:
                            raise Falha(f"o AssetRipper respondeu {x.code} em {rota}") from x
            finally:
                if p.poll() is None:
                    try:
                        os.killpg(p.pid, signal.SIGTERM)
                        p.wait(20)
                    except (OSError, subprocess.TimeoutExpired):
                        os.killpg(p.pid, signal.SIGKILL)
                self.filho = None
            if not tem_arquivos(out):
                raise Falha("o AssetRipper não exportou nada (veja o log)")
            return f"{contar_arquivos(out)} arquivos em {os.path.relpath(out, self.saida)}"
        self.interna("assetripper", "Projeto Unity com cenas e recursos (AssetRipper)", rodar, saida=out,
                     principal=principal, precisa=["assetripper"], com_log=True)

    def clickteam(self, jogo, tipo):
        pasta = self.dir("clickteam")
        forca = [] if tipo == "apk" else ["-forcetype", tipo]
        self.externa("ctfak", "Recursos do jogo Clickteam (CTFAK 2.0)",
                     ["ctfak", "-path", jogo, "-parameters", "", "-tool", "Dump Everything", "-closeonfinish"] + forca,
                     precisa=["ctfak"], saida=pasta, sucesso=lambda: tem_arquivos(os.path.join(pasta, "Dumps")),
                     resumo_ok=lambda: f"{contar_arquivos(os.path.join(pasta, 'Dumps'))} arquivos em clickteam/Dumps/")
        self.externa("ctfak-mfa", "Projeto editável .mfa (CTFAK 2.0)",
                     ["ctfak", "-path", jogo, "-parameters", "", "-tool", "Export as MFA", "-closeonfinish"] + forca,
                     precisa=["ctfak"], saida=pasta, sucesso=lambda: tem_arquivos(pasta, ".mfa"), principal=False,
                     dica_falha="Nem todo jogo exporta para .mfa; os recursos da etapa anterior continuam valendo.")
        if tem_arquivos(pasta, ".mfa"):
            self.proximo("O .mfa abre no Clickteam Fusion 2.5 (Windows); para portar, o nuclearrt usa a "
                         "exportação desse editor.")
        if tipo != "apk" and self.completo:
            out = self.dir("clickteam/anaconda")
            self.externa("anaconda", "Descompilação clássica (Anaconda)", ["anaconda-decompile", jogo, out],
                         precisa=["anaconda-decompile"], saida=out, sucesso=lambda: tem_arquivos(out), principal=False,
                         dica_falha="O Anaconda só entende jogos antigos (MMF 1.5/2.0).")

    def godot(self, jogo):
        out = self.dir("godot")
        self.externa("gdre", "Recuperar o projeto Godot (gdre-tools)", ["gdre-tools", f"--recover={jogo}",
                     f"--output={out}"], precisa=["gdre-tools"], saida=out, sucesso=lambda: tem_arquivos(out),
                     resumo_ok=lambda: f"{contar_arquivos(out)} arquivos em godot/"
                     + ("" if os.path.isfile(os.path.join(out, "project.godot")) else " (sem project.godot)"),
                     dica_falha="Jogos com o .pck cifrado precisam da chave (--key=).")

    def gamemaker(self, dados):
        out = self.dir("gamemaker/dump")
        self.externa("undertalemodcli", "Código, textos e imagens do GameMaker (UndertaleModCli)",
                     ["undertalemodcli", "dump", dados, "-o", out, "-c", "UMT_DUMP_ALL", "-s", "-t"],
                     precisa=["undertalemodcli"], saida=out, sucesso=lambda: tem_arquivos(out),
                     resumo_ok=lambda: f"{contar_arquivos(out)} arquivos em gamemaker/dump/",
                     dica_falha="Jogos compilados com YYC não têm o código no data.win (só os recursos).")

    def hermes(self, bundle, pasta):
        js = os.path.join(pasta, "index.js")
        self.externa("hermes-dec", "Descompilar o bytecode Hermes (hermes-dec)",
                     [python3(), achar("hermes-dec") or "hbc-decompiler", bundle, js], precisa=["hermes-dec"],
                     saida=pasta, sucesso=lambda: os.path.isfile(js) and os.path.getsize(js) > 0,
                     resumo_ok=lambda: f"index.js ({tamanho_legivel(os.path.getsize(js))})")

    def rpas(self, pasta):
        arqs = [os.path.join(r, a) for r, _, fs in os.walk(pasta) for a in fs if a.lower().endswith(".rpa")]
        for a in arqs:
            rel = os.path.relpath(a, pasta)
            self.interna("rpa", f"Extrair {rel}", lambda a=a: f"{extrair_rpa(a, os.path.dirname(a))} arquivos",
                         saida=os.path.dirname(a), principal=True)

    def nota_renpy(self):
        self.proximo("Os scripts .rpyc ficam compilados: descompile com o unrpyc (não está na bancada). Imagens, "
                     "sons e os .rpy que o jogo trouxer já são legíveis.")

    def swf(self, arq):
        pasta = self.dir("swf")
        self.interna("swf", "Imagens, sons e ActionScript do SWF",
                     lambda: "{} recursos em swf/ ({} quadros)".format(*recursos_swf(arq, pasta)), saida="swf",
                     principal=True)
        quadros = self.dir("swf/quadros")
        self.externa("ruffle", "Quadros em PNG (Ruffle)", ["ruffle-exporter", "--frames", "10", arq, quadros],
                     precisa=["ruffle-exporter"], saida=quadros, sucesso=lambda: tem_arquivos(quadros, ".png"),
                     principal=False)
        self.proximo("Para jogar o SWF no celular: ruffle-web no terminal e abra o endereço no navegador. "
                     "O ActionScript 3 (.abc) descompila no JPEXS FFDec (fora da bancada).")

    def binario(self, arq, ident):
        out = os.path.join(self.saida, "binario.txt")

        def r2(log):
            if not achar("r2"):
                raise Pulada(dica_ferramenta("r2"))
            r = subprocess.run([achar("r2"), "-q", "-c", "iI;iS;iE~?;ii~?;iz~?", arq], capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=600)
            texto = r.stdout.decode(errors="replace")
            with open(out, "w") as f:
                f.write(texto)
            with open(log, "wb") as f:
                f.write(r.stderr)
            if r.returncode != 0 or not texto.strip():
                raise Falha(f"o radare2 saiu com {r.returncode}")
            return "cabeçalho, seções e contagens em binario.txt"
        self.interna("r2", "Informações do binário (radare2)", r2, saida="binario.txt", com_log=True)
        if ident["tipo"] == "macho" and macho_cifrado(arq):
            self.manual("O binário está cifrado (FairPlay): decifre num iPhone com jailbreak antes de analisar.")
        if ident["tipo"] == "pe":
            self.proximo("Programa de Windows: roda no Android pelo winlator (app à parte) ou no Linux com Box64 + Wine.")
        self.manual("Código nativo não volta a ser código-fonte sozinho: analise no Ghidra (analyzeHeadless ou "
                    "ghidra-mcp na bancada) ou no radare2, pelo terminal da Mesa.")

    def info_file(self):
        if not shutil.which("file"):
            raise Pulada("falta o comando file")
        r = subprocess.run(["file", "-b", self.alvo], capture_output=True, text=True, timeout=60)
        return r.stdout.strip()[:200] or "sem resposta"

    def extrair_e_seguir(self, alvo, prof):
        pasta = os.path.join(self.saida, "extraido" if prof == 0 else f"extraido-{prof}")

        def tirar(log):
            if achar("extrair"):
                with open(log, "wb") as f:
                    r = subprocess.run([achar("extrair"), alvo, pasta], stdout=f, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL)
                if r.returncode != 0:
                    raise Falha(f"o extrair recusou ou falhou (saída {r.returncode}); veja o log")
            elif zipfile.is_zipfile(alvo):
                extrair_zip_seguro(alvo, pasta)
            elif tarfile.is_tarfile(alvo):
                extrair_tar_seguro(alvo, pasta)
            else:
                raise Pulada(dica_ferramenta("extrair"))
            return f"{contar_arquivos(pasta)} arquivos em {os.path.relpath(pasta, self.saida)}/"
        if self.interna("extrair", "Descompactar", tirar, saida=pasta, principal=True, com_log=True):
            self.receita_pasta(pasta, prof + 1)

    def receita_pasta(self, pasta, prof):
        achados = analisar_pasta(pasta)
        por = {}
        for t, c in achados:
            por.setdefault(t, []).append(c)
        self.dizer(f"Na pasta: {', '.join(f'{len(v)} {k}' for k, v in por.items()) or 'nada conhecido'}")
        if "unity_il2cpp" in por:
            meta = por["unity_il2cpp"][0]
            raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(meta))))
            cand = [os.path.join(raiz, "GameAssembly.dll")] + \
                [os.path.join(r, a) for r, _, fs in os.walk(pasta) for a in fs if a in ("libil2cpp.so", "GameAssembly.dll")]
            binario = next((c for c in cand if os.path.isfile(c)), None)
            if binario:
                self.il2cppdumper(binario, meta, self.dir("unity/il2cpp"))
            else:
                self.manual("Achei o global-metadata.dat, mas não o GameAssembly.dll/libil2cpp.so do jogo.")
            if self.completo:
                self.assetripper(raiz, self.dir("unity/projeto"))
        elif "unity_mono" in por:
            managed = os.path.dirname(por["unity_mono"][0])
            self.ilspy_jogo(managed)
            if self.completo:
                self.assetripper(os.path.dirname(os.path.dirname(managed)), self.dir("unity/projeto"))
            else:
                self.proximo('Com "Completo" ligado o motor também roda o AssetRipper (projeto Unity).')
        elif "gamemaker" in por:
            self.gamemaker(por["gamemaker"][0])
        elif "godot" in por:
            self.godot(por["godot"][0])
        elif "rpa" in por:
            self.rpas(pasta)
            self.nota_renpy()
        elif "apk" in por or "clickteam" in por or "swf" in por or "love" in por or "exe" in por:
            for t in ("apk", "clickteam", "swf", "love", "exe"):
                for c in sorted(por.get(t, []), key=os.path.getsize, reverse=True)[:3]:
                    ident = identificar(c)
                    if ident["tipo"] in ("pe",) and t == "exe":
                        continue
                    self.dizer(f"Seguindo para {os.path.relpath(c, pasta)}: {ident['nome']}")
                    self.receita(c, ident, prof)
                    return
            self.manual("Só achei programas de Windows nativos na pasta; veja binario.txt e a análise no Ghidra.")
            exes = sorted(por["exe"], key=os.path.getsize, reverse=True)
            self.binario(exes[0], identificar(exes[0]))
        elif "bundle_js" in por:
            b = por["bundle_js"][0]
            if ler_cabeca(b, 8) == HERMES_MAGIC:
                self.hermes(b, self.dir("react-native"))
            else:
                self.proximo(f"{os.path.relpath(b, pasta)} é JavaScript legível.")
        elif "wwd" in por:
            for c in por["wwd"][:5]:
                self.receita(c, identificar(c), prof)
        else:
            self.manual("Não achei nada que o motor conheça na pasta. Abra no terminal da Mesa e investigue.")

    def receita_ipa(self, alvo):
        pasta = self.dir("ipa")
        if not self.interna("ipa", "Abrir o IPA", lambda: f"{extrair_zip_seguro(alvo, pasta)} arquivos em ipa/",
                            saida="ipa", principal=True):
            return
        payload = os.path.join(pasta, "Payload")
        apps = [os.path.join(payload, a) for a in os.listdir(payload) if a.endswith(".app")] if os.path.isdir(payload) else []
        if not apps:
            return self.manual("O IPA não tem Payload/*.app.")
        app = apps[0]
        info = {}

        def ler_info():
            with open(os.path.join(app, "Info.plist"), "rb") as f:
                info.update(plistlib.load(f))
            exe = os.path.join(app, info.get("CFBundleExecutable", ""))
            cif = macho_cifrado(exe)
            info["_cifrado"] = cif
            linhas = [f"{k}: {info.get(k)}" for k in ("CFBundleIdentifier", "CFBundleDisplayName", "CFBundleName",
                                                      "CFBundleShortVersionString", "MinimumOSVersion")]
            linhas.append("Executável cifrado (FairPlay): " + {True: "sim", False: "não", None: "?"}[cif])
            with open(os.path.join(self.saida, "info.txt"), "w") as f:
                f.write("\n".join(linhas) + "\n")
            return f"{info.get('CFBundleIdentifier')}, {'cifrado' if cif else 'sem cifra'}"
        self.interna("ipa-info", "Ler o Info.plist e a cifra", ler_info, saida="info.txt")
        if info.get("_cifrado"):
            self.manual("O executável do app está cifrado (FairPlay, de toda compra da App Store). Decifre num "
                        "iPhone com jailbreak (ipadecrypt, fairplay-decrypt) e rode o motor no IPA decifrado.")
        uf = os.path.join(app, "Frameworks", "UnityFramework.framework", "UnityFramework")
        meta = os.path.join(app, "Data", "Managed", "Metadata", "global-metadata.dat")
        if os.path.isfile(uf) and os.path.isfile(meta):
            if macho_cifrado(uf):
                self.manual("O UnityFramework está cifrado: decifre o IPA antes do Il2CppDumper.")
            else:
                self.il2cppdumper(uf, meta, self.dir("unity/il2cpp"))
        bundle = os.path.join(app, "main.jsbundle")
        if os.path.isfile(bundle):
            if ler_cabeca(bundle, 8) == HERMES_MAGIC:
                self.hermes(bundle, self.dir("react-native"))
            else:
                self.proximo("ipa/Payload/*.app/main.jsbundle é o JavaScript do app, já legível.")
        if os.path.isdir(os.path.join(app, "Frameworks", "App.framework")):
            self.manual("App Flutter de iOS: o código Dart fica em Frameworks/App.framework/App; o blutter da "
                        "bancada só trabalha com o Android.")

    # ── relatório ──

    def relatorio(self, cancelado=False):
        for e in self.etapas:
            if e.estado is None:
                e.estado, e.resumo = "cancelada", "interrompida"
        principais = [e for e in self.etapas if e.principal]
        oks = [e for e in principais if e.estado in ("ok", "aviso")]
        if cancelado:
            resultado = "cancelado"
        elif not oks:
            resultado = "manual" if self.ident and self.ident["tipo"] != "desconhecido" else "falhou"
        elif (any(e.estado == "falhou" for e in self.etapas) or any(e.estado in ("pulada", "aviso") for e in principais)
              or self.manuais):
            resultado = "semiautomatico"
        else:
            resultado = "automatico"
        nome_resultado = {"automatico": "automático: tudo rodou sozinho",
                          "semiautomatico": "semiautomático: parte rodou, veja os próximos passos",
                          "manual": "manual: o motor identificou, o trabalho é com você",
                          "falhou": "nada rodou", "cancelado": "cancelado"}[resultado]
        ident = self.ident or {"tipo": "?", "nome": "?", "motor_jogo": None, "evidencias": []}
        fim = time.time()
        dados = {"revisao": MOTOR_REVISAO, "protocolo": PROTOCOLO, "arquivo": self.alvo,
                 "tamanho": os.path.getsize(self.alvo) if os.path.isfile(self.alvo) else None,
                 "tipo": ident["tipo"], "nome": ident["nome"], "motor_jogo": ident["motor_jogo"],
                 "motor_nome": MOTORES.get(ident["motor_jogo"]), "evidencias": ident["evidencias"],
                 "completo": self.completo, "etapas": [e.json() for e in self.etapas],
                 "proximos": [{"texto": t, "manual": m} for t, m in self.proximos], "resultado": resultado,
                 "inicio": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.inicio)),
                 "segundos": round(fim - self.inicio, 1)}
        with open(os.path.join(self.saida, "relatorio.json"), "w") as f:
            json.dump(dados, f, ensure_ascii=False, indent=1)
        L = [f"Motor da bancada do Trecompi (revisão {MOTOR_REVISAO}), "
             f"{time.strftime('%d/%m/%Y %H:%M', time.localtime(self.inicio))}",
             "", f"Arquivo: {self.alvo}" + (f" ({tamanho_legivel(dados['tamanho'])})" if dados["tamanho"] else ""),
             f"Tipo: {ident['nome']}" + (f" · {MOTORES[ident['motor_jogo']]}" if ident["motor_jogo"] else "")]
        if ident["evidencias"]:
            L.append("Como identifiquei: " + "; ".join(ident["evidencias"]))
        L += [f"Resultado: {nome_resultado}", f"Tempo: {duracao(fim - self.inicio)}"
              + (" (modo completo)" if self.completo else ""), "", "Etapas:"]
        for e in self.etapas:
            onde = f"  -> {e.saida}" if e.saida and e.estado in ("ok", "aviso") else ""
            L.append(f"  {e.n:2d}. {e.estado:<7} {e.titulo} ({duracao(e.segundos)}){onde}")
            if e.resumo and e.resumo != "pronto":
                L.append(f"      {e.resumo}")
        if self.proximos:
            L += ["", "Próximos passos:"]
            L += [f"  - {'[manual] ' if m else ''}{t}" for t, m in self.proximos]
        L += ["", "Os logs de cada etapa estão em logs/. O terminal da Mesa abre nesta pasta."]
        with open(os.path.join(self.saida, "RELATORIO.txt"), "w") as f:
            f.write("\n".join(L) + "\n")
        self.dizer("\n" + "\n".join(L))
        self.evento("fim", resultado=resultado, relatorio=os.path.join(self.saida, "RELATORIO.txt"),
                    segundos=dados["segundos"])
        return 0


def recurso_com_cifrao(log):
    with open(log, errors="replace") as f:
        return any("invalid entry name '$" in linha or "invalid resource name '$" in linha for linha in f)


def renomear_cifrao(pasta):
    """Troca "$nome" por "cifrao_nome" nos arquivos de res/ e nas referências a eles."""
    res = os.path.join(pasta, "res")
    nomes = set()
    for raiz, _, arqs in os.walk(res):
        for a in arqs:
            if a.startswith("$"):
                nomes.add(a[1:].split(".")[0])
                os.rename(os.path.join(raiz, a), os.path.join(raiz, "cifrao_" + a[1:]))
    if not nomes:
        raise Falha("nenhum recurso com $ no nome")
    padrao = re.compile(r'(?<=[/"])\$(' + "|".join(map(re.escape, sorted(nomes, key=len, reverse=True)))
                        + r')(?![A-Za-z0-9_.])')
    for raiz, _, arqs in os.walk(res):
        for a in arqs:
            if a.endswith(".xml"):
                c = os.path.join(raiz, a)
                with open(c, encoding="utf-8", errors="surrogateescape") as f:
                    texto = f.read()
                novo = padrao.sub(r"cifrao_\1", texto)
                if novo != texto:
                    with open(c, "w", encoding="utf-8", errors="surrogateescape") as f:
                        f.write(novo)
    return len(nomes)


class Pacote:
    """Um APK, ou os APKs de um XAPK/APKS (base e divisões), lidos como um só."""

    def __init__(self, zips):
        self.zips = list(zips)
        self.nomes = {}
        for z in self.zips:
            with zipfile.ZipFile(z) as f:
                self.nomes[z] = f.namelist()

    def todos(self):
        return [n for ns in self.nomes.values() for n in ns]

    def achar(self, teste):
        achados = [(z, n) for z, ns in self.nomes.items() for n in ns if teste(n)]
        return sorted(achados, key=lambda zn: prioridade_abi(zn[1]))

    def extrair(self, z, n, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with zipfile.ZipFile(z) as f, f.open(n) as src, open(dest, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)

    def extrair_prefixo(self, prefixo, pasta, filtro=None, renomear=None):
        n = 0
        for z, ns in self.nomes.items():
            for nome in ns:
                if not nome.startswith(prefixo) or nome.endswith("/"):
                    continue
                rel = nome[len(prefixo):]
                if filtro and not filtro(rel):
                    continue
                self.extrair(z, nome, seguro(pasta, renomear(rel) if renomear else rel))
                n += 1
        return n


def escolher_base(partes):
    nomes = {os.path.basename(p): p for p in partes}
    if "base.apk" in nomes:
        return nomes["base.apk"]
    resto = [p for p in partes if not os.path.basename(p).startswith(("config.", "split_"))]
    return max(resto or partes, key=os.path.getsize)


# ─── linha de comando ───────────────────────────────────────────────────────


def saida_padrao(alvo):
    base = os.path.join(os.getcwd(), os.path.splitext(os.path.basename(alvo.rstrip("/")))[0] + "-motor")
    p, i = base, 2
    while os.path.exists(p) and os.listdir(p):
        p, i = f"{base}-{i}", i + 1
    return p


def ferramentas(como_json):
    lista = []
    for nome, (_, botao, para) in FERRAMENTAS.items():
        lista.append({"nome": nome, "presente": bool(achar(nome)), "botao": botao, "para": para})
    if como_json:
        print(json.dumps({"revisao": MOTOR_REVISAO, "ferramentas": lista}, ensure_ascii=False))
        return 0
    for f in lista:
        estado = "ok   " if f["presente"] else "falta"
        onde = "" if f["presente"] or not f["botao"] else f'  (botão "{f["botao"]}")'
        print(f"{estado} {f['nome']:<20} {f['para']}{onde}")
    return 0


def uso():
    print(__doc__.strip(), file=sys.stderr)
    return 2


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "ajuda"):
        return uso() if not argv else (print(__doc__.strip()) or 0)
    if argv[0] in ("--versao", "versao", "--version"):
        print(f"motor revisão {MOTOR_REVISAO} (protocolo {PROTOCOLO})")
        return 0
    carregar_env()
    if argv[0] == "receitas":
        print(RECEITAS, end="")
        return 0
    if argv[0] == "ferramentas":
        return ferramentas("--json" in argv[1:])
    if argv[0] == "identificar":
        args = [a for a in argv[1:] if a != "--json"]
        if len(args) != 1:
            return uso()
        if not os.path.exists(args[0]):
            print(f"motor: {args[0]} não existe", file=sys.stderr)
            return 1
        r = identificar(args[0])
        r["motor_nome"] = MOTORES.get(r["motor_jogo"])
        if "--json" in argv:
            print(json.dumps(r, ensure_ascii=False))
        else:
            print(f"{r['nome']}" + (f" · {r['motor_nome']}" if r["motor_nome"] else ""))
            for e in r["evidencias"]:
                print(f"  - {e}")
        return 0
    if argv[0] == "rodar":
        argv = argv[1:]
    alvo, saida, completo, reemp, eventos = None, None, False, True, False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--saida" and i + 1 < len(argv):
            saida = argv[i + 1]
            i += 1
        elif a.startswith("--saida="):
            saida = a.split("=", 1)[1]
        elif a == "--completo":
            completo = True
        elif a == "--sem-reempacotar":
            reemp = False
        elif a == "--eventos":
            eventos = True
        elif a.startswith("-") or alvo:
            return uso()
        else:
            alvo = a
        i += 1
    if not alvo:
        return uso()
    if not os.path.exists(alvo):
        print(f"motor: {alvo} não existe", file=sys.stderr)
        return 1
    alvo = os.path.abspath(alvo)
    saida = os.path.abspath(saida or saida_padrao(alvo))
    m = Motor(alvo, saida, completo, reemp, eventos)

    def parar(sig, _quadro):
        m.matar_filho()
        m.dizer("\nCancelado.")
        try:
            m.relatorio(cancelado=True)
        finally:
            os._exit(130)
    signal.signal(signal.SIGTERM, parar)
    signal.signal(signal.SIGINT, parar)
    try:
        return m.rodar()
    except Exception as x:  # o relatório sai mesmo com um erro do próprio motor
        import traceback
        with open(os.path.join(saida, "logs", "motor-erro.log"), "w") as f:
            traceback.print_exc(file=f)
        m.proximo(f"Erro interno do motor: {x!r} (logs/motor-erro.log)", manual=True)
        m.relatorio()
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
