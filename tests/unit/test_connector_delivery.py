"""Exercise the server transaction and live probe contract without any live access."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from deploy import activate, check_merge, notify, probe


def test_only_the_exact_merge_into_this_repository_can_ship():
    sha = "a" * 40
    base = {"ref": "main", "repo": {"full_name": activate.REPO}}
    merged = {
        "base": base,
        "state": "closed",
        "merged_at": "2026-12-27T00:00:00Z",
        "merge_commit_sha": sha,
    }
    assert check_merge.merged_into_main([merged], sha, activate.REPO)
    assert not check_merge.merged_into_main([], sha, activate.REPO)
    for change in (
        {"state": "open"},
        {"merged_at": None},
        {"merge_commit_sha": "b" * 40},
        {"base": {**base, "ref": "development"}},
        {"base": {**base, "repo": {"full_name": "other/repo"}}},
    ):
        assert not check_merge.merged_into_main([{**merged, **change}], sha, activate.REPO)


@pytest.mark.parametrize(
    ("effects", "expected"),
    [
        ([None], "deployed"),
        ([RuntimeError(), None], "rolled_back"),
        ([TimeoutError(), RuntimeError()], "rollback_failed"),
    ],
)
def test_transaction(monkeypatch, effects, expected):
    switch = Mock(side_effect=effects)
    save = Mock()
    monkeypatch.setattr(activate, "switch", switch)
    monkeypatch.setattr(activate, "save", save)
    assert activate.promote("old", "new") == expected
    if expected == "deployed":
        save.assert_called_once_with("new", "old")
        switch.assert_called_once_with("new")
    else:
        save.assert_not_called()
        assert switch.call_args_list == [call("new"), call("old")]


@pytest.mark.parametrize("value", ["latest", "sha256:123", "sha256:" + "0" * 64 + " --privileged"])
def test_digest_only(value):
    with pytest.raises(ValueError, match="unexpected"):
        activate.authorize("invalid", "activate", "a" * 40, value, "b" * 64)


def test_oidc_binding(monkeypatch):
    import jwt

    commit = "a" * 40
    image = "sha256:" + "b" * 64
    digest = "c" * 64
    claims = {
        "repository": activate.REPO,
        "repository_id": "1376163499",
        "ref": "refs/heads/main",
        "event_name": "push",
        "workflow_ref": activate.REPO + "/.github/workflows/ci.yml@refs/heads/main",
        "workflow_sha": commit,
        "sha": commit,
        "runner_environment": "github-hosted",
    }
    monkeypatch.setattr(jwt, "PyJWKClient", Mock())
    decode = Mock(return_value=claims)
    monkeypatch.setattr(jwt, "decode", decode)
    activate.authorize("token", "activate", commit, image, digest)
    assert decode.call_args.kwargs["audience"] == f"nc-mcp:activate:{commit}:{image}:{digest}"
    assert decode.call_args.kwargs["algorithms"] == ["RS256"]
    for field in claims:
        decode.return_value = {**claims, field: "unexpected"}
        with pytest.raises(ValueError, match="unexpected"):
            activate.authorize("token", "activate", commit, image, digest)
    decode.return_value = claims
    with pytest.raises(ValueError, match="unexpected"):
        activate.authorize("token", "verify", commit, image, digest)


def test_damaged_transfer_cannot_load(monkeypatch, tmp_path):
    import io

    monkeypatch.setattr(activate, "DATA", tmp_path)
    monkeypatch.setattr(activate, "authorize", Mock())
    docker = Mock()
    monkeypatch.setattr(activate, "docker", docker)
    for data in (b"incomplete", b"commit image digest proof\ntampered"):
        with pytest.raises(ValueError, match="unexpected"):
            activate.receive(io.BytesIO(data), "verify")
    docker.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_verify_requires_disabled_gate_and_explicit_pin(monkeypatch, tmp_path):
    monkeypatch.setattr(activate, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="unexpected"):
        activate.deploy({}, "verify")
    (tmp_path / "verify-commit").touch()
    (tmp_path / "enabled").touch()
    with pytest.raises(ValueError, match="unexpected"):
        activate.deploy({}, "verify")


def test_drift(tmp_path):
    with pytest.raises(ValueError, match="unexpected"):
        activate.environment({"Config": {}, "HostConfig": {}, "Mounts": []})
    (tmp_path / "checksums.json").write_text("{}")
    with pytest.raises(ValueError, match="unexpected"):
        activate.verify_backup(tmp_path)


def test_locked_recovery(monkeypatch, tmp_path):
    monkeypatch.setattr(activate, "ROOT", tmp_path)
    (tmp_path / "enabled").touch()
    with pytest.raises(ValueError, match="unexpected"):
        activate.recover({}, "recover")


def test_disabled_deployment(monkeypatch, tmp_path):
    monkeypatch.setattr(activate, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="unexpected"):
        activate.deploy({})


@pytest.mark.anyio
async def test_probe():
    client = AsyncMock()
    client.list_tools.return_value = SimpleNamespace(
        tools=[
            SimpleNamespace(name=name)
            for name in ["files_list", "deck_browse", "deck_manage", "deck_create_card"]
        ]
    )
    client.call_tool.side_effect = [
        SimpleNamespace(is_error=False, content=[SimpleNamespace(text=body)])
        for body in ['{"items":[],"count":0}', '{"results":[],"count":0}']
    ]
    await probe.verify(client)
    assert client.call_tool.await_args_list == [
        call("files_list", {"path": "/", "limit": 1}),
        call("deck_browse", {"level": "boards", "limit": 1}),
    ]
    client.call_tool.side_effect = [SimpleNamespace(is_error=True)]
    with pytest.raises(ValueError, match="tool error"):
        await probe.verify(client)


def test_report(monkeypatch):
    env = dict.fromkeys(
        [
            "GITHUB_SHA",
            "GITHUB_SERVER_URL",
            "GITHUB_REPOSITORY",
            "GITHUB_RUN_ID",
            "GITHUB_RUN_ATTEMPT",
            "DIGEST",
        ],
        "test@example.org",
    )
    env.update(RESULT="failure", ACTIVATION="rollback_failed", MAIL_PASSWORD="hidden")
    msg = notify.report(env)
    assert "Rollback fehlgeschlagen" in msg.get_content()
    assert "hidden" not in msg.as_string()
    assert msg["From"] == "noreply@tharra.com"
    assert msg["To"] == "marco@tharra.com"
    from unittest.mock import ANY, MagicMock

    factory = MagicMock()
    monkeypatch.setattr(notify.smtplib, "SMTP", factory)
    with pytest.raises(ValueError, match="credentials"):
        notify.deliver(env)
    factory.assert_not_called()
    notify.deliver({**env, "MAIL_USERNAME": "sender"})
    factory.assert_called_once_with("mail.tharra.com", 587, timeout=20)
    smtp = factory.return_value.__enter__.return_value
    assert smtp.method_calls == [
        call.starttls(context=ANY),
        call.login("sender", "hidden"),
        call.send_message(ANY),
    ]
    assert smtp.send_message.call_args.args[0]["To"] == "marco@tharra.com"


def test_manual_mail_uses_same_addresses_without_deployment_inputs():
    message = notify.report(
        {
            "RESULT": "mail-test",
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": "example/connector",
            "GITHUB_RUN_ID": "42",
            "GITHUB_RUN_ATTEMPT": "1",
        }
    )
    assert message["From"] == "noreply@tharra.com"
    assert message["To"] == "marco@tharra.com"
    assert "Mailversandtest" in message["Subject"]
    assert "kein Deployment" in message.get_content()
    assert "/actions/runs/42/attempts/1" in message.get_content()


def test_wal_capture_must_be_self_contained(tmp_path):
    import sqlite3
    import tarfile
    from contextlib import closing

    bundle = tmp_path / "backup.tar"
    dbfile = tmp_path / "example"
    with closing(sqlite3.connect(dbfile)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE fixture (value TEXT)")
    with tarfile.open(bundle, "w") as archive:
        for name in ("data", "auth"):
            archive.add(dbfile, arcname=name)
    activate.verify_volume(bundle)
    with tarfile.open(bundle, "a") as archive:
        archive.add(dbfile, arcname="data-wal")
    with pytest.raises(ValueError, match="unexpected"):
        activate.verify_volume(bundle)


@pytest.mark.parametrize("command", ["verify", "activate", "shell"])
def test_remote_command_dispatch(tmp_path, command):
    import os
    import subprocess
    import sys

    if sys.platform != "linux":
        pytest.skip("Server uses fcntl")
    (tmp_path / "state.json").write_text("{}")
    script = """
