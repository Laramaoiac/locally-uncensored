//! Trecompi Studio: execução de comandos dentro do Debian ARM64 (PRoot).
//!
//! * [`RootfsExec`] monta o processo `proot ... /usr/bin/env -i <env> <argv>`.
//!   O ambiente do convidado é limpo (nada do Android vaza para dentro) e
//!   leva sempre `DOTNET_EnableWriteXorExecute=0` e `COMPlus_EnableDiagnostics=0`
//!   (o .NET 8 do Cpp2IL/AssetRipper/ilspycmd não roda sob PRoot com W^X nem
//!   com o canal de diagnóstico ligado) e `/opt/tools:/opt/workbench/bin` no
//!   começo do PATH.
//! * [`ProotBridge::run`] executa um comando de shell (`bash -lc`) com cwd,
//!   stdin, timeout e cancelamento por id.
//! * Cada comando local roda com o teto de memória de ram_guard.rs: núcleos
//!   pela RAM livre e um vigia que para o comando antes que o Android feche
//!   o app.
//! * Output Guard: quando stdout + stderr passam de [`GUARD_LIMIT`] caracteres,
//!   a saída completa vai para `/workspace/.logs/<data>-<id>.log` dentro do
//!   rootfs e o agente recebe começo + fim de cada fluxo com uma linha que
//!   aponta o log. Assim uma saída de 2 MB do jadx não estoura o contexto.
//!
//! Um processo PRoot por comando, sem daemon: a partida custa dezenas de
//! milissegundos, e cada comando fica isolado (um travamento não derruba os
//! próximos). O shell do agente (`shell_execute`) cai aqui no Android.
//!
//! Sem dependência do Tauri; os comandos ficam em commands/trecompi.rs.

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicU8, Ordering};
use std::sync::{Arc, OnceLock};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::process::Command;
use tokio::sync::{oneshot, Mutex};

use crate::ram_guard::{self, Budget};

/// Acima disto (stdout + stderr, em caracteres) a saída é cortada.
pub const GUARD_LIMIT: usize = 3000;

/// Diretório dos logs completos, visto de dentro do rootfs.
pub const GUEST_LOG_DIR: &str = "/workspace/.logs";

/// Diretório de trabalho padrão, visto de dentro do rootfs.
pub const GUEST_WORKSPACE: &str = "/workspace";

/// Bundle de CAs do pacote ca-certificates do Debian.
pub const GUEST_CA_BUNDLE: &str = "/etc/ssl/certs/ca-certificates.crt";

/// DNS do convidado quando o rootfs não traz um `/etc/resolv.conf` usável.
pub const DEFAULT_RESOLV_CONF: &str = "nameserver 8.8.8.8\nnameserver 1.1.1.1\n";

// ─────────────────────────────────────────────────────────────────────────────
// Como entrar no rootfs
// ─────────────────────────────────────────────────────────────────────────────

/// Como abrir um processo dentro do Debian embarcado.
///
/// `proot` vem do APK como `libproot.so` em `nativeLibraryDir` (com
/// `useLegacyPackaging = true` é o único diretório do app em que o Android
/// deixa executar sem root) e o loader dele como `libproot-loader.so`.
/// `rootfs` é onde o RootfsService extraiu o Debian.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RootfsExec {
    pub proot: PathBuf,
    pub loader: Option<PathBuf>,
    pub rootfs: PathBuf,
    /// `filesDir/workspace`, montado em `/workspace`. Fica FORA do rootfs de
    /// propósito: reextrair o Debian numa atualização não apaga o trabalho
    /// nem os logs do Output Guard.
    pub workspace: PathBuf,
    /// Diretório gravável fora do rootfs para os temporários do próprio PRoot
    /// (`PROOT_TMP_DIR`), por exemplo `cacheDir/proot`.
    pub proot_tmp: PathBuf,
    /// Pastas do Android montadas no mesmo caminho dentro do Debian: as
    /// pastas de trabalho do agente. O caminho que as ferramentas de arquivo
    /// e os anexos dão à IA vale igual no shell.
    #[serde(default)]
    pub same_path_binds: Vec<PathBuf>,
}

impl RootfsExec {
    /// PATH do convidado: o venv Python das ferramentas (lief, frida-tools),
    /// `/opt/tools` e a bancada, depois onde `uv tool`/`pipx` instalam (o
    /// `colab`), depois o Debian.
    pub const GUEST_PATH: &'static str = "/opt/venv/bin:/opt/tools:/opt/workbench/bin:/opt/workbench/scripts:/opt/bin:/opt/tools/bin:/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin";

