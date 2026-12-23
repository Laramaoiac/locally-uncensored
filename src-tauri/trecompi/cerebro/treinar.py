#!/usr/bin/env python3
"""Treina o olho e o médico do cérebro da bancada e grava rootfs/cerebro.pesos.

  treinar.py juntar  --trabalho T [--raiz PASTA]... [--fora PASTA]...
  treinar.py olho    --trabalho T
  treinar.py medico  --trabalho T
  treinar.py gravar  --trabalho T

Precisa de numpy, Pillow, ffmpeg e zstd, só aqui: no celular a rede roda em
Python puro. A avaliação separa por origem (o projeto, o programa ou a imagem
de onde veio o pedaço): a nota é sempre em origens que a rede não viu.
"""

import argparse
import collections
import json
import multiprocessing
import os
import pickle
import random
import struct
import sys
import time
import zlib

import numpy as np

AQUI = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(AQUI, "..", "rootfs"))
import cerebro  # noqa: E402
import exemplos  # noqa: E402


def _parte(args):
    lista, raizes, quota, semente, parte, partes = args
    r = exemplos.binarios(lista, raizes, quota, semente, parte, partes)
    # Os sinais já saem daqui: cada processo devolve só números.
    xs = []
    for c, o, b in r:
        x = cerebro.sinais(b)
        xs.append((c, o, len(b), np.fromiter(x.keys(), np.int16, len(x)), np.fromiter(x.values(), np.float32, len(x))))
    return xs


