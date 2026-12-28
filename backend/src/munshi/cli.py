"""Command-line entry point: ``munshi <command>``."""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine

from munshi import __version__
from munshi.domain.timeutil import LOCAL
from munshi.platform import migrate
from munshi.platform.bootstrap import open_database
from munshi.platform.config import SETTINGS_FILES, Settings
from munshi.platform.logging_setup import configure_logging, redact
from munshi.platform.security.credentials import DB_KEY, KeyringSecretStore, SecretStore
from munshi.sources import registry

log = logging.getLogger("munshi")


def _cmd_init(settings: Settings) -> int:
    from munshi.intake import senders as intake_senders
    from munshi.platform.db import make_session_factory
    from munshi.platform.security.auth import new_setup_code, user_exists

    store = KeyringSecretStore(settings.credential_service)
    engine = open_database(settings, store)
    try:
        migrate.upgrade(engine)
        log.info("database ready at revision %s", migrate.current_revision(engine))
        with make_session_factory(engine)() as db:
            needs_login = not user_exists(db)
            intake_senders.adopt(db, settings)  # a new install starts with no bank at all
            db.commit()
    finally:
        engine.dispose()
    print(f"Data directory: {settings.data_dir}")
    if needs_login:
        code = new_setup_code(store)
        print(f"Setup code for the first sign-in page: {code}")
        print("(Only someone who can see this console can create the login.)")
    print("Next: run `munshi recovery-kit --out <path>` and keep that file offline.")
    return 0


def _fingerprint_file(settings: Settings) -> Path:
    return settings.data_dir / "sources.fingerprint"


def _sources_changed(settings: Settings) -> bool:
    try:
        seen = _fingerprint_file(settings).read_text(encoding="utf-8").strip()
    except OSError:
        return False  # never recorded (a new install): nothing to compare with
    return seen != registry.fingerprint()


def _remember_sources(settings: Settings) -> None:
    _fingerprint_file(settings).write_text(registry.fingerprint(), encoding="utf-8")


def _snapshot_before_changes(settings: Settings, store: SecretStore, engine: Engine) -> None:
    """Copy the database before a migration or a statement re-read changes it."""
    from munshi.intake import statements as intake_statements
    from munshi.platform import backup
    from munshi.platform.db import make_session_factory, reader

    current, head = migrate.current_revision(engine), migrate.head_revision()
    if current is None:
        return  # a brand-new database has nothing to protect
    reason = None
    if current != head:
        reason = f"pre-migrate-{current}"
    else:
        with reader(make_session_factory(engine)) as db:
            if intake_statements.outdated(db):
                reason = "pre-reparse"
            elif _sources_changed(settings):
                reason = "pre-sources"
    key = store.get(DB_KEY)
    if reason and key:
        path = backup.snapshot(engine, key, settings.backups_dir, reason)
        log.info("snapshot before changing the database: %s", path.name)


def _serve_once(settings: Settings) -> None:
    import uvicorn

    from munshi import intake
    from munshi.api.app import create_app
    from munshi.intake import senders as intake_senders
    from munshi.intake import statements as intake_statements
    from munshi.jobs import Scheduler
    from munshi.ledger import pipeline
    from munshi.platform.db import make_session_factory, session_scope

    store = KeyringSecretStore(settings.credential_service)
    engine = open_database(settings, store)
    scheduler: Scheduler | None = None
    try:
        _snapshot_before_changes(settings, store, engine)
        migrate.upgrade(engine)
        factory = make_session_factory(engine)
        # Re-derive transactions at startup so classification improvements apply to stored data.
        with session_scope(factory) as db:
            intake_senders.adopt(db, settings)  # whose mail to read, before anything is read
            if count := intake_statements.reparse_outdated(db):
                log.info("re-read %d statement(s) with the updated parser", count)
            if _sources_changed(settings):
                # A source was added or changed since the last start: mail that no parser could
                # read before may be readable now.
                log.info("sources changed; reading stored messages again")
                intake.reparse_all(db)
            pipeline.rebuild(db, settings.thresholds)
        _remember_sources(settings)
        scheduler = Scheduler(settings, factory, store)
        scheduler.start()
        app = create_app(settings, factory, store=store, scheduler=scheduler)
        settings.start_error_file.unlink(missing_ok=True)
        log.info("serving on http://%s:%d", settings.host, settings.port)
        uvicorn.run(app, host=settings.host, port=settings.port, log_config=None)
    finally:
        if scheduler is not None:
            scheduler.stop()
        engine.dispose()


