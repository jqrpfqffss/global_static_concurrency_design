"""Exercise two existing Studio display observers and restore the selected Windows display percentage."""
import argparse
import ctypes
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import subprocess
import time


def read(path):
    for attempt in range(5):
        try:
            return json.loads(path.read_text("utf-8-sig"))
        except FileNotFoundError:
            return {}
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in {5, 32, 33} or attempt == 4:
                raise
            time.sleep(0.05 * 2**attempt)


def wait_until(test, deadline, message):
    while not test():
        if time.monotonic() >= deadline:
            raise RuntimeError(message)
        time.sleep(0.4)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Source observer receipt.json")
    parser.add_argument("--portable", type=Path, required=True, help="Portable observer receipt.json")
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    records = [args.source.resolve(), args.portable.resolve()]
    if len(set(records)) != 2:
        raise ValueError("The two native windows need separate observer receipts")
    output = args.evidence.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        stream.write("{}")
    state = {"source": str(records[0]), "portable": str(records[1]), "measurements": [],
             "restored": False, "passed": False}

    def save():
        tmp = output.with_suffix(".new")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(output)

    settings = Path(__file__).with_name("display_scale.ps1")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"

    def selected(percent=None):
        command = [str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(settings)]
        if percent is not None:
            command += ["-Percent", str(percent)]
        return int(subprocess.check_output(command, timeout=40).strip())

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
    kernel.CreateMutexW.restype = wt.HANDLE
    kernel.ReleaseMutex.argtypes = [wt.HANDLE]
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    mutex = kernel.CreateMutexW(None, True, "Local\\ECRA-Acceptance-Display-Selection")
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        kernel.CloseHandle(mutex)
        raise RuntimeError("Another acceptance run is measuring physical Windows display scale")
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetDpiForWindow.argtypes = [wt.HWND]
    user.GetDpiForWindow.restype = wt.UINT
    user.GetShellWindow.restype = wt.HWND
    user.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    user.MonitorFromWindow.restype = wt.HANDLE
    original = None
    attempted = []
    try:
        subprocess.run([str(powershell), "-NoProfile", "-Command", "Start-Process 'ms-settings:display'"], check=True)
        original = selected()
        state["settings_before"] = original
        state["shell_dpi_before"] = user.GetDpiForWindow(user.GetShellWindow())
        save()
        wait_until(lambda: all(read(p).get("ready") for p in records), time.monotonic()+180,
                   "The source and Portable observers have not opened two native windows")
        observers = [read(p) for p in records]
        monitors = {user.MonitorFromWindow(r["hwnd"], 2) for r in observers}
        if len(monitors) != 1 or any(abs(r["initial_ratio"]-original/100)>0.03 for r in observers):
            raise RuntimeError("The two Studio windows and Windows Display settings show different initial scales")
        # Let the observers finish the original layout before changing its size.
        orig_dpi = round(96*original/100)
        if orig_dpi in (96, 120, 144, 168):
            wait_until(lambda: all(str(orig_dpi) in read(p)["readings"] for p in records),
                       time.monotonic()+100, "Original layout did not finish before the scale change")
        for percent in (100, 125, 150):
            attempted.append(percent)
            actual = selected(percent)
            dpi = round(percent * 96 / 100)
            wait_until(lambda: all(str(dpi) in read(p)["readings"] for p in records),
                       time.monotonic()+100, f"The two native Studio windows did not measure {percent}%")
            measurement = {label: read(p)["readings"][str(dpi)] for label,p in zip(("source","portable"),records)}
            for item in measurement.values():
                assert item["reached_footer"] and abs(item["normal"]["window"]["ratio"]-percent/100)<0.03
                assert abs(item["expanded"]["window"]["ratio"]-percent/100)<0.03
            state["measurements"].append(dict(percent=percent, settings=actual, **measurement))
            save()
    except BaseException as exc:
        state["error"] = repr(exc)
        raise
    finally:
        try:
            if original is not None:
                current = selected()
                if attempted and current != original:
                    if current not in attempted:
                        raise RuntimeError(f"Windows now shows an independently selected {current}%; preserving that choice")
                    selected(original)
                state["settings_after"] = selected()
                # On this host the shell window is on the same display. GetDpiForSystem may retain the logon value.
                if state["settings_after"] == original:
                    wait_until(lambda: user.GetDpiForWindow(user.GetShellWindow()) == state["shell_dpi_before"],
                               time.monotonic()+15, "Windows selected the original percentage; the shell has not repainted")
                state["shell_dpi_after"] = user.GetDpiForWindow(user.GetShellWindow())
                state["restored"] = (state["settings_after"] == original and state["shell_dpi_after"] == state["shell_dpi_before"])
        finally:
            for path in records:
                if path.is_file() and not read(path).get("complete"):
                    (path.parent / "finish-observation").touch()
            kernel.ReleaseMutex(mutex)
            kernel.CloseHandle(mutex)
            save()
    wait_until(lambda: all(read(p).get("complete") for p in records), time.monotonic()+50,
               "The two observers have not closed their native windows")
    state["passed"] = state["restored"] and len(state["measurements"]) == 3 and all(read(p).get("passed") for p in records)
    save()
    return int(not state["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
