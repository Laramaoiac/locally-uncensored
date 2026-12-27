//! A Mesa: o motor da bancada (`motor.py`) rodando no Linux local, sem nuvem
//! e sem IA.
//!
//! Cada arquivo aberto na Mesa vira um trabalho em `/workspace/mesa/<id>`:
//! o arquivo em `entrada/` e o resultado do motor em `saida/` (relatório,
//! logs de cada etapa, o que saiu de cada ferramenta). `/workspace` fica fora
//! do rootfs, então reextrair o Debian numa atualização não apaga nada.
//!
//! O motor (`motor.py` e as peças dele) vai dentro do APK. Se o rootfs não tem
//! o motor, ou tem um mais velho que o do APK, este grava o do APK por cima;
//! um mais novo, vindo dos complementos, fica.
//!
//! O motor imprime cada passo numa linha `MOTOR {json}`; elas viram eventos
//! `trecompi://mesa` para a página. Para cancelar, o motor recebe SIGTERM: ele
//! mata a ferramenta da vez e ainda grava o relatório com o que já terminou.
//!
//! O motor anota em `saida/.andamento` o que cada comando já fez. Se ele cai
//! no meio, `motor continuar` segue dali. Quando quem derruba é o teto de
//! memória, a Mesa continua sozinha, e o motor roda com menos esforço o
//! comando que não coube.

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
use crate::thermal;

const MOTOR_PY: &str = include_str!("../trecompi/rootfs/motor.py");

macro_rules! motor_files {
    ($($name:literal),+ $(,)?) => {
        &[$(($name, include_bytes!(concat!("../trecompi/rootfs/", $name)) as &[u8])),+]
    };
}

/// Tudo o que o motor precisa ao lado dele: as peças em Python, a rede do
/// cérebro e os modelos de APK. O `motor.py` é o último a ser gravado porque é
/// dele que sai a revisão: uma cópia que parou no meio é refeita.
const MOTOR_FILES: &[(&str, &[u8])] = motor_files![
    "nucleo.py",
    "esforco.py",
    "diario.py",
    "identidade.py",
    "receitas.py",
    "pacotes.py",
    "antigos.py",
    "abridores.py",
    "limpa.py",
    "clone.py",
    "porte.py",
    "idioma.py",
    "textos.py",
    "textos_jogos.py",
    "textos_pacotes.py",
    "textos_godot.py",
    "textos_unity.py",
    "traducao.py",
    "traducao.lua",
    "fontes.py",
    "documentos.py",
    "destinos.py",
    "modulos.py",
    "provas.py",
    "plano.py",
    "formatos.py",
    "apk.py",
    "jogos.py",
    "windows.py",
    "cerebro.py",
    "cerebro.pesos",
    "compat.h",
    "console.html",
    "modelo-web.apk",
    "injetor.dex",
    "motor.py",
];

const GUEST_MOTOR_DIR: &str = "/opt/bench/motor";
const GUEST_MOTOR: &str = "/opt/bench/motor/motor.py";
const GUEST_WRAPPER: &str = "/opt/bin/motor";
pub const GUEST_MESA: &str = "/workspace/mesa";
const VENV_PYTHON: &str = "/opt/venv/bin/python3";
const SYSTEM_PYTHON: &str = "/usr/bin/python3";

