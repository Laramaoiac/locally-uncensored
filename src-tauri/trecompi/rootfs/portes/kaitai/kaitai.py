#!/usr/bin/env python3
"""kaitai: reconhece um arquivo binário e mostra a estrutura dele por dentro.

  kaitai ARQUIVO                 reconhece pelos primeiros bytes e mostra os campos
  kaitai ARQUIVO --formato zip   usa um formato da lista
  kaitai ARQUIVO --json          a mesma coisa em JSON, para outro programa ler
  kaitai formatos [TEXTO]        os formatos que ele conhece
  kaitai ARQUIVO --ksy MEU.ksy   usa uma descrição sua (.ksy)

As descrições são da biblioteca do Kaitai Struct (kaitai_struct/formats).
"""
import argparse
import glob
import importlib
import json
import os
import subprocess
import sys
import tempfile

AQUI = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(AQUI, "py")
FORMATOS = os.path.join(AQUI, "formatos")
INDICE = os.path.join(AQUI, "indice.json")
PACOTE = "kaitai_formatos"
FIXOS = {"u1": 1, "s1": 1, "u2": 2, "s2": 2, "u4": 4, "s4": 4, "u8": 8, "s8": 8, "f4": 4, "f8": 8}


# ─── Preparar (na montagem do pacote) ───────────────────────────────────────


def em_bytes(c):
    if isinstance(c, str):
        return c.encode()
    if isinstance(c, int):
        return bytes([c])
    return b"".join(em_bytes(x) for x in c)


def assinatura(tipo, raiz, pos=0, fundo=0):
    """Os bytes fixos do começo: [(posição, bytes)] e a posição seguinte (None: não dá para saber)."""
    achados = []
    for campo in tipo.get("seq") or []:
        if "if" in campo or "repeat" in campo:
            return achados, None
        t, tam = campo.get("type"), campo.get("size")
        if "contents" in campo:
            b = em_bytes(campo["contents"])
            achados.append((pos, b))
            pos += len(b)
        elif isinstance(t, str) and t.rstrip("lbe") in FIXOS:
            pos += FIXOS[t.rstrip("lbe")]
        elif isinstance(tam, int):
            pos += tam
        elif isinstance(t, str) and t in (raiz.get("types") or {}) and fundo < 5:
            dentro, pos = assinatura(raiz["types"][t], raiz, pos, fundo + 1)
            achados += dentro
            if pos is None:
                return achados, None
        else:
            return achados, None
    return achados, pos


def preparar():
    import yaml

    ksys = sorted(k for k in glob.glob(FORMATOS + "/**/*.ksy", recursive=True) if "/_build/" not in k)
    saida = os.path.join(PY, PACOTE)
    os.makedirs(saida, exist_ok=True)
    open(os.path.join(saida, "__init__.py"), "w").close()
    r = subprocess.run(["kaitai-struct-compiler", "-t", "python", "--python-package", PACOTE, "-I", FORMATOS,
                        "--outdir", saida, *ksys], capture_output=True, text=True)
    erros = [li for li in (r.stdout + r.stderr).splitlines() if "error:" in li]
    print(f"{len(ksys)} descrições, {len(erros)} com erro")
    for e in erros[:20]:
        print("  ", e[:200])
    indice = []
    for k in ksys:
        with open(k, encoding="utf-8") as f:
            d = yaml.safe_load(f)
        meta = d.get("meta") or {}
        ident = meta.get("id")
        if not ident or not os.path.isfile(os.path.join(saida, ident + ".py")):
            continue
        ext = meta.get("file-extension") or []
        marcas, _ = assinatura(d, d)
        for inst in (d.get("instances") or {}).values():
            if isinstance(inst, dict) and "contents" in inst and isinstance(inst.get("pos"), int):
                marcas.append((inst["pos"], em_bytes(inst["contents"])))
        indice.append({"id": ident, "titulo": meta.get("title") or ident, "pasta": os.path.relpath(os.path.dirname(k), FORMATOS),
                       "ext": [ext] if isinstance(ext, str) else ext, "marcas": [[p, b.hex()] for p, b in marcas if b]})
    if len(indice) < 100:
        sys.exit(f"só {len(indice)} formatos compilados")
    with open(INDICE, "w", encoding="utf-8") as f:
        json.dump(indice, f, ensure_ascii=False, indent=0)
    print(f"{len(indice)} formatos, {sum(1 for i in indice if peso(i))} reconhecidos pelos bytes")


# ─── Reconhecer ─────────────────────────────────────────────────────────────


