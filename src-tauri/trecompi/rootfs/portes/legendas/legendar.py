#!/usr/bin/env python3
"""legendar: ouve as falas de um som, de um vídeo ou de uma pasta inteira e escreve as legendas em português do Brasil.

    legendar ARQUIVO|PASTA… [--saida PASTA] [--para pt-BR|nenhum|LÍNGUA] [--idioma LÍNGUA]
                            [--modelo auto|leve|forte|dono/nome] [--fios N]
    legendar modelos [--json]      os modelos: o que já está aqui e o que falta baixar
    legendar baixar [NOME…]        baixa antes, para depois usar sem internet
    legendar apagar NOME|tudo

De cada arquivo sai uma legenda .srt em português e uma na língua falada; de um vídeo pedido pelo nome, também uma
cópia dele com as duas dentro. De uma pasta sai ainda a tabela legendas.csv, com cada frase, o tempo e a tradução.

Os modelos vêm do huggingface.co na primeira vez. Depois disso nada sai do aparelho e nada precisa de internet.
"""

import argparse
import collections
import concurrent.futures
import csv
import gc
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

AQUI = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, AQUI)

import falas  # noqa: E402
import modelos  # noqa: E402

VERSAO = 1  # muda quando as mesmas entradas passam a dar outro texto: o que foi guardado antes deixa de valer
VIDEOS = {"." + e for e in "mp4 m4v mov mkv webm avi wmv asf flv f4v mpg mpeg vob ts mts m2ts ogv 3gp 3g2 bik bk2 smk usm divx rm rmvb".split()}
SONS = {"." + e for e in "wav mp3 ogg oga opus flac m4a m4b aac wma aif aiff ac3 eac3 dts mka amr caf au snd wv ape tta mp2 spx".split()}
LINGUAS = {"en": "inglês", "ja": "japonês", "es": "espanhol", "de": "alemão", "fr": "francês", "it": "italiano", "ru": "russo", "zh": "chinês", "ko": "coreano",
           "pt": "português", "pl": "polonês", "nl": "holandês", "tr": "turco", "ar": "árabe", "uk": "ucraniano", "sv": "sueco", "cs": "tcheco", "hi": "hindi"}
NADA = 3  # não havia fala
LOTE = 48  # arquivos por vez
# Quanto de memória cada modelo de voz pede: o primeiro ouvinte e cada um dos outros, em MB.
MEMORIA = {"leve": (700, 320), "forte": (1500, 330)}


def diz(texto=""):
    print(texto, flush=True)


def lingua(c):
    return LINGUAS.get(c, c)


def quantos(n, um, varios):
    return f"{n} {um if n == 1 else varios}"


def minutos(s):
    return f"{s:.0f} s" if s < 90 else f"{s / 60:.0f} min" if s < 5400 else f"{s / 3600:.1f} h".replace(".", ",")


def livre_mb():
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            return next(int(x.split()[1]) for x in f if x.startswith("MemAvailable")) >> 10
    except (OSError, StopIteration, ValueError):
        return 2048


# ─── o que legendar ─────────────────────────────────────────────────────────


def e_midia(arq):
    """Pelo nome. Num projeto de página, .ts é código: o de vídeo começa com a marca G de cada pacote."""
    ext = os.path.splitext(arq)[1].lower()
    if ext in (".ts", ".mts"):
        try:
            with open(arq, "rb") as f:
                return b"G" in f.read(5)[::4]
        except OSError:
            return False
    return ext in SONS | VIDEOS and ".legendado." not in arq


def coletar(caminhos):
    """([(arquivo, nome com que sai)], a pasta de onde os nomes contam): os arquivos pedidos, e os sons e vídeos das pastas."""
    caminhos, r = [os.path.abspath(c) for c in caminhos], {}
    for c in caminhos:
        if os.path.isfile(c):
            r[c] = None
        elif os.path.isdir(c):
            for d, subs, nomes in os.walk(c):
                subs.sort()
                r.update(dict.fromkeys(p for n in sorted(nomes) if e_midia(p := os.path.join(d, n))))
        else:
            raise modelos.Erro(f"não achei {c}")
    base = os.path.commonpath([c if os.path.isdir(c) else os.path.dirname(c) for c in caminhos])
    return [(a, os.path.relpath(a, base)) for a in r], base


