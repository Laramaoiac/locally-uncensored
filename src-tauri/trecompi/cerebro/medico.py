"""O treino do médico: que causa tem o erro que está no log.

Os exemplos vêm de mensagens.tsv, etiquetados à mão. Uma parte das mensagens foi
copiada do código das ferramentas; o resto foi escrito no estilo delas. Cada uma
vira muitos logs: outros caminhos e números, linhas a menos, e em volta o que a
ferramenta diz quando está tudo bem.

A prova é por mensagem: as da prova não aparecem no treino em nenhuma variação.
"""

import collections
import os
import pickle
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import cerebro

AQUI = os.path.dirname(os.path.realpath(__file__))
# O que as ferramentas dizem sem ter dado nada errado: não pode puxar o diagnóstico.
NORMAIS = {
    "apktool": ["I: Using Apktool 2.12.1 with jogo.apk on 4 threads", "I: Loading resource table...", "I: Decoding file-resources...",
                "I: Loading resource table from file: /root/.local/share/apktool/framework/1.apk", "I: Regular manifest package...",
                "I: Baksmaling classes.dex...", "I: Baksmaling assets/audience_network.dex...", "I: Decoding values */* XMLs...",
                "I: Copying assets and libs...", "I: Copying unknown files...", "I: Copying original files...", "I: Smaling smali folder into classes.dex...",
                "I: Smaling smali_classes2 folder into classes2.dex...", "I: Building resources with aapt2...", "I: Building apk file...",
                "I: Checking whether sources has changed...", "S: WARNING: Could not write to (/root/.local/share/apktool/framework), using /tmp instead..."],
    "jadx": ["INFO  - loading ...", "INFO  - processing ...", "INFO  - progress: 1201 of 4120 (29%)", "WARN  - Code restructure failed in method: a.b.c()",
             "WARN  - Can't rename class a.b to c, name already used"],
    "gradle": ["> Task :app:preBuild UP-TO-DATE", "> Task :app:compileDebugJavaWithJavac", "Starting a Gradle Daemon (subsequent builds will be faster)",
               "* Try:", "> Run with --stacktrace option to get the stack trace.", "BUILD FAILED in 12s", "FAILURE: Build failed with an exception.",
               "* What went wrong:", "2 actionable tasks: 2 executed"],
    "npm": ["added 312 packages in 14s", "npm warn deprecated inflight@1.0.6: This module is not supported", "> build", "> vite build",
            "vite v5.4.2 building for production...", "npm error A complete log of this run can be found in: /root/.npm/_logs/2026-12-01T10_10_10.log"],
    "il2cppdumper": ["Initializing metadata...", "Metadata Version: 29", "Initializing il2cpp file...", "Il2Cpp Version: 29", "Applying relocations...",
                     "Searching...", "CodeRegistration : 1a2b3c0", "MetadataRegistration : 1a2b400", "Press any key to exit..."],
    "ghidra": ["INFO  HEADLESS: execution starts (HeadlessAnalyzer)", "INFO  Using Loader: Executable and Linking Format (ELF) (AutoImporter)",
               "INFO  REPORT: Analysis succeeded for file: file:///lib.so (HeadlessAnalyzer)", "WARN  Failed to find a compiler specification for thunk"],
    "extrair": ["Archive:  jogo.zip", "  inflating: data/a.bin", "Extracting  data/nivel1.dat", "7-Zip 24.09 (arm64) : Copyright (c) 1999-2024 Igor Pavlov",
                "Path = jogo.7z", "Type = 7z", "x data/som.ogg"],
    "assinar": ["source:", "\t/workspace/saida", "zipalign location: BUILT_IN", "keystore:", "\t[0] 161a0018 /tmp/temp_debug.keystore (DEBUG_EMBEDDED)",
                "01. jogo.apk", "\tSIGN", "\tfile: /workspace/saida/jogo.apk (52.1 MiB)", "\t- zipalign success", "\t- sign success", "VERIFY"],
    "compilar": ["In file included from main.c:3:", "1 warning generated.", "main.c:20:5: warning: unused variable 'i' [-Wunused-variable]",
                 "main.c:44:12: warning: format specifies type 'int' but the argument has type 'long' [-Wformat]", "2 errors generated."],
    "ffmpeg": ["ffmpeg version 7.1 Copyright (c) 2000-2024 the FFmpeg developers", "  built with gcc 14 (Debian 14.2.0)", "Input #0, mov,mp4, from 'a.mp4':",
               "  Duration: 00:01:12.04, start: 0.000000, bitrate: 1204 kb/s", "Press [q] to stop, [?] for help", "Conversion failed!"],
    "gdre": ["Godot Engine v4.4.1.stable.custom_build - https://godotengine.org", "Reading PCK archive...", "Detected Engine Version: 4.3.0",
             "Total files extracted: 812", "Decompiling scripts..."],
    "*": ["$ /opt/bin/ferramenta arquivo -o saida", "pronto", "carregando...", "versão 1.4.2", "done", "OK", "100%", "INFO: reading input",
          "using 4 threads", "elapsed: 12.4 s", "WARNING: this may take a while"],
}
FAMILIA = {"apktool-b": "apktool", "aapt2": "apktool", "npm-build": "npm", "cpp2il": "il2cppdumper", "metadata": "il2cppdumper", "bundletool": "gradle",
           "javac": "compilar", "d8": "compilar", "r2": "ghidra", "separar": "extrair", "rpa": "extrair", "pck": "gdre"}
