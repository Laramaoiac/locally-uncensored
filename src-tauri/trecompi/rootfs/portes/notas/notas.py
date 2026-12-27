"""notas: o que já se sabe sobre abrir e mexer em cada motor e em cada jogo, sem internet (notas do universal-modder, em inglês).

uso: notas PALAVRA...        as notas que falam disso, da mais próxima à menos
     notas --ler CAMINHO     a nota inteira
     notas --motores         as notas gerais, uma por motor
"""

import json
import os
import re
import sys

BASE = os.path.dirname(os.path.realpath(__file__))


def ler(n):
    with open(os.path.join(BASE, n), encoding="utf-8") as f:
        return f.read()


def limpo(t):
    return re.sub(r"[^a-z0-9]+", " ", str(t).lower()).strip()


def indice():
    r = [{"path": f"motores/{n}", "title": ler(f"motores/{n}").split("\n", 1)[0].lstrip("# "), "kind": "motor"} for n in sorted(os.listdir(os.path.join(BASE, "motores")))]
    return r + json.loads(ler("index.json"))


def procurar(palavras):
    achadas = []
    for x in indice():
        cab = limpo(" ".join(str(x.get(k) or "") for k in ("title", "game", "engine", "tags", "tools", "path")))
        n = sum(6 * (p in cab.split()) + 3 * (p in cab) for p in palavras)
        t = limpo(ler(x["path"]))
        n += sum(min(t.count(p), 5) for p in palavras) if all(p in t or p in cab for p in palavras) else -99
        n += 8 * (x["kind"] == "motor" and n > 6)
        if n > 0:
            achadas.append((n, x))
    return [x for _, x in sorted(achadas, key=lambda a: (-a[0], a[1]["path"]))]


def main(a):
    if not a or a[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    if a[0] == "--ler":
        c = os.path.realpath(os.path.join(BASE, *a[1:2]))
        if not c.startswith(BASE + os.sep) or not c.endswith(".md") or not os.path.isfile(c):
            print("notas: não achei esta nota", file=sys.stderr)
            return 1
        print(ler(c))
        return 0
    achadas = [x for x in indice() if x["kind"] == "motor"] if a[0] == "--motores" else procurar(limpo(" ".join(a)).split())
    for x in achadas[:20]:
        print(f"{x['path']}\n    {x['title']}" + (f" [{x['status']}]" if x.get("status") else ""))
    print(f"{len(achadas)} notas. Para ler uma: notas --ler CAMINHO" if achadas else "nada sobre isso nas notas")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