def da_lista(arq):
    """Quem chama já escolheu os arquivos e os nomes: um JSON com [[caminho, nome], …]."""
    try:
        with open(arq, encoding="utf-8") as f:
            r = [(os.path.abspath(a), os.path.normpath(n)) for a, n in json.load(f)]
    except (OSError, ValueError, TypeError) as x:
        raise modelos.Erro(f"não li a lista {arq} ({x})") from None
    fora = next((n for _, n in r if os.path.isabs(n) or n.split(os.sep)[0] == ".."), None)
    if fora:
        raise modelos.Erro(f"o nome {fora} sairia da pasta das legendas")
    return r


# ─── ouvir ──────────────────────────────────────────────────────────────────


def guardado(arq, modelo, idioma):
    """Onde fica o que já se ouviu deste arquivo: parar no meio de uma pasta grande não perde o que foi feito."""
    h = hashlib.sha256(f"{VERSAO} {modelo.nome} {modelo.arquivos[0].sha} {idioma}\n".encode())
    with open(arq, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    base = os.environ.get("LEGENDAR_OUVIDO") or os.path.expanduser("~/.cache/trecompi-legendas")
    return os.path.join(base, h.hexdigest()[:40] + ".json")


def limpar_guardados(dias=60):
    base = os.path.dirname(guardado(os.path.realpath(__file__), modelos.CATALOGO["leve"], None))
    for n in os.listdir(base) if os.path.isdir(base) else ():
        p = os.path.join(base, n)
        if time.time() - os.path.getmtime(p) > dias * 86400:
            os.unlink(p)


def ouvir(lista, modelo, idioma, fios):
    """{arquivo: (duração, [(língua, [palavras])])}. O mesmo som com outro nome é ouvido uma vez só."""
    import ouvido as o
    onde = {arq: guardado(arq, modelo, idioma) for arq, _ in lista}
    r, fila = {}, {}
    for arq, p in onde.items():
        if p in r or p in fila:
            continue
        try:
            with open(p, encoding="utf-8") as f:
                g = json.load(f)
            r[p] = (g["dura"], [(li, [o.Palavra(*x) for x in ps]) for li, ps in g["falas"]])
            os.utime(p)
        except (OSError, ValueError, KeyError, TypeError):
            fila[p] = arq
    if fila:
        if r:
            diz(f"{len(r)} de {len(r) + len(fila)} arquivos já tinham sido ouvidos: continuo dos outros")
        r.update(ouvir_fila(fila, modelo, idioma, fios))
    else:
        diz("as falas já tinham sido ouvidas")
    return {arq: r[p] for arq, p in onde.items()}


def ouvir_fila(fila, modelo, idioma, fios):
    """O mesmo, de FILA: {onde guardar: arquivo}. Um lote por vez, porque a pasta pode ser maior que a memória; cada um é guardado quando acaba."""
    import ouvido as o
    voz = o.Voz(os.environ.get("LEGENDAR_VOZ") or os.path.join(AQUI, "voz.safetensors"))
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    r, itens = {}, list(fila.items())
    pesos = {arq: os.path.getsize(arq) + 1 for arq in fila.values()}
    total, visto = sum(pesos.values()), 0
    quem, tarefas, votos = None, 1, collections.Counter()
    dito, trabalho, t0 = 0.0, 0.0, time.monotonic()
    avisou = t0

    def achar(arq):
        som = o.som_de(arq, ffmpeg)
        return som, o.trechos(voz.chances(som), arq) if len(som) else []

    def andou(feito, arquivos):
        nonlocal avisou
        agora = time.monotonic()
        if agora - avisou > 8 and feito < total:
            avisou = agora
            falta = (agora - t0) * (total - feito) / feito if agora - t0 > 30 and feito * 20 > total else 0  # cedo demais, a conta engana
            diz("  " + (f"{arquivos} de {len(itens)} arquivos" if len(itens) > LOTE else f"{100 * feito // total:.0f}%") + (f"; faltam uns {minutos(falta)}" if falta else ""))
    for i in range(0, len(itens), LOTE):
        lote = [arq for _, arq in itens[i:i + LOTE]]
        with concurrent.futures.ThreadPoolExecutor(max(1, min(4, fios))) as p:
            achados = dict(zip(lote, p.map(achar, lote)))
        ts = [t for arq in lote for t in achados[arq][1]]
        som = {arq: x for arq, (x, tem) in achados.items() if tem}
        falou, peso = {arq: [] for arq in lote}, sum(pesos[arq] for arq in lote)
        if ts:
            t1 = time.monotonic()
            if quem is None:
                pasta = modelos.baixar(modelo, diz)
                base, cada = MEMORIA.get(modelo.nome, MEMORIA["forte"])
                tarefas = max(1, min(4, fios // 2, 1 + (livre_mb() - base - 400) // cada)) if fios > 1 else 1
                quem = o.Ouvido(pasta, tarefas, max(1, fios // tarefas))
                diz(f"ouvindo com o {modelo.titulo}")
                agora = time.monotonic()
                t0, t1 = t0 + agora - t1, agora  # baixar e abrir o modelo não conta para a previsão
            js = o.janelas(ts)

            def uma(j, reserva=None):
                achou = quem.janela(j, som, idioma)
                return j, quem.janela(j, som, reserva, 0) if achou is None and reserva else achou

            reserva = {}

            def anotar(j, achou):
                """Guarda o que se ouviu na janela J. Devolve [(trecho, sozinho?)] do que ouvir de novo: tudo, se não houve certeza da língua; senão, as
                falas que saíram quase sem palavras e as vizinhas, que podem ter ficado com as palavras delas."""
                if achou is None:
                    return [(t, False) for t, _ in j]
                ditas = {id(t): (li, ps) for t, li, ps in achou}
                puladas = {k for k, (t, _) in enumerate(j) if len(j) > 1 and o.pulou(t, *ditas.get(id(t), (None, ())))}
                volta, um_so = [], len({t.arq for t, _ in j}) == 1
                for k, (t, _) in enumerate(j):
                    dita = ditas.get(id(t))
                    if puladas & {k - 1, k, k + 1}:
                        volta.append((t, um_so))
                        if dita and k not in puladas:
                            reserva[id(t)] = dita
                    elif dita := dita or reserva.get(id(t)):
                        falou[t.arq].append((t.de, *dita))
                        votos[dita[0]] += t.ate - t.de
                return volta
            with concurrent.futures.ThreadPoolExecutor(tarefas) as p:
                resto = []
                for n, f in enumerate(concurrent.futures.as_completed([p.submit(uma, j) for j in js]), 1):
                    resto += anotar(*f.result())
                    andou(visto + peso * n / len(js), i + len(lote) * n // len(js))
                # Numa janela com várias falas o modelo às vezes pula uma, ainda mais se for em outra língua. O que ficou por ouvir vai arquivo por
                # arquivo e, depois, trecho por trecho; quando nem assim há certeza da língua, vale a que mais aparece.
                for por_arquivo in (True, False):
                    grupos = collections.defaultdict(list)
                    for t, sozinho in sorted(resto, key=lambda x: (x[0].arq, x[0].de)):
                        grupos[t.arq if por_arquivo and not sozinho else id(t)].append(t)
                    geral = votos.most_common(1)[0][0] if votos else "en"
                    resto = [t for x in p.map(lambda j, li=geral: uma(j, li), [k for g in grupos.values() for k in o.janelas(g)]) for t in anotar(*x)]
            dito += sum(t.ate - t.de for t in ts)
            trabalho += time.monotonic() - t1
        for onde, arq in itens[i:i + LOTE]:
            r[onde] = (len(achados[arq][0]) / o.HZ, [(li, ps) for _, li, ps in sorted(falou[arq], key=lambda x: x[0])])
            os.makedirs(os.path.dirname(onde), exist_ok=True)
            with open(onde + ".novo", "w", encoding="utf-8") as f:
                json.dump({"dura": r[onde][0], "falas": r[onde][1]}, f, ensure_ascii=False)
            os.replace(onde + ".novo", onde)
        visto += peso
        andou(visto, i + len(lote))
    if dito:
        diz(f"ouvidos {minutos(dito)} de fala em {minutos(trabalho)}")
    return r


# ─── traduzir e escrever ────────────────────────────────────────────────────


Frase = collections.namedtuple("Frase", "lingua palavras original")


def separar(ouvidas):
    """{arquivo: [Frase]}: trechos seguidos na mesma língua contam como uma fala só."""
    r = {}
    for arq, (_, fs) in ouvidas.items():
        grupos = []
        for li, ps in fs:
            if grupos and grupos[-1][0] == li:
                grupos[-1][1].extend(ps)
            else:
                grupos.append((li, list(ps)))
        r[arq] = [Frase(li, f, falas.junta(f)) for li, ps in grupos for f in falas.frases(ps, li)]
    return r


def traduzir(por_arquivo, para, forte, fios):
    """{(língua, frase): tradução}, e por que não saiu a das línguas que faltaram: {língua: motivo}."""
    import tradutor
    alvo = para.split("-")[0].lower()
    juntas, r, nao = collections.defaultdict(list), {}, {}
    for fs in por_arquivo.values():
        for f in fs:
            if f.lingua != alvo:
                juntas[f.lingua].append(f.original)
    for li, frases in sorted(juntas.items(), key=lambda x: -len(x[1])):
        m = modelos.CATALOGO["ingles" if (li, para) == ("en", "pt-BR") else "linguas-forte" if forte else "linguas-leve"]
        try:
            pasta = modelos.baixar(m, diz)
        except modelos.Erro as x:  # o que foi ouvido não se perde
            nao[li] = str(x)
            continue
        if m.nome != "ingles" and not (tradutor.conhece(pasta, li) and tradutor.conhece(pasta, alvo)):
            nao[li] = "o tradutor não conhece a língua"
            continue
        diz(f"traduzindo {quantos(len(frases), 'frase', 'frases')} do {lingua(li)} para o {'português do Brasil' if para == 'pt-BR' else lingua(alvo)}")
        t = tradutor.Tradutor(pasta, li, alvo, 1, fios)
        visto = [time.monotonic()]

        def andou(n, total=len(set(frases)), visto=visto):
            if time.monotonic() - visto[0] > 8 and n < total:
                visto[0] = time.monotonic()
                diz(f"  {n} de {total} frases")
        r.update(zip([(li, f) for f in frases], t.traduzir(frases, andou)))
        del t
        gc.collect()
    return r, nao


def nomes_de_saida(lista):
    """{arquivo: nome sem extensão}. Dois arquivos que só mudam na extensão ficam com ela no nome."""
    vezes = collections.Counter(os.path.splitext(n)[0].lower() for _, n in lista)
    return {a: os.path.splitext(n)[0] if vezes[os.path.splitext(n)[0].lower()] == 1 else n for a, n in lista}


TRES = {"pt": "por", "en": "eng", "ja": "jpn", "es": "spa", "de": "ger", "fr": "fre", "it": "ita", "ru": "rus", "zh": "chi", "ko": "kor"}


def por_no_video(video, legendas, saida):
    """Uma cópia do vídeo com as legendas dentro, sem mexer na imagem nem no som. LEGENDAS: [(srt, código, título)], a principal primeiro."""
    mp4 = os.path.splitext(video)[1].lower() in (".mp4", ".m4v", ".mov")
    marcas = []
    for i, (_, cod, titulo) in enumerate(legendas):
        marcas += [f"-metadata:s:s:{i}", f"language={TRES.get(cod.split('-')[0], 'und')}", f"-metadata:s:s:{i}", f"title={titulo}", f"-disposition:s:{i}", "0" if i else "default"]
    entradas = [x for s, _, _ in legendas for x in ("-i", s)]
    mapas = ["-map", "0:v:0", "-map", "0:a?", *[x for i in range(len(legendas)) for x in ("-map", str(i + 1))]]
    copia = ["-c", "copy", "-c:s"]
    refaz = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-c:s"]
    # O que não cabe num MKV do jeito que está (vídeos de jogos, por exemplo) é convertido.
    for ext, como in ((".mp4", [*copia, "mov_text"]), (".mkv", [*copia, "srt"]), (".mp4", [*refaz, "mov_text", "-movflags", "+faststart"]))[0 if mp4 else 1:]:
        destino = saida + ".legendado" + ext
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", video, *entradas, *mapas, *como, *marcas, destino],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=False)
        if r.returncode == 0 and os.path.getsize(destino):
            return destino
        if os.path.exists(destino):
            os.unlink(destino)
    diz(f"  não consegui pôr a legenda dentro de {os.path.basename(video)}: use o .srt ({r.stderr.decode('utf-8', 'replace').strip()[-160:]})")
    return None


def tem_video(arq):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries", "stream=codec_name", "-of", "csv=p=0", arq],
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)
    return bool(r.stdout.strip())


def escrever(lista, ouvidas, por_arquivo, feitas, para, saida, com_video):
    """Grava tudo e devolve os arquivos, o principal primeiro. COM_VIDEO: também uma cópia de cada vídeo com as legendas dentro."""
    nomes, prontos, tabela, porte = nomes_de_saida(lista), [], [], []
    alvo = para.split("-")[0].lower() if para != "nenhum" else None
    for arq, nome in lista:
        fs = por_arquivo[arq]
        if not fs:
            continue
        dura = ouvidas[arq][0]
        base = os.path.join(saida, nomes[arq])
        os.makedirs(os.path.dirname(base), exist_ok=True)
        falada = collections.Counter(f.lingua for f in fs).most_common(1)[0][0]
        trad = {id(f): f.original if f.lingua == alvo else feitas.get((f.lingua, f.original)) for f in fs}
        dentro = []
        if alvo and any(trad.values()):
            ls = falas.arrumar([x for f in fs for x in falas.legendas(f.palavras, trad[id(f)] or f.original, alvo)], dura)
            dentro.append((f"{base}.{para}.srt", para, "Português (Brasil)" if para == "pt-BR" else lingua(alvo), ls))
            porte.append((nome, ls))
        if falada != alvo or not dentro:
            ls = falas.arrumar([x for f in fs for x in falas.legendas(f.palavras, f.original, f.lingua)], dura)
            dentro.append((f"{base}.{falada}.srt", falada, lingua(falada).capitalize() + " (como foi falado)", ls))
            if len(dentro) == 1:
                porte.append((nome, ls))
        for destino, _, _, ls in dentro:
            with open(destino, "w", encoding="utf-8") as f:
                f.write(falas.srt(ls))
            prontos.append(destino)
        tabela += [(nome, f"{f.palavras[0].de:.2f}", f"{f.palavras[-1].ate:.2f}", f.lingua, f.original, trad[id(f)] or "") for f in fs]
        if com_video and os.path.splitext(arq)[1].lower() not in SONS and tem_video(arq):
            v = por_no_video(arq, [x[:3] for x in dentro], base)
            prontos[:0] = [v] if v else []
    if len(lista) > 1:
        with open(os.path.join(saida, "legendas.csv"), "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows([("arquivo", "começo", "fim", "língua", "original", "tradução"), *tabela])
        # Para quem vai pôr as legendas num jogo: um arquivo só, fácil de ler em qualquer linguagem.
        with open(os.path.join(saida, "legendas.txt"), "w", encoding="utf-8") as f:
            f.write("# @arquivo e, embaixo, uma legenda por linha: começo e fim em segundos, e o texto\n")
            for nome, ls in porte:
                f.write(f"@{nome}\n" + "".join(f"{de:.2f} {ate:.2f} {t}\n" for de, ate, t in ls))
        prontos += [os.path.join(saida, n) for n in ("legendas.csv", "legendas.txt")]
    return prontos


# ─── comandos ───────────────────────────────────────────────────────────────


def escolher(pedido):
    """O modelo de voz: o pedido; senão o que já está aqui; senão o que cabe na memória livre."""
    if pedido not in (None, "auto"):
        return modelos.achar(pedido)
    forte, leve = modelos.CATALOGO["forte"], modelos.CATALOGO["leve"]
    cabe = livre_mb() > MEMORIA["forte"][0] + 900
    if cabe and (not modelos.falta(forte) or modelos.falta(leve)):
        return forte
    return leve


def cmd_legendar(a):
    if not a.arquivos and not a.lista:
        raise modelos.Erro("diga o que legendar: legendar ARQUIVO ou PASTA (legendar --help mostra o resto)")
    lista, base = coletar(a.arquivos) if a.arquivos else (da_lista(a.lista), None)
    if not lista:
        raise modelos.Erro("não há som nem vídeo aí dentro")
    pastas = [c for c in a.arquivos if os.path.isdir(c)]
    saida = a.saida or (os.path.join(os.getcwd(), "legendas") if not base else base if not pastas else base + "-legendas" if len(a.arquivos) == 1 else os.path.join(base, "legendas"))
    para = "nenhum" if a.para.lower() in ("nenhum", "nada", "-") else "pt-BR" if a.para.lower().replace("_", "-") in ("pt", "pt-br") else a.para.lower()
    modelo = escolher(a.modelo)
    limpar_guardados()
    ouvidas = ouvir(lista, modelo, a.idioma, a.fios)
    gc.collect()
    por_arquivo = separar(ouvidas)
    n = sum(map(len, por_arquivo.values()))
    if not n:
        diz(f"nenhuma fala em {quantos(len(lista), 'arquivo', 'arquivos')}")
        return NADA
    feitas, nao = traduzir(por_arquivo, para, modelo.nome != "leve", a.fios) if para != "nenhum" else ({}, {})
    saida = os.path.abspath(saida)
    os.makedirs(saida, exist_ok=True)
    prontos = escrever(lista, ouvidas, por_arquivo, feitas, para, saida, bool(a.arquivos) and not pastas)
    for li, porque in nao.items():
        diz(f"aviso: o que é falado em {lingua(li)} ficou sem tradução: {porque}")
    com = sum(1 for fs in por_arquivo.values() if fs)
    vistas = collections.Counter(f.lingua for fs in por_arquivo.values() for f in fs)
    diz(f"{quantos(n, 'frase', 'frases')} em {quantos(com, 'arquivo', 'arquivos')}" + (f" de {len(lista)}" if com < len(lista) else "")
        + ", em " + ", ".join(lingua(li) for li, _ in vistas.most_common(4)))
    for p in prontos[:12]:
        diz(p)
    if len(prontos) > 12:
        diz(f"… e mais {len(prontos) - 12} em {saida}")
    return 0


def cmd_modelos(a):
    ms = modelos.listar()
    if a.json:
        diz(json.dumps(ms, ensure_ascii=False))
        return 0
    for m in ms:
        diz(f"{m['nome']:<14} {m['estado']:<12} {modelos.mb(m['bytes']):>7}  {m['titulo']}: {m['serve']} ({m['licenca']})")
    aqui = sum(m["bytes"] for m in ms if m["estado"] == "baixado")
    diz(f"\nem {modelos.pasta()}: {modelos.mb(aqui) if aqui else 'nada ainda'}")
    return 0


def cmd_baixar(a):
    for n in a.nomes or [escolher(None).nome, "ingles"]:
        m = modelos.achar(n)
        if modelos.falta(m):
            modelos.baixar(m, diz)
        else:
            diz(f"{m.titulo}: já está aqui")
    return 0


def cmd_apagar(a):
    n = modelos.apagar(a.nome)
    diz(f"apagado: {modelos.mb(n)} livres" if n else "não havia o que apagar")
    return 0


def main(argv):
    comandos = {"modelos": cmd_modelos, "baixar": cmd_baixar, "apagar": cmd_apagar}
    qual = argv[0] if argv and argv[0] in comandos else None  # um arquivo com este nome: ./modelos
    p = argparse.ArgumentParser(prog="legendar", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, usage=argparse.SUPPRESS)
    if qual == "modelos":
        p.add_argument("--json", action="store_true")
    elif qual == "baixar":
        p.add_argument("nomes", nargs="*")
    elif qual == "apagar":
        p.add_argument("nome")
    else:
        p.add_argument("arquivos", nargs="*")
        p.add_argument("--lista")
        p.add_argument("--saida")
        p.add_argument("--para", default="pt-BR")
        p.add_argument("--idioma")
        p.add_argument("--modelo")
        p.add_argument("--fios", type=int, default=len(os.sched_getaffinity(0)))
    a = p.parse_args(argv[1:] if qual else argv)
    try:
        return comandos.get(qual, cmd_legendar)(a)
    except modelos.Erro as x:
        diz(f"erro: {x}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
