"""
نقطة الدخول الرئيسية للتطبيق - نسخة مبسطة
"""
import os
import sys
import socket
import errno
import hashlib
import json
import time
from pathlib import Path
from datetime import datetime
if os.name == "nt":
    import ctypes

# في حالة تشغيل الملف مباشرة من زر Run في VSCode باستخدام مفسر خارجي (غير venv)،
# نحاول إعادة التشغيل مع المفسر الموجود في venv المحلي إذا كان موجود.
def _find_local_venv_python():
    base_dir = Path(__file__).resolve().parent
    candidates = [
        base_dir / "venv" / "Scripts" / "python.exe",
        base_dir / ".venv" / "Scripts" / "python.exe",
        base_dir / "venv" / "bin" / "python",
        base_dir / ".venv" / "bin" / "python",
    ]
    for p in candidates:
        if p.exists():
            return str(p.resolve())
    return None


def _is_venv_active():
    # Detect by standard Python virtualenv flags.
    if hasattr(sys, 'real_prefix') and sys.real_prefix != sys.base_prefix:
        return True
    if hasattr(sys, 'base_prefix') and sys.base_prefix != sys.prefix:
        return True
    # Fallback for named directories.
    parts = Path(sys.executable).parts
    return any(name.lower() in ('venv', '.venv') for name in parts)


def _ensure_venv():
    # In frozen build, do nothing.
    if getattr(sys, 'frozen', False):
        return

    preferred_python = _find_local_venv_python()
    current = os.path.abspath(sys.executable)

    if preferred_python:
        preferred_python = os.path.abspath(preferred_python)
        if os.path.normcase(current) != os.path.normcase(preferred_python):
            print(f"Switching Python interpreter from {current} to {preferred_python}")
            try:
                os.execv(preferred_python, [preferred_python] + sys.argv)
            except Exception as e:
                os.environ["DYEMASTER_VENV_FAILED"] = "1"
                print(f"Failed to exec preferred venv Python: {e}")

    if _is_venv_active():
        print(f"Using active interpreter: {sys.executable}")
        return

    if not preferred_python:
        print("Local virtual environment not found. Activate venv\\Scripts\\activate in VSCode.")


if __name__ == "__main__":
    _ensure_venv()


def _configure_tk_env():
    """Best-effort Tcl/Tk path setup for environments with broken defaults."""
    if os.environ.get("TCL_LIBRARY") and os.environ.get("TK_LIBRARY"):
        return

    candidates = []

    # Project-local bundled Tcl/Tk (if present).
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tcl"))

    # Typical Python install location near current interpreter.
    candidates.append(os.path.join(os.path.dirname(sys.executable), "tcl"))

    # Known Windows locations used in this environment.
    local = os.environ.get("LOCALAPPDATA", "")
    appdata = os.environ.get("APPDATA", "")
    if local:
        candidates.append(os.path.join(local, "Programs", "Python", "Python314", "tcl"))
    if appdata:
        candidates.append(os.path.join(appdata, "uv", "python", "cpython-3.14.3-windows-x86_64-none", "tcl"))


    for base in candidates:
        tcl_dir = os.path.join(base, "tcl8.6")
        tk_dir = os.path.join(base, "tk8.6")
        if os.path.isdir(tcl_dir) and os.path.isdir(tk_dir):
            os.environ.setdefault("TCL_LIBRARY", tcl_dir)
            os.environ.setdefault("TK_LIBRARY", tk_dir)
            return


_configure_tk_env()


def _trace_startup(message: str) -> None:
    """Best-effort startup trace for installed builds diagnostics."""
    try:
        base = os.environ.get("LOCALAPPDATA", "")
        log_dir = os.path.join(base, "DyeMasterPro", "logs") if base else os.path.join(os.getcwd(), ".logs")
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, "startup_trace.log")
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except Exception:
        pass

try:
    import tkinter as tk
    from tkinter import messagebox
