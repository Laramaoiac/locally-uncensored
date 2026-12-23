# Dentro do PRoot (o Linux do celular) o programa nasce pelo carregador do
# PRoot, e o GDB calcula o endereço dele cedo demais: a pilha sai sem nomes
# ("0x0000... in ?? ()"). Aqui, na primeira parada, o endereço certo é lido de
# /proc/PID/maps. Fora do PRoot os dois endereços são iguais e nada muda.
import gdb


def _base(pid, exe):
    """O começo do primeiro trecho do programa na memória, ou None."""
    with open(f"/proc/{pid}/maps") as f:
        ini = [int(li.split("-")[0], 16) for li in f if li.rstrip().endswith(exe)]
    return min(ini) if ini else None


def _elf(exe):
    """(ponto de entrada, endereço do primeiro PT_LOAD, se muda de lugar)"""
    with open(exe, "rb") as f:
        c = f.read(4096)
    if c[:4] != b"\x7fELF":
        return None
    b64, ordem = c[4] == 2, "little" if c[5] == 1 else "big"
    n = lambda o, t: int.from_bytes(c[o:o + t], ordem)
    p = 8 if b64 else 4
    ph, tam, qtd = n(24 + p, p), n(24 + 3 * p + 6, 2), n(24 + 3 * p + 8, 2)
    for i in range(qtd):
        o = ph + i * tam
        if n(o, 4) == 1:
            return n(24, p), n(o + (16 if b64 else 8), p), n(16, 2) == 3
    return None


class _Acerto:
    pid = 0

    def parou(self, _ev=None):
        try:
            pid = gdb.selected_inferior().pid
            exe = gdb.current_progspace().filename
            if pid <= 0 or pid == self.pid or not exe:
                return
            self.pid = pid
            elf, base = _elf(exe), _base(pid, exe)
            if not elf or base is None or not elf[2]:
                return
            desloc = base - (elf[1] & ~0xFFF)
            agora = gdb.execute("info files", to_string=True)
            if f"Entry point: {elf[0] + desloc:#x}" in agora:
                return
            confirma = gdb.parameter("confirm")
            gdb.execute("set confirm off", to_string=True)
            try:
                gdb.execute(f"symbol-file -o {desloc:#x} {exe}", to_string=True)
                gdb.execute(f"exec-file {exe}", to_string=True)
                gdb.execute("sharedlibrary", to_string=True)
            finally:
                gdb.execute(f"set confirm {'on' if confirma else 'off'}", to_string=True)
        except (OSError, gdb.error, IndexError):
            pass


_acerto = _Acerto()
gdb.events.stop.connect(_acerto.parou)
