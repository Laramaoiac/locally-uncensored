//! Trecompi Studio: terminal interativo no Debian embarcado.
//!
//! O desenho do pyxtermjs (o xterm.js na tela, um shell num pseudo-terminal
//! do outro lado), sem servidor: a tela fala com o processo pelo IPC do app,
//! então nenhuma porta é aberta no celular, onde qualquer outro app poderia
//! se conectar a um terminal em 127.0.0.1.
//!
//! Cada sessão é um `bash -l` dentro do PRoot, no lado escravo de um pty
//! (`openpty`), com o mesmo teto de RAM dos comandos do agente (ram_guard.rs).
//! O shell abre na pasta pedida quando ela existe no Debian, senão em
//! `/workspace`.
//!
//! Sem dependência do Tauri; os comandos ficam em commands/trecompi.rs.

use std::collections::HashMap;
use std::fs::File;
use std::io::{Read, Write};
use std::os::fd::{AsRawFd, FromRawFd};
use std::process::Stdio;
use std::sync::{Arc, Mutex};

use crate::proot_bridge::{RootfsExec, GUEST_WORKSPACE};
use crate::ram_guard;

/// Sessões abertas ao mesmo tempo. Cada uma é um PRoot com um bash.
pub const MAX_SESSIONS: usize = 4;

/// O que uma sessão manda para a tela.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum TermEvent {
    /// Bytes do terminal, como saíram (UTF-8 pode vir cortado entre dois).
    Output(Vec<u8>),
    /// O shell terminou. `note` explica quando foi o vigia de RAM.
    Exit { code: Option<i32>, note: Option<String> },
}

struct Session {
    /// O lado mestre do pty: escrever é digitar, o ioctl muda o tamanho.
    master: File,
    /// O shell chama `setsid`, então o pid dele é o grupo inteiro.
    pid: i32,
}

pub struct Terminals {
    exec: RootfsExec,
    sessions: Arc<Mutex<HashMap<String, Session>>>,
}

impl Terminals {
    pub fn new(exec: RootfsExec) -> Self {
        Self { exec, sessions: Arc::new(Mutex::new(HashMap::new())) }
    }

    /// Abre a sessão `id` com `cols` x `rows`. Os eventos chegam por `emit`,
    /// de outra thread, até o `Exit`.
    pub fn open<F>(&self, id: String, cols: u16, rows: u16, cwd: Option<&str>, emit: F) -> Result<(), String>
    where
        F: Fn(TermEvent) + Send + Sync + 'static,
    {
        if !self.exec.ready() {
            return Err("O Linux embarcado ainda não está pronto (extração do rootfs não concluída).".into());
        }
        if let Some(why) = self.exec.blocked() {
            return Err(format!("O Linux embarcado está ocupado: {why}."));
        }
        {
            let sessions = self.sessions.lock().map_err(|_| "sessões indisponíveis".to_string())?;
            if sessions.contains_key(&id) {
                return Err(format!("o terminal {id} já está aberto"));
            }
            if sessions.len() >= MAX_SESSIONS {
                return Err(format!("já há {MAX_SESSIONS} terminais abertos; feche um antes"));
            }
        }
        let (master, slave) = open_pty(cols, rows)?;
        let cwd = self.resolve_cwd(cwd);
        let env = [("TERM", "xterm-256color"), ("COLORTERM", "truecolor")];
        let (mut cmd, budget) = self.exec.command_limited(&["/bin/bash", "-l"], &env, &cwd);
        let out = slave.try_clone().map_err(|e| format!("pty: {e}"))?;
        let err = slave.try_clone().map_err(|e| format!("pty: {e}"))?;
        cmd.stdin(Stdio::from(slave)).stdout(Stdio::from(out)).stderr(Stdio::from(err));
        // SAFETY: só chamadas de sistema no filho, sem alocar. O shell vira
        // líder de sessão e o pty passa a ser o terminal de controle dele, o
        // que liga Ctrl+C, Ctrl+Z e o job control.
        unsafe {
            cmd.pre_exec(|| {
                if libc::setsid() == -1 {
                    return Err(std::io::Error::last_os_error());
                }
                if libc::ioctl(0, libc::TIOCSCTTY as _, 0) == -1 {
                    return Err(std::io::Error::last_os_error());
                }
                Ok(())
            });
        }
        let mut child = cmd.spawn().map_err(|e| format!("não foi possível iniciar o PRoot: {e}"))?;
        // O `cmd` ainda guarda as três cópias do escravo: sem soltá-las, a
        // leitura do mestre nunca chega ao fim quando o shell sai.
        drop(cmd);
        let pid = child.id().map(|p| p as i32).ok_or("o shell saiu antes de começar")?;
        let reader = master.try_clone().map_err(|e| format!("pty: {e}"))?;
        self.sessions
            .lock()
            .map_err(|_| "sessões indisponíveis".to_string())?
            .insert(id.clone(), Session { master, pid });

        let emit = Arc::new(emit);
        let pump = {
            let emit = emit.clone();
            std::thread::spawn(move || pump_output(reader, &*emit))
        };
        let sessions = self.sessions.clone();
        tokio::spawn(async move {
            let watch = ram_guard::watch(budget, Some(pid as u32));
            let (code, note) = tokio::select! {
                s = child.wait() => (s.ok().and_then(|s| s.code()), None),
                b = watch => {
                    kill_group(pid);
                    let _ = child.wait().await;
                    (None, Some(format!("{}. Feche outros apps e tente de novo, ou rode no Colab.", b.message())))
                }
            };
            // Um processo deixado em segundo plano pode segurar o pty: o
            // grupo sai junto com o shell.
            kill_group(pid);
            if let Ok(mut s) = sessions.lock() {
                if s.get(&id).is_some_and(|x| x.pid == pid) {
                    s.remove(&id);
                }
            }
            let _ = tokio::task::spawn_blocking(move || pump.join()).await;
            emit(TermEvent::Exit { code, note });
        });
        Ok(())
    }

