#!/usr/bin/env bash
# Trecompi Studio: bootstrap do Ollama numa VM do Google Colab.
#
# Executado pelo colab_power.rs via:
#   colab ssh -s <sessão> -- bash -c "<este script>" trecompi-bootstrap <MODELOS> <CTX> <PORTA> <gpu|cpu>
# Os parâmetros chegam como argv separados ($1 a $4), nunca interpolados no
# texto do script. MODELOS pode trazer reservas separadas por "|": vale o
# primeiro que baixar, e o marcador de pronto diz qual foi.
#
# Idempotente: rodar de novo numa VM que já tem o Ollama no ar só confere o
# modelo e imprime o marcador de pronto.
set -euo pipefail

MODELS="${1:?modelo ausente}"
CTX="${2:-32768}"
PORT="${3:-11434}"
HW="${4:-gpu}"
LOG=/content/ollama-serve.log

say() { printf '[trecompi] %s\n' "$*"; }

if [ "${HW}" = cpu ]; then
  say "CPU: $(nproc) núcleos, $(awk '/MemTotal/ {printf "%.0f", $2 / 1048576}' /proc/meminfo) GB de RAM"
elif ! command -v nvidia-smi >/dev/null 2>&1 || ! nvidia-smi -L >/dev/null 2>&1; then
  say "ERRO_SEM_GPU: a VM não expõe GPU NVIDIA"
  exit 20
else
  say "GPU: $(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | head -n1)"
fi

# O instalador oficial do Ollama precisa de zstd para desempacotar.
if ! command -v zstd >/dev/null 2>&1; then
  say "instalando zstd"
  DEBIAN_FRONTEND=noninteractive apt-get -qq update >/dev/null
  DEBIAN_FRONTEND=noninteractive apt-get -qq install -y zstd pciutils >/dev/null
fi

if ! command -v ollama >/dev/null 2>&1; then
  say "instalando Ollama (script oficial)"
  curl -fsSL https://ollama.com/install.sh | sh >/content/ollama-install.log 2>&1 \
    || { say "ERRO_INSTALL: ver /content/ollama-install.log"; tail -n 20 /content/ollama-install.log; exit 21; }
fi

alive() { curl -fsS "http://127.0.0.1:${PORT}/api/version" >/dev/null 2>&1; }

# Lê o stream JSON de /api/pull e imprime o andamento de cada camada.
PULL_PROGRESS='
import json, sys, time
status, pct, at = None, -5, 0.0
for raw in sys.stdin:
    try:
        m = json.loads(raw)
    except ValueError:
        continue
    if "error" in m:
        print("[trecompi] erro do pull: " + str(m["error"]))
        sys.exit(1)
    st, total, done = m.get("status", ""), m.get("total"), m.get("completed")
    if st != status:
        status, pct, at = st, -5, 0.0
        if not total:
            print("[trecompi] " + st)
    # Camadas pequenas (template, licença) não merecem porcentagem.
    if total and total >= 100_000_000 and done is not None:
        p, now = int(done * 100 / total), time.time()
        if p >= pct + 5 or now - at >= 30:
            print("[trecompi] baixando %d%% de %.1f GB" % (p, total / 1e9))
            pct, at = p, now
'

if ! alive; then
  say "subindo ollama serve em 127.0.0.1:${PORT}"
  # Só loopback: o celular chega pelo túnel SSH, nunca por porta pública.
  OLLAMA_HOST="127.0.0.1:${PORT}" \
  OLLAMA_KEEP_ALIVE=-1 \
  OLLAMA_CONTEXT_LENGTH="${CTX}" \
  OLLAMA_FLASH_ATTENTION=1 \
  OLLAMA_KV_CACHE_TYPE=q8_0 \
  nohup ollama serve >"${LOG}" 2>&1 &
  for _ in $(seq 1 60); do
    alive && break
    sleep 1
  done
  alive || { say "ERRO_SERVE: ollama não respondeu"; tail -n 30 "${LOG}"; exit 22; }
fi

export OLLAMA_HOST="127.0.0.1:${PORT}"
MODEL=""
IFS='|' read -r -a CANDIDATES <<<"${MODELS}"
for m in "${CANDIDATES[@]}"; do
  if ollama show "${m}" >/dev/null 2>&1; then
    MODEL="${m}"
    break
  fi
  say "baixando modelo ${m}"
  # Pela API, não pelo `ollama pull`: a barra de progresso do CLI é uma
  # linha só com códigos de terminal. Aqui sai uma linha a cada 5% ou 30 s.
  python3 -c 'import json, sys; print(json.dumps({"model": sys.argv[1]}))' "${m}" \
    | curl -fsSN "http://127.0.0.1:${PORT}/api/pull" -d @- \
    | python3 -u -c "${PULL_PROGRESS}" || true
  if ollama show "${m}" >/dev/null 2>&1; then
    MODEL="${m}"
    break
  fi
  say "não deu para baixar ${m}"
done
[ -n "${MODEL}" ] || { say "ERRO_PULL: ${MODELS}"; exit 23; }

# Carrega os pesos na VRAM agora, para a 1ª mensagem do chat não pagar o load.
curl -fsS "http://127.0.0.1:${PORT}/api/generate" \
  -d "{\"model\":\"${MODEL}\",\"prompt\":\"\",\"keep_alive\":-1}" >/dev/null \
  || { say "ERRO_LOAD: ${MODEL}"; tail -n 30 "${LOG}"; exit 24; }

say "TRECOMPI_READY model=${MODEL} port=${PORT}"