    /// Variáveis que todo processo do convidado recebe.
    pub fn base_env() -> Vec<(&'static str, &'static str)> {
        vec![
            ("HOME", "/root"),
            ("USER", "root"),
            ("LANG", "C.UTF-8"),
            ("TERM", "dumb"),
            ("TMPDIR", "/tmp"),
            ("PATH", Self::GUEST_PATH),
            ("DOTNET_EnableWriteXorExecute", "0"),
            ("COMPlus_EnableDiagnostics", "0"),
            // Teto de 1 GiB no heap do .NET: acima disso o lmkd do Android
            // mata o app inteiro, não só a ferramenta.
            ("DOTNET_GCHeapHardLimit", "0x40000000"),
            ("DOTNET_CLI_TELEMETRY_OPTOUT", "1"),
            // keyring do Python em arquivo: sem isso o token OAuth do Colab
            // não é guardado e cada comando do CLI pediria login de novo.
            ("PYTHON_KEYRING_BACKEND", "keyrings.alt.file.PlaintextKeyring"),
        ]
    }

    /// `/sdcard` dentro do Debian, quando o armazenamento compartilhado existe.
    fn shared_storage() -> Option<&'static str> {
        ["/storage/emulated/0", "/sdcard"].into_iter().find(|p| Path::new(p).is_dir())
    }

    /// Monta `proot ... /usr/bin/env -i <env> <argv>` com stdin fechado e
    /// stdout/stderr em pipe. `cwd` é um caminho do convidado.
    pub fn command_in(&self, argv: &[&str], extra_env: &[(&str, &str)], cwd: &str) -> Command {
        let mut cmd = Command::new(&self.proot);
        cmd.env_clear();
        cmd.env("PROOT_TMP_DIR", &self.proot_tmp);
        // O proot do Termux é dinâmico e procura `libtalloc.so` e
        // `libandroid-shmem.so` ao lado dele (nativeLibraryDir); um proot
        // estático ignora a variável.
        if let Some(dir) = self.proot.parent() {
            cmd.env("LD_LIBRARY_PATH", dir);
        }
        if let Some(loader) = &self.loader {
            cmd.env("PROOT_LOADER", loader);
        }
        let rootfs = self.rootfs.to_string_lossy().into_owned();
        cmd.args(["--kill-on-exit", "--link2symlink", "-0", "-r", rootfs.as_str()]);
        for bind in ["/dev", "/proc", "/sys"] {
            cmd.args(["-b", bind]);
        }
        cmd.arg("-b").arg(format!("{rootfs}/tmp:/dev/shm"));
        let _ = std::fs::create_dir_all(&self.workspace);
        cmd.arg("-b").arg(format!("{}:{GUEST_WORKSPACE}", self.workspace.display()));
        if let Some(sd) = Self::shared_storage() {
            cmd.arg("-b").arg(format!("{sd}:/sdcard"));
        }
        for dir in &self.same_path_binds {
            let _ = std::fs::create_dir_all(dir);
            cmd.arg("-b").arg(dir);
        }
        cmd.args(["-w", cwd, "/usr/bin/env", "-i"]);
        let _ = self.ensure_resolv_conf();
        for (k, v) in Self::base_env().into_iter().chain(self.tls_env()) {
            if !extra_env.iter().any(|(ek, _)| *ek == k) {
                cmd.arg(format!("{k}={v}"));
            }
        }
        for (k, v) in extra_env {
            cmd.arg(format!("{k}={v}"));
        }
        cmd.args(argv);
        cmd.stdin(Stdio::null());
        cmd.stdout(Stdio::piped());
        cmd.stderr(Stdio::piped());
        cmd.kill_on_drop(true);
        cmd
    }

    /// `SSL_CERT_FILE`/`REQUESTS_CA_BUNDLE` apontando para o bundle do
    /// Debian. Só entram quando o arquivo existe: apontar para um bundle
    /// ausente quebra o TLS que o certifi do venv resolveria sozinho.
    fn tls_env(&self) -> Vec<(&'static str, &'static str)> {
        if self.host_path(GUEST_CA_BUNDLE).is_file() {
            vec![("SSL_CERT_FILE", GUEST_CA_BUNDLE), ("REQUESTS_CA_BUNDLE", GUEST_CA_BUNDLE)]
        } else {
            Vec::new()
        }
    }

    /// O Android não tem um `/etc/resolv.conf` para montar no convidado, e
    /// sem ele o glibc do Debian não resolve nome nenhum. Um symlink (o
    /// systemd-resolved aponta para `/run`) não resolve sob o PRoot e vira
    /// arquivo; um arquivo com conteúdo fica como está.
    pub fn ensure_resolv_conf(&self) -> std::io::Result<()> {
        let path = self.host_path("/etc/resolv.conf");
        match std::fs::symlink_metadata(&path) {
            Ok(m) if m.is_file() && m.len() > 0 => return Ok(()),
            Ok(m) if m.is_dir() => return Ok(()),
            Ok(_) => std::fs::remove_file(&path)?,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                if !self.host_path("/etc").is_dir() {
                    return Ok(());
                }
            }
            Err(e) => return Err(e),
        }
        std::fs::write(&path, DEFAULT_RESOLV_CONF)
    }

    /// [`Self::command_in`] com o teto de memória de agora (ram_guard.rs):
    /// núcleos presos e limites de Java, Ghidra e Python. As variáveis do
    /// chamador vencem as do teto. O teto volta para o vigia.
    pub fn command_limited(&self, argv: &[&str], extra_env: &[(&str, &str)], cwd: &str) -> (Command, Option<Budget>) {
        let budget = Budget::now();
        let limits = budget.as_ref().map(Budget::env).unwrap_or_default();
        let mut env: Vec<(&str, &str)> = limits
            .iter()
            .filter(|(k, _)| !extra_env.iter().any(|(ek, _)| ek == k))
            .map(|(k, v)| (k.as_str(), v.as_str()))
            .collect();
        env.extend_from_slice(extra_env);
        let mut cmd = self.command_in(argv, &env, cwd);
        if let Some(b) = &budget {
            ram_guard::pin(&mut cmd, &b.cpus);
        }
        (cmd, budget)
    }

    /// Igual a [`Self::command_in`] com cwd `/root`.
    pub fn command(&self, argv: &[&str], extra_env: &[(&str, &str)]) -> Command {
        self.command_in(argv, extra_env, "/root")
    }

    /// Caminho no Android de um caminho do convidado.
    pub fn host_path(&self, guest: &str) -> PathBuf {
        if guest == GUEST_WORKSPACE {
            return self.workspace.clone();
        }
        if let Some(rest) = guest.strip_prefix(GUEST_WORKSPACE).and_then(|r| r.strip_prefix('/')) {
            return self.workspace.join(rest);
        }
        let path = Path::new(guest);
        if self.same_path_binds.iter().any(|dir| path.starts_with(dir)) {
            return path.to_path_buf();
        }
        self.rootfs.join(guest.trim_start_matches('/'))
    }

    /// O RootfsService grava `rootfs.version` ao lado do rootfs só no fim da
    /// extração. Sem ele o Debian está ausente ou pela metade.
    pub fn extracted_version(&self) -> Option<String> {
        let marker = self.rootfs.parent()?.join("rootfs.version");
        std::fs::read_to_string(marker).ok().map(|s| s.trim().to_string()).filter(|s| !s.is_empty())
    }

    pub fn ready(&self) -> bool {
        self.proot.is_file() && self.extracted_version().is_some() && self.host_path("/usr/bin/env").exists()
    }

    /// Por que nada novo roda no Debian agora: o RootfsService está
    /// aplicando os complementos por cima dele (`rootfs.progress`).
    pub fn blocked(&self) -> Option<String> {
        let text = std::fs::read_to_string(self.rootfs.parent()?.join("rootfs.progress")).ok()?;
        let p: serde_json::Value = serde_json::from_str(&text).ok()?;
        let applying = p["kind"] == "import" && p["via"] == "addons" && p["state"] == "applying";
        applying.then(|| "os complementos da bancada estão sendo instalados no Linux local: espere terminar (alguns minutos)".to_string())
    }

    /// Algum processo do PRoot deste app está rodando (terminal, a IA,
    /// "Baixar o que falta"). No Android, /proc só mostra os do próprio app.
    pub fn processes_running(&self) -> bool {
        let names: Vec<&Path> = std::iter::once(self.proot.as_path()).chain(self.loader.as_deref()).collect();
        let Ok(dir) = std::fs::read_dir("/proc") else { return false };
        for entry in dir.flatten() {
            if !entry.file_name().to_string_lossy().bytes().all(|b| b.is_ascii_digit()) {
                continue;
            }
            let path = entry.path();
            if std::fs::read_link(path.join("exe")).is_ok_and(|exe| names.contains(&exe.as_path())) {
                return true;
            }
            let argv0 = std::fs::read(path.join("cmdline")).unwrap_or_default();
            let argv0 = argv0.split(|b| *b == 0).next().unwrap_or_default();
            if names.iter().any(|n| n.as_os_str().as_encoded_bytes() == argv0) {
                return true;
            }
        }
        false
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Output Guard
// ─────────────────────────────────────────────────────────────────────────────

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Guarded {
    pub stdout: String,
    pub stderr: String,
    pub truncated: bool,
    /// Caminho do log completo (visto de dentro do rootfs), quando cortou.
    pub log_path: Option<String>,
    pub total_chars: usize,
}

/// Começo e fim de `text` em `budget` caracteres, com a marca no meio.
fn head_tail(text: &str, budget: usize, note: &str) -> String {
    let count = text.chars().count();
    if count <= budget {
        return text.to_string();
    }
    let marker = format!("\n[… {} caracteres omitidos; {note} …]\n", count - budget);
    let keep = budget.saturating_sub(marker.chars().count()).max(40);
    let head_n = keep * 2 / 5;
    let tail_n = keep - head_n;
    let head: String = text.chars().take(head_n).collect();
    let tail: String = text.chars().skip(count - tail_n).collect();
    format!("{head}{marker}{tail}")
}

/// Nome de arquivo seguro a partir de um id qualquer.
fn safe_id(id: Option<&str>) -> String {
    let s: String = id
        .unwrap_or("cmd")
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() || c == '-' || c == '_' { c } else { '_' })
        .take(48)
        .collect();
    if s.is_empty() { "cmd".into() } else { s }
}

