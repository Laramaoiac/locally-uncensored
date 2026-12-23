#!/usr/bin/env python3
"""Os complementos da bancada em peças: uma por etapa do addons.sh.

Cada etapa roda numa camada própria do overlay, por cima da bancada e das
camadas das etapas anteriores, e vira uma peça (um tar.zst) do pacote. O app
baixa só as peças que mudaram desde o pacote que ele tem.

A chave de uma peça diz se ela mudou. É o sha256 do que a etapa usa: o código
da função e de tudo o que ela chama (lido do próprio bash, sem comentários),
as variáveis que esse código lê, os arquivos do rootfs/ a que ele se refere
($HERE/…), o commit de cada repositório que ela compila (o mais novo do fork,
por git ls-remote), a versão da bancada e as chaves das etapas de que ela
depende (ADDON_DEPS). Com a mesma chave, a peça do pacote anterior volta sem
ser compilada; uma etapa que falha fica com a peça anterior, se houver.

  addon_pieces.py keys  --scripts DIR --base-version V (--lower DIR | --bench-repos A,B,…)
  addon_pieces.py plan  --scripts DIR --base-manifest ARQ [--prev ARQ] [--force]
  addon_pieces.py build --scripts DIR --base-version V --lower DIR --work DIR --out DIR
                        [--prev DIR] [--force] [--only "etapa …"]

`plan` (no workflow, sem a bancada) responde se há o que montar; `build`
(root, host aarch64) monta e escreve em --out as peças, o manifesto (formato
2), o COMPLEMENTOS.txt e os logs.
"""

import argparse
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import time

NAME = "debian-trixie-arm64"
ADDONS = f"{NAME}-addons"
KIND = "trecompi-rootfs-addons"
# A peça do fim: COMPLEMENTOS.txt e STATUS.txt, refeita a cada pacote.
STATE = "estado"
SPLIT = "1900M"
# Mudar isto refaz todas as peças (o que o código do build muda sem estar no
# addons.sh: este arquivo, o build-rootfs-addons-arm64.sh, o ambiente do chroot).
KEY_SALT = "1"
# Lidas à parte, por etapa: no hash geral, mudar a entrada de uma etapa
# refaria todas.
EXPLICIT_VARS = {
    "ADDON_ALL_STEPS", "ADDON_STEPS", "ADDON_DEPS", "ADDON_REPOS", "ADDON_REV", "ADDON_REVS",
    "ADDON_MODE", "ADDON_RESULTS", "HERE", "FULL_REPOS", "REPO_SOURCE", "REPO_BRANCH",
    "SUBMODULE_REPOS", "REPO_DROP", "GITHUB_OWNER", "REPO_TAG",
}
# O que todo passo usa, fora a função da etapa.
BASE_ROOTS = ("addons_steps", "addons_cleanup", "addon_env", "run_step", "record")
FAILED = re.compile(r"^FALHOU\s+([^\s:(]+)")
TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
HERE_FILE = re.compile(r'\$\{?HERE\}?"?/([A-Za-z0-9_.\-/]+)')
EXCLUDE = (
    "tmp", "var/tmp", "var/cache/apt", "var/lib/apt/lists", "var/log", "root", "home",
    "mnt", "proc", "sys", "dev", "run",
)
OVERLAY_OPTS = "redirect_dir=off,metacopy=off,index=off"
# Uma etapa parada não pode gastar o tempo do job inteiro (o ImHex, a mais lenta, leva menos da metade disto).
STEP_LIMIT = 100 * 60

DUMP = r"""
set -euo pipefail
__before=$(compgen -v | sort)
ADDON_MODE=lib
. ./addons.sh
__after=$(compgen -v | sort)
while IFS= read -r __f; do
  printf 'F\t%s\t%s\0' "$__f" "$(declare -f "$__f")"
done < <(compgen -A function)
while IFS= read -r __v; do
  case $__v in __*|BASH*|_|PIPESTATUS|FUNCNAME) continue ;; esac
  __d=$(declare -p "$__v" 2>/dev/null) || continue
  __k=${__d#declare -}
  __k=${__k%% *}
  unset -n __ref 2>/dev/null || true
  declare -n __ref=$__v
  case $__k in
    *A*) printf 'T\t%s\tA\0' "$__v"; for __i in "${!__ref[@]}"; do printf 'V\t%s\t%s\t%s\0' "$__v" "$__i" "${__ref[$__i]}"; done ;;
    *a*) printf 'T\t%s\ta\0' "$__v"; for __i in "${!__ref[@]}"; do printf 'V\t%s\t%s\t%s\0' "$__v" "$__i" "${__ref[$__i]}"; done ;;
    *) printf 'T\t%s\ts\0' "$__v"; printf 'V\t%s\t\t%s\0' "$__v" "$__ref" ;;
  esac
done < <(comm -13 <(echo "$__before") <(echo "$__after"))
"""


