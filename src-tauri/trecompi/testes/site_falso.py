"""Um site de mentira com o que costuma quebrar uma cópia: python3 site_falso.py mostra os dois endereços e fica no ar.

Servidor A é o site; servidor B faz o papel do outro servidor (imagens, estilos e uma API). Tudo é inventado aqui."""

import base64
import gzip
import http.server
import json
import struct
import sys
import threading
import urllib.parse
import zlib


def png(r, g, b, n=8):
    def pedaco(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    linhas = b"".join(b"\0" + bytes((r, g, b)) * n for _ in range(n))
    return b"\x89PNG\r\n\x1a\n" + pedaco(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 2, 0, 0, 0)) + pedaco(b"IDAT", zlib.compress(linhas)) + pedaco(b"IEND", b"")


BASE = """<!doctype html><html lang="pt"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'self' 'unsafe-inline' data: {B} ws:">
<title>{titulo}</title><link rel="stylesheet" href="/css/base.css?v=7"><link rel="preconnect" href="{B}"><link rel="icon" sizes="192x192" href="/img/icone.png">
<script src="https://www.googletagmanager.com/gtag/js?id=G-1"></script></head><body><nav><a href="/">Início</a> <a href="/sobre">Sobre</a>
<a href="{A}/loja">Loja</a> <a href="/noticias.php?id=1">Notícias</a> <a href="/app">Aplicativo</a> <a href="https://outro.invalid/x">Fora</a>
<a href="/privado/a">Privado</a> <a href="/velho">Velho</a> <a href="/antigo.html">Antigo</a> <a href="/agenda?dia=1">Agenda</a> <a href="/sair?logout=1">Sair</a></nav>{corpo}</body></html>"""
APP = """<!doctype html><html><head><meta charset="utf-8"><title>App</title><base href="/"></head><body><div id="raiz"></div>
<script type="module">
import {mostrar} from './js/partes/mostrar.js?v=2';
const raiz = document.getElementById('raiz');
const j = async (u, o) => (await fetch(u, o)).json();
const itens = await j('/api/itens?pagina=1&_=' + Date.now());
const ola = await j('{A}/api/ola');
const gq = await j('/graphql', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({operationName: 'Precos', variables: {hora: Date.now()}, query: 'query Precos{a}'})});
const outra = await j('{B}/v1/estado', {method: 'POST', body: new URLSearchParams({a: 'á 1', b: '2'})});
const nao = await fetch('/api/nada');
const x = await new Promise(r => { const x = new XMLHttpRequest(); x.open('GET', '/api/xhr'); x.onload = () => r(x.getResponseHeader('X-Total-Count') + ':' + x.responseText + ':' + x.status); x.send(); });
raiz.innerHTML = '<h1>Aplicativo montado no aparelho</h1><p>' + mostrar(itens.nomes) + '</p><p>' + ola.frase + '</p><p>Preço ' + gq.data.preco + '</p><p>Estado ' + outra.estado +
  '</p><p>Situação ' + nao.status + '</p><p>Xhr ' + x + '</p><img id="cdn" src="{B}/foto?cor=azul&w=64"><a id="rota" href="/app/rota?x=1">rota</a>';
document.getElementById('rota').onclick = e => { e.preventDefault(); history.pushState({}, '', '{A}/app/rota?x=1'); raiz.append(' rota aberta em ' + location.pathname + location.search); };
</script></body></html>"""