/// Aplica o guard. `log_dir_host` é o diretório real no Android onde o log
/// completo é gravado; `log_dir_guest` é como o agente o enxerga.
pub fn guard_output(
    stdout: &str,
    stderr: &str,
    command: &str,
    id: Option<&str>,
    log_dir_host: &Path,
    log_dir_guest: &str,
) -> Guarded {
    let total = stdout.chars().count() + stderr.chars().count();
    if total <= GUARD_LIMIT {
        return Guarded { stdout: stdout.into(), stderr: stderr.into(), truncated: false, log_path: None, total_chars: total };
    }
    let ms = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis()).unwrap_or(0);
    let name = format!("{ms}-{}.log", safe_id(id));
    let host = log_dir_host.join(&name);
    let guest = format!("{}/{}", log_dir_guest.trim_end_matches('/'), name);
    let full = format!("$ {command}\n\n=== stdout ({} chars) ===\n{stdout}\n\n=== stderr ({} chars) ===\n{stderr}\n", stdout.chars().count(), stderr.chars().count());
    let saved = std::fs::create_dir_all(log_dir_host).and_then(|_| std::fs::write(&host, full)).is_ok();
    let note = if saved { format!("saída completa em {guest}") } else { "não foi possível gravar o log completo".to_string() };

    // stderr fica com até 1/3 do orçamento (erros costumam estar no fim dele);
    // o que sobrar dele vai para o stdout.
    let err_chars = stderr.chars().count();
    let err_budget = err_chars.min(GUARD_LIMIT / 3);
    let out_budget = GUARD_LIMIT - err_budget;
    Guarded {
        stdout: head_tail(stdout, out_budget, &note),
        stderr: head_tail(stderr, err_budget.max(1), &note),
        truncated: true,
        log_path: saved.then_some(guest),
        total_chars: total,
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Execução
// ─────────────────────────────────────────────────────────────────────────────

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ShellRequest {
    pub command: String,
    /// Caminho do convidado. Ausente ou inexistente: `/workspace`.
    pub cwd: Option<String>,
    pub stdin: Option<String>,
    pub timeout_ms: Option<u64>,
    /// Id para cancelar e para nomear o log.
    pub call_id: Option<String>,
    #[serde(default)]
    pub env: Vec<(String, String)>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ShellResult {
    pub stdout: String,
    pub stderr: String,
    pub exit_code: i32,
    pub timed_out: bool,
    pub cancelled: bool,
    pub truncated: bool,
    pub log_path: Option<String>,
    pub cwd: String,
    pub duration_ms: u64,
}

/// Onde o shell do agente roda.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ToolTarget {
    /// Debian embarcado (PRoot).
    LocalProot,
    /// VM do Colab, por `colab ssh -s <sessão> -- bash -lc <comando>`.
    CloudColab,
}

/// Como alcançar a VM do Colab (vem da `ColabConfig`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CloudShell {
    pub colab_bin: String,
    pub session: String,
    pub ssh_key: String,
}

