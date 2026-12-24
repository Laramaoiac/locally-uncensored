"""Endereços, HTML e CSS de uma cópia de site: onde cada coisa fica no disco e o que muda dentro das páginas.

A cópia guarda os caminhos do original, então quase todo link continua valendo como está. Muda só o que apontaria para fora
(outro servidor, que vai para _fora/) ou para um arquivo que precisou de outro nome (endereço com ?pergunta, sem extensão)."""

import hashlib
import html
import json
import re
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

EXT = {"text/html": ".html", "application/xhtml+xml": ".html", "text/css": ".css", "text/javascript": ".js", "application/javascript": ".js",
       "application/x-javascript": ".js", "application/json": ".json", "application/ld+json": ".json", "application/manifest+json": ".webmanifest",
       "image/svg+xml": ".svg", "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp", "image/avif": ".avif",
       "image/x-icon": ".ico", "image/vnd.microsoft.icon": ".ico", "font/woff2": ".woff2", "font/woff": ".woff", "font/ttf": ".ttf", "font/otf": ".otf",
       "application/font-woff2": ".woff2", "application/font-woff": ".woff", "application/wasm": ".wasm", "application/pdf": ".pdf", "text/plain": ".txt",
       "text/xml": ".xml", "application/xml": ".xml", "application/rss+xml": ".xml", "text/vtt": ".vtt", "audio/mpeg": ".mp3", "audio/ogg": ".ogg",
       "audio/wav": ".wav", "audio/mp4": ".m4a", "video/mp4": ".mp4", "video/webm": ".webm", "application/vnd.apple.mpegurl": ".m3u8", "text/x-component": ".txt"}
# O servidor de quem hospeda decide o tipo pela extensão. Estes o navegador recusa com o tipo errado; os outros ele descobre sozinho.
EXIGENTES = {".html": (".html", ".htm", ".xhtml"), ".css": (".css",), ".js": (".js", ".mjs", ".cjs"), ".wasm": (".wasm",), ".svg": (".svg",)}
FORA = "_fora"
SEGURO = "/:@!$&'()*+,;=~-._%"
NA_PERGUNTA = SEGURO.replace("'", "") + "?[]{}|^`\\"        # o que o navegador também deixa como está
PROGRAMAS = {".php", ".php5", ".phtml", ".asp", ".aspx", ".ashx", ".jsp", ".jspx", ".do", ".action", ".cgi", ".pl", ".cfm", ".py", ".rb", ".axd"}
RASTREIO = re.compile(
    r"(^|\.)(google-analytics\.com|googletagmanager\.com|googletagservices\.com|googlesyndication\.com|doubleclick\.net|googleadservices\.com|adservice\.google\.[a-z.]+|"
    r"connect\.facebook\.net|hotjar\.(com|io)|clarity\.ms|segment\.(com|io)|mixpanel\.com|amplitude\.com|fullstory\.com|scorecardresearch\.com|quantserve\.com|"
    r"taboola\.com|outbrain\.com|criteo\.(com|net)|adnxs\.com|amazon-adsystem\.com|nr-data\.net|newrelic\.com|bat\.bing\.com|mc\.yandex\.ru|analytics\.tiktok\.com|"
    r"px\.ads\.linkedin\.com|snap\.licdn\.com|ads-twitter\.com|cloudflareinsights\.com|plausible\.io|matomo\.cloud|sentry\.io|sentry-cdn\.com|bugsnag\.com|"
    r"datadoghq-browser-agent\.com|browser-intake-datadoghq\.com|statcounter\.com|chartbeat\.(com|net)|optimizely\.com|onesignal\.com|pubmatic\.com|rubiconproject\.com)$", re.I)
