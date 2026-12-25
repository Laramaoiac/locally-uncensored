"""Jogo de Windows: qual é o programa certo da pasta, de que motor ele é e como abre no Android.

O jogo vai como é. O APK leva o Windows que vem no Winlator (Wine, Box64 e DirectX sobre Vulkan) e abre direto no
jogo; o que sai daqui é o que a casca precisa saber (assets/jogo.json, lido por modelo-windows/).
"""

import hashlib
import mmap
import os
import re
import shutil
import struct
import subprocess
import zipfile

import porte

# Até aqui o jogo vai dentro do APK. Maior que isso, ficaria três vezes no aparelho (o arquivo, o app e o jogo aberto).
DENTRO = int(os.environ.get("MOTOR_DENTRO", 600)) << 20
CASA = 12  # letras de "com.winlator": o nome do pacote fica escrito dentro dos programas, e o novo tem de caber igual
MOTORES = {"unreal": "Unreal", "unity": "Unity", "": "Windows"}
# O que não é o jogo: instaladores de peças do Windows, que o de dentro do APK já traz, e sobras de quem programou.
FORA = re.compile(r"(^|/)(_?common_?redist|__installer|\.git)/|(^|/)engine/extras/redist/|\.(pdb|url)$|(^|/)(ue\w*prereq|vc_?redist|dxwebsetup|dxsetup|dotnetfx|oalinst|unins\d)[^/]*$", re.I)
PULAR = re.compile(r"^(_?common_?redist|redist(ributables?)?|directx|dotnet|vcredist|__installer|engine|\.git|node_modules)$", re.I)
NAO_E_O_JOGO = re.compile(r"unins|setup|install|crash|report|redist|prereq|dotnet|dxweb|update|patch(er)?$|elevate|notification|helper|server$|python|cefprocess|subprocess|7z|unrar", re.I)
MENOS = re.compile(r"launch|config|setting|option|editor|tool|benchmark|debug|modkit|viewer|register", re.I)
SEM_NOME = re.compile(r"^(bootstrappackagedgame|unreal ?(engine|game)?|ue\d?-?\w*|epic games.*|product ?name|untitled|default|app(lication)?|launcher|"
                      r"my ?(game|project|product)|todo.*|new unity project|games?|jogo|start|main|play)?$", re.I)
VIDEO = re.compile(r"^(d3d(8|9|10(_1|core)?|11|12)|dxgi|ddraw|opengl32|vulkan-1|sdl[23]?|glfw3|unityplayer)$")


# O instalador do Visual C++ que vem com o jogo, e o nome das DLLs dele por dentro (msvcp140.dll_amd64, F_CENTRAL_msvcp120_x64).
INSTALADOR = re.compile(r"^(vc_?redist|ue\w*prereq)[^/]*\.exe$", re.I)
VISUAL = re.compile(r"(?:f_central_)?((?:msvc[pr]|vcruntime|concrt|vccorlib|vcomp|vcamp)1\d\d(?:_(?!amd64|x64|x86|arm64)[a-z\d]+)*)(?:\.dll)?(?:_(?:amd64|x64|x86))?$", re.I)


class NaoAbre(Exception):
    """Achei o programa, mas ele não abriria assim."""


