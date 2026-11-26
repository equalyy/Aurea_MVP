"""Start the local Aurea server and open the default desktop browser."""

import os
import secrets
import sys
import webbrowser
from pathlib import Path
from threading import Thread

from werkzeug.serving import make_server

from aurea import create_app


def database_path():
    override = os.environ.get("AUREA_DATABASE")
    if override:
        return Path(override).expanduser()
    home = Path.home()
    if sys.platform == "win32":
        directory = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / "Aurea"
    elif sys.platform == "darwin":
        directory = home / "Library" / "Application Support" / "Aurea"
    else:
        directory = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share") / "aurea"
    return directory / "aurea.sqlite3"


def run():
    app = create_app({
        "DATABASE": database_path(),
        "SESSION_COOKIE_NAME": f"aurea_{secrets.token_hex(6)}",
    })
    server = make_server("127.0.0.1", 0, app, threaded=True)

    def shutdown():
        Thread(target=server.shutdown, daemon=True).start()

    app.extensions["desktop_shutdown"] = shutdown
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    run()
