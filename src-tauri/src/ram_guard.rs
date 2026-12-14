//! Trecompi Studio: teto de memória dos comandos do Linux local.
//!
//! Antes de cada comando o app lê `/proc/meminfo` e monta um [`Budget`]:
//!
//! * teto: a RAM livre naquele momento menos [`RESERVE_MIB`], entre 1/4 e 1/2
//!   da RAM do celular. O piso de 1/4 existe porque o `MemAvailable` não conta
//!   a memória dos apps em segundo plano, que o Android fecha quando precisa;
//! * núcleos: um a cada [`MIB_PER_JOB`] do teto. O comando roda preso
//!   (afinidade de CPU) aos mais rápidos deles, e o que mede o paralelismo
//!   pelos núcleos que pode usar acompanha: `nproc` (e com ele
//!   `make -j$(nproc)`), ninja, cargo, Go, .NET/MSBuild, Java/Gradle, clang.
//!   O Python 3.13 do Debian lê `PYTHON_CPU_COUNT`;
//! * Java: `-XX:MaxRAM` no `JAVA_OPTS` faz o heap padrão (e os 70% do jadx)
//!   contar a partir do teto, não da RAM inteira. O Ghidra lê `GHIDRA_MAXMEM`.
//!
//! Enquanto o comando roda, [`watch`] soma a memória anônima (RssAnon + VmSwap)
//! do PRoot e de todos os descendentes. Acima do teto, ou com a RAM livre do
//! Android abaixo do mínimo, por [`STRIKES`] leituras seguidas, o chamador mata
//! o PRoot (que derruba a árvore do convidado) antes que o Android feche o app
//! inteiro. Um processo que se solta da árvore (reparentado ao init) escapa da
//! soma, mas ainda morre com o `--kill-on-exit` do PRoot.

use std::path::Path;
use std::time::Duration;

/// Fica para o Android e o app além do que já estava em uso.
pub const RESERVE_MIB: u64 = 512;
/// Memória estimada por compilação em paralelo.
pub const MIB_PER_JOB: u64 = 768;
/// Intervalo entre as leituras do vigia.
pub const INTERVAL: Duration = Duration::from_secs(1);
/// Leituras seguidas acima do limite antes de parar o comando.
pub const STRIKES: u32 = 2;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MemInfo {
    pub total_mib: u64,
    pub available_mib: u64,
}

impl MemInfo {
    pub fn parse(text: &str) -> Option<Self> {
        let kib = |name: &str| {
            text.lines().find_map(|l| l.strip_prefix(name)?.strip_prefix(':')?.trim().strip_suffix("kB")?.trim().parse::<u64>().ok())
        };
        Some(Self { total_mib: kib("MemTotal")? >> 10, available_mib: kib("MemAvailable")? >> 10 })
    }

    pub fn read() -> Option<Self> {
        Self::parse(&std::fs::read_to_string("/proc/meminfo").ok()?)
    }
}

/// Quanto um comando pode usar.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Budget {
    pub ceiling_mib: u64,
    /// RAM livre do Android abaixo da qual o comando para, use o que usar.
    pub floor_mib: u64,
    pub jobs: usize,
    /// Núcleos em que o comando roda; vazio quando ele pode usar todos.
    pub cpus: Vec<usize>,
}

impl Budget {
    pub fn plan(mem: MemInfo, allowed: &[usize], max_freq: impl Fn(usize) -> Option<u64>) -> Self {
        let ceiling_mib = mem.available_mib.saturating_sub(RESERVE_MIB).clamp(mem.total_mib / 4, mem.total_mib / 2);
        let floor_mib = (mem.total_mib / 32).clamp(192, 512);
        let jobs = usize::try_from(ceiling_mib / MIB_PER_JOB).unwrap_or(usize::MAX).clamp(1, allowed.len().max(1));
        let cpus = if jobs < allowed.len() { fastest(allowed, jobs, max_freq) } else { Vec::new() };
        Self { ceiling_mib, floor_mib, jobs, cpus }
    }