/// Diretório padrão na VM do Colab.
pub const CLOUD_WORKDIR: &str = "/content";

pub struct ProotBridge {
    exec: Arc<RootfsExec>,
    running: Mutex<HashMap<String, oneshot::Sender<()>>>,
    target: AtomicU8,
    cloud: std::sync::Mutex<Option<CloudShell>>,
}

static GLOBAL: OnceLock<Arc<ProotBridge>> = OnceLock::new();

impl ProotBridge {
    pub fn new(exec: RootfsExec) -> Self {
        Self {
            exec: Arc::new(exec),
            running: Mutex::new(HashMap::new()),
            target: AtomicU8::new(0),
            cloud: std::sync::Mutex::new(None),
        }
    }

    /// Instala a ponte usada pelo shell do agente. Só a primeira chamada vale.
    pub fn install_global(bridge: Arc<ProotBridge>) {
        let _ = GLOBAL.set(bridge);
    }

    pub fn global() -> Option<Arc<ProotBridge>> {
        GLOBAL.get().cloned()
    }

    pub fn exec(&self) -> &RootfsExec {
        &self.exec
    }

    /// Troca o destino do shell. `CloudColab` exige como chegar na VM.
    pub fn set_target(&self, target: ToolTarget, cloud: Option<CloudShell>) -> Result<(), String> {
        if target == ToolTarget::CloudColab {
            let c = cloud.ok_or("destino Nuvem sem configuração do Colab")?;
            *self.cloud.lock().map_err(|e| e.to_string())? = Some(c);
        }
        self.target.store(target as u8, Ordering::SeqCst);
        Ok(())
    }

    pub fn target(&self) -> ToolTarget {
        if self.target.load(Ordering::SeqCst) == ToolTarget::CloudColab as u8 {
            ToolTarget::CloudColab
        } else {
            ToolTarget::LocalProot
        }
    }

    fn cloud_shell(&self) -> Option<CloudShell> {
        (self.target() == ToolTarget::CloudColab).then(|| self.cloud.lock().ok().and_then(|c| c.clone())).flatten()
    }

