from __future__ import annotations

import html
import json
import logging
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .service import StatusSnapshot

LOGGER = logging.getLogger(__name__)


def make_handler(status: StatusSnapshot, dashboard_enabled: bool = True) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            snapshot = status.get()
            if self.path == "/health":
                code = HTTPStatus.OK if snapshot.get("healthy", True) else HTTPStatus.SERVICE_UNAVAILABLE
                self._json(code, {"status": "ok" if code == 200 else "degraded", "ready": snapshot.get("ready", False)})
            elif self.path == "/status":
                self._json(HTTPStatus.OK, snapshot)
            elif self.path == "/" and dashboard_enabled:
                self._html(HTTPStatus.OK, dashboard(snapshot))
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def log_message(self, format: str, *args: object) -> None:
            LOGGER.debug("http " + format, *args)

        def _json(self, code: HTTPStatus, payload: dict) -> None:
            body = json.dumps(payload, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _html(self, code: HTTPStatus, content: str) -> None:
            body = content.encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def dashboard(snapshot: dict) -> str:
    targets = "".join(
        f"<li><b>{html.escape(str(item['name']))}</b> — {html.escape(str(item['position']))}, "
        f"score {item['score']}<br><small>{html.escape(str(item['reason']))}</small></li>"
        for item in snapshot.get("top_targets", [])
    ) or "<li>Waiting for rankings and draft state</li>"
    roster = "".join(
        f"<li><b>{html.escape(position)}</b>: {html.escape(', '.join(names))}</li>"
        for position, names in snapshot.get("my_roster", {}).items()
    ) or "<li>Roster empty</li>"
    return f"""<!doctype html><html><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width\">
<meta http-equiv=\"refresh\" content=\"5\"><title>Sleeper Draft Assistant</title>
<style>body{{font:16px system-ui;max-width:760px;margin:2rem auto;padding:0 1rem;background:#10131a;color:#eef2ff}}main{{display:grid;gap:1rem}}section{{background:#1b2130;border-radius:12px;padding:1rem}}h1,h2{{margin-top:0}}li{{margin:.55rem 0}}small{{color:#b7c0d8}}.clock{{color:#7ee787}}</style></head>
<body><h1>🏈 Sleeper Draft Assistant</h1><main><section><h2>Board</h2>
<p>Status: {html.escape(str(snapshot.get('draft_status', 'starting')))} · Round {snapshot.get('current_round', '—')} · Pick {snapshot.get('current_pick', '—')}</p>
<p class=\"clock\">Picks until you: {snapshot.get('picks_until_my_turn', '—')}</p><p>Drafted: {snapshot.get('drafted_players_count', 0)}</p></section>
<section><h2>Top targets</h2><ol>{targets}</ol></section><section><h2>Your roster</h2><ul>{roster}</ul></section>
<small>Updated {html.escape(str(snapshot.get('last_poll_timestamp', '—')))}</small></main></body></html>"""


def serve(status: StatusSnapshot, port: int, dashboard_enabled: bool = True) -> None:
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(status, dashboard_enabled))
    LOGGER.info("http_server_started port=%d", port)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
