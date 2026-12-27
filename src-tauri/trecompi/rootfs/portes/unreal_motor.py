#!/usr/bin/env python3
"""O motor da Unreal na mesa: instala o oficial da Epic e compila projetos com ele, sem internet depois de instalado.

uso: unreal-motor estado
     unreal-motor instalar ARQUIVO.zip|PASTA      o .zip do Linux que a Epic dá em unrealengine.com/linux
     unreal-motor baixar [VERSAO]                 a imagem oficial do GitHub (conta ligada à da Epic)
     unreal-motor android                         o Android SDK, o NDK e o Java que essa versão pede
     unreal-motor compilar PROJETO.uproject --para apk|linux|linux-arm64 [--saida PASTA] [--config Shipping]

O motor fica em /opt/unreal (ou onde a variável MOTOR_UNREAL disser)."""

import base64
import getpass
import hashlib
import http.client
import json
import os
import platform
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

CASA = os.environ.get("MOTOR_UNREAL") or "/opt/unreal"
SDK = os.environ.get("ANDROID_HOME") or "/opt/android-sdk"
IMAGEM = "epicgames/unreal-engine"
USUARIO = "unreal"  # o editor se recusa a rodar como root
# Símbolos de depuração, exemplos e o arquivo do acelerador de compilação que, aberto, ocupa 1 TB: não servem para compilar.
DISPENSA = re.compile(r"\.(debug|sym|pdb)$|(^|/)(Samples|Templates|FeaturePacks)/|(^|/)Engine/(Documentation|Extras/Redist)/", re.I)
GRANDE = 64 << 30
NDK = {"r25b": "25.1.8937393", "r25c": "25.2.9519653", "r26b": "26.1.10909125", "r27c": "27.2.12479018"}
# Para as versões cujo Android_SDK.json não disser: NDK, plataforma, build-tools e Java.
ANDROID = {(5, 3): ("r25b", "android-33", "33.0.1", 17), (5, 6): ("r25b", "android-34", "34.0.0", 17), (99, 0): ("r27c", "android-35", "35.0.1", 21)}
PLATAFORMA = {"apk": "Android", "linux": "Linux", "linux-arm64": "LinuxArm64"}


class Erro(Exception):
    pass


def diz(t):
    print(t, flush=True)


# ── o que está instalado ──

def versao(casa=CASA):
    try:
        with open(os.path.join(casa, "Engine/Build/Build.version"), encoding="utf-8-sig") as f:
            v = json.load(f)
        return v["MajorVersion"], v["MinorVersion"], v.get("PatchVersion", 0)
    except (OSError, ValueError, KeyError):
        return None


def uat(casa=CASA):
    return os.path.join(casa, "Engine/Build/BatchFiles/RunUAT.sh")


def pronto(casa=CASA):
    return bool(versao(casa)) and os.path.isfile(uat(casa)) and os.path.isfile(os.path.join(casa, ".trecompi-pronto"))


def instalado(casa=CASA):
    """O motor veio compilado (True) ou é o código-fonte (False)?"""
    return os.path.exists(os.path.join(casa, "Engine/Build/InstalledBuild.txt"))


def plataformas(casa=CASA):
    """Para onde este motor compila. O que veio pronto lista isso no BaseEngine.ini; o código-fonte compila para todas."""
    if not instalado(casa):
        return set(PLATAFORMA.values())
    achadas = set()
    for n in ("Engine/Config/BaseEngine.ini", "Engine/Config/InstalledPlatforms.ini"):
        try:
            with open(os.path.join(casa, n), encoding="utf-8", errors="replace") as f:
                achadas |= set(re.findall(r'PlatformName="(\w+)"', f.read()))
        except OSError:
            pass
    return achadas & set(PLATAFORMA.values()) or set(PLATAFORMA.values())


def estado():
    v = versao()
    if not v:
        diz(f"motor da Unreal: ainda não está em {CASA}")
        return 1
    diz(f"motor da Unreal {'.'.join(map(str, v))} em {CASA}{'' if pronto() else ' (instalação pela metade: rode o mesmo comando de novo)'}")
    diz("compila para: " + ", ".join(sorted(plataformas())))
    diz("Android: " + ("pronto" if ndk_pronto() else "falta o NDK (unreal-motor android)"))
    return 0


# ── instalar ──

def livre(pasta):
    while not os.path.isdir(pasta):
        pasta = os.path.dirname(pasta)
    return shutil.disk_usage(pasta).free


