"""Run one loopback API for a desktop window, with a pipe owned by its launcher."""
from __future__ import annotations

import argparse
import os
import threading

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    if not os.environ.get("GM_DESKTOP_SESSION") or not 0 < args.port <= 65535:
        parser.error("A desktop session and a valid port are required")

    class DesktopServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started and not self.should_exit:
                # Windows CRT descriptor locks can block extension imports if
                # stdin is read while the application is still initializing.
                threading.Thread(target=owner_closed, daemon=True).start()

    def owner_closed():
        # A venv launcher on Windows can be a separate process from the
        # interpreter. EOF reaches the worker even when the launcher exits.
        try:
            while os.read(0, 1):
                pass
        except OSError:
            pass
        finally:
            server.should_exit = True

    server = DesktopServer(uvicorn.Config(
        "symscore.web.app:app", host="127.0.0.1", port=args.port, log_level="warning",
    ))
    server.run()


if __name__ == "__main__":
    main()