    fn resolve_cwd(&self, wanted: Option<&str>) -> String {
        match wanted.map(str::trim).filter(|w| w.starts_with('/')) {
            Some(w) if self.exec.host_path(w).is_dir() => w.to_string(),
            _ => GUEST_WORKSPACE.to_string(),
        }
    }

    /// Cancela o comando `call_id`. `true` se ele estava rodando.
    pub async fn cancel(&self, call_id: &str) -> bool {
        match self.running.lock().await.remove(call_id) {
            Some(tx) => tx.send(()).is_ok(),
            None => false,
        }
    }

    /// Roda `bash -lc <command>` no destino atual (Debian local ou VM do
    /// Colab), com Output Guard. O log completo fica sempre no celular.
    pub async fn run(&self, req: ShellRequest) -> Result<ShellResult, String> {
        // Até o destino Nuvem passa pelo rootfs: o `colab` e o `ssh` moram lá.
        if !self.exec.ready() {
            return Err("O Linux embarcado ainda não está pronto (extração do rootfs não concluída).".into());
        }
        if let Some(why) = self.exec.blocked() {
            return Err(format!("O Linux embarcado está ocupado: {why}."));
        }
        let started = std::time::Instant::now();
        let _ = std::fs::create_dir_all(self.exec.host_path(GUEST_WORKSPACE));
        let env: Vec<(&str, &str)> = req.env.iter().map(|(k, v)| (k.as_str(), v.as_str())).collect();
        let cloud = self.cloud_shell();
        let local = cloud.is_none();
        let (argv, run_cwd, cwd): (Vec<String>, String, String) = match cloud {
            None => {
                let cwd = self.resolve_cwd(req.cwd.as_deref());
                (vec!["/bin/bash".into(), "-lc".into(), req.command.clone()], cwd.clone(), cwd)
            }
            Some(c) => {
                let remote = req
                    .cwd
                    .as_deref()
                    .map(str::trim)
                    .filter(|p| p.starts_with('/'))
                    .unwrap_or(CLOUD_WORKDIR)
                    .to_string();
                let script = format!("cd {} 2>/dev/null || cd {CLOUD_WORKDIR}; {}", shell_quote(&remote), req.command);
                // Vários argumentos depois de `--` viram um argv exato na VM
                // (docs do google-colab-cli, "Remote command").
                let argv = vec![c.colab_bin, "ssh".into(), "-s".into(), c.session, "-i".into(), c.ssh_key, "--".into(), "bash".into(), "-lc".into(), script];
                (argv, "/root".to_string(), remote)
            }
        };
        let argv_ref: Vec<&str> = argv.iter().map(String::as_str).collect();
        // Na Nuvem o trabalho roda na VM; aqui fica só o cliente ssh.
        let (mut cmd, budget) = if local {
            self.exec.command_limited(&argv_ref, &env, &run_cwd)
        } else {
            (self.exec.command_in(&argv_ref, &env, &run_cwd), None)
        };
        if req.stdin.is_some() {
            cmd.stdin(Stdio::piped());
        }
        let mut child = cmd.spawn().map_err(|e| format!("não foi possível iniciar o PRoot: {e}"))?;
        let watch = ram_guard::watch(budget, child.id());

        if let (Some(text), Some(mut sin)) = (req.stdin.clone(), child.stdin.take()) {
            tokio::spawn(async move {
                let _ = sin.write_all(text.as_bytes()).await;
            });
        }
        let mut out_pipe = child.stdout.take().expect("stdout piped");
        let mut err_pipe = child.stderr.take().expect("stderr piped");
        let out_task = tokio::spawn(async move {
            let mut b = Vec::new();
            let _ = out_pipe.read_to_end(&mut b).await;
            b
        });
        let err_task = tokio::spawn(async move {
            let mut b = Vec::new();
            let _ = err_pipe.read_to_end(&mut b).await;
            b
        });

        let (cancel_tx, cancel_rx) = oneshot::channel();
        if let Some(id) = &req.call_id {
            self.running.lock().await.insert(id.clone(), cancel_tx);
        }
        // Só um envio cancela. O remetente descartado (o mesmo call_id
        // reaproveitado por outro comando, que tomou o lugar no mapa) não
        // pode matar este processo.
        let cancel_rx = async {
            if cancel_rx.await.is_err() {
                std::future::pending::<()>().await;
            }
        };
        let timeout = Duration::from_millis(req.timeout_ms.unwrap_or(120_000).max(1000));

        let mut timed_out = false;
        let mut cancelled = false;
        let mut breach = None;
        let status = tokio::select! {
            s = child.wait() => s.ok(),
            _ = tokio::time::sleep(timeout) => { timed_out = true; None }
            _ = cancel_rx => { cancelled = true; None }
            b = watch => { breach = Some(b); None }
        };
        if status.is_none() {
            // --kill-on-exit: matar o PRoot derruba a árvore inteira do convidado.
            let _ = child.kill().await;
            let _ = child.wait().await;
        }
        if let Some(id) = &req.call_id {
            // O receptor deste comando já foi descartado pelo select!: só a
            // entrada fechada é dele, uma aberta é de um comando mais novo.
            let mut running = self.running.lock().await;
            if running.get(id).is_some_and(|tx| tx.is_closed()) {
                running.remove(id);
            }
        }

        let stdout = String::from_utf8_lossy(&out_task.await.unwrap_or_default()).into_owned();
        let mut stderr = String::from_utf8_lossy(&err_task.await.unwrap_or_default()).into_owned();
        if timed_out {
            stderr.push_str(&format!("\n[trecompi] tempo esgotado após {} s; processo encerrado", timeout.as_secs()));
        }
        if cancelled {
            stderr.push_str("\n[trecompi] cancelado");
        }
        if let Some(b) = &breach {
            stderr.push_str(&format!("\n[trecompi] {}. Feche outros apps e tente de novo, ou rode no Colab.", b.message()));
        }
        let g = guard_output(
            &stdout,
            &stderr,
            &req.command,
            req.call_id.as_deref(),
            &self.exec.host_path(GUEST_LOG_DIR),
            GUEST_LOG_DIR,
        );
        Ok(ShellResult {
            stdout: g.stdout,
            stderr: g.stderr,
            exit_code: status.and_then(|s| s.code()).unwrap_or(-1),
            timed_out,
            cancelled,
            truncated: g.truncated,
            log_path: g.log_path,
            cwd,
            duration_ms: started.elapsed().as_millis() as u64,
        })
    }

