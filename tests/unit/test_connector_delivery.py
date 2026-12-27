"""Exercise the server transaction and live probe contract without any live access."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from deploy import activate, notify, probe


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
    with pytest.raises(ValueError, match="digest"):
        activate.candidate(value)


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
