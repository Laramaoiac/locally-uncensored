"""Traduz sem internet. O Hy-MT3 é o que mais acerta e sabe 101 línguas; o OPUS-MT (do inglês para o português) e o M2M100 são
os pequenos, para o aparelho com pouca memória.

O que o programa põe no meio do texto (%d, {nome}, <b>, \\C[2]) tem de voltar igual. Quando não volta, o texto é pedido de
outro jeito; se nem assim, é traduzido aos pedaços, entre um código e o outro.
"""

import atexit
import concurrent.futures
import ctypes
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time

import idioma

COMPRIDO = 1400  # letras por pedido; um texto maior vai em partes
CABEM = 7000  # palavras-modelo de todos os pedidos abertos ao mesmo tempo no Hy-MT3
AOS_PEDACOS = "traduzido aos pedaços, por causa dos códigos: confira"
NAO_SAIU = "não saiu uma tradução que preste: ficou o original"

# Gritos de jogo que os modelos levam ao pé da letra. Só valem quando a fala é exatamente esta.
FEITAS = {
    "bite me": "Vai se catar", "bring it on": "Pode vir", "charge": "Atacar", "checkpoint reached": "Ponto de controle alcançado",
    "come on, let's go": "Anda, vamos", "cover me": "Me dá cobertura", "drop dead": "Morra", "die": "Morra", "easy peasy": "Moleza",
    "fire in the hole": "Vai explodir", "for crying out loud": "Pelo amor de Deus", "freeze": "Parado", "game over": "Fim de jogo",
    "get lost": "Some daqui", "give me a hand": "Me dá uma mão", "good grief": "Minha nossa", "hell yeah": "Isso aí",
    "here goes nothing": "Seja o que Deus quiser", "hey there": "Olá", "incoming": "Lá vem", "let's go": "Vamos", "let's rock": "Vamos nessa",
    "level up": "Subiu de nível", "oops": "Ops", "ouch": "Ai", "out of mana": "Sem mana", "ow": "Ai", "piece of cake": "Moleza",
    "ready, set, go": "Preparar, apontar, já", "shields are down": "Os escudos caíram", "take that": "Toma essa", "too easy": "Fácil demais",
    "too slow": "Lento demais", "who goes there": "Quem está aí", "whoa": "Opa", "woohoo": "Uhul", "yay": "Oba", "yep": "Sim",
    "you bastard": "Seu desgraçado", "you got this": "Você consegue", "you lose": "Você perdeu",
}


class Fechou(Exception):
    """O programa que traduz caiu (quase sempre, falta de memória)."""


# ─── os códigos do programa ─────────────────────────────────────────────────

FECHA = re.compile(r"</([\w:.-]*)>|\[/(\w*)\]|\{/(\w*)\}")
ABRE = re.compile(r"[<\[{]([A-Za-z][\w:.-]*)")
MARCA = re.compile(r"</?\d+>|\{\d+\}")


def encurtar(texto, todos=False):
    """O texto com marcas curtas no lugar dos códigos compridos (ou de todos), e o que cada marca é."""
    cods = list(idioma.CODIGO.finditer(texto))
    par, abertos = {}, []
    for i, m in enumerate(cods):
        if f := FECHA.fullmatch(m[0]):
            nome = (f[1] or f[2] or f[3] or "").lower()
            j = next((j for j in reversed(range(len(abertos))) if abertos[j][1] == nome), None)
            if j is not None:
                par[abertos[j][0]] = i
                del abertos[j:]
        elif a := ABRE.match(m[0]):
            abertos.append((i, a[1].lower()))
    usados = {int(x) for x in re.findall(r"[<{]/?(\d{1,3})[>}]", texto)} if not todos else set()
    livres = (n for n in range(1, 1000) if n not in usados)
    marca, volta = {}, {}
    for i, m in enumerate(cods):
        if i in marca or not (todos or len(m[0]) > 14 or "=" in m[0] and len(m[0]) > 6):
            continue
        n = next(livres)
        marca[i] = f"<{n}>" if i in par else f"{{{n}}}"
        volta[marca[i]] = m[0]
        if i in par:
            marca[par[i]] = f"</{n}>"
            volta[f"</{n}>"] = cods[par[i]][0]
    partes, fim = [], 0
    for i, m in enumerate(cods):
        partes += [texto[fim:m.start()], marca.get(i, m[0])]
        fim = m.end()
    return "".join(partes) + texto[fim:], volta