PASTAS = ["/workspace/jobs/7/saida", "/workspace/mesa/jogo", "/tmp/trabalho", "/sdcard/Download", "/data/user/0/app/files", "/root/x", "/opt/bench/a"]
NOMES = ["jogo", "app", "base", "main", "teste", "data", "Assembly-CSharp", "modulo", "nivel1", "config", "arte", "a", "b1", "MainActivity", "util", "game"]
# Os sinais de um log são pequenos (muitas palavras, cada uma pouco): o fator acelera o
# treino e depois é embutido nos pesos.
FATOR = 3
REDE = {"h": 48, "epocas": 12, "queda": 0.5, "suave": 0.0}
CAMINHO = re.compile(r"(/[\w.\-$+@]+){2,}")
NUMERO = re.compile(r"\b\d+\b")
FERRAMENTAS = sorted({"apktool", "apktool-b", "jadx", "extrair", "gradle", "il2cppdumper", "assinar", "cpp2il", "ilspy", "compilar", "blutter", "assetripper",
                      "ghidra", "aapt2", "gdre", "hermes-dec", "npm", "npm-build", "javac", "undertalemodcli", "unrpyc", "ctfak", "ctfak1", "ffmpeg", "pycdc",
                      "ffdec", "rpa", "separar", "r2", "d8", "bundletool", "converter", "montar", "copiar"})


def ler():
    ms = []
    with open(os.path.join(AQUI, "mensagens.tsv"), encoding="utf-8") as f:
        for linha in f:
            if linha.startswith("#") or not linha.strip():
                continue
            causa, etapas, texto = linha.rstrip("\n").split("\t", 2)
            assert causa in cerebro.CAUSAS, linha
            ms.append((causa, etapas.split(","), texto.replace("\\n", "\n")))
    return ms


def variar(r, causa, etapas, texto):
    """Um log inteiro com esta mensagem dentro: (texto, etapa, código de saída)."""
    etapa = r.choice(FERRAMENTAS if "*" in etapas or r.random() < 0.12 else etapas)
    linhas = texto.split("\n")
    if len(linhas) > 1 and r.random() < 0.3:
        linhas.pop(r.randrange(len(linhas)))

    def caminho(m):
        c = m.group(0)
        if r.random() < 0.6:
            c = f"{r.choice(PASTAS)}/{r.choice(NOMES)}{os.path.splitext(c)[1]}"
        return c

    novo = []
    for x in linhas:
        x = CAMINHO.sub(caminho, x)
        x = NUMERO.sub(lambda m: m.group(0) if r.random() < 0.45 or m.group(0) in ("65536", "65535", "28", "137") else str(r.randrange(10 ** len(m.group(0)))), x)
        ps = x.split(" ")
        if len(ps) > 6 and r.random() < 0.35:
            del ps[r.randrange(len(ps))]
        novo.append(" ".join(ps))
    if any(":" in x for x in novo) and r.random() < 0.15:  # sem o nome da classe da exceção, ou só ele
        novo[0] = novo[0].split(": ", 1)[r.random() < 0.7 and -1 or 0]
    base = NORMAIS.get(etapa) or NORMAIS.get(FAMILIA.get(etapa)) or NORMAIS["*"]
    antes = [r.choice(base if r.random() < 0.8 else NORMAIS["*"]) for _ in range(r.choice((0, 1, 2, 4, 8, 14)))]
    depois = [r.choice(base) for _ in range(r.choice((0, 0, 0, 1, 2)))]
    rc = {"memoria": r.choice((137, 1, 1, 3, 134)), "tempo": r.choice((124, 124, 1)), "ferramenta": r.choice((127, 126, 1, 1, 255))}.get(causa, r.choice((1, 1, 1, 2, 255, 134)))
    if causa == "interno" and re.search(r"[Ss]egmentation|signal 11|Aborted|crash", texto):
        rc = r.choice((139, 134, 1))
    return "\n".join(antes + novo + depois), etapa, rc