TAG = re.compile(r"<!--.*?(?:-->|\Z)|<(/?)([a-zA-Z][^\s/>]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*)>", re.S)
ATR = re.compile(r"""([^\s=/>"']+)(?:(\s*=\s*)("[^"]*"|'[^']*'|[^\s>]+))?""")
CRUS = {"script", "style", "textarea", "title", "xmp"}
CSS_URL = re.compile(r"""/\*.*?\*/|(@import\s+)(["'])([^"'\n]+)\2|\burl\(\s*(?:(["'])(.*?)\4|([^)"'\s]+))\s*\)""", re.S | re.I)
IMPORTA = re.compile(r"""((?:\bfrom|\bimport)\s*\(?\s*)(["'])((?:https?:)?/[^"'\n]*|\.{1,2}/[^"'\n]*)\2""")
# Atributo de cada etiqueta que traz endereço, e o que ele é.
ONDE = {"a": {"href": "pagina"}, "area": {"href": "pagina"}, "link": {"href": "link"}, "script": {"src": "script"}, "img": {"src": "imagem"},
        "source": {"src": "midia"}, "video": {"src": "midia", "poster": "imagem"}, "audio": {"src": "midia"}, "track": {"src": "midia"},
        "iframe": {"src": "quadro"}, "frame": {"src": "quadro"}, "embed": {"src": "midia"}, "object": {"data": "midia"}, "input": {"src": "imagem"},
        "form": {"action": "envio"}, "button": {"formaction": "envio"}, "body": {"background": "imagem"}, "table": {"background": "imagem"}, "td": {"background": "imagem"},
        "use": {"href": "imagem", "xlink:href": "imagem"}, "image": {"href": "imagem", "xlink:href": "imagem"}, "base": {"href": "base"}}
RECURSO_LINK = re.compile(r"\b(stylesheet|icon|apple-touch-icon(-precomposed)?|mask-icon|manifest|preload|prefetch|modulepreload|apple-touch-startup-image)\b", re.I)
PREGUICA = re.compile(r"data-(\w+-)*(src|srcset|original|lazy|bg|background|background-image|image|img|poster|full|large)$")
IMAGEM = re.compile(r"^(https?:)?/?[^\s\"'{}<>]*\.(png|jpe?g|webp|avif|gif|svg)(\?[^\s]*)?$", re.I)
SOLTO = re.compile(r"""(?:https?:)?\\?/\\?/[\w.-]+\.[a-z]{2,}\\?/[^\s"'<>()\\]*(?:\\/[^\s"'<>()\\]*)*\.(?:png|jpe?g|webp|avif|gif|svg|woff2?|mp4|webm|mp3|css|js|json)(?=["'\\?\s)&])""", re.I)
PAGINA_LINK = re.compile(r"\b(alternate|canonical|next|prev|search|amphtml)\b", re.I)


def norma(url, base=None):
    """O endereço completo e sem o #pedaço, ou None se não for de internet."""
    try:
        u = urlsplit(urljoin(base, url.strip()) if base else url.strip())
        porta = u.port
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.hostname:
        return None
    try:
        host = u.hostname.encode("idna").decode() if not u.hostname.isascii() else u.hostname
    except UnicodeError:
        return None
    if porta and porta != {"http": 80, "https": 443}[u.scheme]:
        host += f":{porta}"
    return urlunsplit((u.scheme, host, quote(u.path or "/", safe=SEGURO + "[]|"), quote(u.query, safe=NA_PERGUNTA), ""))


def tipo_de(cabecalho):
    return (cabecalho or "").split(";")[0].strip().lower()


def resumo(t, n=8):
    return hashlib.sha256(t if isinstance(t, bytes) else t.encode()).hexdigest()[:n]


def extensao(nome):
    m = re.search(r"\.[a-zA-Z0-9]{1,11}$", nome.rsplit("/", 1)[-1])
    return m[0].lower() if m else ""


class Item:
    """Uma resposta guardada: o endereço que a pediu e o arquivo em que está."""
    __slots__ = ("url", "arquivo", "tipo", "status", "cab", "pedido", "nome")

    def __init__(self, url, arquivo, tipo, status=200, cab=None, pedido="", nome=""):
        self.url, self.arquivo, self.tipo, self.status, self.cab, self.pedido, self.nome = url, arquivo, tipo, status, cab or {}, pedido, nome

    @property
    def pagina(self):
        return EXT.get(self.tipo) == ".html" and not self.pedido


