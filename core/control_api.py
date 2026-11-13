"""
HTTP control API.

The Telegram Bot server does not need to run around the clock. Administrators
start a session by opening a link; that single request both wakes the host (on
platforms that suspend idle services) and starts the polling loop.

Endpoints
  GET /          status dashboard (also satisfies platform port scans)
  GET /health    plain-text liveness probe
  GET /wake      start polling
  GET /sleep     stop polling, keeping the web process alive
  GET /status    machine readable status (JSON)

`/sleep` always requires CONTROL_TOKEN, because stopping the bot is the one
action a stranger could use to cause harm. `/wake` and `/status` require it
only when a token is configured, so a bare link works for a fresh deployment.
"""

import hmac
import html
import json
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse
import asyncio

logger = logging.getLogger(__name__)

DEFAULT_CONTROL_PORT = 8080
REQUEST_TIMEOUT = 45.0

STATE_COLORS = {
    "running": "#15803d",
    "starting": "#b45309",
    "stopping": "#b45309",
    "idle": "#64748b",
}


def resolve_control_port() -> int:
    """
    Decide which port the control API listens on.

    PORT is what cloud platforms inject (and require the process to bind);
    CONTROL_PORT is the local override. A value of 0 disables the API.
    """
    raw = os.getenv("PORT") or os.getenv("CONTROL_PORT") or str(DEFAULT_CONTROL_PORT)
    try:
        return int(str(raw).strip())
    except ValueError:
        logger.warning("Invalid port value '%s'; falling back to %d", raw, DEFAULT_CONTROL_PORT)
        return DEFAULT_CONTROL_PORT


class ControlServer(ThreadingHTTPServer):
    """HTTP server carrying a reference to the bot controller."""

    daemon_threads = True

    def __init__(self, address, handler_cls, controller, config):
        super().__init__(address, handler_cls)
        self.controller = controller
        self.config = config
        self.loop: Optional[asyncio.AbstractEventLoop] = None