def paginas(A, B):
    lista = "".join(f'<a href="/item/{i}">Produto {i}</a> ' for i in range(1, 30))
    return {
        "/": ("Casa de Teste", f"""<h1>Casa de Teste</h1><p>Bem-vindo à página inicial, feita só para conferir a cópia.</p><img src="img/logo.png" srcset="/img/w320.png 320w, /img/w480.png 480w,
/img/w640.png 640w, /img/w828.png 828w, /img/w1080.png 1080w, /img/w1200.png 1200w, /img/w1920.png 1920w, /img/w3840.png 3840w" sizes="100vw">
<img class="preguica" data-src="/img/tarde.png" width="8" height="8"><div style="background-image:url('{B}/fundo.png')">fundo</div><div id="cedo"></div>
<button role="tab" id="aba" aria-expanded="false">Aba</button><div id="painel" hidden></div><button id="comprar">Comprar</button>
<form action="/busca"><input name="q" type="search"></form><form method="post" action="/contato"><input name="nome"><button>Mandar recado</button></form>
<form method="post" action="/entrar"><input name="u"><input type="password" name="s"><button>Entrar</button></form><iframe src="/quadro"></iframe>
<div style="height:2500px"></div><p id="fim">fim</p>
<script>
document.getElementById('aba').onclick = function () {{ fetch('/api/aba').then(r => r.json()).then(d => {{ document.getElementById('painel').hidden = false; document.getElementById('painel').textContent = d.texto; }}); }};
document.getElementById('comprar').onclick = function () {{ fetch('/api/comprar', {{method: 'POST'}}); }};
new IntersectionObserver(function (l) {{ l.forEach(function (e) {{ if (e.isIntersecting && !window.foi) {{ window.foi = 1;
  document.querySelector('.preguica').src = document.querySelector('.preguica').dataset.src; var s = document.createElement('script'); s.src = '{B}/tarde.js?k=1'; document.body.append(s); }} }}); }}).observe(document.getElementById('fim'));
var i = new Image(); i.src = '{B}/foto?cor=verde&w=32'; document.getElementById('cedo').append(i);
document.getElementById('cedo').insertAdjacentHTML('beforeend', '<img id="ponto" src="{B}/foto?cor=verde&w=32">');
var ws = new WebSocket('ws' + '{A}'.slice(4) + '/vivo'); ws.onerror = function () {{ document.body.dataset.vivo = 'caiu'; }};
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(function () {{}});
</script>"""),
        "/sobre": ("Sobre", '<h1>Sobre a casa</h1><p>Esta página tem endereço sem barra no fim.</p><img src="img/logo.png"><a href="sobre/time">Time</a><p id="onde"></p><script>document.getElementById("onde").textContent = "estou em " + location.pathname; '
                   'fetch("api/ola").then(r => r.json()).then(d => document.body.append(d.frase));</script>'),
        "/sobre/time": ("Time", '<h1>O time</h1><p>Página de dentro.</p><img src="../img/logo.png"><a href="../sobre">volta</a>'),
        "/loja": ("Loja", f"<h1>Loja</h1><p>Vinte e nove produtos.</p>{lista}"),
        "/quadro": ("Quadro", "<p>Página dentro de outra.</p>"),
        "/novo": ("Novo", "<h1>Lugar novo</h1><p>Quem pede o velho vem parar aqui.</p>"),
        "/privado/a": ("Privado", "<h1>Privado</h1>"),
    }