class Mapa:
    """De endereço para arquivo. CASAS são os nomes do próprio site (com e sem www)."""

    def __init__(self, inicio):
        self.inicio = inicio
        self.casas, self.itens, self.donos, self.pastas, self.desvios = [], {}, {}, set(), {}
        self.casa(inicio)

    def casa(self, url):
        h = urlsplit(url).netloc
        irmao = h[4:] if h.startswith("www.") else "www." + h
        for x in (h, irmao):
            if x not in self.casas:
                self.casas.append(x)

    def meu(self, url):
        return urlsplit(url).netloc in self.casas

    def chave(self, url):
        """Http ou https, com ou sem www: é a mesma coisa."""
        u = urlsplit(url)
        return (u.path + ("?" + u.query if u.query else "")) if u.netloc in self.casas else f"//{u.netloc}{u.path}" + ("?" + u.query if u.query else "")

    def esta(self, url, pedido=""):
        c = self.chave(url)
        return self.itens.get(pedido + c) or (self.itens.get(self.desvios[c]) if not pedido and c in self.desvios else None)

    def natural(self, url, pagina):
        """O arquivo que um servidor de arquivos comum entregaria por este endereço, sem nada mudar no link."""
        u = urlsplit(url)
        p = re.sub(r"/{2,}", "/", unquote(u.path, errors="replace")).lstrip("/")
        if u.netloc not in self.casas:
            p = f"{FORA}/{u.netloc.replace(':', '_')}/{p}"
        if p.endswith("/") or not p:
            return p + "index.html"
        return p + "/index.html" if pagina and extensao(p) not in EXIGENTES[".html"] else p

    def arquivo(self, url, tipo, pedido=""):
        """Um caminho só deste endereço, que funcione em qualquer sistema de arquivos."""
        u, ext = urlsplit(url), EXT.get(tipo, "")
        pagina = ext == ".html" and not pedido
        natural = self.natural(url, pagina)
        partes = []
        for x in natural.split("/"):
            y = re.sub(r'[\x00-\x1f<>:"|?*\\]', "_", x)
            y = "_" if y in (".", "..", "") else y.rstrip(". ") or "_"
            partes.append(y if len(y.encode()) < 150 else resumo(x) + extensao(y))
        p = "/".join(partes)
        if pagina and u.query:
            p = p[:-len(p.rsplit("/", 1)[-1])] + ("" if p.endswith("/index.html") or p == "index.html" else p.rsplit("/", 1)[-1] + "/") + f"_q{resumo(u.query)}/index.html"
        elif not pagina and ext and (extensao(p) not in EXIGENTES[ext] if ext in EXIGENTES else not extensao(p) or extensao(p) in PROGRAMAS):
            p += ("__" + resumo(pedido + u.query) if u.query or pedido else "") + ext
        dono = self.donos.get(p.lower())
        if (dono is not None and dono != (pedido, self.chave(url))) or p.lower() in self.pastas or any(
                "/".join(partes[:i]).lower() in self.donos for i in range(1, len(partes))):
            e = extensao(p)
            p = f"{p[:len(p) - len(e)] if e else p}__{resumo(pedido + url)}{e}"
            partes = p.split("/")
            for i in range(1, len(partes)):         # uma pasta com o nome de um arquivo que já existe
                if "/".join(partes[:i]).lower() in self.donos:
                    partes[i - 1] += "_"
            p = "/".join(partes)
        self.donos[p.lower()] = (pedido, self.chave(url))
        partes = p.split("/")
        self.pastas.update("/".join(partes[:i]).lower() for i in range(1, len(partes)))
        return p

    def guardar(self, url, tipo, status=200, cab=None, pedido="", final=None, nome=""):
        """O item deste endereço, novo ou o que já havia."""
        final = final or url
        ja = self.esta(final, pedido)
        if not ja:
            ja = self.itens[pedido + self.chave(final)] = Item(final, self.arquivo(final, tipo, pedido), tipo, status, cab, pedido, nome)
        if not pedido and self.chave(url) != self.chave(final):
            self.desvios[self.chave(url)] = self.chave(final)
        return ja

    def endereco(self, item):
        """O link para o item dentro da cópia."""
        p = item.arquivo
        if p == "index.html" or p.endswith("/index.html"):
            p = p[:-len("index.html")]
        return "/" + quote(p, safe=SEGURO.replace("%", ""))

    def novo(self, url):
        """Como a cópia chama URL, a partir da raiz dela; None se é de outro lugar e não veio: continua apontando para lá."""
        item = self.esta(url)
        if item:
            certo = self.endereco(item)
            if self.meu(url) and "/" + quote(self.natural(url, item.pagina), safe=SEGURO.replace("%", "")) == "/" + quote(item.arquivo, safe=SEGURO.replace("%", "")):
                u = urlsplit(url)
                certo = u.path + ("?" + u.query if u.query and not item.pagina else "")
            return certo
        u = urlsplit(url)
        return u.path + ("?" + u.query if u.query else "") if self.meu(url) else None

    def tabela(self):
        """O que a ponte precisa saber: só o que não está onde o endereço diz, e as respostas de programa."""
        r = {}
        for c, i in self.itens.items():
            if i.pedido or i.status != 200 or i.cab or not self.meu(i.url) or i.arquivo != self.natural(i.url, i.pagina):
                r[c] = [self.endereco(i), i.status, i.cab or None] + (i.nome.split("|") if i.nome else [])
        for de, para in self.desvios.items():
            if para in self.itens and de not in r:
                r[de] = [self.endereco(self.itens[para]), 200, None]
        return r


