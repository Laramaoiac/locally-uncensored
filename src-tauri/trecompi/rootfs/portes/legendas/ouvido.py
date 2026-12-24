"""Ouve um som e devolve as palavras, cada uma com o seu tempo, sem internet.

O Silero VAD acha onde há fala; o Whisper, no formato do CTranslate2, escreve o que foi dito. Os trechos de
fala entram juntos em janelas de 30 s, o tamanho que o Whisper sempre processa: cem falas de 2 s custam 10
janelas, e não 100.
"""

import collections
import json
import os
import subprocess
import unicodedata
import zlib

import numpy as np

from falas import SEM_ESPACO

HZ = 16000
PEDACO = 512  # amostras que o detector de voz olha por vez (32 ms)
JANELA = 30  # segundos
CHEIA = 28.5  # o que cabe de fala e silêncio numa janela
VAO = 1.0  # silêncio entre dois trechos na mesma janela

Trecho = collections.namedtuple("Trecho", "arq de ate voz")  # um pedaço de fala: arquivo, segundos e a chance média de ser voz
Palavra = collections.namedtuple("Palavra", "de ate texto chance")


def som_de(arq, ffmpeg="ffmpeg"):
    """O som de ARQ em 16 kHz, um canal, de 16 bits. Vazio se não houver som nele."""
    r = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", arq, "-map", "0:a:0", "-ac", "1", "-ar", str(HZ), "-f", "s16le", "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    return np.frombuffer(r.stdout[:len(r.stdout) // 2 * 2], np.int16)


def real(som):
    return som.astype(np.float32) / 32768


# ─── onde há fala ───────────────────────────────────────────────────────────


def safetensors(arq):
    with open(arq, "rb") as f:
        cab = json.loads(f.read(int.from_bytes(f.read(8), "little")))
        dados = f.read()
    return {k: np.frombuffer(dados[slice(*v["data_offsets"])], np.float32).reshape(v["shape"]) for k, v in cab.items() if k != "__metadata__"}


class Voz:
    """O Silero VAD em numpy: a chance de haver fala em cada pedaço de 32 ms."""

    def __init__(self, arq):
        self.p = safetensors(arq)

    def _conv(self, x, nome, passo=1):
        w, b = self.p[nome + ".weight"], self.p[nome + ".bias"]
        x = np.pad(x, ((0, 0), (0, 0), (1, 1)))
        w = w.reshape(len(w), -1).T
        return np.maximum(np.stack([x[:, :, i:i + 3].reshape(len(x), -1) @ w + b for i in range(0, x.shape[2] - 2, passo)], axis=2), 0)

    def _ver(self, x):
        """X: (n, 576), cada pedaço com as 64 amostras de antes dele. Devolve (n, 128)."""
        x = np.concatenate([x, x[:, -2:-66:-1]], axis=1)
        x = np.stack([x[:, i:i + 256] for i in range(0, 385, 128)], axis=1) @ self.p["stft_conv.weight"][:, 0].T
        x = np.sqrt(x[..., :129] ** 2 + x[..., 129:] ** 2).transpose(0, 2, 1)
        for nome, passo in (("conv1", 1), ("conv2", 2), ("conv3", 2), ("conv4", 1)):
            x = self._conv(x, nome, passo)
        return x[:, :, 0]

    def chances(self, som):
        som = np.concatenate([np.zeros(64, np.int16), som, np.zeros(-len(som) % PEDACO, np.int16)])
        quadros = np.lib.stride_tricks.sliding_window_view(som, PEDACO + 64)[::PEDACO] if len(som) > PEDACO else np.zeros((0, PEDACO + 64), np.int16)
        ih, hh = self.p["lstm_cell.weight_ih"].T, self.p["lstm_cell.weight_hh"].T
        b = self.p["lstm_cell.bias_ih"] + self.p["lstm_cell.bias_hh"]
        h, c, estados = np.zeros(128, np.float32), np.zeros(128, np.float32), np.zeros((len(quadros), 128), np.float32)
        for i in range(0, len(quadros), 2048):
            for j, x in enumerate(self._ver(real(quadros[i:i + 2048])) @ ih + b, i):
                x = x + h @ hh
                x[:128], x[128:256], x[384:] = (1 / (1 + np.exp(-v)) for v in (x[:128], x[128:256], x[384:]))
                c = x[128:256] * c + x[:128] * np.tanh(x[256:384])
                estados[j] = h = x[384:] * np.tanh(c)
        return 1 / (1 + np.exp(-(np.maximum(estados, 0) @ self.p["final_conv.weight"].reshape(-1) + self.p["final_conv.bias"][0])))


def trechos(p, arq=None, entra=0.5, sai=0.35, calado=0.5, curto=0.1, folga=0.25, maior=CHEIA):
    """Os trechos de fala, das chances P: começam em ENTRA, acabam com CALADO segundos abaixo de SAI e levam FOLGA dos dois lados."""
    s = PEDACO / HZ
    r, ini, fim = [], None, None
    for i, x in enumerate([*p, *[0.0] * (int(calado / s) + 2)]):
        if x >= entra:
            ini, fim = i if ini is None else ini, i + 1
        elif ini is not None and x >= sai and i - fim < 1:
            fim = i + 1
        elif ini is not None and (i - fim) * s >= calado:
            r.append([ini, fim])
            ini = None
    partes = []
    for a, b in r:
        while (b - a) * s > maior - 2 * folga:  # longo demais: corta onde há menos voz
            de, ate = a + int((maior - 2 * folga) / s * 0.6), a + int((maior - 2 * folga) / s)
            c = de + int(np.argmin(p[de:ate]))
            partes.append((a, c))
            a = c
        partes.append((a, b))
    partes = [(a, b) for a, b in partes if (b - a) * s >= curto]
    fora = []
    for k, (a, b) in enumerate(partes):
        antes = partes[k - 1][1] * s if k else 0.0
        depois = partes[k + 1][0] * s if k + 1 < len(partes) else len(p) * s
        fora.append(Trecho(arq, max(a * s - folga, (antes + a * s) / 2 if k else 0.0), min(b * s + folga, (depois + b * s) / 2 if k + 1 < len(partes) else depois),
                           float(np.mean(p[a:b]))))
    return fora


def janelas(ts):
    """Junta os trechos TS, na ordem, em janelas de até CHEIA segundos: [[(trecho, segundo em que entra)]]. Cada pasta tem as suas,
    porque muitos jogos guardam uma língua em cada uma."""
    r, t = [], None
    for x in ts:
        dura = x.ate - x.de
        if r and t + dura <= CHEIA and os.path.dirname(x.arq or "") == os.path.dirname(r[-1][0][0].arq or ""):
            r[-1].append((x, t))
        else:
            r.append([(x, 0.0)])
            t = 0.0
        t += dura + VAO
    return r


# ─── o que foi dito ─────────────────────────────────────────────────────────


def filtros_mel(n):
    """Os N filtros da escala mel (a de Slaney) que o Whisper usa, para uma FFT de 400."""
    def hz(m):
        return np.where(m >= 15, 1000 * np.exp(np.log(6.4) / 27 * (m - 15)), m * 200 / 3)
    f = hz(np.linspace(0, 45.245640471924965, n + 2))
    rampa = f[:, None] - np.fft.rfftfreq(400, 1 / HZ)[None]
    d = np.diff(f)
    return (np.maximum(0, np.minimum(-rampa[:-2] / d[:-1, None], rampa[2:] / d[1:, None])) * (2 / (f[2:] - f[:-2]))[:, None]).astype(np.float32)


def espectro(som, filtros):
    """O espectrograma mel de uma janela de 30 s, como o Whisper foi treinado para ver."""
    x = np.pad(np.pad(som[:JANELA * HZ], (0, max(0, JANELA * HZ - len(som)))), 200, mode="reflect")
    q = np.lib.stride_tricks.sliding_window_view(x, 400)[::160][:JANELA * 100]
    m = filtros @ (np.abs(np.fft.rfft(q * np.hanning(401)[:-1].astype(np.float32), axis=1)) ** 2).astype(np.float32).T
    m = np.log10(np.maximum(m, 1e-10))
    return ((np.maximum(m, m.max() - 8) + 4) / 4).astype(np.float32)


def _bytes_do_gpt2():
    """Como o vocabulário do Whisper escreve cada byte."""
    visiveis = [*range(33, 127), *range(161, 173), *range(174, 256)]
    r = {chr(b): b for b in visiveis}
    r.update({chr(256 + i): b for i, b in enumerate(b for b in range(256) if b not in visiveis)})
    return r


class Ouvido:
    """Um modelo do Whisper na pasta PASTA, ouvindo TAREFAS janelas ao mesmo tempo, com FIOS núcleos em cada uma."""

    def __init__(self, pasta, tarefas=1, fios=1):
        import ctranslate2
        self.c = ctranslate2
        self.m = ctranslate2.models.Whisper(pasta, device="cpu", compute_type="int8", inter_threads=tarefas, intra_threads=fios)
        try:
            with open(os.path.join(pasta, "vocabulary.json"), encoding="utf-8") as f:
                self.vocab = json.load(f)
        except FileNotFoundError:
            with open(os.path.join(pasta, "vocabulary.txt"), encoding="utf-8") as f:
                self.vocab = f.read().split("\n")
        self.ids = {t: i for i, t in enumerate(self.vocab) if t.startswith("<|")}
        self.fim = self.ids["<|endoftext|>"]
        tabela = _bytes_do_gpt2()
        self.bytes = [b"" if i >= self.fim else bytes(tabela[c] for c in t) for i, t in enumerate(self.vocab)]
        self.filtros = filtros_mel(self.m.n_mels)

    def ver(self, som):
        return self.m.encode(self.c.StorageView.from_array(espectro(som, self.filtros)[None].copy(order="C")))

    def idioma(self, visto):
        """[(língua, chance)], a mais provável primeiro."""
        return [(t[2:-2], p) for t, p in self.m.detect_language(visto)[0]]

    def texto(self, fichas):
        return b"".join(self.bytes[t] for t in fichas).decode("utf-8", "replace")

    def dizer(self, visto, lingua, **como):
        """(fichas, nota média, chance de não haver fala) do que se ouve numa janela."""
        inicio = [self.ids["<|startoftranscript|>"], self.ids[f"<|{lingua}|>"], self.ids["<|transcribe|>"], self.ids["<|notimestamps|>"]]
        r = self.m.generate(visto, [inicio], **{"beam_size": 5, "return_scores": True, "return_no_speech_prob": True, **como})[0]
        f = [t for t in r.sequences_ids[0] if t < self.fim]
        return f, r.scores[0] * len(r.sequences_ids[0]) / (len(r.sequences_ids[0]) + 1), r.no_speech_prob

    def _palavras(self, fichas, lingua):
        """As fichas de cada palavra."""
        r, atual = [], []
        for t in fichas:
            atual.append(t)
            s = self.texto(atual)
            if "\ufffd" in s and len(atual) < 8:
                continue
            pontua = s.strip() and all(unicodedata.category(c)[0] == "P" for c in s.strip())
            if not r or (lingua in SEM_ESPACO and not pontua) or (s.startswith(" ") and not (pontua and s.strip() not in "¿¡([{\"'“‘«-")):
                r.append(atual)
            else:
                r[-1] += atual
            atual = []
        return r + ([atual] if atual else [])

    def tempos(self, visto, fichas, lingua, dura):
        """As palavras de FICHAS com o começo e o fim de cada uma."""
        if not fichas:
            return []
        inicio = [self.ids["<|startoftranscript|>"], self.ids[f"<|{lingua}|>"], self.ids["<|transcribe|>"]]
        a = self.m.align(visto, inicio, [fichas], int(np.ceil(dura)) * 100, median_filter_width=7)[0]
        texto, tempo = np.array(a.alignments).T
        quando = tempo[np.concatenate([[True], np.diff(texto) > 0])] * 0.02
        r, i = [], 0
        for p in self._palavras(fichas, lingua):
            j = i + len(p)
            if j < len(quando):
                r.append(Palavra(float(quando[i]), float(quando[j]), self.texto(p), float(np.mean(a.text_token_probs[i:j]))))
            i = j
        return r

    def _ouvir(self, jan, som, lingua):
        x = np.zeros(JANELA * HZ, np.float32)
        for t, entra in jan:
            q, i = real(som[t.arq][int(t.de * HZ):int(t.ate * HZ)]), int(entra * HZ)
            x[i:i + len(q)] = q[:len(x) - i]
        visto = self.ver(x)
        certeza = 1.0
        if not lingua:
            lingua, certeza = self.idioma(visto)[0]
        return visto, lingua, certeza

    def janela(self, jan, som, lingua=None, certo=0.6):
        """[(trecho, língua, [palavras])] de uma janela; None se é preciso saber antes a língua do resto."""
        visto, lingua, certeza = self._ouvir(jan, som, lingua)
        if certeza < certo:
            return None
        fichas, nota, sem_fala = self.dizer(visto, lingua)
        if repetido(self.texto(fichas)) or nota < -1:
            fichas, nota, sem_fala = self.dizer(visto, lingua, no_repeat_ngram_size=4, repetition_penalty=1.1)
        if repetido(self.texto(fichas)) or (sem_fala > 0.6 and nota < -1):
            return []
        fim = jan[-1][1] + jan[-1][0].ate - jan[-1][0].de
        por = {id(t): [] for t, _ in jan}
        for p in self.tempos(visto, fichas, lingua, fim):
            meio = (p.de + p.ate) / 2
            t, entra = min(jan, key=lambda k: max(k[1] - meio, meio - k[1] - k[0].ate + k[0].de, 0))
            de, ate = (min(max(v - entra + t.de, t.de), t.ate) for v in (p.de, p.ate))
            por[id(t)].append(Palavra(round(de, 2), round(ate, 2), p.texto, round(p.chance, 2)))
        return [(t, lingua, ps) for t, _ in jan if (ps := por[id(t)]) and not inventado(t, ps)]


def repetido(texto):
    """O modelo entrou em laço e repete a mesma coisa?"""
    b = texto.encode()
    return len(b) > 60 and len(b) / len(zlib.compress(b)) > 2.4


def pulou(trecho, lingua, palavras):
    """O detector ouviu voz, e o modelo escreveu quase nada? Ninguém fala tão devagar: ele pulou."""
    dura = trecho.ate - trecho.de
    return trecho.voz > 0.6 and dura > 1 and len(palavras) < dura * (2 if lingua in SEM_ESPACO else 0.6)


# O que o Whisper escreve quando não há fala: ele aprendeu com legendas da internet.
SOBRAS = ("thank you", "thanks for watching", "thank you for watching", "you", "bye", "please subscribe", "subtitles by the amara.org community",
          "legendas pela comunidade amara.org", "obrigado", "obrigado por assistir", "untertitel der amara.org-community", "vielen dank",
          "sous-titres réalisés para la communauté d'amara.org", "sous-titres réalisés par la communauté d'amara.org", "gracias", "gracias por ver el video",
          "subtítulos realizados por la comunidad de amara.org", "ご視聴ありがとうございました", "字幕由amara.org社区提供", "продолжение следует", "시청해주셔서 감사합니다")


def inventado(trecho, palavras):
    """O texto não veio de uma fala? Vale quando nem o detector de voz nem o próprio modelo têm certeza."""
    chance = float(np.mean([p.chance for p in palavras]))
    texto = "".join(p.texto for p in palavras).strip().lower().strip(".!。！ ")
    return chance < 0.3 or (chance < 0.45 and trecho.voz < 0.8) or (texto in SOBRAS and (chance < 0.7 or trecho.voz < 0.75))
