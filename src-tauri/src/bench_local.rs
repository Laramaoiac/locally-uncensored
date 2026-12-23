//! Trecompi Studio: completa a bancada no Debian do celular.
//!
//! O botão "Baixar o que falta" roda `rootfs/bench-local.sh` dentro do PRoot.
//! Ele clona em `/opt/workbench` os repositórios do `rootfs/repos.sh` que
//! ainda não estão lá, depois instala as etapas do `rootfs/full.sh` que ainda
//! não deram ok no `STATUS.txt`. Os três scripts vão embutidos no app e são
//! gravados no rootfs a cada execução: o celular sempre usa a versão do APK.
//!
//! Roda sempre no Linux local, mesmo com as ferramentas apontadas para o
//! Colab: é o Debian do app que está sendo completado.
//!
//! O token do GitHub (só para os repositórios privados) vai pelo stdin do
//! script: não aparece em argv nem fica em arquivo.
//!
//! Sem dependência do Tauri; os comandos ficam em commands/trecompi.rs.

use std::path::Path;
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::sync::{broadcast, Mutex, Notify};

use crate::colab_power::strip_ansi;
use crate::proot_bridge::RootfsExec;
use crate::ram_guard;

pub const BENCH_LOCAL_SH: &str = include_str!("../trecompi/rootfs/bench-local.sh");
pub const REPOS_SH: &str = include_str!("../trecompi/rootfs/repos.sh");
pub const FULL_SH: &str = include_str!("../trecompi/rootfs/full.sh");
pub const DOCTOR_FULL_SH: &str = include_str!("../trecompi/rootfs/doctor-full.sh");

/// Onde os scripts ficam no convidado.
pub const GUEST_SCRIPTS: &str = "/opt/workbench/scripts/local";
pub const GUEST_STATUS: &str = "/opt/workbench/STATUS.txt";
const GUEST_DOCTOR: &str = "/opt/workbench/scripts/doctor-full.sh";

const MARK: &str = "TRECOMPI_LOCAL ";
const ERROR_MARK: &str = "ERRO_BANCADA_LOCAL:";

/// Compilar a bancada toda num celular leva horas; isto só pega um processo
/// travado de vez.
const DEADLINE: Duration = Duration::from_secs(12 * 60 * 60);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum BenchMode {
    /// Só clona os repositórios que faltam.
    Repos,
    /// Só instala as ferramentas que faltam.
    Tools,
    /// Os dois, nessa ordem (algumas etapas compilam a partir dos repositórios).
    All,
}

impl BenchMode {
    fn arg(self) -> &'static str {
        match self {
            BenchMode::Repos => "repos",
            BenchMode::Tools => "tools",
            BenchMode::All => "all",
        }
    }
}

/// O que falta, lido do disco sem entrar no PRoot.
#[derive(Debug, Clone, Default, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BenchStatus {
    /// O Debian do app está extraído e pode rodar comandos.
    pub ready: bool,
    pub running: bool,
    pub repos_total: usize,
    pub missing_public: Vec<String>,
    /// Privados que faltam: só baixam com o token do GitHub.
    pub missing_private: Vec<String>,
    pub steps_total: usize,
    pub steps_ok: Vec<String>,
    pub steps_failed: Vec<String>,
    /// Etapas que nunca rodaram neste Linux.
    pub steps_pending: Vec<String>,
    /// Espaço livre onde o Debian está, em MiB.
    pub free_mib: Option<u64>,
}

/// Resultado de uma execução que chegou ao fim (com ou sem itens falhos).
#[derive(Debug, Clone, Default, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BenchSummary {
    pub repos_ok: Vec<String>,
    pub repos_failed: Vec<String>,
    pub repos_private: Vec<String>,
    pub steps_ok: Vec<String>,
    pub steps_failed: Vec<String>,
}

