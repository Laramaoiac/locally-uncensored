#!/usr/bin/env python3
"""depurar: roda um programa e explica, em português, o que deu errado.

  depurar PROGRAMA [ARGUMENTOS]
  depurar --so queda PROGRAMA …     só onde ele cai ou trava (GDB)
  depurar --so memoria PROGRAMA …   só a memória: pico e vazamentos (heaptrack)
  depurar --so sistema PROGRAMA …   só o que ele pede ao sistema (strace)
  depurar --nucleo ARQ PROGRAMA     lê um arquivo core que já existe
  depurar --tempo 300 PROGRAMA …    segundos de cada rodada (padrão: 120)

Sem --so ele roda o programa três vezes, uma para cada olhar. O relatório fica
em depuracao/<programa>-<data>/RELATORIO.txt, com os registros completos ao
lado. O programa tem de ser aberto por aqui: num celular sem root ninguém
consegue se prender a um que já está aberto.
"""
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
SINAIS = {
    "SIGSEGV": "acessou um endereço de memória que não é dele",
    "SIGABRT": "parou a si mesmo: um assert, uma exceção que ninguém tratou ou a memória corrompida",
    "SIGBUS": "leu além do fim de um arquivo mapeado ou num endereço desalinhado",
    "SIGFPE": "fez uma conta impossível, como dividir por zero",
    "SIGILL": "usou uma instrução que este processador não tem",
    "SIGSYS": "fez uma chamada de sistema que o Android bloqueia",
    "SIGTRAP": "bateu num ponto de parada deixado no código",
    "SIGKILL": "foi morto por fora, quase sempre por falta de memória",
    "SIGTERM": "foi encerrado por outro programa",
}
MAQUINAS = {3: "x86 (32 bits)", 40: "ARM (32 bits)", 62: "x86-64", 183: "ARM64", 243: "RISC-V"}


def dizer(msg):
    print(f"==> {msg}", flush=True)


def achar(prog):
    p = prog if os.sep in prog else shutil.which(prog)
    if not p or not os.path.isfile(p):
        sys.exit(f"depurar: não achei {prog}")
    return os.path.abspath(p)


def comando(prog, args):
    """O que rodar e se é um script: o GDB só abre executáveis."""
    with open(prog, "rb") as f:
        cab = f.read(256)
    if cab[:4] == b"\x7fELF":
        maq = struct.unpack("<H" if cab[5] == 1 else ">H", cab[18:20])[0]
        esta = {"aarch64": 183, "x86_64": 62, "armv7l": 40}.get(os.uname().machine)
        if esta and maq != esta:
            ajuda = {62: "\nExperimente: box64 " + prog, 3: "\nExperimente: FEXInterpreter " + prog}.get(maq, "")
            sys.exit(f"depurar: {os.path.basename(prog)} é de outro processador, {MAQUINAS.get(maq, maq)}.{ajuda}")
        return [prog, *args], False
    if cab[:2] == b"#!":
        inter = cab[2:].split(b"\n")[0].decode(errors="replace").split()
        if os.path.basename(inter[0]) == "env" and len(inter) > 1:
            inter = [shutil.which(inter[1]) or inter[1], *inter[2:]]
        return [*inter, prog, *args], True
    if cab[:2] == b"MZ":
        sys.exit("depurar: é um programa de Windows; ele não roda direto aqui")
    sys.exit(f"depurar: {prog} não é um programa que dê para rodar")


def filhos(pid):
    """Os processos abaixo de pid, pelo /proc."""
    pais = {}
    for p in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{p}/stat") as f:
                pais.setdefault(int(f.read().rsplit(")", 1)[1].split()[1]), []).append(int(p))
        except (OSError, ValueError, IndexError):
            continue
    saida, fila = [], [pid]
    while fila:
        novos = pais.get(fila.pop(), [])
        saida += novos
        fila += novos
    return saida


def rodar(cmd, tempo, ao_estourar, **kw):
    """Roda até acabar; passado o tempo, chama ao_estourar(pid). Devolve (código, estourou)."""
    p = subprocess.Popen(cmd, **kw)
    passou = []

    def vigia():
        fim = time.time() + tempo
        while time.time() < fim:
            if p.poll() is not None:
                return
            time.sleep(0.2)
        passou.append(1)
        ao_estourar(p.pid)
        for _ in range(100):
            if p.poll() is not None:
                return
            time.sleep(0.2)
        for f in filhos(p.pid) + [p.pid]:
            try:
                os.kill(f, signal.SIGKILL)
            except OSError:
                pass

    t = threading.Thread(target=vigia, daemon=True)
    t.start()
    try:
        rc = p.wait()
    except KeyboardInterrupt:
        rc = p.wait()
    return rc, bool(passou)


