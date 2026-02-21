import json
import os
import socket
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime

SERVICE_NAME = os.getenv("SERVICE_NAME", "payment-api")
DB_HOST = os.getenv("DB_HOST", "fake-db")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
PORT = 8080


def check_db_or_exit():
    try:
        with socket.create_connection((DB_HOST, DB_PORT), timeout=2):
            print(f"{SERVICE_NAME}: connected to DB {DB_HOST}:{DB_PORT}", flush=True)
    except OSError as exc:
        print(
            f"FATAL: {SERVICE_NAME} failed to reach DB_HOST={DB_HOST} DB_PORT={DB_PORT}: {exc}",
            flush=True,
        )
        raise SystemExit(1)


def json_response(handler: BaseHTTPRequestHandler, code: int, payload: dict):
    data = json.dumps(payload).encode()
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (keep BaseHTTPRequestHandler signature)
        if self.path.startswith("/healthz"):
            json_response(self, 200, {"status": "ok", "service": SERVICE_NAME})
            return
        if self.path.startswith("/api/v1/payment") or self.path.startswith("/api/v1/billing"):
            json_response(
                self,
                200,
                {
                    "service": SERVICE_NAME,
                    "db_host": DB_HOST,
                    "timestamp": datetime.utcnow().isoformat() + "Z",
                    "message": f"Hello from {SERVICE_NAME}",
                },
            )
            return
        json_response(self, 404, {"error": "not found"})

    def log_message(self, format: str, *args):  # noqa: A003
        return  # keep logs quiet for demo


def main():
    check_db_or_exit()
    server = HTTPServer(("0.0.0.0", PORT), Handler)
    print(f"{SERVICE_NAME} serving on :{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
