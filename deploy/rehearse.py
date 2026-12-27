"""Run only on a fresh hosted CI runner with disposable containers and data."""

import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from deploy import activate as app


def exercise(root):
    app.DATA = root
    app.ROOT = root
    app.RUNTIME = root
    app.NAME = "nc-mcp-rehearsal"
    app.VOLUME = app.NAME + "_data"
    name = app.NAME
    volume = app.VOLUME
    run = app.docker
    check = app.check
    check(not run("ps", "-aq", "--filter", "name=^/" + name + "$"))
    check(not run("volume", "ls", "-q", "--filter", "name=^" + volume + "$"))
    # Reuse the production image layout with a harmless local process instead of FRP.
    recipe = f"""FROM connector-check:local
USER root
RUN mkdir -p /certs/frp /{volume} && touch /certs/frp/fixture /{volume}/record
RUN chown -R 10001:10001 /{volume}
RUN printf '#!/bin/sh\\nexec sleep 3600\\n' > /entrypoint.sh && chmod +x /entrypoint.sh
USER 10001:10001
HEALTHCHECK --interval=1s --timeout=2s CMD test -f /certs/frp/fixture
"""
    run("build", "-t", "fixture:old", "-", data=recipe.encode())
    run("build", "-t", "fixture:new", "-", data=(recipe + "LABEL version=new\n").encode())
    env = dict.fromkeys(app.APP_KEYS, "fixture")
    env.update(APP_ID="mcp_connector", APP_PERSISTENT_STORAGE="/" + volume)
    args = [part for key, value in env.items() for part in ("-e", f"{key}={value}")]
    run(
        "run",
        "-d",
        "--name",
        name,
        "--hostname",
        "mcp_connector",
        "--network",
        "host",
        "--restart",
        "unless-stopped",
        "--oom-score-adj",
        "200",
        "--mount",
        f"type=volume,source={volume},target=/{volume}",
        *args,
        "fixture:old",
    )
    seed = """
import sys,sqlite3
for key in ("record","auth"):
    with sqlite3.connect(sys.argv[1]+"/"+key) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE fixture (value TEXT)")
        db.execute("INSERT INTO fixture VALUES ('persisted')")
"""
    run("exec", name, "python", "-c", seed, "/" + volume)
    record = run("exec", name, "cat", "/" + volume + "/record")
    check(record.startswith(b"SQLite format 3"))
    run("exec", "-u", "0", name, "sh", "-c", "echo cert > /certs/frp/fixture")
    with patch.object(app, "probe"):
        app.baseline()
        source = app.inspect(name)
        old = app.snapshot(source)
        folder = root / "baseline"
        certs = {p: (folder / (Path(p).name + ".tar")).read_bytes() for p in app.CERTS}
        new = app.prepare("fixture:new", source, certs, upgrade=True)
        check(app.environment(app.inspect(new["id"]))[app.REQUIRE_ADMIN_CONFIG] == "1")
        (root / "transaction.json").write_text(json.dumps([old["id"], new["id"]]))
        real_health = app.healthy

        def reject_candidate(release):
            real_health(release)
            if release == new:
                raise RuntimeError("forced post-start failure")

        with patch.object(app, "healthy", reject_candidate):
            check(app.promote(old, new) == "rolled_back")
        check(app.snapshot(app.inspect(name)) == old)
        check(app.promote(old, new) == "deployed")
        check(run("exec", name, "cat", "/certs/frp/fixture").strip() == b"cert")
        check(run("exec", name, "cat", "/" + volume + "/record") == record)
        check(app.recover(json.loads((root / "state.json").read_text()), "previous") == "restored")
        check(app.snapshot(app.inspect(name)) == old)
        # Simulate loss of only the disposable containers and their test volume.
        run("stop", old["id"])
        run("rename", old["id"], "original-fixture")
        run("rm", old["id"], new["id"])
        run("volume", "rm", volume)
        check(app.rebuild(folder) == "restored")
        check(run("exec", name, "cat", "/" + volume + "/record") == record)
        owner = run("exec", name, "stat", "-c", "%u", "/" + volume + "/record")
        check(owner.strip() == b"10001")
        print("Image, certificates, volume, automatic rollback and manual recovery verified")


if __name__ == "__main__":
    app.check(
        os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
    )
    fixture = Path("tests/compat/admin_restart.py").read_text()
    for policy in ("on", "on", "off"):
        cid = (
            app.docker(
                "create",
                "--network",
                "none",
                "--entrypoint",
                "python",
                "-e",
                app.REQUIRE_ADMIN_CONFIG + "=1",
                "-e",
                "TEST_POLICY=" + policy,
                "connector-check:local",
                "-c",
                fixture,
            )
            .decode()
            .strip()
        )
        try:
            for _ in range(2):
                result = app.docker("start", "-a", cid)
                app.check(("Deck fixture passed " + policy).encode() in result)
        finally:
            app.docker("rm", cid)
    with tempfile.TemporaryDirectory() as work:
        exercise(Path(work))