def candidatos(srcset):
    """[(endereço, medida)] de um srcset; o endereço pode ter vírgula dentro."""
    r, i = [], 0
    while i < len(srcset):
        m = re.compile(r"[\s,]*(\S+)").match(srcset, i)
        if not m:
            break
        u, medida, i = m[1], "", m.end()
        if u.endswith(","):
            u = u.rstrip(",")
        else:
            v = srcset.find(",", i)
            fim = len(srcset) if v < 0 else v
            medida, i = srcset[i:fim].strip(), fim + 1
        if u:
            r.append((u, medida))
    return r


def escolher(srcset, larguras=(480, 828, 1200, 1920)):
    """Os endereços de um srcset que valem a pena trazer: a versão mais perto de cada largura de tela, não as vinte que o site oferece."""
    c = candidatos(srcset)
    com = [(int(m[:-1]), u) for u, m in c if re.fullmatch(r"\d+w", m)]
    if len(com) <= len(larguras):
        return [u for u, _ in c]
    return list(dict.fromkeys(min(com, key=lambda x: (x[0] < alvo * 0.8, abs(x[0] - alvo)))[1] for alvo in larguras))


def varrer_css(t, func):
    """Passa por func(endereço, "estilo" ou "recurso") cada endereço do CSS; o que ela devolver entra no lugar."""
    def um(m):
        if m[1]:
            n = func(m[3], "estilo")
            return m[0] if n is None else f"{m[1]}{m[2]}{n}{m[2]}"
        u = m[5] if m[5] is not None else m[6]
        if not u or u.startswith(("data:", "#", "blob:", "about:")):
            return m[0]
        antes = t[max(0, m.start() - 40):m.start()]
        n = func(re.sub(r"\\([^0-9a-fA-F])", r"\1", u), "estilo" if re.search(r"@import\s*$", antes, re.I) else "recurso")
        return m[0] if n is None else 'url("' + n.replace('"', "%22") + '")' if m[4] != "'" else f"url('{n.replace(chr(39), '%27')}')"
    return CSS_URL.sub(um, t)


def varrer_js(t, func):
    def um(m):
        n = func(m[3], "script")
        return m[0] if n is None else f"{m[1]}{m[2]}{n}{m[2]}"
    return IMPORTA.sub(um, t)