except ModuleNotFoundError as e:
    print("FATAL: tkinter module not found. Please install or use a Python build with Tk support.")
    print("If you are using a virtual environment, activate it first and install dependencies:")
    print("  pip install -r requirements.txt")
    print("On Windows, install Python from python.org and enable tcl/tk option.")
    sys.exit(1)

INSTANCE_PORT = 52476  # fallback only (non-Windows)
LEGACY_UPDATE_LOCK_GRACE_SECONDS = 5 * 60


def _single_instance_mutex_name() -> str:
    identity = os.path.normcase(os.path.realpath(_application_directory()))
    suffix = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return f"Global\\DyeMasterPro_SingleInstance_{suffix}"


def _application_directory() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def acquire_single_instance():
    """Acquire a single-instance lock handle."""
    if os.name == "nt":
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
            kernel32.CloseHandle.restype = ctypes.c_int
            mutex_name = _single_instance_mutex_name()
            handle = kernel32.CreateMutexW(None, False, mutex_name)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(handle)
                print("[single-instance] lock failed (mutex already exists)")
                _trace_startup("single-instance mutex already exists")
                return None
            print("[single-instance] lock acquired via mutex")
            _trace_startup("single-instance mutex acquired")
            return handle
        except Exception as e:
            print(f"[single-instance] mutex lock error: {e}")
            _trace_startup(f"single-instance mutex error: {e}")
            raise RuntimeError(f"Single-instance mutex initialization failed: {e}") from e

    # Non-Windows fallback uses localhost port.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", INSTANCE_PORT))
        sock.listen(1)
        print(f"[single-instance] lock acquired on 127.0.0.1:{INSTANCE_PORT}")
        return sock
    except OSError as e:
        sock.close()
        if e.errno in (errno.EADDRINUSE,):
            print(f"[single-instance] lock failed, port {INSTANCE_PORT} already in use")
            return None
        raise


def _restore_pending_database():
    from app.update_restore import restore_pending_database
    restore_pending_database()


def _mark_update_startup_success():
    """Signal the generated updater batch after the new process starts."""
    marker = os.environ.get("DYEMASTER_UPDATE_SUCCESS_MARKER", "").strip()
    if not marker:
        request = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                               "DyeMasterPro", "update_health_request.txt")
        try:
            if os.path.isfile(request):
                marker = open(request, encoding="utf-8").read().strip()
                os.remove(request)
        except OSError:
            marker = ""
    if not marker:
        return
    try:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write("ok\n")
        from app.update_transaction import write_journal
        update_root = os.path.dirname(marker)
        write_journal(update_root, stage="confirmed")
    except Exception as exc:
        _trace_startup(f"update success marker failed: {exc}")


def _standalone_updater_is_active() -> bool:
    update_root = Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "DyeMasterPro"
    lock_file = update_root / "update.lock"
    try:
        lock_data = json.loads(lock_file.read_text(encoding="utf-8"))
        updater_pid = int(lock_data["pid"])
        updater_install_dir = os.path.normcase(os.path.realpath(str(lock_data["install_dir"])))
    except FileNotFoundError:
        return False
    except OSError as exc:
        _trace_startup(f"could not read updater lock {lock_file}: {exc}")
        return True
    except (ValueError, KeyError, TypeError):
        try:
            recent = time.time() - lock_file.stat().st_mtime < LEGACY_UPDATE_LOCK_GRACE_SECONDS
        except FileNotFoundError:
            return False
        except OSError as exc:
            _trace_startup(f"could not inspect updater lock {lock_file}: {exc}")
            return True
        if recent:
            _trace_startup(f"legacy updater lock is recent; deferring startup: {lock_file}")
            return True
        _trace_startup(f"updater lock is invalid: {lock_file}")
        return False

    current_install_dir = os.path.normcase(os.path.realpath(_application_directory()))
    if current_install_dir != updater_install_dir:
        return False
    from app.update_transaction import process_is_alive
    return process_is_alive(updater_pid)


