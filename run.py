"""Development entry point; binds to all network interfaces for LAN access."""

import socket
import warnings
import os

from app import create_app

app = create_app()


def lan_ip():
    """Find the preferred outbound LAN address without sending network traffic."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


if __name__ == "__main__":
    address = lan_ip()
    port = int(os.environ.get("PORT", "8080"))
    print(f"Academy Management System is available on this computer: http://127.0.0.1:{port}")
    print(f"LAN address for other devices: http://{address}:{port}")
    if not os.environ.get("SECRET_KEY"):
        warnings.warn("Set SECRET_KEY to a persistent random value before using this app on your LAN.")
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
