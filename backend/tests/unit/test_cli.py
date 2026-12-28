from pathlib import Path

import pytest

from munshi import cli
from munshi.platform.config import Settings
from munshi.platform.security.credentials import DB_KEY, MemorySecretStore


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> MemorySecretStore:
    memory = MemorySecretStore()
    memory.set(DB_KEY, "ab" * 32)
    monkeypatch.setattr(cli, "KeyringSecretStore", lambda _service: memory)
    return memory


def test_recovery_kit_missing_folder_is_a_clear_error(
    tmp_path: Path, store: MemorySecretStore, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    code = cli._cmd_recovery_kit(settings, tmp_path / "no-such-drive" / "kit.txt")
    assert code == 1
    assert "does not exist" in capsys.readouterr().err


def test_recovery_kit_written_and_not_overwritten(
    tmp_path: Path, store: MemorySecretStore, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    out = tmp_path / "kit.txt"
    assert cli._cmd_recovery_kit(settings, out) == 0
    assert "ab" * 32 in out.read_text(encoding="utf-8")
    assert "same drive" in capsys.readouterr().out
    assert cli._cmd_recovery_kit(settings, out) == 1


def test_a_jsonl_header_that_is_not_text_is_not_trusted(
    tmp_path: Path, store: MemorySecretStore
) -> None:
    import json

    from bank_samples import SAVED
    from sqlalchemy import select

    from munshi.platform import migrate, prefs
    from munshi.platform.db import make_session_factory
    from munshi.platform.models import Artifact

    settings = Settings(data_dir=tmp_path / "data")
    prefs.save(settings.data_dir, prefs.Preferences(senders=(SAVED,)))
    line = {
        "id": "m1",
        "sender": "alerts@examplebank.test",
        "subject": "s",
        "date": "2026-12-01T10:00:00+05:30",
        "body": "b",
        "authentication_results": {"x": 1},  # not a string
    }
    mail = tmp_path / "mail.jsonl"
    mail.write_text(json.dumps(line) + "\n", encoding="utf-8")
    assert cli._cmd_import_emails(settings, mail, False) == 0
    engine = cli.open_database(settings, store)
    migrate.upgrade(engine)
    with make_session_factory(engine)() as db:
        stored = db.scalars(select(Artifact)).all()
    engine.dispose()
    assert stored  # the sender is one the user added, so the mail was imported
    # Read as text, never a crash. It names no trusted server, so it is neither counted nor kept.
    assert all(a.status == "unverified" and a.authentication_results is None for a in stored)


# ---------------------------------------------------------------- munshi start


def _start_settings(tmp_path: Path) -> Settings:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")
    return Settings(data_dir=tmp_path / "data", frontend_dist=dist)


def test_start_when_already_running_only_opens_the_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    opened: list[str] = []
    spawned: list[bool] = []
    monkeypatch.setattr(cli, "_health", lambda _s: {"status": "ok", "setup_required": False})
    monkeypatch.setattr(cli, "_spawn_server", lambda _s: spawned.append(True))
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    settings = _start_settings(tmp_path)
    assert cli._cmd_start(settings, open_browser=True) == 0
    assert opened == [f"http://127.0.0.1:{settings.port}"]
    assert not spawned
    assert "setup code" not in capsys.readouterr().out


def test_start_first_run_launches_the_server_and_shows_the_setup_code(
    tmp_path: Path,
    store: MemorySecretStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    answers = iter([None, None, {"status": "ok", "setup_required": True}])
    spawned: list[bool] = []
    monkeypatch.setattr(cli, "_health", lambda _s: next(answers))
    monkeypatch.setattr(cli, "_prepare_database", lambda _s: True)
    monkeypatch.setattr(cli, "_spawn_server", lambda _s: spawned.append(True))
    monkeypatch.setattr(cli.time, "sleep", lambda _t: None)
    monkeypatch.setattr(cli.webbrowser, "open", lambda _u: True)
    assert cli._cmd_start(_start_settings(tmp_path), open_browser=True) == 0
    out = capsys.readouterr().out
    assert spawned == [True]
    assert "Munshi is running at http://127.0.0.1:" in out
    assert "setup code" in out
    from munshi.platform.security.auth import setup_code_issued

    assert setup_code_issued(store)


def test_start_reports_why_the_server_did_not_come_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = _start_settings(tmp_path)
    settings.start_error_file.parent.mkdir(parents=True, exist_ok=True)
    settings.start_error_file.write_text("2026-12-22 port 8787 is in use\n", encoding="utf-8")
    monkeypatch.setattr(cli, "_health", lambda _s: None)
    monkeypatch.setattr(cli, "_prepare_database", lambda _s: False)
    monkeypatch.setattr(cli, "_spawn_server", lambda _s: None)
    monkeypatch.setattr(cli.time, "sleep", lambda _t: None)
    ticks = iter(range(0, 1000, 20))
    monkeypatch.setattr(cli.time, "monotonic", lambda: float(next(ticks)))
    assert cli._cmd_start(settings, open_browser=False, timeout=45.0) == 1
    err = capsys.readouterr().err
    assert "did not start" in err
    assert "port 8787 is in use" in err


def test_start_needs_the_built_web_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_health", lambda _s: None)
    settings = Settings(data_dir=tmp_path / "data", frontend_dist=tmp_path / "missing")
    assert cli._cmd_start(settings, open_browser=False) == 1
    assert "npm run build" in capsys.readouterr().out
