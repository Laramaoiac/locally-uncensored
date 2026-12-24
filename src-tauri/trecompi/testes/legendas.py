"""O que o legendar faz sem modelo nenhum: baixar, conferir, dividir as frases no tempo e dar nome às saídas.

uso: python3 -I legendas.py      (o rodar.py também roda isto, com o filtro "legendas")
"""

import collections
import hashlib
import http.server
import json
import os
import random
import shutil
import sys
import tempfile
import threading
import time

AQUI = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(AQUI), "rootfs", "portes", "legendas"))
import falas  # noqa: E402
import legendar  # noqa: E402
import modelos  # noqa: E402

Palavra = collections.namedtuple("Palavra", "de ate texto chance")
CONTEUDO = {"model.bin": random.Random(3).randbytes(3_000_000), "config.json": b"{}", "vocabulary.json": b'["a"]'}


def sha(b):
    return hashlib.sha256(b).hexdigest()


class Hub(http.server.BaseHTTPRequestHandler):
    """Um Hugging Face de mentira. MODO: "corta" a conexão a cada 1 MB, "estraga" o primeiro model.bin, ou se comporta."""

    protocol_version = "HTTP/1.1"
    modo, pedidos, estragou = "ok", [], False

    def log_message(self, *_):
        pass

    def responde(self, codigo, corpo, so=None):
        self.send_response(codigo)
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo[:so])
        if so and so < len(corpo):
            self.wfile.flush()
            self.connection.close()

    def do_GET(self):  # noqa: N802
        faixa = self.headers.get("Range")
        Hub.pedidos.append((self.path, faixa))
        if self.path.startswith("/api/"):
            if "sumiu" in self.path:
                return self.responde(404, b"")
            if "/tree/" not in self.path:
                return self.responde(200, b'{"sha": "abc123"}')
            lista = [{"path": n, "size": len(b), "oid": hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest(), **({"lfs": {"oid": sha(b)}} if n == "model.bin" else {})}
                     for n, b in CONTEUDO.items() if not ("torto" in self.path and n == "model.bin")]
            return self.responde(200, json.dumps(lista).encode())
        nome = self.path.split("/")[-1]
        b = CONTEUDO[nome][int(faixa.split("=")[1].rstrip("-")) if faixa else 0:]
        if nome == "model.bin" and Hub.modo == "estraga" and not Hub.estragou:
            Hub.estragou, b = True, bytes(len(b))
        self.responde(206 if faixa else 200, b, 1_000_000 if nome == "model.bin" and Hub.modo == "corta" else None)


def modelo(nome):
    return modelos.Modelo(nome, nome, "prova", "MIT", modelos._arquivos("a/b@r1", *[(n, len(b), sha(b)) for n, b in CONTEUDO.items()]))


def igual(pasta):
    for n, b in CONTEUDO.items():
        with open(os.path.join(pasta, n), "rb") as f:
            assert f.read() == b, n


def recusa(texto, f, *a):
    try:
        f(*a)
    except modelos.Erro as x:
        assert texto in str(x), f"disse {str(x)!r}, sem {texto!r}"
    else:
        raise AssertionError(f"devia recusar: {texto}")


def baixar():
    """Conexão que cai, arquivo que chega estragado, modelo de fora do catálogo, falta de espaço, falta de internet."""
    calado = lambda *_: None  # noqa: E731
    servidor = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hub)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    pasta, antes = tempfile.mkdtemp(), (modelos.HUB, modelos.time, os.environ.get("LEGENDAR_MODELOS"), os.environ.get("no_proxy"))
    modelos.HUB, modelos.time = f"http://127.0.0.1:{servidor.server_port}", type("SemEspera", (), {"sleep": calado, "monotonic": time.monotonic})
    os.environ.update(LEGENDAR_MODELOS=pasta, no_proxy="127.0.0.1")
    livre = shutil.disk_usage
    try:
        Hub.modo = "corta"
        igual(modelos.baixar(modelo("um"), calado))
        faixas = [r for p, r in Hub.pedidos if p.endswith("model.bin")]
        assert faixas == [None, "bytes=1000000-", "bytes=2000000-"], faixas
        n = len(Hub.pedidos)
        modelos.baixar(modelo("um"), calado)
        assert len(Hub.pedidos) == n, "baixou de novo o que já estava aqui"
        Hub.modo = "estraga"
        p = modelos.baixar(modelo("dois"), calado)
        igual(p)
        assert Hub.estragou
        with open(os.path.join(p, "model.bin"), "ab") as f:
            f.write(b"x")
        assert [a.nome for a in modelos.falta(modelo("dois"))] == ["model.bin"]
        Hub.modo = "ok"
        fora = modelos.achar("dono/nome")
        igual(modelos.baixar(fora, calado))
        n = len(Hub.pedidos)
        assert modelos.achar("dono/nome") == fora and not modelos.falta(fora) and len(Hub.pedidos) == n
        assert [m["nome"] for m in modelos.listar() if m["estado"] == "baixado"] == ["dono/nome"]
        recusa("não abre", modelos.achar, "dono/sumiu")
        recusa("formato do CTranslate2", modelos.achar, "dono/torto")
        for ruim in ("../x", "a/b/c", "x"):
            recusa("não é um modelo", modelos.achar, ruim)
        modelos.shutil.disk_usage = lambda _: type("Disco", (), {"free": 1000})
        recusa("só há", modelos.baixar, modelo("tres"), calado)
        modelos.shutil.disk_usage = livre
        servidor.shutdown()
        servidor.server_close()
        recusa("tentar de novo com internet", modelos.baixar, modelo("tres"), calado)
        assert modelos.apagar("dono/nome") >= sum(map(len, CONTEUDO.values()))
    finally:
        modelos.shutil.disk_usage = livre
        modelos.HUB, modelos.time = antes[:2]
        for nome, valor in zip(("LEGENDAR_MODELOS", "no_proxy"), antes[2:]):
            os.environ.pop(nome, None) if valor is None else os.environ.update({nome: valor})
        shutil.rmtree(pasta)