def _ler(caminho, func, padrao):
    try:
        with open(caminho, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as b:
            return func(b)
    except (OSError, ValueError, struct.error, IndexError):
        return padrao


def recursos(caminho, tipo):
    """{número: bytes} dos recursos de TIPO (3 ícone, 10 dados, 16 versão) de um programa de Windows."""
    def f(b):
        _, _, pastas, secs, _, _ = porte.ler(b)
        r, alto = {}, 1 << 31

        def pos(rva):
            return next(cru + rva - va for _, vt, va, tam, cru, _ in secs if va <= rva < va + max(vt, tam))

        def itens(o):
            n = sum(struct.unpack_from("<HH", b, o + 12))
            return [struct.unpack_from("<II", b, o + 16 + 8 * i) for i in range(min(n, 4096))]
        if not pastas[2]:
            return r
        raiz = pos(pastas[2])
        for t, d in itens(raiz):
            for i, e in itens(raiz + d - alto) if t == tipo and d >= alto else ():
                while e >= alto:
                    e = itens(raiz + e - alto)[0][1]
                rva, tam = struct.unpack_from("<II", b, raiz + e)
                r[i] = bytes(b[pos(rva):pos(rva) + min(tam, 1 << 22)])
        return r
    return _ler(caminho, f, {})


def ficha(caminho):
    """O que o Windows mostra em Propriedades: {ProductName, FileDescription, ProductVersion}."""
    r = {}
    for b in recursos(caminho, 16).values():
        for nome in ("ProductName", "FileDescription", "ProductVersion"):
            k = nome.encode("utf-16-le") + b"\0\0"
            p = b.find(k)
            if p < 0:
                continue
            p += len(k)
            p += -p % 4
            t = b[p:p + 512].decode("utf-16-le", "replace").split("\0")[0].strip()
            if t:
                r.setdefault(nome, t)
    return r


def abridor(caminho):
    """(o programa de verdade, o que o abridor passa para ele), se este for o abridor pequeno dos jogos em Unreal."""
    if os.path.getsize(caminho) > 8 << 20:
        return None
    d = recursos(caminho, 10)
    if 201 not in d:
        return None
    dentro, args = (d.get(i, b"").decode("utf-16-le", "replace").split("\0")[0].strip() for i in (201, 202))
    return (dentro.replace("\\", "/").lstrip("/"), args) if dentro.lower().endswith(".exe") else None


def _pede(caminho, so_ao_abrir=False):
    """(máquina, é .NET?, é de janela?, as DLLs que um programa pede, sem o ".dll")."""
    def f(b):
        maq, _, pastas, _, pede, depois = porte.ler(b)
        o = struct.unpack_from("<I", b, 60)[0]
        dlls = [d for d, _ in pede] + ([] if so_ao_abrir else depois)
        return maq, pastas[14] != 0, struct.unpack_from("<H", b, o + 24 + 68)[0] == 2, frozenset(re.sub(r"\.dll$", "", d.lower()) for d in dlls)
    return _ler(caminho, f, (0, False, False, frozenset()))


def _filho(pasta, caminho):
    """PASTA/CAMINHO sem diferenciar maiúsculas, como no Windows, ou None."""
    for parte in caminho.split("/"):
        try:
            pasta = os.path.join(pasta, next(n for n in os.listdir(pasta) if n.lower() == parte.lower()))
        except (OSError, StopIteration):
            return None
    return pasta


def _exes(pasta):
    try:
        return sorted(e.path for e in os.scandir(pasta) if e.is_file() and e.name.lower().endswith(".exe") and not NAO_E_O_JOGO.search(e.name))
    except OSError:
        return []


def _pastas(raiz, fundo=3):
    fila = [(raiz, 0)]
    while fila:
        p, n = fila.pop(0)
        yield p
        try:
            fila += [(e.path, n + 1) for e in sorted(os.scandir(p), key=lambda e: e.name.lower()) if n < fundo and e.is_dir(follow_symlinks=False) and not PULAR.match(e.name)]
        except OSError:
            continue


def _letras(t):
    return re.sub(r"[^a-z0-9]", "", t.lower())


def _tronco(caminho):
    return os.path.splitext(os.path.basename(caminho))[0]


def _achado(raiz, exe, motor, args="", abre=None, apelido=""):
    f = ficha(exe)
    nome = f.get("ProductName", "")
    if motor == "unity":
        info = _filho(os.path.dirname(exe), _tronco(exe) + "_Data/app.info")
        linhas = open(info, encoding="utf-8", errors="replace").read(400).split("\n") if info else []
        nome = linhas[1].strip() if len(linhas) > 1 and linhas[1].strip() else nome
    if SEM_NOME.match(nome) or re.search(r"install|setup", nome, re.I):
        nome = _tronco(abre or exe)
        nome = re.sub(r"-?Win(64|32)-Shipping$|[-_ ]?(x64|x86|win64|win32|64|32)$", "", nome, flags=re.I) or nome
        if SEM_NOME.match(nome) and raiz != exe:  # jogo.exe, game.exe: a pasta diz mais
            nome = next((n for n in (os.path.basename(raiz), apelido) if n and not re.match(r"extraido(-\d)?$|bin$", n) and not SEM_NOME.match(n)), nome)
        nome = nome.replace("_", " ").strip()
    v = f.get("ProductVersion", "")
    return {"raiz": raiz, "exe": exe, "motor": motor, "nome": nome or "Jogo", "versao": v if re.fullmatch(r"\d+([.,] ?\d+){1,3}", v) else "", "argumentos": args,
            "jogo": bool(motor) or any(VIDEO.match(d) for d in _pede(exe)[3])}


def achar(pasta, apelido=""):
    """O jogo de Windows de PASTA: {raiz, exe, motor, nome, versao, argumentos, jogo}, ou None. NaoAbre diz o que falta.

    APELIDO é o nome do pacote de onde a pasta saiu, para um jogo que não diz o próprio nome."""
    falta, soltos = None, []
    for p in _pastas(pasta):
        exes = _exes(p)
        for e in exes:
            a = abridor(e)
            if a:
                exe = _filho(p, a[0])
                if exe:
                    return _achado(p, exe, "unreal", a[1], e, apelido)
                falta = falta or (os.path.basename(e), a[0])
        for sub in sorted(os.listdir(p)) if os.path.isdir(p) else ():  # Unreal sem o abridor
            bin_ = _filho(p, sub + "/Binaries/Win64")
            dentro = _exes(bin_) if bin_ and _filho(p, sub + "/Content") else []
            if dentro:
                return _achado(p, max(dentro, key=lambda c: ("shipping" in c.lower(), os.path.getsize(c))), "unreal", apelido=apelido)
        for e in exes:
            if _filho(p, _tronco(e) + "_Data"):
                return _achado(p, e, "unity", apelido=apelido)
        fundo = os.path.relpath(p, pasta).count(os.sep) + (p != pasta)
        soltos += [(n - fundo, -fundo, os.path.getsize(e), p, e) for e in exes if (n := _nota(e, p)) and not abridor(e)]
    if soltos:
        *_, p, e = max(soltos)
        return _achado(_raiz_de(p, pasta), e, "", apelido=apelido)
    if falta:
        raise NaoAbre(f"{falta[0]} é só o abridor: o jogo é {falta[1]}, que não está aqui. Traga a pasta inteira do jogo, num .zip")
    return None


def _raiz_de(p, pasta):
    """Um programa em bin/ usa o que está ao lado de bin/: a raiz do jogo é a pasta de cima."""
    while p != pasta and re.match(r"(bin(aries)?|x64|x86|win(dows)?_?(32|64)?|release|system)$", os.path.basename(p), re.I):
        p = os.path.dirname(p)
    return p


def _nota(exe, pasta):
    """Quanto este programa parece ser o jogo. Zero: não é, ou não abriria."""
    maq, dotnet, janela, dlls = _pede(exe)
    if maq not in (0x8664, 0x14C) or dotnet or not janela and not any(VIDEO.match(d) for d in dlls):
        return 0
    a, b = _letras(_tronco(exe)), _letras(os.path.basename(pasta))
    return 8 + 4 * any(VIDEO.match(d) for d in dlls) + 3 * bool(a and b and (a in b or b in a)) - 4 * bool(MENOS.search(_tronco(exe)))


def do_programa(exe):
    """O mesmo, partindo de um .exe escolhido: com a pasta dele, se o jogo depende dela, ou só ele."""
    pasta = os.path.dirname(os.path.abspath(exe))
    a = abridor(exe)
    if a:
        certo = _filho(pasta, a[0])
        if not certo:
            raise NaoAbre(f"{os.path.basename(exe)} é só o abridor: o jogo é {a[0]}, que não está aqui. Traga a pasta inteira do jogo, num .zip")
        return _achado(pasta, certo, "unreal", a[1], exe)
    maq, dotnet, janela, dlls = _pede(exe)
    if dotnet:
        raise NaoAbre("é um programa .NET, e o Windows que vai dentro do APK não traz o .NET")
    if maq not in (0x8664, 0x14C):
        raise NaoAbre("não é um programa de Windows para PC (x86 ou x64)")
    if not janela and not any(VIDEO.match(d) for d in dlls):
        raise NaoAbre("é um programa de linha de comando: não tem janela para mostrar")
    vizinhos = {n.lower() for n in os.listdir(pasta)}
    unity = _tronco(exe).lower() + "_data" in vizinhos
    return _achado(pasta if unity or any(d + ".dll" in vizinhos for d in dlls) else exe, exe, "unity" if unity else "")


def serve(alvo):
    """Para a lista de resultados, olhando só nomes: None se não há programa de Windows ali, "" se há, ou o que falta para ele abrir."""
    if os.path.isdir(alvo):
        return "" if any(_exes(p) for p in _pastas(alvo)) else None
    if alvo.lower().endswith(".exe"):
        try:
            do_programa(alvo)
            return ""
        except NaoAbre as x:
            return str(x)
    if zipfile.is_zipfile(alvo):
        with zipfile.ZipFile(alvo) as z:
            return "" if any(n.lower().endswith(".exe") and not NAO_E_O_JOGO.search(os.path.basename(n)) for n in z.namelist()) else None
    return "" if re.search(r"\.(7z|rar|iso|tar|t?gz|t?xz|zst)$", alvo, re.I) else None


# ── como ele abre ──


def _dlls_do_jogo(j, so_ao_abrir=False):
    """(tudo o que o programa e as DLLs ao lado dele pedem, as que estão ao lado)."""
    pasta = os.path.dirname(j["exe"])
    ao_lado = {} if j["raiz"] == j["exe"] else {n.lower()[:-4]: os.path.join(pasta, n) for n in os.listdir(pasta) if n.lower().endswith(".dll")}
    r, fila = set(), [j["exe"]]
    while fila:
        novas = _pede(fila.pop(), so_ao_abrir)[3] - r
        r |= novas
        fila += [ao_lado[d] for d in sorted(novas) if d in ao_lado]
    return r, set(ao_lado)


def faltam(j, do_windows):
    """As DLLs que o jogo pede já ao abrir e que não vêm com ele nem com o Windows de dentro. DO_WINDOWS é o common_dlls.json do modelo."""
    pasta = do_windows.get("system32" if _pede(j["exe"])[0] == 0x8664 else "syswow64", ())
    tem = {re.sub(r"\.dll$", "", n.lower()) for n in pasta} | {"d3d8", "d3d9", "d3d10", "d3d10_1", "d3d10core", "d3d11", "d3d12", "d3d12core", "dxgi", "ddraw", "vulkan-1", "opengl32"}
    pede, ao_lado = _dlls_do_jogo(j, so_ao_abrir=True)
    return sorted(d + ".dll" for d in pede - ao_lado - tem if not re.match(r"(api|ext)-ms-", d) and not d.endswith(".drv"))


def _caixas(caminho):
    """Os .cab que um arquivo traz dentro: [(onde começa, tamanho)]."""
    def f(b):
        r, p = [], b.find(b"MSCF\0\0\0\0")
        while p >= 0:
            tam, _, _, _, menor, maior = struct.unpack_from("<4I2B", b, p + 8)
            certo = (maior, menor) == (1, 3) and 36 < tam <= len(b) - p
            if certo:
                r.append((p, tam))
            p = b.find(b"MSCF\0\0\0\0", p + (tam if certo else 4))
        return r
    return _ler(caminho, f, [])


def do_visual(j, solto):
    """{system32/nome.dll: arquivo} do Visual C++ cujo instalador veio com o jogo, aberto em SOLTO. O Windows de dentro do
    APK tem as versões do Wine; as da Microsoft são as que o jogo encontraria num PC."""
    sete = next(filter(None, map(shutil.which, ("7zz", "7z", "7za"))), None)
    if j["raiz"] == j["exe"] or not sete:
        return {}
    maquina = _pede(j["exe"])[0]
    onde = "system32" if maquina == 0x8664 else "syswow64"
    fila = [os.path.join(p, a) for p, _, arqs in os.walk(j["raiz"]) for a in sorted(arqs) if INSTALADOR.match(a)]
    achadas, n = {}, 0
    while fila and n < 64:
        c = fila.pop(0)
        for comeco, tam in _caixas(c):
            n += 1
            d = os.path.join(solto, str(n))
            os.makedirs(d)
            with open(c, "rb") as de, open(d + ".cab", "wb") as para:
                de.seek(comeco)
                para.write(de.read(tam))
            subprocess.run([sete, "e", "-y", "-bd", "-bso0", "-bsp0", "-bse0", "-o" + d, d + ".cab"], stdin=subprocess.DEVNULL, timeout=600)
            for nome in sorted(os.listdir(d)):
                f = os.path.join(d, nome)
                m = VISUAL.fullmatch(nome)
                if m and _pede(f)[0] == maquina:
                    v = [int(x) for x in re.findall(r"\d+", ficha(f).get("ProductVersion", ""))]
                    chave = f"{onde}/{m[1].lower()}.dll"
                    if v >= achadas.get(chave, ([], ""))[0]:
                        achadas[chave] = v, f
                elif not m and _caixas(f):
                    fila.append(f)
    return {k: f for k, (_, f) in sorted(achadas.items())}


def _sombras(raiz):
    """Para que placas o jogo em Unreal foi montado: os nomes que estão no índice dos pacotes."""
    achados = set()
    for pasta, _, arqs in os.walk(raiz):
        for a in arqs:
            if not a.lower().endswith((".utoc", ".pak")) or os.path.basename(pasta).lower() != "paks":
                continue
            with open(os.path.join(pasta, a), "rb") as f:
                tam = f.seek(0, 2)
                f.seek(max(0, tam - (96 << 20)))  # o índice fica no fim
                d = f.read()
            for m in re.finditer(rb"(?:P\0?C\0?D\0?3\0?D\0?_\0?S\0?M\0?[56]|S\0?F\0?_\0?V\0?U\0?L\0?K\0?A\0?N\0?_\0?S\0?M\0?[56])", d):
                achados.add(m[0].replace(b"\0", b"").decode())
    return achados


def modos(j):
    """Os jeitos de abrir, do melhor para o último: se um não servir no aparelho, o app oferece o seguinte."""
    if j["motor"] == "unreal":
        s = _sombras(j["raiz"])
        r = [{"nome": "DirectX 11", "dxwrapper": "dxvk", "argumentos": "-dx11"}] if not s or "PCD3D_SM5" in s else []
        if not s or s & {"PCD3D_SM5", "PCD3D_SM6"}:
            r.append({"nome": "DirectX 12", "dxwrapper": "dxvk", "argumentos": "-dx12"})
        if s & {"SF_VULKAN_SM5", "SF_VULKAN_SM6"}:
            r.append({"nome": "Vulkan", "argumentos": "-vulkan"})
        return r
    vulkan, opengl = {"nome": "DirectX pelo Vulkan", "dxwrapper": "dxvk"}, {"nome": "DirectX pelo OpenGL", "dxwrapper": "wined3d"}
    if j["motor"] == "unity":
        return [vulkan, opengl, {"nome": "OpenGL", "argumentos": "-force-glcore"}]
    dlls = _dlls_do_jogo(j)[0]
    directx = any(re.match(r"d3d\d|dxgi$", d) for d in dlls)
    if "ddraw" in dlls and not directx:
        return [{"nome": "DirectDraw", "dxwrapper": "dxvk", "dxwrapperConfig": "ddrawWrapper=cnc-ddraw"}, opengl]
    if "opengl32" in dlls and not directx:
        return [{"nome": f"OpenGL ({n})", "driver": n.lower()} for n in ("Gladio", "Zink", "VirGL")]
    if "vulkan-1" in dlls and not directx:
        return [{"nome": "Vulkan"}, opengl]
    return [vulkan, opengl]


def arquivos(j):
    """{caminho no jogo: arquivo} do que o jogo precisa."""
    if j["raiz"] == j["exe"]:
        return {os.path.basename(j["exe"]): j["exe"]}
    r = {}
    for pasta, dirs, arqs in os.walk(j["raiz"]):
        dirs.sort()
        for a in sorted(arqs):
            c = os.path.join(pasta, a)
            rel = os.path.relpath(c, j["raiz"]).replace(os.sep, "/")
            if os.path.isfile(c) and not FORA.search(rel):
                r[rel] = c
    return r


def marca_de(lista):
    """(uma marca do conteúdo de LISTA, quantos bytes são)."""
    marca, total = hashlib.sha256(), 0
    for rel, c in sorted(lista.items()):
        tam = os.path.getsize(c)
        total += tam
        with open(c, "rb") as f:
            marca.update(f"{rel}\0{tam}\0".encode() + f.read(1 << 16))
    return marca.hexdigest()[:12], total


def perfil(j, lista, arquivo=""):
    """O assets/jogo.json. ARQUIVO é o nome do pacote de onde o jogo veio, para o app achar no celular."""
    versao, total = marca_de(lista)
    base = os.path.dirname(j["exe"]) if j["raiz"] == j["exe"] else j["raiz"]
    return {"nome": j["nome"], "exe": os.path.relpath(j["exe"], base).replace(os.sep, "/"), "versao": versao, "argumentos": j["argumentos"],
            "arquivo": arquivo, "tela": "1280x720", "toque": "direto", "dentro": total <= DENTRO, "tamanho": total, "modos": modos(j)}


def pacote(nome):
    """Um nome de pacote do tamanho certo, sempre o mesmo para o mesmo jogo."""
    letras = "abcdefghijklmnopqrstuvwxyz0123456789"
    n = int.from_bytes(hashlib.sha256(nome.strip().lower().encode()).digest()[:8], "big")
    fim = ""
    while len(fim) < 4:
        n, r = divmod(n, 36)
        fim += letras[r]
    comeco = re.sub(r"[^a-z]", "", _letras(nome))[:3] or "win"
    return ("jogo." + comeco + fim).ljust(CASA, "x")