    /// O que foi digitado (ou colado) na sessão `id`.
    pub fn write(&self, id: &str, data: &[u8]) -> Result<(), String> {
        let sessions = self.sessions.lock().map_err(|_| "sessões indisponíveis".to_string())?;
        let s = sessions.get(id).ok_or_else(|| format!("o terminal {id} não está aberto"))?;
        (&s.master).write_all(data).map_err(|e| format!("terminal: {e}"))
    }

    /// Novo tamanho da janela; o shell recebe SIGWINCH.
    pub fn resize(&self, id: &str, cols: u16, rows: u16) -> Result<(), String> {
        let sessions = self.sessions.lock().map_err(|_| "sessões indisponíveis".to_string())?;
        let s = sessions.get(id).ok_or_else(|| format!("o terminal {id} não está aberto"))?;
        set_size(s.master.as_raw_fd(), cols, rows)
    }

    /// Fecha a sessão `id`. `true` se ela estava aberta; o `Exit` ainda chega.
    pub fn close(&self, id: &str) -> bool {
        let pid = self.sessions.lock().ok().and_then(|s| s.get(id).map(|x| x.pid));
        match pid {
            Some(pid) => {
                kill_group(pid);
                true
            }
            None => false,
        }
    }

    pub fn open_ids(&self) -> Vec<String> {
        self.sessions.lock().map(|s| s.keys().cloned().collect()).unwrap_or_default()
    }

    fn resolve_cwd(&self, wanted: Option<&str>) -> String {
        match wanted.map(str::trim).filter(|w| w.starts_with('/')) {
            Some(w) if self.exec.host_path(w).is_dir() => w.to_string(),
            _ => GUEST_WORKSPACE.to_string(),
        }
    }
}

/// Lê o mestre até o shell (e quem herdou o pty) sair. No Linux a leitura
/// termina em EIO, não em zero, quando o último escravo fecha.
fn pump_output(mut master: File, emit: &(dyn Fn(TermEvent) + Send + Sync)) {
    let mut buf = vec![0u8; 16 * 1024];
    loop {
        match master.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => emit(TermEvent::Output(buf[..n].to_vec())),
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => break,
        }
    }
}

fn open_pty(cols: u16, rows: u16) -> Result<(File, File), String> {
    let size = winsize(cols, rows);
    let (mut master, mut slave) = (-1, -1);
    // SAFETY: openpty escreve os dois descritores; nome e termios ficam nulos.
    let rc = unsafe { libc::openpty(&mut master, &mut slave, std::ptr::null_mut(), std::ptr::null(), &size) };
    if rc != 0 {
        return Err(format!("não foi possível abrir um pty: {}", std::io::Error::last_os_error()));
    }
    // SAFETY: descritores novos, de posse só daqui.
    let (master, slave) = unsafe { (File::from_raw_fd(master), File::from_raw_fd(slave)) };
    for f in [&master, &slave] {
        // SAFETY: fcntl num descritor válido; o filho herda só o que o Stdio passar.
        unsafe { libc::fcntl(f.as_raw_fd(), libc::F_SETFD, libc::FD_CLOEXEC) };
    }
    Ok((master, slave))
}