def _import_files(path: Path) -> list[Path]:
    if path.is_dir():
        return sorted([*path.glob("*.eml"), *path.glob("*.jsonl")])
    return [path]


def _email_items(path: Path) -> Iterator[dict[str, Any]]:
    """Messages from a ``.jsonl`` file, an ``.eml`` file, or a folder holding either."""
    import json

    from munshi.ingest import eml

    for file in _import_files(path):
        if file.suffix.lower() == ".eml":
            yield eml.read_eml(file)
            continue
        for line in file.read_text(encoding="utf-8-sig").splitlines():
            if line.strip():
                item: dict[str, Any] = json.loads(line)
                yield item


def _cmd_import_emails(
    settings: Settings, path: Path, delete_source: bool, trust_unverified: bool = False
) -> int:
    """Import alert emails from a file or folder: ``.eml`` messages, or JSON lines with
    {id, sender, subject, date, body} per line.

    For mail that reaches you some other way than the Gmail connection (any provider can save
    ``.eml`` files). Idempotent on the message id.

    Anyone can write any From address, so a mail is counted only if it carries
    ``authentication_results`` (its Authentication-Results header) written by a trusted receiving
    server and recording DMARC pass for the sender. Others are stored but not counted.
    ``trust_unverified`` is the owner vouching for where the files came from: mail with no
    header, or one from another server, is then counted too, unless its header shows no pass.
    Running the import again with it counts what an earlier run held back.
    """

    from munshi import intake
    from munshi.ingest import gmail
    from munshi.jobs import record_import
    from munshi.ledger import pipeline
    from munshi.platform.db import make_session_factory, session_scope
    from munshi.sources import registry

    engine = open_database(settings, KeyringSecretStore(settings.credential_service))
    migrate.upgrade(engine)
    factory = make_session_factory(engine)
    stats = {"lines": 0, "new": 0, "skipped_sender": 0, "unverified": 0, "now_counted": 0}
    try:
        with session_scope(factory) as db:
            for item in _email_items(path):
                stats["lines"] += 1
                sender = str(item["sender"]).strip().lower()
                if not (registry.email_source_for(sender) or registry.bank_for(sender)):
                    stats["skipped_sender"] += 1
                    continue
                received = datetime.fromisoformat(str(item["date"]).replace("Z", "+00:00"))
                if received.tzinfo is None:
                    raise ValueError(f"date without timezone in message {item['id']}")
                auth = (
                    str(item["authentication_results"])
                    if "authentication_results" in item
                    else None
                )
                if auth is not None and gmail.authserv_id(auth) in gmail.TRUSTED_AUTHSERV:
                    verified = gmail.dmarc_passed(auth, sender)
                else:
                    verified = trust_unverified and (
                        auth is None or gmail.dmarc_passed(auth, sender)
                    )
                    if not verified:
                        # Not kept: a later re-read would believe what an unknown server, or
                        # the sender, wrote in it.
                        auth = None
                stats["unverified"] += int(not verified)
                outcome = intake.ingest_email(
                    db,
                    source="gmail_import",
                    external_id=str(item["id"]),
                    sender=sender,
                    subject=str(item["subject"]),
                    body=str(item["body"]),
                    received_at=received,
                    verified=verified,
                    authentication_results=auth,
                )
                stats["new"] += int(outcome.created)
                if verified and trust_unverified and not outcome.created:
                    stats["now_counted"] += int(
                        intake.accept_unverified(
                            db,
                            external_id=str(item["id"]),
                            sender=sender,
                            body=str(item["body"]),
                        )
                    )
            rebuilt = pipeline.rebuild(db, settings.thresholds)
            stats["transactions"] = rebuilt.transactions
            stats["needs_review"] = rebuilt.needs_review
        record_import(factory, stats)
    finally:
        engine.dispose()
    print(f"Imported: {stats}")
    if stats["unverified"]:
        print(
            f"{stats['unverified']} message(s) are stored but not counted: nothing shows their "
            "sender is genuine.\nIf you saved these files from your own mailbox and trust them, "
            "run the import again with --trust-unverified."
        )
    if delete_source:
        if stats["unverified"] and not trust_unverified:
            print("The files are kept, so that you can do that.")
        else:
            # the plaintext export must not linger next to the encrypted database
            for file in _import_files(path):
                file.unlink()
    return 0