def devolver(texto, volta):
    return MARCA.sub(lambda m: volta.get(m[0], m[0]), texto)


def sem_gritar(texto):
    """TUDO EM MAIÚSCULAS confunde os modelos: vai como frase, e a resposta volta a ser maiúscula."""
    if not texto.isupper() or len(texto) < 4 or idioma.codigos(texto):
        return texto
    return re.sub(r"(^|[.!?]\s+|\n)(\w)", lambda m: m[1] + m[2].upper(), texto.lower())


def presta(original, t):
    """A tradução tem os mesmos códigos e as mesmas linhas, e não é um laço."""
    return bool(t) and len(t) <= 3 * len(original.encode()) + 40 and idioma.iguais(original, t) and t.count("\n") == original.count("\n")


def acabar(original, t):
    """Os acertos de quem lê: maiúsculas como no original e sem um ponto-final que não havia."""
    if t.endswith((".", "。")) and not t.endswith("..") and not re.search(r"[.!?…。！？:;,)\"'”»\]}>]$", original):
        t = t[:-1]
    if original.isupper() and len(idioma.LETRA.findall(original)) > 1:
        return re.sub(f"({idioma.CODIGO.pattern})|(.)", lambda m: m[1] or m[2].upper(), t, flags=re.S)
    return t[0].upper() + t[1:] if original[:1].isupper() and t[:1].islower() else t


def partes(texto, tamanho=COMPRIDO):
    """[pedaço, separador, pedaço…]: onde dá para cortar um texto comprido sem partir uma frase."""
    if len(texto) <= tamanho:
        return [texto]
    r, atual = [], ""
    for p in re.split(r"(\n+|(?<=[.!?…])\s+|(?<=[。！？]))", texto):
        if len(atual) + len(p) > tamanho and atual.strip():
            corpo = atual.rstrip()
            r += [corpo, atual[len(corpo):]]
            atual = ""
        atual += p
    corpo = atual.rstrip()
    return [*r, corpo, atual[len(corpo):]]


# ─── o grande ───────────────────────────────────────────────────────────────


def _morrer_junto():
    """Se quem chama for encerrado à força, o programa que traduz não fica para trás."""
    try:
        ctypes.CDLL(None).prctl(1, signal.SIGKILL)
    except (OSError, AttributeError):
        pass