class ControlRequestHandler(BaseHTTPRequestHandler):
    """Serves the control endpoints. One instance per request."""

    server_version = "SakorlBotControl/1.0"

    # ------------------------------------------------------------------
    # Plumbing
    # ------------------------------------------------------------------
    def log_message(self, format, *args):
        # Suppress routine HTTP access logs (health checks are frequent).
        return

    @property
    def controller(self):
        return self.server.controller

    @property
    def config(self):
        return self.server.config

    def _respond(self, status: int, body: str, content_type: str = "text/html; charset=utf-8") -> None:
        payload = body.encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            # The browser or health checker gave up before we answered.
            logger.debug("Client disconnected before the response was sent.")

    def _respond_json(self, status: int, data: dict) -> None:
        self._respond(status, json.dumps(data, indent=2), "application/json; charset=utf-8")

    def _wants_json(self, query: dict) -> bool:
        if (query.get("format") or [""])[0].lower() == "json":
            return True
        accept = (self.headers.get("Accept") or "").lower()
        return "application/json" in accept and "text/html" not in accept

    def _authorized(self, query: dict, require_token: bool = False) -> Tuple[bool, str]:
        """Validate the token from the query string (or an X-Control-Token header)."""
        configured = (self.config.control_token or "").strip()
        if not configured:
            if require_token:
                return False, (
                    "This endpoint is disabled because CONTROL_TOKEN is not set "
                    "on the server."
                )
            return True, ""

        supplied = (query.get("token") or [""])[0] or (self.headers.get("X-Control-Token") or "")
        if hmac.compare_digest(supplied.strip(), configured):
            return True, ""
        return False, "Invalid or missing control token."

    def _run_async(self, coroutine_factory):
        """Schedule a controller coroutine on the bot's event loop and wait."""
        loop = self.server.loop
        if loop is None or loop.is_closed():
            return {"ok": False, "state": "unknown", "detail": "Bot event loop is not available."}
        try:
            future = asyncio.run_coroutine_threadsafe(coroutine_factory(), loop)
            return future.result(timeout=REQUEST_TIMEOUT)
        except Exception as e:
            logger.exception("Control request failed: %s", e)
            return {"ok": False, "state": "unknown", "detail": f"Request failed: {e}"}

    # ------------------------------------------------------------------
    # Routing
    # ------------------------------------------------------------------
    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)

        if route == "/health":
            self._respond(200, "OK", "text/plain; charset=utf-8")
            return

        if route == "/":
            # The service root stays reachable without a token so the link can
            # be opened (and port-scanned) safely; details still need the token.
            self._handle_status(query, as_dashboard=True, allow_public=True)
            return

        if route == "/status":
            self._handle_status(query, as_dashboard=not self._wants_json(query))
            return

        if route == "/wake":
            self._handle_transition(query, wake=True)
            return

        if route == "/sleep":
            self._handle_transition(query, wake=False)
            return

        if self._wants_json(query):
            self._respond_json(404, {"error": "Unknown endpoint", "path": parsed.path})
        else:
            self._respond(404, render_message_page(
                "Not found",
                f"<p>No endpoint at <code>{html.escape(parsed.path)}</code>.</p>",
                "idle",
            ))

    # Waking by POST is allowed so the link can also be used from a form/webhook.
    def do_POST(self):
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        if route == "/wake":
            self._handle_transition(query, wake=True)
        elif route == "/sleep":
            self._handle_transition(query, wake=False)
        else:
            self._respond_json(404, {"error": "Unknown endpoint", "path": parsed.path})

    # ------------------------------------------------------------------
    # Handlers
    # ------------------------------------------------------------------
    def _handle_status(self, query: dict, as_dashboard: bool, allow_public: bool = False) -> None:
        ok, error = self._authorized(query)
        if not ok:
            if allow_public and as_dashboard:
                # Confirm the service is up without revealing subscriber data.
                self._respond(200, render_landing_page(str(self.controller.state)))
            elif as_dashboard:
                self._respond(403, render_message_page("Access denied", f"<p>{html.escape(error)}</p>", "idle"))
            else:
                self._respond_json(403, {"error": error})
            return

        snapshot = self.controller.snapshot()
        if as_dashboard:
            token = (query.get("token") or [""])[0]
            self._respond(200, render_dashboard(snapshot, token))
        else:
            self._respond_json(200, snapshot)

    def _handle_transition(self, query: dict, wake: bool) -> None:
        # Stopping the bot is the destructive direction, so it always needs a token.
        ok, error = self._authorized(query, require_token=not wake)
        if not ok:
            if self._wants_json(query):
                self._respond_json(403, {"error": error})
            else:
                self._respond(403, render_message_page("Access denied", f"<p>{html.escape(error)}</p>", "idle"))
            return

        actor = (query.get("by") or ["control-link"])[0][:64]
        if wake:
            result = self._run_async(lambda: self.controller.start_polling(actor=actor))
            title = "Bot is awake" if result.get("ok") else "Could not start the bot"
        else:
            result = self._run_async(lambda: self.controller.stop_polling(actor=actor))
            title = "Bot is asleep" if result.get("ok") else "Could not stop the bot"

        status_code = 200 if result.get("ok") else 500
        if self._wants_json(query):
            self._respond_json(status_code, result)
            return

        token = (query.get("token") or [""])[0]
        snapshot = self.controller.snapshot()
        body = (
            f"<p class=\"lead\">{html.escape(str(result.get('detail', '')))}</p>"
            + render_dashboard_body(snapshot, token)
        )
        self._respond(status_code, render_message_page(title, body, str(snapshot.get("state", "idle"))))