def _cmd_import_status(settings: Settings) -> int:
    """Print what the next incremental import should fetch (JSON, for scheduled tasks)."""
    import json
    from datetime import timedelta

    from sqlalchemy import func, select

    from munshi.ingest import gmail
    from munshi.platform.db import make_session_factory, reader
    from munshi.platform.models import Artifact, Txn
    from munshi.sources import registry

    store = KeyringSecretStore(settings.credential_service)
    engine = open_database(settings, store)
    try:
        with reader(make_session_factory(engine)) as db:
            is_email = Artifact.source != "statement"
            newest = db.scalar(select(func.max(Artifact.received_at)).where(is_email))
            emails = db.scalar(select(func.count()).select_from(Artifact).where(is_email)) or 0
            review = db.scalar(
                select(func.count()).select_from(Txn).where(Txn.needs_review.is_(True))
            )
    finally:
        engine.dispose()
    # Ask Gmail from one day before the newest stored alert: delayed alerts are caught and
    # anything fetched twice is skipped by message id.
    since = (newest - timedelta(days=1)).date().isoformat() if newest else None
    print(
        json.dumps(
            {
                "newest_alert_utc": newest.isoformat() if newest else None,
                "search_after": since.replace("-", "/") if since else None,
                "emails_stored": emails,
                "needs_review": review,
                "senders": registry.email_senders(),
                "import_folder": str(settings.data_dir / "imports"),
                # When true the app fetches mail itself: a scheduled import can stop here.
                "gmail_sync_connected": gmail.is_connected(store),
            }
        )
    )
    return 0


def _record_start_error(settings: Settings, reason: str) -> None:
    """Leave the reason the server can't start where scripts/windows/status.ps1 shows it."""
    stamp = datetime.now(UTC).astimezone().isoformat(timespec="seconds")
    try:
        settings.start_error_file.parent.mkdir(parents=True, exist_ok=True)
        settings.start_error_file.write_text(f"{stamp} {redact(reason)}\n", encoding="utf-8")
    except OSError:
        log.warning("could not write %s", settings.start_error_file)


def _cmd_serve(settings: Settings) -> int:
    """Run the server; if it fails (e.g. port busy or database locked at logon), retry with backoff.

    A clean shutdown (Ctrl+C, or Windows ending the task) returns normally and is not retried.
    """
    log.info(
        "settings files found: %s",
        ", ".join(str(f) for f in SETTINGS_FILES if f.is_file()) or "none",
    )
    delay = 5.0
    while True:
        started = time.monotonic()
        try:
            _serve_once(settings)
            return 0
        except SystemExit as exc:  # uvicorn exits with a non-zero code when startup fails
            if exc.code in (0, None):
                return 0
            log.error("server exited with code %s", exc.code)
            _record_start_error(
                settings, f"server exited with code {exc.code} (is port {settings.port} in use?)"
            )
        except Exception as exc:
            log.exception("server crashed")
            _record_start_error(settings, f"{type(exc).__name__}: {exc}")
        if time.monotonic() - started > 600:
            delay = 5.0  # it ran for a while; this is a fresh failure, not a crash loop
        log.info("restarting in %.0f seconds", delay)
        time.sleep(delay)
        delay = min(delay * 2, 300.0)


def _health(settings: Settings) -> dict[str, Any] | None:
    """The running server's /api/health answer, or None when nothing is listening."""
    url = f"http://127.0.0.1:{settings.port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            body = json.load(response)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return body if isinstance(body, dict) and body.get("status") == "ok" else None