class Grande:
    """O Hy-MT3 no llama-server, que fica aberto só durante o trabalho."""

    def __init__(self, gguf, para, fios, livre_mb):
        self.para, self.gguf, self.fios = idioma.LINGUAS[para].ingles, gguf, fios
        self.vagas = 12 if livre_mb > 2600 else 6
        self.folga = livre_mb > 3600  # os pesos arrumados para o processador leem mais rápido e ocupam 1,2 GB
        self.p, self.porta = None, 0
        self.aqui = threading.local()
        self.registro = tempfile.TemporaryFile()
        atexit.register(self.fechar)
        self.abrir()

    def abrir(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.porta = s.getsockname()[1]
        exe = os.environ.get("TRADUZIR_LLAMA") or shutil.which("llama-server", path=os.path.join(os.path.dirname(os.path.realpath(__file__)), "llama") + os.pathsep
                                                               + os.environ.get("PATH", ""))
        if not exe:
            raise Fechou("falta o llama-server")
        self.p = subprocess.Popen([exe, "-m", self.gguf, "--host", "127.0.0.1", "--port", str(self.porta), "-t", str(self.fios), "-np", str(self.vagas), "-kvu",
                                   "-c", "8192", "--cache-ram", "0", "--no-webui", "--no-slots", "--poll", "0", *([] if self.folga else ["--no-repack"])],
                                  stdin=subprocess.DEVNULL, stdout=self.registro, stderr=self.registro, preexec_fn=_morrer_junto)
        ate = time.monotonic() + 300  # num celular, ler 1,3 GB leva um tempo
        while time.monotonic() < ate and self.p.poll() is None:
            try:
                if self._http("GET", "/health")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.3)
        raise Fechou(self.porque())

    def porque(self):
        self.registro.seek(0)
        fim = self.registro.read()[-4000:].decode("utf-8", "replace")
        erro = re.findall(r"(?:error|failed)[^\n]{0,160}", fim)
        return erro[-1] if erro else f"o llama-server saiu com {self.p.poll()}"

    def fechar(self):
        if self.p and self.p.poll() is None:
            self.p.kill()
            self.p.wait()

    def _http(self, metodo, caminho, corpo=None):
        c = getattr(self.aqui, "c", None)
        if c is None or c.port != self.porta:
            c = self.aqui.c = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=1200)
        try:
            c.request(metodo, caminho, corpo, {"Content-Type": "application/json"} if corpo else {})
            r = c.getresponse()
            return r.status, r.read()
        except (http.client.HTTPException, OSError) as x:
            c.close()
            self.aqui.c = None
            raise OSError(str(x)) from None

    def pedir(self, texto, termos=(), castigo=1.0):
        antes = "Reference the following translations:\n" + "\n".join(f"{a} translates to {b}" for a, b in termos) + "\n\n" if termos else ""
        so = "must ONLY" if termos else "should only"
        d = {"messages": [{"role": "user", "content": f"{antes}Translate the following text into {self.para}. Note that you {so} output the translated result "
                                                      f"without any additional explanation:\n\n{texto}"}],
             "temperature": 0, "repeat_penalty": castigo, "max_tokens": min(2600, 90 + 3 * len(texto)), "cache_prompt": True}
        situacao, r = self._http("POST", "/v1/chat/completions", json.dumps(d))
        if situacao != 200:
            return ""
        e = json.loads(r)["choices"][0]
        return e["message"]["content"].strip() if e["finish_reason"] == "stop" else ""

    def lote(self, pedidos, chegou):
        """PEDIDOS: [(texto, termos, castigo)]. Vários ao mesmo tempo, enquanto couberem no contexto. CHEGOU(i, resposta) a cada um."""
        vaga, usado = threading.Condition(), [0]

        def um(i, texto, termos, castigo):
            custo = min(CABEM, 120 + len(texto.encode()) + 12 * len(termos))
            with vaga:
                vaga.wait_for(lambda: usado[0] + custo <= CABEM)
                usado[0] += custo
            try:
                return i, self.pedir(texto, termos, castigo)
            finally:
                with vaga:
                    usado[0] -= custo
                    vaga.notify_all()
        with concurrent.futures.ThreadPoolExecutor(self.vagas) as p:
            fs = [p.submit(um, i, *x) for i, x in enumerate(pedidos)]
            try:
                for f in concurrent.futures.as_completed(fs):
                    chegou(*f.result())
            except OSError as x:
                for f in fs:
                    f.cancel()
                self.fechar()
                raise Fechou(self.porque() if self.p.poll() is not None else str(x)) from None


# ─── os pequenos ────────────────────────────────────────────────────────────


