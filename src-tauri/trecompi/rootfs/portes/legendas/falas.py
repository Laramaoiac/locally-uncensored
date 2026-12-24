"""Das palavras com tempo às legendas: separa as frases, espalha a tradução no tempo da fala e corta no que cabe na tela."""

import math
import re

LINHA = 42  # letras por linha
CABE = 2 * LINHA
DURA = 7.0  # segundos que uma legenda pode ficar
ESTICADA = 2.0  # nenhuma palavra dura mais que isto: o resto é pausa
LEITURA = 17  # letras que se leem por segundo
SEM_ESPACO = ("zh", "ja", "th", "lo", "my", "yue")  # línguas que não separam as palavras

FIM = re.compile(r"[.!?…。！？]+[\"'”’»)\]」』]*$")
ABREVIADAS = {"mr.", "mrs.", "ms.", "dr.", "st.", "sr.", "sra.", "jr.", "dra.", "vs.", "prof.", "no.", "lt.", "sgt.", "capt.", "gen.", "mt.", "ft.", "etc."}
EMENDA = re.compile(r"(e|ou|mas|que|porque|pois|para|pra|com|sem|de|do|da|em|no|na|por|quando|se|como|and|or|but|that|because|to|with|of|in|on|when|if|for)\b", re.I)


def junta(ps):
    return re.sub(r"\s+", " ", "".join(p.texto for p in ps)).strip()


def sem_pausas(ps):
    """O alinhamento às vezes estica uma palavra por cima de uma pausa. A que abre a frase fica com o fim; as outras, com o começo."""
    r = []
    for p in ps:
        if p.ate - p.de > ESTICADA:
            p = p._replace(ate=p.de + 1) if r and not FIM.search(r[-1].texto.strip()) else p._replace(de=p.ate - 1)
        r.append(p)
    return r


