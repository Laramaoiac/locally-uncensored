"""O cérebro da bancada: redes neurais pequenas que decidem no próprio celular.

Nada aqui usa internet, API ou modelo de linguagem. São três partes:

  o olho     olha os bytes de um arquivo e diz o que há nele (código ARM64,
             textura, som cru, script, dado comprimido, dado cifrado...).
             Serve quando o cabeçalho não diz o que é.
  o médico   lê o log de uma ferramenta que falhou e diz a causa.
  a decisão  neurônios que escolhem a rota e o conserto. Já nascem com uma
             opinião e mudam de ideia com o que dá certo ou errado aqui: é a
             parte que aprende com o uso.

O olho e o médico são treinados antes (cerebro/treinar.py) e vêm prontos em
cerebro.pesos. Sem esse arquivo o motor continua funcionando, na ordem fixa.
O que a decisão aprende fica numa memória no aparelho (memoria.json), só com
números: nenhum nome de arquivo nem conteúdo.
"""

import array
import collections
import hashlib
import json
import math
import os
import re
import struct
import sys
import time
import zlib

AQUI = os.path.dirname(os.path.realpath(__file__))
PESOS = os.path.join(AQUI, "cerebro.pesos")
MAGIA = b"TRCEREBRO1\n"

# ─── o que o olho enxerga ───────────────────────────────────────────────────

BIGRAMAS, POSICAO, PALAVRAS, MEDIDAS = 1024, 512, 1024, 32
N_OLHO = 256 + BIGRAMAS + POSICAO + PALAVRAS + MEDIDAS
JANELA = 8192

CLASSES = {
    "codigo_arm64": "código de máquina ARM64", "codigo_arm32": "código de máquina ARM de 32 bits",
    "codigo_x64": "código de máquina x86-64", "codigo_x86": "código de máquina x86",
    "codigo_net": "programa .NET", "codigo_java": "classe Java", "codigo_dex": "código Android (DEX)",
    "codigo_pyc": "Python compilado", "codigo_wasm": "WebAssembly",
    "codigo_swf": "ActionScript compilado", "denso": "dado comprimido ou cifrado",
    "xor": "dado embaralhado com chave curta (XOR)",
    "pcm16": "som cru de 16 bits", "pcm8": "som cru de 8 bits", "imagem_crua": "imagem sem compressão",
    "textura": "textura de placa de vídeo (DXT/ETC/ASTC)", "malha": "números de ponto flutuante (modelos 3D)",
    "tabela": "tabela de números inteiros", "fonte": "fonte de letras",
    "banco": "banco de dados SQLite", "protobuf": "dados em protobuf", "xml_android": "XML binário do Android",
    "textos": "lista de textos em binário", "vazio": "zeros ou preenchimento", "base64": "texto em base64",
    "javascript": "JavaScript", "python": "Python", "lua": "Lua", "csharp": "C#", "java": "Java", "c": "C/C++",
    "rust": "Rust", "go": "Go", "gdscript": "GDScript (Godot)", "renpy": "script do Ren'Py", "smali": "smali",
    "shader": "shader", "actionscript": "ActionScript", "html": "HTML", "css": "CSS", "json": "JSON", "xml": "XML",
    "csv": "tabela CSV", "ini": "configuração", "shell": "script de terminal", "texto": "texto comum",
}
NOMES_CLASSES = list(CLASSES)
TEXTUAIS = set(NOMES_CLASSES[NOMES_CLASSES.index("base64"):])
_PALAVRA = re.compile(rb"[A-Za-z_][A-Za-z_0-9]{1,15}|[{}()\[\];:=<>/*#@$\"'%&|!.,+-]{1,3}")
_IMPRIMIVEIS = bytes(range(32, 127)) + b"\t\r\n"
_TABELA_MISTURA = [(i * 2654435761 >> 7) & 0xFFFFFFFF for i in range(65536)]


def entropia(b):
    n = len(b)
    if not n:
        return 0.0
    return -sum(c / n * math.log2(c / n) for c in collections.Counter(b).values())