def exemplos(ms, quantos, semente):
    """[(sinais, causa, número da mensagem)]: cada causa pesa parecido, tenha ela 7 mensagens ou 50."""
    r = random.Random(semente)
    n = collections.Counter(m[0] for m in ms)
    xs = []
    for i, (causa, etapas, texto) in enumerate(ms):
        for _ in range(max(8, round(quantos / n[causa]))):
            xs.append((cerebro.sinais_log(*variar(r, causa, etapas, texto)), cerebro.NOMES_CAUSAS.index(causa), i))
    return xs


def temperatura(pr, y):
    """O quanto esfriar (ou esquentar) a certeza da rede para ela dizer a verdade: 60% de certeza tem de acertar 60% das vezes."""
    z = np.log(pr + 1e-9)
    notas = []
    for t in np.geomspace(0.2, 3, 60):
        q = np.exp(z / t - (z / t).max(1, keepdims=True))
        q /= q.sum(1, keepdims=True)
        notas.append((-np.log(q[np.arange(len(y)), y] + 1e-9).mean(), t))
    return float(min(notas)[1])


def matriz(xs):
    x = np.zeros((len(xs), cerebro.N_MEDICO), np.float32)
    for i, (s, _, _) in enumerate(xs):
        x[i, list(s)] = list(s.values())
    return x, np.array([c for _, c, _ in xs]), np.array([m for _, _, m in xs])


def treinar(a):
    import treinar as t
    ms = ler()
    inicio = time.time()
    x, y, m = matriz(exemplos(ms, a.quota, a.semente))
    print(f"{len(ms)} mensagens, {len(x)} logs em {time.time() - inicio:.0f} s", flush=True)
    r = random.Random(11)
    # Cinco partes, cada causa repartida por igual; cada mensagem é julgada por uma rede que nunca a viu.
    parte = np.zeros(len(ms), int)
    for c in cerebro.CAUSAS:
        ks = [i for i, k in enumerate(ms) if k[0] == c]
        r.shuffle(ks)
        for j, i in enumerate(ks):
            parte[i] = j % 5
    k = len(cerebro.NOMES_CAUSAS)
    pr = np.zeros((len(x), k), np.float32)

    def prova(f):
        s = parte[m] == f
        rede = t.treinar_rede(x[~s] * FATOR, y[~s], k, semente=f + 1, **REDE)
        rede[0] *= FATOR
        pr[s] = t.prever(t.de_8bits(t.em_8bits(rede)), x[s])

    with ThreadPoolExecutor(a.processos) as ex:
        list(ex.map(prova, range(5)))
    temp = temperatura(pr, y)
    pr = pr ** (1 / temp)
    pr /= pr.sum(1, keepdims=True)
    ac, media, top3, linhas = t.nota(pr, y, cerebro.NOMES_CAUSAS)
    # Por mensagem: a opinião média das variações dela.
    pm = np.stack([pr[m == i].mean(0) for i in range(len(ms))])
    ym = np.array([cerebro.NOMES_CAUSAS.index(c) for c, _, _ in ms])
    am, am3 = float((pm.argmax(1) == ym).mean()), float(np.mean([v in q for v, q in zip(ym, np.argsort(-pm, 1)[:, :3])]))
    seguro = pr.max(1) >= 0.45
    print(f"prova: {ac * 100:.1f}% dos logs (média por causa {media * 100:.1f}%, entre as 3 primeiras {top3 * 100:.1f}%); por mensagem {am * 100:.1f}% e "
          f"{am3 * 100:.1f}%; com certeza de 45% ou mais ({seguro.mean() * 100:.0f}% dos casos): {(pr[seguro].argmax(1) == y[seguro]).mean() * 100:.1f}%; "
          f"{time.time() - inicio:.0f} s")
    p = t.treinar_rede(x * FATOR, y, k, semente=9, **REDE)
    p[0] *= FATOR
    p[2], p[3] = p[2] / temp, p[3] / temp
    with open(os.path.join(a.trabalho, "medico.pesos.pkl"), "wb") as f:
        pickle.dump({"q": t.em_8bits(p), "saidas": cerebro.NOMES_CAUSAS, "n": cerebro.N_MEDICO,
                     "nota": {"acerto": round(ac, 4), "media": round(media, 4), "tres": round(top3, 4), "por_mensagem": round(am, 4), "mensagens": len(ms),
                              "exemplos": len(x), "classes": {c: round(v, 3) for c, v in linhas.items()}}}, f)