def frases(ps, lingua="en"):
    """Separa as palavras PS em frases: no ponto final, numa pausa longa ou, se não acaba nunca, na melhor vírgula."""
    pausa = 0.7 if lingua in SEM_ESPACO else 3.0
    r, atual, ps = [], [], sem_pausas(ps)
    for i, p in enumerate(ps):
        if atual and p.de - atual[-1].ate > pausa:
            r.append(atual)
            atual = []
        atual.append(p)
        w = p.texto.strip().lower()
        if FIM.search(w) and w not in ABREVIADAS and not re.fullmatch(r"[a-z]\.", w):
            prox = ps[i + 1] if i + 1 < len(ps) else None
            # Reticências no meio de uma frase não a acabam.
            if not (prox and re.search(r"(\.\.\.|…)\W*$", w) and prox.texto.strip()[:1].islower() and prox.de - p.ate < 0.6):
                r.append(atual)
                atual = []
        elif len(junta(atual)) > 240 or p.ate - atual[0].de > 20:
            k = max(range(len(atual) // 3 + 1, len(atual)), default=len(atual),
                    key=lambda k: (atual[k - 1].texto.rstrip()[-1:] in ",;:、，") + 2 * min(1, atual[k].de - atual[k - 1].ate))
            r.append(atual[:k])
            atual = atual[k:]
    return [f for f in (*r, atual) if f and junta(f)]


def _cortes(texto, n, cabe, solto):
    """Onde cortar TEXTO em N partes parecidas, de preferência na pontuação. None se alguma não couber."""
    onde = [i for i in range(1, len(texto)) if solto or texto[i - 1] == " "] + [len(texto)]
    alvo = len(texto) / n

    def feio(i):
        antes = texto[:i].rstrip()
        return 0 if antes[-1:] in ".!?…;:。！？" else 0.15 if antes[-1:] in ",、，" else 0.4 if EMENDA.match(texto[i:]) else 0.6
    melhor = {0: (0.0, ())}
    for parte in range(n):
        novo = {}
        for i, (custo, cs) in melhor.items():
            for j in onde:
                t = len(texto[i:j].strip())
                if j <= i or not t or t > cabe or (j == len(texto)) != (parte == n - 1):
                    continue
                c = custo + ((t - alvo) / alvo) ** 2 + (feio(j) if j < len(texto) else 0)
                if j not in novo or c < novo[j][0]:
                    novo[j] = (c, (*cs, j))
        melhor = novo
    return melhor[len(texto)][1] if len(texto) in melhor else None


def legendas(ps, texto, lingua="pt"):
    """[[de, ate, texto]] para a frase PS, dita com TEXTO: a parte que cada legenda mostra é a que está sendo falada."""
    solto = lingua in SEM_ESPACO
    cabe = CABE // 2 if solto else CABE
    de, ate = ps[0].de, ps[-1].ate
    pedacos = max(math.ceil(len(texto) / cabe), min(math.ceil((ate - de) / DURA), math.ceil(len(texto) / 25)), 1)
    cortes = next((c for n in range(pedacos, pedacos + 4) if (c := _cortes(texto, n, cabe, solto))), (len(texto),))
    if len(cortes) == 1:
        return [[de, ate, texto]]
    passou, soma = [0], 0
    for p in ps:
        soma += len(p.texto)
        passou.append(soma)
    r, antes, ini = [], 0, de
    ult = 0
    for i, c in enumerate(cortes[:-1], 1):
        f = c / len(texto)
        livres = range(ult + 1, len(ps) - (len(cortes) - 1 - i))
        # Perto do ponto que a proporção manda, vale mais a pausa maior.
        k = min(livres, key=lambda k: abs(passou[k] / soma - f) - 0.12 * min(1, ps[k].de - ps[k - 1].ate), default=None)
        if k is None:
            t = de + (ate - de) * f
            r.append([ini, max(ini, t), texto[antes:c].strip()])
            ini = max(ini, t)
        else:
            r.append([ini, max(ini, ps[k - 1].ate), texto[antes:c].strip()])
            ini, ult = max(ini, ps[k].de), k
        antes = c
    r.append([ini, max(ini, ate), texto[antes:].strip()])
    return r


def arrumar(ls, fim=None):
    """Junta as curtinhas que vêm coladas e deixa cada uma na tela o bastante para ser lida, sem passar por cima da seguinte."""
    r = []
    for de, ate, t in sorted(ls):
        a = r[-1] if r else None
        if a and len(a[2]) + len(t) < CABE and de - a[1] < 0.35 and ate - a[0] <= 5 and min(a[1] - a[0], ate - de) < 1.3:
            a[1], a[2] = max(ate, a[1]), f"{a[2]} {t}"
        else:
            r.append([de, ate, t])
    for i, x in enumerate(r):
        limite = r[i + 1][0] - 0.04 if i + 1 < len(r) else (fim or x[1]) + 1.5
        quer = max(1.1, len(x[2]) / LEITURA)
        x[1] = min(max(x[1], min(limite, x[0] + quer)), max(limite, x[0] + 0.3), x[0] + max(DURA + 1, quer))
    return r


def duas_linhas(t):
    if len(t) <= LINHA:
        return t
    onde = [m.start() for m in re.finditer(" ", t)]
    if not onde:
        return t if len(t) <= LINHA else t[:len(t) // 2] + "\n" + t[len(t) // 2:]

    def feio(i):
        return max(i, len(t) - i - 1) - (6 if t[i - 1] in ".!?…,;:" else 3 if EMENDA.match(t[i + 1:]) else 0)
    i = min(onde, key=feio)
    return t[:i] + "\n" + t[i + 1:]


def relogio(s):
    ms = max(0, round(s * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def srt(ls):
    return "".join(f"{i}\n{relogio(de)} --> {relogio(ate)}\n{duas_linhas(t)}\n\n" for i, (de, ate, t) in enumerate(ls, 1))
