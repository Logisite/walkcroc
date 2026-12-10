"""Stop and self-update commands."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from .stats import _default_out_dir


def _pid_alive(pid: int) -> bool:
    import os

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # zombie counts as dead (kill(pid, 0) still succeeds on zombies)
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[-1].split()[0]
        return state != "Z"
    except Exception:
        return True


def cmd_stop(args) -> int:
    import os
    import signal

    out_dir = Path(args.out_dir) if args.out_dir else _default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "STOP").touch()
    try:
        pid = int((out_dir / "crawler.pid").read_text().strip())
    except Exception:
        print(f"stop requested ({out_dir}/STOP); no running walker found")
        return 0
    if not _pid_alive(pid):
        print(f"stop requested ({out_dir}/STOP); walker pid={pid} not running")
        return 0
    grace = 0 if getattr(args, "force", False) else int(getattr(args, "timeout", 30) or 30)
    if grace > 0:
        print(f"stopping walker pid={pid} (SIGTERM, grace {grace}s)")
        os.kill(pid, signal.SIGTERM)
        for _ in range(grace * 2):
            time.sleep(0.5)
            if not _pid_alive(pid):
                print(f"walker pid={pid} stopped")
                return 0
    print(f"walker pid={pid} still alive; escalating to SIGKILL (process group)")
    try:
        os.killpg(pid, signal.SIGKILL)
    except Exception:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    for _ in range(20):
        time.sleep(0.5)
        if not _pid_alive(pid):
            print(f"walker pid={pid} killed")
            return 0
    print(f"walker pid={pid} still alive after SIGKILL", file=sys.stderr)
    return 1


def _pkg_root() -> Path | None:
    """Package root (dir containing src/leadcrawler), or the single file's dir."""
    here = Path(__file__).resolve()
    if here.name == "leadcrawler.py":
        return here.parent
    for p in here.parents:
        if (p / "src" / "leadcrawler").is_dir():
            return p
    return None