def cabe(precisa, onde):
    if precisa > (tem := livre(onde)):
        raise Erro(f"faltam {(precisa - tem) / 1e9:.0f} GB: o motor ocupa {precisa / 1e9:.0f} GB e há {tem / 1e9:.0f} GB livres")


def seguro(rel):
    c = os.path.normpath(os.path.join(CASA, rel))
    if not c.startswith(os.path.normpath(CASA) + os.sep):
        raise Erro(f"caminho estranho no pacote: {rel}")
    # Um atalho do próprio pacote não pode levar a escrita para fora.
    if os.path.commonpath([os.path.realpath(os.path.dirname(c)), os.path.realpath(CASA)]) != os.path.realpath(CASA):
        raise Erro(f"atalho para fora no pacote: {rel}")
    return c


def atalho(dest, alvo):
    dentro = os.path.normpath(os.path.join(os.path.dirname(dest), alvo))
    if os.path.isabs(alvo) or not dentro.startswith(os.path.normpath(CASA) + os.sep):
        return
    if os.path.lexists(dest):
        os.remove(dest)
    os.symlink(alvo, dest)


def grava(de, dest, tamanho, modo):
    # Escreve à parte e só então põe no lugar: se parar no meio, o que está no lugar está inteiro.
    with open(dest + ".parte", "wb") as f:
        shutil.copyfileobj(de, f, 1 << 20)
    if os.path.getsize(dest + ".parte") != tamanho:
        raise Erro(f"{os.path.basename(dest)} saiu incompleto")
    os.chmod(dest + ".parte", modo & 0o777 | 0o644)
    os.replace(dest + ".parte", dest)


def instalar(origem):
    origem = os.path.abspath(origem)
    if os.path.isdir(origem):
        if not versao(origem) or not os.path.isfile(uat(origem)):
            raise Erro("esta pasta não é um motor da Unreal (falta Engine/Build/BatchFiles/RunUAT.sh)")
        if os.path.lexists(CASA) and os.path.realpath(CASA) != os.path.realpath(origem):
            if not os.path.islink(CASA) and os.listdir(CASA):
                raise Erro(f"já há um motor em {CASA}")
            os.remove(CASA) if os.path.islink(CASA) else os.rmdir(CASA)
        if not os.path.lexists(CASA):
            os.symlink(origem, CASA)
        return preparar()
    if not zipfile.is_zipfile(origem):
        raise Erro("preciso do .zip do Linux que a Epic dá em unrealengine.com/linux, ou da pasta do motor já aberta")
    with zipfile.ZipFile(origem) as z:
        marca = next((n for n in z.namelist() if n.endswith("Engine/Build/Build.version")), None)
        if not marca:
            raise Erro("este .zip não é o motor da Unreal")
        raiz = marca[:-len("Engine/Build/Build.version")]
        itens = [i for i in z.infolist() if i.filename.startswith(raiz) and not i.is_dir() and i.file_size < GRANDE and not DISPENSA.search(i.filename[len(raiz):])]
        if not any(i.filename.endswith("BatchFiles/RunUAT.sh") for i in itens) or not any("/Binaries/Linux/" in i.filename for i in itens):
            raise Erro("este .zip não é o motor para Linux")
        total = sum(i.file_size for i in itens)
        faltam = [i for i in itens if not (os.path.lexists(c := os.path.join(CASA, i.filename[len(raiz):])) and (os.path.islink(c) or os.path.getsize(c) == i.file_size))]
        cabe(sum(i.file_size for i in faltam) + (2 << 30), CASA)
        diz(f"abrindo o motor: {len(itens)} arquivos, {total / 1e9:.1f} GB" + (f" (faltam {len(faltam)})" if len(faltam) < len(itens) else ""))
        feito, t = 0, time.time()
        for i in faltam:
            dest = seguro(i.filename[len(raiz):])
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            modo = i.external_attr >> 16
            if stat.S_ISLNK(modo):
                atalho(dest, z.read(i).decode())
            else:
                with z.open(i) as f:
                    grava(f, dest, i.file_size, modo)
            feito += i.file_size
            if time.time() - t > 20:
                t = time.time()
                diz(f"  {feito / 1e9:.1f} GB abertos")
    return preparar()


def pede(url, cab, tenta=4):
    for k in range(tenta):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=cab), timeout=60)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                raise
            erro = e
        except OSError as e:
            erro = e
        time.sleep(2 << k)
    raise Erro(f"sem conexão com {urllib.parse.urlsplit(url).netloc}: {erro}")


