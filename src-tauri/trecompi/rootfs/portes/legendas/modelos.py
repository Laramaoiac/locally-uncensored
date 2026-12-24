"""Os modelos que ouvem e traduzem: baixa do huggingface.co uma vez, confere e guarda.

A revisão, o tamanho e o SHA-256 de cada arquivo estão fixados aqui: o que chega diferente não é usado. Um
download cortado continua de onde parou. Os modelos ficam fora da bancada, e atualizar a bancada não os apaga.
"""

import collections
import fcntl
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import time
import urllib.error
import urllib.request

HUB = os.environ.get("LEGENDAR_HUB", "https://huggingface.co")
SEM_REDE = bool(os.environ.get("MOTOR_SEM_REDE"))  # o --sem-rede do motor
Arquivo = collections.namedtuple("Arquivo", "nome bytes sha repo revisao")
Modelo = collections.namedtuple("Modelo", "nome titulo serve licenca arquivos")


def _arquivos(origem, *lista):
    repo, revisao = origem.split("@")
    return tuple(Arquivo(nome, tamanho, sha, repo, revisao) for nome, tamanho, sha in lista)


CATALOGO = {m.nome: m for m in (
    Modelo("leve", "Whisper small", "ouvir as falas, com menos memória", "MIT", (
        # O config.json do rhasspy não traz de onde tirar o tempo de cada palavra; o do Systran, para o mesmo modelo, traz.
        *_arquivos("rhasspy/faster-whisper-small-int8@a94e151d8147ce851767640f24b3e854cf60def7",
                   ("model.bin", 254058853, "4f1ec7d11451526f2cc3207a5a11c2bdf8a036019402ef2e1d33f58f5f53aa54"),
                   ("vocabulary.txt", 459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913")),
        *_arquivos("Systran/faster-whisper-small@536b0662742c02347bc0e980a01041f333bce120",
                   ("config.json", 2370, "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828")))),
    Modelo("forte", "Whisper large-v3-turbo", "ouvir as falas, com mais acerto", "MIT", _arquivos(
        "Zoont/faster-whisper-large-v3-turbo-int8-ct2@846f74797293e5f605d509a6ab5395a1f2f2874e",
        ("model.bin", 814054531, "7482f978f9493b93b3d0bf68a148a1a62ca02547e8ee981358ff8ef2de8a9418"),
        ("vocabulary.json", 1119981, "697ee5a65726e46b4d294d1a243d98e1878f5d81caba17891b1c5ebab7a912a9"),
        ("config.json", 2487, "27ec8ecb8ba05f3ac81522a7a035bd5ab19a5b567640bf68ccec90ded4fc1726"))),
    Modelo("ingles", "OPUS-MT inglês → português", "traduzir do inglês para o português do Brasil", "CC-BY 4.0, Helsinki-NLP", _arquivos(
        "gabrielsmash/opus-mt-tc-big-en-pt-ct2-int8@a5c120fb8f4be9de1305ada4196e99a914aa6b5e",
        ("model.bin", 235625373, "5c2b607d9f0c00e935a00a497aa4c523225288697fbca57ddb7f9ee96fe80006"),
        ("shared_vocabulary.json", 1008431, "9dcef92228c074bd608459f25472da586e2d15ca1ff1af0956d17573d35b9d1b"),
        ("source.spm", 802741, "7a7fcf812cf03a5785daa35d4932bbbe69e7e605c0fe56fce5a3f731d6c355aa"),
        ("target.spm", 824855, "b3cf20ccd4e48a89882cfdba157c05fa1cd71a6b69517dfc80e3a34d387ea91f"),
        ("config.json", 223, "8f6496adfc930cbfecbe8281112197705c488fab47d34b4829b06d7f478909af"))),
    Modelo("linguas-leve", "M2M100 418M", "traduzir de outras línguas, com menos memória", "MIT", _arquivos(
        "jncraton/m2m100_418M-ct2-int8@7c1b2620a4e58dacecbd8bf89cfd6da7eb9eb7b0",
        ("model.bin", 490667713, "d6703dd9f920ff896e45c3d97b490761bed5944937b90bbe6a7245f5652542d4"),
        ("shared_vocabulary.json", 2796509, "7eb5d0ff184c6095c7c10f9911c0aea492250abd12854f9c3d787c64b1c6397e"),
        ("sentencepiece.bpe.model", 2423393, "d8f7c76ed2a5e0822be39f0a4f95a55eb19c78f4593ce609e2edbc2aea4d380a"),
        ("config.json", 189, "4244772990e30069563e3ddfb4ad6dc95bdfd2ac3de667ea8858c9b0a8433fa8"))),
    Modelo("linguas-forte", "M2M100 1.2B", "traduzir de outras línguas, com mais acerto", "MIT", _arquivos(
        "jncraton/m2m100_1.2B-ct2-int8@e50078df6be13a88592b70ea42f4d74c2082e448",
        ("model.bin", 1249655149, "c97df052a558895317312470e1ff7cb8eae5416f7ae16214a2983c6853dd3ce5"),
        ("shared_vocabulary.json", 2796509, "7eb5d0ff184c6095c7c10f9911c0aea492250abd12854f9c3d787c64b1c6397e"),
        ("sentencepiece.bpe.model", 2423393, "d8f7c76ed2a5e0822be39f0a4f95a55eb19c78f4593ce609e2edbc2aea4d380a"),
        ("config.json", 189, "4244772990e30069563e3ddfb4ad6dc95bdfd2ac3de667ea8858c9b0a8433fa8"))),
)}


class Erro(Exception):
    """Algo que quem usa pode resolver; a mensagem já diz como."""


def pasta():
    p = os.environ.get("LEGENDAR_MODELOS")
    if p:
        return p
    if os.path.isdir("/workspace") and os.access("/workspace", os.W_OK):
        return "/workspace/.modelos"
    return os.path.expanduser("~/.cache/trecompi-modelos")


def mb(n):
    return f"{n / 1e9:.1f} GB".replace(".", ",") if n >= 1e9 else f"{max(1, round(n / 1e6))} MB"


def onde(m):
    return os.path.join(pasta(), m.nome.replace("/", "--"))


def falta(m):
    """Os arquivos de M que ainda não estão aqui. A soma já foi conferida quando cada um chegou."""
    try:
        with open(os.path.join(onde(m), "conferido.json"), encoding="utf-8") as f:
            ok = json.load(f)
    except (OSError, ValueError):
        ok = {}
    r = []
    for a in m.arquivos:
        try:
            tem = os.path.getsize(os.path.join(onde(m), a.nome)) == a.bytes
        except OSError:
            tem = False
        if not tem or ok.get(a.nome) != a.sha:
            r.append(a)
    return r


def peso(m):
    return sum(a.bytes for a in m.arquivos)


# ─── baixar ─────────────────────────────────────────────────────────────────


def soma(arq, tipo="sha256", comeco=b""):
    h = hashlib.new(tipo, comeco)
    with open(arq, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


def confere(arq, a):
    """O SHA-256 dos arquivos grandes; nos pequenos de fora do catálogo o Hugging Face só dá o SHA-1 do git."""
    if len(a.sha) == 40:
        return soma(arq, "sha1", b"blob %d\0" % os.path.getsize(arq)) == a.sha
    return soma(arq) == a.sha


def abrir(url, **cabecalhos):
    if SEM_REDE:
        raise OSError("este trabalho é sem internet")
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "legendar", **cabecalhos}), timeout=60)