def _spawn_server(settings: Settings) -> None:
    """Start `munshi serve` detached from this console: no window, no log loop on screen.

    Its log goes to the logs folder like any other run.
    """
    exe = Path(sys.executable)
    windowless = exe.with_name("pythonw.exe")
    command = [str(windowless if windowless.is_file() else exe), "-m", "munshi", "serve"]
    quiet: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "cwd": str(settings.data_dir if settings.data_dir.is_dir() else Path.home()),
    }
    if sys.platform == "win32":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0)
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(command, creationflags=flags, close_fds=True, **quiet)  # noqa: S603
    else:
        subprocess.Popen(command, start_new_session=True, close_fds=True, **quiet)  # noqa: S603


def _issue_setup_code(settings: Settings) -> str:
    from munshi.platform.security.auth import new_setup_code

    return new_setup_code(KeyringSecretStore(settings.credential_service))


def _cmd_start(settings: Settings, open_browser: bool, timeout: float = 45.0) -> int:
    """One command to get going: start the server if it is not running, then open the app.

    Safe to run again at any time. When there is no login yet it prints the one-time setup code the
    first sign-in page asks for (only someone at this computer can see it).
    """
    url = f"http://127.0.0.1:{settings.port}"
    code: str | None = None
    state = _health(settings)
    if state is None:
        if not (settings.frontend_dist / "index.html").is_file():
            print("The web app has not been built yet: run `npm ci && npm run build` in frontend/.")
            return 1
        needs_login = _prepare_database(settings)  # creates and migrates it on a first run
        if needs_login:
            code = _issue_setup_code(settings)
        print("Starting Munshi...", end="", flush=True)
        _spawn_server(settings)
        deadline = time.monotonic() + timeout
        while state is None and time.monotonic() < deadline:
            time.sleep(0.5)
            print(".", end="", flush=True)
            state = _health(settings)
        print()
        if state is None:
            print("Munshi did not start.", file=sys.stderr)
            reason = settings.start_error_file
            if reason.is_file():
                print(reason.read_text(encoding="utf-8").strip(), file=sys.stderr)
            print(f"Log: {settings.logs_dir / 'munshi.log'}", file=sys.stderr)
            return 1
    elif state.get("setup_required"):
        code = _issue_setup_code(settings)  # already running, still no login: a fresh code
    print(f"Munshi is running at {url}")
    if code:
        print()
        print(f"  First time? Enter this setup code on the sign-in page:  {code}")
        print("  (It proves you are at this computer. It works once.)")
        print("  Then keep a recovery kit: `munshi recovery-kit --out <path on a USB drive>`.")
    if open_browser:
        webbrowser.open(url)
    if code and sys.stdin.isatty():
        input("\nPress Enter to close this window. Munshi keeps running in the background. ")
    return 0


def _prepare_database(settings: Settings) -> bool:
    """Create and migrate the database if needed. True when there is no login yet."""
    from munshi.intake import senders as intake_senders
    from munshi.platform.db import make_session_factory
    from munshi.platform.security.auth import user_exists

    engine = open_database(settings, KeyringSecretStore(settings.credential_service))
    try:
        migrate.upgrade(engine)
        with make_session_factory(engine)() as db:
            intake_senders.adopt(db, settings)
            return not user_exists(db)
    finally:
        engine.dispose()


def _cmd_recovery_kit(settings: Settings, out: Path) -> int:
    """Write the database key to a file so the data survives a Windows reinstall."""
    if out.exists():
        print(f"refusing to overwrite {out}", file=sys.stderr)
        return 1
    if not out.parent.is_dir():
        print(f"folder {out.parent} does not exist (is the drive connected?)", file=sys.stderr)
        return 1
    key = KeyringSecretStore(settings.credential_service).get(DB_KEY)
    if key is None:
        print("no database key found; run `munshi init` first", file=sys.stderr)
        return 1
    try:
        out.write_text(
            "Munshi recovery kit\n"
            "Anyone with this file and a copy of munshi.db can read your financial data.\n"
            "Store it offline (password manager, USB drive or paper), not next to the database\n"
            "or in plain cloud sync. Then delete this file.\n\n"
            f"database-key: {key}\n",
            encoding="utf-8",
        )
    except OSError as exc:
        print(f"could not write {out}: {exc.strerror}", file=sys.stderr)
        return 1
    print(f"Recovery kit written to {out}")
    if out.resolve().anchor.lower() == settings.data_dir.resolve().anchor.lower():
        print(
            "Warning: this is the same drive as your encrypted database. Copy the key somewhere "
            "else (password manager or paper) and delete this file."
        )
    return 0


