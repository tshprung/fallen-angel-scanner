"""Deliver one combined scanner digest to the configured inbox."""
import argparse
from datetime import date, datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from email.utils import format_datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import smtplib
import ssl
from time import monotonic

from fallen_angel_scanner import SMTP_SERVER, SMTP_PORT
from recovery_watch import compose_digest, latest_session
from recovery_business import business_context
from recovery_followup import release_context, usage_line
from recovery_external import enrich
from sec_filings import SecClient
from ai_research import atomic_json


def session_ready(now, state):
    session = latest_session(now).isoformat()
    completed = state.get("last_completed_delivery_session") or state["preview_through"]
    return session > completed


def record_completion(state_path, coverage_path=None):
    state = json.loads(state_path.read_text(encoding="utf-8"))
    # A queued follow-up is acknowledged before a later scan can advance last_scan.
    session = (json.loads(coverage_path.read_text(encoding="utf-8"))["date"]
               if coverage_path is not None else state["last_scan"])
    if session != state["last_scan"] or session < state.get("last_completed_delivery_session", ""):
        raise ValueError("Scan coverage does not match the delivery session")
    state["last_completed_delivery_session"] = session
    atomic_json(state_path, state)


def queue_message(kind, directory, pending):
    rows = json.loads((directory / (kind + ".json")).read_text(encoding="utf-8"))["rows"]
    if not rows and kind != "digest":
        print(f"No {kind} updates to email.")
        return
    if pending.exists():
        raise RuntimeError("Previous delivery is still pending")
    pending.parent.mkdir(parents=True, exist_ok=True)
    pending.write_bytes((directory / (kind + ".eml")).read_bytes())


def smtp(pending=None):
    sender, recipient = (os.environ[k].strip() for k in ("SENDER_EMAIL", "RECEIVER_EMAIL"))
    if not sender or not recipient:
        raise ValueError("Missing sender or recipient")
    if any(c in sender + recipient for c in "\r\n"):
        raise ValueError("Unexpected line break inside an email address")
    with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=40) as server:
        server.starttls(context=ssl.create_default_context())
        server.login(sender, os.environ["SENDER_PASSWORD"])
        if pending is None:
            code, _ = server.noop()
            if code != 250:
                raise RuntimeError("SMTP readiness check failed")
            print("Mail server accepted authenticated readiness check.")
            return
        raw = pending.read_bytes()
        msg = BytesParser(policy=policy.SMTP).parsebytes(raw)
        msg["From"], msg["To"] = sender, recipient
        msg["Date"] = format_datetime(datetime.now(timezone.utc))
        msg["Message-ID"] = f"<{sha256(raw).hexdigest()}@{sender.split('@')[-1]}>"
        if server.send_message(msg):
            raise RuntimeError("Mail server refused a recipient")
        print(f"Mail server accepted the {pending.stem} email.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["ready", "verify", "send", "queue", "complete", "complete-queued"])
    parser.add_argument("--kind", choices=["digest"])
    args = parser.parse_args()
    state_path = Path("recovery_watch_state.json")
    if args.action == "ready":
        state = json.loads(state_path.read_text(encoding="utf-8"))
        print("true" if session_ready(datetime.now(timezone.utc), state) else "false")
    elif args.action == "complete":
        record_completion(state_path, Path("data/recovery/coverage.json"))
    elif args.action == "complete-queued":
        if not Path("recovery_pending/digest.eml").is_file():
            parser.error("No queued digest to acknowledge")
        record_completion(state_path)
    elif args.action == "verify":
        smtp()
    else:
        if not args.kind:
            parser.error("--kind required for delivery")
        path = Path("recovery_pending") / (args.kind + ".eml")
        if args.action == "queue":
            directory = Path("data/recovery")
            state = json.loads(state_path.read_text(encoding="utf-8"))
            now = datetime.now(timezone.utc)
            sec = SecClient()
            cutoff = (now.date()-timedelta(days=120)).isoformat()
            cache = {t:v for t,v in state.get("release_notes",{}).items() if v["date"] >= cutoff}
            web_cache = {t:v for t,v in state.get("external_reviews",{}).items() if v["checked"] >= cutoff}
            deadline = monotonic() + 10 * 60
            session,tickers = compose_digest(directory, now, state.get("last_shown"),
                                             business_lookup=business_context,
                                             release_lookup=lambda t,q: (release_context(t,now,q,cache,sec)
                                                                         if monotonic() < deadline else {}),
                                             external_lookup=lambda rows: enrich(rows,web_cache,now.date()),
                                             usage_lookup=lambda: usage_line(now),
                                             history=state.setdefault("digest_history",{}))
            state["external_reviews"] = web_cache
            state["release_notes"] = cache
            queue_message(args.kind, directory, path)
            cutoff = (date.fromisoformat(session)-timedelta(days=45)).isoformat()
            last_shown = {k:v for k,v in state.get("last_shown",{}).items() if v>=cutoff}
            last_shown.update(dict.fromkeys(tickers,session))
            state["last_shown"] = last_shown
            atomic_json(state_path,state)
        else:
            smtp(path)
