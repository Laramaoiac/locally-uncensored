"""unity-textos PEDIDO.json: tira os textos dos arquivos de um jogo Unity, ou os põe de volta.

O pedido é {"arquivos": {nome: caminho}, "saida": caminho.json, "anexos": pasta} para ler. Com "trocas", grava em "pasta" só os
arquivos que mudaram: {arquivo: {parte: {objeto: [[começo, fim, texto ou {"de": caminho}], ...]}}}.

Os jogos prontos não trazem a descrição dos campos de cada script. Por isso os textos são achados pelo jeito como a Unity os
guarda (o tamanho, as letras e zeros até fechar 4 bytes) e trocados ali mesmo; o resto do objeto fica igual, byte por byte.
"""

import json
import os
import struct
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [AQUI, os.path.join(AQUI, "py")]

import UnityPy  # noqa: E402
import codigo  # noqa: E402
from UnityPy.files import BundleFile, SerializedFile  # noqa: E402


# Os nomes que o código do jogo usa para achar as coisas: traduzidos, ele não as acharia.
COM_NOMES = ("InputManager", "TagManager", "AnimatorController", "BuildSettings")


def texto_em(b, p):
    """(texto, fim) do que B guarda em P, ou None."""
    if p + 4 > len(b):
        return None
    n = struct.unpack_from("<I", b, p)[0]
    fim = p + 4 + n + -n % 4
    if not 0 < n < 1 << 20 or fim > len(b) or any(b[p + 4 + n:fim]):
        return None
    try:
        t = b[p + 4:p + 4 + n].decode()
    except UnicodeDecodeError:
        return None
    return (t, fim) if all(c >= " " or c in "\n\r\t\v" for c in t) else None


def textos_de(b, p):
    """[(começo, fim, texto)] dos que há em B a partir de P."""
    r = []
    while p + 4 < len(b):
        x = texto_em(b, p)
        if x and len(x[0]) > 1:
            r.append((p, x[1], x[0]))
            p = x[1]
        else:
            p += 4
    return r


def opcoes(b, p):
    """As de uma lista de escolher: a quantidade e, de cada uma, o texto e a figura."""
    while p + 8 < len(b):
        n = struct.unpack_from("<I", b, p)[0]
        for depois in (12, 28) if 0 < n < 500 else ():
            r, q = [], p + 4
            while len(r) < n and (x := texto_em(b, q)):
                r.append((q, x[1], x[0]))
                q = x[1] + depois
            if len(r) == n and q <= len(b):
                return r
        p += 4
    return []