    /// O teto de agora. `None` sem `/proc/meminfo` (fora do Linux e do Android).
    pub fn now() -> Option<Self> {
        Some(Self::plan(MemInfo::read()?, &allowed_cpus(), cpu_max_freq))
    }

    /// Variáveis do convidado que seguem o teto.
    pub fn env(&self) -> Vec<(String, String)> {
        let ghidra_mib = (self.ceiling_mib * 3 / 5).clamp(768, 4096);
        vec![
            ("JAVA_OPTS".into(), format!("-XX:MaxRAM={}m", self.ceiling_mib)),
            ("GHIDRA_MAXMEM".into(), format!("{ghidra_mib}M")),
            ("PYTHON_CPU_COUNT".into(), self.jobs.to_string()),
        ]
    }

    pub fn describe(&self) -> String {
        let cores = if self.jobs == 1 { "núcleo" } else { "núcleos" };
        format!("limite de memória: {}, {} {cores} em paralelo", fmt_mib(self.ceiling_mib), self.jobs)
    }
}

/// Os `n` núcleos de maior frequência máxima; no empate, os de número maior
/// (nos celulares os grandes costumam vir por último).
fn fastest(allowed: &[usize], n: usize, max_freq: impl Fn(usize) -> Option<u64>) -> Vec<usize> {
    let mut ranked: Vec<(u64, usize)> = allowed.iter().map(|&c| (max_freq(c).unwrap_or(0), c)).collect();
    ranked.sort_unstable_by(|a, b| b.cmp(a));
    let mut pick: Vec<usize> = ranked.into_iter().take(n).map(|(_, c)| c).collect();
    pick.sort_unstable();
    pick
}

fn cpu_max_freq(cpu: usize) -> Option<u64> {
    std::fs::read_to_string(format!("/sys/devices/system/cpu/cpu{cpu}/cpufreq/cpuinfo_max_freq")).ok()?.trim().parse().ok()
}

/// Núcleos em que o app pode rodar agora.
#[cfg(any(target_os = "linux", target_os = "android"))]
pub fn allowed_cpus() -> Vec<usize> {
    // SAFETY: cpu_set_t é uma máscara de bits que sched_getaffinity preenche;
    // CPU_ISSET só lê dentro dela (CPU_SETSIZE é o tamanho da máscara).
    let mut set: libc::cpu_set_t = unsafe { std::mem::zeroed() };
    if unsafe { libc::sched_getaffinity(0, std::mem::size_of::<libc::cpu_set_t>(), &mut set) } == 0 {
        let cpus: Vec<usize> = (0..libc::CPU_SETSIZE as usize).filter(|&c| unsafe { libc::CPU_ISSET(c, &set) }).collect();
        if !cpus.is_empty() {
            return cpus;
        }
    }
    (0..std::thread::available_parallelism().map_or(1, |n| n.get())).collect()
}

#[cfg(not(any(target_os = "linux", target_os = "android")))]
pub fn allowed_cpus() -> Vec<usize> {
    (0..std::thread::available_parallelism().map_or(1, |n| n.get())).collect()
}

/// Prende o processo (e tudo que ele abrir) aos núcleos `cpus`.
#[cfg(any(target_os = "linux", target_os = "android"))]
pub fn pin(cmd: &mut tokio::process::Command, cpus: &[usize]) {
    if cpus.is_empty() {
        return;
    }
    // SAFETY: a máscara é montada aqui, antes do fork; no filho só roda uma
    // chamada de sistema, sem alocar. Se ela falhar o comando roda sem trava.
    let mut set: libc::cpu_set_t = unsafe { std::mem::zeroed() };
    for &c in cpus {
        unsafe { libc::CPU_SET(c, &mut set) };
    }
    unsafe {
        cmd.pre_exec(move || {
            libc::sched_setaffinity(0, std::mem::size_of::<libc::cpu_set_t>(), &set);
            Ok(())
        });
    }
}

#[cfg(not(any(target_os = "linux", target_os = "android")))]
pub fn pin(_cmd: &mut tokio::process::Command, _cpus: &[usize]) {}

/// Por que o vigia parou o comando.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Breach {
    Tree { used_mib: u64, ceiling_mib: u64 },
    System { available_mib: u64, floor_mib: u64 },
}