/// Evento `trecompi://bench-local` para a página.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum BenchEvent {
    Log { line: String },
    #[serde(rename_all = "camelCase")]
    Progress { phase: String, index: u32, total: u32, name: String },
    Finished { summary: BenchSummary },
    Failed { error: String },
}

pub struct BenchLocal {
    exec: RootfsExec,
    lock: Mutex<()>,
    running: AtomicBool,
    cancel: Notify,
    events: broadcast::Sender<BenchEvent>,
}

impl BenchLocal {
    pub fn new(exec: RootfsExec) -> Self {
        let (events, _) = broadcast::channel(256);
        Self { exec, lock: Mutex::new(()), running: AtomicBool::new(false), cancel: Notify::new(), events }
    }

    pub fn subscribe(&self) -> broadcast::Receiver<BenchEvent> {
        self.events.subscribe()
    }

    pub fn status(&self) -> BenchStatus {
        let mut s = scan(&self.exec.rootfs);
        s.ready = self.exec.ready();
        s.running = self.running.load(Ordering::SeqCst);
        s.free_mib = free_mib(&self.exec.rootfs);
        s
    }

    /// Para a execução em andamento (o PRoot mata a árvore inteira). O que já
    /// terminou fica; um clone pela metade é apagado na próxima vez.
    pub fn cancel(&self) -> bool {
        if self.running.load(Ordering::SeqCst) {
            self.cancel.notify_waiters();
            true
        } else {
            false
        }
    }

    pub async fn install(&self, mode: BenchMode, token: Option<String>) -> Result<BenchSummary, String> {
        let result = self.install_inner(mode, token).await;
        let _ = self.events.send(match &result {
            Ok(summary) => BenchEvent::Finished { summary: summary.clone() },
            Err(error) => BenchEvent::Failed { error: error.clone() },
        });
        result
    }

    async fn install_inner(&self, mode: BenchMode, token: Option<String>) -> Result<BenchSummary, String> {
        let _guard = self.lock.try_lock().map_err(|_| "a bancada já está sendo baixada; acompanhe o progresso".to_string())?;
        if !self.exec.ready() {
            return Err("o Linux local ainda não está pronto: espere a preparação terminar".into());
        }
        if let Some(why) = self.exec.blocked() {
            return Err(why);
        }
        self.write_scripts().map_err(|e| format!("não consegui gravar os scripts no Linux local: {e}"))?;

        let script = format!("{GUEST_SCRIPTS}/bench-local.sh");
        let (mut cmd, budget) = self.exec.command_limited(&["/bin/bash", &script, mode.arg()], &[], "/root");
        cmd.stdin(Stdio::piped());
        let mut child = cmd.spawn().map_err(|e| format!("não consegui abrir o Linux local: {e}"))?;
        let _running = Running::set(&self.running);
        if let Some(b) = &budget {
            let _ = self.events.send(BenchEvent::Log { line: format!("[trecompi] {}", b.describe()) });
        }
        let watch = ram_guard::watch(budget, child.id());
        tokio::pin!(watch);

        if let Some(mut stdin) = child.stdin.take() {
            let line = format!("{}\n", token.as_deref().map(str::trim).unwrap_or(""));
            let _ = stdin.write_all(line.as_bytes()).await;
            let _ = stdin.shutdown().await;
        }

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

        let deadline = tokio::time::Instant::now() + DEADLINE;
        let cancelled = self.cancel.notified();
        tokio::pin!(cancelled);
        let mut run = Run::default();
        loop {
            tokio::select! {
                line = rx.recv() => match line {
                    Some(line) => {
                        for ev in run.feed(&line) {
                            let _ = self.events.send(ev);
                        }
                    }
                    None => break,
                },
                _ = &mut cancelled => {
                    let _ = child.kill().await;
                    return Err("cancelado: o que já terminou ficou instalado; toque de novo para continuar".into());
                }
                _ = tokio::time::sleep_until(deadline) => {
                    let _ = child.kill().await;
                    return Err("passou de 12 h sem terminar; toque de novo para continuar de onde parou".into());
                }
                breach = &mut watch => {
                    let _ = child.kill().await;
                    return Err(format!("{}. O que já terminou ficou instalado; feche outros apps e toque de novo para continuar", breach.message()));
                }
            }
        }
        let status = child.wait().await.map_err(|e| e.to_string())?;
        run.finish(status.success(), status.code())
    }