def _should_defer_startup_for_update() -> bool:
    if os.environ.get("DYEMASTER_UPDATE_SUCCESS_MARKER", "").strip():
        return False
    if not _standalone_updater_is_active():
        return False
    update_request = Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "DyeMasterPro" / "update_health_request.txt"
    return not update_request.is_file()


def main():
    """الدخول → Login Screen → GUI"""
    _trace_startup("main() started")
    if _should_defer_startup_for_update():
        _trace_startup("startup deferred while the standalone updater is active")
        try:
            messagebox.showwarning(
                "Update in progress",
                "DyeMaster Pro is finishing an update. Please wait a moment, then start it again.",
            )
        except Exception as exc:
            _trace_startup(f"could not show update-in-progress notice: {exc}")
        return
    lock_socket = acquire_single_instance()
    if lock_socket is None:
        print("[single-instance] another instance already running; exiting")
        _trace_startup("single-instance lock not acquired; exiting")
        sys.exit(0)
    try:
        from app.updater import UpdateRecoveryBlocked, recover_interrupted_update
        if recover_interrupted_update():
            _trace_startup("unfinished update recovery launched; exiting")
            return
    except UpdateRecoveryBlocked as exc:
        _trace_startup(f"update recovery blocked startup: {exc}")
        from app.updater import handle_blocked_recovery
        if not handle_blocked_recovery(exc):
            return
        _trace_startup("failed-update state cleared by the user; continuing startup")
    except Exception as exc:
        _trace_startup(f"update recovery check failed: {exc}")
    _restore_pending_database()

    try:
        root = tk.Tk()
        _trace_startup("tk root created")
        
        # نظام Login الجديد
        from ui.login_window import LoginWindow

        login_success = [False]

        def on_login_success():
            login_success[0] = True

        LoginWindow(root, on_success_callback=on_login_success)
        # The updater may delete its backup only after both Tk and LoginWindow
        # have initialized successfully; authentication is not required here.
        _mark_update_startup_success()
        try:
            # Superseded update backups are removed only on a LATER normal start,
            # after the newest update is confirmed; the newest verified one is kept.
            from app.updater import prune_superseded_backups
            prune_superseded_backups()
        except Exception as exc:
            _trace_startup(f"backup pruning skipped: {exc}")
        try:
            # Tell the user, once, why the last update was rolled back instead of staying silent.
            from app.updater import pop_update_failure_notice
            notice = pop_update_failure_notice()
            if notice:
                _trace_startup("showing update failure notice")
                root.after(1500, lambda: messagebox.showwarning("Update not installed", notice, parent=root))
        except Exception as exc:
            _trace_startup(f"update failure notice skipped: {exc}")
        root.mainloop()

        if login_success[0]:
            show_main_gui()
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        _trace_startup(f"fatal exception: {e}")
        try:
            messagebox.showerror("Fatal Error", f"Application error: {str(e)}")
        except Exception:
            print(f"Fatal Error: {e}")
        sys.exit(1)
    finally:
        _trace_startup("main() cleanup")
        try:
            if os.name == "nt":
                ctypes.windll.kernel32.CloseHandle(lock_socket)
            elif lock_socket:
                lock_socket.close()
        except Exception:
            pass

def show_main_gui():
    """عرض الـ GUI الرئيسي بعد Login الناجح"""
    from app.config import APP_VERSION

    root = tk.Tk()
    root.title(f"DyeMaster Pro v{APP_VERSION}")
    root.geometry("1200x700")
    
    try:
        from app.gui import DyeMasterProGUI
        app = DyeMasterProGUI(root)
        print("Login -> GUI loaded successfully")
        app.run()
    except Exception as e:
        import traceback
        traceback.print_exc()
        messagebox.showerror("Error", f"Failed to load main GUI: {str(e)}")
        root.destroy()


if __name__ == "__main__":
    main()
