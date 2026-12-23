"""Runs a program that never outlives the one that started it, however that one ends (a crash, `kill -9`).

    python leash.py <program> <arguments…>

Its standard input is held open by the starter and never written to: the system closes it when the starter is gone, and
the program is then killed. A file of its own, with nothing to import, so that it stays small beside the models.
"""

import signal
import subprocess
import sys
import threading


def main() -> int:
    process = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL)

    def stop(*_args) -> None:
        process.kill()

    def hold() -> None:
        while sys.stdin.buffer.raw.read(64):
            pass
        stop()

    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)
    threading.Thread(target=hold, daemon=True).start()
    return process.wait()


if __name__ == "__main__":
    sys.exit(main() & 0xFF)
