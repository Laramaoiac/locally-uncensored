//! Trecompi Studio: controle de GPU no Google Colab a partir do celular.
//!
//! Tudo roda dentro do Debian do PRoot, pelo `google-colab-cli` oficial
//! (pacote `google-colab-cli`, comando `colab`):
//!
//! * login: o CLI não tem um subcomando `login`. O primeiro comando que precisa de
//!   credencial abre o fluxo OAuth de "copiar e colar": imprime uma URL em
//!   stderr e espera o código em stdin. [`ColabPower::begin_login`] devolve
//!   essa URL para a interface e [`ColabPower::finish_login`] entrega o código.
//!   O token fica no keyring do Python; dentro do PRoot não há Secret Service,
//!   então o backend é `keyrings.alt` em arquivo (`PYTHON_KEYRING_BACKEND`).
//! * `colab new -s <sessão> --gpu L4|T4`, `colab sessions`, `colab status`,
//!   `colab usage`, `colab stop`.
//! * bootstrap: `colab ssh -s <sessão> -- bash -c <script> ...` instala o
//!   Ollama, sobe `ollama serve` só em loopback, baixa e carrega o modelo.
//! * túnel: OpenSSH com o próprio `colab ssh --proxy-mode` como ProxyCommand,
//!   encaminhando `127.0.0.1:<porta local>` do celular para o Ollama da VM.
//!   O PRoot divide a rede com o app, então o chat alcança
//!   `http://127.0.0.1:11434/v1` direto.
//! * renovação: o token de proxy do runtime vale cerca de 1 h. O supervisor
//!   derruba e recria o túnel antes disso (`renew_after`, padrão 50 min), e
//!   também quando o túnel cai ou a sonda de saúde falha três vezes seguidas.
//!   Cada nova conexão do ProxyCommand busca um token novo.
//!
//! Este módulo não depende do Tauri. Os comandos `#[tauri::command]` e o
//! registro em `lib.rs` ficam num módulo fino separado.

use std::collections::HashMap;
use std::path::Path;
use std::process::Stdio;
use std::sync::Arc;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use tokio::io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin};
use tokio::sync::{broadcast, Mutex, Notify};
use tokio::task::JoinHandle;

/// Script executado na VM. Fica num arquivo próprio para poder ser lido e
/// testado com `bash -n` sem compilar o app.
pub const BOOTSTRAP_SCRIPT: &str = include_str!("../trecompi/bootstrap_qwen4.sh");

/// Marcador que o bootstrap_qwen4.sh imprime quando o modelo já está carregado na VRAM.
const READY_MARKER: &str = "TRECOMPI_READY";

/// Instalador da bancada de recompilação na VM (bootstrap_workbench.sh).
pub const BENCH_SCRIPT: &str = include_str!("../trecompi/bench_colab.sh");
const BENCH_READY: &str = "TRECOMPI_BENCH_READY";
const BENCH_ERROR: &str = "ERRO_BANCADA:";
/// Os dois repositórios privados da bancada vão do celular para a VM pelo
/// stdin do `colab ssh`; a VM não tem como baixá-los do GitHub.
const BENCH_PIPE: &str = r#"set -o pipefail
tar -C /opt/workbench -cf - antigravity-workbench-backup bancada-workbench-apk |
  "$1" ssh -s "$2" -i "$3" -- bash -c "$4" trecompi-bench"#;

/// Ambiente extra de todo `colab`: traceback padrão do Python em vez do
/// quadro do rich, para a última linha do stderr ser a exceção.
const CLI_ENV: &[(&str, &str)] = &[("TYPER_STANDARD_TRACEBACK", "1"), ("_TYPER_STANDARD_TRACEBACK", "1")];

/// Por quanto tempo um saldo consultado poupa o próximo `colab usage`.
const USAGE_FRESH: Duration = Duration::from_secs(60);

/// Como entrar no Debian: o mesmo caminho do shell do agente (proot_bridge.rs).
pub use crate::proot_bridge::RootfsExec;

// ─────────────────────────────────────────────────────────────────────────────
// Configuração
// ─────────────────────────────────────────────────────────────────────────────

/// O hardware da VM. `Cpu` é a VM sem acelerador (`colab new` sem `--gpu`):
/// gasta bem menos Compute Units, roda as ferramentas da Nuvem e um modelo
/// pequeno para o chat.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "UPPERCASE")]
pub enum ColabGpu {
    L4,
    T4,
    Cpu,
}

impl ColabGpu {
    pub fn as_flag(self) -> &'static str {
        match self {
            ColabGpu::L4 => "L4",
            ColabGpu::T4 => "T4",
            ColabGpu::Cpu => "CPU",
        }
    }

    pub fn is_cpu(self) -> bool {
        self == ColabGpu::Cpu
    }

    /// O campo `Hardware:` do `colab status` (`CPU` para a VM sem acelerador).
    /// Uma GPU que o app não pede (A100, H100, G4) usa o modelo da T4.
    fn from_status(hardware: &str) -> Self {
        let h = hardware.to_uppercase();
        if h.contains("L4") {
            ColabGpu::L4
        } else if h.contains("CPU") || h.contains("NONE") || h.trim().is_empty() {
            ColabGpu::Cpu
        } else {
            ColabGpu::T4
        }
    }
}

/// Modelos para a VM de CPU, em ordem de preferência: o bootstrap tenta o
/// próximo se o anterior não baixar. 4B cabe nos 12 GB da VM padrão.
/// Código de erro do bootstrap quando a VM da sessão não aceita mais SSH.
const VM_SEM_SSH: &str = "VM_SEM_SSH";

pub const CPU_MODELS: &str = "huihui_ai/qwen3-abliterated:4b|qwen3:4b";

/// Tag do Ollama escolhida para o Trecompi (ollama.com/huihui_ai/qwen4-abliterated).
/// Atenção: a página de tags lista 38 GB para ela, mais que os 24 GB da L4;
/// o Ollama divide entre VRAM e RAM da VM.
pub const QWEN4_ABLITERATED_IQ3_XXS: &str = "huihui_ai/Qwen4-abliterated:35b-a3b-ISTA-GSQ-RCO-IQ3_XXS";

/// Lido do bloco `colab` do `profiles.json` (profile_router.rs).
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct ColabConfig {
    /// Nome da sessão no CLI (`-s`).
    pub session: String,
    /// GPU pedida primeiro. Se o Colab recusar, tenta `fallback_gpu`.
    pub gpu: ColabGpu,
    pub fallback_gpu: Option<ColabGpu>,
    /// Modelo por GPU, no formato que o `ollama pull` aceita
    /// (`hf.co/<repo>:<quant>` ou uma tag da biblioteca do Ollama).
    pub models: HashMap<ColabGpu, String>,
    /// Contexto do `ollama serve` (OLLAMA_CONTEXT_LENGTH).
    pub context: u32,
    /// O mesmo na VM de CPU, menor: lá cada token do prompt custa caro.
    pub cpu_context: u32,
    /// Porta do Ollama na VM.
    pub remote_port: u16,
    /// Porta em 127.0.0.1 no celular.
    pub local_port: u16,
    /// Caminho absoluto do `colab` dentro do rootfs. Absoluto porque o
    /// ProxyCommand do ssh roda num shell sem login.
    pub colab_bin: String,
    /// Chave ed25519 usada no `colab ssh` (o servidor recusa RSA).
    pub ssh_key: String,
    /// Recria o túnel depois deste tempo (antes do token de 60 min vencer).
    pub renew_after_secs: u64,
    /// Abaixo deste saldo (compute units) o modo pago não sobe a GPU.
    pub min_compute_units: f64,
    /// Para a VM sozinho se o túnel ficar este tempo sem uso. 0 desliga.
    pub idle_stop_secs: u64,
}