def juntar(a):
    raizes = [os.path.abspath(r) for r in a.raiz]
    t = time.time()
    lista = exemplos.listar(raizes, {os.path.abspath(p) for p in a.fora})
    print(f"{sum(map(len, lista.values()))} arquivos listados em {time.time() - t:.0f} s", flush=True)
    with multiprocessing.Pool(a.processos) as p:
        r = p.map(_parte, [(lista, raizes, a.quota // a.processos, a.semente, i, a.processos) for i in range(a.processos)], chunksize=1)
    tudo = [x for parte in r for x in parte]
    with open(os.path.join(a.trabalho, f"olho-{a.semente}.pkl"), "wb") as f:
        pickle.dump(tudo, f)
    n, g = collections.Counter(x[0] for x in tudo), collections.defaultdict(set)
    for x in tudo:
        g[x[0]].add(x[1])
    print(" ".join(f"{c}:{n[c]}/{len(g[c])}" for c in cerebro.NOMES_CLASSES))
    print(f"{len(tudo)} exemplos em {time.time() - t:.0f} s")


def separar(origens, classes, semente, parte=0.2):
    """Quais exemplos ficam para a prova: origens inteiras, cerca de PARTE de cada classe."""
    r = random.Random(semente)
    prova = np.zeros(len(origens), bool)
    por = collections.defaultdict(lambda: collections.defaultdict(list))
    for i, (o, c) in enumerate(zip(origens, classes)):
        # O projeto é o começo da origem; se a classe vem de poucos projetos, vale o arquivo.
        por[c][o.split("/")[0]].append(i)
    for c, gs in por.items():
        if len(gs) < 8:
            gs2 = collections.defaultdict(list)
            for v in gs.values():
                for i in v:
                    gs2[origens[i]].append(i)
            gs = gs2
        ks = sorted(gs)
        r.shuffle(ks)
        alvo, n = parte * sum(map(len, gs.values())), 0
        for k in ks:
            if n + len(gs[k]) / 2 > alvo:
                continue
            prova[gs[k]] = True
            n += len(gs[k])
    return prova


def densa(exs, n):
    x = np.zeros((len(exs), n), np.float32)
    for i, e in enumerate(exs):
        x[i, e[3]] = e[4]
    return x


def treinar_rede(x, y, k, h=64, epocas=30, taxa=2e-3, l2=1e-4, queda=0.2, pesos_ex=None, semente=1, falar=None, suave=0.03):
    """Adam, dropout na entrada e na camada escondida, rótulo suavizado."""
    r = np.random.default_rng(semente)
    n, d = x.shape
    p = [r.normal(0, 1 / np.sqrt(d), (d, h)).astype(np.float32) * 2, np.zeros(h, np.float32),
         r.normal(0, 1 / np.sqrt(h), (h, k)).astype(np.float32), np.zeros(k, np.float32)]
    m, v, t, lote = [np.zeros_like(a) for a in p], [np.zeros_like(a) for a in p], 0, 256
    pe = np.ones(n, np.float32) if pesos_ex is None else pesos_ex.astype(np.float32)
    total = epocas * (n // lote + 1)
    for ep in range(epocas):
        ordem, perda = r.permutation(n), 0.0
        for i in range(0, n, lote):
            b = ordem[i:i + lote]
            xb = x[b]
            if queda:
                xb = xb * (r.random(xb.shape, np.float32) > queda) / (1 - queda)
            z1 = xb @ p[0] + p[1]
            a1 = np.maximum(z1, 0)
            q1 = (r.random(a1.shape, np.float32) > queda) / (1 - queda) if queda else 1.0
            a1 = a1 * q1
            z2 = a1 @ p[2] + p[3]
            z2 -= z2.max(1, keepdims=True)
            pr = np.exp(z2)
            pr /= pr.sum(1, keepdims=True)
            perda += float(-(np.log(pr[np.arange(len(b)), y[b]] + 1e-9) * pe[b]).sum())
            g2 = pr.copy()
            g2 -= suave / k
            g2[np.arange(len(b)), y[b]] -= 1 - suave
            g2 *= pe[b][:, None] / len(b)
            g1 = (g2 @ p[2].T) * (z1 > 0) * q1
            gs = [xb.T @ g1 + l2 * p[0], g1.sum(0), a1.T @ g2 + l2 * p[2], g2.sum(0)]
            t += 1
            tx = taxa * 0.5 * (1 + np.cos(np.pi * t / total)) + 1e-5
            for j, g in enumerate(gs):
                m[j] = 0.9 * m[j] + 0.1 * g
                v[j] = 0.999 * v[j] + 0.001 * g * g
                p[j] -= tx * (m[j] / (1 - 0.9 ** t)) / (np.sqrt(v[j] / (1 - 0.999 ** t)) + 1e-7)
        if falar and (ep % 6 == 5 or ep == epocas - 1):
            falar(ep + 1, perda / n, p)
    return p


def prever(p, x):
    z = np.maximum(x @ p[0] + p[1], 0) @ p[2] + p[3]
    z = np.exp(z - z.max(1, keepdims=True))
    return z / z.sum(1, keepdims=True)


def em_8bits(p):
    e1, e2 = float(np.abs(p[0]).max() / 127), float(np.abs(p[2]).max() / 127)
    # O corte dos extremos rende: a escala fica menor e os pesos comuns ganham precisão.
    e1, e2 = min(e1, float(np.quantile(np.abs(p[0]), 0.9998) / 127)), min(e2, float(np.quantile(np.abs(p[2]), 0.9998) / 127))
    q1, q2 = np.clip(np.round(p[0] / e1), -127, 127).astype(np.int8), np.clip(np.round(p[2] / e2), -127, 127).astype(np.int8)
    return (q1, p[1], q2, p[3], e1, e2)


def de_8bits(q):
    return [q[0].astype(np.float32) * q[4], q[1], q[2].astype(np.float32) * q[5], q[3]]


def nota(pr, y, nomes, detalhar=True):
    ac = (pr.argmax(1) == y).mean()
    top3 = np.mean([a in b for a, b in zip(y, np.argsort(-pr, 1)[:, :3])])
    linhas = {}
    for i, n in enumerate(nomes):
        s = y == i
        if s.any():
            linhas[n] = float((pr[s].argmax(1) == i).mean())
    media = float(np.mean(list(linhas.values())))
    if detalhar:
        print("  " + "  ".join(f"{n}:{v * 100:.0f}" for n, v in sorted(linhas.items(), key=lambda t: t[1])))
        conf = collections.Counter((nomes[a], nomes[b]) for a, b in zip(y, pr.argmax(1)) if a != b)
        print("  trocas:", ", ".join(f"{a}→{b} {c}" for (a, b), c in conf.most_common(14)))
    return float(ac), media, float(top3), linhas


def olho(a):
    tudo = []
    for s in a.sementes.split(","):
        with open(os.path.join(a.trabalho, f"olho-{s}.pkl"), "rb") as f:
            tudo += pickle.load(f)
    r = random.Random(3)
    denso = [e for e in tudo if e[0] == "denso"]
    if len(denso) > 6000:
        tudo = [e for e in tudo if e[0] != "denso"] + r.sample(denso, 6000)
    nomes = cerebro.NOMES_CLASSES
    y = np.array([nomes.index(e[0]) for e in tudo])
    x = densa(tudo, cerebro.N_OLHO)
    prova = separar([e[1] for e in tudo], [e[0] for e in tudo], 7)
    print(f"{len(tudo)} exemplos, {prova.sum()} para a prova", flush=True)
    cont = np.bincount(y[~prova], minlength=len(nomes))
    pe = (np.median(cont) / np.maximum(cont, 1))[y[~prova]].clip(0.4, 3)
    t = time.time()
    p = treinar_rede(x[~prova], y[~prova], len(nomes), a.neuronios, a.epocas, pesos_ex=pe,
                     falar=lambda e, l, q: print(f"  época {e}: perda {l:.3f}, prova {(prever(q, x[prova]).argmax(1) == y[prova]).mean() * 100:.1f}%", flush=True))
    q = em_8bits(p)
    ac, media, top3, linhas = nota(prever(de_8bits(q), x[prova]), y[prova], nomes)
    pr = prever(de_8bits(q), x[prova])
    seguro = pr.max(1) >= 0.6
    print(f"prova: {ac * 100:.1f}% (média por classe {media * 100:.1f}%, entre as 3 primeiras {top3 * 100:.1f}%); "
          f"quando a certeza passa de 60% ({seguro.mean() * 100:.0f}% dos casos): {(pr[seguro].argmax(1) == y[prova][seguro]).mean() * 100:.1f}%; "
          f"{time.time() - t:.0f} s")
    if a.final:
        # A nota acima vale para esta receita; a rede que vai no aplicativo aprende também com a prova.
        cont = np.bincount(y, minlength=len(nomes))
        p = treinar_rede(x, y, len(nomes), a.neuronios, a.epocas, pesos_ex=(np.median(cont) / np.maximum(cont, 1))[y].clip(0.4, 3), semente=2)
        q = em_8bits(p)
    with open(os.path.join(a.trabalho, "olho.pesos.pkl"), "wb") as f:
        pickle.dump({"q": q, "saidas": nomes, "n": cerebro.N_OLHO, "nota": {"acerto": round(ac, 4), "media": round(media, 4), "tres": round(top3, 4),
                     "exemplos": len(tudo), "prova": int(prova.sum()), "classes": {k: round(v, 3) for k, v in linhas.items()}}}, f)


def gravar(a):
    cab, corpo = {"versao": 1, "redes": {}}, b""
    for nome in ("olho", "medico"):
        arq = os.path.join(a.trabalho, f"{nome}.pesos.pkl")
        if not os.path.isfile(arq):
            continue
        with open(arq, "rb") as f:
            d = pickle.load(f)
        q1, b1, q2, b2, e1, e2 = d["q"]
        cab["redes"][nome] = {"n": d["n"], "h": q1.shape[1], "saidas": d["saidas"], "e1": e1, "e2": e2, "nota": d["nota"]}
        corpo += q1.tobytes() + q2.tobytes() + b1.astype("<f4").tobytes() + b2.astype("<f4").tobytes()
    j = json.dumps(cab, ensure_ascii=False, separators=(",", ":")).encode()
    dest = a.dest or os.path.join(AQUI, "..", "rootfs", "cerebro.pesos")
    with open(dest, "wb") as f:
        f.write(cerebro.MAGIA + zlib.compress(struct.pack("<I", len(j)) + j + corpo, 9))
    print(f"{dest}: {os.path.getsize(dest)} bytes, redes: {', '.join(cab['redes'])}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("acao", choices=("juntar", "olho", "medico", "gravar"))
    p.add_argument("--trabalho", required=True)
    p.add_argument("--raiz", action="append", default=[])
    p.add_argument("--fora", action="append", default=[])
    p.add_argument("--quota", type=int, default=1200, help="exemplos por classe")
    p.add_argument("--semente", type=int, default=1)
    p.add_argument("--sementes", default="1")
    p.add_argument("--processos", type=int, default=os.cpu_count() or 2)
    p.add_argument("--neuronios", type=int, default=64)
    p.add_argument("--epocas", type=int, default=30)
    p.add_argument("--final", action="store_true", help="treina de novo com tudo depois da avaliação")
    p.add_argument("--dest")
    a = p.parse_args()
    os.makedirs(a.trabalho, exist_ok=True)
    if a.acao == "medico":
        import medico
        return medico.treinar(a)
    return {"juntar": juntar, "olho": olho, "gravar": gravar}[a.acao](a)


if __name__ == "__main__":
    main()