    /// Resposta no formato do `shell_execute` do locally-uncensored
    /// (`stdout`, `stderr`, `exitCode`, `timedOut`), mais `truncated`,
    /// `logPath` e `cwd`, para o shell do agente.
    pub async fn run_as_agent_shell(
        &self,
        command: String,
        args: Option<Vec<String>>,
        cwd: Option<String>,
        timeout_ms: Option<u64>,
        stdin: Option<String>,
        call_id: Option<String>,
    ) -> Result<serde_json::Value, String> {
        let mut line = command;
        for a in args.unwrap_or_default() {
            line.push(' ');
            line.push_str(&shell_quote(&a));
        }
        let r = self
            .run(ShellRequest { command: line, cwd, stdin, timeout_ms, call_id, env: Vec::new() })
            .await?;
        Ok(serde_json::json!({
            "stdout": r.stdout,
            "stderr": r.stderr,
            "exitCode": r.exit_code,
            "timedOut": r.timed_out,
            "truncated": r.truncated,
            "logPath": r.log_path,
            "cwd": r.cwd,
        }))
    }
}

/// Aspas simples de shell POSIX.
pub fn shell_quote(s: &str) -> String {
    if !s.is_empty() && s.chars().all(|c| c.is_ascii_alphanumeric() || "-_./=:@%+,".contains(c)) {
        return s.to_string();
    }
    format!("'{}'", s.replace('\'', r"'\''"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn exec_in(root: &Path, proot: PathBuf) -> RootfsExec {
        RootfsExec {
            proot,
            loader: None,
            rootfs: root.join("rootfs"),
            workspace: root.join("workspace"),
            proot_tmp: root.join("tmp"),
            same_path_binds: Vec::new(),
        }
    }

    #[test]
    fn nothing_new_runs_while_the_addons_are_applied() {
        let root = std::env::temp_dir().join(format!("lu-proot-blocked-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(root.join("rootfs")).unwrap();
        let e = exec_in(&root, "/x/libproot.so".into());
        assert_eq!(e.blocked(), None);
        let progress = |state: &str| {
            let json = format!(r#"{{"kind":"import","via":"addons","state":"{state}","done":0,"total":0}}"#);
            std::fs::write(root.join("rootfs.progress"), json).unwrap();
        };
        progress("applying");
        assert!(e.blocked().is_some_and(|why| why.contains("complementos")));
        progress("downloading");
        assert_eq!(e.blocked(), None);
        progress("staged");
        assert_eq!(e.blocked(), None);
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn a_running_proot_is_seen_in_proc() {
        if !Path::new("/proc/self/exe").exists() {
            return;
        }
        let root = std::env::temp_dir().join(format!("lu-proot-busy-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        let fake = root.join("libproot.so");
        std::fs::copy("/bin/sleep", &fake).unwrap();
        let e = exec_in(&root, fake.clone());
        assert!(!e.processes_running());
        let mut child = std::process::Command::new(&fake).arg("30").spawn().unwrap();
        let seen = (0..50).any(|_| {
            std::thread::sleep(Duration::from_millis(20));
            e.processes_running()
        });
        let _ = child.kill();
        let _ = child.wait();
        assert!(seen, "o processo de {} não apareceu em /proc", fake.display());
        assert!(!e.processes_running());
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn short_output_passes_untouched() {
        let dir = std::env::temp_dir().join("trecompi-guard-a");
        let g = guard_output("ok", "", "true", Some("x"), &dir, GUEST_LOG_DIR);
        assert!(!g.truncated);
        assert_eq!(g.stdout, "ok");
        assert!(g.log_path.is_none());
    }

    #[test]
    fn long_output_is_cut_and_logged_in_full() {
        let dir = std::env::temp_dir().join(format!("trecompi-guard-{}", std::process::id()));
        let out: String = (0..2000).map(|i| format!("linha {i}\n")).collect();
        let err = "erro final: arquivo não encontrado".repeat(50);
        let g = guard_output(&out, &err, "jadx app.apk", Some("call/1"), &dir, GUEST_LOG_DIR);
        assert!(g.truncated);
        assert!(g.stdout.chars().count() + g.stderr.chars().count() <= GUARD_LIMIT);
        assert!(g.stdout.starts_with("linha 0"));
        assert!(g.stdout.trim_end().ends_with("linha 1999"));
        let guest = g.log_path.unwrap();
        assert!(guest.starts_with("/workspace/.logs/") && guest.ends_with("-call_1.log"));
        let name = guest.rsplit('/').next().unwrap();
        let full = std::fs::read_to_string(dir.join(name)).unwrap();
        assert!(full.contains("linha 1000") && full.contains("$ jadx app.apk"));
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn env_has_dotnet_switches_and_tool_path_first() {
        let env = RootfsExec::base_env();
        assert!(env.contains(&("DOTNET_EnableWriteXorExecute", "0")));
        assert!(env.contains(&("COMPlus_EnableDiagnostics", "0")));
        let path = env.iter().find(|(k, _)| *k == "PATH").unwrap().1;
        assert!(path.contains("/opt/tools:/opt/workbench/bin:"));
        assert!(path.starts_with("/opt/venv/bin:"));
    }

    #[test]
    fn resolv_conf_and_ca_bundle_follow_the_rootfs() {
        let root = std::env::temp_dir().join(format!("lu-proot-etc-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let e = RootfsExec {
            proot: "/x/libproot.so".into(),
            loader: None,
            rootfs: root.join("rootfs"),
            workspace: root.join("workspace"),
            proot_tmp: root.join("tmp"),
            same_path_binds: Vec::new(),
        };
        let etc = e.host_path("/etc");
        let resolv = e.host_path("/etc/resolv.conf");

        // Rootfs ainda não extraído: nada é criado.
        e.ensure_resolv_conf().unwrap();
        assert!(!etc.exists());

        std::fs::create_dir_all(etc.join("ssl/certs")).unwrap();
        #[cfg(unix)]
        std::os::unix::fs::symlink("/run/systemd/resolve/stub-resolv.conf", &resolv).unwrap();
        e.ensure_resolv_conf().unwrap();
        assert!(std::fs::symlink_metadata(&resolv).unwrap().is_file());
        assert_eq!(std::fs::read_to_string(&resolv).unwrap(), DEFAULT_RESOLV_CONF);

        std::fs::write(&resolv, "nameserver 9.9.9.9\n").unwrap();
        e.ensure_resolv_conf().unwrap();
        assert_eq!(std::fs::read_to_string(&resolv).unwrap(), "nameserver 9.9.9.9\n");

        assert!(e.tls_env().is_empty());
        std::fs::write(e.host_path(GUEST_CA_BUNDLE), "-----BEGIN CERTIFICATE-----\n").unwrap();
        assert!(e.tls_env().contains(&("SSL_CERT_FILE", GUEST_CA_BUNDLE)));
        assert!(e.tls_env().contains(&("REQUESTS_CA_BUNDLE", GUEST_CA_BUNDLE)));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn workspace_lives_outside_the_rootfs() {
        let e = RootfsExec {
            proot: "/x/libproot.so".into(),
            loader: None,
            rootfs: "/f/rootfs".into(),
            workspace: "/f/workspace".into(),
            proot_tmp: "/c/proot".into(),
            same_path_binds: Vec::new(),
        };
        assert_eq!(e.host_path("/workspace/.logs/a.log"), PathBuf::from("/f/workspace/.logs/a.log"));
        assert_eq!(e.host_path("/workspace"), PathBuf::from("/f/workspace"));
        assert_eq!(e.host_path("/workspaces/x"), PathBuf::from("/f/rootfs/workspaces/x"));
        assert_eq!(e.host_path("/opt/tools"), PathBuf::from("/f/rootfs/opt/tools"));
    }

    #[test]
    fn agent_folders_keep_their_path_in_the_linux() {
        let e = RootfsExec {
            proot: "/x/libproot.so".into(),
            loader: None,
            rootfs: "/f/rootfs".into(),
            workspace: "/f/workspace".into(),
            proot_tmp: "/c".into(),
            same_path_binds: vec!["/d/agent-workspace".into()],
        };
        assert_eq!(e.host_path("/d/agent-workspace/chat/a.zip"), PathBuf::from("/d/agent-workspace/chat/a.zip"));
        assert_eq!(e.host_path("/d/agent-workspace2/a"), PathBuf::from("/f/rootfs/d/agent-workspace2/a"));
        let cmd = e.command_in(&["true"], &[], "/root");
        let args: Vec<String> = cmd.as_std().get_args().map(|a| a.to_string_lossy().into_owned()).collect();
        let at = args.iter().position(|a| a == "/d/agent-workspace").expect("bind");
        assert_eq!(args[at - 1], "-b");
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn the_shell_starts_in_the_chat_folder_of_the_agent() {
        let (bridge, dir) = fake_bridge("agentdir");
        let agent = dir.join("agent-workspace");
        let chat = agent.join("chat-1");
        std::fs::create_dir_all(&chat).unwrap();
        let mut exec = bridge.exec().clone();
        exec.same_path_binds = vec![agent];
        let bridge = ProotBridge::new(exec);
        let r = bridge
            .run(ShellRequest { command: "pwd".into(), cwd: Some(chat.display().to_string()), timeout_ms: Some(10_000), ..Default::default() })
            .await
            .unwrap();
        assert_eq!(r.cwd, chat.display().to_string());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn tool_target_switches_and_needs_colab_config() {
        let b = ProotBridge::new(RootfsExec {
            proot: "/x/libproot.so".into(),
            loader: None,
            rootfs: "/f/rootfs".into(),
            workspace: "/f/workspace".into(),
            proot_tmp: "/c".into(),
            same_path_binds: Vec::new(),
        });
        assert_eq!(b.target(), ToolTarget::LocalProot);
        assert!(b.set_target(ToolTarget::CloudColab, None).is_err());
        let c = CloudShell { colab_bin: "/root/.local/bin/colab".into(), session: "trecompi".into(), ssh_key: "/root/.ssh/id_ed25519".into() };
        b.set_target(ToolTarget::CloudColab, Some(c)).unwrap();
        assert_eq!(b.target(), ToolTarget::CloudColab);
        assert_eq!(b.cloud_shell().unwrap().session, "trecompi");
        b.set_target(ToolTarget::LocalProot, None).unwrap();
        assert!(b.cloud_shell().is_none());
        assert_eq!(serde_json::to_string(&ToolTarget::CloudColab).unwrap(), "\"cloud_colab\"");
    }

    /// Ponte com um "proot" de mentira que pula até `-w <cwd>` e executa o
    /// resto (`/usr/bin/env -i ... /bin/bash -lc <cmd>`) no próprio host.
    #[cfg(unix)]
    fn fake_bridge(tag: &str) -> (ProotBridge, PathBuf) {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("trecompi-bridge-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("rootfs/usr/bin")).unwrap();
        std::fs::write(dir.join("rootfs/usr/bin/env"), b"").unwrap();
        std::fs::write(dir.join("rootfs.version"), b"test").unwrap();
        let proot = dir.join("libproot.so");
        std::fs::write(&proot, "#!/bin/sh\nwhile [ $# -gt 0 ]; do case \"$1\" in -w) shift 2; break;; *) shift;; esac; done\nexec \"$@\"\n").unwrap();
        std::fs::set_permissions(&proot, std::fs::Permissions::from_mode(0o755)).unwrap();
        let exec = RootfsExec {
            proot,
            loader: None,
            rootfs: dir.join("rootfs"),
            workspace: dir.join("workspace"),
            proot_tmp: dir.join("tmp"),
            same_path_binds: Vec::new(),
        };
        (ProotBridge::new(exec), dir)
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn reused_call_id_neither_kills_the_first_nor_orphans_the_second() {
        let (bridge, dir) = fake_bridge("reuse");
        let bridge = Arc::new(bridge);
        let req = |cmd: &str| ShellRequest { command: cmd.into(), call_id: Some("x".into()), timeout_ms: Some(20_000), ..Default::default() };

        let b = bridge.clone();
        let first = tokio::spawn(async move { b.run(req("sleep 1; echo primeiro")).await });
        tokio::time::sleep(Duration::from_millis(300)).await;
        let b = bridge.clone();
        let second = tokio::spawn(async move { b.run(req("exec sleep 15")).await });

        let a = first.await.unwrap().unwrap();
        assert_eq!(a.exit_code, 0, "o primeiro foi morto: {a:?}");
        assert!(!a.cancelled);
        assert_eq!(a.stdout.trim(), "primeiro");

        // O fim do primeiro não pode ter tirado o segundo do mapa.
        assert!(bridge.cancel("x").await, "o segundo comando ficou sem cancelamento");
        let b = second.await.unwrap().unwrap();
        assert!(b.cancelled && !b.timed_out);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn command_without_call_id_runs_to_the_end() {
        let (bridge, dir) = fake_bridge("noid");
        let r = bridge
            .run(ShellRequest { command: "sleep 0.3; echo fim".into(), timeout_ms: Some(10_000), ..Default::default() })
            .await
            .unwrap();
        assert_eq!((r.exit_code, r.stdout.trim(), r.cancelled), (0, "fim", false));
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn quoting() {
        assert_eq!(shell_quote("a.apk"), "a.apk");
        assert_eq!(shell_quote("it's here"), r"'it'\''s here'");
    }
}