import os, sys
from pathlib import Path
from deploy import activate
activate.DATA = Path(sys.argv.pop())
os.getuid = lambda: 1004
activate.deploy = lambda state, mode: mode
print(activate.main())
"""
    result = subprocess.run(  # noqa: S603 - fixed in-process test fixture
        [sys.executable, "-c", script, command, str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        env=os.environ.copy(),
    )
    if command == "shell":
        assert result.returncode != 0
    else:
        assert result.stdout.strip() == command


@pytest.mark.parametrize("layout", ["classic", "containerd", "tampered"])
def test_image_identity_before_import(tmp_path, monkeypatch, layout):
    import hashlib
    import io
    import json
    import tarfile

    commit = "a" * 40
    blob = b"manifest"
    image = "sha256:" + hashlib.sha256(b"config" if layout == "classic" else blob).hexdigest()
    files = {
        "manifest.json": b'[{"Config":"config.json"}]',
        "config.json": b"config",
        "index.json": json.dumps({"manifests": [{"digest": image}]}).encode(),
        "blobs/sha256/" + image[7:]: b"wrong" if layout == "tampered" else blob,
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        for name, body in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(body)
            archive.addfile(item, io.BytesIO(body))
    digest = hashlib.sha256(buf.getvalue()).hexdigest()
    stream = io.BytesIO(f"{commit} {image} {digest} token\n".encode() + buf.getvalue())
    labels = {
        "org.opencontainers.image.revision": commit,
        "org.opencontainers.image.source": "https://github.com/" + activate.REPO,
    }
    docker = Mock(
        side_effect=[
            b"",
            json.dumps([{"Id": image, "Architecture": "amd64", "Config": {"Labels": labels}}]),
        ]
    )
    monkeypatch.setattr(activate, "DATA", tmp_path)
    monkeypatch.setattr(activate, "authorize", Mock())
    monkeypatch.setattr(activate, "docker", docker)
    if layout == "tampered":
        with pytest.raises(ValueError, match="unexpected"):
            activate.receive(stream, "verify")
        docker.assert_not_called()
    else:
        assert activate.receive(stream, "verify") == (commit, image)
        assert docker.call_args_list[0].args[:2] == ("image", "load")
        assert docker.call_args_list[1].args == ("image", "inspect", image)
