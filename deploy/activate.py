"""Connector helper for the existing rootless AppAPI daemon owner."""

import base64
import hashlib
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import closing
from pathlib import Path

ROOT = Path("/home/ouroboros/.local/lib/nc-mcp")
DATA = Path("/home/ouroboros/.local/state/nc-mcp")
RUNTIME = Path("/run/user/1004")
NAME = "nc_app_mcp_connector"
VOLUME = NAME + "_data"
IMAGE = "ghcr.io/ddb69/mcp_connector@"
CERTS = ("/certs/frp", "/usr/local/share/ca-certificates")
APP_KEYS = {
    "AA_VERSION",
    "APP_DISPLAY_NAME",
    "APP_HOST",
    "APP_ID",
    "APP_PERSISTENT_STORAGE",
    "APP_PORT",
    "APP_SECRET",
    "APP_VERSION",
    "COMPUTE_DEVICE",
    "HP_FRP_ADDRESS",
    "HP_FRP_PORT",
    "HP_SHARED_KEY",
    "NC_MCP_PUBLIC_URL",
    "NEXTCLOUD_URL",
}


def docker(*args, data=None, timeout=90):
    return subprocess.run(  # noqa: S603
        ["/usr/bin/docker", *args],
        input=data or b"",
        check=True,
        timeout=timeout,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ).stdout


def inspect(container):
    return json.loads(docker("container", "inspect", container))[0]


def check(condition):
    if not condition:
        raise ValueError("unexpected deployment state")


def candidate(digest):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("invalid digest")
    return IMAGE + digest


def pull(image, token):
    check(0 < len(token) < 2048 and token.isascii() and token.isprintable())
    with tempfile.TemporaryDirectory(dir=RUNTIME) as folder:
        auth = base64.b64encode(("ddb69:" + token).encode()).decode()
        (Path(folder) / "config.json").write_text(
            json.dumps({"auths": {"ghcr.io": {"auth": auth}}})
        )
        docker("--config", folder, "pull", image, timeout=180)
    return json.loads(docker("image", "inspect", image))[0]["Id"]


def environment(obj):
    cfg = obj["Config"]
    host = obj["HostConfig"]
    mounts = obj["Mounts"]
    check(
        len(mounts) == 1
        and mounts[0]["Type"] == "volume"
        and mounts[0]["Name"] == VOLUME
        and mounts[0]["Destination"] == "/" + VOLUME
        and mounts[0]["RW"]
    )
    check(
        cfg["User"] == "10001:10001"
        and cfg["Hostname"] == "mcp_connector"
        and cfg["Entrypoint"] == ["/entrypoint.sh", "nc-mcp-exapp"]
        and not cfg["Cmd"]
    )
    check(
        host["NetworkMode"] == "host"
        and host["RestartPolicy"]["Name"] == "unless-stopped"
        and host["OomScoreAdj"] == 200
        and not host["Privileged"]
        and not host["CapAdd"]
        and not host["Devices"]
        and not host["Binds"]
        and not host["SecurityOpt"]
    )
    values = dict(e.split("=", 1) for e in cfg["Env"])
    check(set(values) == APP_KEYS | {"LANG", "GPG_KEY", "PATH", "PYTHON_VERSION", "PYTHON_SHA256"})
    check(values["APP_ID"] == "mcp_connector" and values["APP_PERSISTENT_STORAGE"] == "/" + VOLUME)
    check(all("\n" not in v and "\r" not in v for v in values.values()))
    return {key: values[key] for key in sorted(APP_KEYS)}


def snapshot(obj):
    return {
        "id": obj["Id"],
        "image": obj["Image"],
        "config": hashlib.sha256(json.dumps(environment(obj), sort_keys=True).encode()).hexdigest(),
    }


def capture(cid, path):
    return docker("cp", "-a", cid + ":" + path, "-")


def inject(cid, path, content):
    docker("cp", "-a", "-", cid + ":" + str(Path(path).parent), data=content)


