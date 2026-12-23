"""Lido pelo GDB a mando do depurar.py: roda o programa e escreve em JSON onde ele parou.

DEPURAR_SAIDA  o arquivo do JSON
DEPURAR_NUCLEO 1 quando é um arquivo core (não há o que rodar)
"""
import json
import os

import gdb

FATAIS = {"SIGSEGV", "SIGABRT", "SIGBUS", "SIGFPE", "SIGILL", "SIGSYS", "SIGTRAP"}
paradas = []  # (sinal, relato) da última parada de cada tipo
fim = {}


def seguro(f, padrao=None):
    try:
        return f()
    except Exception:
        return padrao


def quadro(f):
    linha = seguro(f.find_sal)
    arq = linha.symtab.fullname() if linha and linha.symtab else None
    return {"funcao": f.name(), "arquivo": arq, "linha": linha.line if arq else None, "endereco": hex(f.pc()),
            "modulo": seguro(lambda: gdb.solib_name(f.pc())) or seguro(lambda: gdb.current_progspace().filename)}


def pilha(teto=40):
    f, saida = seguro(gdb.newest_frame), []
    while f is not None and len(saida) < teto:
        saida.append(quadro(f))
        f = seguro(f.older)
    return saida


def mostra(cmd):
    return seguro(lambda: gdb.execute(cmd, to_string=True).rstrip(), "")


def relatar(sinal):
    r = {"sinal": sinal, "pilha": pilha(), "codigo": mostra("x/6i $pc"), "registradores": mostra("info registers"),
         "fonte": mostra("list *$pc"), "variaveis": mostra("info locals")}
    alvo = seguro(lambda: int(gdb.parse_and_eval("(unsigned long)$_siginfo._sifields._sigfault.si_addr")))
    if sinal in ("SIGSEGV", "SIGBUS") and alvo is not None:
        r["alvo"] = alvo
    r["threads"] = seguro(lambda: len(gdb.selected_inferior().threads()), 1)
    if r["threads"] > 1:
        r["outras"] = mostra("thread apply all -q bt 12")[:20000]
    return r


def parou(ev):
    if isinstance(ev, gdb.SignalEvent):
        paradas.append(relatar(ev.stop_signal))


def saiu(ev):
    if hasattr(ev, "exit_code"):
        fim["codigo"] = ev.exit_code


def ultimo_sinal():
    v = seguro(lambda: gdb.convenience_variable("_exitsignal"))
    return int(v) if v is not None else None


def rodar():
    gdb.events.stop.connect(parou)
    gdb.events.exited.connect(saiu)
    gdb.execute("handle SIGPIPE SIGALRM SIGVTALRM SIGPROF SIGCHLD SIGUSR1 SIGUSR2 SIGWINCH SIG32 SIG33 SIG34 nostop noprint pass", to_string=True)
    try:
        gdb.execute("run")
        # Mono, Java e .NET usam o SIGSEGV por dentro: só é queda se o programa
        # morrer quando recebe o sinal de volta.
        while gdb.selected_inferior().pid and paradas and paradas[-1]["sinal"] in FATAIS and len(paradas) < 60:
            gdb.execute("continue")
    except gdb.error as e:
        fim["erro"] = str(e)
    if gdb.selected_inferior().pid:
        return {"parado": paradas[-1] if paradas else relatar("?")}
    s = ultimo_sinal()
    if s is not None:
        return {"queda": paradas[-1] if paradas else {"sinal": None, "pilha": []}, "numero": s}
    return {"saida": fim.get("codigo")}


for c in ("set pagination off", "set confirm off", "set print thread-events off", "set print elements 80", "set print frame-arguments all",
          "set debuginfod enabled off", "set width 0"):
    seguro(lambda c=c: gdb.execute(c, to_string=True))
if os.environ.get("DEPURAR_FILHO"):
    gdb.execute("set follow-fork-mode child")
r = {"queda": relatar(mostra("info program") and "core")} if os.environ.get("DEPURAR_NUCLEO") else rodar()
r["erro"] = fim.get("erro")
with open(os.environ["DEPURAR_SAIDA"], "w") as f:
    json.dump(r, f)
if seguro(lambda: gdb.selected_inferior().pid) and not os.environ.get("DEPURAR_NUCLEO"):
    seguro(lambda: gdb.execute("kill"))