const MARK: &str = "MOTOR ";
const NOT_COPIED: &str = "o arquivo deste trabalho não terminou de copiar: abra de novo";
/// O motor já limita cada comando pelo esforço; isto só segura um motor preso.
const DEADLINE: Duration = Duration::from_secs(24 * 60 * 60);
/// Reconhecer um arquivo lê só o começo dele e a lista do pacote.
const LOOK_DEADLINE: Duration = Duration::from_secs(3 * 60);
/// Depois do SIGTERM o motor ainda grava o relatório; passado isso, cai.
const GRACE: Duration = Duration::from_secs(20);
/// Quantas vezes o teto de memória pode derrubar o mesmo trabalho antes de a
/// Mesa desistir de continuar sozinha. O motor pula o comando que caiu 3 vezes.
const MEMORY_STOPS: u32 = 6;
/// Tempo para o Android recuperar a memória do que caiu.
const MEMORY_PAUSE: Duration = Duration::from_secs(5);
/// O que o motor deixa em `saida/` só para ele.
const PRIVATE: &[&str] = &[".andamento", ".trabalho"];

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum MesaEvent {
    Log { job: String, line: String },
    /// Uma linha `MOTOR {json}` como veio (`ev`: inicio, tipo, etapa,
    /// etapa_fim, cerebro, fim).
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
    /// Parou no meio e dá para continuar.
    pub resumable: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MesaReport {
    pub text: Option<String>,
    pub data: Option<Value>,
    pub files: Vec<MesaEntry>,
    /// Os arquivos prontos, já conferidos pelo motor, com o caminho no Linux
    /// local.
    pub products: Vec<MesaProduct>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MesaProduct {
    pub name: String,
    pub guest_path: String,
    pub bytes: u64,
    /// O que é, em português ("APK para instalar").
    pub label: Option<String>,
    /// O que o motor conferiu nele ("assinatura v2", "CRC de 12 arquivos").
    pub checks: Vec<String>,
}

/// O que pedir ao motor.
#[derive(Debug, Clone, PartialEq)]
pub enum MesaWork {
    /// Passar o arquivo pelo motor. Com `para`, só o que leva a esse destino
    /// (`motor destinos` diz quais servem). O esforço (`N0` a `N3`) sai do
    /// celular se ninguém escolher.
    Run { completo: bool, reempacotar: bool, para: Option<String>, esforco: Option<String> },
    /// Seguir o trabalho que parou no meio, com o que já terminou.
    Continue { esforco: Option<String> },
    /// Remontar e assinar o APK com o que a pessoa mudou em `saida/apktool`.
    Rebuild,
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
    installing: std::sync::Mutex<()>,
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
            installing: std::sync::Mutex::new(()),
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
            resumable: resumable(&dir.join("saida")),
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

    /// Um trabalho cuja entrada é um endereço da internet, num atalho `.url`:
    /// o motor copia o que há nele e segue com o que veio.
    pub fn new_address_job(&self, text: &str) -> Result<MesaJob, String> {
        let address = full_address(text).ok_or("isso não parece um endereço: use exemplo.com.br, https://… ou npm:nome")?;
        let name = address_name(&address);
        let (id, entrada) = self.new_job(&name)?;
        std::fs::write(entrada.join(format!("{name}.url")), format!("[InternetShortcut]\nURL={address}\n"))
            .map_err(|e| format!("não consegui guardar o endereço: {e}"))?;
        Ok(self.job(&id))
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
                        let name = e.file_name().to_str().filter(|n| !PRIVATE.contains(n))?.to_string();
                        let bytes = if meta.is_dir() { dir_bytes(&e.path()) } else { meta.len() };
                        Some(MesaEntry { name, dir: meta.is_dir(), bytes })
                    })
                    .collect()
            })
            .unwrap_or_default();
        files.sort_by(|a, b| b.dir.cmp(&a.dir).then_with(|| a.name.cmp(&b.name)));
        let products = match data.as_ref().and_then(|d: &Value| d["pronto"].as_array()) {
            Some(ready) => ready.iter().filter_map(|p| self.product(id, p)).collect(),
            None => self.repacked_apks(id, &saida),
        };
        Ok(MesaReport { text, data, files, products })
    }

    /// Um item de `pronto` do relatório, se o arquivo ainda está lá.
    fn product(&self, id: &str, item: &Value) -> Option<MesaProduct> {
        let guest_path = format!("{GUEST_MESA}/{id}/saida/{}", item["caminho"].as_str()?);
        let path = self.output_file(id, &guest_path).ok()?;
        let checks = item["conferido"].as_array().map(|c| c.iter().filter_map(|t| t.as_str().map(str::to_string)).collect()).unwrap_or_default();
        Some(MesaProduct {
            name: path.file_name()?.to_str()?.to_string(),
            guest_path,
            bytes: std::fs::metadata(&path).ok()?.len(),
            label: item["nome"].as_str().map(str::to_string),
            checks,
        })
    }

    /// Os relatórios do motor até a revisão 2 não têm `pronto`.
    fn repacked_apks(&self, id: &str, saida: &Path) -> Vec<MesaProduct> {
        let mut apks: Vec<MesaProduct> = std::fs::read_dir(saida.join("reempacotado"))
            .into_iter()
            .flatten()
            .flatten()
            .filter_map(|e| {
                let meta = std::fs::symlink_metadata(e.path()).ok()?;
                let name = e.file_name().to_str()?.to_string();
                let apk = meta.is_file() && name.to_ascii_lowercase().ends_with(".apk");
                apk.then(|| MesaProduct { guest_path: format!("{GUEST_MESA}/{id}/saida/reempacotado/{name}"), name, bytes: meta.len(), label: None, checks: Vec::new() })
            })
            .collect();
        apks.sort_by(|a, b| a.name.cmp(&b.name));
        apks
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

    /// O que o arquivo do trabalho é e em que dá para converter, como o
    /// `motor destinos --json` diz. Não muda nada no trabalho.
    pub async fn options(&self, id: &str) -> Result<Value, String> {
        self.usable()?;
        self.job_dir(id)?;
        let job = self.job(id);
        let input = job.guest_input.clone().ok_or(NOT_COPIED)?;
        self.install_motor().map_err(|e| format!("não consegui gravar o motor no Linux local: {e}"))?;
        let argv = [self.python(), "-I", GUEST_MOTOR, "destinos", input.as_str(), "--json"];
        let (mut cmd, _) = self.exec.command_limited(&argv, &[], &job.guest_dir);
        let out = tokio::time::timeout(LOOK_DEADLINE, cmd.output())
            .await
            .map_err(|_| "o motor demorou demais para reconhecer o arquivo".to_string())?
            .map_err(|e| format!("não consegui abrir o Linux local: {e}"))?;
        parse_options(&String::from_utf8_lossy(&out.stdout)).ok_or_else(|| {
            let why = String::from_utf8_lossy(&out.stderr);
            format!("o motor não reconheceu o arquivo: {}", strip_ansi(why.trim().lines().last().unwrap_or("sem resposta")))
        })
    }

    fn usable(&self) -> Result<(), String> {
        if !self.exec.ready() {
            return Err("o Linux local ainda não está pronto: espere a preparação terminar".into());
        }
        self.exec.blocked().map_or(Ok(()), Err)
    }

    /// Faz o trabalho pedido. Rodar de novo apaga o que havia em `saida/`;
    /// continuar e remontar aproveitam. Volta com o resultado do relatório
    /// (também `cancelado`).
    pub async fn run(&self, id: &str, work: MesaWork) -> Result<String, String> {
        let result = self.run_inner(id, work).await;
        let _ = self.events.send(match &result {
            Ok(r) => MesaEvent::Finished { job: id.to_string(), result: r.clone() },
            Err(error) => MesaEvent::Failed { job: id.to_string(), error: error.clone() },
        });
        result
    }

    async fn run_inner(&self, id: &str, work: MesaWork) -> Result<String, String> {
        let _guard = self.lock.try_lock().map_err(|_| "o motor já está rodando outro arquivo; espere ou cancele".to_string())?;
        self.usable()?;
        let saida = self.job_dir(id)?.join("saida");
        motor_args(&self.job(id), &work)?;
        match &work {
            MesaWork::Rebuild => {
                let report = std::fs::read_to_string(saida.join("relatorio.json")).ok().and_then(|t| serde_json::from_str::<Value>(&t).ok());
                if !report.is_some_and(|r| r["refazer"].is_object()) {
                    return Err("este trabalho não abriu um APK para editar: rode o motor nele primeiro".into());
                }
            }
            MesaWork::Continue { .. } if !resumable(&saida) => return Err("não há trabalho parado no meio aqui: rode o motor".into()),
            MesaWork::Run { .. } if saida.exists() => {
                std::fs::remove_dir_all(&saida).map_err(|e| format!("não consegui limpar o resultado anterior: {e}"))?;
            }
            _ => {}
        }
        self.install_motor().map_err(|e| format!("não consegui gravar o motor no Linux local: {e}"))?;

        let _running = Running::set(self, id);
        let _heat = thermal::publish(self.exec.host_path(thermal::GUEST_FILE));
        let mut work = work;
        for stops in 1.. {
            let why = match self.run_motor(id, &work).await? {
                Ended::Result(result) => return Ok(result),
                Ended::Memory(why) => why,
            };
            if !resumable(&saida) {
                return Err(format!("{why}. Feche outros apps e rode de novo"));
            }
            if stops == MEMORY_STOPS {
                return Err(format!("{why}. Feche outros apps e toque em Continuar"));
            }
            let _ = self.events.send(MesaEvent::Log { job: id.to_string(), line: format!("[mesa] {why}. Continuo de onde parou, com menos esforço") });
            work = MesaWork::Continue { esforco: None };
            tokio::select! {
                _ = self.cancel.notified() => return Ok("cancelado".into()),
                _ = tokio::time::sleep(MEMORY_PAUSE) => {}
            }
        }
        unreachable!("o laço só sai com um resultado")
    }

    /// O motor uma vez, até ele acabar ou algo o derrubar.
    async fn run_motor(&self, id: &str, work: &MesaWork) -> Result<Ended, String> {
        let job = self.job(id);
        let args = motor_args(&job, work)?;
        let mut argv = vec![self.python(), "-I", GUEST_MOTOR];
        argv.extend(args.iter().map(String::as_str));
        let (mut cmd, budget) = self.exec.command_limited(&argv, &[("PYTHONUNBUFFERED", "1")], &job.guest_dir);
        cmd.stdin(Stdio::null());
        self.pid.store(0, Ordering::SeqCst);
        let mut child = cmd.spawn().map_err(|e| format!("não consegui abrir o Linux local: {e}"))?;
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
                    return Err("passou de um dia sem terminar: o motor foi parado. Toque em Continuar para seguir dali".into());
                }
                breach = &mut watch => {
                    let _ = child.kill().await;
                    return Ok(Ended::Memory(breach.message()));
                }
            }
        }
        let status = child.wait().await.map_err(|e| e.to_string())?;
        run.finish(status.code()).map(Ended::Result)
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

    /// Grava o motor do APK no rootfs se lá não há motor ou o de lá é de uma
    /// revisão igual ou mais velha e diferente. E o comando `motor` para o
    /// terminal, se faltar.
    pub fn install_motor(&self) -> std::io::Result<()> {
        let _one = self.installing.lock().unwrap_or_else(|e| e.into_inner());
        let dir = self.exec.host_path(GUEST_MOTOR_DIR);
        if needs_install(&dir) {
            std::fs::create_dir_all(&dir)?;
            for (name, content) in MOTOR_FILES {
                write_exec(&dir.join(name), content)?;
            }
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

/// Como uma volta do motor acabou.
enum Ended {
    Result(String),
    /// O teto de memória derrubou tudo; o porquê.
    Memory(String),
}

/// O motor caiu no meio e deixou anotado o que já tinha feito.
fn resumable(saida: &Path) -> bool {
    saida.join(".andamento").join("trabalho.json").is_file()
}

/// Liga a flag e o trabalho atual enquanto o motor trabalha.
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
fn needs_install(dir: &Path) -> bool {
    let installed = std::fs::read_to_string(dir.join("motor.py")).ok().and_then(|t| revision(&t)).unwrap_or(0);
    installed <= bundled_revision() && MOTOR_FILES.iter().any(|(name, content)| std::fs::read(dir.join(name)).map_or(true, |there| there != *content))
}

/// O que vai na linha de comando do motor depois do `motor.py`.
fn motor_args(job: &MesaJob, work: &MesaWork) -> Result<Vec<String>, String> {
    let text = |t: &str| t.to_string();
    let effort = |esforco: &Option<String>| match esforco.as_deref() {
        None => Ok(None),
        Some(e @ ("N0" | "N1" | "N2" | "N3")) => Ok(Some(format!("--esforco={e}"))),
        Some(_) => Err("esforço inválido".to_string()),
    };
    let (completo, reempacotar, para, esforco) = match work {
        MesaWork::Run { completo, reempacotar, para, esforco } => (completo, reempacotar, para, effort(esforco)?),
        MesaWork::Continue { esforco } => {
            let mut args = vec![text("continuar"), job.guest_output.clone(), text("--eventos")];
            args.extend(effort(esforco)?);
            return Ok(args);
        }
        MesaWork::Rebuild => return Ok(vec![text("recompilar"), job.guest_output.clone(), text("--eventos")]),
    };
    let input = job.guest_input.clone().ok_or(NOT_COPIED)?;
    let mut args = vec![input, text("--saida"), job.guest_output.clone(), text("--eventos")];
    if *completo {
        args.push(text("--completo"));
    }
    if !*reempacotar {
        args.push(text("--sem-reempacotar"));
    }
    if let Some(para) = para {
        if !valid_target(para) {
            return Err("destino inválido".into());
        }
        args.push(format!("--para={para}"));
    }
    args.extend(esforco);
    Ok(args)
}

/// `apk`, `windows`... ou `modulo:nome:rota:alvo`.
fn valid_target(para: &str) -> bool {
    (1..=160).contains(&para.len()) && para.starts_with(|c: char| c.is_ascii_lowercase()) && para.chars().all(|c| c.is_ascii_alphanumeric() || ":_-.".contains(c))
}

/// O JSON do `motor destinos`, no meio do que mais tiver saído.
fn parse_options(stdout: &str) -> Option<Value> {
    stdout.lines().rev().filter(|l| l.starts_with('{')).find_map(|l| serde_json::from_str::<Value>(l).ok()).filter(|v| v["destinos"].is_array())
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

/// O endereço do jeito que o motor reconhece (`endereco()` em identidade.py):
/// `exemplo.com` ganha `https://`, e `npm:react` fica como está.
fn full_address(text: &str) -> Option<String> {
    const LIBRARIES: &[&str] = &["npm", "pip", "pypi", "crate", "cargo", "gem", "nuget", "composer", "pub", "maven"];
    let t = text.trim();
    if t.len() > 2000 || t.chars().any(|c| c.is_whitespace() || c.is_control() || "<>\"".contains(c)) {
        return None;
    }
    if let Some((scheme, rest)) = t.split_once("://") {
        return (["http", "https"].contains(&scheme.to_ascii_lowercase().as_str()) && !rest.is_empty()).then(|| t.to_string());
    }
    if let Some((shop, name)) = t.split_once(':') {
        if LIBRARIES.contains(&shop.to_ascii_lowercase().as_str()) {
            return (!name.is_empty()).then(|| t.to_string());
        }
    }
    let host = t.split(['/', '?', '#']).next().unwrap_or("");
    (host.contains('.') && !host.starts_with('.') && !host.ends_with('.')).then(|| format!("https://{t}"))
}

fn address_name(address: &str) -> String {
    let rest = address.split_once("://").map_or(address, |(_, r)| r);
    let rest = rest.strip_prefix("www.").unwrap_or(rest);
    let name: String = rest.chars().map(|c| if c.is_alphanumeric() || "._-".contains(c) { c } else { '-' }).take(60).collect();
    match name.trim_matches(['-', '.']) {
        "" => "endereco".into(),
        n => n.into(),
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
    let ours = |e: &walkdir::DirEntry| e.depth() == 1 && e.file_name().to_str().is_some_and(|n| PRIVATE.contains(&n));
    for entry in walkdir::WalkDir::new(src).follow_links(false).sort_by_file_name().into_iter().filter_entry(|e| !ours(e)) {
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

    fn motor_with_revision(n: u32) -> String {
        MOTOR_PY.replacen(&format!("MOTOR_REVISAO = {}", bundled_revision()), &format!("MOTOR_REVISAO = {n}"), 1)
    }

    /// O complemento `motor` instala os mesmos arquivos, um por um.
    #[test]
    fn the_apk_and_the_addon_carry_the_same_motor() {
        let addons = include_str!("../trecompi/rootfs/addons.sh");
        let step = addons.split("\naddon_motor() {").nth(1).and_then(|s| s.split("\n}").next()).expect("addon_motor");
        let mut there: Vec<&str> = step
            .match_indices("$HERE/")
            .map(|(i, m)| &step[i + m.len()..])
            .map(|s| s.split(|c: char| !(c.is_ascii_alphanumeric() || "._-".contains(c))).next().unwrap_or(""))
            .filter(|n| !n.is_empty())
            .collect();
        there.sort_unstable();
        there.dedup();
        let mut here: Vec<&str> = MOTOR_FILES.iter().map(|(n, _)| *n).collect();
        here.sort_unstable();
        assert_eq!(here, there);
        assert_eq!(MOTOR_FILES.last().map(|(n, _)| *n), Some("motor.py"));
    }

    #[test]
    fn a_newer_motor_from_the_addons_stays() {
        let (dir, mesa) = scratch("newer");
        let motor = dir.join("rootfs/opt/bench/motor");
        assert!(needs_install(&motor));
        mesa.install_motor().unwrap();
        assert!(!needs_install(&motor));
        std::fs::write(motor.join("nucleo.py"), "pela metade").unwrap();
        assert!(needs_install(&motor));
        std::fs::write(motor.join("motor.py"), motor_with_revision(bundled_revision() + 1)).unwrap();
        assert!(!needs_install(&motor));
        for old in [motor_with_revision(1), "lixo".to_string()] {
            std::fs::write(motor.join("motor.py"), old).unwrap();
            assert!(needs_install(&motor));
        }
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_command_line_asks_for_the_right_work() {
        let (dir, mesa) = scratch("args");
        let (id, entrada) = mesa.new_job("ola.c").unwrap();
        let run = |para: Option<&str>| MesaWork::Run { completo: false, reempacotar: true, para: para.map(str::to_string), esforco: None };
        assert!(motor_args(&mesa.job(&id), &run(None)).unwrap_err().contains("não terminou de copiar"));
        std::fs::write(entrada.join("ola.c"), b"int main(void){return 0;}").unwrap();
        let job = mesa.job(&id);
        let base = [format!("/workspace/mesa/{id}/entrada/ola.c"), "--saida".into(), format!("/workspace/mesa/{id}/saida"), "--eventos".into()];
        assert_eq!(motor_args(&job, &run(None)).unwrap(), base);
        assert_eq!(motor_args(&job, &run(Some("windows"))).unwrap().last().map(String::as_str), Some("--para=windows"));
        assert!(motor_args(&job, &run(Some("modulo:trasar:asar_dir:any"))).is_ok());
        let all = |esforco: &str| MesaWork::Run { completo: true, reempacotar: false, para: None, esforco: Some(esforco.into()) };
        assert_eq!(motor_args(&job, &all("N0")).unwrap()[4..], ["--completo".to_string(), "--sem-reempacotar".to_string(), "--esforco=N0".to_string()]);
        assert!(motor_args(&job, &all("N9")).is_err());
        let saida = format!("/workspace/mesa/{id}/saida");
        assert_eq!(motor_args(&job, &MesaWork::Continue { esforco: None }).unwrap(), ["continuar".to_string(), saida.clone(), "--eventos".into()]);
        assert_eq!(motor_args(&job, &MesaWork::Continue { esforco: Some("N1".into()) }).unwrap()[3..], ["--esforco=N1".to_string()]);
        for bad in ["", "-x", "a b", "a;b", "../x", "A"] {
            assert!(motor_args(&job, &run(Some(bad))).is_err(), "{bad}");
        }
        assert_eq!(motor_args(&job, &MesaWork::Rebuild).unwrap(), ["recompilar".to_string(), format!("/workspace/mesa/{id}/saida"), "--eventos".into()]);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn options_come_from_the_json_line() {
        let out = "aviso qualquer\n{\"nome\": \"Código C/C++\", \"destinos\": [{\"id\": \"apk\"}]}\n";
        assert_eq!(parse_options(out).unwrap()["destinos"][0]["id"], "apk");
        assert!(parse_options("{\"nome\": \"x\"}\n").is_none());
        assert!(parse_options("Traceback\n").is_none());
    }

    #[test]
    fn an_address_becomes_a_shortcut_the_motor_reads() {
        for (text, wanted) in [
            (" exemplo.com.br ", Some("https://exemplo.com.br")),
            ("www.exemplo.com/a?b=1#c", Some("https://www.exemplo.com/a?b=1#c")),
            ("HTTP://exemplo.com", Some("HTTP://exemplo.com")),
            ("npm:@babel/core", Some("npm:@babel/core")),
            ("exemplo.com:8080/x", Some("https://exemplo.com:8080/x")),
            ("", None),
            ("npm:", None),
            ("exemplo", None),
            ("https://", None),
            ("file:///etc/passwd", None),
            ("exemplo.com\nURL=outro.com", None),
        ] {
            assert_eq!(full_address(text).as_deref(), wanted, "{text}");
        }
        let (dir, mesa) = scratch("endereco");
        let job = mesa.new_address_job("https://www.exemplo.com/loja/../../fora?x=1").unwrap();
        let name = job.name.clone().unwrap();
        assert!(name.ends_with(".url") && !name.contains('/'), "{name}");
        let text = std::fs::read_to_string(mesa.job_dir(&job.id).unwrap().join("entrada").join(&name)).unwrap();
        assert_eq!(text, "[InternetShortcut]\nURL=https://www.exemplo.com/loja/../../fora?x=1\n");
        assert!(mesa.new_address_job("nada").is_err());
        assert_eq!(mesa.jobs().len(), 1);
        let _ = std::fs::remove_dir_all(dir);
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
        assert!(!mesa.jobs()[0].resumable);
        std::fs::create_dir_all(saida.join(".andamento")).unwrap();
        std::fs::write(saida.join(".andamento/trabalho.json"), "{}").unwrap();
        assert!(mesa.jobs()[0].resumable);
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
        assert_eq!(report.files.len(), 3, "o que é só do motor não aparece: {:?}", report.files);
        assert_eq!(report.files[0].name, "reempacotado");
        assert!(report.files[0].dir && report.files[0].bytes == 2);
        assert_eq!(report.products.len(), 1, "relatório de um motor velho, sem `pronto`");
        assert!(mesa.output_file(&id, &report.products[0].guest_path).is_ok());

        std::fs::create_dir_all(saida.join("pronto")).unwrap();
        std::fs::write(saida.join("pronto/jogo-codigo.zip"), b"PK").unwrap();
        let ready = r#"{"resultado": "automatico", "pronto": [
            {"tipo": "codigo", "nome": "Código-fonte", "caminho": "pronto/jogo-codigo.zip", "conferido": ["CRC de 3 arquivos"]},
            {"tipo": "apk", "caminho": "pronto/sumiu.apk"},
            {"tipo": "apk", "caminho": "../entrada/jogo.apk"}]}"#;
        std::fs::write(saida.join("relatorio.json"), ready).unwrap();
        let products = mesa.report(&id).unwrap().products;
        assert_eq!(products.len(), 1, "só o que existe e está em saida/: {products:?}");
        assert_eq!((products[0].name.as_str(), products[0].label.as_deref()), ("jogo-codigo.zip", Some("Código-fonte")));
        assert_eq!(products[0].checks, ["CRC de 3 arquivos"]);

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
        assert!(!names.iter().any(|n| n.contains(".andamento")), "{names:?}");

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
        for (name, content) in MOTOR_FILES {
            assert_eq!(&std::fs::read(motor.with_file_name(name)).unwrap(), content, "{name}");
        }
        let wrapper = std::fs::read_to_string(dir.join("rootfs/opt/bin/motor")).unwrap();
        assert!(wrapper.contains("/usr/bin/python3 -I /opt/bench/motor/motor.py"), "{wrapper}");

        let newer = motor_with_revision(999);
        std::fs::write(&motor, &newer).unwrap();
        std::fs::write(dir.join("rootfs/opt/bin/motor"), "meu").unwrap();
        mesa.install_motor().unwrap();
        assert_eq!(std::fs::read_to_string(&motor).unwrap(), newer);
        assert_eq!(std::fs::read_to_string(dir.join("rootfs/opt/bin/motor")).unwrap(), "meu");
        assert_eq!(mesa.status().motor_installed, Some(999));
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// De ponta a ponta, com o motor e o PRoot de verdade (`TRECOMPI_PROOT`).
    /// `TRECOMPI_RAIZ` tem `rootfs/` e `rootfs.version`, `TRECOMPI_BINDS` é o
    /// que ela pega emprestado desta máquina (separado por `:`) e
    /// `TRECOMPI_AMOSTRAS` é a pasta de `trecompi/testes/amostras.py`.
    #[tokio::test]
    #[ignore = "roda o motor de verdade: TRECOMPI_PROOT, _RAIZ, _BINDS e _AMOSTRAS"]
    async fn the_real_motor_converts_rebuilds_and_stops() {
        let mesa = real_mesa();
        let add = |name: &str| add_sample(&mesa, name);
        let run = |para: Option<&str>| MesaWork::Run { completo: false, reempacotar: true, para: para.map(str::to_string), esforco: None };

        let c = add("ola.c");
        let options = mesa.options(&c).await.unwrap();
        assert!(options["destinos"].as_array().unwrap().iter().any(|d| d["id"] == "linux" && d["estado"] == "pronto"), "{options}");
        assert_eq!(mesa.run(&c, run(Some("linux"))).await.as_deref(), Ok("automatico"));
        let ready = mesa.report(&c).unwrap().products;
        assert!(ready.len() == 1 && ready[0].name.ends_with("-linux.zip") && !ready[0].checks.is_empty(), "{ready:?}");
        assert!(mesa.run(&c, MesaWork::Rebuild).await.unwrap_err().contains("não abriu um APK"));

        let a = add("cordova.apk");
        mesa.run(&a, run(None)).await.unwrap();
        std::fs::write(mesa.job_dir(&a).unwrap().join("saida/apktool/assets/www/index.html"), "<!doctype html>mudei").unwrap();
        assert_eq!(mesa.run(&a, MesaWork::Rebuild).await.as_deref(), Ok("automatico"));
        let apk = mesa.report(&a).unwrap().products.into_iter().find(|p| p.name.ends_with(".apk")).expect("o APK remontado");
        let mut zip = zip::ZipArchive::new(std::fs::File::open(mesa.output_file(&a, &apk.guest_path).unwrap()).unwrap()).unwrap();
        let page = std::io::read_to_string(zip.by_name("assets/www/index.html").unwrap()).unwrap();
        assert_eq!(page, "<!doctype html>mudei");

        let z = add("placar.zip");
        let mut events = mesa.subscribe();
        let job = tokio::spawn({
            let (mesa, z) = (mesa.clone(), z.clone());
            async move { mesa.run(&z, MesaWork::Run { completo: true, reempacotar: true, para: None, esforco: None }).await }
        });
        while !matches!(events.recv().await, Ok(MesaEvent::Motor { event, .. }) if event["ev"] == "etapa" && event["id"].as_str().is_some_and(|i| i.starts_with("compilar"))) {}
        assert!(mesa.cancel());
        assert_eq!(job.await.unwrap().as_deref(), Ok("cancelado"));
        assert!(mesa.status().running.is_none());
        assert_eq!(mesa.report(&z).unwrap().data.unwrap()["resultado"], "cancelado");

        assert!(mesa.jobs().iter().any(|j| j.id == z && j.resumable));
        assert_eq!(mesa.run(&z, MesaWork::Continue { esforco: Some("N1".into()) }).await.as_deref(), Ok("automatico"));
        let data = mesa.report(&z).unwrap().data.unwrap();
        assert_eq!(data["esforco"]["nivel"], "N1");
        assert!(mesa.run(&z, MesaWork::Continue { esforco: None }).await.unwrap_err().contains("não há trabalho parado"));
    }

    /// O teto de memória derruba o motor duas vezes; a Mesa continua sozinha
    /// até o esforço caber. O jadx daqui é de mentira: com mais de um núcleo
    /// ele pede mais da metade da RAM desta máquina.
    #[tokio::test]
    #[ignore = "roda o motor de verdade e enche a memória: TRECOMPI_PROOT, _RAIZ, _BINDS e _AMOSTRAS"]
    async fn a_job_over_the_memory_ceiling_goes_on_with_less_effort() {
        let mesa = real_mesa();
        let hog = "#!/bin/sh\nwhile [ \"$1\" != -d ]; do shift; done\nn=$(nproc); echo \"nucleos $n\"\n\
            [ $n -gt 1 ] && exec python3 -c 'import time; m = 1024 * int(next(l.split()[1] for l in open(\"/proc/meminfo\") if l.startswith(\"MemTotal\"))); b = bytearray(m * 6 // 10); time.sleep(60)'\n\
            mkdir -p \"$2/sources\" && echo 'class A {}' >\"$2/sources/A.java\"\n";
        write_exec(&mesa.exec.host_path("/root/.local/bin/jadx"), hog).unwrap();
        let id = add_sample(&mesa, "codigo.dex");
        let mut events = mesa.subscribe();
        let work = MesaWork::Run { completo: false, reempacotar: true, para: Some("codigo".into()), esforco: Some("N2".into()) };
        assert_eq!(mesa.run(&id, work).await.as_deref(), Ok("automatico"));
        let mut stops = 0;
        while let Ok(e) = events.try_recv() {
            stops += u32::from(matches!(&e, MesaEvent::Log { line, .. } if line.contains("Continuo de onde parou")));
        }
        assert_eq!(stops, 2, "4 núcleos, 2 e depois 1");
        assert!(!mesa.jobs().iter().any(|j| j.id == id && j.resumable));
    }

    fn real_mesa() -> std::sync::Arc<Mesa> {
        let var = |k: &str| std::env::var(k).unwrap_or_default();
        let root = PathBuf::from(var("TRECOMPI_RAIZ"));
        std::sync::Arc::new(Mesa::new(RootfsExec {
            proot: PathBuf::from(var("TRECOMPI_PROOT")),
            loader: None,
            rootfs: root.join("rootfs"),
            workspace: root.join("workspace"),
            proot_tmp: root.join("tmp"),
            same_path_binds: var("TRECOMPI_BINDS").split(':').filter(|b| !b.is_empty()).map(PathBuf::from).collect(),
        }))
    }

    fn add_sample(mesa: &Mesa, name: &str) -> String {
        let samples = PathBuf::from(std::env::var("TRECOMPI_AMOSTRAS").unwrap_or_default());
        let (id, entrada) = mesa.new_job(name).unwrap();
        std::fs::copy(samples.join(name), entrada.join(name)).unwrap();
        id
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
