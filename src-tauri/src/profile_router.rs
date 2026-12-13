//! Trecompi Studio: roteamento entre provedores com failover automático.
//!
//! `profiles.json` (em `appDataDir/trecompi/profiles.json`, criado a partir de
//! `trecompi/profiles.default.json` no primeiro uso) descreve os perfis e a
//! `fallback_chain`. A cada requisição o roteador percorre a cadeia na ordem e
//! usa o primeiro perfil utilizável:
//!
//! * modo `paid`: a cadeia inteira, começando pelo Colab (colab_power.rs);
//! * modo `free`: só os perfis com `"free": true`.
//!
//! Um perfil é pulado quando está em quarentena (cooldown), não tem chave, não
//! tem `base_url`, ou, no caso do Colab, quando a GPU não está no ar ou o saldo
//! está abaixo do mínimo. Respostas 402, 429, 401/403, 5xx e falhas de rede
//! põem o perfil em quarentena e a mesma requisição segue para o próximo.
//!
//! O histórico da conversa nunca é tocado aqui: quem chama passa a lista
//! completa de `messages` e ela vai igual para qualquer provedor. Trocar de
//! provedor no meio da conversa não perde nada.
//!
//! As chaves de API não ficam no `profiles.json`: cada perfil tem um
//! `key_ref` que é resolvido por um [`KeySource`]. No app, a implementação lê
//! o armazenamento seguro do plugin lu-native (Android Keystore).
//!
//! Sem dependência do Tauri; os comandos ficam num módulo fino separado.

use std::collections::HashMap;
use std::future::Future;
use std::path::{Path, PathBuf};
use std::pin::Pin;
use std::sync::Arc;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tokio::sync::{broadcast, Mutex, RwLock};

use crate::colab_power::{ColabConfig, ColabPower};

pub const DEFAULT_PROFILES: &str = include_str!("../trecompi/profiles.default.json");

