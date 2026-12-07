"""Start the R104 voice service from the source checkout."""
from contextlib import contextmanager
import os
from pathlib import Path
import runpy
import sys


@contextmanager
def media_timer():
    if sys.platform != "win32":
        yield
        return
    from ctypes import WinDLL

    timer = WinDLL("winmm")
    active = timer.timeBeginPeriod(1) == 0
    try:
        yield
    finally:
        if active:
            timer.timeEndPeriod(1)


def main():
    project = Path(__file__).resolve().parent.parent
    voice = project / "main/xiaozhi-server"
    (project / ".runtime").mkdir(exist_ok=True)
    os.chdir(voice)
    os.environ.setdefault("XIAOZHI_S31_VOICE_ROOT", str(voice))
    sys.path.insert(0, str(voice))
    with media_timer():
        runpy.run_path(str(voice / "app.py"), run_name="__main__")


if __name__ == "__main__":
    main()