def _latest_sha(repo: str, branch: str) -> str | None:
    import subprocess
    import urllib.request

    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/commits/{branch}",
            headers={"User-Agent": "walkcroc-update", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return str(json.load(r)["sha"])
    except Exception:
        pass  # fall through to ls-remote (403s are routine, not fatal)
    out = subprocess.run(
        ["git", "ls-remote", f"https://github.com/{repo}.git", f"refs/heads/{branch}"],
        capture_output=True, text=True, timeout=60)
    sha = out.stdout.split()[0] if out.returncode == 0 and out.stdout.split() else None
    if sha:
        return sha
    raise RuntimeError(f"ls-remote failed rc={out.returncode}: {out.stderr.strip()[:160]}")


def _walker_restart(out_dir: Path) -> bool:
    """SIGTERM the running walker (crawler.pid), relaunch with its original
    cmdline (read from /proc before the kill). Returns True if relaunched."""
    import os
    import subprocess

    pid_file = out_dir / "crawler.pid"
    try:
        pid = int(pid_file.read_text().strip())
        os.kill(pid, 0)
    except Exception:
        print(f"no running walker found at {pid_file}; nothing to restart")
        return False
    try:
        cmdline = [p.decode() for p in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if p]
    except Exception:
        cmdline = []
    orig_env = dict(os.environ)
    try:
        for kv in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
            if b"=" in kv:
                k, _, v = kv.partition(b"=")
                orig_env[k.decode()] = v.decode()
    except Exception:
        pass
    print(f"restarting walker pid={pid}: {' '.join(cmdline)[:160]}")
    os.kill(pid, 15)
    for _ in range(72):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(5)
    else:
        print(f"walker pid={pid} still running after SIGTERM+360s; not relaunching")
        return False
    if not cmdline:
        print("could not read walker cmdline; update installed, restart it manually")
        return False
    log_path = out_dir.parent / "mega.log"
    try:
        log_fh = open(log_path, "ab")  # noqa: SIM115 - intentionally leaked to the child
        subprocess.Popen(cmdline, stdout=log_fh, stderr=subprocess.STDOUT,
                         start_new_session=True, env=orig_env)
    except Exception as e:  # noqa: BLE001 - update already installed; relaunch failure must not crash the cmd
        print(f"relaunch failed ({type(e).__name__}: {e}); start the walker manually: {' '.join(cmdline)[:160]}")
        return False
    print(f"walker relaunched (log: {log_path})")
    return True


def cmd_update(args) -> int:
    """Self-update from GitHub (Logisite/walkcroc): --check compares the
    local .walkcroc-version stamp; a plain run downloads the branch tarball,
    compile-checks it, backs up src/, swaps it in, and (with --restart)
    relaunches the running walker with its original arguments."""
    import io
    import os
    import shutil
    import tarfile
    import urllib.request

    repo, branch = args.repo, args.branch
    root = _pkg_root()
    if root is None:
        print("update: cannot locate package root", file=sys.stderr)
        return 1
    single = Path(__file__).resolve().name == "leadcrawler.py"
    stamp_file = root / ".walkcroc-version"
    local_sha = stamp_file.read_text().strip() if stamp_file.exists() else "unknown"
    try:
        remote_sha = _latest_sha(repo, branch)
    except Exception as e:  # noqa: BLE001
        if args.check:
            print(f"update: cannot reach GitHub ({type(e).__name__}: {e})", file=sys.stderr)
            return 1
        # plain update: the API/ls-remote being down must not block the
        # download path (codeload has separate limits); stamp stays unknown
        print(f"update: version check failed ({type(e).__name__}), continuing with download")
        remote_sha = None
    print(f"local:  {local_sha}")
    print(f"remote: {remote_sha or 'unknown'} ({repo}@{branch})")
    if args.check:
        print("up-to-date" if remote_sha == local_sha else "update available")
        return 0
    if remote_sha is not None and remote_sha == local_sha and not args.force:
        print("already at latest; nothing to do (use --force to reinstall)")
        return 0
    ts = time.strftime("%Y%m%d%H%M%S")
    stage: Path | None = None
    try:
        if single:
            url = f"https://raw.githubusercontent.com/{repo}/{branch}/leadcrawler.py"
            with urllib.request.urlopen(urllib.request.Request(
                    url, headers={"User-Agent": "walkcroc-update"}), timeout=60) as r:
                text = r.read().decode("utf-8")
            compile(text, "leadcrawler.py", "exec")  # syntax-check before swap
            target = Path(__file__).resolve()
            shutil.copy2(target, target.with_name(f"leadcrawler.py.bak-{ts}"))
            tmp = target.with_name(f".leadcrawler.py.tmp-{ts}")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, target)  # atomic: a crash never leaves a truncated file
            print(f"single-file updated: {target} (backup leadcrawler.py.bak-{ts})")
        else:
            url = f"https://codeload.github.com/{repo}/tar.gz/refs/heads/{branch}"
            with urllib.request.urlopen(urllib.request.Request(
                    url, headers={"User-Agent": "walkcroc-update"}), timeout=120) as r:
                blob = r.read()
            prefix = f"{repo.split('/')[1]}-{branch}/"
            stage = root / f".update-stage-{ts}"
            stage.mkdir(parents=True)
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
                for m in tf.getmembers():
                    rel = m.name[len(prefix):] if m.name.startswith(prefix) else ""
                    if rel.startswith(("src/",)) or rel in ("leadcrawler.py", "build_singlefile.py", "pyproject.toml"):
                        tf.extract(m, stage, filter="data")
            staged = stage / prefix
            for py in staged.rglob("*.py"):  # compile-check the whole staged tree first
                compile(py.read_text(encoding="utf-8"), str(py), "exec")
            if (root / "src").exists():
                shutil.move(str(root / "src"), str(root / f"src.bak-{ts}"))
            shutil.move(str(staged / "src"), str(root / "src"))
            for name in ("leadcrawler.py", "build_singlefile.py", "pyproject.toml"):
                if (staged / name).exists():
                    shutil.copy2(staged / name, root / name)
            shutil.rmtree(stage, ignore_errors=True)
            for cache in (root / "src").rglob("__pycache__"):
                shutil.rmtree(cache, ignore_errors=True)
            print(f"package updated under {root} (backup src.bak-{ts})")
        stamp_file.write_text((remote_sha or f"unknown-{ts}") + "\n", encoding="utf-8")
    except Exception as e:  # noqa: BLE001 - failed update must leave the old code intact
        if stage is not None:
            shutil.rmtree(stage, ignore_errors=True)
        print(f"update failed, old code untouched: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    if args.restart:
        out_dir = Path(args.out_dir) if args.out_dir else _default_out_dir()
        _walker_restart(out_dir)
    else:
        print("restart the walker to run the new code (or rerun with --restart)")
    return 0


