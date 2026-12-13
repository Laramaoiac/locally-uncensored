//! Trecompi Studio (Android): no in-process engine.
//!
//! The Android build carries no llama.cpp (build.rs, `cfg(lu_inproc)`); every
//! model runs on Colab, Kaggle or a remote API (profile_router.rs). The engine
//! slot in `AppState` keeps its type so the status, delete and shutdown code
//! shared with the desktop compiles unchanged, but nothing can ever be put
//! into it: the start functions in engine.rs answer with [`ENGINE_OFF`].

/// What a start of the local engine answers on Android.
pub const ENGINE_OFF: &str =
    "O motor local (llama.cpp) não faz parte do Trecompi Studio no Android. Use o modo Pago (Colab) ou Grátis (APIs).";

/// The type behind `state::EngineChild` on Android. Uninhabited: no value of
/// it can exist, so the slot is always `None` and these methods never run.
pub enum NoEngine {}

impl NoEngine {
    pub fn try_wait(&mut self) -> std::io::Result<Option<std::process::ExitStatus>> {
        match *self {}
    }

    pub fn kill(&mut self) -> std::io::Result<()> {
        match *self {}
    }

    pub fn wait(&mut self) -> std::io::Result<std::process::ExitStatus> {
        match *self {}
    }
}
