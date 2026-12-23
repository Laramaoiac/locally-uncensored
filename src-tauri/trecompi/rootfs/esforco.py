"""Quanto o motor pode gastar: núcleos, memória, tempo e tentativas, pelo aparelho e pelo calor dele.

O nível muda só o orçamento, nunca as regras: com menos esforço uma etapa pode não terminar, mas nenhuma
conferência fica mais frouxa.
"""

import collections
import contextlib
import os
import re
import signal
import threading
import time

Nivel = collections.namedtuple("Nivel", "nome nucleos ram horas caminhos")
NIVEIS = {  # parte dos núcleos, parte da RAM livre, horas por comando, jeitos de tentar a mesma coisa
    "N0": Nivel("leve", 0.25, 0.4, 1, 3),
    "N1": Nivel("médio", 0.5, 0.5, 2, 4),
    "N2": Nivel("forte", 1, 0.75, 4, 6),
    "N3": Nivel("máximo", 1, 0.75, 12, 99),
}
# O app escreve aqui o estado térmico que o Android informa (o motor sozinho não consegue ler).
ARQ_CALOR = os.environ.get("MOTOR_CALOR", "/workspace/.trecompi/calor")
NOMES_CALOR = ("normal", "morno", "quente", "muito quente", "no limite do calor", "superaquecido", "desligando")
QUENTE, MUITO_QUENTE = 2, 3
ESPERA_ESFRIAR = int(os.environ.get("MOTOR_ESPERA_CALOR", 600))
PARADO = int(os.environ.get("MOTOR_PARADO", 900))  # sem usar o processador nem escrever nada: travou
PASSO = float(os.environ.get("MOTOR_PASSO", 5))
GRACA = 5  # entre pedir para sair e derrubar
TIQUES = os.sysconf("SC_CLK_TCK")
TODOS = sorted(os.sched_getaffinity(0))


# ─── o que o aparelho tem ───────────────────────────────────────────────────


def _memoria(campo):
    try:
        with open("/proc/meminfo") as f:
            return next(int(x.split()[1]) for x in f if x.startswith(campo + ":")) // 1024
    except (OSError, StopIteration, ValueError):
        return 2048


def ram_livre_mb():
    return _memoria("MemAvailable")


def classe():
    """S, M, L ou XL, pelos núcleos e pela RAM do aparelho."""
    n, ram = os.cpu_count() or 1, _memoria("MemTotal") / 1024
    return "S" if n <= 2 or ram < 4 else "M" if n <= 4 or ram < 8 else "L" if n <= 8 or ram < 15 else "XL"


def _frequencia(n):
    try:
        with open(f"/sys/devices/system/cpu/cpu{n}/cpufreq/cpuinfo_max_freq") as f:
            return int(f.read())
    except (OSError, ValueError):
        return 0


def _numero(caminho):
    try:
        with open(caminho) as f:
            v = float(f.read())
    except (OSError, ValueError):
        return None
    v /= 1000 if v > 1000 else 10 if v > 200 else 1  # milésimos, décimos ou graus
    return v if 5 < v < 150 else None


def temperaturas(sys="/sys/class"):
    """(por fora, no chip), em graus, do que o sistema deixa ler. No Android sem root costuma vir vazio."""
    fora, chip = [], []
    for pasta, tipo in (("thermal", r"thermal_zone\d+"), ("power_supply", ".+")):
        try:
            nomes = [n for n in os.listdir(os.path.join(sys, pasta)) if re.fullmatch(tipo, n)]
        except OSError:
            continue
        for n in nomes:
            v = _numero(os.path.join(sys, pasta, n, "temp"))
            if v is None:
                continue
            if pasta == "power_supply":
                fora.append(v)
                continue
            try:
                with open(os.path.join(sys, pasta, n, "type")) as f:
                    t = f.read().lower()
            except OSError:
                continue
            if re.search(r"skin|batt|quiet|shell|case", t):
                fora.append(v)
            elif re.search(r"cpu|soc|gpu|tsens|pkg|core|\bap\b", t):
                chip.append(v)
    return max(fora, default=None), max(chip, default=None)


def calor():
    """O calor na escala do Android (0 normal, 2 quente, 3 muito quente...), ou None se não há como saber."""
    try:
        if time.time() - os.stat(ARQ_CALOR).st_mtime < 120:
            with open(ARQ_CALOR) as f:
                c = int(f.read().split()[0])
            return c if 0 <= c < len(NOMES_CALOR) else None
    except (OSError, ValueError, IndexError):
        pass
    fora, chip = temperaturas()
    if fora is None and chip is None:
        return None
    fora, chip = fora or 0, chip or 0
    return MUITO_QUENTE if fora >= 47 or chip >= 103 else QUENTE if fora >= 43 or chip >= 95 else 0


# ─── o orçamento ────────────────────────────────────────────────────────────