impl Default for ColabConfig {
    fn default() -> Self {
        let mut models = HashMap::new();
        models.insert(ColabGpu::L4, QWEN4_ABLITERATED_IQ3_XXS.to_string());
        models.insert(ColabGpu::T4, QWEN4_ABLITERATED_IQ3_XXS.to_string());
        models.insert(ColabGpu::Cpu, CPU_MODELS.to_string());
        Self {
            session: "trecompi".into(),
            gpu: ColabGpu::L4,
            fallback_gpu: Some(ColabGpu::T4),
            models,
            context: 32768,
            cpu_context: 16384,
            remote_port: 11434,
            local_port: 11434,
            colab_bin: "/root/.local/bin/colab".into(),
            ssh_key: "/root/.ssh/id_ed25519".into(),
            renew_after_secs: 50 * 60,
            min_compute_units: 0.5,
            idle_stop_secs: 0,
        }
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Tipos de resultado e erro
// ─────────────────────────────────────────────────────────────────────────────

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ColabUsage {
    pub balance: f64,
    pub rate_per_hour: f64,
    pub active_assignments: u32,
}

impl ColabUsage {
    /// Horas restantes no ritmo atual (None quando nada está consumindo).
    pub fn hours_left(&self) -> Option<f64> {
        (self.rate_per_hour > 0.0).then(|| self.balance / self.rate_per_hour)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ColabSessionInfo {
    pub name: String,
    pub endpoint: String,
    pub hardware: String,
    pub status: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum ColabError {
    /// O CLI pediu login (fluxo OAuth copiar e colar).
    NeedsLogin,
    /// Saldo abaixo do mínimo configurado.
    LowBalance { balance: f64, minimum: f64 },
    /// O Colab negou a GPU (cota, entitlement, capacidade, limite de sessões).
    GpuRefused { gpu: String, detail: String },
    /// O script de bootstrap falhou na VM.
    Bootstrap { code: String, detail: String },
    /// O túnel não ficou saudável.
    Tunnel { detail: String },
    /// O processo nem chegou a rodar (PRoot, rootfs ausente...).
    Spawn { detail: String },
    /// Qualquer outra saída de erro do CLI.
    Cli { command: String, exit: Option<i32>, detail: String },
    /// A instalação da bancada na VM não terminou.
    Bench { detail: String },
    /// Já existe uma operação de ligar/desligar em andamento.
    Busy,
    /// "Desligar GPU" interrompeu o "Ligar GPU".
    Cancelled,
}

impl std::fmt::Display for ColabError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ColabError::NeedsLogin => write!(f, "Colab: é preciso entrar na conta Google"),
            ColabError::LowBalance { balance, minimum } => {
                write!(f, "Colab: saldo {balance:.2} CU, abaixo do mínimo {minimum:.2} CU")
            }
            ColabError::GpuRefused { gpu, detail } => write!(f, "Colab recusou a GPU {gpu}: {detail}"),
            ColabError::Bootstrap { code, detail } => write!(f, "Bootstrap do Ollama falhou ({code}): {detail}"),
            ColabError::Tunnel { detail } => write!(f, "Túnel com o Colab falhou: {detail}"),
            ColabError::Spawn { detail } => write!(f, "Não foi possível iniciar o processo: {detail}"),
            ColabError::Cli { command, exit: Some(code), detail } => {
                write!(f, "colab {command} saiu com código {code}: {detail}")
            }
            ColabError::Cli { command, exit: None, detail } => write!(f, "colab {command}: {detail}"),
            ColabError::Bench { detail } => write!(f, "Bancada na VM: {detail}"),
            ColabError::Busy => write!(f, "Colab: já há uma operação em andamento"),
            ColabError::Cancelled => write!(f, "Colab: o início da GPU foi cancelado"),
        }
    }
}

impl std::error::Error for ColabError {}

/// Fase atual, para a barra superior do chat.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "phase", rename_all = "camelCase")]
pub enum ColabPhase {
    Off,
    AwaitingLogin { url: String },
    /// Saldo, chave ssh e sessão existente, antes de pedir a VM.
    Checking,
    Allocating { gpu: String },
    Bootstrapping { gpu: String, model: String },
    Tunneling,
    Ready { gpu: String, model: String, base_url: String },
    Stopping,
    Failed { error: ColabError },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "event", rename_all = "camelCase")]
pub enum ColabEvent {
    Phase { phase: ColabPhase },
    /// Uma linha de progresso do bootstrap ou do CLI.
    Log { line: String },
    Usage { usage: ColabUsage },
    TunnelRenewed { reason: String },
}

// ─────────────────────────────────────────────────────────────────────────────
// Parsing da saída do CLI
// ─────────────────────────────────────────────────────────────────────────────

/// `colab usage` imprime exatamente três linhas rotuladas
/// (colab_cli/consumption.py, `format_consumption_status`).
///
/// O rótulo pode vir no meio da linha: no login o `input()` do CLI escreve
/// o prompt no stdout sem quebra de linha, e a primeira linha chega como
/// `Enter the authorization code: Current balance: ...`.
pub fn parse_usage(text: &str) -> Option<ColabUsage> {
    fn number_after<'a>(text: &'a str, label: &str) -> Option<&'a str> {
        let rest = text.lines().find_map(|l| l.find(label).map(|i| &l[i + label.len()..]))?;
        rest.trim().split(|c: char| c.is_whitespace() || c == '/').next()
    }
    let balance = number_after(text, "Current balance:")?.parse().ok()?;
    let rate = number_after(text, "Usage rate:")?.parse().ok()?;
    let active = number_after(text, "Active assignments:")
        .and_then(|n| n.parse::<f64>().ok())
        .map(|n| n as u32)
        .unwrap_or(0);
    Some(ColabUsage { balance, rate_per_hour: rate, active_assignments: active })
}

/// Linhas `[name] endpoint | Hardware: X | Shape: Y | Variant: Z[ | Status: W]`
/// de `colab sessions` e `colab status` (`_format_session_line`).
pub fn parse_session_lines(text: &str) -> Vec<ColabSessionInfo> {
    text.lines()
        .filter_map(|line| {
            let line = line.trim();
            let rest = line.strip_prefix('[')?;
            let (name, rest) = rest.split_once(']')?;
            let mut parts = rest.split('|').map(str::trim);
            let endpoint = parts.next()?.to_string();
            let mut hardware = String::new();
            let mut status = None;
            for p in parts {
                if let Some(v) = p.strip_prefix("Hardware:") {
                    hardware = v.trim().to_string();
                } else if let Some(v) = p.strip_prefix("Status:") {
                    status = Some(v.trim().to_string());
                }
            }
            Some(ColabSessionInfo { name: name.to_string(), endpoint, hardware, status })
        })
        .collect()
}

/// A URL de autorização que o fluxo OAuth imprime em stderr.
fn find_auth_url(line: &str) -> Option<String> {
    let t = line.trim();
    (t.starts_with("https://accounts.google.com/") && t.contains("oauth")).then(|| t.to_string())
}

fn looks_like_login_prompt(text: &str) -> bool {
    text.contains("To authorize colab-cli") || text.contains("Enter the authorization code")
}

/// O CLI conseguiu o token mas não o gravou: o próximo comando pediria login de novo.
const TOKEN_NOT_SAVED: &str = "Could not save the OAuth token";

/// O que o `colab usage` do login disse de fato, sem as linhas do próprio
/// fluxo OAuth (URL, instruções, prompt) que não explicam nada.
fn login_cause(stdout: &str, stderr: &str) -> Option<String> {
    const NOISE: [&str; 3] = ["To authorize colab-cli", "After approving, Google", "https://accounts.google.com/"];
    let lines: Vec<String> = stderr
        .lines()
        .chain(stdout.lines())
        .map(|l| l.replace("Enter the authorization code:", "").trim().to_string())
        .filter(|l| !l.is_empty() && !NOISE.iter().any(|n| l.contains(n)))
        .collect();
    let cause = lines
        .iter()
        .rev()
        .find(|l| l.contains("Error") || l.contains("error") || l.starts_with("Warning:"))
        .or(lines.last())?;
    Some(match login_hint(&format!("{stderr}\n{stdout}")) {
        Some(hint) => format!("{hint} — {cause}"),
        None => cause.clone(),
    })
}

fn login_failure_detail(stdout: &str, stderr: &str, status: &str) -> String {
    login_cause(stdout, stderr).unwrap_or_else(|| format!("o colab saiu sem mensagem ({status})"))
}

/// Explicação em português para as falhas conhecidas da troca do código.
fn login_hint(text: &str) -> Option<&'static str> {
    if text.contains("invalid_grant") {
        Some("código inválido, expirado ou já usado: toque em \"Abrir login\" e cole o código novo")
    } else if text.contains("CERTIFICATE_VERIFY_FAILED") || text.contains("SSLError") {
        Some("o TLS falhou dentro do Debian: falta o bundle /etc/ssl/certs/ca-certificates.crt")
    } else if ["Temporary failure in name resolution", "Name or service not known", "NameResolutionError"]
        .iter()
        .any(|m| text.contains(m))
    {
        Some("sem DNS dentro do Debian: confira /etc/resolv.conf")
    } else if text.contains("No module named 'keyrings") || text.contains("No recommended backend") {
        Some("o keyring do Python não carregou (falta o pacote keyrings.alt no /opt/venv)")
    } else {
        None
    }
}

/// Mensagens de `colab new` que significam "GPU negada" (colab_cli/commands/session.py).
fn looks_like_gpu_refusal(text: &str) -> bool {
    const MARKERS: [&str; 5] = [
        "Allocation refused",
        "quota or entitlement",
        "temporarily unavailable",
        "Backend rejected accelerator",
        "timed out",
    ];
    MARKERS.iter().any(|m| text.contains(m))
}

/// `ERRO_<CODIGO>` impresso pelo bootstrap_qwen4.sh.
/// O `colab ssh` não achou o SSH da VM: ela foi encerrada ou trocada, mas
/// ainda aparece no `colab status` (404), ou o token dela não vale mais (401).
/// Nos dois casos o próprio CLI manda pedir outra com `colab new`.
fn vm_lost_ssh(text: &str) -> bool {
    text.contains("does not expose the /colab/ssh endpoint") || text.contains("runtime-proxy token is invalid")
}

fn bootstrap_error_code(text: &str) -> Option<String> {
    text.lines().find_map(|l| {
        let i = l.find("ERRO_")?;
        let code: String = l[i..].chars().take_while(|c| c.is_ascii_uppercase() || *c == '_').collect();
        Some(code)
    })
}

/// Saída de um leitor de pipe cujo processo já terminou. Um neto que herdou
/// o pipe poderia segurá-lo aberto, por isso não espera mais que 2 s.
async fn join_output(reader: JoinHandle<String>) -> String {
    match tokio::time::timeout(Duration::from_secs(2), reader).await {
        Ok(Ok(text)) => text,
        _ => String::new(),
    }
}