class Pequeno:
    """Os dois só traduzem direito uma frase por vez: com duas juntas, o OPUS-MT costuma comer uma."""

    def __init__(self, pasta, de, para, tarefas=1, fios=1):
        import ctranslate2
        import sentencepiece
        self.m = ctranslate2.Translator(pasta, device="cpu", compute_type="int8", inter_threads=tarefas, intra_threads=fios)
        opus = os.path.exists(os.path.join(pasta, "source.spm"))
        entra, sai = ("source.spm", "target.spm") if opus else ("sentencepiece.bpe.model",) * 2
        self.entra = sentencepiece.SentencePieceProcessor(model_file=os.path.join(pasta, entra))
        self.sai = sentencepiece.SentencePieceProcessor(model_file=os.path.join(pasta, sai))
        # >>pob<< é o português do Brasil do OPUS-MT; no M2M100 a língua de saída é a primeira palavra da resposta.
        self.antes, self.resposta = (">>pob<<", None) if opus else (f"__{no_m2m(de)}__", f"__{no_m2m(para)}__")

    def fechar(self):
        self.m = None

    def _lote(self, frases, **como):
        entrada = [[self.antes, *self.entra.encode(f, out_type=str)[:400], "</s>"] for f in frases]
        r = self.m.translate_batch(entrada, target_prefix=[[self.resposta]] * len(frases) if self.resposta else None, beam_size=5,
                                   max_batch_size=1024, batch_type="tokens", max_decoding_length=400, **como)
        return [self.sai.decode([p for p in x.hypotheses[0] if p != self.resposta]).strip() for x in r]

    def frases(self, frases):
        """Frases soltas, sem códigos."""
        r = dict(zip(frases, self._lote(frases))) if frases else {}
        # Muito mais comprida que a original: o modelo entrou em laço.
        laco = [f for f, t in r.items() if len(t) > 3 * len(f.encode()) + 40 or not t]
        for f, t in zip(laco, self._lote(laco, no_repeat_ngram_size=3) if laco else ()):
            r[f] = t if t and len(t) <= 3 * len(f.encode()) + 40 else f
        return r

    def lote(self, pedidos, chegou):
        """Cada texto vai frase por frase, com números no lugar dos códigos: é o que estes modelos menos estragam."""
        cortes, numeros = [], []
        for texto, *_ in pedidos:
            cods = {}

            def numero(m, cods=cods, texto=texto):
                n = next(str(n) for n in range(701, 999) if str(n) not in texto and str(n) not in cods)
                cods[n] = m[0]
                return n
            numeros.append(cods)
            cortes.append(re.split(r"(\n+|(?<=[.!?…])\s+(?=[\"'“‘¿¡(]?[A-ZÀ-Þ0-9])|(?<=[。！？]))", idioma.CODIGO.sub(numero, texto)))
        feito = self.frases(sorted({f for c in cortes for f in c[::2] if idioma.LETRA.search(f)}, key=len))
        for i, (c, cods) in enumerate(zip(cortes, numeros)):
            t = "".join(feito.get(f, f) for f in c)
            chegou(i, re.sub("|".join(cods) or r"(?!)", lambda m, cods=cods: cods[m[0]], t))


def no_m2m(lingua):
    """Como o M2M100 chama esta língua. O chinês dele é um só."""
    curto = lingua.split("-")[0].lower()
    return {"jw": "jv", "yue": "zh", "nn": "no", "nb": "no"}.get(curto, curto)


def conhece(pasta, lingua):
    """O M2M100 da PASTA sabe esta língua?"""
    with open(os.path.join(pasta, "shared_vocabulary.json"), encoding="utf-8") as f:
        return f'"__{no_m2m(lingua)}__"' in f.read()


# ─── traduzir ───────────────────────────────────────────────────────────────


def nomes_proprios(texto, termos, no_maximo=4):
    """Os TERMOS já traduzidos que aparecem em TEXTO: assim um item tem o mesmo nome no menu e na conversa."""
    achados, ps = [], [(m[0], m.start(), m.end()) for m in re.finditer(r"[^\W_]+(?:['’-][^\W_]+)*", texto)]
    i = 0
    while i < len(ps) and len(achados) < no_maximo:
        for n in (4, 3, 2, 1):
            if i + n <= len(ps):
                t = texto[ps[i][1]:ps[i + n - 1][2]]
                if t in termos and t != texto and (n > 1 or i and t[0].isupper()):
                    if (t, termos[t]) not in achados:
                        achados.append((t, termos[t]))
                    i += n - 1
                    break
        i += 1
    return achados


