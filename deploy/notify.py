"""Send a report without logs, commit subjects or raw SSH output."""

import os
import smtplib
import ssl
import sys
from datetime import datetime
from email.message import EmailMessage
from zoneinfo import ZoneInfo


def report(env):
    msg = EmailMessage()
    msg["From"] = "noreply@tharra.com"
    msg["To"] = "marco@tharra.com"
    if env["RESULT"] == "mail-test":
        msg["Subject"] = "Nextcloud MCP Connector - Mailversandtest"
        stamp = datetime.now(ZoneInfo("Europe/Berlin"))
        msg.set_content(
            f"Hallo Marco,\n\ndiese Testmail wurde über GitHub Actions versendet.\n"
            f"Es wurde kein Deployment ausgelöst.\n\n{stamp:%d.%m.%Y %H:%M:%S %Z}\n"
            f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}/actions/runs/"
            f"{env['GITHUB_RUN_ID']}/attempts/{env['GITHUB_RUN_ATTEMPT']}"
        )
        return msg
    msg["Subject"] = f"Nextcloud MCP Connector - Deployment {env['RESULT']}"
    outcome = {
        "rolled_back": "Rollback erfolgreich und geprüft",
        "rollback_failed": "Rollback fehlgeschlagen! Manuelle Wiederherstellung erforderlich.",
        "deployed": "Version aktiv und geprüft. Kein Rollback.",
    }.get(env["ACTIVATION"], "Aktivierung nicht bestätigt. Serverstand prüfen.")
    stamp = datetime.now(ZoneInfo("Europe/Berlin"))
    msg.set_content(
        f"{msg['Subject']}\n{stamp:%d.%m.%Y %H:%M:%S %Z}\n"
        f"Commit {env['GITHUB_SHA']}\n{env['DIGEST']}\n{outcome}\n"
        f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}/actions/runs/"
        f"{env['GITHUB_RUN_ID']}/attempts/{env['GITHUB_RUN_ATTEMPT']}"
    )
    return msg


def deliver(env):
    if not env.get("MAIL_USERNAME") or not env.get("MAIL_PASSWORD"):
        raise ValueError("Missing SMTP credentials")
    message = report(env)
    with smtplib.SMTP("mail.tharra.com", 587, timeout=20) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(env["MAIL_USERNAME"], env["MAIL_PASSWORD"])
        smtp.send_message(message)


if __name__ == "__main__":
    try:
        deliver(os.environ)
    except Exception:
        sys.exit("::error::Deployment mail failed. Check mail settings.")