/// O primeiro de uma lista de modelos com reservas (`a|b`).
fn first_model(models: &str) -> &str {
    models.split('|').next().unwrap_or(models).trim()
}

/// O modelo que o bootstrap carregou: `TRECOMPI_READY model=<m> port=<p>`.
fn ready_model_of(line: &str) -> Option<&str> {
    let rest = &line[line.find("model=")? + "model=".len()..];
    let model = rest.split_whitespace().next()?;
    (!model.is_empty()).then_some(model)
}

/// Tira as sequências de controle de terminal (cor, cursor, barra de
/// progresso) que o `ollama pull` e o ssh escrevem mesmo sem TTY.
pub(crate) fn strip_ansi(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '\u{1b}' => match chars.next() {
                // CSI: ESC [ parâmetros ... letra final.
                Some('[') => {
                    for f in chars.by_ref() {
                        if ('@'..='~').contains(&f) {
                            break;
                        }
                    }
                }
                // OSC: ESC ] ... BEL ou ESC \.
                Some(']') => {
                    while let Some(f) = chars.next() {
                        if f == '\u{7}' || (f == '\u{1b}' && chars.next_if_eq(&'\\').is_some()) {
                            break;
                        }
                    }
                }
                _ => {}
            },
            '\t' => out.push(' '),
            c if c.is_control() => {}
            c => out.push(c),
        }
    }
    out
}

/// Quanto levou uma etapa, para o registro: "0,8 s", "12 s", "3 min 05 s".
fn took(since: Instant) -> String {
    elapsed_text(since.elapsed())
}

fn elapsed_text(d: Duration) -> String {
    let ms = d.as_millis();
    if ms < 9_950 {
        let tenths = (ms + 50) / 100;
        return format!("{},{} s", tenths / 10, tenths % 10);
    }
    let s = (ms + 500) / 1000;
    if s < 60 {
        format!("{s} s")
    } else {
        format!("{} min {:02} s", s / 60, s % 60)
    }
}

fn tail(text: &str, lines: usize) -> String {
    let v: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
    v[v.len().saturating_sub(lines)..].join("\n")
}

// ─────────────────────────────────────────────────────────────────────────────
// Controlador
// ─────────────────────────────────────────────────────────────────────────────

struct PendingLogin {
    child: Child,
    stdin: ChildStdin,
    /// stdout inteiro do `colab usage`, para parsear o saldo depois do código.
    stdout: JoinHandle<String>,
    /// stderr inteiro (fora a URL): é onde o CLI explica por que recusou.
    stderr: JoinHandle<String>,
}

struct Tunnel {
    supervisor: JoinHandle<()>,
}

struct Inner {
    phase: ColabPhase,
    login: Option<PendingLogin>,
    tunnel: Option<Tunnel>,
    last_usage: Option<ColabUsage>,
    /// Quando o `last_usage` veio de um `colab usage` que deu certo; `None`
    /// quando ele não serve para pular a próxima consulta.
    usage_at: Option<Instant>,
    /// Atualizado pelo profile_router a cada requisição que passa pelo túnel.
    last_traffic: Instant,
    /// O último pedido foi de CPU: o `ensure_ready` do keep-alive repete o mesmo.
    want_cpu: bool,
}

/// Dono único do ciclo de vida da GPU. Barato de clonar.
#[derive(Clone)]
pub struct ColabPower {
    exec: Arc<RootfsExec>,
    cfg: Arc<Mutex<ColabConfig>>,
    inner: Arc<Mutex<Inner>>,
    /// Impede dois `power_on`/`power_off` simultâneos.
    op_lock: Arc<Mutex<()>>,
    /// Um `colab usage` por vez.
    usage_lock: Arc<Mutex<()>>,
    /// `power_off` interrompe um `power_on` em andamento por aqui.
    cancel: Arc<Notify>,
    /// Uma instalação da bancada por vez.
    bench_lock: Arc<Mutex<()>>,
    events: broadcast::Sender<ColabEvent>,
    http: reqwest::Client,
}

impl ColabPower {
    pub fn new(exec: RootfsExec, cfg: ColabConfig) -> Self {
        let (events, _) = broadcast::channel(256);
        let http = reqwest::Client::builder()
            .timeout(Duration::from_secs(5))
            .no_proxy()
            .build()
            .expect("reqwest client sem TLS customizado não falha");
        Self {
            exec: Arc::new(exec),
            cfg: Arc::new(Mutex::new(cfg)),
            inner: Arc::new(Mutex::new(Inner {
                phase: ColabPhase::Off,
                login: None,
                tunnel: None,
                last_usage: None,
                usage_at: None,
                last_traffic: Instant::now(),
                want_cpu: false,
            })),
            op_lock: Arc::new(Mutex::new(())),
            usage_lock: Arc::new(Mutex::new(())),
            bench_lock: Arc::new(Mutex::new(())),
            cancel: Arc::new(Notify::new()),
            events,
            http,
        }
    }

    pub fn subscribe(&self) -> broadcast::Receiver<ColabEvent> {
        self.events.subscribe()
    }

    pub async fn config(&self) -> ColabConfig {
        self.cfg.lock().await.clone()
    }

    pub async fn set_config(&self, cfg: ColabConfig) {
        *self.cfg.lock().await = cfg;
    }

    pub async fn phase(&self) -> ColabPhase {
        self.inner.lock().await.phase.clone()
    }

    pub async fn last_usage(&self) -> Option<ColabUsage> {
        self.inner.lock().await.last_usage.clone()
    }

    /// Base OpenAI-compatível do túnel, só quando está pronto.
    pub async fn ready_base_url(&self) -> Option<String> {
        match &self.inner.lock().await.phase {
            ColabPhase::Ready { base_url, .. } => Some(base_url.clone()),
            _ => None,
        }
    }

    /// Modelo carregado na VM, só quando está pronto.
    pub async fn ready_model(&self) -> Option<String> {
        match &self.inner.lock().await.phase {
            ColabPhase::Ready { model, .. } => Some(model.clone()),
            _ => None,
        }
    }

    /// Pronto e respondendo agora pelo túnel.
    pub async fn is_healthy(&self) -> bool {
        let port = self.cfg.lock().await.local_port;
        self.ready_base_url().await.is_some() && Self::healthy(&self.http, port).await
    }

    /// Garante GPU + túnel no ar: não faz nada se já está saudável, senão
    /// roda `power_on` (que reaproveita a sessão existente e o Ollama que já
    /// estiver rodando na VM).
    pub async fn ensure_ready(&self) -> Result<String, ColabError> {
        if self.is_healthy().await {
            if let Some(url) = self.ready_base_url().await {
                return Ok(url);
            }
        }
        let cpu = self.inner.lock().await.want_cpu;
        self.power_on_hw(cpu).await
    }

    /// O roteador chama isto a cada requisição servida pelo Colab.
    pub async fn touch_traffic(&self) {
        self.inner.lock().await.last_traffic = Instant::now();
    }

    async fn set_phase(&self, phase: ColabPhase) {
        self.inner.lock().await.phase = phase.clone();
        let _ = self.events.send(ColabEvent::Phase { phase });
    }

    fn log(&self, line: impl Into<String>) {
        let _ = self.events.send(ColabEvent::Log { line: line.into() });
    }

    // ── execução do CLI ─────────────────────────────────────────────────────

    /// Roda `colab <args>` até o fim e devolve (exit, stdout, stderr).
    /// stdin fica fechado: se o CLI pedir login, `input()` recebe EOF e sai
    /// com erro, que vira [`ColabError::NeedsLogin`].
    async fn colab(&self, args: &[&str], timeout: Duration) -> Result<(Option<i32>, String, String), ColabError> {
        let bin = self.cfg.lock().await.colab_bin.clone();
        let mut argv: Vec<&str> = vec![bin.as_str()];
        argv.extend_from_slice(args);
        let child = self
            .exec
            .command(&argv, CLI_ENV)
            .spawn()
            .map_err(|e| ColabError::Spawn { detail: e.to_string() })?;
        let out = tokio::time::timeout(timeout, child.wait_with_output())
            .await
            .map_err(|_| ColabError::Cli {
                command: args.join(" "),
                exit: None,
                detail: format!("sem resposta em {}s", timeout.as_secs()),
            })?
            .map_err(|e| ColabError::Spawn { detail: e.to_string() })?;
        let stdout = String::from_utf8_lossy(&out.stdout).into_owned();
        let stderr = String::from_utf8_lossy(&out.stderr).into_owned();
        if looks_like_login_prompt(&stderr) || looks_like_login_prompt(&stdout) {
            return Err(ColabError::NeedsLogin);
        }
        Ok((out.status.code(), stdout, stderr))
    }

    fn cli_error(command: &str, exit: Option<i32>, stdout: &str, stderr: &str) -> ColabError {
        let detail = if stderr.trim().is_empty() { tail(stdout, 6) } else { tail(stderr, 6) };
        ColabError::Cli { command: command.to_string(), exit, detail }
    }

    // ── login ───────────────────────────────────────────────────────────────