def traduzir(motor, textos, andou=lambda n: None, guardar=lambda prontos: None):
    """{texto: (tradução, aviso ou None)}. GUARDAR recebe os prontos de tempos em tempos: um trabalho cortado não perde o que já fez."""
    r, soltos, termos, novos = {}, [], {}, {}
    grande = isinstance(motor, Grande)
    for t in dict.fromkeys(textos):
        if idioma.LETRA.search(idioma.sem_codigos(t)):
            soltos.append(t)
        else:
            r[t] = (t, None)

    nomes = dict.fromkeys(t for t in soltos if grande and 4 <= len(t) <= 40 and re.fullmatch(r"(?!\d)\w[^.!?…:,;/|\n<>{}%\\]*", t) and len(t.split()) <= 4
                          and t[0] == t[0].upper())

    def pronto(t, novo, aviso=None):
        miolo = t.strip()
        novo = t[:t.index(miolo)] + acabar(miolo, novo.strip()) + t[len(t.rstrip()):]
        r[t] = novos[t] = (novo, aviso)
        if t in nomes and not aviso:
            termos[t] = novo
        andou(len(r))
        if len(novos) >= 40:
            guardar(dict(novos))
            novos.clear()

    def rodada(ts, jeito, castigo=1.0):
        """Pede os TS no JEITO dado e devolve os que não prestaram."""
        pedidos, voltas, ruins = [], [], []
        for t in ts:
            curto, volta = jeito(sem_gritar(t.strip()))
            pedidos.append((curto, nomes_proprios(curto, termos) if grande else (), castigo))
            voltas.append(volta)

        def chegou(i, resposta):
            novo = devolver(resposta, voltas[i])
            if presta(ts[i].strip(), novo):
                pronto(ts[i], novo)
            else:
                ruins.append(ts[i])
        motor.lote(pedidos, chegou)
        return ruins

    def aos_pedacos(cortados):
        """CORTADOS: {texto: [pedaço, separador, pedaço…]}."""
        juntos = sorted({p.strip() for c in cortados.values() for p in c[::2] if idioma.LETRA.search(idioma.sem_codigos(p))}, key=len)
        feito = {}

        def chegou(i, resposta):
            if presta(juntos[i], resposta):
                feito[juntos[i]] = resposta
        motor.lote([(p, nomes_proprios(p, termos) if grande else (), 1.0) for p in juntos], chegou)
        for t, c in cortados.items():
            com_letra = [p.strip() for p in c[::2] if idioma.LETRA.search(idioma.sem_codigos(p))]
            if sum(p not in feito for p in com_letra) * 2 > len(com_letra):
                r[t] = (t, NAO_SAIU)
            else:
                pronto(t, "".join(p if k % 2 or p.strip() not in feito else p.replace(p.strip(), feito[p.strip()], 1) for k, p in enumerate(c)),
                       None if len(t) > COMPRIDO else AOS_PEDACOS)
    try:
        # Os nomes das coisas antes: assim valem nas frases que falam delas.
        ruins = []
        for ts in (nomes, sorted((t for t in soltos if len(t) <= COMPRIDO and t not in nomes), key=len)):
            ts = list(ts)
            for i in range(0, len(ts), 192):
                ruins += rodada(ts[i:i + 192], encurtar)
        if grande and ruins:
            ruins = rodada(ruins, lambda t: encurtar(t, todos=True), 1.08)
        corte = re.compile(f"({idioma.CODIGO.pattern}|\n)")  # entre um código e o outro, linha por linha
        aos_pedacos({t: corte.split(t) for t in ruins} | {t: partes(t) for t in soltos if len(t) > COMPRIDO})
    finally:
        guardar(novos)
    return r


def feita(frase):
    """A tradução pronta de um grito de jogo em inglês, com a mesma pontuação, ou None."""
    miolo = frase.strip().rstrip(".!?… ")
    t = FEITAS.get(miolo.lower().replace("’", "'"))
    return t and t + frase.strip()[len(miolo):]