def prepare(image, source, certs):
    values = environment(source)
    docker("volume", "inspect", VOLUME)
    with tempfile.TemporaryDirectory(dir=RUNTIME) as folder:
        env = Path(folder) / "app.env"
        env.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
        cid = (
            docker(
                "create",
                "--hostname",
                "mcp_connector",
                "--network",
                "host",
                "--oom-score-adj",
                "200",
                "--restart",
                "unless-stopped",
                "--mount",
                f"type=volume,source={VOLUME},target=/{VOLUME}",
                "--env-file",
                str(env),
                "--pull",
                "never",
                image,
            )
            .decode()
            .strip()
        )
    try:
        check(environment(inspect(cid)) == values)
        for path in CERTS:
            inject(cid, path, certs[path])
        return snapshot(inspect(cid))
    except Exception:
        docker("rm", cid)
        raise


def probe():
    # Keep the check independent of the candidate. Run the SDK from the saved baseline.
    sdk = json.loads((DATA / "baseline/inspect.json").read_text())["Image"]
    docker(
        "run",
        "--rm",
        "--network",
        "host",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pull",
        "never",
        "-i",
        "--entrypoint",
        "/app/.venv/bin/python",
        sdk,
        "-I",
        "-B",
        "-c",
        (ROOT / "probe.py").read_text(),
        data=(DATA / "probe.json").read_bytes(),
        timeout=30,
    )


def healthy(release):
    for attempt in range(7):
        obj = inspect(NAME)
        check(snapshot(obj) == release)
        if obj["State"]["Running"] and obj["State"]["Health"]["Status"] == "healthy":
            try:
                probe()
                return
            except subprocess.SubprocessError:
                pass
        if attempt < 6:
            time.sleep(8)
    raise RuntimeError("unhealthy")


def save(current, previous):
    temp = DATA / "state.tmp"
    temp.write_text(json.dumps({"current": current, "previous": previous}, indent=2))
    temp.replace(DATA / "state.json")


def switch(release):
    target = inspect(release["id"])
    check(snapshot(target) == release)
    # Only displace a container recorded in this transaction.
    occupied = (
        docker("ps", "-aq", "--no-trunc", "--filter", "name=^/" + NAME + "$").decode().strip()
    )
    if occupied and occupied != release["id"]:
        allowed = json.loads((DATA / "transaction.json").read_text())
        check(occupied in allowed)
        docker("stop", occupied)
        docker("rename", occupied, "retained-" + occupied)
    if target["Name"] != "/" + NAME:
        docker("rename", target["Id"], NAME)
    docker("start", target["Id"])
    healthy(release)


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


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def backup(folder, obj):
    release = snapshot(obj)
    folder.mkdir(mode=0o700)
    (folder / "inspect.json").write_text(json.dumps(obj))
    docker("image", "save", "-o", str(folder / "image.tar"), obj["Image"], timeout=240)
    for path in (*CERTS, "/" + VOLUME):
        content = capture(obj["Id"], path)
        check(len(content) > 1024)
        (folder / (Path(path).name + ".tar")).write_bytes(content)
    check(capture(obj["Id"], "/" + VOLUME) == (folder / (VOLUME + ".tar")).read_bytes())
    check(snapshot(inspect(NAME)) == release)
    manifest = {p.name: checksum(p) for p in folder.iterdir()}
    (folder / "checksums.json").write_text(json.dumps(manifest))
    verify_backup(folder)


def verify_volume(path):
    # The audited volume has two standalone SQLite files. Never ignore a live WAL.
    with tarfile.open(path, "r:") as bundle, tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        entries = [m for m in bundle if not m.isdir()]
        check(len(entries) == 2 and all(m.isfile() for m in entries))
        for index, member in enumerate(entries):
            stream = bundle.extractfile(member)
            check(stream is not None)
            copy = Path(tmp) / str(index)
            copy.write_bytes(stream.read())
            with copy.open("rb") as source:
                check(source.read(16) == b"SQLite format 3\x00")
            with closing(sqlite3.connect(copy.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA temp_store=MEMORY")
                check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)])


