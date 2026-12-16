"""A local stand-in for the PasterLink API v1, for tests and offline experiments.

It is NOT the real API. It reproduces the documented behaviour of the
published OpenAPI description closely enough to test this bot end to end
(through the official pasterlink package) without an API key or any production data.

Copied from https://github.com/PasterLink/pasterlink-api (tests/mock_server.py).
Keep the copies in sync when the API changes.

Test API keys:
    test-creator-key      a Creator Mode account
    test-regular-key      an account without Creator Mode (403 FORBIDDEN)
    test-ratelimit-key    a creator whose first 2 requests are rate limited (429)
Anything else is rejected with 401.

Run it directly:  python tests/mock_server.py --port 8787
Then point the bot at it:
    PASTERLINK_API_URL=http://127.0.0.1:8787/api/v1
and connect in Telegram with the key test-creator-key.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import re
import secrets
import string
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PREFIX = "/api/v1"
PER_PAGE = 25
RATE_LIMIT = 60
IDEMPOTENCY_TTL = 60
CREATOR, REGULAR, LIMITED = "test-creator-key", "test-regular-key", "test-ratelimit-key"
OWNER_ID, OTHER_ID = 1, 2
HTML_TAG = re.compile(r"<\s*/?\s*[a-z][^>]*>", re.I)


def iso(ts: dt.datetime) -> str:
    return ts.isoformat(timespec="seconds")


def list_iso(ts: dt.datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%S.000000Z")


class State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.pastes: dict[str, dict] = {}
        self.next_id = 1
        self.idempotency: dict[str, tuple[float, str, int, dict]] = {}
        self.limited_hits = 0
        self.window: dict[str, list[float]] = {}
        # A paste owned by someone else, to exercise 403/404 ownership rules.
        self._insert(OTHER_ID, "Someone else's paste", "<p>Not yours</p>", slug="otherUs1")

    def _insert(self, owner: int, title, body: str, slug: str | None = None, password=None, as_button=False) -> dict:
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        slug = slug or "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(8))
        paste = {
            "id": self.next_id, "slug": slug, "owner": owner, "title": title, "body": body,
            "as_button": bool(as_button), "status": "active", "seen_nbr": 0,
            "password": password, "created_at": now, "updated_at": now,
        }
        self.next_id += 1
        self.pastes[slug] = paste
        return paste


STATE = State()


def format_body(body: str) -> str:
    if HTML_TAG.search(body):
        return body  # the real API sanitizes HTML; the mock keeps it as is
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "".join("<p><br></p>" if not line else f"<p>{html.escape(line)}</p>" for line in lines)


def full(p: dict, status_override="keep") -> dict:
    return {
        "id": p["id"], "slug": p["slug"], "url": f"https://pasterlink.com/paste/{p['slug']}",
        "title": p["title"], "body": p["body"], "as_button": p["as_button"],
        "status": p["status"] if status_override == "keep" else status_override,
        "seen_nbr": p["seen_nbr"], "password_protected": bool(p["password"]),
        "created_at": iso(p["created_at"]), "updated_at": iso(p["updated_at"]),
    }


def summary(p: dict) -> dict:
    return {
        "id": p["id"], "slug": p["slug"], "title": p["title"], "status": p["status"],
        "as_button": p["as_button"], "seen_nbr": p["seen_nbr"],
        "created_at": list_iso(p["created_at"]), "updated_at": list_iso(p["updated_at"]),
    }


def validate(payload: dict, update: bool) -> dict:
    errors: dict[str, list[str]] = {}

    def err(field, msg):
        errors.setdefault(field, []).append(msg)

    if update:
        for field in ("slug", "status", "password_code"):
            if field in payload:
                err(field, f"The {field} field is prohibited.")
    elif "password_code" in payload:
        err("password_code", "The password code field is prohibited.")

    if "body" in payload or not update:
        body = payload.get("body")
        if body is None and not update:
            err("body", "The body field is required.")
        elif not isinstance(body, str):
            err("body", "The body field must be a string.")
        elif len(body) > 500000:
            err("body", "The body field must not be greater than 500000 characters.")
        elif not re.sub(r"<[^>]*>|&nbsp;|\s", "", body):
            err("body", "The paste content cannot be empty.")
    for field in ("title", "password"):
        value = payload.get(field)
        if value is not None and (not isinstance(value, str) or len(value) > 255):
            err(field, f"The {field} field must be a string of at most 255 characters.")
    if payload.get("as_button") not in (None, True, False, 0, 1, "0", "1", "true", "false"):
        err("as_button", "The as button field must be true or false.")
    return errors


def as_bool(v) -> bool:
    return v in (True, 1, "1", "true")


class Handler(BaseHTTPRequestHandler):
    server_version = "PasterLinkMock/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # keep test output quiet
        pass

    # ---------------------------------------------------------------- plumbing
    def send(self, status: int, body, headers: dict | None = None, content_type="application/json"):
        raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(raw)

    def error(self, status: int, code: str, message: str, details=None, headers=None):
        err = {"code": code, "message": message}
        if details:
            err["details"] = details
        self.send(status, {"error": err}, headers)

    def read_json(self):
        raw = self.raw_body
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    # ---------------------------------------------------------------- dispatch
    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PATCH(self):
        self.route("PATCH")

    def do_DELETE(self):
        self.route("DELETE")

    def route(self, method: str):
        # Always consume the body first: on a kept-alive connection, unread bytes
        # would otherwise be parsed as the next request.
        length = int(self.headers.get("Content-Length") or 0)
        self.raw_body = self.rfile.read(length) if length else b""
        url = urlparse(self.path)
        path = url.path.rstrip("/")
        if path == "/__reset" and method == "POST":
            with STATE.lock:
                STATE.reset()
            return self.send(204, "")
        routes = {
            ("GET", "/pastes"): self.list_pastes, ("POST", "/pastes"): self.create_paste,
            ("GET", "/analytics"): self.analytics, ("GET", "/earnings"): self.earnings,
            ("GET", "/profile"): self.profile,
        }
        if not path.startswith(PREFIX + "/"):
            return self.send(404, "<!DOCTYPE html><title>Not found</title>", content_type="text/html; charset=utf-8")
        sub = path[len(PREFIX):]
        handler = routes.get((method, sub))
        slug = None
        m = re.fullmatch(r"/pastes/([^/]+)", sub)
        if handler is None and m and method in ("GET", "PATCH", "DELETE"):
            slug = m.group(1)
            handler = {"GET": self.get_paste, "PATCH": self.update_paste, "DELETE": self.delete_paste}[method]
        if handler is None:
            # Unknown API paths are not part of the API: the real site answers with an HTML page.
            return self.send(404, "<!DOCTYPE html><title>Not found</title>", content_type="text/html; charset=utf-8")

        token = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        with STATE.lock:
            rate = self.rate_headers(token)
            if token not in (CREATOR, REGULAR, LIMITED):
                return self.error(401, "UNAUTHORIZED", "Unauthorized.", headers=rate)
            if token == REGULAR:
                return self.error(403, "FORBIDDEN", "Creator account required.")
            if token == LIMITED and STATE.limited_hits < 2:
                STATE.limited_hits += 1
                return self.too_many(1)
            if rate["X-RateLimit-Remaining"] < 0:
                return self.too_many(60)
            self.rate = rate
            self.query = parse_qs(url.query)
            handler(slug) if slug is not None else handler()

    def rate_headers(self, token: str) -> dict:
        now = time.time()
        hits = [t for t in STATE.window.get(token, []) if now - t < 60] + [now]
        STATE.window[token] = hits
        return {"X-RateLimit-Limit": RATE_LIMIT, "X-RateLimit-Remaining": RATE_LIMIT - len(hits)}

    def too_many(self, retry_after: int):
        if "application/json" in (self.headers.get("Accept") or ""):
            return self.send(429, {"message": "Too Many Attempts."},
                             {"Retry-After": retry_after, "X-RateLimit-Limit": RATE_LIMIT, "X-RateLimit-Remaining": 0})
        return self.send(429, "<!DOCTYPE html><title>Too Many Requests</title>",
                         {"Retry-After": retry_after}, content_type="text/html; charset=utf-8")

    def ok(self, status: int, body, extra=None):
        headers = {"X-API-Version": "1", **self.rate, **(extra or {})}
        self.send(status, body, headers)

    # ---------------------------------------------------------------- endpoints
    def list_pastes(self):
        try:
            page = max(1, int(self.query.get("page", ["1"])[0]))
        except ValueError:
            page = 1
        mine = sorted((p for p in STATE.pastes.values() if p["owner"] == OWNER_ID),
                      key=lambda p: (p["created_at"], p["id"]), reverse=True)
        total = len(mine)
        items = mine[(page - 1) * PER_PAGE: page * PER_PAGE]
        self.ok(200, {"data": [summary(p) for p in items], "meta": {
            "current_page": page, "last_page": max(1, -(-total // PER_PAGE)), "per_page": PER_PAGE, "total": total}})

    def create_paste(self):
        payload = self.read_json()
        if payload is None:
            return self.error(422, "VALIDATION_FAILED", "The body field is required.",
                              {"body": ["The body field is required."]})
        key = self.headers.get("Idempotency-Key")
        payload_hash = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        if key:
            cached = STATE.idempotency.get(key)
            if cached and time.time() - cached[0] < IDEMPOTENCY_TTL:
                if cached[1] != payload_hash:
                    return self.error(409, "IDEMPOTENCY_KEY_REUSED",
                                      "The Idempotency-Key was already used with a different request payload.")
                return self.ok(cached[2], cached[3], {"Idempotency-Replay": "true"})
        errors = validate(payload, update=False)
        if errors:
            first = next(iter(errors.values()))[0]
            return self.error(422, "VALIDATION_FAILED", first, errors)
        paste = STATE._insert(OWNER_ID, payload.get("title") or None, format_body(payload["body"]),
                              password=payload.get("password") or None, as_button=as_bool(payload.get("as_button")))
        body = full(paste, status_override=None)
        if key:
            STATE.idempotency[key] = (time.time(), payload_hash, 201, body)
        self.ok(201, body)

    def owned(self, slug: str, missing_is_404_for_others: bool):
        paste = STATE.pastes.get(slug)
        if paste is None:
            self.error(404, "NOT_FOUND", "Not found.")
            return None
        if paste["owner"] != OWNER_ID:
            if missing_is_404_for_others:
                self.error(404, "NOT_FOUND", "Not found.")
            else:
                self.error(403, "FORBIDDEN", "You do not have permission to perform this action.")
            return None
        return paste

    def get_paste(self, slug):
        paste = self.owned(slug, missing_is_404_for_others=True)
        if paste:
            self.ok(200, full(paste))

    def update_paste(self, slug):
        payload = self.read_json()
        if payload is None:
            return self.error(422, "VALIDATION_FAILED", "The given data was invalid.", {"body": ["Invalid JSON."]})
        if slug not in STATE.pastes:
            return self.error(404, "NOT_FOUND", "Not found.")
        errors = validate(payload, update=True)  # validation runs before authorization
        if errors:
            first = next(iter(errors.values()))[0]
            return self.error(422, "VALIDATION_FAILED", first, errors)
        paste = self.owned(slug, missing_is_404_for_others=False)
        if not paste:
            return
        if "title" in payload:
            paste["title"] = payload["title"] or None
        if "body" in payload:
            paste["body"] = format_body(payload["body"])
        if "as_button" in payload:
            paste["as_button"] = as_bool(payload["as_button"])
        if "password" in payload:
            paste["password"] = payload["password"] or None
        paste["updated_at"] = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        self.ok(200, full(paste))

    def delete_paste(self, slug):
        paste = self.owned(slug, missing_is_404_for_others=False)
        if paste:
            del STATE.pastes[slug]
            self.ok(200, {"message": "Paste deleted."})

    def analytics(self):
        period = self.query.get("period", ["7days"])[0]
        if period not in ("7days", "30days", "6months"):
            period = "7days"
        days = {"7days": 7, "30days": 30, "6months": 183}[period]
        end = dt.date.today()
        start = end - dt.timedelta(days=days - 1)
        daily = [{"date": (start + dt.timedelta(days=i)).isoformat(), "views": 0, "unique_visitors": 0}
                 for i in range(days)]
        self.ok(200, {
            "period": period, "dateRange": {"start": start.isoformat(), "end": end.isoformat()},
            "totals": {"views": 0, "unique_visitors": 0}, "daily": daily,
            "countries": [], "devices": [], "referrers": [],
        })

    def earnings(self):
        self.ok(200, {"enabled": False, "summary": {
            "finalized_count": 0, "finalized_amount_cents": 0, "today_amount_cents": 0,
            "this_month_amount_cents": 0, "available_balance_cents": 0, "pending_payout_amount_cents": 0,
            "pending_payout_count": 0, "total_paid_cents": 0, "minimum_payout_cents": 1000}})

    def profile(self):
        views = sum(p["seen_nbr"] for p in STATE.pastes.values() if p["owner"] == OWNER_ID)
        self.ok(200, {
            "id": OWNER_ID, "name": "Test Creator", "email": "creator@example.com", "role": "creator",
            "is_creator": True, "creator_mode_enabled": True, "creator_unlocked_at": "2026-01-01T00:00:00+00:00",
            "creator_announcement_dismissed_at": None, "total_paste_views": views,
            "creator_unlock_threshold": 1000, "creator_unlock_progress": min(100, round(views / 10)),
            "remaining_views_to_creator": max(0, 1000 - views), "profile_photo_url": None,
            "created_at": "2025-06-01T00:00:00+00:00", "profile": {"bio": None, "show_pastes_public": False},
        })


def serve(port: int = 0) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Local PasterLink API v1 mock (not the real API).")
    ap.add_argument("--port", type=int, default=8787)
    port = ap.parse_args().port
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"PasterLink API mock on http://127.0.0.1:{port}{PREFIX}  (keys: {CREATOR}, {REGULAR}, {LIMITED})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