def mandar(sinal):
    def f(pid):
        for x in filhos(pid):
            try:
                os.kill(x, sinal)
            except OSError:
                pass
    return f


# ─── Queda ──────────────────────────────────────────────────────────────────


def lugar(q):
    nome = q["funcao"] or "função sem nome"
    if q["arquivo"]:
        return f"{nome}, em {q['arquivo']}:{q['linha']}"
    return f"{nome}, em {os.path.basename(q['modulo'] or '?')} ({q['endereco']})"


def culpado(pilha):
    """O primeiro quadro que não é da biblioteca do sistema: é ali que se mexe."""
    for q in pilha:
        m = q["modulo"] or ""
        if q["arquivo"] and "/build/" not in q["arquivo"] and not q["arquivo"].startswith("./") or \
                m and not re.search(r"/(lib|usr/lib)/|ld-linux|linux-vdso", m):
            return q
    return None


def contar_parada(p, linhas):
    pilha = p.get("pilha") or []
    if "alvo" in p:
        linhas.append("  O endereço era " + ("nulo (0): um ponteiro que ninguém preencheu." if p["alvo"] < 4096 else hex(p["alvo"]) + "."))
    if pilha:
        linhas.append(f"  Parou em {lugar(pilha[0])}.")
        c = culpado(pilha)
        if c and c is not pilha[0]:
            linhas.append(f"  No código do programa: {lugar(c)}.")
        linhas.append("  Como chegou lá:")
        linhas += [f"    {i}. {lugar(q)}" for i, q in enumerate(pilha[:15])]
        if len(pilha) > 15:
            linhas.append(f"    … e mais {len(pilha) - 15}")
    if p.get("fonte") and pilha and pilha[0]["arquivo"]:
        linhas += ["  O código:"] + ["    " + li for li in p["fonte"].splitlines()[1:12]]
    elif p.get("codigo"):
        linhas += ["  As instruções:"] + ["    " + li for li in p["codigo"].splitlines()]
    if p.get("variaveis") and "No locals" not in p["variaveis"] and "No symbol" not in p["variaveis"]:
        linhas += ["  As variáveis ali:"] + ["    " + li[:160] for li in p["variaveis"].splitlines()[:15]]
    if (p.get("threads") or 1) > 1:
        linhas.append(f"  O programa tinha {p['threads']} threads; a pilha de todas está em queda.json.")


def ver_queda(cmd, script, pasta, tempo, nucleo=None):
    gdb = shutil.which("gdb")
    if not gdb:
        return ["Queda: sem o gdb nesta bancada (baixe os complementos)."]
    saida = os.path.join(pasta, "queda.json")
    env = {**os.environ, "DEPURAR_SAIDA": saida, "PYTHONDONTWRITEBYTECODE": "1"}
    if script:
        env["DEPURAR_FILHO"] = "1"
    if nucleo:
        env["DEPURAR_NUCLEO"] = "1"
    fim = ["-core", nucleo, cmd[0]] if nucleo else ["--args", *cmd]
    base = [gdb, "-q", "-nx", "-batch"]
    if os.path.isfile(os.path.join(AQUI, "proot.py")):
        base += ["-x", os.path.join(AQUI, "proot.py")]
    rc, passou = rodar([*base, "-x", os.path.join(AQUI, "relato.py"), *fim], tempo, mandar(signal.SIGINT), env=env)
    try:
        with open(saida) as f:
            r = json.load(f)
    except (OSError, ValueError):
        return [f"Queda: o GDB não terminou (saída {rc})."]
    if "queda" in r:
        p = r["queda"]
        s = p.get("sinal")
        if s in (None, "?") and r.get("numero"):
            try:
                s = signal.Signals(r["numero"]).name
            except ValueError:
                s = f"sinal {r['numero']}"
        linhas = ["O arquivo core mostra onde o programa parou." if nucleo else f"O programa CAIU ({s}): {SINAIS.get(s, 'recebeu esse sinal')}."]
        contar_parada(p, linhas)
        return linhas
    if "parado" in r:
        linhas = [f"O programa NÃO TERMINOU em {tempo} segundos" + (" (pode ser normal, se ele fica aberto)." if passou else ".")]
        contar_parada(r["parado"], linhas)
        return linhas
    if r.get("saida") is None:
        return ["Queda: o GDB não conseguiu rodar o programa: " + (r.get("erro") or f"saída {rc}")]
    return ["O programa terminou sem cair" + (f", mas avisou erro (saída {r['saida']})." if r["saida"] else " e sem avisar erro.")]


# ─── Memória ────────────────────────────────────────────────────────────────