def verify_backup(folder):
    expected = json.loads((folder / "checksums.json").read_text())
    check(
        set(expected)
        == {"inspect.json", "image.tar", "frp.tar", "ca-certificates.tar", VOLUME + ".tar"}
    )
    check(all(checksum(folder / name) == value for name, value in expected.items()))
    verify_volume(folder / (VOLUME + ".tar"))


def baseline():
    check(not (DATA / "state.json").exists())
    current = inspect(NAME)
    folder = DATA / "baseline"
    if not folder.exists():
        with tempfile.TemporaryDirectory(dir=DATA) as stage:
            backup(Path(stage) / "complete", current)
            (Path(stage) / "complete").rename(folder)
    verify_backup(folder)
    original = snapshot(json.loads((folder / "inspect.json").read_text()))
    check(snapshot(current) == original)
    healthy(original)
    save(original, None)


def rebuild(folder):
    """Offline baseline restoration on a replacement daemon, never overwrite a volume."""
    check(not (ROOT / "enabled").exists())
    verify_backup(folder)
    check(not docker("ps", "-aq", "--filter", "name=^/" + NAME + "$"))
    check(not docker("volume", "ls", "-q", "--filter", "name=^" + VOLUME + "$"))
    obj = json.loads((folder / "inspect.json").read_text())
    environment(obj)
    docker("image", "load", "-i", str(folder / "image.tar"), timeout=240)
    docker("volume", "create", VOLUME)
    certs = {p: (folder / (Path(p).name + ".tar")).read_bytes() for p in CERTS}
    restored = prepare(obj["Image"], obj, certs)
    inject(restored["id"], "/" + VOLUME, (folder / (VOLUME + ".tar")).read_bytes())
    switch(restored)
    save(restored, None)
    return "restored"


def recover(state, command):
    check(not (ROOT / "enabled").exists())
    old = state["current"]
    target = state["previous"] if command == "previous" else old
    check(target)
    if command == "previous":
        (DATA / "transaction.json").write_text(json.dumps([old["id"], target["id"]]))
    switch(target)
    if target != old:
        save(target, old)
    return "restored"


def deploy(state):
    check((ROOT / "enabled").is_file())
    image = candidate(sys.stdin.readline(74).rstrip("\n"))
    token = sys.stdin.readline(2049).rstrip("\n")
    old = state["current"]
    healthy(old)
    image_id = pull(image, token)
    if image_id == old["image"]:
        return "deployed"
    source = inspect(NAME)
    check(snapshot(source) == old)
    certs = {path: capture(old["id"], path) for path in CERTS}
    new = prepare(image, source, certs)
    check(new["image"] == image_id)
    check(snapshot(inspect(NAME)) == old)
    (DATA / "transaction.json").write_text(json.dumps([old["id"], new["id"]]))
    return promote(old, new)


def main():
    import fcntl

    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    os.umask(0o077)
    check(os.getuid() == 1004)
    os.chdir(DATA)
    os.environ.clear()
    os.environ.update(
        PATH="/usr/bin:/bin",
        HOME="/home/ouroboros",
        DOCKER_HOST="unix://" + str(RUNTIME / "docker.sock"),
        XDG_RUNTIME_DIR=str(RUNTIME),
    )
    with (DATA / "deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if sys.argv[1:] == ["baseline"]:
            baseline()
            return "baseline"
        if sys.argv[1:] == ["rebuild"]:
            return rebuild(DATA / "baseline")
        state = json.loads((DATA / "state.json").read_text())
        if sys.argv[1:] in (["recover"], ["previous"]):
            return recover(state, sys.argv[1])
        check(not sys.argv[1:])
        return deploy(state)


if __name__ == "__main__":
    try:
        result = main()
    except Exception:
        sys.exit("preflight_or_recovery_failed")
    print(result)
    sys.exit(0 if result in ("baseline", "deployed", "restored") else 1)
