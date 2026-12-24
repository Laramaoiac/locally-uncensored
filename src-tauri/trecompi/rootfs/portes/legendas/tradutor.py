"""Traduz frase por frase, sem internet: do inglês com o OPUS-MT, de outras línguas com o M2M100.

Os dois só traduzem direito uma frase por vez (com duas juntas, o OPUS-MT costuma comer uma), por isso quem
chama já entrega as frases separadas.
"""

import os

APELIDOS = {"jw": "jv", "yue": "zh", "nn": "no"}  # como o Whisper chama e como o M2M100 chama

# Gritos de jogo que o OPUS-MT leva ao pé da letra. Só valem quando a frase é exatamente esta.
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


class Tradutor:
    def __init__(self, pasta, de, para, tarefas=1, fios=1):
        import ctranslate2
        import sentencepiece
        self.m = ctranslate2.Translator(pasta, device="cpu", compute_type="int8", inter_threads=tarefas, intra_threads=fios)
        opus = os.path.exists(os.path.join(pasta, "source.spm"))
        entra, sai = ("source.spm", "target.spm") if opus else ("sentencepiece.bpe.model",) * 2
        self.entra = sentencepiece.SentencePieceProcessor(model_file=os.path.join(pasta, entra))
        self.sai = sentencepiece.SentencePieceProcessor(model_file=os.path.join(pasta, sai))
        # >>pob<< é o português do Brasil do OPUS-MT; no M2M100 a língua de saída é a primeira palavra da resposta.
        self.antes, self.resposta = (">>pob<<", None) if opus else (f"__{APELIDOS.get(de, de)}__", f"__{para}__")
        self.feitas = FEITAS if opus else {}

    def _lote(self, frases, **como):
        entrada = [[self.antes, *self.entra.encode(f, out_type=str)[:400], "</s>"] for f in frases]
        r = self.m.translate_batch(entrada, target_prefix=[[self.resposta]] * len(frases) if self.resposta else None, beam_size=5,
                                   max_batch_size=1024, batch_type="tokens", max_decoding_length=400, **como)
        return [self.sai.decode([p for p in x.hypotheses[0] if p != self.resposta]).strip() for x in r]

    def traduzir(self, frases, andou=lambda n: None):
        unicas = sorted({f for f in frases if any(c.isalpha() for c in f)}, key=len)
        feito = {}
        for i in range(0, len(unicas), 64):
            lote = unicas[i:i + 64]
            feito.update(zip(lote, self._lote(lote)))
            andou(min(len(unicas), i + 64))
        # Muito mais comprida que a original: o modelo entrou em laço.
        laco = [f for f, t in feito.items() if len(t) > 3 * len(f.encode()) + 40 or not t]
        for f, t in zip(laco, self._lote(laco, no_repeat_ngram_size=3) if laco else ()):
            feito[f] = t if t and len(t) <= 3 * len(f.encode()) + 40 else f
        return [self._feita(f) or (_maiuscula(feito[f], f) if f in feito else f) for f in frases]

    def _feita(self, frase):
        miolo = frase.strip().rstrip(".!?… ")
        t = self.feitas.get(miolo.lower().replace("’", "'"))
        return t and t + frase.strip()[len(miolo):]


def _maiuscula(t, original):
    return t[0].upper() + t[1:] if original[:1].isupper() and t[:1].islower() else t


def conhece(pasta, lingua):
    """O M2M100 da PASTA sabe esta língua?"""
    with open(os.path.join(pasta, "shared_vocabulary.json"), encoding="utf-8") as f:
        return f'"__{APELIDOS.get(lingua, lingua)}__"' in f.read()
