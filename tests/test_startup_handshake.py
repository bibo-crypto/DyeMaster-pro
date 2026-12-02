from pathlib import Path
from types import SimpleNamespace

import pytest

import main as app_main


class FakeRoot:
    def __init__(self):
        self.mainloop_calls = 0

    def mainloop(self):
        self.mainloop_calls += 1


def _patch_main_basics(monkeypatch, marker: Path):
    monkeypatch.setenv("DYEMASTER_UPDATE_SUCCESS_MARKER", str(marker))
    monkeypatch.setattr(app_main, "acquire_single_instance", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(app_main, "_restore_pending_database", lambda: None)
    monkeypatch.setattr(app_main, "_trace_startup", lambda message: None)
    monkeypatch.setattr(app_main.messagebox, "showerror", lambda *args, **kwargs: None)


def test_tk_root_failure_does_not_write_startup_marker(monkeypatch, tmp_path):
    marker = tmp_path / "success.marker"
    _patch_main_basics(monkeypatch, marker)

    def fail_tk_root():
        raise RuntimeError("Tk initialization failed")

    monkeypatch.setattr(app_main.tk, "Tk", fail_tk_root)

    with pytest.raises(SystemExit):
        app_main.main()

    assert not marker.exists()


def test_login_window_failure_does_not_write_startup_marker(monkeypatch, tmp_path):
    marker = tmp_path / "success.marker"
    _patch_main_basics(monkeypatch, marker)
    root = FakeRoot()
    monkeypatch.setattr(app_main.tk, "Tk", lambda: root)

    class FailingLoginWindow:
        def __init__(self, received_root, on_success_callback):
            assert received_root is root
            assert not marker.exists()
            raise RuntimeError("LoginWindow failed to load")

    monkeypatch.setattr(app_main, "LoginWindow", FailingLoginWindow, raising=False)
    import ui.login_window as login_module
    monkeypatch.setattr(login_module, "LoginWindow", FailingLoginWindow)

    with pytest.raises(SystemExit):
        app_main.main()

    assert not marker.exists()
    assert root.mainloop_calls == 0


def test_success_marker_is_written_after_login_window_is_ready(monkeypatch, tmp_path):
    marker = tmp_path / "success.marker"
    _patch_main_basics(monkeypatch, marker)
    root = FakeRoot()
    monkeypatch.setattr(app_main.tk, "Tk", lambda: root)

    class ReadyLoginWindow:
        def __init__(self, received_root, on_success_callback):
            assert received_root is root
            # Marker must not be written while LoginWindow is still loading.
            assert not marker.exists()

    import ui.login_window as login_module
    monkeypatch.setattr(login_module, "LoginWindow", ReadyLoginWindow)

    app_main.main()

    assert marker.read_text(encoding="utf-8") == "ok\n"
    assert root.mainloop_calls == 1