def varrer_html(t, func):
    """Passa por func(endereço, papel, etiqueta) cada endereço da página. Só o valor trocado muda; o resto fica letra por letra.

    func devolve o endereço novo, None (fica como está) ou False (o atributo sai). A base dos endereços é problema de quem chama."""
    fora, pos = [], 0
    while True:
        m = TAG.search(t, pos)
        if not m:
            fora.append(t[pos:])
            return "".join(fora)
        fora.append(t[pos:m.start()])
        pos = m.end()
        if not m[2] or m[1]:
            fora.append(m[0])
            continue
        nome = m[2].lower()
        novo, tipo = _etiqueta(m, nome, func)
        fora.append(novo)
        if nome in CRUS and not m[0].endswith("/>"):
            f = re.compile(rf"</{nome}(?=[\s/>])", re.I).search(t, pos)
            fim = f.start() if f else len(t)
            dentro, pos = t[pos:fim], fim
            if nome == "style":
                dentro = varrer_css(dentro, lambda u, p: func(u, p, "style"))
            elif nome == "script" and tipo == "importmap":
                dentro = _importmap(dentro, func)
            elif nome == "script" and tipo == "module":
                dentro = varrer_js(dentro, lambda u, p: func(u, p, "import"))
            fora.append(dentro)


def _importmap(t, func):
    try:
        d = json.loads(t)
        for grupo in [d.get("imports", {}), *d.get("scopes", {}).values()]:
            for k, v in grupo.items():
                n = func(v, "script", "import") if isinstance(v, str) and re.match(r"(https?:)?/|\.", v) else None
                grupo[k] = n if n else v
        return json.dumps(d, ensure_ascii=False)
    except (ValueError, AttributeError):
        return t


def _lista(v, func, nome):
    """O srcset só com as versões que vieram, ou None se não há o que mudar."""
    func(v, "lista", nome)
    troca = [(u, func(u, "da_lista", nome), m) for u, m in candidatos(v)]
    fica = [f"{n or u} {m}".strip() for u, n, m in troca if n is not False]
    return ", ".join(fica) if fica and any(n is not None for _, n, _ in troca) else None


def atributos(miolo):
    return {a[1].lower(): html.unescape(a[3].strip("\"'")) if a[3] else "" for a in ATR.finditer(miolo)}


def _etiqueta(m, nome, func):
    miolo, at = m[3], atributos(m[3])
    tipo = at.get("type", "").strip().lower()
    onde = ONDE.get(nome, {})
    if nome == "meta":
        eq = at.get("http-equiv", "").lower()
        if eq in ("content-security-policy", "content-security-policy-report-only", "x-frame-options"):
            return "", tipo                          # valia para o servidor de lá: aqui só barraria a própria cópia
        if eq == "refresh":
            r = re.search(r"url\s*=\s*['\"]?([^'\"]+)", at.get("content", ""), re.I)
            n = func(r[1], "pagina", nome) if r else None
            return (m[0].replace(html.escape(r[1]), html.escape(n)).replace(r[1], html.escape(n)) if n else m[0]), tipo
        return m[0], tipo
    papel_link = None
    if nome == "link":
        rel = at.get("rel", "")
        if re.search(r"\b(preconnect|dns-prefetch)\b", rel, re.I):
            return "", tipo
        papel_link = ("estilo" if re.search(r"\bstylesheet\b", rel, re.I) or at.get("as") == "style" else "recurso") if RECURSO_LINK.search(rel) else \
            "outra" if PAGINA_LINK.search(rel) else None

    def um(a):
        k, valor = a[1].lower(), a[3]
        if k == "integrity" and nome in ("script", "link") or k == "ping":
            return ""
        if valor is None:
            return a[0]
        aspas = valor[0] if valor[0] in "\"'" else ""
        v = html.unescape(valor[1:-1] if aspas else valor)
        novo = None
        if k in ("srcset", "imagesrcset"):
            novo = _lista(v, func, nome)
        elif k == "style":
            x = varrer_css(v, lambda u, p: func(u, p, "style"))
            novo = x if x != v else None
        elif PREGUICA.match(k) and IMAGEM.search(v.split(",")[0].split(" ")[0]):
            novo = _lista(v, func, nome) if "srcset" in k else func(v, "imagem", nome) or None
        elif k in onde:
            papel = papel_link if nome == "link" else onde[k]
            if papel and papel != "outra" and v.strip() and not re.match(r"\s*(#|data:|blob:|javascript:|mailto:|tel:|about:)", v, re.I):
                novo = func(v, papel, nome)
        if novo is None:
            return a[0]
        if novo is False:
            return ""
        return f"{a[1]}{a[2]}{aspas or chr(34)}{html.escape(novo, quote=False).replace(aspas or chr(34), '&quot;' if aspas != chr(39) else '&#39;')}{aspas or chr(34)}"
    return f"<{m[2]}{ATR.sub(um, miolo)}>", tipo