// ─────────────────────────────────────────────────────────────────────────────
// profiles.json
// ─────────────────────────────────────────────────────────────────────────────

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    Paid,
    Free,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ProfileKind {
    /// O túnel do colab_power.rs.
    Colab,
    /// Qualquer endpoint `/v1/chat/completions` (Kaggle, OpenRouter, Groq...).
    OpenaiCompatible,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Profile {
    pub id: String,
    pub label: String,
    pub kind: ProfileKind,
    #[serde(default)]
    pub free: bool,
    /// Vazio = perfil desligado (por exemplo o Kaggle antes de ter túnel).
    #[serde(default)]
    pub base_url: String,
    /// Id do modelo, ou `"auto"` para escolher pela lista `/models`.
    #[serde(default)]
    pub model: String,
    /// Com `model = "auto"`: trechos procurados no id, em ordem de preferência.
    #[serde(default)]
    pub prefer: Vec<String>,
    /// Com `model = "auto"`: só aceita ids com este final (OpenRouter `:free`).
    #[serde(default)]
    pub require_suffix: Option<String>,
    /// Nome da chave no armazenamento seguro. `None` = sem autenticação.
    #[serde(default)]
    pub key_ref: Option<String>,
    #[serde(default)]
    pub headers: HashMap<String, String>,
    /// Campos fixos somados a cada corpo de requisição deste perfil.
    #[serde(default)]
    pub extra_body: Option<Value>,
    #[serde(default = "default_timeout")]
    pub timeout_secs: u64,
}

fn default_timeout() -> u64 {
    180
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Cooldowns {
    pub rate_limited_secs: u64,
    pub payment_required_secs: u64,
    pub unauthorized_secs: u64,
    pub server_error_secs: u64,
    pub unreachable_secs: u64,
    pub low_balance_secs: u64,
    pub gpu_refused_secs: u64,
}

impl Default for Cooldowns {
    fn default() -> Self {
        Self {
            rate_limited_secs: 120,
            payment_required_secs: 6 * 3600,
            unauthorized_secs: 24 * 3600,
            server_error_secs: 60,
            unreachable_secs: 45,
            low_balance_secs: 1800,
            gpu_refused_secs: 900,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProfilesFile {
    pub version: u32,
    pub mode: Mode,
    pub fallback_chain: Vec<String>,
    #[serde(default)]
    pub cooldowns: Cooldowns,
    #[serde(default)]
    pub colab: ColabConfig,
    pub profiles: Vec<Profile>,
}

impl ProfilesFile {
    pub fn parse(text: &str) -> Result<Self, String> {
        let file: Self = serde_json::from_str(text).map_err(|e| format!("profiles.json inválido: {e}"))?;
        file.validate()?;
        Ok(file)
    }

    pub fn validate(&self) -> Result<(), String> {
        let mut seen = std::collections::HashSet::new();
        for p in &self.profiles {
            if !seen.insert(p.id.as_str()) {
                return Err(format!("perfil repetido: {}", p.id));
            }
        }
        for id in &self.fallback_chain {
            if !seen.contains(id.as_str()) {
                return Err(format!("fallback_chain cita um perfil que não existe: {id}"));
            }
        }
        if self.fallback_chain.is_empty() {
            return Err("fallback_chain vazia".into());
        }
        Ok(())
    }

    /// Lê o arquivo; se não existir, grava o padrão e devolve ele.
    pub fn load_or_init(path: &Path) -> Result<Self, String> {
        match std::fs::read_to_string(path) {
            Ok(text) => Self::parse(&text),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                let file = Self::parse(DEFAULT_PROFILES)?;
                file.save(path)?;
                Ok(file)
            }
            Err(e) => Err(format!("não consegui ler {}: {e}", path.display())),
        }
    }

    /// Grava via arquivo temporário + rename, para nunca deixar JSON pela metade.
    pub fn save(&self, path: &Path) -> Result<(), String> {
        if let Some(dir) = path.parent() {
            std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
        }
        let tmp = path.with_extension("json.tmp");
        let text = serde_json::to_string_pretty(self).map_err(|e| e.to_string())?;
        std::fs::write(&tmp, text).map_err(|e| e.to_string())?;
        std::fs::rename(&tmp, path).map_err(|e| e.to_string())
    }

    pub fn profile(&self, id: &str) -> Option<&Profile> {
        self.profiles.iter().find(|p| p.id == id)
    }

    /// A cadeia efetiva para o modo atual.
    pub fn chain(&self) -> Vec<&Profile> {
        self.fallback_chain
            .iter()
            .filter_map(|id| self.profile(id))
            .filter(|p| self.mode == Mode::Paid || p.free)
            .collect()
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Chaves
// ─────────────────────────────────────────────────────────────────────────────

pub type KeyFuture<'a> = Pin<Box<dyn Future<Output = Option<String>> + Send + 'a>>;

/// De onde vêm as chaves de API. No Android: Keystore via lu-native.
pub trait KeySource: Send + Sync {
    fn get<'a>(&'a self, key_ref: &'a str) -> KeyFuture<'a>;
}

/// Chaves em memória: para testes e para o primeiro boot antes do Keystore.
#[derive(Default)]
pub struct MemoryKeys(pub std::sync::RwLock<HashMap<String, String>>);

impl KeySource for MemoryKeys {
    fn get<'a>(&'a self, key_ref: &'a str) -> KeyFuture<'a> {
        let v = self.0.read().ok().and_then(|m| m.get(key_ref).cloned());
        Box::pin(async move { v })
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Estado de saúde e eventos
// ─────────────────────────────────────────────────────────────────────────────

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum FailReason {
    RateLimited,
    PaymentRequired,
    Unauthorized,
    ServerError { status: u16 },
    Unreachable { detail: String },
    ModelUnavailable { model: String },
    ContextTooLong,
    LowBalance { balance: f64 },
    /// O Colab negou a GPU (cota, entitlement ou capacidade).
    GpuRefused,
    /// Motivo informado pela interface que não se encaixa nos outros.
    Reported { detail: String },
}

impl FailReason {
    fn cooldown(&self, c: &Cooldowns, retry_after: Option<Duration>) -> Duration {
        let secs = match self {
            FailReason::RateLimited => return retry_after.unwrap_or(Duration::from_secs(c.rate_limited_secs)),
            FailReason::PaymentRequired => c.payment_required_secs,
            FailReason::Unauthorized => c.unauthorized_secs,
            FailReason::ServerError { .. } => c.server_error_secs,
            FailReason::Unreachable { .. } => c.unreachable_secs,
            FailReason::ModelUnavailable { .. } => c.server_error_secs,
            // Não é culpa do provedor: segue para o próximo sem quarentena.
            FailReason::ContextTooLong => 0,
            FailReason::LowBalance { .. } => c.low_balance_secs,
            FailReason::GpuRefused => c.gpu_refused_secs,
            FailReason::Reported { .. } => c.server_error_secs,
        };
        Duration::from_secs(secs)
    }
}

/// Por que um perfil não foi nem tentado.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum SkipReason {
    Disabled,
    CoolingDown { secs_left: u64, reason: FailReason },
    MissingKey { key_ref: String },
    ColabOff,
    NoModel,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Attempt {
    pub profile_id: String,
    pub outcome: AttemptOutcome,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum AttemptOutcome {
    Skipped { reason: SkipReason },
    Failed { reason: FailReason },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "event", rename_all = "camelCase")]
pub enum RouterEvent {
    /// A requisição foi atendida por um perfil diferente do anterior.
    Switched { from: Option<String>, to: String, attempts: Vec<Attempt> },
    ModeChanged { mode: Mode },
    CooledDown { profile_id: String, reason: FailReason, secs: u64 },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProfileStatus {
    pub id: String,
    pub label: String,
    pub free: bool,
    pub in_chain: bool,
    pub usable: bool,
    pub skip: Option<SkipReason>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum RouteError {
    /// Nenhum perfil da cadeia conseguiu atender.
    Exhausted { attempts: Vec<Attempt> },
    /// O provedor recusou a requisição em si (400/422): trocar não resolve.
    BadRequest { profile_id: String, status: u16, body: String },
    Config { detail: String },
}

impl std::fmt::Display for RouteError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            RouteError::Exhausted { attempts } => {
                write!(f, "nenhum provedor disponível ({} tentativas)", attempts.len())
            }
            RouteError::BadRequest { profile_id, status, body } => {
                write!(f, "{profile_id} recusou a requisição ({status}): {body}")
            }
            RouteError::Config { detail } => write!(f, "configuração: {detail}"),
        }
    }
}

impl std::error::Error for RouteError {}

/// O perfil escolhido, pronto para uso.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Target {
    pub profile_id: String,
    pub label: String,
    pub base_url: String,
    pub model: String,
    #[serde(skip)]
    api_key: Option<String>,
    #[serde(skip)]
    headers: HashMap<String, String>,
    #[serde(skip)]
    extra_body: Option<Value>,
    #[serde(skip)]
    timeout: Duration,
    #[serde(skip)]
    is_colab: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RoutedReply {
    pub target: Target,
    pub body: Value,
    pub attempts: Vec<Attempt>,
}

/// Resposta em streaming já aceita (status 2xx): o corpo SSE fica com quem chamou.
pub struct RoutedStream {
    pub target: Target,
    pub response: reqwest::Response,
    pub attempts: Vec<Attempt>,
}

struct Cooling {
    until: Instant,
    reason: FailReason,
}

struct ModelCache {
    model: String,
    at: Instant,
}

// ─────────────────────────────────────────────────────────────────────────────
// Roteador
// ─────────────────────────────────────────────────────────────────────────────

pub struct ProfileRouter {
    path: PathBuf,
    file: RwLock<ProfilesFile>,
    colab: ColabPower,
    keys: Arc<dyn KeySource>,
    http: reqwest::Client,
    cooling: Mutex<HashMap<String, Cooling>>,
    models: Mutex<HashMap<String, ModelCache>>,
    last_served: Mutex<Option<String>>,
    events: broadcast::Sender<RouterEvent>,
}

const MODEL_CACHE_TTL: Duration = Duration::from_secs(3600);

impl ProfileRouter {
    /// `path` é o profiles.json do usuário. A `ColabConfig` dele é aplicada
    /// ao `colab` recebido.
    pub async fn open(path: PathBuf, colab: ColabPower, keys: Arc<dyn KeySource>) -> Result<Arc<Self>, String> {
        let file = ProfilesFile::load_or_init(&path)?;
        colab.set_config(file.colab.clone()).await;
        let http = reqwest::Client::builder()
            .connect_timeout(Duration::from_secs(10))
            .build()
            .map_err(|e| e.to_string())?;
        let (events, _) = broadcast::channel(128);
        Ok(Arc::new(Self {
            path,
            file: RwLock::new(file),
            colab,
            keys,
            http,
            cooling: Mutex::new(HashMap::new()),
            models: Mutex::new(HashMap::new()),
            last_served: Mutex::new(None),
            events,
        }))
    }

    pub fn subscribe(&self) -> broadcast::Receiver<RouterEvent> {
        self.events.subscribe()
    }

    pub fn colab(&self) -> &ColabPower {
        &self.colab
    }

    pub async fn snapshot(&self) -> ProfilesFile {
        self.file.read().await.clone()
    }

    pub async fn mode(&self) -> Mode {
        self.file.read().await.mode
    }

    /// Chave de modo da barra superior: `[Pago: Colab Qwen 4]` ⇄ `[Grátis: Auto-Free]`.
    pub async fn set_mode(&self, mode: Mode) -> Result<(), String> {
        {
            let mut f = self.file.write().await;
            f.mode = mode;
            f.save(&self.path)?;
        }
        let _ = self.events.send(RouterEvent::ModeChanged { mode });
        Ok(())
    }

    /// Substitui o arquivo inteiro (tela de configurações).
    pub async fn replace(&self, file: ProfilesFile) -> Result<(), String> {
        file.validate()?;
        file.save(&self.path)?;
        self.colab.set_config(file.colab.clone()).await;
        *self.file.write().await = file;
        self.models.lock().await.clear();
        Ok(())
    }

    /// Põe `profile_id` no começo da `fallback_chain` (o "perfil ativo" da
    /// interface). Um perfil pago escolhido no modo grátis passa o modo para
    /// pago, senão ele nunca seria tentado. Tira o perfil da quarentena.
    pub async fn promote(&self, profile_id: &str) -> Result<(), String> {
        let mode_changed = {
            let mut f = self.file.write().await;
            let profile = f.profile(profile_id).cloned().ok_or_else(|| format!("perfil '{profile_id}' não existe"))?;
            f.fallback_chain.retain(|id| id != profile_id);
            f.fallback_chain.insert(0, profile_id.to_string());
            let changed = !profile.free && f.mode == Mode::Free;
            if changed {
                f.mode = Mode::Paid;
            }
            f.save(&self.path)?;
            changed.then_some(f.mode)
        };
        self.clear_cooldown(profile_id).await;
        if let Some(mode) = mode_changed {
            let _ = self.events.send(RouterEvent::ModeChanged { mode });
        }
        Ok(())
    }

    /// Falha informada de fora (a interface viu 402/429, o Colab negou a GPU
    /// ou o saldo caiu): põe o perfil em quarentena pelo tempo do motivo.
    pub async fn report_failure(&self, profile_id: &str, reason: FailReason) -> Result<(), String> {
        if self.file.read().await.profile(profile_id).is_none() {
            return Err(format!("perfil '{profile_id}' não existe"));
        }
        self.cool(profile_id, reason, None).await;
        Ok(())
    }

    /// Esvazia todas as quarentenas.
    pub async fn clear_all_cooldowns(&self) {
        self.cooling.lock().await.clear();
    }

    /// Tira um perfil da quarentena (botão "tentar de novo").
    pub async fn clear_cooldown(&self, profile_id: &str) {
        self.cooling.lock().await.remove(profile_id);
    }

    async fn cool(&self, profile_id: &str, reason: FailReason, retry_after: Option<Duration>) {
        let dur = {
            let f = self.file.read().await;
            reason.cooldown(&f.cooldowns, retry_after)
        };
        if dur.is_zero() {
            return;
        }
        self.cooling
            .lock()
            .await
            .insert(profile_id.to_string(), Cooling { until: Instant::now() + dur, reason: reason.clone() });
        let _ = self.events.send(RouterEvent::CooledDown { profile_id: profile_id.to_string(), reason, secs: dur.as_secs() });
    }

    async fn cooling_state(&self, profile_id: &str) -> Option<SkipReason> {
        let mut map = self.cooling.lock().await;
        match map.get(profile_id) {
            Some(c) if c.until > Instant::now() => Some(SkipReason::CoolingDown {
                secs_left: (c.until - Instant::now()).as_secs(),
                reason: c.reason.clone(),
            }),
            Some(_) => {
                map.remove(profile_id);
                None
            }
            None => None,
        }
    }

    /// Decide se um perfil pode ser usado agora e monta o [`Target`].
    async fn prepare(&self, p: &Profile, min_cu: f64) -> Result<Target, SkipReason> {
        if let Some(skip) = self.cooling_state(&p.id).await {
            return Err(skip);
        }

        let (base_url, model) = match p.kind {
            ProfileKind::Colab => {
                if let Some(u) = self.colab.last_usage().await {
                    if u.balance < min_cu {
                        let reason = FailReason::LowBalance { balance: u.balance };
                        self.cool(&p.id, reason.clone(), None).await;
                        return Err(SkipReason::CoolingDown { secs_left: 0, reason });
                    }
                }
                let base = self.colab.ready_base_url().await.ok_or(SkipReason::ColabOff)?;
                let model = self.colab.ready_model().await.ok_or(SkipReason::ColabOff)?;
                (base, model)
            }
            ProfileKind::OpenaiCompatible => {
                if p.base_url.trim().is_empty() {
                    return Err(SkipReason::Disabled);
                }
                (p.base_url.trim_end_matches('/').to_string(), String::new())
            }
        };

        let api_key = match &p.key_ref {
            Some(r) => Some(self.keys.get(r).await.ok_or_else(|| SkipReason::MissingKey { key_ref: r.clone() })?),
            None => None,
        };

        let model = if !model.is_empty() {
            model
        } else if p.model.is_empty() || p.model == "auto" {
            self.resolve_auto_model(p, &base_url, api_key.as_deref()).await.ok_or(SkipReason::NoModel)?
        } else {
            p.model.clone()
        };

        Ok(Target {
            profile_id: p.id.clone(),
            label: p.label.clone(),
            base_url,
            model,
            api_key,
            headers: p.headers.clone(),
            extra_body: p.extra_body.clone(),
            timeout: Duration::from_secs(p.timeout_secs.max(10)),
            is_colab: p.kind == ProfileKind::Colab,
        })
    }

    /// `model = "auto"`: lê `GET {base}/models` e escolhe pelo `prefer`.
    async fn resolve_auto_model(&self, p: &Profile, base: &str, key: Option<&str>) -> Option<String> {
        if let Some(c) = self.models.lock().await.get(&p.id) {
            if c.at.elapsed() < MODEL_CACHE_TTL {
                return Some(c.model.clone());
            }
        }
        let mut req = self.http.get(format!("{base}/models")).timeout(Duration::from_secs(20));
        if let Some(k) = key {
            req = req.bearer_auth(k);
        }
        let body: Value = req.send().await.ok()?.error_for_status().ok()?.json().await.ok()?;
        let ids: Vec<String> = body["data"]
            .as_array()?
            .iter()
            .filter_map(|m| m["id"].as_str().map(str::to_string))
            .collect();
        let picked = pick_model(&ids, &p.prefer, p.require_suffix.as_deref())?;
        self.models
            .lock()
            .await
            .insert(p.id.clone(), ModelCache { model: picked.clone(), at: Instant::now() });
        Some(picked)
    }

    /// O que a barra superior mostra para cada perfil.
    pub async fn status(&self) -> Vec<ProfileStatus> {
        let file = self.file.read().await.clone();
        let chain_ids: Vec<String> = file.chain().iter().map(|p| p.id.clone()).collect();
        let mut out = Vec::new();
        for p in &file.profiles {
            let res = self.prepare(p, file.colab.min_compute_units).await;
            out.push(ProfileStatus {
                id: p.id.clone(),
                label: p.label.clone(),
                free: p.free,
                in_chain: chain_ids.contains(&p.id),
                usable: res.is_ok(),
                skip: res.err(),
            });
        }
        out
    }

    /// O primeiro perfil utilizável agora, sem enviar nada.
    pub async fn active_target(&self) -> Result<Target, RouteError> {
        let file = self.file.read().await.clone();
        let mut attempts = Vec::new();
        for p in file.chain() {
            match self.prepare(p, file.colab.min_compute_units).await {
                Ok(t) => return Ok(t),
                Err(reason) => attempts.push(Attempt { profile_id: p.id.clone(), outcome: AttemptOutcome::Skipped { reason } }),
            }
        }
        Err(RouteError::Exhausted { attempts })
    }

    fn build_body(t: &Target, messages: &[Value], params: &Value, stream: bool) -> Value {
        let mut body = json!({});
        if let Some(extra) = t.extra_body.as_ref().and_then(Value::as_object) {
            for (k, v) in extra {
                body[k] = v.clone();
            }
        }
        if let Some(obj) = params.as_object() {
            for (k, v) in obj {
                if k != "model" && k != "messages" && k != "stream" {
                    body[k] = v.clone();
                }
            }
        }
        body["model"] = json!(t.model);
        body["messages"] = Value::Array(messages.to_vec());
        body["stream"] = json!(stream);
        body
    }

    fn request(&self, t: &Target, body: &Value, stream: bool) -> reqwest::RequestBuilder {
        let mut req = self.http.post(format!("{}/chat/completions", t.base_url)).json(body);
        // Num stream o tempo total não tem teto; só a conexão e o 1º byte.
        if !stream {
            req = req.timeout(t.timeout);
        }
        if let Some(k) = &t.api_key {
            req = req.bearer_auth(k);
        }
        for (k, v) in &t.headers {
            req = req.header(k, v);
        }
        req
    }

    /// Classifica uma resposta que não foi 2xx. `Ok(..)` = vale tentar o próximo.
    async fn classify(&self, t: &Target, resp: reqwest::Response) -> Result<(FailReason, Option<Duration>), RouteError> {
        let status = resp.status().as_u16();
        let retry_after = resp
            .headers()
            .get(reqwest::header::RETRY_AFTER)
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.trim().parse::<u64>().ok())
            .map(Duration::from_secs);
        let body = resp.text().await.unwrap_or_default();
        let lower = body.to_lowercase();
        let reason = match status {
            402 => FailReason::PaymentRequired,
            429 => FailReason::RateLimited,
            401 | 403 => FailReason::Unauthorized,
            404 => FailReason::ModelUnavailable { model: t.model.clone() },
            413 => FailReason::ContextTooLong,
            400 | 422 if lower.contains("context") && (lower.contains("length") || lower.contains("too long")) => {
                FailReason::ContextTooLong
            }
            400 | 422 if lower.contains("model") && (lower.contains("not found") || lower.contains("does not exist") || lower.contains("unavailable")) => {
                FailReason::ModelUnavailable { model: t.model.clone() }
            }
            // Saldo/crédito esgotado com outro status (INSUFFICIENT_CU e afins).
            _ if lower.contains("insufficient_cu") || lower.contains("insufficient_quota") || lower.contains("insufficient credits") || lower.contains("insufficient balance") => {
                FailReason::PaymentRequired
            }
            // Alguns provedores grátis devolvem 400 com "quota"/"rate" no corpo.
            400 if lower.contains("quota") || lower.contains("rate limit") => FailReason::RateLimited,
            s if s >= 500 => FailReason::ServerError { status: s },
            s => {
                let mut b = body;
                b.truncate(600);
                return Err(RouteError::BadRequest { profile_id: t.profile_id.clone(), status: s, body: b });
            }
        };
        if matches!(reason, FailReason::ModelUnavailable { .. }) {
            self.models.lock().await.remove(&t.profile_id);
        }
        Ok((reason, retry_after))
    }

    async fn note_served(&self, t: &Target, attempts: &[Attempt]) {
        if t.is_colab {
            self.colab.touch_traffic().await;
        }
        let mut last = self.last_served.lock().await;
        if last.as_deref() != Some(t.profile_id.as_str()) {
            let _ = self.events.send(RouterEvent::Switched {
                from: last.clone(),
                to: t.profile_id.clone(),
                attempts: attempts.to_vec(),
            });
            *last = Some(t.profile_id.clone());
        }
    }

    /// Percorre a cadeia e chama `send` em cada perfil utilizável até um
    /// responder 2xx. Reúne as tentativas para a interface.
    async fn route<F, Fut>(&self, mut send: F) -> Result<(Target, reqwest::Response, Vec<Attempt>), RouteError>
    where
        F: FnMut(Target) -> Fut,
        Fut: Future<Output = Result<reqwest::Response, reqwest::Error>>,
    {
        let file = self.file.read().await.clone();
        let mut attempts = Vec::new();
        for p in file.chain() {
            let target = match self.prepare(p, file.colab.min_compute_units).await {
                Ok(t) => t,
                Err(reason) => {
                    attempts.push(Attempt { profile_id: p.id.clone(), outcome: AttemptOutcome::Skipped { reason } });
                    continue;
                }
            };
            match send(target.clone()).await {
                Ok(resp) if resp.status().is_success() => {
                    self.note_served(&target, &attempts).await;
                    return Ok((target, resp, attempts));
                }
                Ok(resp) => {
                    let (reason, retry_after) = self.classify(&target, resp).await?;
                    self.cool(&p.id, reason.clone(), retry_after).await;
                    attempts.push(Attempt { profile_id: p.id.clone(), outcome: AttemptOutcome::Failed { reason } });
                }
                Err(e) => {
                    let reason = FailReason::Unreachable { detail: e.to_string() };
                    self.cool(&p.id, reason.clone(), None).await;
                    attempts.push(Attempt { profile_id: p.id.clone(), outcome: AttemptOutcome::Failed { reason } });
                }
            }
        }
        Err(RouteError::Exhausted { attempts })
    }

    /// Chat sem streaming, com failover. `params` aceita `temperature`,
    /// `max_tokens`, `tools` etc.; `model`, `messages` e `stream` são do roteador.
    pub async fn chat(&self, messages: &[Value], params: &Value) -> Result<RoutedReply, RouteError> {
        let (target, resp, attempts) = self
            .route(|t| {
                let body = Self::build_body(&t, messages, params, false);
                self.request(&t, &body, false).send()
            })
            .await?;
        let body: Value = resp
            .json()
            .await
            .map_err(|e| RouteError::Config { detail: format!("resposta não é JSON de {}: {e}", target.profile_id) })?;
        Ok(RoutedReply { target, body, attempts })
    }

    /// Chat em streaming. O failover acontece até o status HTTP; depois que um
    /// provedor aceitou, o fluxo SSE é dele até o fim.
    pub async fn chat_stream(&self, messages: &[Value], params: &Value) -> Result<RoutedStream, RouteError> {
        let (target, response, attempts) = self
            .route(|t| {
                let body = Self::build_body(&t, messages, params, true);
                self.request(&t, &body, true).send()
            })
            .await?;
        Ok(RoutedStream { target, response, attempts })
    }
}

/// Escolhe um id da lista `/models`: o primeiro trecho de `prefer` que
/// aparece em algum id ganha; empate fica com o id mais longo (normalmente a
/// variante "instruct"/maior). Sem `prefer`, o primeiro id da lista.
pub fn pick_model(ids: &[String], prefer: &[String], require_suffix: Option<&str>) -> Option<String> {
    let ok: Vec<&String> = ids
        .iter()
        .filter(|id| require_suffix.map_or(true, |s| id.ends_with(s)))
        .filter(|id| {
            let l = id.to_lowercase();
            !(l.contains("embed") || l.contains("whisper") || l.contains("tts") || l.contains("guard"))
        })
        .collect();
    for want in prefer {
        let w = want.to_lowercase();
        if let Some(best) = ok.iter().filter(|id| id.to_lowercase().contains(&w)).max_by_key(|id| id.len()) {
            return Some((*best).clone());
        }
    }
    ok.first().map(|s| (*s).clone())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_file_is_valid_and_ordered() {
        let f = ProfilesFile::parse(DEFAULT_PROFILES).unwrap();
        let paid: Vec<&str> = f.chain().iter().map(|p| p.id.as_str()).collect();
        assert_eq!(paid, ["colab", "kaggle", "openrouter-free", "groq", "cerebras"]);
        let mut free = f.clone();
        free.mode = Mode::Free;
        let ids: Vec<&str> = free.chain().iter().map(|p| p.id.as_str()).collect();
        assert_eq!(ids, ["kaggle", "openrouter-free", "groq", "cerebras"]);
        assert_eq!(f.colab.min_compute_units, 0.5);
    }

    #[test]
    fn chain_with_unknown_profile_is_rejected() {
        let mut f = ProfilesFile::parse(DEFAULT_PROFILES).unwrap();
        f.fallback_chain.push("nada".into());
        assert!(f.validate().is_err());
    }

    #[test]
    fn auto_model_prefers_in_order_and_respects_suffix() {
        let ids: Vec<String> = ["meta-llama/llama-4:free", "qwen/qwen4-35b-a3b:free", "qwen/qwen4-35b-a3b", "x/embed:free"]
            .iter()
            .map(|s| s.to_string())
            .collect();
        let prefer = vec!["qwen4".to_string(), "llama".to_string()];
        assert_eq!(pick_model(&ids, &prefer, Some(":free")).as_deref(), Some("qwen/qwen4-35b-a3b:free"));
        assert_eq!(pick_model(&ids, &["mistral".into()], Some(":free")).as_deref(), Some("meta-llama/llama-4:free"));
    }

    #[test]
    fn body_keeps_history_and_router_owns_model() {
        let t = Target {
            profile_id: "groq".into(),
            label: "Groq".into(),
            base_url: "https://x/v1".into(),
            model: "qwen-x".into(),
            api_key: None,
            headers: HashMap::new(),
            extra_body: Some(json!({"top_p": 0.9})),
            timeout: Duration::from_secs(10),
            is_colab: false,
        };
        let history = vec![json!({"role":"system","content":"s"}), json!({"role":"user","content":"oi"})];
        let b = ProfileRouter::build_body(&t, &history, &json!({"model":"other","temperature":0.2}), true);
        assert_eq!(b["model"], "qwen-x");
        assert_eq!(b["messages"].as_array().unwrap().len(), 2);
        assert_eq!(b["temperature"], 0.2);
        assert_eq!(b["top_p"], 0.9);
        assert_eq!(b["stream"], true);
    }

    #[test]
    fn rate_limit_uses_retry_after() {
        let c = Cooldowns::default();
        assert_eq!(FailReason::RateLimited.cooldown(&c, Some(Duration::from_secs(7))).as_secs(), 7);
        assert_eq!(FailReason::PaymentRequired.cooldown(&c, None).as_secs(), 6 * 3600);
        assert!(FailReason::ContextTooLong.cooldown(&c, None).is_zero());
    }
}