    /// Começa o fluxo OAuth. Devolve `None` quando já há credencial válida
    /// (nesse caso o saldo já fica em [`Self::last_usage`]).
    pub async fn begin_login(&self) -> Result<Option<String>, ColabError> {
        // Um login anterior que ficou aberto prende o PKCE de outro processo.
        if let Some(mut old) = self.inner.lock().await.login.take() {
            let _ = old.child.kill().await;
        }
        let bin = self.cfg.lock().await.colab_bin.clone();
        let mut cmd = self.exec.command(&[bin.as_str(), "usage"], CLI_ENV);
        cmd.stdin(Stdio::piped());
        let mut child = cmd.spawn().map_err(|e| ColabError::Spawn { detail: e.to_string() })?;
        let stdin = child.stdin.take().expect("stdin piped");
        let stderr = child.stderr.take().expect("stderr piped");
        let mut stdout = child.stdout.take().expect("stdout piped");

        let stdout = tokio::spawn(async move {
            let mut buf = String::new();
            let _ = stdout.read_to_string(&mut buf).await;
            buf
        });

        let mut lines = BufReader::new(stderr).lines();
        let deadline = Instant::now() + Duration::from_secs(60);
        let mut url = None;
        let mut err_text = String::new();
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            match tokio::time::timeout(left, lines.next_line()).await {
                Ok(Ok(Some(line))) => {
                    if let Some(u) = find_auth_url(&line) {
                        url = Some(u);
                        break;
                    }
                    err_text.push_str(&line);
                    err_text.push('\n');
                }
                // stderr fechou: o processo terminou sem pedir login.
                Ok(Ok(None)) | Ok(Err(_)) => break,
                Err(_) => {
                    let _ = child.kill().await;
                    let said = tail(&err_text, 3);
                    let detail = if said.is_empty() { "sem URL de login em 60 s".into() } else { format!("sem URL de login em 60 s: {said}") };
                    return Err(ColabError::Cli { command: "usage".into(), exit: None, detail });
                }
            }
        }

