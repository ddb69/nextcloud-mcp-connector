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
    msg["From"] = env["MAIL_FROM"]
    msg["To"] = env["MAIL_TO"]
    if not env["MAIL_FROM"] or not env["MAIL_TO"]:
        raise ValueError("missing mail settings")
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


if __name__ == "__main__":
    try:
        message = report(os.environ)
        with smtplib.SMTP("mail.tharra.com", 587, timeout=20) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(os.environ["MAIL_USERNAME"], os.environ["MAIL_PASSWORD"])
            smtp.send_message(message)
    except Exception:
        sys.exit("::error::Deployment mail failed. Check mail settings.")