def peso(item):
    """Quantos bytes confirmam o formato; menos de 2 não prova nada."""
    n = sum(len(m[1]) // 2 for m in item["marcas"])
    return n if n >= 2 else 0


def reconhecer(arquivo, indice):
    """Os formatos que batem, do mais provável ao menos."""
    ext = os.path.splitext(arquivo)[1].lstrip(".").lower()
    achados = []
    with open(arquivo, "rb") as f:
        for item in indice:
            if not peso(item):
                continue
            for pos, hexa in item["marcas"]:
                f.seek(pos)
                if f.read(len(hexa) // 2) != bytes.fromhex(hexa):
                    break
            else:
                achados.append((peso(item) + (3 if ext in item["ext"] else 0), item))
    achados.sort(key=lambda a: -a[0])
    return [i for _, i in achados]


# ─── Mostrar ────────────────────────────────────────────────────────────────


class Limite:
    def __init__(self, n):
        self.resta = n


def valor(v, fundo, lim):
    """Um valor do Kaitai em algo que o JSON escreve, com corte no que é grande."""
    lim.resta -= 1
    if lim.resta < 0:
        return "…"
    if v is None or isinstance(v, (bool, int, float)):
        return v if not isinstance(v, float) or v == v and abs(v) != float("inf") else str(v)
    if isinstance(v, str):
        return v if len(v) <= 400 else v[:400] + f"… ({len(v)} letras)"
    if isinstance(v, (bytes, bytearray)):
        return f"{bytes(v[:32]).hex(' ')}{' …' if len(v) > 32 else ''} ({len(v)} bytes)"
    if hasattr(v, "name") and hasattr(v, "value"):
        return f"{v.name} ({v.value})"
    if isinstance(v, (list, tuple)):
        s = [valor(x, fundo - 1, lim) for x in v[:50]]
        return s + [f"… mais {len(v) - 50}"] if len(v) > 50 else s
    if fundo <= 0:
        return "…"
    d = {}
    for nome, x in vars(v).items():
        if not nome.startswith("_"):
            d[nome] = valor(x, fundo - 1, lim)
    for nome, p in vars(type(v)).items():
        if isinstance(p, property) and not nome.startswith("_"):
            try:
                d[nome] = valor(getattr(v, nome), fundo - 1, lim)
            except Exception as e:  # um campo opcional que este arquivo não tem
                d[nome] = f"(não deu para ler: {type(e).__name__})"
    return d


def ler(modulo, classe, arquivo):
    from kaitaistruct import KaitaiStream

    f = open(arquivo, "rb")
    return getattr(modulo, classe)(KaitaiStream(f))


def classe_de(ident):
    return "".join(p[:1].upper() + p[1:] for p in ident.split("_"))


def texto(d, nivel=0):
    for k, v in d.items():
        if isinstance(v, dict):
            print("  " * nivel + f"{k}:")
            texto(v, nivel + 1)
        elif isinstance(v, list) and any(isinstance(x, dict) for x in v):
            for i, x in enumerate(v):
                print("  " * nivel + (f"{k}[{i}]:" if isinstance(x, dict) else f"{k}: {x}"))
                if isinstance(x, dict):
                    texto(x, nivel + 1)
        else:
            print("  " * nivel + f"{k}: {v}")


def main():
    if sys.argv[1:] == ["--preparar"]:
        return preparar()
    p = argparse.ArgumentParser(prog="kaitai", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("arquivo")
    p.add_argument("texto", nargs="?")
    p.add_argument("--formato")
    p.add_argument("--ksy")
    p.add_argument("--json", action="store_true")
    p.add_argument("--fundo", type=int, default=8, help="níveis mostrados (padrão: 8)")
    p.add_argument("--limite", type=int, default=20000, help="campos mostrados (padrão: 20000)")
    a = p.parse_args()
    sys.path.insert(0, PY)
    with open(INDICE, encoding="utf-8") as f:
        indice = json.load(f)
    if a.arquivo == "formatos":
        for i in indice:
            linha = f"{i['id']:34} {i['titulo']}" + (f"  (.{', .'.join(i['ext'])})" if i["ext"] else "")
            if not a.texto or a.texto.lower() in linha.lower():
                print(linha)
        return 0
    if not os.path.isfile(a.arquivo):
        sys.exit(f"kaitai: {a.arquivo} não existe")

    tentar, erro, obj, item = [], None, None, None
    if a.ksy:
        import yaml

        pasta = tempfile.mkdtemp(prefix="kaitai-")
        r = subprocess.run(["kaitai-struct-compiler", "-t", "python", "-I", FORMATOS, "--outdir", pasta, a.ksy], capture_output=True, text=True)
        with open(a.ksy, encoding="utf-8") as f:
            ident = yaml.safe_load(f)["meta"]["id"]
        if not os.path.isfile(f"{pasta}/{ident}.py"):
            sys.exit(f"kaitai: a descrição não compila\n{r.stdout}{r.stderr}")
        sys.path.insert(0, pasta)
        tentar = [({"id": ident, "titulo": ident}, "")]
    elif a.formato:
        achado = [i for i in indice if i["id"] == a.formato]
        if not achado:
            sys.exit(f"kaitai: não conheço {a.formato} (veja: kaitai formatos)")
        tentar = [(achado[0], PACOTE + ".")]
    else:
        tentar = [(i, PACOTE + ".") for i in reconhecer(a.arquivo, indice)[:4]]
    for item, prefixo in tentar:
        try:
            obj = ler(importlib.import_module(prefixo + item["id"]), classe_de(item["id"]), a.arquivo)
            break
        except Exception as e:
            erro = f"{item['id']}: {type(e).__name__}: {e}"
    if obj is None:
        if a.json:
            print(json.dumps({"arquivo": a.arquivo, "formato": None, "erro": erro}, ensure_ascii=False))
            return 0
        sys.exit(f"kaitai: {'não consegui ler como ' + erro if erro else 'não reconheci o formato (veja: kaitai formatos)'}")
    campos = valor(obj, a.fundo, Limite(a.limite))
    if a.json:
        print(json.dumps({"arquivo": a.arquivo, "formato": item["id"], "titulo": item["titulo"], "campos": campos}, ensure_ascii=False, indent=1))
    else:
        print(f"{a.arquivo}: {item['titulo']} ({item['id']})\n")
        texto(campos)
    return 0


if __name__ == "__main__":
    sys.exit(main())