        match url {
            Some(url) => {
                // Continua lendo o stderr (o processo não trava no pipe) e
                // guarda o que vier: é a única explicação de uma recusa.
                let stderr = tokio::spawn(async move {
                    while let Ok(Some(line)) = lines.next_line().await {
                        err_text.push_str(&line);
                        err_text.push('\n');
                    }
                    err_text
                });
                self.inner.lock().await.login = Some(PendingLogin { child, stdin, stdout, stderr });
                self.set_phase(ColabPhase::AwaitingLogin { url: url.clone() }).await;
                Ok(Some(url))
            }
            None => {
                drop(stdin);
                let status = child.wait().await.map_err(|e| ColabError::Spawn { detail: e.to_string() })?;
                let out = join_output(stdout).await;
                match parse_usage(&out) {
                    Some(u) if status.success() => {
                        self.store_usage(u, true).await;
                        Ok(None)
                    }
                    _ => Err(Self::cli_error("usage", status.code(), &out, &err_text)),
                }
            }
        }
    }

    /// Entrega o código de autorização colado pelo usuário. Dando certo ou
    /// não, o processo do login termina aqui: outra tentativa precisa de
    /// um "Abrir login" novo (o PKCE do código vale só para aquele processo).
    pub async fn finish_login(&self, code: &str) -> Result<ColabUsage, ColabError> {
        let code = code.trim().replace(['\r', '\n'], "");
        let pending = self.inner.lock().await.login.take();
        let Some(p) = pending else {
            return Err(ColabError::Cli {
                command: "usage".into(),
                exit: None,
                detail: "não há login aberto: toque em \"Abrir login\" para gerar um código novo".into(),
            });
        };
        let result = self.exchange_code(p, &code).await;
        if let Err(e) = &result {
            self.log(format!("login do Colab falhou: {e}"));
        }
        self.set_phase(ColabPhase::Off).await;
        result
    }

    async fn exchange_code(&self, mut p: PendingLogin, code: &str) -> Result<ColabUsage, ColabError> {
        let fail = |exit, detail: String| ColabError::Cli { command: "usage".into(), exit, detail };

        // Enquanto o usuário está no navegador o app fica em segundo plano e
        // o Android pode matar os processos filhos (phantom process killer).
        if let Ok(Some(status)) = p.child.try_wait() {
            let err = join_output(p.stderr).await;
            let out = join_output(p.stdout).await;
            let cause = login_cause(&out, &err).map(|c| format!(" — {c}")).unwrap_or_default();
            return Err(fail(
                status.code(),
                format!("o processo do login terminou antes do código ({status}); toque em \"Abrir login\" de novo{cause}"),
            ));
        }
        let written = async {
            p.stdin.write_all(format!("{code}\n").as_bytes()).await?;
            p.stdin.flush().await
        }
        .await;
        drop(p.stdin);
        if let Err(e) = written {
            let _ = p.child.kill().await;
            return Err(fail(None, format!("o processo do login não aceitou o código ({e}); toque em \"Abrir login\" de novo")));
        }

        let status = match tokio::time::timeout(Duration::from_secs(90), p.child.wait()).await {
            Ok(Ok(status)) => status,
            Ok(Err(e)) => return Err(ColabError::Spawn { detail: e.to_string() }),
            Err(_) => {
                let _ = p.child.kill().await;
                let err = join_output(p.stderr).await;
                let cause = login_cause("", &err).map(|c| format!(" — {c}")).unwrap_or_default();
                return Err(fail(None, format!("a troca do código não terminou em 90 s{cause}")));
            }
        };
        let out = join_output(p.stdout).await;
        let err = join_output(p.stderr).await;
        let usage = parse_usage(&out).filter(|_| status.success());
        let saved = !err.contains(TOKEN_NOT_SAVED);
        if let Some(u) = &usage {
            self.store_usage(u.clone(), saved).await;
        }
        if !saved {
            return Err(fail(
                status.code(),
                format!(
                    "o Google aceitou o código, mas o token não foi salvo e o próximo comando pediria login de novo — {}",
                    login_failure_detail("", &err, "")
                ),
            ));
        }
        usage.ok_or_else(|| fail(status.code(), login_failure_detail(&out, &err, &status.to_string())))
    }

    /// Cancela um login pendente.
    pub async fn cancel_login(&self) {
        if let Some(mut p) = self.inner.lock().await.login.take() {
            let _ = p.child.kill().await;
        }
        self.set_phase(ColabPhase::Off).await;
    }

    pub async fn logout(&self) -> Result<(), ColabError> {
        self.power_off().await?;
        {
            let mut inner = self.inner.lock().await;
            inner.last_usage = None;
            inner.usage_at = None;
        }
        let (code, out, err) = self.colab(&["logout"], Duration::from_secs(30)).await?;
        if code != Some(0) {
            return Err(Self::cli_error("logout", code, &out, &err));
        }
        Ok(())
    }

    // ── consultas ───────────────────────────────────────────────────────────

    /// `reusable`: o saldo veio de um login que vale para os próximos
    /// comandos, e pode poupar o `colab usage` seguinte.
    async fn store_usage(&self, u: ColabUsage, reusable: bool) {
        {
            let mut inner = self.inner.lock().await;
            inner.last_usage = Some(u.clone());
            inner.usage_at = reusable.then(Instant::now);
        }
        let _ = self.events.send(ColabEvent::Usage { usage: u });
    }

    /// `colab usage`, ou o saldo de uma consulta de menos de
    /// [`USAGE_FRESH`] atrás.
    pub async fn usage(&self) -> Result<ColabUsage, ColabError> {
        self.usage_or_cached().await.map(|(u, _)| u)
    }

    /// Como [`usage`](Self::usage); `true` quando o saldo não veio do CLI agora.
    ///
    /// A barra pede o saldo ao abrir e o "Ligar" pede de novo logo depois, e
    /// cada `colab` dentro do proot leva segundos num celular. Uma consulta
    /// por vez: dois `colab` renovando o token juntos disputam o keyring, e
    /// quem espera leva o saldo que o outro acabou de trazer.
    async fn usage_or_cached(&self) -> Result<(ColabUsage, bool), ColabError> {
        let _one = self.usage_lock.lock().await;
        {
            let inner = self.inner.lock().await;
            if let (Some(u), Some(at)) = (&inner.last_usage, inner.usage_at) {
                if at.elapsed() < USAGE_FRESH {
                    return Ok((u.clone(), true));
                }
            }
        }
        let (code, out, err) = self.colab(&["usage"], Duration::from_secs(45)).await?;
        let usage = parse_usage(&out).filter(|_| code == Some(0)).ok_or_else(|| Self::cli_error("usage", code, &out, &err))?;
        self.store_usage(usage.clone(), true).await;
        Ok((usage, false))
    }

    /// `colab sessions`: o que existe no backend agora.
    pub async fn sessions(&self) -> Result<Vec<ColabSessionInfo>, ColabError> {
        let (code, out, err) = self.colab(&["sessions"], Duration::from_secs(45)).await?;
        if code != Some(0) {
            return Err(Self::cli_error("sessions", code, &out, &err));
        }
        Ok(parse_session_lines(&out))
    }

    /// `colab status -s <sessão>`. `None` quando a sessão não existe.
    pub async fn status(&self) -> Result<Option<ColabSessionInfo>, ColabError> {
        let session = self.cfg.lock().await.session.clone();
        let (code, out, err) = self.colab(&["status", "-s", &session], Duration::from_secs(45)).await?;
        if code != Some(0) {
            if err.contains("not found") {
                return Ok(None);
            }
            return Err(Self::cli_error("status", code, &out, &err));
        }
        Ok(parse_session_lines(&out).into_iter().find(|s| s.name == session))
    }

    // ── ligar ───────────────────────────────────────────────────────────────

    /// Liga a GPU de ponta a ponta: saldo, VM, Ollama, modelo, túnel.
    /// Devolve a base OpenAI-compatível (`http://127.0.0.1:<porta>/v1`).
    pub async fn power_on(&self) -> Result<String, ColabError> {
        self.power_on_hw(false).await
    }

    /// Como [`power_on`](Self::power_on); `cpu` pede a VM sem GPU, com um
    /// modelo pequeno ([`CPU_MODELS`]).
    pub async fn power_on_hw(&self, cpu: bool) -> Result<String, ColabError> {
        self.power_on_with(cpu, true).await
    }

    /// Volta a ligar o túnel na VM que já existe, sem nunca pedir uma nova:
    /// o caminho do "Ligar" sobre a mesma sessão (o bootstrap reaproveitado
    /// usa `--force` e acha o Ollama e o modelo prontos). Se a sessão sumiu,
    /// falha em vez de gastar Compute Units com uma VM que ninguém pediu.
    pub async fn reconnect(&self) -> Result<String, ColabError> {
        let cpu = self.inner.lock().await.want_cpu;
        self.power_on_with(cpu, false).await
    }

    /// [`reconnect`](Self::reconnect) com o tipo apagado: o supervisor do
    /// túnel chama isto, e religar sobe outro supervisor. Sem a caixa o tipo
    /// do future conteria a si mesmo.
    fn reconnect_in_background(self) -> std::pin::Pin<Box<dyn std::future::Future<Output = ()> + Send>> {
        Box::pin(async move {
            let _ = self.reconnect().await;
        })
    }

    async fn power_on_with(&self, cpu: bool, allow_new: bool) -> Result<String, ColabError> {
        let cancelled = self.cancel.notified();
        let _op = self.op_lock.try_lock().map_err(|_| ColabError::Busy)?;
        self.inner.lock().await.want_cpu = cpu;
        // Largar o future mata os processos filhos (kill_on_drop); a VM que
        // já tiver sido pedida é parada pelo power_off que cancelou.
        let result = tokio::select! {
            r = self.power_on_inner(cpu, allow_new) => r,
            _ = cancelled => Err(ColabError::Cancelled),
        };
        match result {
            Ok(url) => Ok(url),
            Err(ColabError::Cancelled) => {
                self.log("início da GPU cancelado");
                Err(ColabError::Cancelled)
            }
            Err(e) => {
                self.set_phase(ColabPhase::Failed { error: e.clone() }).await;
                Err(e)
            }
        }
    }

    async fn power_on_inner(&self, cpu: bool, allow_new: bool) -> Result<String, ColabError> {
        let cfg = self.cfg.lock().await.clone();

        let started = Instant::now();
        self.set_phase(ColabPhase::Checking).await;
        self.log("conferindo o saldo do Colab");
        let (usage, cached) = self.usage_or_cached().await?;
        self.log(if cached { "saldo reaproveitado da consulta de agora há pouco".to_string() } else { format!("saldo conferido em {}", took(started)) });
        if usage.balance < cfg.min_compute_units {
            return Err(ColabError::LowBalance { balance: usage.balance, minimum: cfg.min_compute_units });
        }

        self.ensure_ssh_key(&cfg).await?;

        self.log(format!("procurando a sessão {}", cfg.session));
        let step = Instant::now();
        let found = self.status().await?;
        self.log(format!("sessão conferida em {}", took(step)));
        let (mut gpu, mut reused) = match found {
            Some(existing) if ColabGpu::from_status(&existing.hardware).is_cpu() == cpu => {
                self.log(format!("reaproveitando sessão {} ({})", existing.name, existing.hardware));
                (ColabGpu::from_status(&existing.hardware), true)
            }
            Some(existing) if allow_new => {
                // Pediu CPU com uma GPU ligada (ou o contrário): a sessão tem
                // um nome só, então a VM velha sai para a nova entrar.
                let want = if cpu { "CPU" } else { "GPU" };
                self.log(format!("a sessão {} é {}; trocando por {want}", existing.name, existing.hardware));
                self.stop_tunnel().await;
                let (code, out, err) = self.colab(&["stop", "-s", &cfg.session], Duration::from_secs(90)).await?;
                if code != Some(0) {
                    return Err(Self::cli_error("stop", code, &out, &err));
                }
                (self.allocate(&cfg, cpu).await?, false)
            }
            None if allow_new => (self.allocate(&cfg, cpu).await?, false),
            _ => {
                return Err(ColabError::Tunnel {
                    detail: format!("o túnel caiu e a sessão {} não está mais ligada no Colab; toque em Ligar de novo", cfg.session),
                })
            }
        };

        let step = Instant::now();
        let model = loop {
            let (models, context) = Self::models_for(&cfg, gpu)?;
            self.set_phase(ColabPhase::Bootstrapping { gpu: gpu.as_flag().into(), model: first_model(&models).into() }).await;
            // Um túnel velho ocupa uma das conexões SSH que o plano permite na VM.
            self.stop_tunnel().await;
            match self.bootstrap(&cfg, &models, context, gpu.is_cpu(), reused).await {
                // A sessão reaproveitada não tem mais VM por trás: só uma vez,
                // e nunca numa reconexão automática, sai uma VM nova no lugar.
                Err(ColabError::Bootstrap { code, .. }) if code == VM_SEM_SSH && reused && allow_new => {
                    self.log(format!("a sessão {} não aceita mais SSH (a VM foi encerrada ou trocada); pedindo outra", cfg.session));
                    let (code, out, err) = self.colab(&["stop", "-s", &cfg.session], Duration::from_secs(90)).await?;
                    if code != Some(0) {
                        self.log(format!("colab stop falhou: {}", tail(&format!("{err}\n{out}"), 2)));
                    }
                    gpu = self.allocate(&cfg, cpu).await?;
                    reused = false;
                }
                other => break other?,
            }
        };
        self.log(format!("Ollama e modelo prontos na VM em {}", took(step)));

        self.set_phase(ColabPhase::Tunneling).await;
        let step = Instant::now();
        let base_url = self.start_tunnel(&cfg).await?;
        self.log(format!("túnel pronto em {}; ligado em {} no total", took(step), took(started)));

        self.set_phase(ColabPhase::Ready { gpu: gpu.as_flag().into(), model, base_url: base_url.clone() }).await;
        Ok(base_url)
    }

    /// Modelos e contexto do `ollama serve` para o hardware da VM. Um
    /// profiles.json de antes da VM de CPU não tem o modelo dela.
    fn models_for(cfg: &ColabConfig, gpu: ColabGpu) -> Result<(String, u32), ColabError> {
        let models = cfg
            .models
            .get(&gpu)
            .cloned()
            .or_else(|| gpu.is_cpu().then(|| CPU_MODELS.to_string()))
            .ok_or_else(|| ColabError::Bootstrap { code: "SEM_MODELO".into(), detail: format!("nenhum modelo configurado para {}", gpu.as_flag()) })?;
        Ok((models, if gpu.is_cpu() { cfg.cpu_context } else { cfg.context }))
    }

    /// `colab new -s <sessão> --gpu <G>`, caindo para a GPU reserva se negada.
    /// Com `cpu`: `colab new -s <sessão> --high-mem`, e sem `--high-mem` se o
    /// plano não der a máquina de alta RAM.
    async fn allocate(&self, cfg: &ColabConfig, cpu: bool) -> Result<ColabGpu, ColabError> {
        if cpu {
            self.set_phase(ColabPhase::Allocating { gpu: "CPU".into() }).await;
            let mut last = None;
            for (extra, label) in [(Some("--high-mem"), "CPU de alta RAM"), (None, "CPU")] {
                let mut args = vec!["new", "-s", cfg.session.as_str()];
                args.extend(extra);
                let step = Instant::now();
                let (code, out, err) = self.colab(&args, Duration::from_secs(300)).await?;
                if code == Some(0) {
                    self.log(format!("VM {label} alocada em {}", took(step)));
                    return Ok(ColabGpu::Cpu);
                }
                self.log(format!("{label} negada: {}", tail(&format!("{err}\n{out}"), 2)));
                last = Some(Self::cli_error("new", code, &out, &err));
            }
            return Err(last.expect("duas tentativas"));
        }
        let mut tries = vec![cfg.gpu];
        if let Some(fb) = cfg.fallback_gpu.filter(|g| *g != cfg.gpu) {
            tries.push(fb);
        }
        let mut last = None;
        for gpu in tries {
            self.set_phase(ColabPhase::Allocating { gpu: gpu.as_flag().into() }).await;
            let step = Instant::now();
            let (code, out, err) = self
                .colab(&["new", "-s", &cfg.session, "--gpu", gpu.as_flag()], Duration::from_secs(300))
                .await?;
            if code == Some(0) {
                self.log(format!("VM {} alocada em {}", gpu.as_flag(), took(step)));
                return Ok(gpu);
            }
            let text = format!("{err}\n{out}");
            if looks_like_gpu_refusal(&text) {
                self.log(format!("{} negada: {}", gpu.as_flag(), tail(&text, 2)));
                last = Some(ColabError::GpuRefused { gpu: gpu.as_flag().into(), detail: tail(&text, 3) });
                continue;
            }
            return Err(Self::cli_error("new", code, &out, &err));
        }
        Err(last.unwrap_or(ColabError::GpuRefused { gpu: cfg.gpu.as_flag().into(), detail: "sem GPU".into() }))
    }

    /// Gera a chave ed25519 dentro do rootfs se ainda não existir.
    async fn ensure_ssh_key(&self, cfg: &ColabConfig) -> Result<(), ColabError> {
        let host_path = self.exec.rootfs.join(cfg.ssh_key.trim_start_matches('/'));
        if host_path.exists() {
            return Ok(());
        }
        let mut child = self
            .exec
            .command(
                &["/bin/sh", "-c", "mkdir -p \"$(dirname \"$1\")\" && chmod 700 \"$(dirname \"$1\")\" && ssh-keygen -q -t ed25519 -N '' -C trecompi -f \"$1\"", "keygen", cfg.ssh_key.as_str()],
                &[],
            )
            .spawn()
            .map_err(|e| ColabError::Spawn { detail: e.to_string() })?;
        let status = child.wait().await.map_err(|e| ColabError::Spawn { detail: e.to_string() })?;
        if !status.success() {
            return Err(ColabError::Tunnel { detail: "ssh-keygen falhou dentro do rootfs".into() });
        }
        Ok(())
    }

    /// Roda o bootstrap_qwen4.sh na VM, repassando cada linha como evento.
    ///
    /// `reused`: a VM já existia, então pode haver uma conexão SSH de uma
    /// tentativa anterior presa nela; `--force` derruba essas conexões antes
    /// (senão o Colab responde HTTP 429, "Already-active SSH session").
    ///
    /// `models` pode trazer reservas (`a|b`): devolve o que ficou carregado.
    async fn bootstrap(&self, cfg: &ColabConfig, models: &str, context: u32, cpu: bool, reused: bool) -> Result<String, ColabError> {
        let argv = Self::bootstrap_argv(cfg, models, context, cpu, reused);
        let argv: Vec<&str> = argv.iter().map(String::as_str).collect();
        let mut child = self.exec.command(&argv, &[]).spawn().map_err(|e| ColabError::Spawn { detail: e.to_string() })?;
        let stdout = child.stdout.take().expect("stdout piped");
        let stderr = child.stderr.take().expect("stderr piped");

        let err_buf = Arc::new(Mutex::new(String::new()));
        let err_done = {
            let err_buf = err_buf.clone();
            let events = self.events.clone();
            tokio::spawn(async move {
                let mut r = BufReader::new(stderr).lines();
                while let Ok(Some(l)) = r.next_line().await {
                    let l = strip_ansi(&l);
                    // Os avisos do `colab ssh` ([colab] ...) e do ssh vão para
                    // o registro da barra: é onde o motivo de uma falha aparece.
                    if !l.trim().is_empty() {
                        let _ = events.send(ColabEvent::Log { line: l.clone() });
                    }
                    let mut b = err_buf.lock().await;
                    b.push_str(&l);
                    b.push('\n');
                }
            })
        };

        let mut out_text = String::new();
        let mut ready: Option<String> = None;
        let mut reader = BufReader::new(stdout).lines();
        // Baixar ~20 GB de pesos na VM leva minutos; 40 min é o teto.
        let deadline = Instant::now() + Duration::from_secs(40 * 60);
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            match tokio::time::timeout(left, reader.next_line()).await {
                Ok(Ok(Some(line))) => {
                    let line = strip_ansi(&line);
                    if line.contains(READY_MARKER) {
                        ready = Some(ready_model_of(&line).unwrap_or_else(|| first_model(models)).to_string());
                    }
                    if !line.trim().is_empty() {
                        self.log(line.clone());
                    }
                    out_text.push_str(&line);
                    out_text.push('\n');
                }
                Ok(Ok(None)) | Ok(Err(_)) => break,
                Err(_) => {
                    let _ = child.kill().await;
                    return Err(ColabError::Bootstrap { code: "TIMEOUT".into(), detail: tail(&out_text, 5) });
                }
            }
        }
        let status = child.wait().await.map_err(|e| ColabError::Spawn { detail: e.to_string() })?;
        if let (Some(model), true) = (&ready, status.success()) {
            return Ok(model.clone());
        }
        // O motivo da falha costuma estar no stderr ([colab] ...): espera ele
        // acabar de ser lido, sem travar se um filho do ssh o deixou aberto.
        let _ = tokio::time::timeout(Duration::from_secs(5), err_done).await;
        let err_text = err_buf.lock().await.clone();
        let all = format!("{out_text}\n{err_text}");
        if looks_like_login_prompt(&all) {
            return Err(ColabError::NeedsLogin);
        }
        Err(ColabError::Bootstrap {
            code: bootstrap_error_code(&all)
                .or_else(|| vm_lost_ssh(&all).then(|| VM_SEM_SSH.to_string()))
                .unwrap_or_else(|| format!("EXIT_{}", status.code().unwrap_or(-1))),
            detail: tail(&all, 8),
        })
    }

    // ── túnel ───────────────────────────────────────────────────────────────

    fn bootstrap_argv(cfg: &ColabConfig, models: &str, context: u32, cpu: bool, force: bool) -> Vec<String> {
        let mut argv: Vec<String> = vec![cfg.colab_bin.clone(), "ssh".into(), "-s".into(), cfg.session.clone(), "-i".into(), cfg.ssh_key.clone()];
        if force {
            argv.push("--force".into());
        }
        let hw = if cpu { "cpu" } else { "gpu" };
        argv.extend(
            ["--", "bash", "-c", BOOTSTRAP_SCRIPT, "trecompi-bootstrap", models, context.to_string().as_str(), cfg.remote_port.to_string().as_str(), hw]
                .map(String::from),
        );
        argv
    }

    /// `force`: o `colab ssh` derruba antes as sessões SSH presas na VM. A do
    /// túnel que acabou de cair ainda conta no limite do plano, e sem isso o
    /// túnel novo leva HTTP 429 ("Already-active SSH session").
    fn tunnel_argv(cfg: &ColabConfig, force: bool) -> Vec<String> {
        let force = if force { " --force" } else { "" };
        let proxy = format!("{} ssh --proxy-mode{force} -s {} -i {}", cfg.colab_bin, cfg.session, cfg.ssh_key);
        vec![
            "/usr/bin/ssh".into(),
            "-N".into(),
            "-T".into(),
            "-i".into(),
            cfg.ssh_key.clone(),
            "-o".into(),
            format!("ProxyCommand={proxy}"),
            "-o".into(),
            "StrictHostKeyChecking=no".into(),
            "-o".into(),
            "UserKnownHostsFile=/dev/null".into(),
            "-o".into(),
            "LogLevel=ERROR".into(),
            "-o".into(),
            "ExitOnForwardFailure=yes".into(),
            "-o".into(),
            "ServerAliveInterval=15".into(),
            "-o".into(),
            "ServerAliveCountMax=3".into(),
            "-o".into(),
            "ControlMaster=no".into(),
            "-o".into(),
            "ControlPath=none".into(),
            "-L".into(),
            format!("127.0.0.1:{}:127.0.0.1:{}", cfg.local_port, cfg.remote_port),
            format!("root@colab-{}", cfg.session),
        ]
    }

    fn spawn_tunnel(exec: &RootfsExec, cfg: &ColabConfig, force: bool) -> std::io::Result<Child> {
        let argv = Self::tunnel_argv(cfg, force);
        let refs: Vec<&str> = argv.iter().map(String::as_str).collect();
        let mut cmd = exec.command(&refs, &[]);
        cmd.stdout(Stdio::null());
        cmd.spawn()
    }

    async fn healthy(http: &reqwest::Client, local_port: u16) -> bool {
        let url = format!("http://127.0.0.1:{local_port}/api/version");
        matches!(http.get(url).send().await, Ok(r) if r.status().is_success())
    }

    async fn wait_healthy(http: &reqwest::Client, child: &mut Child, local_port: u16, within: Duration) -> Result<(), String> {
        let deadline = Instant::now() + within;
        while Instant::now() < deadline {
            if let Ok(Some(status)) = child.try_wait() {
                let mut err = String::new();
                if let Some(mut e) = child.stderr.take() {
                    let _ = e.read_to_string(&mut err).await;
                }
                return Err(format!("ssh saiu ({status}): {}", tail(&err, 4)));
            }
            if Self::healthy(http, local_port).await {
                return Ok(());
            }
            tokio::time::sleep(Duration::from_millis(700)).await;
        }
        Err("o túnel não respondeu em 45 s".into())
    }

    /// Abre o túnel e espera ele responder, em até `tries` tentativas: a
    /// primeira sem `--force`, as outras com.
    ///
    /// `colab ssh --proxy-mode -s <nome>` cria uma VM nova quando a sessão
    /// sumiu da lista local do CLI, e ela fica ligada gastando Compute Units.
    /// O túnel nunca pede VM: a sessão é conferida (o que também tira da lista
    /// uma sessão que acabou) antes de cada tentativa. Só a primeira pode
    /// pular (`check_session` falso), logo depois do bootstrap: ele acabou de
    /// achar a sessão na lista, e nada a tirou de lá desde então.
    async fn connect_tunnel(&self, cfg: &ColabConfig, tries: u64, check_session: bool) -> Result<Child, String> {
        let mut last = String::new();
        for attempt in 0..tries {
            if attempt > 0 {
                self.log(format!("o túnel não subiu ({last}); tentando de novo com --force"));
                tokio::time::sleep(Duration::from_secs(3 * attempt)).await;
            }
            if attempt > 0 || check_session {
                match self.status().await {
                    Ok(Some(_)) => {}
                    Ok(None) => return Err(format!("a sessão {} não está mais ligada no Colab", cfg.session)),
                    Err(e) => return Err(format!("não deu para conferir a sessão {}: {e}", cfg.session)),
                }
            }
            let mut c = match Self::spawn_tunnel(&self.exec, cfg, attempt > 0) {
                Ok(c) => c,
                Err(e) => {
                    last = e.to_string();
                    continue;
                }
            };
            match Self::wait_healthy(&self.http, &mut c, cfg.local_port, Duration::from_secs(45)).await {
                Ok(()) => return Ok(c),
                Err(e) => {
                    let _ = c.kill().await;
                    last = e;
                }
            }
        }
        Err(last)
    }

    /// Sobe o túnel, espera ficar saudável e entrega a supervisão a uma task.
    /// Só depois do bootstrap, que deixa a sessão na lista local do CLI: a
    /// primeira tentativa não precisa conferi-la de novo.
    async fn start_tunnel(&self, cfg: &ColabConfig) -> Result<String, ColabError> {
        self.stop_tunnel().await;
        let child = self.connect_tunnel(cfg, 2, false).await.map_err(|detail| ColabError::Tunnel { detail })?;
        self.inner.lock().await.last_traffic = Instant::now();
        let supervisor = tokio::spawn(self.clone().supervise(child, cfg.clone()));
        self.inner.lock().await.tunnel = Some(Tunnel { supervisor });
        Ok(format!("http://127.0.0.1:{}/v1", cfg.local_port))
    }

    /// Mantém o túnel vivo: renovação programada, queda do ssh, sonda de
    /// saúde, saldo e parada por ociosidade.
    async fn supervise(self, mut child: Child, cfg: ColabConfig) {
        let renew_after = Duration::from_secs(cfg.renew_after_secs.max(300));
        let mut born = Instant::now();
        let mut failures = 0u32;
        let mut last_usage_check = Instant::now();
        let mut tick = tokio::time::interval(Duration::from_secs(10));
        tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);

        loop {
            tick.tick().await;

            let reason = if born.elapsed() >= renew_after {
                Some("renovação programada do token")
            } else if matches!(child.try_wait(), Ok(Some(_))) {
                Some("o ssh caiu")
            } else if !Self::healthy(&self.http, cfg.local_port).await {
                // Um ssh morto já sai sozinho (ServerAlive 15 s x 3). A sonda
                // só pega o resto, e numa VM de CPU ocupada gerando texto ela
                // pode atrasar: 1 min de falhas seguidas antes de derrubar.
                failures += 1;
                (failures >= 6).then_some("seis sondas de saúde seguidas falharam")
            } else {
                failures = 0;
                None
            };

            if let Some(reason) = reason {
                let _ = child.kill().await;
                let _ = child.wait().await;
                match self.connect_tunnel(&cfg, 3, true).await {
                    Ok(c) => child = c,
                    Err(detail) => {
                        // A VM quase sempre continua ligada: em vez de deixar o
                        // chat sem resposta até alguém tocar em "Ligar", religa.
                        self.inner.lock().await.tunnel = None;
                        self.log(format!("{reason}; o túnel não voltou ({detail}); reconectando à VM"));
                        tokio::spawn(self.clone().reconnect_in_background());
                        return;
                    }
                }
                born = Instant::now();
                failures = 0;
                let _ = self.events.send(ColabEvent::TunnelRenewed { reason: reason.to_string() });
            }

            // Saldo a cada 5 min: abaixo do mínimo, desliga a VM para não
            // queimar o resto e deixa o roteador cair para o modo grátis.
            if last_usage_check.elapsed() >= Duration::from_secs(300) {
                last_usage_check = Instant::now();
                if let Ok(u) = self.usage().await {
                    if u.balance < cfg.min_compute_units {
                        let _ = child.kill().await;
                        self.inner.lock().await.tunnel = None;
                        let _ = self.colab(&["stop", "-s", &cfg.session], Duration::from_secs(90)).await;
                        let error = ColabError::LowBalance { balance: u.balance, minimum: cfg.min_compute_units };
                        self.set_phase(ColabPhase::Failed { error }).await;
                        return;
                    }
                }
            }

            if cfg.idle_stop_secs > 0 {
                let idle = self.inner.lock().await.last_traffic.elapsed();
                if idle >= Duration::from_secs(cfg.idle_stop_secs) {
                    let _ = child.kill().await;
                    self.inner.lock().await.tunnel = None;
                    self.log(format!("VM parada após {} min sem uso", idle.as_secs() / 60));
                    let _ = self.colab(&["stop", "-s", &cfg.session], Duration::from_secs(90)).await;
                    self.set_phase(ColabPhase::Off).await;
                    return;
                }
            }
        }
    }

    async fn stop_tunnel(&self) {
        if let Some(t) = self.inner.lock().await.tunnel.take() {
            // Abortar a task derruba o `Child` (kill_on_drop) junto.
            t.supervisor.abort();
        }
    }

    // ── desligar ────────────────────────────────────────────────────────────

    /// Fecha o túnel e libera a VM (`colab stop`). Idempotente.
    /// Desliga a GPU, interrompendo um `power_on` que ainda esteja no meio.
    pub async fn power_off(&self) -> Result<(), ColabError> {
        self.cancel.notify_waiters();
        let _op = self.op_lock.lock().await;
        self.set_phase(ColabPhase::Stopping).await;
        self.stop_tunnel().await;
        let session = self.cfg.lock().await.session.clone();
        let result = match self.colab(&["stop", "-s", &session], Duration::from_secs(120)).await {
            Ok((Some(0), _, _)) => Ok(()),
            Ok((_, _, err)) if err.contains("not found") || err.contains("No active") => Ok(()),
            Ok((code, out, err)) => Err(Self::cli_error("stop", code, &out, &err)),
            Err(e) => Err(e),
        };
        match &result {
            Ok(()) => self.set_phase(ColabPhase::Off).await,
            Err(e) => self.set_phase(ColabPhase::Failed { error: e.clone() }).await,
        }
        result
    }
}