def log(*args):
    print("==>", *args, file=sys.stderr, flush=True)


def die(msg):
    print(f"addon_pieces: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def sha256_json(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def sha256_files(paths, count=None):
    h = hashlib.sha256()
    total = 0
    for p in paths:
        with open(p, "rb") as f:
            for block in iter(lambda: f.read(1 << 22), b""):
                h.update(block)
                total += len(block)
    return h.hexdigest(), total


# ─── O addons.sh lido pelo bash ─────────────────────────────────────────────


class Scripts:
    """As funções e variáveis que o addons.sh (com full.sh e repos.sh) define."""

    def __init__(self, scripts):
        self.dir = os.path.abspath(scripts)
        out = subprocess.run(["bash", "-c", DUMP], cwd=self.dir, capture_output=True, check=True).stdout
        self.funcs, self.vars = {}, {}
        for rec in out.decode("utf-8", "surrogateescape").split("\0"):
            if not rec:
                continue
            kind, rest = rec.split("\t", 1)
            if kind == "F":
                name, body = rest.split("\t", 1)
                self.funcs[name] = body
            elif kind == "T":
                name, t = rest.split("\t")
                self.vars[name] = {"kind": t, "items": {}}
            else:
                name, key, value = rest.split("\t", 2)
                self.vars[name]["items"][key] = value
        self.steps = self.words("ADDON_ALL_STEPS")
        if STATE in self.steps:
            die(f"'{STATE}' é o nome da peça final, não pode ser etapa")
        for s in self.steps:
            if self.func(s) not in self.funcs:
                die(f"etapa {s} sem a função {self.func(s)}")

    @staticmethod
    def func(step):
        return "addon_" + step.replace("-", "_")

    def scalar(self, name, default=""):
        v = self.vars.get(name)
        return v["items"].get("", default) if v else default

    def words(self, name):
        return self.scalar(name).split()

    def array(self, name):
        v = self.vars.get(name)
        if not v:
            return []
        return [v["items"][k] for k in sorted(v["items"], key=int)]

    def assoc(self, name):
        v = self.vars.get(name)
        return dict(v["items"]) if v else {}

    def value(self, name):
        v = self.vars[name]
        if v["kind"] == "s":
            return v["items"].get("", "")
        if v["kind"] == "a":
            return self.array(name)
        return sorted(v["items"].items())

    def deps(self, step):
        d = self.assoc("ADDON_DEPS")
        return d[step].split() if step in d else ["apt"]

    def repo_spec(self, r):
        source = self.assoc("REPO_SOURCE").get(r) or f"{self.scalar('GITHUB_OWNER')}/{r}"
        spec = {
            "name": r,
            "url": f"https://github.com/{source}.git",
            "branch": self.assoc("REPO_BRANCH").get(r, ""),
            "submodules": r in self.array("SUBMODULE_REPOS"),
            "drop": self.assoc("REPO_DROP").get(r, ""),
        }
        tag = self.assoc("REPO_TAG").get(r)
        return {**spec, "tag": tag} if tag else spec

    def code(self, step):
        """O hash do código da etapa e de tudo o que ele alcança."""
        other_steps = {self.func(s) for s in self.steps if s != step}
        bench_steps = {"full_" + s.replace("-", "_") for s in self.words("FULL_ALL_STEPS")}
        skip = other_steps | bench_steps | {"install_addons"}
        funcs, names, files = set(), set(), set()
        pending = [self.func(step), *BASE_ROOTS]
        while pending:
            f = pending.pop()
            if f in funcs or f not in self.funcs:
                continue
            funcs.add(f)
            body = self.funcs[f]
            for tok in set(TOKEN.findall(body)):
                if tok in self.funcs and tok not in skip:
                    pending.append(tok)
                elif tok in self.vars and tok not in EXPLICIT_VARS:
                    names.add(tok)
            files.update(HERE_FILE.findall(body))
        material = {
            "funcs": {f: self.funcs[f] for f in sorted(funcs)},
            "vars": {v: self.value(v) for v in sorted(names)},
            "files": {},
        }
        for rel in sorted(files):
            path = os.path.join(self.dir, rel)
            if os.path.isfile(path):
                material["files"][rel] = sha256_files([path])[0]
        return sha256_json(material)


def newest_tag(refs):
    """De {ref: commit} das tags, o commit da versão mais nova. As de teste
    (rc, beta…) só contam se não houver outra."""
    best = None
    for ref, sha in refs.items():
        name = ref.removeprefix("refs/tags/")
        if name.endswith("^{}"):
            continue
        trial = re.search(r"rc|alpha|beta|pre|dev|test", name, re.I) is not None
        rank = (not trial, [int(n) for n in re.findall(r"\d+", name)])
        if best is None or rank > best[0]:
            best = (rank, refs.get(ref + "^{}", sha))
    return best[1] if best else None


def remote_head(spec):
    """O commit da ponta do branch do repositório (o padrão, sem branch) ou,
    com "tag", o da versão mais nova."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    refs = [f"refs/heads/{spec['branch']}", "HEAD"] if spec["branch"] else ["HEAD"]
    if spec.get("tag"):
        refs = [f"refs/tags/{spec['tag']}"]
    for attempt in range(1, 4):
        r = subprocess.run(["git", "ls-remote", spec["url"], *refs], capture_output=True, text=True, env=env, timeout=120)
        if r.returncode == 0:
            found = dict(reversed(line.split("\t", 1)) for line in r.stdout.splitlines() if "\t" in line)
            if spec.get("tag"):
                sha = newest_tag(found)
                if sha:
                    return sha
            for ref in refs:
                if ref in found:
                    return found[ref]
            die(f"{spec['url']} não tem {' nem '.join(refs)}")
        log(f"git ls-remote {spec['url']} (tentativa {attempt}): {r.stderr.strip()}")
        time.sleep(10 * attempt)
    die(f"git ls-remote {spec['url']} falhou")


def compute_keys(sc, base_version, bench_repos, steps=None):
    """A chave de cada peça, na ordem das etapas, com os commits fixados."""
    present = set(bench_repos)
    heads = {}
    pieces, keys = [], {}
    for s in sc.steps:
        if steps is not None and s not in steps:
            continue
        repos = []
        for r in sc.assoc("ADDON_REPOS").get(s, "").split():
            spec = sc.repo_spec(r)
            if r not in heads:
                heads[r] = remote_head(spec)
            repos.append({**spec, "rev": heads[r]})
        missing = []
        if s == "repos":
            missing = [sc.repo_spec(r) for r in sc.array("FULL_REPOS") if r not in present]
        elif s == "repos2":
            ready = sc.array("MESA_SO_PRONTOS")
            missing = [sc.repo_spec(r) for r in sc.array("MESA_REPOS") if r not in present and r not in ready]
        deps = sc.deps(s)
        for d in deps:
            if d not in keys:
                die(f"a etapa {s} depende de {d}, que não vem antes dela")
        material = {
            "salt": KEY_SALT,
            "base": base_version,
            "step": s,
            "code": sc.code(s),
            "repos": repos,
            "missing": missing,
            "deps": {d: keys[d] for d in deps},
        }
        keys[s] = sha256_json(material)
        pieces.append({
            "name": s,
            "key": keys[s],
            "deps": deps,
            "revs": {r["name"]: r["rev"] for r in repos},
            "missing": [m["name"] for m in missing],
        })
    return {"base_version": base_version, "bench_repos": sorted(present), "pieces": pieces}


def bench_repos_of(lower, sc):
    wb = os.path.join(lower, "opt/workbench")
    return [r for r in sc.array("FULL_REPOS") + sc.array("MESA_REPOS") if os.path.lexists(os.path.join(wb, r))]


# ─── O pacote anterior ──────────────────────────────────────────────────────


def up_to_date(prev_piece, key):
    return prev_piece is not None and key in (prev_piece.get("key"), prev_piece.get("failed_key"))


def plan(keys, prev, force):
    """O que mudou desde `prev` (o manifesto do pacote em uso)."""
    if force:
        return True, ["todas as peças (forçado)"]
    if not prev or prev.get("format") != 2:
        return True, ["o pacote anterior não é em peças"]
    if prev.get("base_version") != keys["base_version"]:
        return True, [f"bancada nova ({prev.get('base_version')} → {keys['base_version']})"]
    old = {p["name"]: p for p in prev.get("pieces", []) if p["name"] != STATE}
    old.update({p["name"]: p for p in prev.get("failed_pieces", [])})
    why = []
    for p in keys["pieces"]:
        o = old.pop(p["name"], None)
        if o is None:
            why.append(f"{p['name']}: nova")
        elif not up_to_date(o, p["key"]):
            changed = [r for r, sha in p["revs"].items() if o.get("revs", {}).get(r) != sha]
            why.append(f"{p['name']}: " + (f"commit novo em {', '.join(changed)}" if changed else "o script mudou"))
    why.extend(f"{name}: saiu da lista" for name in old)
    return bool(why), why


def find_manifest(d):
    found = glob.glob(os.path.join(d, f"*{'-addons.manifest.json'}"))
    if len(found) != 1:
        return None
    with open(found[0]) as f:
        m = json.load(f)
    return m if m.get("kind") == KIND else None


# ─── Montagens ──────────────────────────────────────────────────────────────


def sh(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def mount_overlay(lowers, target, upper=None, workdir=None):
    # As camadas entram só pelo nome, a partir da pasta delas: com dezenas de
    # etapas, os caminhos inteiros passariam dos 4096 bytes que o mount aceita.
    here = os.path.dirname(lowers[0])
    opts = "lowerdir=" + ":".join(os.path.basename(p) if os.path.dirname(p) == here else p for p in lowers)
    if upper:
        opts += f",upperdir={upper},workdir={workdir}"
    else:
        opts = "ro," + opts
    sh(["mount", "-t", "overlay", "overlay", "-o", f"{opts},{OVERLAY_OPTS}", target], cwd=here)


def kill_inside(root):
    root = os.path.realpath(root)
    killed = False
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            r = os.readlink(f"/proc/{pid}/root")
        except OSError:
            continue
        if r == root or r.startswith(root + "/"):
            try:
                os.kill(int(pid), signal.SIGKILL)
                killed = True
            except OSError:
                pass
    if killed:
        time.sleep(1)


def umount_all(target):
    if not os.path.ismount(target):
        return
    kill_inside(target)
    if subprocess.run(["umount", "-R", target]).returncode != 0:
        subprocess.run(["umount", "-R", "-l", target])


class Chroot:
    """O overlay de uma etapa montado em `merged`, com /proc, /sys, /dev, o
    resolv.conf do host e os scripts (só leitura) em /mnt/trecompi."""

    def __init__(self, lowers, upper, work, merged, scripts):
        self.lowers, self.upper, self.work, self.merged, self.scripts = lowers, upper, work, merged, scripts

    def __enter__(self):
        shutil.rmtree(self.work, ignore_errors=True)
        os.makedirs(self.work)
        os.makedirs(self.merged, exist_ok=True)
        try:
            self.mount()
        except BaseException:
            umount_all(self.merged)
            raise
        return self

    def mount(self):
        mount_overlay(self.lowers, self.merged, self.upper, self.work)
        m = self.merged
        for d in ("proc", "sys", "dev", "mnt/trecompi"):
            os.makedirs(os.path.join(m, d), exist_ok=True)
        sh(["mount", "-t", "proc", "proc", f"{m}/proc"])
        sh(["mount", "--rbind", "/sys", f"{m}/sys"])
        sh(["mount", "--make-rslave", f"{m}/sys"])
        sh(["mount", "--rbind", "/dev", f"{m}/dev"])
        sh(["mount", "--make-rslave", f"{m}/dev"])
        sh(["mount", "--bind", os.path.realpath("/etc/resolv.conf"), f"{m}/etc/resolv.conf"])
        sh(["mount", "--bind", self.scripts, f"{m}/mnt/trecompi"])
        sh(["mount", "-o", "remount,bind,ro", f"{m}/mnt/trecompi"])

    def run(self, env):
        cmd = [
            "chroot", self.merged, "/usr/bin/env", "-i",
            "HOME=/root", "TERM=dumb", "LANG=C.UTF-8", "LC_ALL=C.UTF-8",
            "PATH=/opt/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            *(f"{k}={v}" for k, v in env.items()),
            "/bin/bash", "/mnt/trecompi/addons.sh",
        ]
        try:
            return subprocess.run(cmd, timeout=STEP_LIMIT).returncode
        except subprocess.TimeoutExpired:
            log(f"a etapa passou de {STEP_LIMIT // 60} minutos: interrompida")
            kill_inside(self.merged)
            return 124

    def __exit__(self, *exc):
        umount_all(self.merged)
        shutil.rmtree(self.work, ignore_errors=True)


class LowerView:
    """A bancada com as camadas de baixo, só leitura (o --lower do pack)."""

    def __init__(self, lowers, target):
        self.lowers, self.target = lowers, target

    def __enter__(self):
        if len(self.lowers) == 1:
            return self.lowers[0]
        os.makedirs(self.target, exist_ok=True)
        mount_overlay(self.lowers, self.target)
        return self.target

    def __exit__(self, *exc):
        if len(self.lowers) > 1:
            umount_all(self.target)


# ─── Peças ──────────────────────────────────────────────────────────────────


def part_names(piece):
    return f"{ADDONS}.{piece}.tar.zst.part-"


def pack(scripts, lowview, upper, out, piece, work):
    """O upper da etapa vira as partes da peça em `out`; devolve o registro."""
    prefix = os.path.join(out, part_names(piece))
    for old in glob.glob(prefix + "*"):
        os.unlink(old)
    removed = os.path.join(work, f"removed-{piece}.json")
    pack_log = os.path.join(work, f"pack-{piece}.log")
    cmd = (
        f"python3 -I {shlex.quote(os.path.join(scripts, 'pack_addons.py'))} --lower {shlex.quote(lowview)} "
        f"--upper {shlex.quote(upper)} --removed {shlex.quote(removed)} 2>{shlex.quote(pack_log)} | "
        f"zstd -q -9 --long=26 -T0 | split -b {SPLIT} -d -a 2 - {shlex.quote(prefix)}"
    )
    rc = subprocess.run(["bash", "-o", "pipefail", "-c", cmd]).returncode
    with open(pack_log, errors="replace") as f:
        report = f.read()
    sys.stderr.write(report)
    parts = sorted(glob.glob(prefix + "*"))
    if rc != 0 or not parts:
        for p in parts:
            os.unlink(p)
        return None, report
    test = subprocess.run(
        ["bash", "-o", "pipefail", "-c", 'cat "$@" | zstd -t -q --long=26 -M64MB -', "x", *parts]
    )
    if test.returncode != 0:
        die(f"zstd -t falhou na peça {piece} (ou janela acima de 64 MiB)")
    with open(removed) as f:
        rem = json.load(f)
    return describe(parts, rem), report


def describe(parts, removed):
    sha, size = sha256_files(parts)
    p = subprocess.Popen(["bash", "-c", 'cat "$@" | zstd -dcq --long=26', "x", *parts], stdout=subprocess.PIPE)
    raw = 0
    for block in iter(lambda: p.stdout.read(1 << 22), b""):
        raw += len(block)
    if p.wait() != 0:
        die(f"zstd -d falhou em {parts[0]}")
    return {
        "sha256": sha,
        "bytes": size,
        "uncompressed_bytes": raw,
        "removed": removed,
        "parts": [{"name": os.path.basename(x), "bytes": os.path.getsize(x), "sha256": sha256_files([x])[0]} for x in parts],
    }


def verify_prev(prev_dir, piece):
    for part in piece["parts"]:
        path = os.path.join(prev_dir, part["name"])
        if not os.path.isfile(path) or os.path.getsize(path) != part["bytes"] or sha256_files([path])[0] != part["sha256"]:
            return False
    paths = [os.path.join(prev_dir, x["name"]) for x in piece["parts"]]
    return sha256_files(paths)[0] == piece["sha256"]


def restore(prev_dir, piece, upper, lowview, out):
    """A peça do pacote anterior no `upper`, como se a etapa tivesse rodado,
    e as partes dela em `out` (renomeadas como as do pacote novo)."""
    paths = [os.path.join(prev_dir, x["name"]) for x in piece["parts"]]
    sh(["bash", "-o", "pipefail", "-c", 'cat "${@:2}" | zstd -dcq --long=26 | tar -x --numeric-owner -p -C "$1"', "x", upper, *paths])
    for rel in piece["removed"]:
        whiteout(upper, lowview, rel)
    prefix = os.path.join(out, part_names(piece["name"]))
    parts = []
    for i, (src, part) in enumerate(zip(paths, piece["parts"])):
        dest = f"{prefix}{i:02d}"
        shutil.move(src, dest)
        parts.append({**part, "name": os.path.basename(dest)})
    return parts


def whiteout(upper, lowview, rel):
    """Marca `rel` como apagado no upper (o que o overlay faria)."""
    target = os.path.join(upper, rel)
    if os.path.lexists(target):
        return
    parent = os.path.dirname(rel)
    made = ""
    for name in parent.split("/") if parent else []:
        made = f"{made}/{name}" if made else name
        up = os.path.join(upper, made)
        if os.path.lexists(up):
            continue
        os.mkdir(up)
        low = os.path.join(lowview, made)
        try:
            st = os.lstat(low)
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(st.st_mode):
            os.chown(up, st.st_uid, st.st_gid)
            os.chmod(up, stat.S_IMODE(st.st_mode))
    os.mknod(target, stat.S_IFCHR | 0o600, os.makedev(0, 0))


def strip_excluded(upper):
    """Tira do upper o que nunca entra numa peça: as camadas montadas e as
    restauradas ficam iguais para as etapas de cima."""
    for rel in EXCLUDE:
        p = os.path.join(upper, rel)
        if os.path.lexists(p) and not os.path.islink(p) and os.path.isdir(p):
            shutil.rmtree(p)
        elif os.path.lexists(p):
            os.unlink(p)


def members(parts):
    """Os caminhos (não pastas) de uma peça."""
    p = subprocess.Popen(["bash", "-c", 'cat "$@" | zstd -dcq --long=26', "x", *parts], stdout=subprocess.PIPE)
    names = set()
    with tarfile.open(fileobj=p.stdout, mode="r|") as t:
        for m in t:
            if not m.isdir():
                names.add(m.name)
    p.wait()
    return names


def status_lines(path, piece):
    try:
        with open(path, errors="replace") as f:
            lines = [l.rstrip("\n") for l in f if l.strip()]
    except FileNotFoundError:
        lines = []
    ok = any(l.startswith(f"ok      {piece} ") for l in lines)
    if not lines:
        lines = [f"FALHOU  {piece}: a etapa não gravou resultado (veja o log)"]
    return ok, lines


def build(a):
    scripts = os.path.abspath(a.scripts)
    sc = Scripts(scripts)
    lower = os.path.abspath(a.lower)
    work = os.path.abspath(a.work)
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    logs = os.path.join(work, "logs")
    shutil.rmtree(logs, ignore_errors=True)
    os.makedirs(logs)
    only = set(a.only.split()) if a.only else None
    if only and not only <= set(sc.steps):
        die(f"etapas desconhecidas: {' '.join(sorted(only - set(sc.steps)))}")

    keys = compute_keys(sc, a.base_version, bench_repos_of(lower, sc))
    revs = " ".join(f"{r}={sha}" for p in keys["pieces"] for r, sha in p["revs"].items())
    prev = find_manifest(a.prev) if a.prev else None
    if prev and (prev.get("format") != 2 or prev.get("base_version") != a.base_version):
        log("o pacote anterior não serve (outro formato ou outra bancada): tudo é compilado")
        prev = None
    old = {p["name"]: p for p in prev["pieces"]} if prev else {}

    layers, pieces, failed, results = [], [], [], []
    merged, ovl, low = (os.path.join(work, n) for n in ("merged", "ovl-work", "low"))
    for i, k in enumerate(keys["pieces"]):
        name = k["name"]
        up = os.path.join(work, "layers", f"{i:02d}-{name}")
        shutil.rmtree(up, ignore_errors=True)
        os.makedirs(up)
        lowers = [*reversed(layers), lower]
        o = old.get(name)
        reusable = o is not None and verify_prev(a.prev, o)
        same = reusable and up_to_date(o, k["key"]) and not a.force
        record = None
        if same or (only is not None and name not in only):
            if not reusable:
                log(f"[{name}] fora de --only e sem a peça no pacote anterior: fica de fora")
                shutil.rmtree(up)
                continue
            # Com --only, uma peça de fora vem do pacote anterior mesmo diferente.
            log(f"[{name}] {'igual à' if same else 'fora de --only: vem'} do pacote anterior")
            with LowerView(lowers, low) as lv:
                parts = restore(a.prev, o, up, lv, out)
            record = {**o, "parts": parts, "reused": True}
            results.extend(o.get("status", []))
        else:
            log(f"[{name}] compilando (chave {k['key'][:12]})")
            t0 = time.time()
            with Chroot(lowers, up, ovl, merged, scripts) as ch:
                rc = ch.run({"ADDON_MODE": "step", "ADDON_STEPS": name, "ADDON_REVS": revs})
                ok, lines = status_lines(os.path.join(merged, "tmp/addon-status.txt"), name)
                src_log = os.path.join(merged, "opt/workbench/logs/complementos", f"{name}.log")
                if os.path.isfile(src_log):
                    shutil.copy(src_log, os.path.join(logs, f"{name}.log"))
            ok = ok and rc == 0
            strip_excluded(up)
            desc = None
            if ok:
                with LowerView(lowers, low) as lv:
                    desc, report = pack(scripts, lv, up, out, name, work)
                if desc is None:
                    ok = False
                    lines = [f"FALHOU  {name}: o empacotamento recusou a peça ({report.strip().splitlines()[-1] if report.strip() else 'sem relatório'})"]
            log(f"[{name}] {'ok' if ok else 'FALHOU'} em {int(time.time() - t0)}s")
            if ok:
                record = {
                    "name": name, "key": k["key"], "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "revs": k["revs"], "status": lines, **desc, "reused": False,
                }
                results.extend(lines)
            else:
                shutil.rmtree(up)
                os.makedirs(up)
                if reusable:
                    log(f"[{name}] fica a peça do pacote anterior ({o.get('built', '?')})")
                    with LowerView(lowers, low) as lv:
                        parts = restore(a.prev, o, up, lv, out)
                    kept = [f"{lines[0]} — mantida a peça de {o.get('built', 'antes')}"]
                    kept += [l for l in o.get("status", []) if l.startswith("compilado ")]
                    record = {**o, "parts": parts, "reused": True, "failed_key": k["key"], "status": kept}
                    results.extend(kept)
                else:
                    failed.append({"name": name, "key": k["key"]})
                    results.extend(lines)
                    shutil.rmtree(up)
                    continue
        for r, sha in record.get("revs", {}).items():
            results.append(f"commit  {r} {sha[:12]}")
        pieces.append(record)
        layers.append(up)

    if not any(any(l.startswith("ok ") for l in p.get("status", [])) for p in pieces):
        die("nenhuma etapa dos complementos deu ok")

    # A peça do estado: o COMPLEMENTOS.txt e o STATUS.txt com o de todas.
    up = os.path.join(work, "layers", f"{len(keys['pieces']):02d}-{STATE}")
    shutil.rmtree(up, ignore_errors=True)
    os.makedirs(up)
    lowers = [*reversed(layers), lower]
    status_txt = os.path.join(out, f"{ADDONS}.status.txt")
    with Chroot(lowers, up, ovl, merged, scripts) as ch:
        with open(os.path.join(merged, "tmp/addon-results.txt"), "w") as f:
            f.write("\n".join(results) + "\n")
        packed = " ".join(f"{r}={sha}" for p in pieces for r, sha in p.get("revs", {}).items())
        if ch.run({"ADDON_MODE": "finish", "ADDON_RESULTS": "/tmp/addon-results.txt", "ADDON_REVS": packed}) != 0:
            die("addons.sh (finish) falhou")
        shutil.copy(os.path.join(merged, "opt/workbench/COMPLEMENTOS.txt"), status_txt)
    strip_excluded(up)
    with LowerView(lowers, low) as lv:
        desc, report = pack(scripts, lv, up, out, STATE, work)
    if desc is None:
        die("a peça do estado não empacotou")
    pieces.append({"name": STATE, "key": desc["sha256"], "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "revs": {}, "status": [], **desc, "reused": False})

    overlaps(out, pieces)
    sh(["tar", "-czf", os.path.join(out, f"{ADDONS}.logs.tar.gz"), "-C", logs, "."])
    with open(status_txt) as f:
        lines = f.read().splitlines()
    manifest = {
        "format": 2,
        "kind": KIND,
        "name": ADDONS,
        "version": hashlib.sha256("".join(f"{p['name']} {p['sha256']}\n" for p in pieces).encode()).hexdigest()[:16],
        "base_version": a.base_version,
        "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "bytes": sum(p["bytes"] for p in pieces),
        "uncompressed_bytes": sum(p["uncompressed_bytes"] for p in pieces),
        "compiled": sorted(l.split(None, 1)[1] for l in lines if l.startswith("compilado ")),
        "failed": [m.group(1) for m in (FAILED.match(l) for l in lines) if m],
        "rebuilt": [p["name"] for p in pieces if not p["reused"] and p["name"] != STATE],
        "bench_repos": keys["bench_repos"],
        "pieces": pieces,
        "failed_pieces": failed,
    }
    with open(os.path.join(out, f"{ADDONS}.manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1, ensure_ascii=False)
    log(
        f"pronto: {len(pieces)} peças ({len(manifest['rebuilt'])} compiladas agora), "
        f"{manifest['bytes'] >> 20} MiB compactado, {manifest['uncompressed_bytes'] >> 20} MiB extraído, "
        f"versão {manifest['version']} (bancada {a.base_version})"
    )


def overlaps(out, pieces):
    """Avisa de um caminho em mais de uma peça: vale o da peça de cima."""
    owner = {}
    for p in pieces:
        paths = [os.path.join(out, x["name"]) for x in p["parts"]]
        for m in members(paths):
            if m in owner:
                log(f"AVISO: {m} está em {owner[m]} e em {p['name']} (vale o de {p['name']})")
            owner[m] = p["name"]


# ─── Linha de comando ───────────────────────────────────────────────────────


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keys")
    k.add_argument("--scripts", required=True)
    k.add_argument("--base-version", required=True)
    g = k.add_mutually_exclusive_group(required=True)
    g.add_argument("--lower")
    g.add_argument("--bench-repos")
    p = sub.add_parser("plan")
    p.add_argument("--scripts", required=True)
    p.add_argument("--base-manifest", required=True)
    p.add_argument("--prev")
    p.add_argument("--force", action="store_true")
    b = sub.add_parser("build")
    b.add_argument("--scripts", required=True)
    b.add_argument("--base-version", required=True)
    b.add_argument("--lower", required=True)
    b.add_argument("--work", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--prev")
    b.add_argument("--force", action="store_true")
    b.add_argument("--only", default="")
    a = ap.parse_args()

    if a.cmd == "keys":
        sc = Scripts(a.scripts)
        bench = bench_repos_of(a.lower, sc) if a.lower else [r for r in a.bench_repos.split(",") if r]
        json.dump(compute_keys(sc, a.base_version, bench), sys.stdout, indent=1)
        print()
    elif a.cmd == "plan":
        with open(a.base_manifest) as f:
            base = json.load(f)
        prev = None
        if a.prev:
            with open(a.prev) as f:
                prev = json.load(f)
        if prev and prev.get("format") == 2 and prev.get("base_version") == base["version"] and not a.force:
            keys = compute_keys(Scripts(a.scripts), base["version"], prev.get("bench_repos", []))
            changed, why = plan(keys, prev, False)
        else:
            changed, why = plan({"base_version": base["version"], "pieces": []}, prev, a.force)
        json.dump({"changed": changed, "why": why, "base_version": base["version"]}, sys.stdout, indent=1, ensure_ascii=False)
        print()
    else:
        if os.geteuid() != 0:
            die("build precisa de root (overlayfs e chroot)")
        build(a)


if __name__ == "__main__":
    main()