def _cmd_restore_key(settings: Settings, store: SecretStore | None = None) -> int:
    """Put a recovery-kit key back into the OS credential store, only once it opens the database."""
    from munshi.platform.db import WrongKeyError, make_engine

    key = getpass.getpass("database-key from your recovery kit: ").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        print("that is not a valid key (expected 64 hex characters)", file=sys.stderr)
        return 1
    store = store or KeyringSecretStore(settings.credential_service)
    stored = store.get(DB_KEY)
    if stored == key:
        print("that key is already stored")
        return 0
    if not settings.db_path.exists():
        print(f"no database at {settings.db_path}; copy munshi.db back first", file=sys.stderr)
        return 1
    try:
        make_engine(settings.db_path, key).dispose()  # check first: never store a wrong key
    except WrongKeyError:
        print("That key does not open the database. Nothing was stored.", file=sys.stderr)
        return 1
    if stored is not None:
        # The stored key doesn't open this database (it would equal the typed one otherwise
        # and returned above), so it is useless: replace it rather than trap the user.
        print("Replacing a stored key that does not open this database.")
    store.set(DB_KEY, key)
    print("key restored and verified")
    return 0


def _cmd_backup(settings: Settings, out: Path) -> int:
    """Write an encrypted, self-contained copy of the database (e.g. to a USB drive)."""
    from munshi.platform import backup

    if not out.is_dir():
        print(f"folder {out} does not exist (is the drive connected?)", file=sys.stderr)
        return 1
    store = KeyringSecretStore(settings.credential_service)
    key = store.get(DB_KEY)
    if key is None or not settings.db_path.exists():
        print("no database or key found; run `munshi init` first", file=sys.stderr)
        return 1
    engine = open_database(settings, store)
    try:
        path = backup.snapshot(engine, key, out, "munshi-backup")
    finally:
        engine.dispose()
    print(f"Backup written to {path}")
    if backup.record_offsite(settings.backups_dir, out):
        print("Recorded as a copy outside this disk.")
    print("It opens only with your database key: keep the recovery kit too.")
    return 0


def _cmd_backup_lean(settings: Settings, out: Path) -> int:
    """Write a compact encrypted backup to a folder, then prove it restores."""
    from datetime import datetime

    from munshi.intake import lean_backup

    if not out.is_dir():
        print(f"folder {out} does not exist (is the drive connected?)", file=sys.stderr)
        return 1
    store = KeyringSecretStore(settings.credential_service)
    key = store.get(DB_KEY)
    if key is None or not settings.db_path.exists():
        print("no database or key found; run `munshi init` first", file=sys.stderr)
        return 1
    engine = open_database(settings, store)
    try:
        stamp = datetime.now(LOCAL).strftime("%Y%m%d-%H%M%S")
        summary = lean_backup.write(engine, key, out / f"munshi-backup-{stamp}{lean_backup.SUFFIX}")
    finally:
        engine.dispose()
    drill = lean_backup.verify(Path(summary["file"]), key, settings.thresholds)
    if drill.ok:
        from munshi.platform import backup

        backup.record_offsite(settings.backups_dir, out)
    print(f"Compact backup: {summary['file']} ({summary['bytes']:,} bytes)")
    print(f"Restore drill: {'passed' if drill.ok else 'FAILED'}: {drill.detail}")
    print("It opens only with your database key: keep the recovery kit too.")
    return 0 if drill.ok else 1