def dita(texto, pausas=None, passo=0.3):
    """TEXTO dito a uma palavra a cada PASSO segundos, com PAUSAS {palavra: segundos} antes de algumas."""
    r, t = [], 0.0
    for i, w in enumerate(texto.split()):
        t += (pausas or {}).get(i, 0)
        r.append(Palavra(t, t + passo * 0.9, " " + w, 1.0))
        t += passo
    return r


def dividir():
    """Cada frase na sua legenda; a comprida cortada onde a fala respira; nada fora de ordem nem rápido demais de ler."""
    fs = [falas.junta(f) for f in falas.frases(dita("Hello there, Mr. Smith. How are you... doing today? I'm fine. Yes", {11: 4}))]
    assert fs == ["Hello there, Mr. Smith.", "How are you... doing today?", "I'm fine.", "Yes"], fs
    # Quem fala devagar para no meio da frase: ela continua uma só para o tradutor.
    assert len(falas.frases(dita("Can you show me the way?", {1: 2, 5: 1.5}))) == 1
    sem_fim = falas.frases(dita(" ".join(["word"] * 30 + ["comma,"] + ["more"] * 40)))
    assert [len(f) for f in sem_fim] == [31, 40], [len(f) for f in sem_fim]
    # Uma palavra não dura 15 segundos: o que sobra é pausa.
    ps = [Palavra(0, 0.4, " Thanks", 1), Palavra(0.4, 16, " you,", 1), Palavra(16, 16.5, " Bill.", 1)]
    assert [falas.junta(f) for f in falas.frases(ps)] == ["Thanks you,", "Bill."]
    pt = "Digo, geralmente você associa isso ao oceano, mas neste caso acho que eles falam de um aterro na cidade, e também há peixe lá."
    en = "I mean, usually you associate that with the ocean, but in this case I think they mean some landfill in the city, and there's fish there"
    ls = falas.legendas(dita(en, {9: 0.6}), pt)
    assert " ".join(t for *_, t in ls) == pt and all(len(t) <= falas.CABE for *_, t in ls), ls
    assert ls[0][2].endswith("oceano,"), ls
    prontas = falas.arrumar([*ls, [30, 30.2, "Vá pegá-los!"], [30.3, 30.6, "Agora!"], [40, 40.1, "Oi."]], 40.2)
    assert all(a[1] <= b[0] for a, b in zip(prontas, prontas[1:])) and prontas[-1][1] - prontas[-1][0] >= 1 and prontas[-2][2] == "Vá pegá-los! Agora!", prontas
    ja = "お前が探している剣は北の洞窟にあるから気をつけて行けよ敵が来るわ助けてくれてありがとうもう時間がない急ごうそうしよう"
    ps = [Palavra(i * 0.2, i * 0.2 + 0.18, c, 1) for i, c in enumerate(ja)]
    ls = falas.legendas(ps, falas.junta(ps), "ja")
    assert "".join(t for *_, t in ls) == ja and all(len(t) <= falas.CABE // 2 for *_, t in ls), ls


def nomear():
    """Cada som com o seu nome, contado da pasta que têm em comum; código TypeScript não é vídeo."""
    with tempfile.TemporaryDirectory() as d:
        for n, b in {"jogo/voz/a.ogg": b"1", "jogo/voz/a.wav": b"2", "jogo/som/a.ogg": b"3", "jogo/tela.ts": b"export {}\n", "jogo/cena.ts": b"G" + b"\0" * 187,
                     "jogo/pronto.legendado.mp4": b"4", "solto.mp3": b"5"}.items():
            os.makedirs(os.path.dirname(os.path.join(d, n)), exist_ok=True)
            with open(os.path.join(d, n), "wb") as f:
                f.write(b)
        lista, base = legendar.coletar([os.path.join(d, "jogo"), os.path.join(d, "solto.mp3")])
        assert base == d and [n for _, n in lista] == ["jogo/cena.ts", "jogo/som/a.ogg", "jogo/voz/a.ogg", "jogo/voz/a.wav", "solto.mp3"], lista
        nomes = legendar.nomes_de_saida(lista)
        assert sorted(nomes.values()) == ["jogo/cena", "jogo/som/a", "jogo/voz/a.ogg", "jogo/voz/a.wav", "solto"], nomes
        fora = os.path.join(d, "lista.json")
        with open(fora, "w", encoding="utf-8") as f:
            json.dump([[os.path.join(d, "solto.mp3"), "../solto"]], f)
        recusa("sairia da pasta", legendar.da_lista, fora)
        recusa("não achei", legendar.coletar, [os.path.join(d, "nada")])


def tudo():
    """[(nome, estado, porquê, segundos)], como os outros testes do rodar.py."""
    r = []
    for f in (baixar, dividir, nomear):
        t0 = time.time()
        try:
            f()
            r.append((f"legendas {f.__name__}", "ok", "", time.time() - t0))
        except Exception as x:
            r.append((f"legendas {f.__name__}", "ERRO", f"{type(x).__name__} {x}", time.time() - t0))
    return r


if __name__ == "__main__":
    feitos = tudo()
    for nome, estado, porque, t in feitos:
        print(f"{estado:<7}{nome:<24}{t:5.1f}s  {porque}")
    sys.exit(any(x[1] != "ok" for x in feitos))