class SemCredencial(urllib.request.HTTPRedirectHandler):
    """O endereço para onde o GitHub manda já vem assinado: a credencial não vai junto."""

    def redirect_request(self, *a):
        r = super().redirect_request(*a)
        if r:
            r.headers.pop("Authorization", None)
        return r


def credencial():
    nome, chave = os.environ.get("UNREAL_GITHUB_USUARIO"), os.environ.get("UNREAL_GITHUB_CHAVE")
    if not chave and shutil.which("gh"):
        r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True)
        chave = r.stdout.strip() if not r.returncode else None
        nome = nome or "x"
    if not chave and sys.stdin.isatty():
        diz("Chave do GitHub com a permissão read:packages, da conta ligada à da Epic. Ela não fica guardada.")
        nome, chave = input("usuário do GitHub: ").strip(), getpass.getpass("chave: ").strip()
    if not chave:
        raise Erro("falta a chave do GitHub: rode no terminal, ou ponha em UNREAL_GITHUB_USUARIO e UNREAL_GITHUB_CHAVE")
    return base64.b64encode(f"{nome}:{chave}".encode()).decode()


def baixar(quer=None):
    urllib.request.install_opener(urllib.request.build_opener(SemCredencial))
    base = f"https://ghcr.io/v2/{IMAGEM}"
    basica = credencial()

    def ficha():
        with pede(f"https://ghcr.io/token?service=ghcr.io&scope=repository:{IMAGEM}:pull", {"Authorization": "Basic " + basica}) as r:
            return {"Authorization": "Bearer " + json.load(r)["token"]}
    try:
        cab = ficha()
        nomes, ult = [], ""
        while True:
            with pede(f"{base}/tags/list?n=1000{'&last=' + ult if ult else ''}", cab) as r:
                pagina = json.load(r).get("tags") or []
            nomes += pagina
            if len(pagina) < 1000:
                break
            ult = pagina[-1]
    except urllib.error.HTTPError as e:
        raise Erro(f"o GitHub não deixou ({e.code}): a conta precisa estar ligada à da Epic (unrealengine.com, em Apps and accounts), com o convite do "
                   "EpicGames no GitHub aceito, e a chave precisa de read:packages") from None
    boas = {tuple(map(int, m[1].split("."))): n for n in nomes if (m := re.fullmatch(r"dev-slim-(\d+(?:\.\d+)+)", n))}
    if quer:
        boas = {v: n for v, n in boas.items() if ".".join(map(str, v)).startswith(quer)}
    if not boas:
        raise Erro(f"não há imagem da versão {quer or ''}".strip())
    nome = boas[max(boas)]
    tipos = "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, " \
            "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"
    with pede(f"{base}/manifests/{nome}", {**cab, "Accept": tipos}) as r:
        m = json.load(r)
    if "manifests" in m:
        d = next(x["digest"] for x in m["manifests"] if x.get("platform", {}).get("architecture") == "amd64")
        with pede(f"{base}/manifests/{d}", {**cab, "Accept": tipos}) as r:
            m = json.load(r)
    camadas = m["layers"]
    diz(f"{nome}: {sum(c['size'] for c in camadas) / 1e9:.1f} GB para baixar")
    guarda = CASA + ".baixando"
    os.makedirs(guarda, exist_ok=True)
    with open(os.path.join(guarda, "versao"), "a+") as f:
        f.seek(0)
        if (antes := f.read()) not in ("", nome):
            raise Erro(f"há outra versão pela metade ({antes}) em {guarda}")
        if not antes:
            f.write(nome)
    for k, c in enumerate(camadas, 1):
        feita = os.path.join(guarda, c["digest"][7:] + ".feita")
        if os.path.exists(feita):
            continue
        cabe(c["size"] * 3, CASA)
        arq = os.path.join(guarda, "camada")
        for tentativa in range(20):
            tem = os.path.getsize(arq) if os.path.exists(arq) else 0
            if tem >= c["size"]:
                break
            try:
                with pede(f"{base}/blobs/{c['digest']}", {**ficha(), **({"Range": f"bytes={tem}-"} if tem else {})}) as r, \
                        open(arq, "ab" if tem and r.status == 206 else "wb") as f:
                    shutil.copyfileobj(r, f, 1 << 20)
            except (OSError, http.client.HTTPException) as e:
                time.sleep(min(60, 2 << tentativa))
                diz(f"  a conexão caiu ({e}); continuo de onde parou")
        h = hashlib.sha256()
        with open(arq, "rb") as f:
            while b := f.read(1 << 22):
                h.update(b)
        if "sha256:" + h.hexdigest() != c["digest"]:
            os.remove(arq)
            raise Erro("a parte baixada veio com defeito: rode de novo")
        abrir_camada(arq)
        os.remove(arq)
        open(feita, "w").close()
        diz(f"  parte {k} de {len(camadas)} pronta")
    shutil.rmtree(guarda)
    return preparar()