def _cmd_verify_backup(settings: Settings, path: Path) -> int:
    """Restore drill for a compact backup: restore into a throwaway database and compare."""
    from munshi.intake import lean_backup

    key = KeyringSecretStore(settings.credential_service).get(DB_KEY)
    if key is None:
        print("database key not found: run `munshi restore-key` first", file=sys.stderr)
        return 1
    drill = lean_backup.verify(path, key, settings.thresholds)
    print(
        f"{'passed' if drill.ok else 'FAILED'}: {drill.transactions} transactions, {drill.detail}"
    )
    return 0 if drill.ok else 1


def _cmd_restore_backup(settings: Settings, path: Path, into: Path) -> int:
    """Restore a compact backup into a new data folder (never over the live one)."""
    from munshi.intake import lean_backup

    key = KeyringSecretStore(settings.credential_service).get(DB_KEY)
    if key is None:
        print("database key not found: run `munshi restore-key` first", file=sys.stderr)
        return 1
    target = into / "munshi.db"
    if into.resolve() == settings.data_dir.resolve() or target.exists():
        print(f"{into} already has a database; restore into an empty folder", file=sys.stderr)
        return 1
    result = lean_backup.restore(path, key, target, settings.thresholds)
    print(f"Restored {result['transactions']} transactions into {target}")
    print(f"To use it, stop the app and set MUNSHI_DATA_DIR={into} (or move the file into place).")
    return 0


def _cmd_delete_before(settings: Settings, cut: str, confirmed: bool) -> int:
    """Permanently remove every transaction before ``cut`` and what depends on it.

    Without ``--yes`` it only reports what would go. With it, a verified encrypted backup is
    written first (``backups/pre-delete-before-<date>-*.db``): the only way back.
    """
    from datetime import date

    from munshi.domain.parsed import TrimError
    from munshi.intake import cleanup as intake_cleanup
    from munshi.platform import backup
    from munshi.platform.db import make_session_factory

    try:
        day = date.fromisoformat(cut)
    except ValueError:
        print("give the date as YYYY-MM-DD", file=sys.stderr)
        return 1
    store = KeyringSecretStore(settings.credential_service)
    engine = open_database(settings, store)
    try:
        migrate.upgrade(engine)
        if confirmed:
            key = store.get(DB_KEY)
            if key is None:
                print("database key not found", file=sys.stderr)
                return 1
            path = backup.snapshot(engine, key, settings.backups_dir, f"pre-delete-before-{day}")
            print(f"Backup written first: {path}")
        db = make_session_factory(engine)()
        try:
            stats = intake_cleanup.delete_before(db, day, settings.thresholds)
            if confirmed:
                db.commit()
            else:
                db.rollback()
        except TrimError as exc:
            db.rollback()
            print(f"Stopped, nothing changed: {exc}", file=sys.stderr)
            return 1
        finally:
            db.close()
    finally:
        engine.dispose()
    print(("Removed" if confirmed else "Would remove (dry run; add --yes)") + f": {stats}")
    return 0