class Esforco:
    def __init__(self, pedido=None):
        self.pedido = pedido if pedido in NIVEIS else None
        self.classe = classe()
        self.base = int((self.pedido or ("N1" if self.classe == "S" else "N2"))[1])
        self.abaixo = 0  # níveis a menos, por uma etapa que não coube
        self.calor, self.pico = None, None

    @property
    def id(self):
        frio = self.calor is None or self.calor < QUENTE
        return "N%d" % max(0, self.base - self.abaixo - (0 if frio else 1 if self.calor == QUENTE else 9))

    @property
    def nivel(self):
        return NIVEIS[self.id]

    def nucleos(self):
        """Os núcleos que um comando pode usar agora: os lentos quando a ideia é esquentar menos."""
        if self.calor is not None and self.calor >= MUITO_QUENTE:
            n = 1
        else:
            n = max(1, round(len(TODOS) * self.nivel.nucleos))
        if n >= len(TODOS):
            return TODOS
        lentos = self.base == 0 or (self.calor or 0) >= QUENTE
        return sorted(sorted(TODOS, key=lambda c: (_frequencia(c), c), reverse=not lentos)[:n])

    def fios(self):
        """Quantas tarefas ao mesmo tempo: 1 GB de RAM livre para cada uma."""
        return max(1, min(len(self.nucleos()), ram_livre_mb() // 1024, int(os.environ.get("MOTOR_THREADS", 8))))

    def heap(self, teto=1 << 20):
        """Memória para um programa Java, em MB."""
        return max(1024, min(teto, int(ram_livre_mb() * self.nivel.ram)))

    def tempo(self):
        return int(os.environ.get("MOTOR_TEMPO_MAX") or self.nivel.horas * 3600)

    def aplicar(self):
        """Prende o motor, e o que ele abrir daqui em diante, aos núcleos do nível."""
        with contextlib.suppress(OSError):
            os.sched_setaffinity(0, self.nucleos())

    @contextlib.contextmanager
    def menos(self, niveis=1):
        self.abaixo += niveis
        self.aplicar()
        try:
            yield
        finally:
            self.abaixo -= niveis
            self.aplicar()

    def sentir(self):
        """Mede o calor. Devolve o que dizer se ele mudou de faixa."""
        antes, self.calor = self.calor or 0, calor()
        agora = self.calor or 0
        self.pico = self.calor if self.pico is None else max(self.pico, agora)
        if (agora >= QUENTE or antes >= QUENTE) and agora != antes:
            n = len(self.nucleos())
            return f"O aparelho está {NOMES_CALOR[agora]}: sigo com {n} núcleo{'s' if n > 1 else ''}."
        return None

    def antes_da_etapa(self, avisar):
        """Muito quente, espera esfriar; quente, segue com menos."""
        texto = self.sentir()
        if (self.calor or 0) >= MUITO_QUENTE:
            avisar(f"O aparelho está {NOMES_CALOR[self.calor]}: espero esfriar para seguir.")
            fim = time.monotonic() + ESPERA_ESFRIAR
            while (self.calor or 0) >= MUITO_QUENTE and time.monotonic() < fim:
                time.sleep(min(PASSO, 5))
                texto = self.sentir() or texto
        if texto:
            avisar(texto)
        self.aplicar()

    def json(self):
        return {"nivel": self.id, "nome": self.nivel.nome, "pedido": self.pedido, "classe": self.classe, "nucleos": len(self.nucleos()),
                "nucleos_livres": len(TODOS), "ram_livre_mb": ram_livre_mb(), "tarefas": self.fios(), "horas": round(self.tempo() / 3600, 2),
                "calor": self.calor, "pico_calor": self.pico}


# ─── um comando rodando ─────────────────────────────────────────────────────


def da_sessao(sessao):
    """[(pid, segundos de processador)] de tudo o que um comando abriu."""
    r = []
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                with open(f"/proc/{p}/stat") as f:
                    c = f.read().rsplit(")", 1)[1].split()
            except (OSError, IndexError):
                continue
            if c[3] == str(sessao):
                r.append((int(p), sum(map(int, c[11:15])) / TIQUES))
    return r


class Vigia(threading.Thread):
    """Olha um comando enquanto ele roda: passou do tempo, travou, ou o aparelho esquentou."""

    def __init__(self, p, esforco, avisar, rede=False):
        super().__init__(daemon=True)
        self.p, self.esforco, self.avisar = p, esforco, avisar
        self.tempo, self.parado = esforco.tempo(), 0 if rede else PARADO  # quem baixa pode ficar esperando o servidor
        self.motivo, self.travou = None, False
        self.linha = time.monotonic()  # a última vez que ele escreveu
        self.fim = threading.Event()

    def run(self):
        comeco = visto = time.monotonic()
        usado, saiu = 0.0, None
        while not self.fim.wait(min(PASSO, self.tempo / 4)):
            agora = time.monotonic()
            if self.p.poll() is not None:
                # O comando acabou e deixou alguém segurando a saída dele.
                saiu = saiu or agora
                if agora - saiu > 4 * PASSO:
                    self.sinal(signal.SIGKILL)
                    return
                continue
            if agora - comeco > self.tempo:
                return self.parar(f"passou de {self.tempo / 3600:.3g} h".replace(".", ","))
            if self.parado:
                cpu = sum(t for _, t in da_sessao(self.p.pid))
                if cpu - usado > 0.005 * (agora - visto) or cpu < usado or self.linha > visto:
                    visto, usado = agora, cpu
                elif agora - visto > self.parado:
                    self.travou = True
                    return self.parar(f"{self.parado / 60:.3g} min sem trabalhar nem escrever nada".replace(".", ","))
            texto = self.esforco.sentir()
            if texto:
                self.avisar(texto)
                self.frear()

    def sinal(self, s):
        with contextlib.suppress(OSError):
            os.killpg(self.p.pid, s)

    def parar(self, motivo):
        """Pede para sair, espera um pouco e derruba o que sobrar."""
        self.motivo = motivo
        self.sinal(signal.SIGTERM)
        fim = time.monotonic() + GRACA
        while time.monotonic() < fim and da_sessao(self.p.pid) and self.p.poll() is None:
            time.sleep(0.1)
        self.sinal(signal.SIGKILL)

    def frear(self):
        """Leva o que já está rodando para os núcleos de agora."""
        nucleos = self.esforco.nucleos()
        for pid, _ in da_sessao(self.p.pid):
            with contextlib.suppress(OSError):
                for t in os.listdir(f"/proc/{pid}/task"):
                    os.sched_setaffinity(int(t), nucleos)
