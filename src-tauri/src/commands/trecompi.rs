//! Trecompi Studio: comandos Tauri de profile_router, colab_power,
//! proot_bridge e pbdump_native.
//!
//! Os módulos de lógica não dependem do Tauri; aqui ficam só o estado, a
//! ponte de eventos para a página e os `#[tauri::command]`.
//!
//! Eventos para a página:
//!   `trecompi://colab`  — `ColabEvent` (fase da GPU, progresso, saldo, túnel)
//!   `trecompi://router` — `RouterEvent` (troca de provedor, quarentena, modo)
//!   `trecompi://bench-local` — `BenchEvent` (repositórios e ferramentas
//!   baixados no Linux local)
//!   `trecompi://mesa` — `MesaEvent` (etapas do motor da bancada na Mesa)

use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use serde_json::{json, Value};
use tauri::{AppHandle, Emitter, Manager, State};
use tokio::sync::broadcast;

use crate::bench_local::{BenchLocal, BenchMode, BenchStatus, BenchSummary};
use crate::colab_power::{ColabConfig, ColabError, ColabPhase, ColabPower, ColabUsage};
use crate::mesa::{Mesa, MesaReport, MesaStatus, MesaWork};
use crate::pbdump_native::{Pbdump, PbdumpResult};
use crate::profile_router::{FailReason, KeySource, Mode, ProfileRouter, ProfileStatus, ProfilesFile, RouteError, RoutedReply};
use crate::proot_bridge::{CloudShell, ProotBridge, RootfsExec, ShellRequest, ShellResult, ToolTarget};
use crate::proot_terminal::{TermEvent, Terminals};

pub struct Trecompi {
    pub router: Arc<ProfileRouter>,
    pub bridge: Arc<ProotBridge>,
    pub bench: Arc<BenchLocal>,
    /// A Mesa: o motor da bancada no Linux local, sem nuvem.
    pub mesa: Arc<Mesa>,
    pub pbdump: Pbdump,
    /// Terminais interativos no Debian (a tela Terminal).
    pub terminals: Arc<Terminals>,
    pub files_dir: PathBuf,
    /// Fora do Android não há Keystore: as chaves ficam só na memória.
    #[cfg(not(mobile))]
    pub keys: Arc<crate::profile_router::MemoryKeys>,
}

// ─────────────────────────────────────────────────────────────────────────────
// Diretórios
// ─────────────────────────────────────────────────────────────────────────────

/// `nativeLibraryDir`: a pasta da nossa própria `.so`. Com
/// `useLegacyPackaging = true` o instalador extrai as bibliotecas para lá, e
/// `dladdr` sobre uma função desta biblioteca devolve o caminho do arquivo.
#[cfg(target_os = "android")]
fn native_library_dir() -> Option<PathBuf> {
    let mut info: libc::Dl_info = unsafe { std::mem::zeroed() };
    let addr = native_library_dir as *const libc::c_void;
    // SAFETY: `addr` aponta para código desta biblioteca; `info` é escrito
    // pelo loader e só lido se a chamada der certo.
    let ok = unsafe { libc::dladdr(addr, &mut info) };
    if ok == 0 || info.dli_fname.is_null() {
        return None;
    }
    let file = unsafe { std::ffi::CStr::from_ptr(info.dli_fname) }.to_string_lossy().into_owned();
    // Sem empacotamento legado o caminho seria `base.apk!/lib/...`.
    if file.contains(".apk!") {
        return None;
    }
    Path::new(&file).parent().map(Path::to_path_buf)
}

#[cfg(not(target_os = "android"))]
fn native_library_dir() -> Option<PathBuf> {
    None
}

