"""Stdlib HTTP server: JSON API + static UI. Run: python3 src/server.py [port]"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent  # noqa: E402

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "static")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            return self._send(200, {"ok": True,
                                    "coingecko_key_set": bool(agent.COINGECKO_HEADERS),
                                    "rpc": agent.SOLANA_RPC_URL})
        if parsed.path == "/api/analyze":
            addr = (parse_qs(parsed.query).get("address") or [""])[0].strip()
            if not addr:
                return self._send(400, {"error": "missing ?address="})
            try:
                return self._send(200, agent.build_brief(addr))
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:  # RPC/network failure
                return self._send(502, {"error": f"upstream failure: {e}"})
        if parsed.path in ("/", "/index.html"):
            path = os.path.join(STATIC_DIR, "index.html")
            with open(path, "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        return self._send(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", "8000"))
    print(f"Solana Token Due-Diligence Agent on http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
