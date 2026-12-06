"""Supervise API, Celery and Vite as one foreground demo."""

import os
import signal
import subprocess
import sys
import time
from types import FrameType

from bwd.kernel.settings import ROOT


def stop(signum: int, _: FrameType | None) -> None:
    raise SystemExit(128 + signum)


def main() -> int:
    commands = [
        ([sys.executable, "-m", "bwd.apps.api.main"], ROOT / "backend"),
        (
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "bwd.apps.worker.main:app",
                "worker",
                "--beat",
                "--scheduler=celery.beat:Scheduler",
                "--concurrency=2",
                "--loglevel=INFO",
            ],
            ROOT / "backend",
        ),
        ([str(ROOT / "web/node_modules/.bin/vite")], ROOT / "web"),
    ]
    children: list[subprocess.Popen[bytes]] = []
    signal.signal(signal.SIGTERM, stop)
    try:
        for command, directory in commands:
            children.append(subprocess.Popen(command, cwd=directory, start_new_session=True))
        while True:
            for child in children:
                if (code := child.poll()) is not None:
                    print(f"Demo service exited ({code}): {child.args!r}", file=sys.stderr)
                    return code or 1
            time.sleep(0.2)
    except KeyboardInterrupt:
        return 130
    finally:
        for child in children:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for child in children:
            try:
                child.wait(timeout=6)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()


if __name__ == "__main__":
    raise SystemExit(main())