/// `Context.getFilesDir()`. No Android o `app_data_dir()` do Tauri é
/// `activity.dataDir` (tauri PathPlugin.kt, getDataDir), e o filesDir é a
/// pasta `files` dentro dele: é lá que o RootfsService extrai o Debian.
fn files_dir(app: &AppHandle) -> Result<PathBuf, String> {
    let data = app.path().app_data_dir().map_err(|e| e.to_string())?;
    if cfg!(target_os = "android") {
        Ok(data.join("files"))
    } else {
        Ok(data.join("trecompi"))
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Chaves no Android Keystore (plugin lu-native)
// ─────────────────────────────────────────────────────────────────────────────

#[cfg(mobile)]
struct VaultKeys {
    app: AppHandle,
}

#[cfg(mobile)]
impl KeySource for VaultKeys {
    fn get<'a>(&'a self, key_ref: &'a str) -> crate::profile_router::KeyFuture<'a> {
        let app = self.app.clone();
        let account = key_ref.to_string();
        Box::pin(async move {
            crate::commands::mobile_native::vault(app, move |n| n.secret_get(&account))
                .await
                .ok()
                .flatten()
                .filter(|v| !v.is_empty())
        })
    }
}

/// Só nomes do Trecompi passam: a página não pode ler nem sobrescrever as
/// outras entradas do cofre do locally-uncensored por estes comandos.
fn check_key_ref(key_ref: &str) -> Result<(), String> {
    let ok = key_ref.starts_with("trecompi.")
        && key_ref.len() <= 64
        && key_ref.chars().all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-' || c == '_');
    if ok {
        Ok(())
    } else {
        Err("key_ref precisa começar com 'trecompi.'".into())
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Setup
// ─────────────────────────────────────────────────────────────────────────────

fn forward<E: Clone + serde::Serialize + Send + 'static>(app: AppHandle, mut rx: broadcast::Receiver<E>, name: &'static str) {
    tauri::async_runtime::spawn(async move {
        loop {
            match rx.recv().await {
                Ok(ev) => {
                    let _ = app.emit(name, ev);
                }
                Err(broadcast::error::RecvError::Lagged(_)) => continue,
                Err(broadcast::error::RecvError::Closed) => break,
            }
        }
    });
}

/// Chamado no `.setup` do app, depois de `os_paths::set_mobile_dirs`.
pub fn setup(app: &AppHandle) -> Result<(), String> {
    let files = files_dir(app)?;
    let cache = app.path().app_cache_dir().map_err(|e| e.to_string())?;
    let lib_dir = native_library_dir().unwrap_or_else(|| files.join("bin"));
    let proot_tmp = cache.join("proot");
    let _ = std::fs::create_dir_all(&proot_tmp);

    let exec = RootfsExec {
        proot: lib_dir.join("libproot.so"),
        loader: Some(lib_dir.join("libproot-loader.so")).filter(|p| p.is_file()),
        rootfs: files.join("rootfs"),
        workspace: files.join("workspace"),
        proot_tmp,
        // As pastas de trabalho do agente (e os anexos dos chats) aparecem
        // no Debian no mesmo caminho: o shell da IA e as ferramentas de
        // arquivo falam da mesma pasta.
        same_path_binds: vec![crate::os_paths::agent_workspace_root()],
    };

    let bridge = Arc::new(ProotBridge::new(exec.clone()));
    ProotBridge::install_global(bridge.clone());
    let pbdump = Pbdump::new(&lib_dir, Some(exec.clone()), cache.clone());
    let bench = Arc::new(BenchLocal::new(exec.clone()));
    let mesa = Arc::new(Mesa::new(exec.clone()));
    let terminals = Arc::new(Terminals::new(exec.clone()));
    let colab = ColabPower::new(exec, ColabConfig::default());

    #[cfg(mobile)]
    let keys: Arc<dyn KeySource> = Arc::new(VaultKeys { app: app.clone() });
    #[cfg(not(mobile))]
    let memory = Arc::new(crate::profile_router::MemoryKeys::default());
    #[cfg(not(mobile))]
    let keys: Arc<dyn KeySource> = memory.clone();

    let router = tauri::async_runtime::block_on(ProfileRouter::open(files.join("trecompi").join("profiles.json"), colab, keys))?;

    forward(app.clone(), router.colab().subscribe(), "trecompi://colab");
    forward(app.clone(), router.subscribe(), "trecompi://router");
    forward(app.clone(), bench.subscribe(), "trecompi://bench-local");
    forward(app.clone(), mesa.subscribe(), "trecompi://mesa");

    app.manage(Trecompi {
        router,
        bridge,
        bench,
        mesa,
        pbdump,
        terminals,
        files_dir: files,
        #[cfg(not(mobile))]
        keys: memory,
    });
    Ok(())
}

// ─────────────────────────────────────────────────────────────────────────────
// Roteador de perfis
// ─────────────────────────────────────────────────────────────────────────────

/// O perfil que atenderia agora e o modo atual.
#[tauri::command]
pub async fn get_active_profile(state: State<'_, Trecompi>) -> Result<Value, RouteError> {
    let mode = state.router.mode().await;
    let target = state.router.active_target().await?;
    Ok(json!({ "mode": mode, "profileId": target.profile_id, "target": target }))
}

/// Põe `profile_id` no topo da `fallback_chain`.
#[tauri::command]
pub async fn set_active_profile(state: State<'_, Trecompi>, profile_id: String) -> Result<Value, String> {
    state.router.promote(&profile_id).await?;
    let status = state.router.status().await;
    let wanted = status.iter().find(|s| s.id == profile_id).cloned();
    let active = state.router.active_target().await.ok();
    Ok(json!({ "requested": wanted, "active": active }))
}

/// Converte o motivo vindo da página: `"402"`, `"429"`, `"401"`, `"403"`,
/// `"gpu_refused"`, `"low_balance:0.31"`, `"5xx"`/`"503"`, ou texto livre.
fn parse_reason(reason: &str) -> FailReason {
    let r = reason.trim().to_lowercase();
    if let Some(b) = r.strip_prefix("low_balance") {
        let balance = b.trim_start_matches([':', '=', ' ']).parse().unwrap_or(0.0);
        return FailReason::LowBalance { balance };
    }
    match r.as_str() {
        // Colab sem saldo: o código que a interface usa para isso.
        "insufficient_cu" => FailReason::LowBalance { balance: 0.0 },
        // Túnel 127.0.0.1:11434 ou provedor sem resposta.
        "unreachable" | "tunnel" | "connection" | "network" => FailReason::Unreachable { detail: r.clone() },
        "402" | "payment_required" => FailReason::PaymentRequired,
        "429" | "rate_limited" => FailReason::RateLimited,
        "401" | "403" | "unauthorized" => FailReason::Unauthorized,
        "gpu_refused" | "gpu" => FailReason::GpuRefused,
        "context_too_long" | "413" => FailReason::ContextTooLong,
        s if s.len() == 3 && s.starts_with('5') => FailReason::ServerError { status: s.parse().unwrap_or(500) },
        "5xx" => FailReason::ServerError { status: 500 },
        _ => FailReason::Reported { detail: reason.chars().take(200).collect() },
    }
}

/// A página viu uma falha: põe o perfil em quarentena e devolve o próximo.
#[tauri::command]
pub async fn trigger_failover(state: State<'_, Trecompi>, failed_profile_id: String, reason: String) -> Result<Value, String> {
    state.router.report_failure(&failed_profile_id, parse_reason(&reason)).await?;
    match state.router.active_target().await {
        Ok(next) => Ok(json!({
            "profileId": next.profile_id,
            "target": next,
            "notice": format!("Failover automático: '{failed_profile_id}' indisponível ({reason}). Alternado para '{}'.", next.label),
        })),
        Err(e) => Err(format!("Failover: '{failed_profile_id}' caiu ({reason}) e {e}")),
    }
}

/// Tira todos os perfis da quarentena.
#[tauri::command]
pub async fn reset_exhausted_profiles(state: State<'_, Trecompi>) -> Result<(), String> {
    state.router.clear_all_cooldowns().await;
    Ok(())
}

#[tauri::command]
pub async fn router_status(state: State<'_, Trecompi>) -> Result<Vec<ProfileStatus>, String> {
    Ok(state.router.status().await)
}

/// Chave `[Pago: Colab Qwen 4]` ⇄ `[Grátis: Auto-Free]`.
#[tauri::command]
pub async fn router_set_mode(state: State<'_, Trecompi>, mode: Mode) -> Result<(), String> {
    state.router.set_mode(mode).await
}

#[tauri::command]
pub async fn router_get_profiles(state: State<'_, Trecompi>) -> Result<ProfilesFile, String> {
    Ok(state.router.snapshot().await)
}

#[tauri::command]
pub async fn router_save_profiles(state: State<'_, Trecompi>, file: ProfilesFile) -> Result<(), String> {
    state.router.replace(file).await
}

/// Chat sem streaming, com failover. `messages` é o histórico completo.
#[tauri::command]
pub async fn router_chat(state: State<'_, Trecompi>, messages: Vec<Value>, params: Option<Value>) -> Result<RoutedReply, RouteError> {
    state.router.chat(&messages, &params.unwrap_or_else(|| json!({}))).await
}

/// Streams em andamento, para o botão Parar (`router_chat_cancel`).
static STREAMS: once_cell::sync::Lazy<std::sync::Mutex<std::collections::HashMap<String, tokio_util::sync::CancellationToken>>> =
    once_cell::sync::Lazy::new(Default::default);

/// Chat em streaming. `on_event` recebe, em ordem:
/// `{type:"start", target, attempts}`, vários `{type:"chunk", data}` com o
/// texto SSE cru do provedor, e `{type:"end"}`, `{type:"cancelled"}` ou
/// `{type:"error", message}`. Com `stream_id`, `router_chat_cancel` corta a
/// conexão com o provedor (ele para de gerar e de cobrar).
#[tauri::command]
pub async fn router_chat_stream(
    state: State<'_, Trecompi>,
    messages: Vec<Value>,
    params: Option<Value>,
    stream_id: Option<String>,
    on_event: tauri::ipc::Channel<Value>,
) -> Result<String, RouteError> {
    use futures_util::StreamExt;
    let token = tokio_util::sync::CancellationToken::new();
    if let Some(id) = &stream_id {
        if let Ok(mut m) = STREAMS.lock() {
            m.insert(id.clone(), token.clone());
        }
    }
    let params = params.unwrap_or_else(|| json!({}));
    let result: Result<String, RouteError> = async {
        let routed = tokio::select! {
            r = state.router.chat_stream(&messages, &params) => r?,
            _ = token.cancelled() => {
                let _ = on_event.send(json!({ "type": "cancelled" }));
                return Ok(String::new());
            }
        };
        let profile_id = routed.target.profile_id.clone();
        let _ = on_event.send(json!({ "type": "start", "target": routed.target, "attempts": routed.attempts }));
        let mut body = routed.response.bytes_stream();
        loop {
            tokio::select! {
                chunk = body.next() => match chunk {
                    Some(Ok(bytes)) => {
                        let _ = on_event.send(json!({ "type": "chunk", "data": String::from_utf8_lossy(&bytes) }));
                    }
                    Some(Err(e)) => {
                        let _ = on_event.send(json!({ "type": "error", "message": e.to_string() }));
                        break;
                    }
                    None => {
                        let _ = on_event.send(json!({ "type": "end" }));
                        break;
                    }
                },
                _ = token.cancelled() => {
                    let _ = on_event.send(json!({ "type": "cancelled" }));
                    break;
                }
            }
        }
        Ok(profile_id)
    }
    .await;
    if let Some(id) = &stream_id {
        if let Ok(mut m) = STREAMS.lock() {
            m.remove(id);
        }
    }
    result
}

/// Corta um `router_chat_stream` em andamento. `true` se ele existia.
#[tauri::command]
pub async fn router_chat_cancel(stream_id: String) -> Result<bool, String> {
    let token = STREAMS.lock().map_err(|e| e.to_string())?.remove(&stream_id);
    Ok(token.map(|t| t.cancel()).is_some())
}

/// Destino do shell do agente: `local_proot` ou `cloud_colab`.
#[tauri::command]
pub async fn tools_set_target(state: State<'_, Trecompi>, target: ToolTarget) -> Result<ToolTarget, String> {
    let cfg = state.router.colab().config().await;
    let cloud = CloudShell { colab_bin: cfg.colab_bin, session: cfg.session, ssh_key: cfg.ssh_key };
    state.bridge.set_target(target, Some(cloud))?;
    Ok(state.bridge.target())
}

#[tauri::command]
pub async fn tools_get_target(state: State<'_, Trecompi>) -> Result<ToolTarget, String> {
    Ok(state.bridge.target())
}

#[tauri::command]
pub async fn trecompi_set_api_key(app: AppHandle, state: State<'_, Trecompi>, key_ref: String, value: String) -> Result<(), String> {
    check_key_ref(&key_ref)?;
    #[cfg(mobile)]
    {
        let _ = &state;
        let v = value.trim().to_string();
        if v.is_empty() {
            crate::commands::mobile_native::vault(app, move |n| n.secret_delete(&key_ref)).await
        } else {
            crate::commands::mobile_native::vault(app, move |n| n.secret_set(&key_ref, &v)).await
        }
    }
    #[cfg(not(mobile))]
    {
        let _ = app;
        let mut m = state.keys.0.write().map_err(|e| e.to_string())?;
        if value.trim().is_empty() {
            m.remove(&key_ref);
        } else {
            m.insert(key_ref, value.trim().to_string());
        }
        Ok(())
    }
}

/// Só diz se a chave existe; o valor nunca volta para a página.
#[tauri::command]
pub async fn trecompi_has_api_key(app: AppHandle, state: State<'_, Trecompi>, key_ref: String) -> Result<bool, String> {
    check_key_ref(&key_ref)?;
    #[cfg(mobile)]
    {
        let _ = &state;
        let v = crate::commands::mobile_native::vault(app, move |n| n.secret_get(&key_ref)).await?;
        Ok(v.is_some_and(|s| !s.is_empty()))
    }
    #[cfg(not(mobile))]
    {
        let _ = app;
        Ok(state.keys.0.read().map_err(|e| e.to_string())?.contains_key(&key_ref))
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Colab
// ─────────────────────────────────────────────────────────────────────────────

#[tauri::command]
pub async fn colab_check_usage(state: State<'_, Trecompi>) -> Result<ColabUsage, ColabError> {
    state.router.colab().usage().await
}

/// Liga a GPU (VM + Ollama + modelo + túnel). Pode levar vários minutos na
/// primeira vez; o progresso chega pelo evento `trecompi://colab`. `cpu`
/// liga a VM sem GPU, com um modelo pequeno.
#[tauri::command]
pub async fn colab_start_gpu(state: State<'_, Trecompi>, cpu: Option<bool>) -> Result<String, ColabError> {
    state.router.colab().power_on_hw(cpu.unwrap_or(false)).await
}

#[tauri::command]
pub async fn colab_stop_gpu(state: State<'_, Trecompi>) -> Result<(), ColabError> {
    state.router.colab().power_off().await
}

/// Instala a bancada de recompilação (bootstrap_workbench.sh) na VM ligada.
#[tauri::command]
pub async fn colab_install_bench(state: State<'_, Trecompi>) -> Result<(), ColabError> {
    state.router.colab().install_bench().await
}

/// Não faz nada se o túnel está saudável; senão religa reaproveitando a VM.
/// A renovação antes dos 60 min já é automática (supervisor do túnel).
#[tauri::command]
pub async fn colab_keepalive_tunnel(state: State<'_, Trecompi>) -> Result<String, ColabError> {
    state.router.colab().ensure_ready().await
}

/// URL de login do Google, ou `null` se já há credencial.
#[tauri::command]
pub async fn colab_begin_login(state: State<'_, Trecompi>) -> Result<Option<String>, ColabError> {
    state.router.colab().begin_login().await
}

#[tauri::command]
pub async fn colab_finish_login(state: State<'_, Trecompi>, code: String) -> Result<ColabUsage, ColabError> {
    state.router.colab().finish_login(&code).await
}

#[tauri::command]
pub async fn colab_cancel_login(state: State<'_, Trecompi>) -> Result<(), String> {
    state.router.colab().cancel_login().await;
    Ok(())
}

#[tauri::command]
pub async fn colab_phase(state: State<'_, Trecompi>) -> Result<ColabPhase, String> {
    Ok(state.router.colab().phase().await)
}

#[tauri::command]
pub async fn colab_logout(state: State<'_, Trecompi>) -> Result<(), ColabError> {
    state.router.colab().logout().await
}

// ─────────────────────────────────────────────────────────────────────────────
// Linux local (PRoot)
// ─────────────────────────────────────────────────────────────────────────────

/// Estado da extração (ou da importação da bancada completa) escrito pelo
/// RootfsService (`rootfs.progress`), se o Debian já pode ser usado e se ele
/// é a bancada completa (`full`).
#[tauri::command]
pub async fn rootfs_status(state: State<'_, Trecompi>) -> Result<Value, String> {
    let exec = state.bridge.exec();
    let progress = std::fs::read_to_string(state.files_dir.join("rootfs.progress"))
        .ok()
        .and_then(|t| serde_json::from_str::<Value>(&t).ok());
    let version = exec.extracted_version();
    let full = is_full(&state.files_dir, version.as_deref());
    let addons_check = std::fs::read_to_string(state.files_dir.join("rootfs.addons.check"))
        .ok()
        .and_then(|t| serde_json::from_str::<Value>(&t).ok());
    Ok(json!({
        "ready": exec.ready(),
        "full": full,
        "addons": if full { addons_version(&state.files_dir) } else { None },
        "addonsPending": full && state.files_dir.join("rootfs.addons.pending").exists(),
        "addonsCheck": addons_check,
        "busy": exec.processes_running(),
        "version": version,
        "prootPresent": exec.proot.is_file(),
        "progress": progress,
    }))
}

/// O RootfsService grava a versão da bancada completa em `rootfs.full` e a
/// do rootfs extraído em `rootfs.version`: é a completa quando as duas batem.
fn is_full(files_dir: &std::path::Path, version: Option<&str>) -> bool {
    let full = std::fs::read_to_string(files_dir.join("rootfs.full")).unwrap_or_default();
    matches!(version, Some(v) if !v.is_empty() && full.trim() == v)
}

/// Versão dos complementos aplicados (`rootfs.addons`), se a aplicação
/// terminou (sem `rootfs.addons.pending`).
fn addons_version(files_dir: &std::path::Path) -> Option<String> {
    if files_dir.join("rootfs.addons.pending").exists() {
        return None;
    }
    let v = std::fs::read_to_string(files_dir.join("rootfs.addons")).ok()?;
    let v = v.trim();
    (!v.is_empty()).then(|| v.to_string())
}

#[tauri::command]
pub async fn proot_exec(
    state: State<'_, Trecompi>,
    command: String,
    cwd: Option<String>,
    timeout_ms: Option<u64>,
    stdin: Option<String>,
    call_id: Option<String>,
) -> Result<ShellResult, String> {
    state
        .bridge
        .run(ShellRequest { command, cwd, stdin, timeout_ms, call_id, env: Vec::new() })
        .await
}

#[tauri::command]
pub async fn proot_cancel(state: State<'_, Trecompi>, call_id: String) -> Result<bool, String> {
    Ok(state.bridge.cancel(&call_id).await)
}

// ─────────────────────────────────────────────────────────────────────────────
// Terminal interativo (proot_terminal.rs)
// ─────────────────────────────────────────────────────────────────────────────

/// Abre um terminal no Debian. Os eventos vão por `on_event`:
/// `{type:"output", data:<base64>}` e, no fim, `{type:"exit", code, note}`.
#[tauri::command]
pub async fn term_open(
    state: State<'_, Trecompi>,
    id: String,
    cols: u16,
    rows: u16,
    cwd: Option<String>,
    on_event: tauri::ipc::Channel<Value>,
) -> Result<(), String> {
    use base64::Engine;
    state.terminals.open(id, cols, rows, cwd.as_deref(), move |event| {
        let message = match event {
            TermEvent::Output(bytes) => json!({ "type": "output", "data": base64::engine::general_purpose::STANDARD.encode(bytes) }),
            TermEvent::Exit { code, note } => json!({ "type": "exit", "code": code, "note": note }),
        };
        let _ = on_event.send(message);
    })
}

#[tauri::command]
pub async fn term_write(state: State<'_, Trecompi>, id: String, data: String) -> Result<(), String> {
    state.terminals.write(&id, data.as_bytes())
}

#[tauri::command]
pub async fn term_resize(state: State<'_, Trecompi>, id: String, cols: u16, rows: u16) -> Result<(), String> {
    state.terminals.resize(&id, cols, rows)
}

#[tauri::command]
pub async fn term_close(state: State<'_, Trecompi>, id: String) -> Result<bool, String> {
    Ok(state.terminals.close(&id))
}

/// Onde o token do GitHub para os repositórios privados da bancada fica no
/// cofre. A página grava com `trecompi_set_api_key`; o valor só sai daqui
/// para o stdin do bench-local.sh.
const GITHUB_KEY_REF: &str = "trecompi.github";

/// Repositórios e ferramentas que faltam no Linux local.
#[tauri::command]
pub async fn bench_local_status(state: State<'_, Trecompi>) -> Result<BenchStatus, String> {
    let bench = state.bench.clone();
    tauri::async_runtime::spawn_blocking(move || bench.status()).await.map_err(|e| e.to_string())
}

/// Baixa os repositórios que faltam e instala as ferramentas que faltam
/// (`mode`: `repos`, `tools` ou `all`). O progresso chega pelo evento
/// `trecompi://bench-local`; volta quando termina.
#[tauri::command]
pub async fn bench_local_install(app: AppHandle, state: State<'_, Trecompi>, mode: Option<BenchMode>) -> Result<BenchSummary, String> {
    let token = read_key(&app, &state, GITHUB_KEY_REF).await;
    state.bench.install(mode.unwrap_or(BenchMode::All), token).await
}

#[tauri::command]
pub async fn bench_local_cancel(state: State<'_, Trecompi>) -> Result<bool, String> {
    Ok(state.bench.cancel())
}

async fn read_key(app: &AppHandle, state: &State<'_, Trecompi>, key_ref: &'static str) -> Option<String> {
    #[cfg(mobile)]
    {
        let _ = state;
        crate::commands::mobile_native::vault(app.clone(), move |n| n.secret_get(key_ref))
            .await
            .ok()
            .flatten()
            .filter(|v| !v.trim().is_empty())
    }
    #[cfg(not(mobile))]
    {
        let _ = app;
        state.keys.0.read().ok()?.get(key_ref).cloned().filter(|v| !v.trim().is_empty())
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Mesa (mesa.rs): o motor da bancada no Linux local, sem nuvem e sem IA
// ─────────────────────────────────────────────────────────────────────────────

/// O Linux local, o motor e os trabalhos da Mesa.
#[tauri::command]
pub async fn mesa_status(state: State<'_, Trecompi>) -> Result<MesaStatus, String> {
    let mesa = state.mesa.clone();
    tauri::async_runtime::spawn_blocking(move || mesa.status()).await.map_err(|e| e.to_string())
}

/// Traz um arquivo para a Mesa: no celular abre o seletor do Android e copia
/// (o progresso chega por `model-import-progress` com este `id`); no
/// computador copia `path`. Volta com o trabalho novo, ou `null` se a pessoa
/// fechou o seletor.
#[tauri::command]
pub async fn mesa_import(app: AppHandle, state: State<'_, Trecompi>, id: String, path: Option<String>) -> Result<Option<Value>, String> {
    let (job, entrada) = state.mesa.new_job("")?;
    let mesa = state.mesa.clone();
    let discard = |mesa: &Mesa, job: &str| {
        let _ = mesa.delete(job);
    };
    #[cfg(mobile)]
    {
        let _ = &path;
        use tauri_plugin_lu_native::import::status;
        use tauri_plugin_lu_native::LuNativeExt;
        let outcome = match app.lu_native().import_document(&entrada, &id).await {
            Ok(o) => o,
            Err(e) => {
                discard(&mesa, &job);
                return Err(mesa_import_error(&String::from(e)));
            }
        };
        match outcome.status {
            status::IMPORTED => {}
            status::CANCELLED => {
                discard(&mesa, &job);
                return Ok(None);
            }
            status::NO_SPACE => {
                discard(&mesa, &job);
                return Err("não há espaço livre para copiar esse arquivo para a Mesa".into());
            }
            _ => {
                discard(&mesa, &job);
                return Err(format!("não consegui copiar o arquivo: {}", outcome.message.unwrap_or_default()));
            }
        }
    }
    #[cfg(not(mobile))]
    {
        let _ = (&app, &id);
        let Some(src) = path.map(PathBuf::from).filter(|p| p.is_file()) else {
            discard(&mesa, &job);
            return Err("escolha um arquivo".into());
        };
        let name = src.file_name().and_then(|n| n.to_str()).unwrap_or("arquivo").to_string();
        let copied = tauri::async_runtime::spawn_blocking(move || std::fs::copy(&src, entrada.join(name))).await.map_err(|e| e.to_string())?;
        if let Err(e) = copied {
            discard(&mesa, &job);
            return Err(format!("não consegui copiar o arquivo: {e}"));
        }
    }
    let job = tauri::async_runtime::spawn_blocking(move || mesa.jobs().into_iter().find(|j| j.id == job)).await.map_err(|e| e.to_string())?;
    Ok(job.map(|j| serde_json::to_value(j).unwrap_or(Value::Null)))
}

/// Põe na Mesa um endereço da internet (site, repositório, biblioteca ou
/// arquivo) para o motor clonar. Volta com o trabalho novo.
#[tauri::command]
pub async fn mesa_address(state: State<'_, Trecompi>, address: String) -> Result<Value, String> {
    let mesa = state.mesa.clone();
    let job = tauri::async_runtime::spawn_blocking(move || mesa.new_address_job(&address)).await.map_err(|e| e.to_string())??;
    Ok(serde_json::to_value(job).unwrap_or(Value::Null))
}

#[cfg(mobile)]
fn mesa_import_error(e: &str) -> String {
    if e.contains("being imported already") {
        "outro arquivo já está sendo copiado: espere terminar".into()
    } else {
        format!("não consegui abrir o seletor de arquivos: {e}")
    }
}

/// O que o arquivo do trabalho é e em que dá para converter.
#[tauri::command]
pub async fn mesa_options(state: State<'_, Trecompi>, job: String) -> Result<Value, String> {
    state.mesa.options(&job).await
}

/// Roda o motor no arquivo do trabalho; com `para`, converte só para esse
/// destino. As etapas chegam por `trecompi://mesa`; volta com o resultado
/// (automatico, semiautomatico, manual, falhou ou cancelado).
#[tauri::command]
pub async fn mesa_run(
    state: State<'_, Trecompi>,
    job: String,
    completo: Option<bool>,
    reempacotar: Option<bool>,
    para: Option<String>,
    esforco: Option<String>,
) -> Result<String, String> {
    let work = MesaWork::Run { completo: completo.unwrap_or(false), reempacotar: reempacotar.unwrap_or(true), para, esforco };
    state.mesa.run(&job, work).await
}

/// Segue um trabalho que parou no meio (cancelado, ou o Android fechou o app)
/// sem refazer o que já terminou.
#[tauri::command]
pub async fn mesa_continue(state: State<'_, Trecompi>, job: String, esforco: Option<String>) -> Result<String, String> {
    state.mesa.run(&job, MesaWork::Continue { esforco }).await
}

/// Monta e assina de novo o APK do trabalho, com o que a pessoa editou.
#[tauri::command]
pub async fn mesa_rebuild(state: State<'_, Trecompi>, job: String) -> Result<String, String> {
    state.mesa.run(&job, MesaWork::Rebuild).await
}

#[tauri::command]
pub async fn mesa_cancel(state: State<'_, Trecompi>) -> Result<bool, String> {
    Ok(state.mesa.cancel())
}

#[tauri::command]
pub async fn mesa_report(state: State<'_, Trecompi>, job: String) -> Result<MesaReport, String> {
    let mesa = state.mesa.clone();
    tauri::async_runtime::spawn_blocking(move || mesa.report(&job)).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn mesa_delete(state: State<'_, Trecompi>, job: String) -> Result<(), String> {
    let mesa = state.mesa.clone();
    tauri::async_runtime::spawn_blocking(move || mesa.delete(&job)).await.map_err(|e| e.to_string())?
}

/// Compacta o resultado num .zip e deixa a pessoa escolher onde salvar
/// (celular). No computador o .zip fica na pasta do trabalho. Volta com onde
/// ficou, ou `null` se o seletor foi fechado.
#[tauri::command]
pub async fn mesa_export(app: AppHandle, state: State<'_, Trecompi>, job: String) -> Result<Option<String>, String> {
    let mesa = state.mesa.clone();
    let stem = mesa.jobs().into_iter().find(|j| j.id == job).and_then(|j| j.name).unwrap_or_else(|| job.clone());
    let stem = Path::new(&stem).file_stem().and_then(|s| s.to_str()).unwrap_or("resultado").to_string();
    let file_name = format!("{stem}-mesa.zip");
    #[cfg(mobile)]
    {
        let saved = crate::commands::mobile_native::save_with_picker(&app, &file_name, Some("application/zip"), move |dest| mesa.zip_output(&job, dest)).await?;
        Ok(saved.map(|(uri, _)| uri))
    }
    #[cfg(not(mobile))]
    {
        let _ = app;
        let dest = mesa.job_dir(&job)?.join(&file_name);
        let out = dest.clone();
        tauri::async_runtime::spawn_blocking(move || mesa.zip_output(&job, &out)).await.map_err(|e| e.to_string())??;
        Ok(Some(dest.to_string_lossy().into_owned()))
    }
}

/// Salva um arquivo pronto (o APK, o .exe, o .zip da página) onde a pessoa
/// escolher. `path` é o caminho no Linux local, dentro do trabalho.
#[tauri::command]
pub async fn mesa_save_file(app: AppHandle, state: State<'_, Trecompi>, job: String, path: String) -> Result<Option<String>, String> {
    let src = state.mesa.output_file(&job, &path)?;
    let file_name = src.file_name().and_then(|n| n.to_str()).unwrap_or("arquivo").to_string();
    #[cfg(mobile)]
    {
        let mime = match src.extension().and_then(|e| e.to_str()).map(str::to_ascii_lowercase).as_deref() {
            Some("apk") => "application/vnd.android.package-archive",
            Some("zip") => "application/zip",
            _ => "application/octet-stream",
        };
        let saved = crate::commands::mobile_native::save_with_picker(&app, &file_name, Some(mime), move |dest| {
            std::fs::copy(&src, dest).map_err(|e| format!("não consegui copiar: {e}"))
        })
        .await?;
        Ok(saved.map(|(uri, _)| uri))
    }
    #[cfg(not(mobile))]
    {
        let _ = (app, file_name);
        Ok(Some(src.to_string_lossy().into_owned()))
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// pbdump (nativo, sem PRoot)
// ─────────────────────────────────────────────────────────────────────────────

/// Extrai um `Application.cci`. `argv` opcional: modelo com `{input}` e
/// `{out}`; `extra_args` vai no fim.
#[tauri::command]
pub async fn pbdump_extract_cci(
    state: State<'_, Trecompi>,
    input: String,
    out_dir: String,
    argv: Option<Vec<String>>,
    extra_args: Option<Vec<String>>,
    timeout_secs: Option<u64>,
) -> Result<PbdumpResult, String> {
    let t = Duration::from_secs(timeout_secs.unwrap_or(600).clamp(5, 3600));
    state.pbdump.extract_cci(&input, &out_dir, argv, extra_args.unwrap_or_default(), t).await
}

/// O mesmo comando com o nome e os parâmetros da sua versão
/// (`cciPath`, `outDir`, `extraArgs`).
#[tauri::command]
pub async fn run_pbdump_native(
    state: State<'_, Trecompi>,
    cci_path: String,
    out_dir: String,
    extra_args: Option<Vec<String>>,
) -> Result<PbdumpResult, String> {
    state
        .pbdump
        .extract_cci(&cci_path, &out_dir, None, extra_args.unwrap_or_default(), Duration::from_secs(600))
        .await
}

#[tauri::command]
pub async fn pbdump_run(state: State<'_, Trecompi>, args: Vec<String>, cwd: Option<String>, timeout_secs: Option<u64>) -> Result<PbdumpResult, String> {
    let t = Duration::from_secs(timeout_secs.unwrap_or(600).clamp(5, 3600));
    let dir = cwd.map(|c| state.pbdump.resolve_output(&c));
    state.pbdump.run(&args, dir.as_deref(), t).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reasons_from_the_page() {
        assert_eq!(parse_reason("402"), FailReason::PaymentRequired);
        assert_eq!(parse_reason("429"), FailReason::RateLimited);
        assert_eq!(parse_reason("gpu_refused"), FailReason::GpuRefused);
        assert_eq!(parse_reason("low_balance:0.31"), FailReason::LowBalance { balance: 0.31 });
        assert_eq!(parse_reason("503"), FailReason::ServerError { status: 503 });
        assert_eq!(parse_reason("INSUFFICIENT_CU"), FailReason::LowBalance { balance: 0.0 });
        assert!(matches!(parse_reason("unreachable"), FailReason::Unreachable { .. }));
    }

    #[test]
    fn full_only_when_the_markers_match() {
        let dir = std::env::temp_dir().join(format!("trecompi-full-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        assert!(!is_full(&dir, Some("9ae7c7f7ed3de732")));
        std::fs::write(dir.join("rootfs.full"), "0123456789abcdef\n").unwrap();
        assert!(is_full(&dir, Some("0123456789abcdef")));
        assert!(!is_full(&dir, Some("9ae7c7f7ed3de732")));
        assert!(!is_full(&dir, None));
        std::fs::write(dir.join("rootfs.full"), "").unwrap();
        assert!(!is_full(&dir, Some("")));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn addons_only_once_applied() {
        let dir = std::env::temp_dir().join(format!("trecompi-addons-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        assert_eq!(addons_version(&dir), None);
        std::fs::write(dir.join("rootfs.addons"), "fedcba9876543210\n").unwrap();
        assert_eq!(addons_version(&dir).as_deref(), Some("fedcba9876543210"));
        std::fs::write(dir.join("rootfs.addons.pending"), "fedcba9876543210\n").unwrap();
        assert_eq!(addons_version(&dir), None);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn key_refs_are_limited_to_trecompi() {
        assert!(check_key_ref("trecompi.groq").is_ok());
        assert!(check_key_ref("lu.session").is_err());
        assert!(check_key_ref("trecompi.a b").is_err());
    }
}