def _cmd_reset_password(settings: Settings, keep_phones: bool = False) -> int:
    """Set a new login password from the console (for a forgotten password)."""
    from sqlalchemy import select

    from munshi.platform.db import make_session_factory, session_scope
    from munshi.platform.models.audit import record_audit
    from munshi.platform.models.auth import AppUser
    from munshi.platform.security.auth import WeakPasswordError, set_password, unlink_all_devices

    engine = open_database(settings, KeyringSecretStore(settings.credential_service))
    try:
        with session_scope(make_session_factory(engine)) as db:
            user = db.scalar(select(AppUser))
            if user is None:
                print("No login exists yet: open the app to create one.", file=sys.stderr)
                return 1
            print(f"Username: {user.username}")
            new = getpass.getpass("New password (12+ characters): ")
            if getpass.getpass("Again: ") != new:
                print("The passwords don't match. Nothing changed.", file=sys.stderr)
                return 1
            try:
                set_password(db, user, new, keep_token=None)  # signs every session out
            except WeakPasswordError as exc:
                print(f"{exc}. Nothing changed.", file=sys.stderr)
                return 1
            if not keep_phones:
                unlink_all_devices(db)
            record_audit(db, actor="console", action="auth.password_reset")
    finally:
        engine.dispose()
    print("Password changed; every open session was signed out.")
    if not keep_phones:
        print("Linked phones and SMS keys were unlinked: link them again in Settings.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="munshi", description="Munshi")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="create the encrypted database, migrate, print a setup code")
    sub.add_parser("serve", help="run the web app and background jobs")
    start = sub.add_parser(
        "start", help="start the app in the background if needed, then open it in the browser"
    )
    start.add_argument("--no-browser", action="store_true", help="do not open the browser")
    sub.add_parser("migrate", help="apply pending migrations")
    kit = sub.add_parser("recovery-kit", help="write the database key to a file for safekeeping")
    kit.add_argument("--out", type=Path, required=True)
    sub.add_parser(
        "restore-key", help="put a key from a recovery kit back into the OS credential store"
    )
    bak = sub.add_parser("backup", help="write an encrypted copy of the database to a folder")
    bak.add_argument("--out", type=Path, required=True)
    lean = sub.add_parser(
        "backup-lean", help="write a compact encrypted backup, then test-restore it"
    )
    lean.add_argument("--out", type=Path, required=True)
    ver = sub.add_parser("verify-backup", help="restore drill: test-restore a compact backup")
    ver.add_argument("path", type=Path)
    res = sub.add_parser("restore-backup", help="restore a compact backup into a new data folder")
    res.add_argument("path", type=Path)
    res.add_argument("--into", type=Path, required=True)
    reset = sub.add_parser("reset-password", help="set a new login password (forgotten password)")
    reset.add_argument(
        "--keep-phones", action="store_true", help="leave linked phones and SMS keys working"
    )
    cut = sub.add_parser(
        "delete-before", help="permanently remove all transactions before a date (backup first)"
    )
    cut.add_argument("date", help="YYYY-MM-DD: the first day to keep")
    cut.add_argument("--yes", action="store_true", help="really delete (default: dry run)")
    imp = sub.add_parser("import-emails", help="import saved emails (.eml, .jsonl, folder)")
    imp.add_argument("path", type=Path)
    imp.add_argument(
        "--delete-source",
        action="store_true",
        help="delete the plaintext file after a successful import",
    )
    imp.add_argument(
        "--trust-unverified",
        action="store_true",
        help="count mail whose sender can't be checked (only for files you saved yourself)",
    )
    sub.add_parser("mcp", help="run the read-only MCP server (stdio)")
    sub.add_parser("import-status", help="print where the next incremental email import starts")
    from munshi.sources import cli as sources_cli

    sources_cli.add_parser(sub)
    rev = sub.add_parser("make-migration", help="(developer) autogenerate a migration")
    rev.add_argument("-m", "--message", required=True)
    args = parser.parse_args(argv)

    settings = Settings()
    settings.apply_time_zone()
    configure_logging(settings.logs_dir if args.command == "serve" else None)
    if args.command != "sources":  # that command loads the folder itself, to report problems
        registry.apply(settings.preferences.senders, settings.sources_dir)

    match args.command:
        case "sources":
            return sources_cli.run(args, settings)
        case "init" | "migrate":
            return _cmd_init(settings)
        case "serve":
            return _cmd_serve(settings)
        case "start":
            return _cmd_start(settings, open_browser=not args.no_browser)
        case "recovery-kit":
            return _cmd_recovery_kit(settings, args.out)
        case "restore-key":
            return _cmd_restore_key(settings)
        case "backup":
            return _cmd_backup(settings, args.out)
        case "backup-lean":
            return _cmd_backup_lean(settings, args.out)
        case "verify-backup":
            return _cmd_verify_backup(settings, args.path)
        case "restore-backup":
            return _cmd_restore_backup(settings, args.path, args.into)
        case "reset-password":
            return _cmd_reset_password(settings, args.keep_phones)
        case "delete-before":
            return _cmd_delete_before(settings, args.date, args.yes)
        case "import-status":
            return _cmd_import_status(settings)
        case "mcp":
            from munshi.mcp.server import run

            run()  # stdout carries the protocol; logs go to stderr only
            return 0
        case "import-emails":
            return _cmd_import_emails(
                settings, args.path, args.delete_source, args.trust_unverified
            )
        case "make-migration":
            migrate.make_revision(args.message)
            return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