def abrir_camada(arq):
    """Uma camada da imagem: só o que está na pasta do motor. .wh.NOME apaga o NOME das camadas de baixo."""
    motor = re.compile(r"^(?:\./)?home/ue4/UnrealEngine/(.+)$")
    # O tar em modo de fluxo lê também o gzip sem precisar voltar atrás.
    with tarfile.open(arq, "r|*") as t:
        for i in t:
            m = motor.match(i.name)
            if not m or DISPENSA.search(m[1]):
                continue
            dest = seguro(m[1])
            pasta, nome = os.path.split(dest)
            if nome.startswith(".wh."):
                alvo = os.path.join(pasta, nome[4:])
                shutil.rmtree(alvo) if os.path.isdir(alvo) and not os.path.islink(alvo) else os.path.lexists(alvo) and os.remove(alvo)
            elif i.isdir():
                os.makedirs(dest, exist_ok=True)
            elif i.issym():
                os.makedirs(pasta, exist_ok=True)
                atalho(dest, i.linkname)
            elif i.islnk() and (a := motor.match(i.linkname)):
                os.makedirs(pasta, exist_ok=True)
                shutil.copy2(seguro(a[1]), dest)
            elif i.isfile() and i.size < GRANDE:
                os.makedirs(pasta, exist_ok=True)
                grava(t.extractfile(i), dest, i.size, i.mode)


# ── preparar ──

def preparar():
    if platform.machine() != "x86_64":
        n = envolver(CASA)
        if n:
            diz(f"{n} programas do motor são de PC (x86-64): passam a rodar pelo Box64")
    dono(CASA)
    open(os.path.join(CASA, ".trecompi-pronto"), "w").close()
    if "Android" in plataformas():
        try:
            android()
        except (Erro, OSError, subprocess.SubprocessError) as e:
            diz(f"o Android ficou faltando: {e}. Rode depois: unreal-motor android")
    return estado()


def envolver(raiz):
    """Os programas de PC desta pasta passam a ser chamados pelo Box64. As bibliotecas ficam como estão."""
    box = shutil.which("box64")
    if not box:
        raise Erro("falta o box64, que roda programas de PC neste aparelho")
    n = 0
    for r, _, fs in os.walk(raiz):
        for f in fs:
            c = os.path.join(r, f)
            if f.endswith(".x86_64") or re.search(r"\.so(\.[\d.]+)?$", f) or os.path.islink(c) or not os.access(c, os.X_OK):
                continue
            with open(c, "rb") as a:
                cab = a.read(20)
            # ELF, 64 bits, x86-64.
            if cab[:5] == b"\x7fELF\x02" and cab[18:20] == b"\x3e\x00":
                os.replace(c, c + ".x86_64")
                with open(c, "w") as a:
                    a.write(f'#!/bin/sh\nexec {box} "$(dirname "$(readlink -f "$0")")/{f}.x86_64" "$@"\n')
                os.chmod(c, 0o755)
                n += 1
    return n


def quem():
    """(uid, gid) de quem roda o motor, ou None se já não somos o root: o dono da pasta dele, ou um usuário só para isso."""
    if os.geteuid():
        return None
    st = os.stat(CASA)
    if st.st_uid:
        return st.st_uid, st.st_gid
    try:
        p = pwd.getpwnam(USUARIO)
    except KeyError:
        subprocess.run(["useradd", "-m", USUARIO], check=True)
        p = pwd.getpwnam(USUARIO)
    return p.pw_uid, p.pw_gid


def dono(pasta):
    if ids := quem():
        subprocess.run(["chown", "-RH", f"{ids[0]}:{ids[1]}", pasta], check=True)


def android_pede():
    v = versao()[:2]
    ndk, plat, bt, java = next(x for k, x in sorted(ANDROID.items()) if v <= k)
    try:
        with open(os.path.join(CASA, "Engine/Config/Android/Android_SDK.json"), encoding="utf-8-sig") as f:
            j = {k.lower(): str(x) for k, x in json.load(f).items() if isinstance(x, (str, int))}
        ndk = j.get("mainversion", ndk)
        plat, bt = j.get("platforms", plat), j.get("build-tools", bt)
        cheio = j.get("ndk") or NDK.get(ndk)
    except (OSError, ValueError):
        cheio = NDK[ndk]
    return {"ndk": cheio, "plataforma": plat, "build-tools": bt, "java": java}