def dono(pilha):
    """De uma pilha do heaptrack, a função do programa que pediu a memória."""
    quadros = []
    for li in pilha.splitlines():
        t = li.strip()
        if t.startswith("at ") and quadros:
            quadros[-1][1] = t[3:]
        elif t.startswith("in ") and quadros:
            quadros[-1][2] = t[3:]
        elif not re.search(r"consumed over|leaked over", t):
            quadros.append([t, "", ""])
    if not quadros:
        return "?"
    q = next((q for q in quadros if q[2] and not re.match(r"/(usr/)?lib", q[2])), quadros[0])
    return f"{q[0]}, em {q[1] or os.path.basename(q[2]) or '?'}"


def ver_memoria(cmd, pasta, tempo):
    if not shutil.which("heaptrack"):
        return ["Memória: sem o heaptrack nesta bancada (baixe os complementos)."]
    base = os.path.join(pasta, "memoria")
    with open(os.path.join(pasta, "memoria.log"), "w") as log:
        rc, _ = rodar(["heaptrack", "-o", base, *cmd], tempo, mandar(signal.SIGTERM), stdout=log, stderr=subprocess.STDOUT)
    arqs = [os.path.join(pasta, a) for a in os.listdir(pasta) if a.startswith("memoria") and re.search(r"\.(zst|gz)$", a)]
    if not arqs:
        return ["Memória: o heaptrack não registrou nada (programas estáticos ele não enxerga)."]
    r = subprocess.run(["heaptrack_print", "-f", arqs[0], "-l", "1", "-T", "0", "-a", "0"], capture_output=True, text=True, errors="replace")
    with open(os.path.join(pasta, "memoria.txt"), "w") as f:
        f.write(r.stdout)
    achado = {k: (m[1] if (m := re.search(rf"^{t}: (\S+)", r.stdout, re.M)) else None)
              for k, t in (("pico", "peak heap memory consumption"), ("vazou", "total memory leaked"), ("pedidos", "calls to allocation functions"))}
    if not achado["pico"]:
        return ["Memória: não consegui ler o registro do heaptrack."]
    if achado["pedidos"] == "0":
        return ["Memória: o programa parou antes de o heaptrack gravar o que mediu. Resolva a queda e rode de novo."]
    linhas = [f"Memória: chegou a {achado['pico']}, com {achado['pedidos']} pedidos; {achado['vazou']} nunca foram devolvidos."]
    if rc >= 128 or rc < 0:
        linhas.append("  O programa não terminou sozinho: o último pedaço pode ter ficado de fora.")
    for secao, titulo in (("PEAK MEMORY CONSUMERS", "Quem mais usou no pico"), ("MEMORY LEAKS", "Quem mais deixou sem devolver")):
        m = re.search(rf"^{secao}\n(.*?)(?=^[A-Z][A-Z ]{{8,}}$|^total runtime|\Z)", r.stdout, re.M | re.S)
        itens = re.findall(r"^(\S+) (?:peak memory consumed|leaked) over (\d+) calls from\n(.*?)(?=\n\n|\Z)", m[1] if m else "", re.M | re.S)
        if itens:
            linhas.append(f"  {titulo}:")
            linhas += [f"    {tam} em {n} pedido{'s' if n != '1' else ''}: {dono(quem)}" for tam, n, quem in itens[:5]]
    return linhas


# ─── Sistema ────────────────────────────────────────────────────────────────

RUIDO = re.compile(r"/nscd/|/ld\.so\.|glibc-hwcaps|/locale|gconv|/\.terminfo|/nls/|/etc/(nsswitch|suid-debug)|/proc/|/sys/|charset\.alias")


def ler_fim(arq, n=400):
    with open(arq, "rb") as f:
        f.seek(max(0, os.path.getsize(arq) - n))
        return f.read()