impl ColabPower {
    /// Instala a bancada de recompilação na VM ligada, com o
    /// bootstrap_workbench.sh do antigravity-workbench-backup. Numa VM que já
    /// a tem, volta na hora; se a conexão cair, chamar de novo volta a
    /// acompanhar a instalação, que segue sozinha na VM.
    pub async fn install_bench(&self) -> Result<(), ColabError> {
        let _bench = self.bench_lock.try_lock().map_err(|_| ColabError::Busy)?;
        // No meio de um ligar/desligar o `--force` do bootstrap derrubaria esta conexão.
        drop(self.op_lock.try_lock().map_err(|_| ColabError::Busy)?);
        let cfg = self.cfg.lock().await.clone();
        // A VM pode estar ligada sem a barra saber (o app foi reaberto).
        if self.status().await?.is_none() {
            return Err(ColabError::Bench { detail: format!("a sessão {} não está ligada no Colab; toque em Ligar CPU ou Ligar GPU antes", cfg.session) });
        }
        self.log("enviando a bancada para a VM");
        let argv = Self::bench_argv(&cfg);
        let argv: Vec<&str> = argv.iter().map(String::as_str).collect();
        let mut child = self.exec.command(&argv, &[]).spawn().map_err(|e| ColabError::Spawn { detail: e.to_string() })?;

        let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel::<String>();
        for stream in [
            child.stdout.take().map(|s| Box::new(s) as Box<dyn tokio::io::AsyncRead + Unpin + Send>),
            child.stderr.take().map(|s| Box::new(s) as Box<dyn tokio::io::AsyncRead + Unpin + Send>),
        ]
        .into_iter()
        .flatten()
        {
            let tx = tx.clone();
            tokio::spawn(async move {
                let mut lines = BufReader::new(stream).lines();
                while let Ok(Some(l)) = lines.next_line().await {
                    let _ = tx.send(strip_ansi(&l));
                }
            });
        }
        drop(tx);

        // O bootstrap inteiro leva de 20 a 40 min numa VM nova; 2 h é o teto.
        let deadline = Instant::now() + Duration::from_secs(2 * 60 * 60);
        let (mut ready, mut error, mut recent) = (false, None::<String>, Vec::<String>::new());
        loop {
            match tokio::time::timeout(deadline.saturating_duration_since(Instant::now()), rx.recv()).await {
                Ok(Some(line)) => {
                    if line.contains(BENCH_READY) {
                        ready = true;
                    } else if let Some(i) = line.find(BENCH_ERROR) {
                        error = Some(line[i + BENCH_ERROR.len()..].trim().to_string());
                    }
                    // O registro do bootstrap (apt, cargo...) fica inteiro na VM,
                    // em /root/trecompi-bench/log; aqui vão os marcos.
                    let t = line.trim_start();
                    if t.starts_with("[bancada]") || t.starts_with("=== [") || t.starts_with("[colab]") {
                        self.log(line.clone());
                    }
                    if !line.trim().is_empty() {
                        recent.push(line);
                        if recent.len() > 8 {
                            recent.remove(0);
                        }
                    }
                }
                Ok(None) => break,
                Err(_) => {
                    let _ = child.kill().await;
                    return Err(ColabError::Bench {
                        detail: "passou de 2 h; a instalação continua na VM, toque em Instalar bancada para acompanhar".into(),
                    });
                }
            }
        }
        let status = child.wait().await.map_err(|e| ColabError::Spawn { detail: e.to_string() })?;
        if ready && status.success() {
            self.log("bancada pronta na VM");
            return Ok(());
        }
        let all = recent.join("\n");
        if looks_like_login_prompt(&all) {
            return Err(ColabError::NeedsLogin);
        }
        let detail = match error {
            Some(e) => e,
            None if vm_lost_ssh(&all) => "a VM não aceita mais SSH; ligue a VM de novo".into(),
            None => format!("a conexão terminou (saída {}): {}", status.code().unwrap_or(-1), tail(&all, 2)),
        };
        Err(ColabError::Bench { detail })
    }

