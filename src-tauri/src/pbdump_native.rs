//! Trecompi Studio: o extrator nativo `pbdump`, sem PRoot.
//!
//! `pbdump.cpp` é compilado com o NDK como executável PIE e empacotado como
//! `jniLibs/arm64-v8a/libpbdump.so`. Com `useLegacyPackaging = true` o
//! instalador do Android o extrai para `nativeLibraryDir` com permissão de
//! execução, o único lugar do app em que `execve` é permitido em qualquer
//! versão do Android. Por isso ele roda direto, sem passar pelo Debian:
//! nenhuma inicialização do PRoot e nenhuma dependência do rootfs.
//!
//! Caminhos de entrada podem ser do Android (`/sdcard/...`,
//! `/storage/emulated/0/...`) ou do Debian (`/workspace/...`): um caminho que
//! não existe no Android mas existe dentro do rootfs é traduzido.
//!
//! Linha de comando: `libpbdump.so <Application.cci> <pasta de saída> [extras...]`.
//! A ordem vem de um modelo com `{input}` e `{out}` ([`DEFAULT_CCI_ARGV`]);
//! quem chama pode passar outro modelo ou só argumentos extras.

use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tokio::process::Command;

use crate::proot_bridge::{guard_output, RootfsExec, GUEST_LOG_DIR};

/// Nome do binário dentro de `nativeLibraryDir`.
pub const LIB_NAME: &str = "libpbdump.so";

/// `libpbdump.so <entrada> <saída>`.
pub const DEFAULT_CCI_ARGV: [&str; 2] = ["{input}", "{out}"];

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PbdumpResult {
    pub stdout: String,
    pub stderr: String,
    pub exit_code: i32,
    pub timed_out: bool,
    pub truncated: bool,
    /// Log completo quando o Output Guard cortou (caminho do Android).
    pub log_path: Option<String>,
    /// Pasta de saída real, quando a chamada foi uma extração.
    pub out_dir: Option<String>,
    /// Arquivos que apareceram na pasta de saída (até 200).
    pub produced: Vec<String>,
}

pub struct Pbdump {
    bin: PathBuf,
    /// Para traduzir caminhos `/workspace/...` e gravar logs.
    rootfs: Option<RootfsExec>,
    /// Onde gravar logs quando o rootfs ainda não existe (`cacheDir`).
    fallback_log_dir: PathBuf,
}

impl Pbdump {
    pub fn new(native_lib_dir: &Path, rootfs: Option<RootfsExec>, fallback_log_dir: PathBuf) -> Self {
        Self { bin: native_lib_dir.join(LIB_NAME), rootfs, fallback_log_dir }
    }

    pub fn available(&self) -> bool {
        self.bin.is_file()
    }

    pub fn binary(&self) -> &Path {
        &self.bin
    }

    /// Caminho no Android para `p`: como veio, se existir; senão o mesmo
    /// caminho dentro do rootfs, se existir lá.
    pub fn resolve_existing(&self, p: &str) -> Option<PathBuf> {
        let direct = PathBuf::from(p);
        if direct.exists() {
            return Some(direct);
        }
        let inner = self.rootfs.as_ref()?.host_path(p);
        inner.exists().then_some(inner)
    }

    /// Caminho de saída no Android. `/workspace/...` e outros caminhos do
    /// Debian vão para dentro do rootfs; o resto fica como está.
    pub fn resolve_output(&self, p: &str) -> PathBuf {
        let guestish = ["/workspace", "/root", "/opt", "/tmp"].iter().any(|g| p == *g || p.starts_with(&format!("{g}/")));
        match (&self.rootfs, guestish) {
            (Some(r), true) => r.host_path(p),
            _ => PathBuf::from(p),
        }
    }

    fn log_dirs(&self) -> (PathBuf, String) {
        match &self.rootfs {
            Some(r) if r.extracted_version().is_some() => (r.host_path(GUEST_LOG_DIR), GUEST_LOG_DIR.to_string()),
            _ => {
                let d = self.fallback_log_dir.join("pbdump-logs");
                let s = d.to_string_lossy().into_owned();
                (d, s)
            }
        }
    }

    /// Roda `libpbdump.so <args...>` com `cwd` (caminho do Android).
    pub async fn run(&self, args: &[String], cwd: Option<&Path>, timeout: Duration) -> Result<PbdumpResult, String> {
        if !self.available() {
            return Err(format!("{} não está no APK ({})", LIB_NAME, self.bin.display()));
        }
        let mut cmd = Command::new(&self.bin);
        cmd.args(args);
        if let Some(d) = cwd {
            cmd.current_dir(d);
        }
        cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).kill_on_drop(true);
        let child = cmd.spawn().map_err(|e| format!("não foi possível executar {}: {e}", self.bin.display()))?;

