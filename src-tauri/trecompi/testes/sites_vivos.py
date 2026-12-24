#!/usr/bin/env python3
"""sites_vivos.py PASTA [ENDEREÇO...]: clona sites públicos de verdade, poucas páginas de cada um, e diz quanto da cópia confere com o original.

Precisa de internet e do comando clonar. Serve para medir, não para a bateria: os sites mudam."""
import json
import os
import subprocess
import sys
import time

SITES = """https://react.dev/learn https://vuejs.org/guide/introduction.html https://pt.wikipedia.org/wiki/Gato https://getbootstrap.com/docs/5.3/examples/
https://docs.python.org/3/tutorial/index.html https://news.ycombinator.com/ https://www.gnu.org/ https://developer.mozilla.org/pt-BR/docs/Web/HTML
https://threejs.org/examples/ https://www.debian.org/index.pt.html https://svelte.dev/docs/svelte/overview https://alpinejs.dev/start-here
https://jquery.com/ https://www.sqlite.org/index.html https://2048game.com/ https://playground.babylonjs.com/""".split()


def um(endereco, pasta):
    nome = endereco.split("//")[1].strip("/").replace("/", "_")[:60]
    dest, t0 = os.path.join(pasta, nome), time.time()
    try:
        r = subprocess.run(["clonar", endereco, "--saida", dest, "--paginas", "6", "--navegador", "3", "--megas", "60", "--minutos", "3"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=600)
        rc, texto = r.returncode, r.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as x:
        rc, texto = "tempo", (x.stdout or b"").decode("utf-8", "replace")
    with open(dest + ".log", "w") as f:
        f.write(texto)
    try:
        with open(os.path.join(dest, "clone.json")) as f:
            j = json.load(f)
    except (OSError, ValueError):
        j = {}
    p = j.get("provadas") or []
    media = lambda k: sum(x[k] for x in p if x[k] is not None) / max(1, sum(1 for x in p if x[k] is not None))  # noqa: E731
    erro = next((x for x in reversed(texto.splitlines()) if x.startswith("erro")), "")
    print(f"{endereco}\n    saída {rc}, {time.time() - t0:.0f} s, {j.get('paginas', 0)} páginas, {j.get('arquivos', 0)} arquivos, {j.get('bytes', 0) / 1e6:.1f} MB, "
          f"texto {media('texto'):.1%}, tela {media('tela'):.1%}, congeladas {sum(x['congelada'] for x in p)}, não vieram {j.get('n_nao_vieram')} {erro}", flush=True)
    for x in p:
        if x["texto"] < 0.95 or (x["tela"] or 1) < 0.9:
            print(f"    pior: {x}", flush=True)
    return bool(p) and media("texto") >= 0.95


def main(args):
    os.makedirs(args[0], exist_ok=True)
    lista = args[1:] or SITES
    certos = [um(e, args[0]) for e in lista]
    print(f"{sum(certos)} de {len(certos)} sites com pelo menos 95% do texto na cópia")


if __name__ == "__main__":
    main(sys.argv[1:])