    /// Grava os scripts embutidos no rootfs. O doctor-full.sh vai para o lugar
    /// em que o rootfs completo o põe, para `doctor-full.sh` funcionar igual.
    fn write_scripts(&self) -> std::io::Result<()> {
        let dir = self.exec.host_path(GUEST_SCRIPTS);
        std::fs::create_dir_all(&dir)?;
        for (name, text) in [("bench-local.sh", BENCH_LOCAL_SH), ("repos.sh", REPOS_SH), ("full.sh", FULL_SH)] {
            write_exec(&dir.join(name), text)?;
        }
        write_exec(&self.exec.host_path(GUEST_DOCTOR), DOCTOR_FULL_SH)
    }
}

pub(crate) fn write_exec(path: &Path, content: impl AsRef<[u8]>) -> std::io::Result<()> {
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, content)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o755))?;
    }
    std::fs::rename(&tmp, path)
}

/// Liga a flag enquanto o processo existe, mesmo se a função sair por erro.
struct Running<'a>(&'a AtomicBool);

impl<'a> Running<'a> {
    fn set(flag: &'a AtomicBool) -> Self {
        flag.store(true, Ordering::SeqCst);
        Self(flag)
    }
}

impl Drop for Running<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::SeqCst);
    }
}

/// Lê a saída do bench-local.sh linha a linha.
#[derive(Debug, Default)]
struct Run {
    summary: BenchSummary,
    done: bool,
    error: Option<String>,
    recent: Vec<String>,
}

impl Run {
    fn feed(&mut self, line: &str) -> Vec<BenchEvent> {
        let t = line.trim();
        if t.is_empty() {
            return Vec::new();
        }
        if let Some(rest) = t.strip_prefix(MARK) {
            return self.mark(rest).into_iter().collect();
        }
        if let Some(i) = t.find(ERROR_MARK) {
            self.error = Some(t[i + ERROR_MARK.len()..].trim().to_string());
        }
        self.recent.push(t.to_string());
        if self.recent.len() > 8 {
            self.recent.remove(0);
        }
        if t.starts_with("[bancada]") || t.starts_with(ERROR_MARK) {
            vec![BenchEvent::Log { line: t.to_string() }]
        } else {
            Vec::new()
        }
    }

    fn mark(&mut self, rest: &str) -> Option<BenchEvent> {
        let mut it = rest.split_whitespace();
        let what = it.next()?;
        let s = &mut self.summary;
        match what {
            "progress" => {
                let phase = it.next()?.to_string();
                let index = it.next()?.parse().ok()?;
                let total = it.next()?.parse().ok()?;
                let name = it.next().unwrap_or_default().to_string();
                return Some(BenchEvent::Progress { phase, index, total, name });
            }
            "done" => self.done = true,
            _ => {
                let name = it.next()?.to_string();
                match what {
                    "repo_ok" => s.repos_ok.push(name),
                    "repo_fail" => s.repos_failed.push(name),
                    "repo_private" => s.repos_private.push(name),
                    "step_ok" => s.steps_ok.push(name),
                    "step_fail" => s.steps_failed.push(name),
                    _ => {}
                }
            }
        }
        None
    }

