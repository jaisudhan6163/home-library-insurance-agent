import os
from pathlib import Path

from app import app


ROOT = Path(__file__).resolve().parent
CERT = Path(os.getenv("FLASK_SSL_CERT", ROOT / "certs" / "lan-server.crt"))
KEY = Path(os.getenv("FLASK_SSL_KEY", ROOT / "certs" / "lan-server-key.pem"))


if __name__ == "__main__":
    if not CERT.is_file() or not KEY.is_file():
        raise SystemExit(
            "HTTPS certificate files are missing. Run "
            ".venv\\Scripts\\python.exe generate_lan_cert.py --ip <LAN-IP> first."
        )
    app.run(
        host=os.getenv("FLASK_HOST", "0.0.0.0"),
        port=int(os.getenv("HTTPS_PORT", "5443")),
        debug=False,
        ssl_context=(str(CERT), str(KEY)),
    )