def sem_cortar(b, p):
    """Liga o ajuste de tamanho de um Text cujo texto está em P, se a caixa dele corta o que não cabe: a tradução é mais longa."""
    if p < 88:
        return b
    corpo, estilo, ajusta, _, _, alinha, geo, rico, _, corta = struct.unpack_from("<10I", b, p - 44)
    if ajusta or corta or not 0 < corpo <= 300 or estilo > 3 or alinha > 8 or geo > 1 or rico > 1:
        return b
    return b[:p - 36] + struct.pack("<3I", 1, max(1, corpo // 3), corpo) + b[p - 24:]


class Jogo:
    def __init__(self, arquivos):
        self.partes, self.avisos = {}, []  # {nome da parte em minúsculas: (arquivo, parte, SerializedFile)}
        self.raizes, self.codigos = {}, {}
        for nome, caminho in arquivos.items():
            if nome.lower().endswith((".dat", ".dll")):
                try:
                    with open(caminho, "rb") as f:
                        self.codigos[nome] = codigo.abrir(nome, f.read())
                except (ValueError, struct.error, IndexError) as x:
                    self.avisos.append(f"{os.path.basename(nome)}: {x}")
                continue
            try:
                with open(caminho, "rb") as f:
                    f = UnityPy.load(f.read()).file
                dentro = f.files if isinstance(f, BundleFile) else {os.path.basename(nome): f}
                dentro = {n: x for n, x in dentro.items() if isinstance(x, SerializedFile)}
            except Exception as x:  # um arquivo que a biblioteca não abre não impede os outros
                self.avisos.append(f"não deu para abrir {os.path.basename(nome)} ({type(x).__name__}: {x})")
                continue
            self.raizes[nome] = f
            for n, x in dentro.items():
                if x.header.endian == "<":
                    self.partes.setdefault(n.lower(), (nome, n, x))

    def alvo(self, parte, b, p):
        """O objeto para o qual aponta o par (arquivo, número) que B guarda em P."""
        if p + 12 > len(b):
            return None
        f, i = struct.unpack_from("<iq", b, p)
        if f and 0 < f <= len(parte.externals):
            x = self.partes.get(os.path.basename(parte.externals[f - 1].path).lower())
            parte = x and x[2]
        elif f:
            return None
        return parte and parte.objects.get(i)

    def script(self, parte, b, vistos={}):
        """(espaço de nomes, classe) do script do MonoBehaviour B."""
        o = self.alvo(parte, b, 16)
        if o is None or o.type.name != "MonoScript":
            return "", ""
        k = id(o)
        if k not in vistos:
            try:
                x = o.read()
                vistos[k] = x.m_Namespace, x.m_ClassName
            except Exception:
                vistos[k] = "", ""
        return vistos[k]

    def letras(self, parte, b):
        """Os números das letras de uma fonte do TextMeshPro, ou None se ela desenha as que faltam na hora (ou se não deu para saber)."""
        achou, p = set(), 28
        while p + 16 <= len(b):
            tipo, letra, _, escala = struct.unpack_from("<3If", b, p)
            if tipo == 1 and 32 <= letra < 0x110000 and escala == 1.0:
                achou.add(letra)
                p += 16
                continue
            o = self.alvo(parte, b, p)
            if o is not None and o.type.name == "Font":
                return None
            p += 4
        return sorted(achou) or None

    def ler(self, pasta):
        r = {"textos": [], "anexos": [], "fontes": {}, "nomes": set(), "avisos": self.avisos}
        for nome, n, parte in self.partes.values():
            for i, o in parte.objects.items():
                tipo = o.type.name
                if tipo not in ("MonoBehaviour", "TextAsset", "TextMesh", "GameObject", *COM_NOMES):
                    continue
                b = bytes(o.get_raw_data())
                if tipo in COM_NOMES:
                    r["nomes"] |= {t for _, _, t in textos_de(b, 0)}
                    continue
                if tipo == "GameObject":
                    if x := texto_em(b, 8 + 12 * struct.unpack_from("<I", b)[0]):
                        r["nomes"].add(x[0])
                elif tipo == "TextMesh":
                    if x := texto_em(b, 12):
                        r["textos"].append([nome, n, i, 12, x[1], "TextMesh", x[0], None])
                elif tipo == "TextAsset":
                    x = texto_em(b, 0)
                    p = x[1] if x else 4
                    t = struct.unpack_from("<I", b, p)[0]
                    if x and 4 < t <= len(b) - p - 4:
                        c = os.path.join(pasta, str(len(r["anexos"])))
                        with open(c, "wb") as f:
                            f.write(b[p + 4:p + 4 + t])
                        r["anexos"].append([nome, n, i, p, p + 4 + t + -t % 4, x[0], c])
                else:
                    self.do_script(r, nome, n, parte, i, b)
        r["nomes"] = sorted(r["nomes"])
        motor = codigo.do_motor() if self.codigos else ()
        for nome, x in self.codigos.items():
            r["textos"] += [[nome, "", i, 0, 0, "codigo", t, None] for i, t in x.textos.items() if len(t) > 3 and codigo.soma(t) not in motor]
        usadas = {f"{n}:{i}" for *_, f in r["textos"] if f for n, i in [f]}
        for f in usadas:
            n, i = f.rsplit(":", 1)
            parte = self.partes[n][2]
            r["fontes"][f] = self.letras(parte, bytes(parte.objects[int(i)].get_raw_data()))
        for x in r["textos"]:
            x[7] = f"{x[7][0]}:{x[7][1]}" if x[7] else None
        return r

    def do_script(self, r, nome, n, parte, i, b):
        espaco, classe = self.script(parte, b)
        x = texto_em(b, 28)
        p = x[1] if x else 32  # depois do nome do próprio objeto
        fonte = None
        if classe == "Text" and espaco == "UnityEngine.UI":
            ts = textos_de(b, p)[-1:]
        elif classe in ("TextMeshProUGUI", "TextMeshPro"):
            ts = textos_de(b, p)[:1]
            o = self.alvo(parte, b, ts[0][1] + 4) if ts else None
            if o is not None and o.type.name == "MonoBehaviour":
                fonte = next(k for k, v in self.partes.items() if v[2] is o.assets_file), o.path_id
        elif classe in ("Dropdown", "TMP_Dropdown"):
            ts = opcoes(b, p)
        elif espaco.split(".")[0] in ("UnityEngine", "UnityEditor", "Unity", "TMPro", "Cinemachine"):
            ts = []
        else:
            ts, classe = textos_de(b, p), classe + "*"
        r["textos"] += [[nome, n, i, a, z, classe, t, fonte] for a, z, t in ts]

    def gravar(self, trocas, pasta):
        r = {}
        for nome, partes in trocas.items():
            if nome in self.codigos:
                r[nome] = os.path.join(pasta, str(len(r)))
                with open(r[nome], "wb") as g:
                    g.write(self.codigos[nome].com({int(i): x[0][2] for i, x in partes[""].items()}))
                continue
            for n, objetos in partes.items():
                parte = self.partes[n.lower()][2]
                for i, novos in objetos.items():
                    o = parte.objects[int(i)]
                    b = bytes(o.get_raw_data())
                    e_text = o.type.name == "MonoBehaviour" and self.script(parte, b) == ("UnityEngine.UI", "Text")
                    for a, z, t in sorted(novos, reverse=True, key=lambda x: x[0]):
                        if isinstance(t, dict):
                            with open(t["de"], "rb") as f:
                                t = f.read()
                        else:
                            t = t.encode("utf-8", "surrogateescape")
                        if e_text and len(t) > struct.unpack_from("<I", b, a)[0]:
                            b = sem_cortar(b, a)
                        b = b[:a] + struct.pack("<I", len(t)) + t + bytes(-len(t) % 4) + b[z:]
                    o.set_raw_data(b)
            f = self.raizes[nome]
            r[nome] = os.path.join(pasta, str(len(r)))
            with open(r[nome], "wb") as g:
                g.write(f.save(packer="original") if isinstance(f, BundleFile) else f.save())
        return r


def main():
    with open(sys.argv[1], encoding="utf-8") as f:
        p = json.load(f)
    j = Jogo(p["arquivos"])
    r = j.gravar(p["trocas"], p["pasta"]) if "trocas" in p else j.ler(p["anexos"])
    with open(p["saida"], "w", encoding="utf-8") as f:
        json.dump(r, f)
    abertos = len(j.raizes) + len(j.codigos)
    print(f"{abertos} arquivos abertos, {len(r)} gravados" if "trocas" in p else f"{len(r['textos'])} textos e {len(r['anexos'])} anexos em {abertos} arquivos")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1].startswith("-"):
        sys.exit(__doc__)
    main()