        let (out, timed_out) = match tokio::time::timeout(timeout, child.wait_with_output()).await {
            Ok(r) => (r.map_err(|e| e.to_string())?, false),
            // kill_on_drop encerra o processo quando o futuro é descartado.
            Err(_) => {
                return Ok(PbdumpResult {
                    stdout: String::new(),
                    stderr: format!("pbdump: tempo esgotado após {} s", timeout.as_secs()),
                    exit_code: -1,
                    timed_out: true,
                    truncated: false,
                    log_path: None,
                    out_dir: None,
                    produced: Vec::new(),
                });
            }
        };
        let stdout = String::from_utf8_lossy(&out.stdout).into_owned();
        let stderr = String::from_utf8_lossy(&out.stderr).into_owned();
        let (log_host, log_shown) = self.log_dirs();
        let line = format!("{} {}", LIB_NAME, args.join(" "));
        let g = guard_output(&stdout, &stderr, &line, Some("pbdump"), &log_host, &log_shown);
        Ok(PbdumpResult {
            stdout: g.stdout,
            stderr: g.stderr,
            exit_code: out.status.code().unwrap_or(-1),
            timed_out,
            truncated: g.truncated,
            log_path: g.log_path,
            out_dir: None,
            produced: Vec::new(),
        })
    }

    /// Extrai um `Application.cci`. `argv` é o modelo de argumentos com
    /// `{input}` e `{out}`; `None` usa [`DEFAULT_CCI_ARGV`].
    pub async fn extract_cci(
        &self,
        input: &str,
        out_dir: &str,
        argv: Option<Vec<String>>,
        extra_args: Vec<String>,
        timeout: Duration,
    ) -> Result<PbdumpResult, String> {
        let input_path = self.resolve_existing(input).ok_or_else(|| format!("arquivo não encontrado: {input}"))?;
        if !input_path.is_file() {
            return Err(format!("não é um arquivo: {}", input_path.display()));
        }
        let out_path = self.resolve_output(out_dir);
        std::fs::create_dir_all(&out_path).map_err(|e| format!("não foi possível criar {}: {e}", out_path.display()))?;

        let template: Vec<String> = argv.unwrap_or_else(|| DEFAULT_CCI_ARGV.iter().map(|s| s.to_string()).collect());
        if !template.iter().any(|a| a.contains("{input}")) {
            return Err("o modelo de argumentos precisa conter {input}".into());
        }
        let input_s = input_path.to_string_lossy();
        let out_s = out_path.to_string_lossy();
        let mut args: Vec<String> = template.iter().map(|a| a.replace("{input}", &input_s).replace("{out}", &out_s)).collect();
        args.extend(extra_args);

        let mut r = self.run(&args, Some(&out_path), timeout).await?;
        r.out_dir = Some(out_s.into_owned());
        r.produced = list_files(&out_path, 200);
        Ok(r)
    }
}

/// Até `max` arquivos sob `dir`, relativos a ele, em ordem.
fn list_files(dir: &Path, max: usize) -> Vec<String> {
    let mut out = Vec::new();
    let mut stack = vec![dir.to_path_buf()];
    while let Some(d) = stack.pop() {
        let Ok(rd) = std::fs::read_dir(&d) else { continue };
        for e in rd.flatten() {
            let p = e.path();
            if p.is_dir() {
                stack.push(p);
            } else if let Ok(rel) = p.strip_prefix(dir) {
                out.push(rel.to_string_lossy().into_owned());
                if out.len() >= max {
                    out.sort();
                    return out;
                }
            }
        }
    }
    out.sort();
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tool(dir: &Path) -> Pbdump {
        let rootfs = RootfsExec {
            proot: dir.join("libproot.so"),
            loader: None,
            rootfs: dir.join("rootfs"),
            workspace: dir.join("workspace"),
            proot_tmp: dir.join("tmp"),
            same_path_binds: Vec::new(),
        };
        Pbdump::new(dir, Some(rootfs), dir.join("cache"))
    }

    #[test]
    fn guest_paths_map_into_the_rootfs() {
        let dir = std::env::temp_dir().join(format!("pbdump-map-{}", std::process::id()));
        std::fs::create_dir_all(dir.join("workspace")).unwrap();
        std::fs::write(dir.join("workspace/Application.cci"), b"x").unwrap();
        let t = tool(&dir);
        assert_eq!(t.resolve_existing("/workspace/Application.cci").unwrap(), dir.join("workspace/Application.cci"));
        assert_eq!(t.resolve_output("/workspace/out"), dir.join("workspace/out"));
        assert_eq!(t.resolve_output("/opt/out"), dir.join("rootfs/opt/out"));
        assert_eq!(t.resolve_output("/sdcard/out"), PathBuf::from("/sdcard/out"));
        let _ = std::fs::remove_dir_all(dir);
    }

    #[tokio::test]
    async fn runs_the_binary_and_fills_the_template() {
        // Um "pbdump" de mentira: copia a entrada para <saída>/dump.bin.
        let dir = std::env::temp_dir().join(format!("pbdump-run-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let bin = dir.join(LIB_NAME);
        std::fs::write(&bin, "#!/bin/sh\ncp \"$1\" \"$2/dump.bin\" && echo ok\n").unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&bin, std::fs::Permissions::from_mode(0o755)).unwrap();
        }
        let input = dir.join("Application.cci");
        std::fs::write(&input, b"cci").unwrap();
        let t = tool(&dir);
        let out = dir.join("out");
        let r = t
            .extract_cci(input.to_str().unwrap(), out.to_str().unwrap(), None, Vec::new(), Duration::from_secs(10))
            .await
            .unwrap();
        assert_eq!(r.exit_code, 0);
        assert_eq!(r.stdout.trim(), "ok");
        assert_eq!(r.produced, vec!["dump.bin".to_string()]);
        let _ = std::fs::remove_dir_all(dir);
    }
}