def ver_sistema(cmd, pasta, tempo):
    if not shutil.which("strace"):
        return ["Sistema: sem o strace nesta bancada (baixe os complementos)."]
    arq = os.path.join(pasta, "sistema.txt")
    with open(os.path.join(pasta, "sistema.log"), "w") as log:
        # -D: sem ele o strace às vezes trava na largada dentro do PRoot. Em
        # troca, o programa acaba antes de o strace fechar o registro.
        rodar(["strace", "-D", "-f", "-C", "-s", "256", "-o", arq, *cmd], tempo, mandar(signal.SIGTERM), stdout=log, stderr=subprocess.STDOUT)
    for _ in range(100):
        if os.path.exists(arq) and re.search(rb" total\s*$", ler_fim(arq)):
            break
        time.sleep(0.1)
    if not os.path.exists(arq):
        return ["Sistema: o strace não conseguiu rodar o programa (veja sistema.log)."]
    abertos, faltou, negado, rede, progs, tabela = set(), {}, {}, {}, [], []
    with open(arq, errors="replace") as f:
        for li in f:
            if tabela or li.startswith("% time"):
                tabela.append(li.rstrip())
                continue
            m = re.search(r"\b(open|openat|openat2|execve|access|faccessat2?|stat|statx|newfstatat|lstat|readlink|chdir)\((.*?)\) += (-?\d+)(?: (\w+))?", li)
            if m:
                cam = re.search(r'"((?:\\.|[^"\\])*)"', m[2])
                if not cam:
                    continue
                cam = cam[1]
                if m[1] == "execve" and m[3] == "0":
                    progs.append(cam)
                if m[3][0] != "-":
                    abertos.add(os.path.basename(cam))
                elif m[4] == "ENOENT":
                    faltou[cam] = faltou.get(cam, 0) + 1
                elif m[4] in ("EACCES", "EPERM", "EROFS"):
                    negado[cam] = m[4]
            elif m := re.search(r"\bconnect\(.*?(?:sin_port=htons\((\d+)\), sin_addr=inet_addr\(\"([^\"]+)\"\)|sun_path=@?\"([^\"]+)\").*?\) += (-?\d+)(?: (\w+))?", li):
                rede[m[3] or f"{m[2]}:{m[1]}"] = {"0": "ok"}.get(m[4]) or {"EINPROGRESS": "tentou"}.get(m[5], m[5])
    # Uma biblioteca procurada em dez pastas e achada na última não faltou.
    faltou = {c: n for c, n in faltou.items() if os.path.basename(c) not in abertos and not RUIDO.search(c)}
    rede = {c: e for c, e in rede.items() if not RUIDO.search(c)}
    linhas = []
    if faltou:
        linhas.append(f"  Procurou e não achou ({len(faltou)}):")
        linhas += [f"    {c}" + (f"  ({n} vezes)" if n > 1 else "") for c, n in sorted(faltou.items(), key=lambda i: -i[1])[:20]]
    if negado:
        linhas.append("  O sistema não deixou:")
        linhas += [f"    {c}  ({e})" for c, e in list(negado.items())[:15]]
    if rede:
        linhas.append("  Conexões:")
        linhas += [f"    {c}  ({e})" for c, e in list(rede.items())[:15]]
    if len(progs) > 1:
        linhas.append("  Programas que ele abriu: " + ", ".join(dict.fromkeys(progs[1:])))
    if len(tabela) > 3:
        linhas.append("  As chamadas que mais gastaram tempo:")
        linhas += ["    " + li for li in tabela[:7]]
    return ["Sistema: " + ("o que chamou a atenção:" if linhas else "nada fora do normal.")] + linhas


def main():
    a, so, tempo, nucleo = sys.argv[1:], None, 120, None
    while a and a[0].startswith("-"):
        op = a.pop(0)
        if op in ("-h", "--help", "--ajuda"):
            print(__doc__.strip())
            return 0
        if op == "--" or not a:
            break
        if op == "--so":
            so = a.pop(0).replace("ó", "o").replace("ê", "e").lower()
            if so not in ("queda", "memoria", "sistema"):
                sys.exit("depurar: --so queda, memoria ou sistema")
        elif op == "--tempo":
            tempo = max(1, int(a.pop(0)))
        elif op == "--nucleo":
            nucleo = os.path.abspath(a.pop(0))
        else:
            sys.exit(f"depurar: não conheço {op} (depurar --help)")
    if not a:
        print(__doc__.strip())
        return 2
    prog = achar(a[0])
    cmd, script = comando(prog, a[1:])
    base = os.path.abspath(os.path.join("depuracao", f"{os.path.basename(prog)}-{time.strftime('%Y%m%d-%H%M%S')}"))
    pasta, n = base, 1
    while os.path.exists(pasta):
        n += 1
        pasta = f"{base}-{n}"
    os.makedirs(pasta)
    partes = []
    if nucleo or so in (None, "queda"):
        dizer("1/3 onde ele cai (GDB)" if not (so or nucleo) else "onde ele cai (GDB)")
        partes.append(ver_queda(cmd, script, pasta, tempo, nucleo))
    if not nucleo and so in (None, "memoria"):
        dizer("2/3 a memória (heaptrack)" if not so else "a memória (heaptrack)")
        partes.append(ver_memoria(cmd, pasta, tempo))
    if not nucleo and so in (None, "sistema"):
        dizer("3/3 o que ele pede ao sistema (strace)" if not so else "o que ele pede ao sistema (strace)")
        partes.append(ver_sistema(cmd, pasta, tempo))
    texto = f"Depuração de {' '.join(a)}\n{time.strftime('%d/%m/%Y %H:%M')}\n\n" + "\n\n".join("\n".join(p) for p in partes) + "\n"
    if not nucleo:
        texto += f"\nPara ir passo a passo: pwndbg --args {' '.join(a)}\n"
    with open(os.path.join(pasta, "RELATORIO.txt"), "w", encoding="utf-8") as f:
        f.write(texto)
    print("\n" + texto + f"\nTudo em {pasta}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
