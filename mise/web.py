"""Mise web UI + JSON API (Python standard library only).

Run inside a Fly.io Sprite with:

    python3 -m mise web --host 0.0.0.0 --port 8080

or locally:

    python3 -m mise web --port 8080
"""

from __future__ import annotations

import json
import sys
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import __version__, agent, connectors, store
from . import recipes as recipes_mod

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY = 64 * 1024


def build_state(today: date | None = None) -> dict:
    snap = store.snapshot(today)
    snap["connector"] = connectors.connector_status()
    snap["app"] = {"name": "Mise", "version": __version__}
    return snap


class MiseHandler(BaseHTTPRequestHandler):
    server_version = "Mise/" + __version__

    # ---- helpers ---------------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        sys.stderr.write(f"[mise] {self.address_string()} {fmt % args}\n")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj: dict, status: int = 200) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            raise ValueError("bad Content-Length")
        if length > MAX_BODY:
            raise ValueError("request body too large")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"invalid JSON: {exc}")
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    # ---- GET -------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path in ("/", "/index.html"):
                html_path = STATIC_DIR / "index.html"
                self._send(200, html_path.read_bytes(), "text/html; charset=utf-8")
                return
            if path == "/api/health":
                self._send_json({"ok": True, "app": "Mise", "version": __version__, "today_kst": store.today_kst().isoformat()})
                return
            if path == "/api/state":
                self._send_json({"ok": True, "state": build_state()})
                return
            if path == "/api/recipes":
                self._send_json({"ok": True, "recipes": recipes_mod.all_recipes()})
                return
            if path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
                return
            self._send_json({"ok": False, "error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001
            self._send_json({"ok": False, "error": str(exc)}, 500)

    # ---- POST ------------------------------------------------------------
    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            body = self._read_json()
            result, reply = self._dispatch(path, body)
            payload: dict = {"ok": True, "result": result, "state": build_state()}
            if reply is not None:
                payload["reply"] = reply
            self._send_json(payload)
        except ValueError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
        except connectors.ConnectorError as exc:
            self._send_json({"ok": False, "error": str(exc), "state": build_state()}, 502)
        except Exception as exc:  # noqa: BLE001
            self._send_json({"ok": False, "error": f"internal error: {exc}"}, 500)

    def _dispatch(self, path: str, body: dict) -> tuple[object, str | None]:
        if path == "/api/ask":
            text = str(body.get("text", ""))
            res = agent.handle(text)
            return res.get("data", {}), res.get("reply", "")
        if path == "/api/add":
            if body.get("text"):
                res = agent.handle(str(body["text"]))
                return res.get("data", {}), res.get("reply", "")
            item = store.add_item(
                name=str(body.get("name", "")),
                qty=float(body.get("qty", 1) or 1),
                unit=str(body.get("unit", "개") or "개"),
                storage=str(body.get("storage", "fridge") or "fridge"),
                expires=(str(body["expires"]) if body.get("expires") else None),
            )
            view = store.item_view(item)
            return {"item": view}, f"🧊 {view['name']} {view['qty']:g}{view['unit']} 추가 · {view['badge']}"
        if path == "/api/use":
            removed = store.consume_item(str(body.get("id", "")))
            if removed is None:
                raise ValueError("item not found")
            return {"item": removed}, f"✅ {removed['name']} 사용 완료로 정리했어요."
        if path == "/api/toss":
            removed = store.toss_item(str(body.get("id", "")))
            if removed is None:
                raise ValueError("item not found")
            return {"item": removed}, f"🗑️ {removed['name']} 버렸어요. 스웨터에 한 코 풀렸어요…"
        if path == "/api/cook":
            res = store.cook_recipe(str(body.get("recipe_id", "")), leftover=bool(body.get("leftover", False)))
            reply = f"🍲 {res['recipe']['name']} 조리 완료! 재료 {', '.join(res['consumed']) or '—'} 차감, 스웨터에 {res['patch']} 패치를 떴어요."
            return res, reply
        if path == "/api/timer":
            minutes = float(body.get("minutes", 0) or 0)
            timer = store.add_timer(str(body.get("label", "타이머")), minutes)
            view = store.timer_view(timer)
            return {"timer": view}, f"⏱️ 타이머 시작: {timer['label']} · {view['remaining_label']}"
        if path == "/api/timer/complete":
            removed = store.complete_timer(str(body.get("id", "")))
            if removed is None:
                raise ValueError("timer not found")
            return {"timer": removed}, f"⏱️ 타이머 완료: {removed['label']}"
        if path == "/api/prep":
            items = store.set_prep(str(body.get("recipe_id", "")))
            return {"prep": items}, f"📋 조리 체크리스트 {len(items)}단계를 준비했어요."
        if path == "/api/prep/toggle":
            item = store.toggle_prep(str(body.get("id", "")))
            if item is None:
                raise ValueError("prep item not found")
            return {"prep_item": item}, None
        if path == "/api/note":
            note = store.add_note(str(body.get("text", "")))
            return {"note": note}, f"📝 메모 저장: {note['text']}"
        if path == "/api/shop/add":
            entry = store.add_shopping(str(body.get("name", "")), str(body.get("qty", "")))
            return {"shopping": entry}, f"🛒 장보기 목록에 '{entry['name']}' 담았어요."
        if path == "/api/shop/toggle":
            entry = store.toggle_shopping(str(body.get("id", "")))
            if entry is None:
                raise ValueError("shopping item not found")
            return {"shopping": entry}, None
        if path == "/api/shop/remove":
            removed = store.remove_shopping(str(body.get("id", "")))
            if not removed:
                raise ValueError("shopping item not found")
            return {"removed": True}, None
        if path == "/api/sync":
            res = connectors.sync_ledger()
            issue = res.get("issue") or {}
            reply = (
                f"{'LIVE 커넥터' if res['mode'] == 'live' else 'MOCK 로컬'}로 GitHub에 동기화했어요 · "
                f"{res['repo']} · issue #{issue.get('number')} ({issue.get('action')})"
            )
            return res, reply
        if path == "/api/restore":
            res = connectors.restore_ledger()
            return res, f"GitHub에서 원장을 복원했어요 · 재고 {res['items']}개"
        if path == "/api/seed":
            res = store.seed_sample()
            return res, f"🧊 서울 자취 요리사 12월 냉장고 샘플 {res['items']}개를 채웠어요."
        if path == "/api/reset":
            store.reset_all()
            return {"reset": True}, "초기화했어요."
        raise ValueError("not found")


class MiseServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve(host: str = "0.0.0.0", port: int = 8080) -> None:
    httpd = MiseServer((host, port), MiseHandler)
    conn = connectors.connector_status()
    print(f"[mise] Mise v{__version__} listening on http://{host}:{port}", flush=True)
    print(f"[mise] data dir: {store.data_dir()}", flush=True)
    print(f"[mise] github connector: mode={conn['mode']} how={conn['how']} repo={conn['repo']}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
