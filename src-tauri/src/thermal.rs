//! Trecompi Studio: o calor do celular, como o Android o informa.
//!
//! Um app não consegue ler os sensores em `/sys`; o que ele tem é o estado
//! térmico da NDK (`AThermal_getCurrentThermalStatus`, Android 11 em diante):
//! 0 normal, 1 morno, 2 quente, 3 muito quente, 4 a 6 emergência. O motor da
//! Mesa roda no Linux local e também não o vê, então enquanto ele trabalha o
//! app grava o número num arquivo de `/workspace`.

use std::path::PathBuf;
use std::time::Duration;

/// Onde o motor procura (`ARQ_CALOR` em `esforco.py`).
pub const GUEST_FILE: &str = "/workspace/.trecompi/calor";
/// O motor ignora um número com mais de 2 min.
const EVERY: Duration = Duration::from_secs(10);

/// O estado de agora; `None` antes do Android 11 e fora do Android.
#[cfg(target_os = "android")]
pub fn status() -> Option<i32> {
    use std::ffi::c_void;
    use std::sync::OnceLock;

    type Acquire = unsafe extern "C" fn() -> *mut c_void;
    type Current = unsafe extern "C" fn(*mut c_void) -> i32;
    struct Thermal {
        manager: *mut c_void,
        current: Current,
    }
    // SAFETY: o gerente é só passado de volta para a NDK, que o deixa usar em
    // qualquer thread.
    unsafe impl Send for Thermal {}
    unsafe impl Sync for Thermal {}

    static THERMAL: OnceLock<Option<Thermal>> = OnceLock::new();
    let thermal = THERMAL.get_or_init(|| {
        // SAFETY: nomes terminados em NUL; os tipos são os de
        // `android/thermal.h`. As funções só existem do Android 11 em diante,
        // por isso são procuradas em vez de ligadas.
        unsafe {
            let lib = libc::dlopen(c"libandroid.so".as_ptr(), libc::RTLD_NOW);
            if lib.is_null() {
                return None;
            }
            let acquire = libc::dlsym(lib, c"AThermal_acquireManager".as_ptr());
            let current = libc::dlsym(lib, c"AThermal_getCurrentThermalStatus".as_ptr());
            if acquire.is_null() || current.is_null() {
                return None;
            }
            let manager = std::mem::transmute::<*mut c_void, Acquire>(acquire)();
            (!manager.is_null()).then(|| Thermal { manager, current: std::mem::transmute::<*mut c_void, Current>(current) })
        }
    });
    let t = thermal.as_ref()?;
    // SAFETY: gerente e função vieram juntos da mesma biblioteca, que não é
    // descarregada.
    let now = unsafe { (t.current)(t.manager) };
    (now >= 0).then_some(now)
}

#[cfg(not(target_os = "android"))]
pub fn status() -> Option<i32> {
    None
}

/// Mantém o arquivo em dia até o valor devolvido ser solto.
pub fn publish(file: PathBuf) -> Publisher {
    publish_with(file, status)
}

fn publish_with(file: PathBuf, read: fn() -> Option<i32>) -> Publisher {
    let path = file.clone();
    let task = tokio::spawn(async move {
        while let Some(now) = read() {
            if let Some(dir) = file.parent() {
                let _ = std::fs::create_dir_all(dir);
            }
            let _ = std::fs::write(&file, format!("{now}\n"));
            tokio::time::sleep(EVERY).await;
        }
    });
    Publisher { task, path }
}

pub struct Publisher {
    task: tokio::task::JoinHandle<()>,
    path: PathBuf,
}

impl Drop for Publisher {
    fn drop(&mut self) {
        self.task.abort();
        let _ = std::fs::remove_file(&self.path);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn the_motor_finds_the_number_only_while_a_job_runs() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join(".trecompi").join("calor");
        let on = publish_with(file.clone(), || Some(2));
        for _ in 0..100 {
            if file.exists() {
                break;
            }
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
        assert_eq!(std::fs::read_to_string(&file).unwrap().trim(), "2");
        drop(on);
        assert!(!file.exists());
    }

    #[tokio::test]
    async fn a_phone_that_does_not_tell_leaves_no_file() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("calor");
        let _on = publish_with(file.clone(), || None);
        tokio::time::sleep(Duration::from_millis(50)).await;
        assert!(!file.exists());
    }
}