def ndk_pronto():
    p = versao() and android_pede()
    d = os.path.join(SDK, "ndk", p["ndk"]) if p and p["ndk"] else ""
    return d if d and os.path.isfile(os.path.join(d, "source.properties")) else None


def android():
    p = android_pede()
    if not p["ndk"]:
        raise Erro("não sei que NDK esta versão da Unreal pede")
    if not ndk_pronto():
        sdkm = shutil.which("sdkmanager") or os.path.join(SDK, "cmdline-tools/latest/bin/sdkmanager")
        if not os.path.isfile(sdkm):
            raise Erro("falta o Android SDK da bancada completa")
        cabe(6 << 30, SDK)
        diz(f"baixando o NDK {p['ndk']} e o Android SDK que a Unreal pede")
        r = subprocess.run([sdkm, "--sdk_root=" + SDK, "--install", f"ndk;{p['ndk']}", f"platforms;{p['plataforma']}", f"build-tools;{p['build-tools']}", "platform-tools"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if not ndk_pronto():
            raise Erro("o NDK não baixou: " + (r.stderr.strip().splitlines() or ["sem motivo"])[-1])
        if platform.machine() != "x86_64":
            envolver(ndk_pronto())
    diz(f"Android pronto: NDK {p['ndk']}, {p['plataforma']}, build-tools {p['build-tools']}")
    return 0


def java(quer):
    achados = {}
    for d in [os.environ.get("JAVA_HOME"), *(os.path.join("/usr/lib/jvm", n) for n in sorted(os.listdir("/usr/lib/jvm")) if os.path.isdir("/usr/lib/jvm"))]:
        try:
            with open(os.path.join(d or "", "release")) as f:
                achados.setdefault(int(re.search(r'JAVA_VERSION="(\d+)', f.read())[1]), d)
        except (OSError, TypeError):
            pass
    return achados.get(quer) or next((achados[v] for v in sorted(achados) if v >= 17), None)


# ── compilar ──

def compilar(projeto, para, saida, config):
    if not pronto():
        raise Erro("o motor da Unreal ainda não está instalado: unreal-motor instalar ARQUIVO.zip")
    plat = PLATAFORMA[para]
    if plat not in plataformas():
        raise Erro(f"este motor não veio com {plat}: ele compila para {', '.join(sorted(plataformas()))}")
    projeto = os.path.abspath(projeto)
    if os.path.isdir(projeto):
        achados = [os.path.join(projeto, n) for n in sorted(os.listdir(projeto)) if n.endswith(".uproject")]
        if not achados:
            raise Erro("não há .uproject nesta pasta")
        projeto = achados[0]
    with open(projeto, encoding="utf-8-sig") as f:
        dados = json.load(f)
    pede_v = re.match(r"(\d+)\.(\d+)", str(dados.get("EngineAssociation", "")))
    v = versao()
    if pede_v and (int(pede_v[1]), int(pede_v[2])) > v[:2]:
        raise Erro(f"o projeto é da Unreal {pede_v[0]} e o motor instalado é o {v[0]}.{v[1]}: um motor mais velho não abre projeto mais novo")
    os.makedirs(saida, exist_ok=True)
    # Trabalha numa cópia: a compilação escreve dentro do projeto.
    obra = os.path.join(saida, ".obra")
    fora = shutil.ignore_patterns("Binaries", "Intermediate", "Saved", "DerivedDataCache", ".git", ".vs")
    fim = os.path.realpath(saida)
    shutil.copytree(os.path.dirname(projeto), obra, dirs_exist_ok=True, symlinks=True,
                    ignore=lambda d, ns: fora(d, ns) | {n for n in ns if os.path.realpath(os.path.join(d, n)) == fim})
    copia = os.path.join(obra, os.path.basename(projeto))
    if pede_v and (int(pede_v[1]), int(pede_v[2])) != v[:2]:
        diz(f"projeto da Unreal {pede_v[0]} aberto na {v[0]}.{v[1]}")
        dados["EngineAssociation"] = f"{v[0]}.{v[1]}"
        with open(copia, "w", encoding="utf-8") as f:
            json.dump(dados, f, indent="\t")
    amb = {**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "UE-LocalDataCachePath": os.path.join(obra, "DerivedDataCache")}
    argv = [uat(), "BuildCookRun", "-project=" + copia, "-noP4", "-utf8output", "-unattended", "-nullrhi", "-build", "-cook", "-allmaps", "-stage", "-pak", "-package",
            "-archive", "-archivedirectory=" + os.path.abspath(saida), "-platform=" + plat, "-clientconfig=" + config, "-nodebuginfo", "-skipbuildeditor" if instalado()
            and not os.path.isdir(os.path.join(obra, "Source")) else "-prereqs"]
    if instalado():
        argv.append("-installed")
    if platform.machine() != "x86_64":
        amb["UE_USE_SYSTEM_DOTNET"] = "1"  # o .NET da bancada é deste processador; o que vem no motor é de PC
    if para == "apk":
        if not ndk_pronto():
            android()
        p = android_pede()
        j = java(p["java"])
        if not j:
            raise Erro(f"falta o Java {p['java']}")
        ndk = ndk_pronto()
        amb.update(ANDROID_HOME=SDK, ANDROID_SDK_ROOT=SDK, NDKROOT=ndk, NDK_ROOT=ndk, ANDROID_NDK_ROOT=ndk, JAVA_HOME=j)
        argv.append("-cookflavor=ASTC")
        # Tudo num APK só, para instalar com um toque.
        os.makedirs(os.path.join(obra, "Config"), exist_ok=True)
        with open(os.path.join(obra, "Config/DefaultEngine.ini"), "a", encoding="utf-8") as f:
            f.write("\n[/Script/AndroidRuntimeSettings.AndroidRuntimeSettings]\nbPackageDataInsideApk=True\nbBuildForArm64=True\nbBuildForX8664=False\n")
    if ids := quem():
        subprocess.run(["chown", "-R", f"{ids[0]}:{ids[1]}", os.path.abspath(saida)], check=True)
        try:
            p = pwd.getpwuid(ids[0])
            amb.update(HOME=p.pw_dir, USER=p.pw_name, LOGNAME=p.pw_name)
        except KeyError:
            amb.update(HOME=obra)
        outro = ["setpriv", f"--reuid={ids[0]}", f"--regid={ids[1]}", "--clear-groups"]
        for c in (uat(), copia):
            if subprocess.run([*outro, "test", "-r", c], stderr=subprocess.DEVNULL).returncode:
                raise Erro(f"a Unreal não roda como root, e o usuário dela não chega em {c}: use uma pasta que todos possam abrir, como /workspace")
        argv = [*outro, *argv]
    diz(f"compilando {os.path.basename(projeto)} para {plat} com a Unreal {v[0]}.{v[1]}")
    rc = subprocess.run(argv, env=amb, cwd=CASA, stdin=subprocess.DEVNULL).returncode
    if rc:
        raise Erro(f"a Unreal saiu com {rc}; o motivo está nas linhas acima, na primeira que diz Error")
    shutil.rmtree(obra, ignore_errors=True)
    if para == "apk":
        apks = [os.path.join(r, f) for r, _, fs in os.walk(saida) for f in fs if f.endswith(".apk") and not f.startswith("AFS_")]
        if not apks:
            raise Erro("a Unreal terminou, mas não achei o APK")
        diz("pronto: " + max(apks, key=os.path.getsize))
    else:
        diz("pronto: " + saida)
    return 0


def main(a):
    def opcao(n, padrao=None):
        if n in a:
            i = a.index(n)
            if i + 1 >= len(a):
                raise Erro(f"falta o valor de {n}")
            v = a[i + 1]
            del a[i:i + 2]
            return v
        return padrao
    try:
        para, saida, config = opcao("--para", "apk"), opcao("--saida"), opcao("--config", "Shipping")
        match a:
            case ["estado"]:
                return estado()
            case ["instalar", origem]:
                return instalar(origem)
            case ["baixar"] | ["baixar", _]:
                return baixar(*a[1:])
            case ["android"] if versao():
                return android()
            case ["compilar", projeto] if para in PLATAFORMA and config in ("Shipping", "Development", "Test"):
                return compilar(projeto, para, saida or (p if os.path.isdir(p := os.path.abspath(projeto)) else os.path.dirname(p)) + "-" + para, config)
            case ["-h" | "--help"]:
                print(__doc__)
                return 0
        print(__doc__, file=sys.stderr)
        return 2
    except (Erro, zipfile.BadZipFile, urllib.error.URLError) as e:
        print(f"unreal-motor: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