def _um(a, destino, andou):
    parte, erro = destino + ".parte", None
    for vez in range(8):
        if vez:
            time.sleep(min(30, 2 ** vez))
        tem = os.path.getsize(parte) if os.path.exists(parte) else 0
        try:
            if tem < a.bytes:
                with abrir(f"{HUB}/{a.repo}/resolve/{a.revisao}/{a.nome}", **({"Range": f"bytes={tem}-"} if tem else {})) as r:
                    continua = tem and r.status == 206
                    tem = tem if continua else 0
                    with open(parte, "ab" if continua else "wb") as f:
                        while tem < a.bytes and (b := r.read(1 << 18)):
                            f.write(b)
                            tem += len(b)
                            andou(tem)
        except urllib.error.HTTPError as x:
            erro = f"o Hugging Face respondeu {x.code} para {a.repo}/{a.nome}"
            if x.code in (401, 403, 404):
                break
            continue
        except (OSError, http.client.HTTPException) as x:  # URLError e queda no meio também
            erro = f"a conexão com o Hugging Face falhou ({getattr(x, 'reason', None) or x or type(x).__name__})"
            if isinstance(getattr(x, "reason", None), socket.gaierror) and vez > 1:
                break  # nem o nome dele se acha: não há internet
            continue
        if tem == a.bytes and confere(parte, a):
            os.replace(parte, destino)
            return
        if tem >= a.bytes:
            os.unlink(parte)
            erro = f"{a.nome} chegou diferente do original"
        else:
            erro = "a conexão com o Hugging Face caiu no meio"
    raise Erro(erro)


