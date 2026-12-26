"""Root-owned entrypoint. No shell, compose paths or flags from the caller."""

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path("/opt/nc-mcp")
IMAGE = "ghcr.io/ddb69/mcp_connector@"
STATE = ROOT / "state.json"


def run(*args, timeout=90):
    return subprocess.run(  # noqa: S603
        args,
        check=True,
        timeout=timeout,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        text=True,
    ).stdout.strip()


def compose(release, *args):
    config = ROOT / "configs" / release["config"]
    return run(
        "/usr/bin/docker",
        "compose",
        "--project-directory",
        str(config),
        "-f",
        str(config / "compose.yml"),
        "-f",
        str(ROOT / "image.yml"),
        *args,
    )


def select(release):
    # The base configuration contains the audited Compose project name and service.
    os.environ["CONNECTOR_IMAGE"] = release["image"]
    content = compose(release, "config", "--format", "json")
    model = json.loads(content)
    if model["services"]["connector"]["image"] != release["image"]:
        raise ValueError("unexpected image")
    checksum = hashlib.sha256(content.encode()).hexdigest()
    if release.get("checksum", checksum) != checksum:
        raise ValueError("configuration drift")
    release["checksum"] = checksum
    return model["name"]


def inspect(*args):
    return run("/usr/bin/docker", "inspect", "--format", *args)


def healthy(release):
    select(release)
    expected = inspect("{{.Id}}", release["image"])
    for attempt in range(5):
        try:
            cid = compose(release, "ps", "-q", "connector")
            if cid and inspect(
                "{{.Image}} {{.State.Running}} {{if .State.Health}}{{.State.Health.Status}}{{end}}",
                cid,
            ) in (expected + " true", expected + " true healthy"):
                run(str(ROOT / ".venv/bin/python"), "-I", str(ROOT / "probe.py"), timeout=25)
                return
        except subprocess.SubprocessError:
            pass
        if attempt < 4:
            time.sleep(6)
    raise RuntimeError("unhealthy")


def switch(release):
    select(release)
    compose(release, "up", "-d", "--no-deps", "--no-build", "--pull", "never", "connector")
    healthy(release)


def save(current, previous):
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps({"current": current, "previous": previous}, indent=2))
    temp.replace(STATE)


def promote(old, new):
    try:
        switch(new)
        save(new, old)
    except Exception:
        try:
            switch(old)
        except Exception:
            return "rollback_failed"
        return "rolled_back"
    return "deployed"


def candidate(digest):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("invalid digest")
    config = (ROOT / "approved-config").read_text().strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", config):
        raise ValueError("invalid config")
    return {"image": IMAGE + digest, "config": config}


def main():
    import fcntl

    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    os.umask(0o077)
    os.chdir(ROOT)
    os.environ.clear()
    os.environ.update(PATH="/usr/bin:/bin", HOME="/root")
    with (ROOT / "deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if sys.argv[1:] == ["baseline"]:
            if STATE.exists():
                raise ValueError("already initialized")
            initial = json.loads((ROOT / "baseline.json").read_text())
            healthy(initial)
            save(initial, None)
            return "baseline"
        state = json.loads(STATE.read_text())
        old = state["current"]
        if sys.argv[1:] in (["recover"], ["previous"]):
            target = old if sys.argv[1] == "recover" else state["previous"]
            switch(target)
            if target != old:
                save(target, old)
            return "restored"
        if sys.argv[1:] or not (ROOT / "enabled").is_file():
            raise ValueError("disabled")
        new = candidate(sys.stdin.readline(74).rstrip("\n"))
        healthy(old)
        if select(old) != select(new):
            raise ValueError("project changed")
        run("/usr/bin/docker", "pull", new["image"], timeout=180)
        if new == old:
            return "deployed"
        return promote(old, new)


if __name__ == "__main__":
    try:
        result = main()
    except Exception:
        sys.exit("preflight_or_recovery_failed")
    print(result)
    sys.exit(0 if result in ("baseline", "deployed", "restored") else 1)