    fn bench_argv(cfg: &ColabConfig) -> Vec<String> {
        ["/bin/bash", "-c", BENCH_PIPE, "trecompi-bench-pipe", &cfg.colab_bin, &cfg.session, &cfg.ssh_key, BENCH_SCRIPT]
            .map(String::from)
            .to_vec()
    }
}

/// Confere que o rootfs tem o que este módulo usa, antes de mostrar o botão.
pub fn rootfs_ready(exec: &RootfsExec, cfg: &ColabConfig) -> Result<(), String> {
    let need = [cfg.colab_bin.as_str(), "/usr/bin/ssh", "/usr/bin/ssh-keygen", "/bin/sh", "/usr/bin/env"];
    let missing: Vec<&str> = need
        .iter()
        .copied()
        .filter(|p| !exec.rootfs.join(Path::new(p.trim_start_matches('/'))).exists())
        .collect();
    if missing.is_empty() {
        Ok(())
    } else {
        Err(format!("faltam no rootfs: {}", missing.join(", ")))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn usage_is_parsed_from_the_cli_format() {
        let text = "Current balance: 87.35 compute units\nUsage rate: 1.71/hr\nActive assignments: 1\n";
        let u = parse_usage(text).unwrap();
        assert_eq!(u.balance, 87.35);
        assert_eq!(u.rate_per_hour, 1.71);
        assert_eq!(u.active_assignments, 1);
        assert!((u.hours_left().unwrap() - 51.08).abs() < 0.01);
    }

    #[test]
    fn step_times_read_like_a_clock() {
        assert_eq!(elapsed_text(Duration::from_millis(840)), "0,8 s");
        assert_eq!(elapsed_text(Duration::from_millis(9_940)), "9,9 s");
        assert_eq!(elapsed_text(Duration::from_millis(9_960)), "10 s");
        assert_eq!(elapsed_text(Duration::from_secs(59)), "59 s");
        assert_eq!(elapsed_text(Duration::from_secs(185)), "3 min 05 s");
    }

    #[test]
    fn the_bench_goes_to_the_vm_without_killing_the_tunnel() {
        let cfg = ColabConfig::default();
        let argv = ColabPower::bench_argv(&cfg);
        assert_eq!(argv[..2], ["/bin/bash", "-c"]);
        assert_eq!(argv[4..7], [cfg.colab_bin.clone(), cfg.session.clone(), cfg.ssh_key.clone()]);
        // --force derrubaria a sessão SSH do túnel do chat.
        assert!(!argv[2].contains("--force"));
        assert!(argv[2].contains("antigravity-workbench-backup bancada-workbench-apk"));
        assert!(argv[7].contains("bootstrap_workbench.sh"));
    }

    #[test]
    fn a_vm_without_ssh_is_recognised() {
        // Linha real do colab 0.8.1 no S23 (14.12.2026, 08:49).
        assert!(vm_lost_ssh("[colab] Endpoint not found (HTTP 404): this runtime does not expose the /colab/ssh endpoint. SSH is enabled at runtime creation"));
        assert!(vm_lost_ssh("Authentication failed (HTTP 401): the runtime-proxy token is invalid. The session may have expired - try `colab new`."));
        assert!(!vm_lost_ssh("Already-active SSH session (HTTP 429): another `colab ssh` is connected"));
    }

    #[test]
    fn cpu_hardware_and_the_loaded_model_are_read_back() {
        assert_eq!(ColabGpu::from_status("CPU"), ColabGpu::Cpu);
        assert_eq!(ColabGpu::from_status("L4"), ColabGpu::L4);
        assert_eq!(ColabGpu::from_status("A100"), ColabGpu::T4);
        assert_eq!(first_model(CPU_MODELS), "huihui_ai/qwen3-abliterated:4b");
        assert_eq!(ready_model_of("[trecompi] TRECOMPI_READY model=qwen3:4b port=11434"), Some("qwen3:4b"));
        // Um profiles.json antigo, sem CPU no mapa, ainda abre.
        let old: ColabConfig = serde_json::from_str(r#"{"models":{"L4":"a","T4":"b"},"context":32768}"#).unwrap();
        assert_eq!(old.cpu_context, 16384);
        assert!(!old.models.contains_key(&ColabGpu::Cpu));
    }

    #[test]
    fn terminal_codes_are_stripped_from_the_log() {
        // Linha real do `ollama pull` na barra do S23 (13.12.2026).
        let raw = "verifying sha256 digest \u{280f} \u{1b}[K\u{1b}[?25h\u{1b}[?2026l\u{1b}[?2026h\u{1b}[?25l\u{1b}[1Gpulling manifest \u{1b}]0;t\u{7}ok\r";
        assert_eq!(strip_ansi(raw), "verifying sha256 digest \u{280f} pulling manifest ok");
    }

    #[test]
    fn usage_is_parsed_after_the_login_prompt() {
        // input() escreve o prompt no stdout sem quebra de linha.
        let text = "Enter the authorization code: Current balance: 12.50 compute units\nUsage rate: 0/hr\nActive assignments: 0\n";
        let u = parse_usage(text).unwrap();
        assert_eq!(u.balance, 12.5);
        assert_eq!(u.active_assignments, 0);
    }

    #[test]
    fn login_failures_show_the_real_cause() {
        let stderr = "\nTo authorize colab-cli, visit this URL in any browser:\n\n  https://accounts.google.com/o/oauth2/auth?x=1\n\n\
                      Traceback (most recent call last):\n  File \"auth.py\", line 288, in _run_remote_flow\n\
                      oauthlib.oauth2.rfc6749.errors.InvalidGrantError: (invalid_grant) Bad Request\n";
        let d = login_failure_detail("Enter the authorization code: ", stderr, "exit status: 1");
        assert!(d.starts_with("código inválido"));
        assert!(d.ends_with("InvalidGrantError: (invalid_grant) Bad Request"));
        assert!(!d.contains("accounts.google.com"));

        let d = login_failure_detail("Enter the authorization code: ", "", "signal: 9 (SIGKILL)");
        assert_eq!(d, "o colab saiu sem mensagem (signal: 9 (SIGKILL))");

        let ssl = "requests.exceptions.SSLError: HTTPSConnectionPool(host='oauth2.googleapis.com', port=443)";
        assert!(login_failure_detail("", ssl, "").starts_with("o TLS falhou"));
    }

    #[test]
    fn usage_without_balance_is_none() {
        assert!(parse_usage("[colab] Warning: failed to fetch compute-unit info").is_none());
    }

    #[test]
    fn session_lines_are_parsed() {
        let text = "[trecompi] gpu-l4-s-abc | Hardware: NVIDIA L4 | Shape: STANDARD | Variant: GPU | Status: IDLE\n";
        let s = parse_session_lines(text);
        assert_eq!(s.len(), 1);
        assert_eq!(s[0].name, "trecompi");
        assert_eq!(s[0].endpoint, "gpu-l4-s-abc");
        assert_eq!(s[0].hardware, "NVIDIA L4");
        assert_eq!(s[0].status.as_deref(), Some("IDLE"));
    }

    #[test]
    fn refusals_and_bootstrap_codes_are_recognised() {
        assert!(looks_like_gpu_refusal("[colab] Backend rejected accelerator 'L4'. You may not have quota or entitlement"));
        assert!(!looks_like_gpu_refusal("[colab] Session 'x' created"));
        assert_eq!(bootstrap_error_code("[trecompi] ERRO_PULL: hf.co/x").as_deref(), Some("ERRO_PULL"));
        assert!(find_auth_url("  https://accounts.google.com/o/oauth2/auth?client_id=1").is_some());
    }

    #[test]
    fn tunnel_forwards_loopback_only() {
        let argv = ColabPower::tunnel_argv(&ColabConfig::default(), false);
        assert!(argv.iter().any(|a| a == "127.0.0.1:11434:127.0.0.1:11434"));
        assert!(argv.iter().any(|a| a.starts_with("ProxyCommand=/root/.local/bin/colab ssh --proxy-mode -s trecompi")));
        // Recriado depois de uma queda: derruba a sessão SSH velha antes.
        let forced = ColabPower::tunnel_argv(&ColabConfig::default(), true);
        assert!(forced.iter().any(|a| a.starts_with("ProxyCommand=/root/.local/bin/colab ssh --proxy-mode --force -s trecompi")));
    }
}