    fn finish(self, success: bool, code: Option<i32>) -> Result<BenchSummary, String> {
        if let Some(e) = self.error {
            return Err(e);
        }
        if self.done && success {
            return Ok(self.summary);
        }
        let tail = self.recent.iter().rev().take(2).rev().cloned().collect::<Vec<_>>().join(" | ");
        Err(format!("o script parou antes do fim (saída {}): {tail}", code.unwrap_or(-1)))
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// O que falta
// ─────────────────────────────────────────────────────────────────────────────

/// Repositórios da bancada: (públicos, privados), na ordem do repos.sh. Os de
/// MESA_SO_PRONTOS ficam de fora: vêm compilados nos complementos.
pub fn repo_lists() -> (Vec<String>, Vec<String>) {
    let ready = bash_array(REPOS_SH, "MESA_SO_PRONTOS");
    let mut public = bash_array(REPOS_SH, "FULL_REPOS");
    public.extend(bash_array(REPOS_SH, "MESA_REPOS").into_iter().filter(|r| !ready.contains(r)));
    let mut private = bash_array(REPOS_SH, "FULL_PRIVATE");
    private.extend(bash_array(REPOS_SH, "EXTRA_PRIVATE"));
    (public, private)
}

/// Etapas do full.sh, na ordem em que rodam.
pub fn all_steps() -> Vec<String> {
    let Some(start) = FULL_SH.find("FULL_ALL_STEPS=\"") else { return Vec::new() };
    let rest = &FULL_SH[start + "FULL_ALL_STEPS=\"".len()..];
    let end = rest.find('"').unwrap_or(rest.len());
    rest[..end].split_whitespace().map(String::from).collect()
}

/// `NOME=( a b c )` de um script bash, em uma ou várias linhas.
fn bash_array(src: &str, name: &str) -> Vec<String> {
    let head = format!("{name}=(");
    let Some(start) = src.lines().position(|l| l.trim_start().starts_with(&head)) else { return Vec::new() };
    let mut out = Vec::new();
    for (i, line) in src.lines().skip(start).enumerate() {
        let mut body = line.split('#').next().unwrap_or_default();
        if i == 0 {
            body = &body[body.find('(').map_or(0, |p| p + 1)..];
        }
        let closed = body.contains(')');
        let body = body.split(')').next().unwrap_or_default();
        out.extend(body.split_whitespace().map(String::from));
        if closed {
            break;
        }
    }
    out
}

/// Os privados cujos nomes só aparecem numa lista de um repositório também
/// privado (o repos.sh é público). Vazia enquanto ele não foi baixado.
fn listed_private(workbench: &Path) -> Vec<String> {
    let text = std::fs::read_to_string(workbench.join("bancada-workbench-apk/repositorios-privados.txt")).unwrap_or_default();
    let valid = |n: &&str| {
        n.starts_with(|c: char| c.is_ascii_alphanumeric() || c == '_') && n.chars().all(|c| c.is_ascii_alphanumeric() || "._-".contains(c))
    };
    text.lines().map(|l| l.split('#').next().unwrap_or_default().trim()).filter(valid).map(String::from).collect()
}

/// O que falta no rootfs em `rootfs` (caminho do Android).
fn scan(rootfs: &Path) -> BenchStatus {
    let workbench = rootfs.join("opt/workbench");
    let (public, mut private) = repo_lists();
    private.extend(listed_private(&workbench));
    let missing = |names: &[String]| -> Vec<String> {
        names.iter().filter(|n| std::fs::symlink_metadata(workbench.join(n)).is_err()).cloned().collect()
    };
    let status_text = std::fs::read_to_string(rootfs.join(GUEST_STATUS.trim_start_matches('/'))).unwrap_or_default();
    let (ok, failed) = parse_status(&status_text);
    let steps = all_steps();
    BenchStatus {
        repos_total: public.len() + private.len(),
        missing_public: missing(&public),
        missing_private: missing(&private),
        steps_total: steps.len(),
        steps_pending: steps.iter().filter(|s| !ok.contains(s) && !failed.contains(s)).cloned().collect(),
        steps_ok: steps.iter().filter(|s| ok.contains(s)).cloned().collect(),
        steps_failed: steps.iter().filter(|s| failed.contains(s) && !ok.contains(s)).cloned().collect(),
        ..BenchStatus::default()
    }
}

/// Etapas com `ok` e com `FALHOU` no STATUS.txt.
fn parse_status(text: &str) -> (Vec<String>, Vec<String>) {
    let (mut ok, mut failed) = (Vec::new(), Vec::new());
    for line in text.lines() {
        let mut it = line.split_whitespace();
        match (it.next(), it.next()) {
            (Some("ok"), Some(step)) => ok.push(step.to_string()),
            (Some("FALHOU"), Some(step)) => failed.push(step.to_string()),
            _ => {}
        }
    }
    (ok, failed)
}

#[cfg(unix)]
pub(crate) fn free_mib(path: &Path) -> Option<u64> {
    use std::os::unix::ffi::OsStrExt;
    let c = std::ffi::CString::new(path.as_os_str().as_bytes()).ok()?;
    let mut st: libc::statvfs = unsafe { std::mem::zeroed() };
    // SAFETY: `c` é um caminho terminado em NUL e `st` é escrito pela chamada.
    if unsafe { libc::statvfs(c.as_ptr(), &mut st) } != 0 {
        return None;
    }
    Some((st.f_bavail as u64).saturating_mul(st.f_frsize as u64) >> 20)
}

#[cfg(not(unix))]
pub(crate) fn free_mib(_path: &Path) -> Option<u64> {
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lists_come_from_repos_sh() {
        let (public, private) = repo_lists();
        assert!(public.len() >= 50, "{public:?}");
        for r in ["Anaconda", "ghidra", "radare2", "locally-uncensored", "claude-skills", "python-for-android", "binwalk", "UEViewer"] {
            assert!(public.iter().any(|p| p == r), "falta {r}");
        }
        for r in ["scummvm", "ImHex", "FFmpeg"] {
            assert!(!public.iter().any(|p| p == r), "{r} vem pronto nos complementos");
        }
        let mut unique = public.clone();
        unique.sort();
        unique.dedup();
        assert_eq!(unique.len(), public.len(), "repositório repetido");
        assert_eq!(private, ["zorbie-engine-kt", "android-compose-template", "antigravity-workbench-backup", "bancada-workbench-apk"]);
        assert!(public.iter().all(|r| !private.contains(r)));
    }

    #[test]
    fn steps_come_from_full_sh() {
        let steps = all_steps();
        assert_eq!(steps.first().map(String::as_str), Some("apt"));
        assert_eq!(steps.last().map(String::as_str), Some("renpy"));
        for s in &steps {
            let f = format!("full_{}() {{", s.replace('-', "_"));
            assert!(FULL_SH.contains(&f), "full.sh sem {f}");
        }
    }

    #[test]
    fn arrays_on_one_or_many_lines() {
        let src = "A=(x y) # c\nB=(\n  p q # r )\n  s\n)\nC=(z)\n";
        assert_eq!(bash_array(src, "A"), ["x", "y"]);
        assert_eq!(bash_array(src, "B"), ["p", "q", "s"]);
        assert_eq!(bash_array(src, "D"), Vec::<String>::new());
    }

    #[test]
    fn scan_finds_what_is_missing() {
        let dir = std::env::temp_dir().join(format!("bench-local-{}", std::process::id()));
        let wb = dir.join("opt/workbench");
        std::fs::create_dir_all(wb.join("ghidra")).unwrap();
        std::fs::create_dir_all(wb.join("zorbie-engine-kt")).unwrap();
        std::fs::write(wb.join("STATUS.txt"), "# x\nok      apt (10s)\nFALHOU  jdk25 (saída 1, 3s): erro\nok      jadx (2s)\ncodigo  FEX: nao\n").unwrap();
        let s = scan(&dir);
        assert!(!s.missing_public.contains(&"ghidra".to_string()));
        assert!(s.missing_public.contains(&"radare2".to_string()));
        assert!(!s.missing_private.contains(&"zorbie-engine-kt".to_string()));
        assert!(s.missing_private.contains(&"android-compose-template".to_string()));
        assert_eq!(s.steps_ok, ["apt", "jadx"]);
        assert_eq!(s.steps_failed, ["jdk25"]);
        assert!(s.steps_pending.contains(&"ghidra".to_string()) && !s.steps_pending.contains(&"apt".to_string()));
        assert_eq!(s.repos_total, s.missing_public.len() + s.missing_private.len() + 2);

        std::fs::create_dir_all(wb.join("bancada-workbench-apk")).unwrap();
        std::fs::write(wb.join("bancada-workbench-apk/repositorios-privados.txt"), "# nomes\num-privado  # nota\n\n../fora\noutro.privado\n").unwrap();
        let s = scan(&dir);
        assert!(["um-privado", "outro.privado"].iter().all(|r| s.missing_private.contains(&r.to_string())), "{:?}", s.missing_private);
        assert!(!s.missing_private.iter().any(|r| r.contains('/')));
        assert_eq!(s.repos_total, s.missing_public.len() + s.missing_private.len() + 3);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn run_reads_marks_logs_and_errors() {
        let mut run = Run::default();
        assert_eq!(
            run.feed("TRECOMPI_LOCAL progress repos 2 7 radare2"),
            [BenchEvent::Progress { phase: "repos".into(), index: 2, total: 7, name: "radare2".into() }]
        );
        assert!(run.feed("TRECOMPI_LOCAL repo_ok radare2").is_empty());
        run.feed("TRECOMPI_LOCAL repo_private zorbie-engine-kt");
        run.feed("TRECOMPI_LOCAL step_fail ghidra");
        assert_eq!(run.feed("[bancada] radare2 (2/7): ok"), [BenchEvent::Log { line: "[bancada] radare2 (2/7): ok".into() }]);
        assert!(run.feed("Cloning into ...").is_empty());
        run.feed("TRECOMPI_LOCAL done");
        let s = run.finish(true, Some(0)).unwrap();
        assert_eq!(s.repos_ok, ["radare2"]);
        assert_eq!(s.repos_private, ["zorbie-engine-kt"]);
        assert_eq!(s.steps_failed, ["ghidra"]);

        let mut run = Run::default();
        run.feed("ERRO_BANCADA_LOCAL: pouco espaço no celular");
        assert_eq!(run.finish(false, Some(1)).unwrap_err(), "pouco espaço no celular");

        let mut run = Run::default();
        run.feed("fatal: unable to access");
        let e = run.finish(false, Some(128)).unwrap_err();
        assert!(e.contains("128") && e.contains("fatal: unable to access"), "{e}");
    }

    /// Os comandos do Tauri exigem futures `Send`.
    #[test]
    fn install_future_is_send() {
        fn send<T: Send>(_: &T) {}
        let exec = RootfsExec {
            proot: "/nao/existe/proot".into(),
            loader: None,
            rootfs: std::env::temp_dir().join("bench-local-nada"),
            workspace: std::env::temp_dir().join("bench-local-ws"),
            proot_tmp: std::env::temp_dir(),
            same_path_binds: Vec::new(),
        };
        let bench = BenchLocal::new(exec);
        let fut = bench.install(BenchMode::All, None);
        send(&fut);
        let err = tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(fut).unwrap_err();
        assert!(err.contains("não está pronto"), "{err}");
        assert!(!bench.status().running);
    }

    #[test]
    fn modes_match_the_script() {
        for m in [BenchMode::Repos, BenchMode::Tools, BenchMode::All] {
            assert!(BENCH_LOCAL_SH.contains(&format!("{} |", m.arg())) || BENCH_LOCAL_SH.contains(&format!("| {})", m.arg())));
        }
        assert_eq!(serde_json::from_str::<BenchMode>("\"all\"").unwrap(), BenchMode::All);
    }
}