def sinais(b):
    """O que o olho vê num pedaço de até JANELA bytes: {entrada: valor}."""
    b = bytes(b[:JANELA])
    n = len(b)
    x = {}
    if n < 16:
        return x
    conta = collections.Counter(b)
    for v, c in conta.items():
        x[v] = math.sqrt(c / n)
    base = 256
    pares = collections.Counter(zip(b, b[1:]))
    baldes = collections.Counter()
    for (p, q), c in pares.items():
        baldes[_TABELA_MISTURA[p << 8 | q] % BIGRAMAS] += c
    for i, c in baldes.items():
        x[base + i] = math.sqrt(c / (n - 1))
    base += BIGRAMAS
    # O byte em cada posição de 4 em 4 (os 7 bits altos): opcodes, canais de cor, amostras.
    for r in range(4):
        fatia = collections.Counter(v >> 1 for v in b[r::4])
        t = max(1, len(b[r::4]))
        for v, c in fatia.items():
            x[base + r * 128 + v] = math.sqrt(c / t)
    base += POSICAO
    imprimiveis = sum(conta[v] for v in _IMPRIMIVEIS)
    if imprimiveis > n * 0.6:
        ps = _PALAVRA.findall(b)
        baldes = collections.Counter(zlib.crc32(p) % PALAVRAS for p in ps)
        t = max(1, len(ps))
        for i, c in baldes.items():
            x[base + i] = math.sqrt(c / t)
    base += PALAVRAS
    for i, v in enumerate(_medidas(b, n, conta, imprimiveis)):
        if v:
            x[base + i] = v
    return x