def servidor(A=0, B=0, trabalhador=True):
    """Sobe os dois. Devolve (endereço A, endereço B, pedidos feitos, parar)."""
    feitos, enderecos = [], {}

    class Comum(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def manda(self, corpo, tipo="text/html; charset=utf-8", status=200, **cab):
            b = corpo.encode() if isinstance(corpo, str) else corpo
            if "gzip" in self.headers.get("Accept-Encoding", "") and tipo.startswith("text/") and len(b) > 300:
                b = gzip.compress(b)
                cab["Content-Encoding"] = "gzip"
            self.send_response(status)
            for k, v in {"Content-Type": tipo, "Content-Length": len(b), **{k.replace("_", "-"): v for k, v in cab.items()}}.items():
                self.send_header(k, str(v))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(b)

        def json(self, d, status=200, **cab):
            self.manda(json.dumps(d), "application/json", status, **cab)

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            corpo = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            feitos.append((self.lado, self.command, self.path, self.headers.get("User-Agent", ""), corpo))
            self.responde(u.path, dict(urllib.parse.parse_qsl(u.query)), corpo)
        do_POST = do_HEAD = do_GET

        def do_OPTIONS(self):
            self.manda("", "text/plain", 204, Access_Control_Allow_Origin="*", Access_Control_Allow_Headers="*", Access_Control_Allow_Methods="*")

    class SiteA(Comum):
        lado = "A"

        def responde(self, p, q, corpo):
            a, b = enderecos["A"], enderecos["B"]
            feitas = paginas(a, b)
            if p in feitas:
                return self.manda(BASE.replace("{titulo}", feitas[p][0]).replace("{corpo}", feitas[p][1]).replace("{A}", a).replace("{B}", b))
            if p.startswith("/item/"):
                n = p[6:]
                return self.manda(BASE.replace("{titulo}", f"Produto {n}").replace("{corpo}", f'<h1>Produto {n}</h1><p>Descrição do produto número {n}, com ação e coração.</p><img src="/miniatura.php?item={n}">')
                                  .replace("{A}", a).replace("{B}", b))
            if p == "/noticias.php":
                n = int(q.get("id", 1))
                return self.manda(BASE.replace("{titulo}", f"Notícia {n}").replace("{corpo}", f'<h1>Notícia {n}</h1><p>Texto da notícia {n}.</p><a href="noticias.php?id={n % 3 + 1}&amp;utm_source=menu">próxima</a>')
                                  .replace("{A}", a).replace("{B}", b))
            if p == "/agenda":
                n = int(q.get("dia", 1))
                return self.manda(f"<title>Dia {n}</title><h1>Dia {n}</h1>" + "".join(f'<a href="?dia={n + i}&ordem={i}">x</a>' for i in range(1, 9)))
            if p in ("/app", "/app/rota"):
                return self.manda(APP.replace("{A}", a).replace("{B}", b))
            if p == "/velho":
                return self.manda("", status=301, Location="/novo")
            if p == "/antigo.html":
                return self.manda('<html><head><meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1"><title>Página antiga</title></head><body background="img/logo.png"><h1>Ação à moda antiga</h1></body></html>'
                                  .encode("latin-1"), "text/html")
            if p.startswith("/img/") or p == "/miniatura.php":
                return self.manda(png(*(zlib.crc32(self.path.encode()) >> s & 255 for s in (0, 8, 16)), n=192 if "icone" in p else 8), "image/png")
            respostas = {"/api/itens": {"nomes": ["maçã", "pão", "café"]}, "/api/ola": {"frase": "Olá do servidor"}, "/api/aba": {"texto": "Conteúdo da aba"}}
            if p in respostas:
                return self.json(respostas[p])
            if p == "/api/xhr":
                return self.manda("texto do xhr", "text/plain", X_Total_Count=42)
            if p == "/api/nada":
                return self.json({"erro": "nada"}, 404)
            if p == "/graphql":
                return self.json({"data": {"preco": "R$ 12,50"}})
            if p == "/css/base.css":
                return self.manda(f'@import "extra.css"; @import url({b}/fontes?familia=Casa); body{{font-family:Casa,sans-serif;margin:8px}} h1{{background:url(../img/h1.png)}} nav{{background:url("{b}/fundo.png?x=1")}}', "text/css")
            if p == "/css/extra.css":
                return self.manda("p{color:#234}", "text/css")
            if p == "/js/partes/mostrar.js":
                return self.manda('import {junta} from "./junta.js";export const mostrar=l=>junta(l);', "text/javascript")
            if p == "/js/partes/junta.js":
                return self.manda('export const junta=l=>l.join(" e ");', "text/javascript")
            if p == "/sw.js":  # toma o lugar de todas as páginas: numa cópia, não pode entrar
                return self.manda("self.addEventListener('fetch', e => e.respondWith(new Response('do trabalhador')))" if trabalhador else "// nada", "text/javascript")
            if p == "/robots.txt":
                return self.manda("User-agent: *\nDisallow: /privado/\n", "text/plain")
            if p == "/sitemap.xml":
                return self.manda(f'<?xml version="1.0"?><urlset><url><loc>{a}/item/31</loc></url></urlset>', "application/xml")
            return self.manda("<h1>Não existe</h1>", status=404)

    class SiteB(Comum):
        lado = "B"

        def responde(self, p, q, corpo):
            livre = {"Access_Control_Allow_Origin": "*"}
            if p in ("/foto", "/fundo.png"):
                return self.manda(png(*{"azul": (0, 0, 255), "verde": (0, 160, 0)}.get(q.get("cor"), (200, 200, 220))), "image/png", **livre)
            if p == "/tarde.js":
                return self.manda("document.body.dataset.tarde = 'chegou'; document.getElementById('fim').textContent = 'fim com o programa de fora';", "text/javascript", **livre)
            if p == "/fontes":
                return self.manda(f'@font-face{{font-family:Casa;src:url({enderecos["B"]}/casa.woff2) format("woff2")}}', "text/css", **livre)
            if p == "/casa.woff2":
                return self.manda(base64.b64decode("d09GMgABAAAAAA=="), "font/woff2", **livre)
            if p == "/v1/estado":
                return self.json({"estado": "aberto " + dict(urllib.parse.parse_qsl(corpo)).get("a", "?")}, **livre)
            return self.manda("não", "text/plain", 404, **livre)

    pares = [("A", SiteA, A), ("B", SiteB, B)]
    vivos = []
    for nome, classe, porta in pares:
        s = http.server.ThreadingHTTPServer(("127.0.0.1", porta), classe)
        s.daemon_threads = True
        enderecos[nome] = f"http://{'127.0.0.1' if nome == 'A' else 'localhost'}:{s.server_port}"
        threading.Thread(target=s.serve_forever, daemon=True).start()
        vivos.append(s)

    def parar():
        for s in vivos:
            s.shutdown()
            s.server_close()
    return enderecos["A"], enderecos["B"], feitos, parar


if __name__ == "__main__":
    a, b, _, _ = servidor(*map(int, sys.argv[1:3]))
    print(a, b, flush=True)
    threading.Event().wait()