def baixar(m, diz=print):
    """Garante M no disco e devolve a pasta. Sem nada para baixar, não usa a internet."""
    destino = onde(m)
    if not falta(m):
        return destino
    if SEM_REDE:
        raise Erro(f"falta o modelo {m.titulo}, e este trabalho é sem internet")
    os.makedirs(destino, exist_ok=True)
    with open(os.path.join(pasta(), ".trava"), "w") as trava:
        fcntl.flock(trava, fcntl.LOCK_EX)  # outro legendar pode estar baixando o mesmo modelo
        lista = falta(m)
        if not lista:
            return destino
        total = sum(a.bytes for a in lista)
        ja = sum(min(a.bytes, os.path.getsize(p)) for a in lista if os.path.exists(p := os.path.join(destino, a.nome + ".parte")))
        livre = shutil.disk_usage(destino).free
        if livre < total - ja + (200 << 20):
            raise Erro(f"o modelo {m.titulo} pede {mb(total - ja + (200 << 20))} livres e só há {mb(livre)}")
        diz(f"baixando {m.titulo} do Hugging Face ({mb(total)}, só na primeira vez)" + (f"; {mb(ja)} já estavam aqui" if ja else ""))
        feito, visto = 0, [time.monotonic(), 0]

        def andou(tem):
            agora, p = time.monotonic(), 100 * (feito + tem) // total
            if agora - visto[0] >= 5 and p > visto[1]:
                visto[:] = [agora, p]
                diz(f"  {mb(feito + tem)} de {mb(total)} ({p}%)")
        ficha = os.path.join(destino, "conferido.json")
        for a in lista:
            try:
                _um(a, os.path.join(destino, a.nome), andou)
            except Erro as x:
                raise Erro(f"{x}. O modelo {m.titulo} é baixado uma vez só; o que já veio fica guardado, é só tentar de novo com internet") from None
            feito += a.bytes
            ok = {}
            if os.path.exists(ficha):
                with open(ficha, encoding="utf-8") as f:
                    ok = json.load(f)
            with open(ficha + ".novo", "w", encoding="utf-8") as f:
                json.dump({**ok, a.nome: a.sha}, f)
            os.replace(ficha + ".novo", ficha)
        diz(f"{m.titulo}: pronto e conferido")
    return destino


# ─── modelos de fora do catálogo ────────────────────────────────────────────


def do_hub(nome):
    """Um modelo de voz de qualquer repositório do Hugging Face (dono/nome ou dono/nome@revisão), no formato do CTranslate2."""
    repo, _, revisao = nome.partition("@")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not re.fullmatch(r"[\w./-]*", revisao) or ".." in nome:
        raise Erro(f'"{nome}" não é um modelo: use leve, forte ou dono/nome do Hugging Face')
    m = Modelo(repo, repo, "ouvir as falas", "a do repositório", ())
    guardado = os.path.join(onde(m), "origem.json")
    try:
        with open(guardado, encoding="utf-8") as f:
            o = json.load(f)
        if not revisao or o["revisao"].startswith(revisao):
            return m._replace(arquivos=tuple(Arquivo(*a) for a in o["arquivos"]))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        with abrir(f"{HUB}/api/models/{repo}/revision/{revisao or 'main'}") as r:
            revisao = json.load(r)["sha"]
        with abrir(f"{HUB}/api/models/{repo}/tree/{revisao}") as r:
            la = {x["path"]: x for x in json.load(r)}
    except urllib.error.HTTPError as x:
        raise Erro(f"o Hugging Face não abre {nome} ({x.code}): confira o nome, e se o modelo é público") from None
    except OSError as x:
        raise Erro(f"sem conexão com o Hugging Face ({getattr(x, 'reason', x)})") from None
    vocab = next((v for v in ("vocabulary.json", "vocabulary.txt") if v in la), None)
    if not vocab or "model.bin" not in la or "config.json" not in la:
        raise Erro(f"{repo} não está no formato do CTranslate2 (precisa de model.bin, config.json e vocabulary): procure por um faster-whisper")
    arquivos = tuple(Arquivo(n, la[n]["size"], (la[n].get("lfs") or la[n])["oid"], repo, revisao) for n in ("model.bin", vocab, "config.json"))
    os.makedirs(onde(m), exist_ok=True)
    with open(guardado, "w", encoding="utf-8") as f:
        json.dump({"revisao": revisao, "arquivos": arquivos}, f)
    return m._replace(arquivos=arquivos)


def achar(nome):
    return CATALOGO[nome] if nome in CATALOGO else do_hub(nome)


def guardados():
    """Os que estão no disco e não são do catálogo."""
    try:
        nomes = sorted(os.listdir(pasta()))
    except OSError:
        return []
    return [do_hub(n.replace("--", "/", 1)) for n in nomes if os.path.isfile(os.path.join(pasta(), n, "origem.json"))]


def listar():
    r = []
    for m in (*CATALOGO.values(), *guardados()):
        f = falta(m)
        parte = any(os.path.exists(os.path.join(onde(m), a.nome + ".parte")) for a in m.arquivos)
        r.append({"nome": m.nome, "titulo": m.titulo, "serve": m.serve, "licenca": m.licenca, "bytes": peso(m),
                  "estado": "baixado" if not f else "pela metade" if parte or len(f) < len(m.arquivos) else "não baixado",
                  "origem": f"{HUB}/{m.arquivos[0].repo}"})
    return r


def apagar(nome):
    """Apaga um modelo, ou "tudo". Devolve quantos bytes voltaram."""
    livres = 0
    for m in (*CATALOGO.values(), *guardados()) if nome == "tudo" else (achar(nome),):
        p = onde(m)
        if os.path.isdir(p):
            livres += sum(os.path.getsize(os.path.join(p, f)) for f in os.listdir(p))
            shutil.rmtree(p)
    return livres