def _medidas(b, n, conta, imprimiveis):
    ent = entropia(b)
    zeros, altos = conta[0], sum(c for v, c in conta.items() if v > 127)
    par = n & ~3
    s16 = array.array("h", b[:par])
    f32 = array.array("f", b[:par])
    u32 = array.array("I", b[:par])
    if sys.byteorder == "big":
        for a in (s16, f32, u32):
            a.byteswap()
    k = max(1, len(s16) - 2)
    amp = sum(map(abs, s16)) / max(1, len(s16)) + 1
    dif1 = sum(abs(p - q) for p, q in zip(s16, s16[1:])) / k
    dif2 = sum(abs(p - q) for p, q in zip(s16, s16[2:])) / k
    d8 = [sum(abs(p - q) for p, q in zip(b, b[t:])) / (n - t) / 85 for t in (1, 2, 3, 4)]
    m32 = max(1, len(f32))
    bons = sum(1 for v in f32 if v == v and 1e-4 < abs(v) < 1e4) / m32
    pequenos = sum(1 for v in u32 if v < 65536) / m32
    sobe = sum(1 for p, q in zip(u32, u32[1:]) if p <= q) / m32
    linhas = conta[10]
    rep = 1 - len(set(b[i:i + 16] for i in range(0, n - 15, 16))) / max(1, n // 16)
    comp = len(zlib.compress(b, 1)) / n
    qui = sum((conta[v] - n / 256) ** 2 for v in range(256)) / (n / 256) / 255
    return [ent / 8, comp, zeros / n, altos / n, imprimiveis / n, conta[255] / n, conta[32] / n, min(1, linhas / n * 20),
            min(1, dif1 / amp / 2), min(1, dif2 / amp / 2), min(1, amp / 8192), *(min(1, d) for d in d8), bons, pequenos, sobe,
            rep, min(1, math.log1p(qui) / 6), len(conta) / 256, entropia(b[0::4]) / 8, entropia(b[1::4]) / 8,
            entropia(b[2::4]) / 8, entropia(b[3::4]) / 8, entropia(b[:n // 2]) / 8, conta[9] / n * 10, conta[13] / n * 20,
            float(n < 1024), (conta[0x7B] + conta[0x7D]) / n * 20, conta[0x3C] / n * 20, 1.0]


# ─── o que o médico enxerga ─────────────────────────────────────────────────

N_MEDICO = 4096
CAUSAS = {
    "memoria": "faltou memória", "disco": "acabou o espaço no aparelho", "recurso_cifrao": "recursos com $ no nome",
    "recurso_invalido": "recurso que o aapt2 recusa", "framework": "falta o framework do fabricante",
    "recurso_corrompido": "tabela de recursos ilegível ou protegida", "limite_metodos": "passou de 65536 métodos num .dex",
    "smali": "código smali que não monta", "zip_ruim": "arquivo zip danificado ou disfarçado", "senha": "protegido por senha ou chave",
    "metadata_cifrado": "metadata do Unity cifrado", "versao": "versão que a ferramenta não conhece",
    "nao_achou": "a ferramenta não achou os dados dela", "protegido": "programa protegido ou ofuscado",
    "rede": "sem internet ou o servidor recusou", "permissao": "sem permissão", "tempo": "demorou demais",
    "ferramenta": "a ferramenta não roda neste Linux", "assinatura": "problema na chave ou na assinatura",
    "entrada": "o arquivo não é o que a ferramenta espera", "interno": "defeito da própria ferramenta",
}
NOMES_CAUSAS = list(CAUSAS)
_TERMO = re.compile(r"[a-z]{2,}|\$|\d{5}")
_EMENDA = re.compile(r"(?<=[a-z])(?=[A-Z])")  # FileNotFoundException: file not found exception
_RUIDO = re.compile(r"(/[\w.\-$+@]+){2,}/?|0x[0-9a-f]+|[a-f0-9]{16,}|https?://\S+", re.I)


# Mensagens que só têm uma leitura. Valem sozinhas, até sem a rede; a primeira que casar decide.
CLARAS = [(c, re.compile(p, re.I)) for c, p in (
    ("disco", r"no space left on device|(?-i:ENOSPC|NoSpaceLeft)|disk quota exceeded|disk full"),
    ("memoria", r"OutOfMemory|out of memory|std::bad_alloc|cannot allocate memory|unable to allocate \d|insufficient memory|heap limit|"
                r"^Killed\b|: line \d+: +\d+ Killed\b|signal: killed|\bMemoryError\b|could not reserve enough space|0x8007000E|failed to map segment"),
    ("limite_metodos", r"(method|field|type)s?\b.{0,60}65536|65536.{0,40}\b(method|field|type)|not in \[0, 0xffff\]|cannot fit requested classes"),
    ("recurso_cifrao", r"invalid (entry name|symbol|file path|character)\b.*\$|resource '[\w/]*\$\w+"),
    ("framework", r"CantFindFramework|proper framework files|framework package not found"),
    ("assinatura", r"\bkeystore\b.*(tampered|incorrect|not exist|empty)|DOES NOT VERIFY|signer #\d+: .*(integrity|digest)"),
    ("senha", r"(?<!corrupt file or )wrong password|incorrect password|password (is )?(required|incorrect)|password required|encrypted archive"),
    ("metadata_cifrado", r"metadata file supplied is not (a )?valid|not a supported version\[-?\d{4,}\]|metadata.*magic mismatch"),
    ("rede", r"could ?n.t resolve host|could not resolve host|UnknownHostException|(?-i:ENOTFOUND|EAI_AGAIN)|network is unreachable|"
             r"name resolution|name or service not known|unable to resolve host|connection (timed out|refused|reset)|max retries exceeded"),
    ("ferramenta", r"exec format error|cannot execute binary|error while loading shared libraries|version .?GLIBC|command not found|"
                   r"could not find or load main class|must install (or update )?\.NET|^não deu para rodar|(?-i:: not found$)"),
    ("permissao", r"permission denied|(?-i:EACCES)|\bPermissionError\b|\bAccessDenied\b|operation not permitted"),
    ("zip_ruim", r"invalid CEN header|\bBadZipFile\b|not a zip ?file|end.of.central.directory|NotAZipFile|bad CRC-32|CRC failed|unexpected end of (file|archive|data)|"
                 r"invalid stored block|invalid distance|incorrect (header|data) check|zip file is truncated"),
    ("ferramenta", r"^ModuleNotFoundError|No module named '"),
    ("versao", r"bad magic number in '|UnsupportedClassVersionError|not supported in -source|requires (rustc|go|node|python)\b.{0,12}\d"),
    ("recurso_invalido", r"failed linking (file resources|references)|: error: file failed to compile|xml parser error|does not start with PNG signature"),
)]


def causa_clara(texto, rc=1):
    if rc == 124:
        return "tempo"
    linhas = linhas_do_erro(texto)
    for causa, padrao in CLARAS:
        if any(padrao.search(x.strip()) for x in linhas):
            return causa
    return {137: "memoria", -9: "memoria", 126: "ferramenta", 127: "ferramenta", 139: "interno", -11: "interno"}.get(rc)


_MARCAS = re.compile(r"error|exception|fail|falh|erro|cannot|can't|could not|unable|invalid|killed|denied|not found|unsupported|no such|out of|"
                     r"refus|fatal|must install|warning: |panic|abort|segmentation|missing", re.I)
_PILHA = re.compile(r"""\s+at [\w.$<>/@-]+ ?\(|\s*File ".*", line \d+|\s*[~^]+\s*$|Traceback \(most recent|\s+raise |\s+\d+: 0x[0-9a-f]+""")


def linhas_do_erro(texto, limite=60):
    """As linhas do log que falam do erro, cada uma com a seguinte, e o fim do log; sem as da pilha de chamadas."""
    ls = [x for x in texto.replace("\r", "\n").split("\n") if x.strip() and not _PILHA.match(x)]
    fala = [i for i, x in enumerate(ls) if _MARCAS.search(x)]
    if not fala:
        return ls[-12:]
    perto = {j for i in fala[-limite:] for j in (i, i + 1)} | {len(ls) - 2, len(ls) - 1}
    return [ls[j] for j in sorted(perto) if 0 <= j < len(ls)][-limite:]


def sinais_log(texto, etapa="", rc=1):
    x = collections.Counter()
    for linha in linhas_do_erro(texto):
        ts = _TERMO.findall(_EMENDA.sub(" ", _RUIDO.sub(" ", linha)).lower())[:60]
        for t in ts:
            x[zlib.crc32(t.encode()) % (N_MEDICO - 64)] += 1
        for p, q in zip(ts, ts[1:]):
            x[zlib.crc32(f"{p} {q}".encode()) % (N_MEDICO - 64)] += 1
    t = sum(x.values()) or 1
    y = {i: math.sqrt(c / t) for i, c in x.items()}
    y[N_MEDICO - 64 + zlib.crc32(etapa.split("-")[0].encode()) % 48] = 0.5
    y[N_MEDICO - 16 + {137: 1, -9: 1, 139: 2, -11: 2, 134: 2, 126: 3, 127: 3, 124: 4}.get(rc, 0)] = 0.5
    return y


# ─── a rede ─────────────────────────────────────────────────────────────────


class Rede:
    """Uma camada escondida e a saída, com os pesos em 8 bits."""

    def __init__(self, cab, b, o):
        self.saidas = cab["saidas"]
        self.n, self.h, k = cab["n"], cab["h"], len(self.saidas)
        self.w1 = array.array("b", b[o:o + self.n * self.h])
        o += self.n * self.h
        self.w2 = array.array("b", b[o:o + self.h * k])
        o += self.h * k
        self.b1 = struct.unpack_from(f"<{self.h}f", b, o)
        o += 4 * self.h
        self.b2 = struct.unpack_from(f"<{k}f", b, o)
        self.fim = o + 4 * k
        self.e1, self.e2 = cab["e1"], cab["e2"]

    def rodar(self, x):
        """As probabilidades de cada saída para as entradas X."""
        h, w = self.h, self.w1
        soma = [0.0] * h
        for i, v in x.items():
            soma = [s + v * p for s, p in zip(soma, w[i * h:(i + 1) * h])]
        meio = [max(0.0, s * self.e1 + b) for s, b in zip(soma, self.b1)]
        k = len(self.saidas)
        z = [b + self.e2 * sum(m * p for m, p in zip(meio, self.w2[j::k])) for j, b in enumerate(self.b2)]
        topo = max(z)
        e = [math.exp(v - topo) for v in z]
        t = sum(e)
        return [v / t for v in e]


def ler_pesos(caminho=PESOS):
    with open(caminho, "rb") as f:
        b = f.read()
    if not b.startswith(MAGIA):
        raise ValueError("cerebro.pesos inválido")
    b = zlib.decompress(b[len(MAGIA):])
    t = struct.unpack_from("<I", b)[0]
    cab = json.loads(b[4:4 + t])
    o, redes = 4 + t, {}
    for nome, c in cab["redes"].items():
        redes[nome] = Rede(c, b, o)
        o = redes[nome].fim
    return cab, redes


# ─── os neurônios que decidem e aprendem ────────────────────────────────────


def _sigmoide(z):
    return 1 / (1 + math.exp(-z)) if z > -60 else 0.0


class Neuronio:
    """Soma o que sabe da situação e responde com a chance de dar certo."""

    def __init__(self, opiniao=0.0):
        self.b, self.w, self.certo, self.errado = opiniao, {}, 0, 0

    def chance(self, x):
        return _sigmoide(self.b + sum(self.w.get(k, 0.0) * v for k, v in x.items()))

    def aprender(self, x, deu_certo):
        # Passo grande no começo e menor com a experiência: um caso isolado não
        # apaga o que muitos mostraram.
        n = self.certo + self.errado
        passo = max(0.15, 1.2 / (1 + 0.25 * n))
        erro = (1.0 if deu_certo else 0.0) - self.chance(x)
        self.b += passo * erro * 0.6
        for k, v in x.items():
            self.w[k] = max(-6.0, min(6.0, self.w.get(k, 0.0) * 0.995 + passo * erro * v))
        if deu_certo:
            self.certo += 1
        else:
            self.errado += 1

    def json(self):
        return {"b": round(self.b, 4), "w": {k: round(v, 4) for k, v in self.w.items() if abs(v) > 1e-3},
                "certo": self.certo, "errado": self.errado}

    @classmethod
    def de(cls, d):
        n = cls(float(d["b"]))
        n.w = {str(k): float(v) for k, v in d.get("w", {}).items()}
        n.certo, n.errado = int(d.get("certo", 0)), int(d.get("errado", 0))
        return n


def pasta_memoria():
    if os.environ.get("MOTOR_CEREBRO"):
        return os.environ["MOTOR_CEREBRO"]
    if os.path.isdir("/workspace") and os.access("/workspace", os.W_OK):
        return "/workspace/.cerebro"
    return os.path.expanduser("~/.local/share/trecompi-motor")


class Cerebro:
    def __init__(self, pesos=PESOS, memoria=None):
        self.redes, self.cab, self.erro = {}, {}, None
        try:
            self.cab, self.redes = ler_pesos(pesos)
        except (OSError, ValueError, KeyError, zlib.error, struct.error) as x:
            self.erro = str(x)
        self.arq = os.path.join(memoria or pasta_memoria(), "memoria.json")
        self.neuronios, self.casos, self.trabalhos = {}, {}, 0
        try:
            with open(self.arq, encoding="utf-8") as f:
                d = json.load(f)
            self.neuronios = {k: Neuronio.de(v) for k, v in d["neuronios"].items()}
            self.casos = dict(d.get("casos", {}))
            self.trabalhos = int(d.get("trabalhos", 0))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    @property
    def acordado(self):
        return bool(self.redes)

    # ── o olho ──

    def reconhecer(self, dados):
        """[(classe, chance)] para um pedaço de bytes, da maior para a menor."""
        rede = self.redes.get("olho")
        x = sinais(dados)
        if not rede or not x:
            return []
        return sorted(zip(rede.saidas, rede.rodar(x)), key=lambda p: -p[1])

    def olhar_arquivo(self, caminho, pedacos=5):
        """O que há num arquivo inteiro: olha vários pedaços e junta as opiniões."""
        rede = self.redes.get("olho")
        tam = os.path.getsize(caminho)
        if not rede or tam < 16:
            return []
        soma, n = [0.0] * len(rede.saidas), 0
        with open(caminho, "rb") as f:
            for o in sorted({int((tam - JANELA) * i / max(1, pedacos - 1)) & ~3 if tam > JANELA else 0 for i in range(pedacos)}):
                f.seek(o)
                x = sinais(f.read(JANELA))
                if x:
                    soma = [s + p for s, p in zip(soma, rede.rodar(x))]
                    n += 1
        return sorted(((c, s / n) for c, s in zip(rede.saidas, soma)), key=lambda p: -p[1]) if n else []

    # ── o médico ──

    def diagnosticar(self, texto, etapa="", rc=1):
        """[(causa, chance)] do erro que está no log. Uma mensagem clara decide; nas outras, a rede."""
        rede, clara = self.redes.get("medico"), causa_clara(texto, rc)
        d = dict(zip(rede.saidas, rede.rodar(sinais_log(texto, etapa, rc)))) if rede else {}
        if clara:
            resto = sum(p for c, p in d.items() if c != clara) or 1
            d = {**{c: p / resto * 0.05 for c, p in d.items()}, clara: 0.95}
        return sorted(d.items(), key=lambda p: -p[1])

    # ── a decisão ──

    def neuronio(self, chave, opiniao=0.0):
        return self.neuronios.setdefault(chave, Neuronio(opiniao))

    def chance(self, chave, x, opiniao=0.0):
        n = self.neuronios.get(chave)
        return n.chance(x) if n else _sigmoide(opiniao)

    def ordenar(self, pergunta, opcoes, x):
        """OPCOES é [(id, opinião inicial)]; devolve [(id, chance)] da melhor para a pior."""
        r = [(i, self.chance(f"{pergunta}:{i}", x, op)) for i, op in opcoes]
        return sorted(r, key=lambda p: -p[1])

    def aprender(self, pergunta, opcao, x, deu_certo, opiniao=0.0):
        self.neuronio(f"{pergunta}:{opcao}", opiniao).aprender(x, deu_certo)

    # ── a lembrança de cada arquivo ──

    @staticmethod
    def digital(caminho):
        """Uma marca do arquivo que não diz o nome nem o conteúdo."""
        h = hashlib.sha256()
        if os.path.isdir(caminho):
            for r, ds, fs in os.walk(caminho):
                ds.sort()
                for a in sorted(fs)[:200]:
                    try:
                        h.update(f"{a}:{os.path.getsize(os.path.join(r, a))}\n".encode("utf-8", "replace"))
                    except OSError:
                        pass
        else:
            h.update(str(os.path.getsize(caminho)).encode())
            with open(caminho, "rb") as f:
                h.update(f.read(1 << 20))
        return h.hexdigest()[:24]

    def lembrar(self, digital, pergunta):
        """O que deu certo da última vez com este mesmo arquivo."""
        return self.casos.get(digital, {}).get(pergunta)

    def guardar(self, digital, pergunta, opcao):
        c = self.casos.setdefault(digital, {})
        c[pergunta], c["em"] = opcao, int(time.time())
        while len(self.casos) > 300:
            self.casos.pop(min(self.casos, key=lambda k: self.casos[k].get("em", 0)))

    def salvar(self):
        try:
            os.makedirs(os.path.dirname(self.arq), exist_ok=True)
            tmp = f"{self.arq}.{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"versao": 1, "trabalhos": self.trabalhos, "casos": self.casos,
                           "neuronios": {k: n.json() for k, n in sorted(self.neuronios.items())}}, f, ensure_ascii=False)
            os.replace(tmp, self.arq)
            return True
        except OSError:
            return False

    def esquecer(self):
        self.neuronios, self.casos, self.trabalhos = {}, {}, 0
        try:
            os.remove(self.arq)
        except OSError:
            pass
