//! A Mesa: o motor da bancada (`motor.py`) rodando no Linux local, sem nuvem
//! e sem IA.
//!
//! Cada arquivo aberto na Mesa vira um trabalho em `/workspace/mesa/<id>`:
//! o arquivo em `entrada/` e o resultado do motor em `saida/` (relatório,
//! logs de cada etapa, o que saiu de cada ferramenta). `/workspace` fica fora
//! do rootfs, então reextrair o Debian numa atualização não apaga nada.
//!
//! O `motor.py` vai dentro do APK. Se o rootfs não tem o motor, ou tem um
//! mais velho que o do APK, este grava o do APK por cima; um mais novo, vindo
//! dos complementos, fica.
//!
//! O motor imprime cada passo numa linha `MOTOR {json}`; elas viram eventos
//! `trecompi://mesa` para a página. Para cancelar, o motor recebe SIGTERM: ele
//! mata a ferramenta da vez e ainda grava o relatório com o que já terminou.

use std::path::{Component, Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::time::Duration;

use serde::Serialize;
use serde_json::Value;
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::sync::{broadcast, Mutex, Notify};

use crate::bench_local::{free_mib, write_exec};
use crate::colab_power::strip_ansi;
use crate::proot_bridge::RootfsExec;
use crate::ram_guard;

pub const MOTOR_PY: &str = include_str!("../trecompi/rootfs/motor.py");

const GUEST_MOTOR: &str = "/opt/bench/motor/motor.py";
const GUEST_WRAPPER: &str = "/opt/bin/motor";
pub const GUEST_MESA: &str = "/workspace/mesa";
const VENV_PYTHON: &str = "/opt/venv/bin/python3";
const SYSTEM_PYTHON: &str = "/usr/bin/python3";

const MARK: &str = "MOTOR ";
const DEADLINE: Duration = Duration::from_secs(6 * 60 * 60);
/// Depois do SIGTERM o motor ainda grava o relatório; passado isso, cai.
const GRACE: Duration = Duration::from_secs(20);

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum MesaEvent {
    Log { job: String, line: String },
    /// Uma linha `MOTOR {json}` como veio (`ev`: inicio, tipo, etapa,
    /// etapa_fim, fim).
    Motor { job: String, event: Value },
    Finished { job: String, result: String },
    Failed { job: String, error: String },
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MesaStatus {
    pub ready: bool,
    pub blocked: Option<String>,
    /// Revisão do motor no rootfs, se houver.
    pub motor_installed: Option<u32>,
    /// Revisão do motor que vem no APK.
    pub motor_bundled: u32,
    /// O trabalho que está rodando.
    pub running: Option<String>,
    pub free_mib: Option<u64>,
    pub jobs: Vec<MesaJob>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MesaJob {
    pub id: String,
    /// O arquivo em `entrada/`; `None` se a cópia não terminou.
    pub name: Option<String>,
    pub bytes: u64,
    pub guest_dir: String,
    pub guest_input: Option<String>,
    pub guest_output: String,
    /// Do `relatorio.json`: automatico, semiautomatico, manual, falhou ou
    /// cancelado. `None` se o motor ainda não rodou.
    pub result: Option<String>,
    /// O que o motor achou que é (ex. "APK Android").
    pub kind_name: Option<String>,
    /// O motor do jogo, se achou (ex. "Unity (IL2CPP)").
    pub engine: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MesaReport {
    pub text: Option<String>,
    pub data: Option<Value>,
    pub files: Vec<MesaEntry>,
    /// O que dá para instalar ou salvar direto: os APKs de `reempacotado/`,
    /// com o caminho no Linux local.
    pub products: Vec<MesaProduct>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MesaProduct {
    pub name: String,
    pub guest_path: String,
    pub bytes: u64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MesaEntry {
    pub name: String,
    pub dir: bool,
    pub bytes: u64,
}

pub struct Mesa {
    exec: RootfsExec,
    lock: Mutex<()>,
    running: AtomicBool,
    current: std::sync::Mutex<Option<String>>,
    pid: AtomicU32,
    cancel: Notify,
    events: broadcast::Sender<MesaEvent>,
}

impl Mesa {
    pub fn new(exec: RootfsExec) -> Self {
        let (events, _) = broadcast::channel(512);
        Self {
            exec,
            lock: Mutex::new(()),
            running: AtomicBool::new(false),
            current: std::sync::Mutex::new(None),
            pid: AtomicU32::new(0),
            cancel: Notify::new(),
            events,
        }
    }

    pub fn subscribe(&self) -> broadcast::Receiver<MesaEvent> {
        self.events.subscribe()
    }

    pub fn status(&self) -> MesaStatus {
        let installed = std::fs::read_to_string(self.exec.host_path(GUEST_MOTOR)).ok().and_then(|t| revision(&t));
        MesaStatus {
            ready: self.exec.ready(),
            blocked: self.exec.blocked(),
            motor_installed: installed,
            motor_bundled: bundled_revision(),
            running: self.running_job(),
            free_mib: free_mib(&self.exec.workspace),
            jobs: self.jobs(),
        }
    }

    fn running_job(&self) -> Option<String> {
        if !self.running.load(Ordering::SeqCst) {
            return None;
        }
        self.current.lock().ok()?.clone()
    }

    /// Os trabalhos, do mais novo para o mais velho.
    pub fn jobs(&self) -> Vec<MesaJob> {
        let root = self.root();
        let Ok(dir) = std::fs::read_dir(&root) else {
            return Vec::new();
        };
        let mut ids: Vec<String> =
            dir.flatten().filter(|e| e.path().is_dir()).filter_map(|e| e.file_name().to_str().map(str::to_string)).filter(|id| valid_id(id)).collect();
        ids.sort_unstable_by(|a, b| b.cmp(a));
        ids.iter().map(|id| self.job(id)).collect()
    }

    fn job(&self, id: &str) -> MesaJob {
        let dir = self.root().join(id);
        let input = input_file(&dir.join("entrada"));
        let report: Option<Value> = std::fs::read_to_string(dir.join("saida").join("relatorio.json")).ok().and_then(|t| serde_json::from_str(&t).ok());
        let text = |key: &str| report.as_ref().and_then(|r| r[key].as_str()).map(str::to_string);
        let guest_dir = format!("{GUEST_MESA}/{id}");
        MesaJob {
            id: id.to_string(),
            name: input.as_ref().map(|(n, _)| n.clone()),
            bytes: input.as_ref().map(|(_, b)| *b).unwrap_or(0),
            guest_input: input.as_ref().map(|(n, _)| format!("{guest_dir}/entrada/{n}")),
            guest_output: format!("{guest_dir}/saida"),
            guest_dir,
            result: text("resultado"),
            kind_name: text("nome"),
            engine: text("motor_nome"),
        }
    }

    /// `filesDir/workspace/mesa` no Android.
    pub fn root(&self) -> PathBuf {
        self.exec.host_path(GUEST_MESA)
    }

    /// Um trabalho novo e vazio. Devolve o id e a pasta `entrada/` dele.
    pub fn new_job(&self, name_hint: &str) -> Result<(String, PathBuf), String> {
        let id = new_id(name_hint);
        let entrada = self.root().join(&id).join("entrada");
        std::fs::create_dir_all(&entrada).map_err(|e| format!("não consegui criar a pasta do trabalho: {e}"))?;
        Ok((id, entrada))
    }

    /// Apaga um trabalho (o arquivo copiado e tudo o que o motor gerou).
    pub fn delete(&self, id: &str) -> Result<(), String> {
        let dir = self.job_dir(id)?;
        if self.running_job().as_deref() == Some(id) {
            return Err("esse trabalho está rodando: cancele antes de apagar".into());
        }
        std::fs::remove_dir_all(&dir).map_err(|e| format!("não consegui apagar: {e}"))
    }

    pub fn job_dir(&self, id: &str) -> Result<PathBuf, String> {
        if !valid_id(id) {
            return Err("trabalho inválido".into());
        }
        let dir = self.root().join(id);
        if !dir.is_dir() {
            return Err("esse trabalho não existe mais".into());
        }
        Ok(dir)
    }

    pub fn report(&self, id: &str) -> Result<MesaReport, String> {
        let saida = self.job_dir(id)?.join("saida");
        let text = std::fs::read_to_string(saida.join("RELATORIO.txt")).ok();
        let data = std::fs::read_to_string(saida.join("relatorio.json")).ok().and_then(|t| serde_json::from_str(&t).ok());
        let mut files: Vec<MesaEntry> = std::fs::read_dir(&saida)
            .map(|d| {
                d.flatten()
                    .filter_map(|e| {
                        let meta = std::fs::symlink_metadata(e.path()).ok()?;
                        let name = e.file_name().to_str()?.to_string();
                        let bytes = if meta.is_dir() { dir_bytes(&e.path()) } else { meta.len() };
                        Some(MesaEntry { name, dir: meta.is_dir(), bytes })
                    })
                    .collect()
            })
            .unwrap_or_default();
        files.sort_by(|a, b| b.dir.cmp(&a.dir).then_with(|| a.name.cmp(&b.name)));
        let mut products: Vec<MesaProduct> = std::fs::read_dir(saida.join("reempacotado"))
            .map(|d| {
                d.flatten()
                    .filter_map(|e| {
                        let meta = std::fs::symlink_metadata(e.path()).ok()?;
                        let name = e.file_name().to_str()?.to_string();
                        let apk = name.to_ascii_lowercase().ends_with(".apk");
                        (meta.is_file() && apk).then(|| MesaProduct { guest_path: format!("{GUEST_MESA}/{id}/saida/reempacotado/{name}"), name, bytes: meta.len() })
                    })
                    .collect()
            })
            .unwrap_or_default();
        products.sort_by(|a, b| a.name.cmp(&b.name));
        Ok(MesaReport { text, data, files, products })
    }

    /// O arquivo do Android para um caminho do convidado dentro do trabalho
    /// (o APK reempacotado, por exemplo). Recusa o que sair da pasta.
    pub fn output_file(&self, id: &str, guest: &str) -> Result<PathBuf, String> {
        let dir = self.job_dir(id)?;
        let prefix = format!("{GUEST_MESA}/{id}/");
        let rel = guest.strip_prefix(&prefix).ok_or("esse arquivo não é deste trabalho")?;
        let rel = Path::new(rel);
        if rel.components().any(|c| !matches!(c, Component::Normal(_))) {
            return Err("caminho inválido".into());
        }
        let path = dir.join(rel);
        let meta = std::fs::symlink_metadata(&path).map_err(|_| "o arquivo não existe".to_string())?;
        if !meta.is_file() {
            return Err("isso não é um arquivo".into());
        }
        Ok(path)
    }

    /// Compacta `saida/` num .zip em `dest`. Devolve o tamanho do .zip.
    pub fn zip_output(&self, id: &str, dest: &Path) -> Result<u64, String> {
        let saida = self.job_dir(id)?.join("saida");
        if !saida.is_dir() {
            return Err("o motor ainda não rodou neste trabalho".into());
        }
        zip_dir(&saida, dest).map_err(|e| format!("não consegui compactar o resultado: {e}"))
    }

    pub fn cancel(&self) -> bool {
        if self.running.load(Ordering::SeqCst) {
            self.cancel.notify_waiters();
            true
        } else {
            false
        }
    }

    /// Roda o motor no arquivo do trabalho. O que havia em `saida/` sai antes.
    /// Volta com o resultado do relatório (também `cancelado`).
    pub async fn run(&self, id: &str, completo: bool, reempacotar: bool) -> Result<String, String> {
        let result = self.run_inner(id, completo, reempacotar).await;
        let _ = self.events.send(match &result {
            Ok(r) => MesaEvent::Finished { job: id.to_string(), result: r.clone() },
            Err(error) => MesaEvent::Failed { job: id.to_string(), error: error.clone() },
        });
        result
    }

    async fn run_inner(&self, id: &str, completo: bool, reempacotar: bool) -> Result<String, String> {
        let _guard = self.lock.try_lock().map_err(|_| "o motor já está rodando outro arquivo; espere ou cancele".to_string())?;
        if !self.exec.ready() {
            return Err("o Linux local ainda não está pronto: espere a preparação terminar".into());
        }
        if let Some(why) = self.exec.blocked() {
            return Err(why);
        }
        let dir = self.job_dir(id)?;
        let job = self.job(id);
        let input = job.guest_input.clone().ok_or("o arquivo deste trabalho não terminou de copiar: abra de novo")?;
        let saida = dir.join("saida");
        if saida.exists() {
            std::fs::remove_dir_all(&saida).map_err(|e| format!("não consegui limpar o resultado anterior: {e}"))?;
        }
        self.install_motor().map_err(|e| format!("não consegui gravar o motor no Linux local: {e}"))?;

        let python = self.python();
        let mut argv = vec![python, "-I", GUEST_MOTOR, input.as_str(), "--saida", job.guest_output.as_str(), "--eventos"];
        if completo {
            argv.push("--completo");
        }
        if !reempacotar {
            argv.push("--sem-reempacotar");
        }
        let (mut cmd, budget) = self.exec.command_limited(&argv, &[("PYTHONUNBUFFERED", "1")], &job.guest_dir);
        cmd.stdin(Stdio::null());
        let mut child = cmd.spawn().map_err(|e| format!("não consegui abrir o Linux local: {e}"))?;
        let _running = Running::set(self, id);
        let send = |ev: MesaEvent| {
            let _ = self.events.send(ev);
        };
        if let Some(b) = &budget {
            send(MesaEvent::Log { job: id.to_string(), line: format!("[mesa] {}", b.describe()) });
        }
        let watch = ram_guard::watch(budget, child.id());
        tokio::pin!(watch);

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
        let mut grace: Option<tokio::time::Instant> = None;
        let cancelled = self.cancel.notified();
        tokio::pin!(cancelled);
        let mut run = Run::default();
        loop {
            let grace_at = grace.unwrap_or(deadline);
            tokio::select! {
                line = rx.recv() => match line {
                    Some(line) => {
                        for ev in run.feed(id, &line) {
                            send(ev);
                        }
                        if let Some(pid) = run.pid {
                            self.pid.store(pid, Ordering::SeqCst);
                        }
                    }
                    None => break,
                },
                _ = &mut cancelled, if grace.is_none() => {
                    run.cancelled = true;
                    if !self.stop_motor(&mut child) {
                        let _ = child.kill().await;
                        break;
                    }
                    grace = Some(tokio::time::Instant::now() + GRACE);
                }
                _ = tokio::time::sleep_until(grace_at), if grace.is_some() => {
                    let _ = child.kill().await;
                    break;
                }
                _ = tokio::time::sleep_until(deadline) => {
                    let _ = child.kill().await;
                    return Err("passou de 6 h sem terminar: o motor foi parado. Os logs ficam em saida/logs".into());
                }
                breach = &mut watch => {
                    let _ = child.kill().await;
                    return Err(format!("{}. Feche outros apps e rode de novo", breach.message()));
                }
            }
        }
        let status = child.wait().await.map_err(|e| e.to_string())?;
        run.finish(status.code())
    }

    /// Pede ao motor para parar (SIGTERM): ele mata a ferramenta da vez e
    /// grava o relatório. `false` se ainda não há motor para avisar.
    fn stop_motor(&self, child: &mut tokio::process::Child) -> bool {
        let pid = self.pid.load(Ordering::SeqCst);
        if pid == 0 || !matches!(child.try_wait(), Ok(None)) {
            return false;
        }
        signal_term(pid)
    }

    /// Grava o `motor.py` do APK no rootfs se lá não há motor ou o de lá é de
    /// uma revisão igual ou mais velha e diferente. E o comando `motor` para o
    /// terminal, se faltar.
    pub fn install_motor(&self) -> std::io::Result<()> {
        let path = self.exec.host_path(GUEST_MOTOR);
        let installed = std::fs::read_to_string(&path).ok();
        if needs_install(installed.as_deref()) {
            if let Some(parent) = path.parent() {
                std::fs::create_dir_all(parent)?;
            }
            write_exec(&path, MOTOR_PY)?;
        }
        let wrapper = self.exec.host_path(GUEST_WRAPPER);
        if std::fs::symlink_metadata(&wrapper).is_err() {
            if let Some(parent) = wrapper.parent() {
                std::fs::create_dir_all(parent)?;
            }
            write_exec(&wrapper, &format!("#!/bin/sh\nexec {} -I {GUEST_MOTOR} \"$@\"\n", self.python()))?;
        }
        Ok(())
    }

    /// O Python do venv da bancada se existir, senão o do Debian. O venv é um
    /// link com caminho do convidado, por isso `symlink_metadata`.
    fn python(&self) -> &'static str {
        if std::fs::symlink_metadata(self.exec.host_path(VENV_PYTHON)).is_ok() {
            VENV_PYTHON
        } else {
            SYSTEM_PYTHON
        }
    }
}

/// Liga a flag e o trabalho atual enquanto o processo existe.
struct Running<'a>(&'a Mesa);

impl<'a> Running<'a> {
    fn set(mesa: &'a Mesa, id: &str) -> Self {
        if let Ok(mut c) = mesa.current.lock() {
            *c = Some(id.to_string());
        }
        mesa.pid.store(0, Ordering::SeqCst);
        mesa.running.store(true, Ordering::SeqCst);
        Self(mesa)
    }
}

impl Drop for Running<'_> {
    fn drop(&mut self) {
        self.0.running.store(false, Ordering::SeqCst);
        self.0.pid.store(0, Ordering::SeqCst);
        if let Ok(mut c) = self.0.current.lock() {
            *c = None;
        }
    }
}

#[cfg(unix)]
fn signal_term(pid: u32) -> bool {
    let Ok(pid) = libc::pid_t::try_from(pid) else {
        return false;
    };
    // SAFETY: só manda um sinal; o PRoot não esconde os PIDs, então o do
    // convidado é o processo do motor, filho do nosso PRoot ainda vivo.
    unsafe { libc::kill(pid, libc::SIGTERM) == 0 }
}

#[cfg(not(unix))]
fn signal_term(_pid: u32) -> bool {
    false
}

/// Lê a saída do motor linha a linha.
#[derive(Debug, Default)]
struct Run {
    result: Option<String>,
    pid: Option<u32>,
    cancelled: bool,
    recent: Vec<String>,
}

impl Run {
    fn feed(&mut self, job: &str, line: &str) -> Vec<MesaEvent> {
        let t = line.trim_end();
        if t.trim().is_empty() {
            return Vec::new();
        }
        if let Some(rest) = t.strip_prefix(MARK) {
            if let Ok(event) = serde_json::from_str::<Value>(rest) {
                match event["ev"].as_str() {
                    Some("inicio") => self.pid = event["pid"].as_u64().and_then(|p| u32::try_from(p).ok()),
                    Some("fim") => self.result = event["resultado"].as_str().map(str::to_string),
                    _ => {}
                }
                return vec![MesaEvent::Motor { job: job.to_string(), event }];
            }
        }
        self.recent.push(t.to_string());
        if self.recent.len() > 8 {
            self.recent.remove(0);
        }
        vec![MesaEvent::Log { job: job.to_string(), line: t.to_string() }]
    }

    fn finish(self, code: Option<i32>) -> Result<String, String> {
        if let Some(r) = self.result {
            return Ok(r);
        }
        if self.cancelled {
            return Ok("cancelado".into());
        }
        let tail = self.recent.iter().rev().take(2).rev().cloned().collect::<Vec<_>>().join(" | ");
        Err(format!("o motor parou antes do fim (saída {}): {tail}", code.unwrap_or(-1)))
    }
}

pub fn revision(text: &str) -> Option<u32> {
    text.lines().find_map(|l| l.strip_prefix("MOTOR_REVISAO = ")).and_then(|v| v.trim().parse().ok())
}

pub fn bundled_revision() -> u32 {
    revision(MOTOR_PY).unwrap_or(0)
}

/// Um motor mais novo vindo dos complementos fica; os demais dão lugar ao
/// do APK.
fn needs_install(installed: Option<&str>) -> bool {
    match installed {
        None => true,
        Some(text) => text != MOTOR_PY && revision(text).unwrap_or(0) <= bundled_revision(),
    }
}

/// `20261216-143012-a1b2-jogo`: ordena pela data e mostra o nome.
fn new_id(name_hint: &str) -> String {
    let now = chrono::Local::now();
    let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.subsec_nanos()).unwrap_or(0);
    let mut slug: String = name_hint
        .chars()
        .map(|c| c.to_ascii_lowercase())
        .map(|c| if c.is_ascii_alphanumeric() { c } else { '-' })
        .collect();
    while slug.contains("--") {
        slug = slug.replace("--", "-");
    }
    let slug: String = slug.trim_matches('-').chars().take(32).collect();
    let slug = slug.trim_end_matches('-');
    let base = format!("{}-{:04x}", now.format("%Y%m%d-%H%M%S"), (nanos ^ std::process::id()) & 0xffff);
    if slug.is_empty() {
        base
    } else {
        format!("{base}-{slug}")
    }
}

fn valid_id(id: &str) -> bool {
    !id.is_empty() && id.len() <= 64 && !id.starts_with('-') && id.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

/// O arquivo copiado para `entrada/`: o primeiro que não é uma cópia pela
/// metade.
fn input_file(entrada: &Path) -> Option<(String, u64)> {
    let mut files: Vec<(String, u64)> = std::fs::read_dir(entrada)
        .ok()?
        .flatten()
        .filter_map(|e| {
            let meta = std::fs::symlink_metadata(e.path()).ok()?;
            let name = e.file_name().to_str()?.to_string();
            (meta.is_file() && !name.ends_with(".import")).then_some((name, meta.len()))
        })
        .collect();
    files.sort();
    files.into_iter().next()
}

fn dir_bytes(dir: &Path) -> u64 {
    walkdir::WalkDir::new(dir)
        .follow_links(false)
        .into_iter()
        .flatten()
        .filter(|e| e.file_type().is_file())
        .filter_map(|e| e.metadata().ok())
        .map(|m| m.len())
        .sum()
}

/// Já comprimidos: entram no .zip como estão, sem gastar CPU à toa.
const STORED: &[&str] = &["apk", "aab", "zip", "jar", "xapk", "apks", "obb", "ipa", "7z", "gz", "xz", "zst", "bz2", "rar", "png", "jpg", "jpeg", "webp", "gif", "mp3", "ogg", "mp4", "webm", "unity3d", "bundle"];

fn zip_dir(src: &Path, dest: &Path) -> std::io::Result<u64> {
    use std::io::Write;
    use zip::write::SimpleFileOptions;
    use zip::CompressionMethod;

    let file = std::fs::File::create(dest)?;
    let mut zip = zip::ZipWriter::new(std::io::BufWriter::new(file));
    for entry in walkdir::WalkDir::new(src).follow_links(false).sort_by_file_name() {
        let entry = entry.map_err(std::io::Error::other)?;
        let rel = entry.path().strip_prefix(src).map_err(std::io::Error::other)?;
        if rel.as_os_str().is_empty() {
            continue;
        }
        let name = rel.components().filter_map(|c| c.as_os_str().to_str()).collect::<Vec<_>>().join("/");
        let ft = entry.file_type();
        if ft.is_dir() {
            zip.add_directory(format!("{name}/"), SimpleFileOptions::default()).map_err(std::io::Error::other)?;
        } else if ft.is_file() {
            let len = entry.metadata().map(|m| m.len()).unwrap_or(0);
            let ext = rel.extension().and_then(|e| e.to_str()).map(str::to_ascii_lowercase).unwrap_or_default();
            let method = if STORED.contains(&ext.as_str()) { CompressionMethod::Stored } else { CompressionMethod::Deflated };
            let options = SimpleFileOptions::default().compression_method(method).large_file(len >= 0xffff_0000);
            zip.start_file(name, options).map_err(std::io::Error::other)?;
            let mut input = std::fs::File::open(entry.path())?;
            std::io::copy(&mut input, &mut zip)?;
        }
        // Links simbólicos ficam de fora: podem apontar para fora da pasta.
    }
    let mut out = zip.finish().map_err(std::io::Error::other)?;
    out.flush()?;
    drop(out);
    Ok(std::fs::metadata(dest)?.len())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_bundled_motor_has_a_revision() {
        assert!(bundled_revision() >= 2);
        assert_eq!(revision("x\nMOTOR_REVISAO = 7\n"), Some(7));
        assert_eq!(revision("nada"), None);
    }

    #[test]
    fn a_newer_motor_from_the_addons_stays() {
        assert!(needs_install(None));
        assert!(!needs_install(Some(MOTOR_PY)));
        let older = MOTOR_PY.replacen(&format!("MOTOR_REVISAO = {}", bundled_revision()), "MOTOR_REVISAO = 1", 1);
        assert!(needs_install(Some(&older)));
        let newer = MOTOR_PY.replacen(&format!("MOTOR_REVISAO = {}", bundled_revision()), &format!("MOTOR_REVISAO = {}", bundled_revision() + 1), 1);
        assert!(!needs_install(Some(&newer)));
        assert!(needs_install(Some("lixo")));
    }

    #[test]
    fn ids_are_safe_names() {
        let id = new_id("Meu Jogo (v1.2).apk");
        assert!(valid_id(&id), "{id}");
        assert!(id.ends_with("-meu-jogo-v1-2-apk"), "{id}");
        assert!(valid_id(&new_id("")));
        assert!(valid_id(&new_id("ação")));
        for bad in ["", "../x", "a/b", "A", "-x", "x y"] {
            assert!(!valid_id(bad), "{bad}");
        }
    }

    #[test]
    fn motor_lines_become_events() {
        let mut run = Run::default();
        let ev = run.feed("j", r#"MOTOR {"ev": "inicio", "revisao": 2, "pid": 4242}"#);
        assert!(matches!(&ev[..], [MesaEvent::Motor { event, .. }] if event["ev"] == "inicio"));
        assert_eq!(run.pid, Some(4242));
        let ev = run.feed("j", "Motor da bancada (revisão 2): /x.apk");
        assert!(matches!(&ev[..], [MesaEvent::Log { line, .. }] if line.starts_with("Motor da bancada")));
        assert!(run.feed("j", "   ").is_empty());
        run.feed("j", r#"MOTOR {"ev": "fim", "resultado": "semiautomatico"}"#);
        assert_eq!(run.finish(Some(0)), Ok("semiautomatico".to_string()));
    }

    #[test]
    fn a_motor_that_dies_says_why() {
        let mut run = Run::default();
        run.feed("j", "Traceback (most recent call last):");
        run.feed("j", "SyntaxError: x");
        let err = run.finish(Some(1)).unwrap_err();
        assert!(err.contains("saída 1") && err.contains("SyntaxError"), "{err}");
        let cancelled = Run { cancelled: true, ..Run::default() };
        assert_eq!(cancelled.finish(Some(143)), Ok("cancelado".to_string()));
    }

    #[test]
    fn jobs_reports_and_files_stay_inside_the_job() {
        let (dir, mesa) = scratch("jobs");
        let (id, entrada) = mesa.new_job("jogo.apk").unwrap();
        std::fs::write(entrada.join("jogo.apk"), b"PK").unwrap();
        std::fs::write(entrada.join("outro.apk.import"), b"meio").unwrap();
        let saida = mesa.root().join(&id).join("saida");
        std::fs::create_dir_all(saida.join("reempacotado")).unwrap();
        std::fs::write(saida.join("reempacotado/jogo-assinado.apk"), b"PK").unwrap();
        std::fs::write(saida.join("RELATORIO.txt"), "Resultado: automático\n").unwrap();
        std::fs::write(saida.join("relatorio.json"), r#"{"resultado": "automatico", "nome": "APK Android", "motor_nome": "Unity (IL2CPP)"}"#).unwrap();

        let jobs = mesa.jobs();
        assert_eq!(jobs.len(), 1);
        let job = &jobs[0];
        assert_eq!(job.name.as_deref(), Some("jogo.apk"));
        assert_eq!(job.bytes, 2);
        assert_eq!(job.result.as_deref(), Some("automatico"));
        assert_eq!(job.engine.as_deref(), Some("Unity (IL2CPP)"));
        assert_eq!(job.guest_input.as_deref(), Some(format!("/workspace/mesa/{id}/entrada/jogo.apk").as_str()));

        let report = mesa.report(&id).unwrap();
        assert!(report.text.unwrap().contains("automático"));
        assert_eq!(report.files[0].name, "reempacotado");
        assert!(report.files[0].dir && report.files[0].bytes == 2);
        assert_eq!(report.products.len(), 1);
        assert!(mesa.output_file(&id, &report.products[0].guest_path).is_ok());

        let good = format!("/workspace/mesa/{id}/saida/reempacotado/jogo-assinado.apk");
        assert!(mesa.output_file(&id, &good).is_ok());
        for bad in [
            format!("/workspace/mesa/{id}/saida/../../../x"),
            format!("/workspace/mesa/{id}/saida/reempacotado"),
            "/etc/passwd".to_string(),
            format!("/workspace/mesa/outro/saida/a"),
        ] {
            assert!(mesa.output_file(&id, &bad).is_err(), "{bad}");
        }
        assert!(mesa.job_dir("../x").is_err());

        let zip_path = dir.join("saida.zip");
        mesa.zip_output(&id, &zip_path).unwrap();
        let mut zip = zip::ZipArchive::new(std::fs::File::open(&zip_path).unwrap()).unwrap();
        let names: Vec<String> = (0..zip.len()).map(|i| zip.by_index(i).unwrap().name().unwrap().to_string()).collect();
        assert!(names.contains(&"reempacotado/jogo-assinado.apk".to_string()), "{names:?}");
        assert!(names.contains(&"RELATORIO.txt".to_string()));

        mesa.delete(&id).unwrap();
        assert!(mesa.jobs().is_empty());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_motor_is_written_only_when_needed() {
        let (dir, mesa) = scratch("install");
        mesa.install_motor().unwrap();
        let motor = dir.join("rootfs/opt/bench/motor/motor.py");
        assert_eq!(std::fs::read_to_string(&motor).unwrap(), MOTOR_PY);
        let wrapper = std::fs::read_to_string(dir.join("rootfs/opt/bin/motor")).unwrap();
        assert!(wrapper.contains("/usr/bin/python3 -I /opt/bench/motor/motor.py"), "{wrapper}");

        let newer = MOTOR_PY.replacen(&format!("MOTOR_REVISAO = {}", bundled_revision()), "MOTOR_REVISAO = 999", 1);
        std::fs::write(&motor, &newer).unwrap();
        std::fs::write(dir.join("rootfs/opt/bin/motor"), "meu").unwrap();
        mesa.install_motor().unwrap();
        assert_eq!(std::fs::read_to_string(&motor).unwrap(), newer);
        assert_eq!(std::fs::read_to_string(dir.join("rootfs/opt/bin/motor")).unwrap(), "meu");
        assert_eq!(mesa.status().motor_installed, Some(999));
        let _ = std::fs::remove_dir_all(&dir);
    }

    fn scratch(name: &str) -> (PathBuf, Mesa) {
        let dir = std::env::temp_dir().join(format!("mesa-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("rootfs")).unwrap();
        let exec = RootfsExec {
            proot: dir.join("libproot.so"),
            loader: None,
            rootfs: dir.join("rootfs"),
            workspace: dir.join("workspace"),
            proot_tmp: dir.join("tmp"),
            same_path_binds: Vec::new(),
        };
        (dir, Mesa::new(exec))
    }
}