# ----------------------------------------------------------------------
# HTML rendering
# ----------------------------------------------------------------------
PAGE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>{title}</title>
<style>
  :root {{ color-scheme: light dark; --bg:#f8fafc; --card:#ffffff; --text:#0f172a;
           --muted:#64748b; --line:#e2e8f0; --accent:#2563eb; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --bg:#0b1120; --card:#131c2e; --text:#e8eefb; --muted:#94a3b8;
             --line:#24314b; --accent:#60a5fa; }}
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; padding:32px 16px; background:var(--bg); color:var(--text);
          font:16px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
  .wrap {{ max-width: 720px; margin:0 auto; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:14px;
           padding:24px; margin-bottom:16px; }}
  h1 {{ font-size:1.5rem; margin:0 0 4px; letter-spacing:-0.01em; }}
  h2 {{ font-size:0.8rem; text-transform:uppercase; letter-spacing:0.08em;
        color:var(--muted); margin:0 0 12px; }}
  p {{ margin:0 0 12px; }}
  .lead {{ font-size:1.05rem; }}
  .badge {{ display:inline-block; padding:3px 10px; border-radius:999px; font-size:0.8rem;
            font-weight:600; color:#fff; background:{state_color}; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.95rem; }}
  th, td {{ text-align:left; padding:8px 4px; border-bottom:1px solid var(--line); }}
  th {{ color:var(--muted); font-weight:600; font-size:0.85rem; }}
  td.num {{ text-align:right; font-variant-numeric:tabular-nums; }}
  tr:last-child td {{ border-bottom:none; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; }}
  .stat {{ border:1px solid var(--line); border-radius:10px; padding:12px; }}
  .stat b {{ display:block; font-size:1.3rem; font-variant-numeric:tabular-nums; }}
  .stat span {{ color:var(--muted); font-size:0.82rem; }}
  .actions {{ display:flex; gap:10px; flex-wrap:wrap; }}
  a.btn {{ display:inline-block; padding:10px 16px; border-radius:9px; text-decoration:none;
           font-weight:600; background:var(--accent); color:#fff; }}
  a.btn.ghost {{ background:transparent; color:var(--accent); border:1px solid var(--accent); }}
  code {{ background:rgba(127,127,127,.14); padding:1px 5px; border-radius:4px; font-size:0.9em; }}
  footer {{ color:var(--muted); font-size:0.82rem; text-align:center; }}
</style>
</head>
<body>
<div class="wrap">
{body}
<footer>Sakorl Telegram notification bot · keep this link private</footer>
</div>
</body>
</html>
"""


def render_message_page(title: str, body_html: str, state: str) -> str:
    """Wrap a short message in the standard page shell."""
    color = STATE_COLORS.get(state, STATE_COLORS["idle"])
    body = (
        f'<div class="card"><h1>{html.escape(title)}</h1>'
        f'<p><span class="badge">{html.escape(state)}</span></p>{body_html}</div>'
    )
    return PAGE_TEMPLATE.format(title=html.escape(title), body=body, state_color=color)


def render_landing_page(state: str) -> str:
    """
    Public page for the service root.

    Shown when no valid control token was supplied: it proves the host is awake
    without exposing the Newsletter Lists or the controls.
    """
    running = state == "running"
    body = (
        '<div class="card">'
        "<h1>Sakorl notification bot</h1>"
        f'<p><span class="badge">{html.escape(state)}</span></p>'
        '<p class="lead">'
        + (
            "The server is online and the bot is delivering new posts."
            if running
            else "The server is online, but the bot is not listening yet."
        )
        + "</p>"
        "<p style=\"color:var(--muted);font-size:0.9rem\">Administrators: open the "
        "control link provided by your technical team to start or stop the bot.</p>"
        "</div>"
    )
    color = STATE_COLORS.get(state, STATE_COLORS["idle"])
    return PAGE_TEMPLATE.format(
        title="Sakorl notification bot", body=body, state_color=color
    )


def render_dashboard_body(snapshot: dict, token: str = "") -> str:
    """Render the status cards shared by the dashboard and the wake/sleep pages."""
    audience = snapshot.get("audience") or {}
    safe_token = html.escape(quote(token, safe="")) if token else ""
    suffix = f"?token={safe_token}" if safe_token else ""
    json_suffix = f"{suffix}&amp;format=json" if safe_token else "?format=json"

    topic_rows = "".join(
        "<tr>"
        f"<td>{html.escape(str(topic.get('name', '')))}</td>"
        f"<td>{html.escape(str(topic.get('category', '')))}</td>"
        f"<td class=\"num\"><code>{topic.get('thread_id')}</code></td>"
        f"<td class=\"num\">{topic.get('subscribers', 0)}</td>"
        "</tr>"
        for topic in (snapshot.get("topics") or [])
    ) or '<tr><td colspan="4"><em>No topics configured (set TELEGRAM_TOPICS).</em></td></tr>'

    return f"""
<div class="card">
  <h2>Session</h2>
  <div class="grid">
    <div class="stat"><b>{html.escape(str(snapshot.get('uptime_human', 'n/a')))}</b><span>Polling uptime</span></div>
    <div class="stat"><b>{html.escape(str(snapshot.get('process_uptime_human', 'n/a')))}</b><span>Process uptime</span></div>
    <div class="stat"><b>{snapshot.get('relayed_posts', 0)}</b><span>Posts relayed</span></div>
    <div class="stat"><b>{snapshot.get('delivered_messages', 0)}</b><span>Messages delivered</span></div>
    <div class="stat"><b>{audience.get('active_subscribers', 0)}</b><span>Active subscribers</span></div>
    <div class="stat"><b>{audience.get('known_users', 0)}</b><span>Users reached bot</span></div>
  </div>
</div>

<div class="card">
  <h2>Newsletter lists</h2>
  <table>
    <thead><tr><th>Topic</th><th>Category</th><th class="num">Thread</th><th class="num">Subscribers</th></tr></thead>
    <tbody>{topic_rows}</tbody>
  </table>
</div>

<div class="card">
  <h2>Controls</h2>
  <div class="actions">
    <a class="btn" href="/wake{suffix}">▶ Start the bot</a>
    <a class="btn ghost" href="/sleep{suffix}">■ Stop the bot</a>
    <a class="btn ghost" href="/status{json_suffix}">{{ }} JSON status</a>
  </div>
  <p style="margin-top:14px;color:var(--muted);font-size:0.85rem">
    Delivery mode <code>{html.escape(str(snapshot.get('delivery_mode', '')))}</code> ·
    start mode <code>{html.escape(str(snapshot.get('start_mode', '')))}</code> ·
    idle for {html.escape(str(snapshot.get('idle_for_human', 'n/a')))}
  </p>
</div>
"""


def render_dashboard(snapshot: dict, token: str = "") -> str:
    """Render the full status dashboard."""
    state = str(snapshot.get("state", "idle"))
    color = STATE_COLORS.get(state, STATE_COLORS["idle"])
    header = (
        '<div class="card">'
        "<h1>Sakorl notification bot</h1>"
        f'<p><span class="badge">{html.escape(state)}</span></p>'
        "<p class=\"lead\">"
        + (
            "The bot is listening to the community group and delivering new posts."
            if state == "running"
            else "The bot is online but not listening yet. Press <b>Start the bot</b> below."
        )
        + "</p></div>"
    )
    body = header + render_dashboard_body(snapshot, token)
    return PAGE_TEMPLATE.format(title="Sakorl notification bot", body=body, state_color=color)


# ----------------------------------------------------------------------
# Server wrapper
# ----------------------------------------------------------------------
class ControlApiServer:
    """Runs the control API on a daemon thread alongside the bot."""

    def __init__(self, controller, config, loop: asyncio.AbstractEventLoop):
        self.controller = controller
        self.config = config
        self.loop = loop
        self.port = resolve_control_port()
        self._server: Optional[ControlServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> bool:
        """Bind and serve. Returns False when disabled or unavailable."""
        if self.port <= 0:
            logger.info("Control API disabled (port set to 0).")
            return False

        try:
            self._server = ControlServer(
                ("0.0.0.0", self.port),
                ControlRequestHandler,
                self.controller,
                self.config,
            )
            self._server.loop = self.loop
            self._thread = threading.Thread(
                target=self._server.serve_forever,
                name="control-api",
                daemon=True,
            )
            self._thread.start()
            logger.info("Control API listening on 0.0.0.0:%d", self.port)

            wake_url = self.config.control_url("/wake")
            if wake_url:
                logger.info("Administrators can start the bot at: %s", wake_url)
            if not self.config.control_token:
                logger.warning(
                    "CONTROL_TOKEN is not set: /wake and /status are public and "
                    "/sleep is disabled. Set CONTROL_TOKEN to secure the control API."
                )
            return True

        except Exception as e:
            logger.error("Could not start control API on port %d: %s", self.port, e)
            return False

    def shutdown(self) -> None:
        """Stop serving requests."""
        if self._server:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception as e:
                logger.warning("Error while shutting down control API: %s", e)
            finally:
                self._server = None