impl Breach {
    pub fn message(&self) -> String {
        match self {
            Breach::Tree { used_mib, ceiling_mib } => format!(
                "parado para proteger o celular: os programas deste comando chegaram a {} de memória, acima do limite de {} calculado pela RAM livre quando ele começou",
                fmt_mib(*used_mib),
                fmt_mib(*ceiling_mib)
            ),
            Breach::System { available_mib, floor_mib } => format!(
                "parado para proteger o celular: a RAM livre do Android caiu para {} (o mínimo é {})",
                fmt_mib(*available_mib),
                fmt_mib(*floor_mib)
            ),
        }
    }
}

pub fn check(budget: &Budget, tree_mib: u64, mem: Option<MemInfo>) -> Option<Breach> {
    if let Some(m) = mem.filter(|m| m.available_mib < budget.floor_mib) {
        return Some(Breach::System { available_mib: m.available_mib, floor_mib: budget.floor_mib });
    }
    (tree_mib > budget.ceiling_mib).then_some(Breach::Tree { used_mib: tree_mib, ceiling_mib: budget.ceiling_mib })
}

/// Termina só quando o comando `pid` passa do limite. Sem teto ou sem pid,
/// nunca termina.
pub async fn watch(budget: Option<Budget>, pid: Option<u32>) -> Breach {
    watch_in(Path::new("/proc"), budget, pid, INTERVAL).await
}

pub async fn watch_in(proc: &Path, budget: Option<Budget>, pid: Option<u32>, every: Duration) -> Breach {
    let (Some(budget), Some(pid)) = (budget, pid) else {
        return std::future::pending().await;
    };
    let mut strikes = 0;
    loop {
        tokio::time::sleep(every).await;
        let mem = std::fs::read_to_string(proc.join("meminfo")).ok().and_then(|t| MemInfo::parse(&t));
        match check(&budget, tree_mib(proc, pid), mem) {
            Some(breach) => {
                strikes += 1;
                if strikes >= STRIKES {
                    return breach;
                }
            }
            None => strikes = 0,
        }
    }
}

/// Memória anônima (RssAnon + VmSwap) de `root` e dos descendentes, em MiB.
/// É a que o Android não recupera sem matar alguém; bibliotecas e cache de
/// arquivo ficam de fora, o que também evita contar duas vezes a mesma
/// biblioteca aberta por vários compiladores.
pub fn tree_mib(proc: &Path, root: u32) -> u64 {
    let Ok(dir) = std::fs::read_dir(proc) else { return 0 };
    let links: Vec<(u32, u32)> = dir
        .flatten()
        .filter_map(|e| {
            let pid = e.file_name().to_str()?.parse::<u32>().ok()?;
            let ppid = stat_ppid(&std::fs::read_to_string(e.path().join("stat")).ok()?)?;
            Some((pid, ppid))
        })
        .collect();
    let mut tree = vec![root];
    let mut i = 0;
    while i < tree.len() {
        let parent = tree[i];
        for &(pid, ppid) in &links {
            if ppid == parent && !tree.contains(&pid) {
                tree.push(pid);
            }
        }
        i += 1;
    }
    tree.iter().map(|pid| anon_kib(&proc.join(pid.to_string()).join("status"))).sum::<u64>() >> 10
}

/// `pid (comm) estado ppid ...`; o comm pode ter espaços e parênteses.
fn stat_ppid(stat: &str) -> Option<u32> {
    stat[stat.rfind(')')? + 1..].split_whitespace().nth(1)?.parse().ok()
}

fn anon_kib(status: &Path) -> u64 {
    let Ok(text) = std::fs::read_to_string(status) else { return 0 };
    text.lines()
        .filter_map(|l| {
            let (key, value) = l.split_once(':')?;
            matches!(key, "RssAnon" | "VmSwap").then_some(())?;
            value.trim().strip_suffix("kB")?.trim().parse::<u64>().ok()
        })
        .sum()
}