def ler_html(corpo, cabecalho=""):
    """O texto da página, na língua em que ela foi escrita."""
    m = re.search(r"charset\s*=\s*[\"']?([\w.:-]+)", cabecalho or "", re.I)
    c = m[1] if m else None
    if corpo.startswith(b"\xef\xbb\xbf"):
        c = "utf-8-sig"
    if not c:
        m = re.search(rb"<meta[^>]+charset\s*=\s*[\"']?\s*([\w.:-]+)", corpo[:4096], re.I)
        c = m[1].decode() if m else None
    for x in (c, "utf-8", "cp1252"):
        try:
            return corpo.decode(x or "utf-8")
        except (LookupError, UnicodeDecodeError):
            continue
    return corpo.decode("utf-8", "replace")


def gravar_html(t, extra):
    """A página em UTF-8, com EXTRA logo no começo do <head>."""
    t = re.sub(r"(<meta[^>]+charset\s*=\s*[\"']?\s*)([\w.:-]+)", lambda m: m[1] + "utf-8", t, count=1, flags=re.I)
    if not re.search(r"<meta[^>]+charset\s*=", t[:8192], re.I):
        extra = '<meta charset="utf-8">' + extra
    m = re.search(r"<head(?=[\s>])[^>]*>", t, re.I) or re.search(r"<html(?=[\s>])[^>]*>", t, re.I) or re.search(r"<!doctype[^>]*>", t, re.I)
    i = m.end() if m else 0
    return (t[:i] + extra + t[i:]).encode("utf-8", "surrogateescape" if "\udc80" in t else "replace")


def texto_de(t):
    """Só o que se lê na página, para comparar e para a busca."""
    t = re.sub(r"<!--.*?-->|<(script|style|noscript|template|svg|head)\b.*?</\1\s*>", " ", t, flags=re.S | re.I)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", t))).strip()


def titulo_de(t):
    m = re.search(r"<title[^>]*>(.*?)</title", t, re.S | re.I)
    return re.sub(r"\s+", " ", html.unescape(m[1])).strip() if m else ""


def soltos(t, limite=200):
    """Endereços completos de imagens e arquivos escritos dentro dos programas e dados da página."""
    r = dict.fromkeys(m[0].replace("\\/", "/") for m in SOLTO.finditer(t))
    return list(r)[:limite]


def varrer_m3u8(t, func):
    """Uma lista de vídeo em pedaços: cada linha sem # é um endereço, e algumas com # trazem URI="..."."""
    def linha(x):
        if not x.strip():
            return x
        if x.startswith("#"):
            return re.sub(r'URI="([^"]+)"', lambda m: f'URI="{func(m[1], "recurso") or m[1]}"', x)
        return func(x.strip(), "recurso") or x
    return "\n".join(linha(x) for x in t.replace("\r", "").split("\n"))


def soma(t):
    """O resumo de um envio, com a mesma conta da ponte.js."""
    b = t.encode("utf-16-le", "surrogatepass")
    a, c = 0x811C9DC5, 0x9DC5 ^ (len(b) // 2)
    for i in range(0, len(b), 2):
        x = b[i] | b[i + 1] << 8
        a, c = (a ^ x) * 16777619 & 0xFFFFFFFF, (c ^ x) * 2246822519 & 0xFFFFFFFF
    return f"{a:08x}{c:08x}"
