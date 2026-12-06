"""The user must be told WHY an update was rolled back (once), not left guessing."""
import pytest

pytest.importorskip("tkinter")

import app.updater as updater
from app.update_transaction import write_journal


@pytest.fixture
def root(monkeypatch, tmp_path):
    path = tmp_path / "updates"
    path.mkdir()
    monkeypatch.setattr("app.updater._get_user_update_root", lambda: str(path))
    return path


def _reason(root, text):
    (root / updater.UPDATE_FAILURE_REASON_NAME).write_text(text + "\r\n", encoding="utf-8")


def test_rolled_back_update_is_explained_once_and_the_reason_file_is_consumed(root):
    write_journal(root, stage="rolled_back", version="1.4.0")
    _reason(root, "The new version exited or was blocked before it finished starting - an antivirus may be holding it for analysis")
    text = updater.pop_update_failure_notice()
    assert "version 1.4.0" in text and "previous working version was restored" in text
    assert "Your data was not changed" in text and "blocked" in text
    assert "Avast" in text and "updater.log" in text
    assert not (root / updater.UPDATE_FAILURE_REASON_NAME).exists()
    assert updater.pop_update_failure_notice() is None          # shown only once


def test_aborted_and_failed_recovery_have_their_own_wording(root):
    write_journal(root, stage="aborted", version="1.4.0")
    _reason(root, "Could not back up current installation")
    assert "nothing was changed" in updater.pop_update_failure_notice()
    write_journal(root, stage="recovery_failed")
    _reason(root, "x - then restoring the previous version failed: y")
    assert "could not be restored automatically" in updater.pop_update_failure_notice()


def test_no_notice_without_a_reason_or_after_a_successful_update(root):
    write_journal(root, stage="rolled_back", version="1.4.0")
    assert updater.pop_update_failure_notice() is None
    write_journal(root, stage="confirmed", version="1.4.0")
    _reason(root, "stale text")
    assert updater.pop_update_failure_notice() is None
    assert not (root / updater.UPDATE_FAILURE_REASON_NAME).exists()


def test_starting_a_new_transaction_discards_a_stale_reason(root, tmp_path):
    _reason(root, "old failure")
    updater._prepare_update_transaction(
        update_root=str(root), install_dir=str(tmp_path / "i"), exe_name="DyeMasterPro.exe",
        exe_stem="DyeMasterPro", new_exe_dir=str(tmp_path / "n"), staging_dir=str(tmp_path / "s"),
        pid=7, version="1.4.1")
    assert not (root / updater.UPDATE_FAILURE_REASON_NAME).exists()