/// "700 MB", "2,5 GB".
pub fn fmt_mib(mib: u64) -> String {
    if mib < 1024 {
        return format!("{mib} MB");
    }
    let tenths = (mib * 10 + 512) / 1024;
    if tenths.is_multiple_of(10) {
        format!("{} GB", tenths / 10)
    } else {
        format!("{},{} GB", tenths / 10, tenths % 10)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const GIB: u64 = 1024;

    fn mem(total_gib: u64, available_mib: u64) -> MemInfo {
        MemInfo { total_mib: total_gib * GIB, available_mib }
    }

    #[test]
    fn meminfo_is_read_in_mib() {
        let text = "MemTotal:        7864320 kB\nMemFree:          123456 kB\nMemAvailable:    3670016 kB\nSwapTotal: 4194300 kB\n";
        assert_eq!(MemInfo::parse(text), Some(MemInfo { total_mib: 7680, available_mib: 3584 }));
        assert_eq!(MemInfo::parse("MemTotal: 1 kB\n"), None);
    }

    #[test]
    fn the_ceiling_follows_free_ram_inside_a_quarter_and_a_half_of_the_phone() {
        let eight: Vec<usize> = (0..8).collect();
        let typical = Budget::plan(mem(8, 3584), &eight, |_| None);
        assert!(typical.ceiling_mib < 3584 && typical.ceiling_mib > 2 * GIB, "{typical:?}");
        assert!(typical.jobs > 1 && typical.jobs < 8, "{typical:?}");

        let crowded = Budget::plan(mem(8, 600), &eight, |_| None);
        assert_eq!(crowded.ceiling_mib, 2 * GIB, "a quarter of the phone even when little looks free");

        let idle = Budget::plan(mem(8, 7 * GIB), &eight, |_| None);
        assert_eq!(idle.ceiling_mib, 4 * GIB, "never more than half of the phone");

        let big = Budget::plan(mem(16, 12 * GIB), &eight, |_| None);
        assert_eq!(big.jobs, 8);
        assert!(big.cpus.is_empty(), "all cores allowed: nothing to pin");
    }

    #[test]
    fn a_small_phone_still_gets_one_job_and_a_floor() {
        let b = Budget::plan(mem(3, 900), &[0, 1, 2, 3], |_| None);
        assert_eq!(b.jobs, 1);
        assert_eq!(b.cpus.len(), 1);
        assert!(b.floor_mib >= 192 && b.floor_mib < b.ceiling_mib);
    }

    #[test]
    fn the_fastest_cores_are_picked() {
        // 4 pequenos (1,8 GHz), 3 grandes (2,8 GHz), 1 principal (3,2 GHz).
        let freq = |c: usize| Some(match c {
            0..=3 => 1_800_000,
            4..=6 => 2_800_000,
            _ => 3_200_000,
        });
        assert_eq!(fastest(&(0..8).collect::<Vec<_>>(), 3, freq), vec![5, 6, 7]);
        assert_eq!(fastest(&[0, 1, 2, 3], 2, |_| None), vec![2, 3], "no cpufreq: highest numbers");
        assert_eq!(fastest(&[0, 2, 4, 6], 2, freq), vec![4, 6], "only cores the app may use");
    }

    #[test]
    fn env_scales_java_ghidra_and_python() {
        let b = Budget { ceiling_mib: 2560, floor_mib: 256, jobs: 3, cpus: vec![5, 6, 7] };
        let env = b.env();
        let get = |k: &str| env.iter().find(|(ek, _)| ek == k).map(|(_, v)| v.clone()).unwrap();
        assert_eq!(get("JAVA_OPTS"), "-XX:MaxRAM=2560m");
        assert_eq!(get("GHIDRA_MAXMEM"), "1536M");
        assert_eq!(get("PYTHON_CPU_COUNT"), "3");
        assert_eq!(b.describe(), "limite de memória: 2,5 GB, 3 núcleos em paralelo");
    }

    #[test]
    fn check_stops_on_the_ceiling_or_on_low_system_ram() {
        let b = Budget { ceiling_mib: 2048, floor_mib: 256, jobs: 2, cpus: vec![] };
        let fine = Some(MemInfo { total_mib: 8192, available_mib: 1500 });
        assert_eq!(check(&b, 2000, fine), None);
        assert_eq!(check(&b, 2100, fine), Some(Breach::Tree { used_mib: 2100, ceiling_mib: 2048 }));
        let low = Some(MemInfo { total_mib: 8192, available_mib: 200 });
        assert_eq!(check(&b, 100, low), Some(Breach::System { available_mib: 200, floor_mib: 256 }));
        assert_eq!(check(&b, 100, None), None);
        assert!(Breach::Tree { used_mib: 2100, ceiling_mib: 2048 }.message().contains("2,1 GB"));
    }

    #[test]
    fn the_tree_sums_anonymous_memory_of_the_command_and_its_children_only() {
        let dir = std::env::temp_dir().join(format!("ram-guard-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let proc_entry = |pid: u32, comm: &str, ppid: u32, anon_kib: u64, swap_kib: u64| {
            let p = dir.join(pid.to_string());
            std::fs::create_dir_all(&p).unwrap();
            std::fs::write(p.join("stat"), format!("{pid} ({comm}) S {ppid} {pid} {pid} 0 -1\n")).unwrap();
            std::fs::write(
                p.join("status"),
                format!("Name:\t{comm}\nVmRSS:\t999999 kB\nRssAnon:\t{anon_kib} kB\nRssFile:\t888888 kB\nVmSwap:\t{swap_kib} kB\n"),
            )
            .unwrap();
        };
        proc_entry(100, "proot", 1, 10 * 1024, 0);
        proc_entry(101, "bash", 100, 20 * 1024, 0);
        proc_entry(102, "cc1 (x) y", 101, 300 * 1024, 100 * 1024);
        proc_entry(103, "ld", 102, 500 * 1024, 0);
        proc_entry(200, "app", 1, 4000 * 1024, 0);
        std::fs::create_dir_all(dir.join("self")).unwrap();
        assert_eq!(tree_mib(&dir, 100), 10 + 20 + 300 + 100 + 500);
        assert_eq!(tree_mib(&dir, 102), 900);
        assert_eq!(tree_mib(&dir, 999), 0);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn sizes_read_like_the_rest_of_the_app() {
        assert_eq!(fmt_mib(700), "700 MB");
        assert_eq!(fmt_mib(2048), "2 GB");
        assert_eq!(fmt_mib(2560), "2,5 GB");
    }

    #[cfg(any(target_os = "linux", target_os = "android"))]
    #[tokio::test]
    async fn a_pinned_command_sees_only_its_cores() {
        let first = allowed_cpus()[0];
        let mut cmd = tokio::process::Command::new("nproc");
        cmd.stdout(std::process::Stdio::piped());
        pin(&mut cmd, &[first]);
        let out = cmd.output().await.unwrap();
        assert_eq!(String::from_utf8_lossy(&out.stdout).trim(), "1");
    }

    #[cfg(any(target_os = "linux", target_os = "android"))]
    #[tokio::test]
    async fn the_watch_stops_a_command_that_outgrows_its_ceiling() {
        // sh -> python3 que segura 200 MB escritos; o teto é 64 MB.
        let mut child = tokio::process::Command::new("sh")
            .args(["-c", "python3 -c 'import time; b = b\"x\" * (200 * 2**20); time.sleep(30)'"])
            .kill_on_drop(true)
            .spawn()
            .unwrap();
        let budget = Budget { ceiling_mib: 64, floor_mib: 0, jobs: 1, cpus: vec![] };
        let watched = watch_in(Path::new("/proc"), Some(budget), child.id(), Duration::from_millis(200));
        let breach = tokio::time::timeout(Duration::from_secs(10), watched).await.expect("the watch fired");
        match breach {
            Breach::Tree { used_mib, ceiling_mib } => assert!(used_mib > ceiling_mib, "{used_mib}"),
            other => panic!("{other:?}"),
        }
        child.kill().await.unwrap();
    }

    #[tokio::test]
    async fn no_budget_means_no_watch() {
        let w = watch_in(Path::new("/proc"), None, Some(1), Duration::from_millis(10));
        assert!(tokio::time::timeout(Duration::from_millis(100), w).await.is_err());
    }
}