fn set_size(fd: i32, cols: u16, rows: u16) -> Result<(), String> {
    let size = winsize(cols, rows);
    // SAFETY: TIOCSWINSZ lê uma winsize válida.
    if unsafe { libc::ioctl(fd, libc::TIOCSWINSZ as _, &size) } == -1 {
        return Err(format!("terminal: {}", std::io::Error::last_os_error()));
    }
    Ok(())
}

fn winsize(cols: u16, rows: u16) -> libc::winsize {
    libc::winsize { ws_row: rows.clamp(2, 500), ws_col: cols.clamp(10, 500), ws_xpixel: 0, ws_ypixel: 0 }
}

fn kill_group(pid: i32) {
    if pid > 0 {
        // SAFETY: sinal para o grupo do shell; um grupo que já saiu dá ESRCH.
        unsafe {
            libc::kill(-pid, libc::SIGHUP);
            libc::kill(-pid, libc::SIGKILL);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;
    use std::time::Duration;

    #[tokio::test]
    async fn a_session_echoes_what_is_typed_and_reports_the_exit() {
        let (terms, dir) = fake_terminals("echo");
        let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel();
        terms
            .open("t1".into(), 80, 24, None, move |e| {
                let _ = tx.send(e);
            })
            .unwrap();
        assert!(terms.open("t1".into(), 80, 24, None, |_| {}).is_err());
        terms.resize("t1", 100, 30).unwrap();
        terms.write("t1", b"stty size; echo fim-$((40+2)); exit 3\n").unwrap();

        let mut out = Vec::new();
        let exit = loop {
            match tokio::time::timeout(Duration::from_secs(20), rx.recv()).await.expect("sem saída").expect("canal") {
                TermEvent::Output(b) => out.extend(b),
                TermEvent::Exit { code, .. } => break code,
            }
        };
        let text = String::from_utf8_lossy(&out);
        assert!(text.contains("30 100"), "{text}");
        assert!(text.contains("fim-42"), "{text}");
        assert_eq!(exit, Some(3));
        assert!(terms.open_ids().is_empty());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[tokio::test]
    async fn closing_ends_the_shell() {
        let (terms, dir) = fake_terminals("close");
        let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel();
        terms
            .open("t2".into(), 80, 24, None, move |e| {
                let _ = tx.send(e);
            })
            .unwrap();
        assert!(terms.close("t2"));
        let exited = tokio::time::timeout(Duration::from_secs(20), async {
            while let Some(e) = rx.recv().await {
                if matches!(e, TermEvent::Exit { .. }) {
                    return true;
                }
            }
            false
        })
        .await
        .expect("o shell não saiu");
        assert!(exited);
        assert!(!terms.close("t2"));
        assert!(terms.write("t2", b"x").is_err());
        let _ = std::fs::remove_dir_all(dir);
    }

    /// Um "proot" que pula as opções até `-w` e as variáveis do `env -i`, e
    /// roda o resto no próprio sistema.
    fn fake_terminals(tag: &str) -> (Terminals, PathBuf) {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("trecompi-term-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("rootfs/usr/bin")).unwrap();
        std::fs::write(dir.join("rootfs/usr/bin/env"), b"").unwrap();
        std::fs::write(dir.join("rootfs.version"), b"test").unwrap();
        let proot = dir.join("libproot.so");
        std::fs::write(
            &proot,
            "#!/bin/sh\nwhile [ $# -gt 0 ]; do case \"$1\" in -w) shift 2; break;; *) shift;; esac; done\nexec \"$@\"\n",
        )
        .unwrap();
        std::fs::set_permissions(&proot, std::fs::Permissions::from_mode(0o755)).unwrap();
        let exec = RootfsExec {
            proot,
            loader: None,
            rootfs: dir.join("rootfs"),
            workspace: dir.join("workspace"),
            proot_tmp: dir.join("tmp"),
            same_path_binds: Vec::new(),
        };
        (Terminals::new(exec), dir)
    }
}
