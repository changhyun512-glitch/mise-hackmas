"""Sprites connector access for Mise (GitHub, via the Fly.io Sprites gateway).

Inside a Sprites 2 Sprite the gateway lives at
``http://sprite.internal/v1/gateway``. Calls carry **no Authorization header**:
the gateway identifies the calling Sprite and attaches the stored GitHub
credential, so no token ever enters the Sprite.

For local development and tests there is a filesystem-backed MOCK that
mirrors the same operations. The UI and API always report which mode is
active (``live`` vs ``mock``) — a mock is never presented as live.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from . import recipes as recipes_mod
from .store import (
    data_dir,
    days_left,
    iso_now,
    item_view,
    load_meta,
    load_pantry,
    load_state,
    now_kst,
    save_meta,
    save_pantry,
    save_state,
    today_kst,
)

DEFAULT_GATEWAY_LIST = "http://sprite.internal/v1/gateway/list"
DATA_PREFIX = "mise"
PANTRY_PATH = f"{DATA_PREFIX}/pantry.json"
DIGEST_PATH = f"{DATA_PREFIX}/EAT_ME_FIRST.md"
ISSUE_TITLE = "[Mise] Shopping list"
MOCK_REPO = "demo-chef/mise-kitchen"


class ConnectorError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------


def _find_github_in_gateway_list(payload: Any) -> str | None:
    """Walk the /v1/gateway/list JSON for a connected GitHub gateway URL."""
    if isinstance(payload, dict):
        for key in ("connections", "connected"):
            conns = payload.get(key)
            if isinstance(conns, list):
                for c in conns:
                    if not isinstance(c, dict):
                        continue
                    base = c.get("gateway_base_url") or c.get("gateway_url")
                    hint = " ".join(
                        str(c.get(k, "")) for k in ("provider", "name", "slug", "provider_slug", "id")
                    ).lower()
                    if base and ("github" in str(base).lower() or "github" in hint):
                        return str(base)
        for v in payload.values():
            found = _find_github_in_gateway_list(v)
            if found:
                return found
    elif isinstance(payload, list):
        for v in payload:
            found = _find_github_in_gateway_list(v)
            if found:
                return found
    return None


def discover_github() -> dict[str, Any]:
    """Decide how Mise will reach GitHub: live Sprites connector or local mock."""
    env_url = os.environ.get("MISE_GITHUB_GATEWAY_URL", "").strip()
    if env_url:
        return {"mode": "live", "gateway_base_url": env_url.rstrip("/"), "how": "env", "detail": "MISE_GITHUB_GATEWAY_URL"}

    sprite_env = shutil.which("sprite-env")
    if sprite_env:
        try:
            proc = subprocess.run(
                [sprite_env, "connectors", "find", "github", "--json"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                match = data.get("match")
                connector = data.get("connector") or {}
                base = connector.get("gateway_base_url")
                if match == "connected" and base:
                    return {
                        "mode": "live",
                        "gateway_base_url": str(base).rstrip("/"),
                        "how": "sprite-env",
                        "detail": "sprite-env connectors find github: connected",
                    }
                return {
                    "mode": "mock",
                    "gateway_base_url": None,
                    "how": "sprite-env",
                    "detail": f"sprite-env match={match}: {(data.get('next_step') or 'connector not connected')[:200]}",
                }
        except Exception as exc:  # noqa: BLE001
            detail = f"sprite-env lookup failed: {exc}"
    else:
        detail = "sprite-env not on PATH (not inside a Sprite)"

    # HTTP fallback: ask the Sprites gateway directly.
    list_url = os.environ.get("SPRITES_GATEWAY_LIST_URL", DEFAULT_GATEWAY_LIST)
    try:
        req = urllib.request.Request(list_url, headers={"Accept": "application/json", "User-Agent": "mise-agent/1.0"})
        with urllib.request.urlopen(req, timeout=2) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
        base = _find_github_in_gateway_list(payload)
        if base:
            return {"mode": "live", "gateway_base_url": base.rstrip("/"), "how": "gateway-list", "detail": "gateway /list"}
        return {"mode": "mock", "gateway_base_url": None, "how": "gateway-list", "detail": "github connector not connected"}
    except Exception:
        return {"mode": "mock", "gateway_base_url": None, "how": "mock", "detail": detail}


def configured_repo(mode: str) -> str:
    repo = os.environ.get("MISE_GITHUB_REPO", "").strip()
    if repo:
        return repo.strip("/")
    if mode == "mock":
        return MOCK_REPO
    return ""


# --------------------------------------------------------------------------
# Backends (same high-level interface)
# --------------------------------------------------------------------------


class LiveBackend:
    """Calls the Sprites gateway; the gateway attaches the GitHub credential."""

    def __init__(self, base_url: str, timeout: float = 20.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        url = self.base_url + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/vnd.github+json",
                "User-Agent": "mise-agent/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                try:
                    return resp.status, json.loads(raw) if raw else None
                except json.JSONDecodeError:
                    return resp.status, raw
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(raw)
            except Exception:  # noqa: BLE001
                parsed = {"message": raw[:300]}
            return exc.code, parsed
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(f"Sprites gateway request failed: {exc}") from exc

    def _fail(self, status: int, data: Any, what: str) -> ConnectorError:
        msg = data.get("message") if isinstance(data, dict) else str(data)[:200]
        hint = ""
        if status in (401, 403, 404):
            hint = " (check connector access policy — the Sprite must be authorized for this connector)"
        return ConnectorError(f"GitHub API {status} on {what}: {msg}{hint}")

    def get_file(self, repo: str, path: str) -> dict[str, Any] | None:
        status, data = self._request("GET", f"/repos/{repo}/contents/{path}")
        if status == 404:
            return None
        if status >= 400:
            raise self._fail(status, data, f"GET {path}")
        if not isinstance(data, dict):
            raise ConnectorError(f"Unexpected GitHub response for {path}")
        content = data.get("content", "")
        if data.get("encoding") == "base64":
            try:
                text = base64.b64decode(content).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                text = ""
        else:
            text = str(content)
        return {"sha": data.get("sha"), "text": text, "html_url": data.get("html_url")}

    def put_file(self, repo: str, path: str, text: str, message: str, sha: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
        }
        if sha:
            body["sha"] = sha
        status, data = self._request("PUT", f"/repos/{repo}/contents/{path}", body)
        if status >= 400:
            raise self._fail(status, data, f"PUT {path}")
        commit = (data or {}).get("commit") if isinstance(data, dict) else None
        return {"sha": ((data or {}).get("content") or {}).get("sha"), "commit": (commit or {}).get("sha")}

    def list_open_issues(self, repo: str, prefix: str) -> list[dict[str, Any]]:
        status, data = self._request("GET", f"/repos/{repo}/issues?state=open&per_page=50")
        if status >= 400:
            raise self._fail(status, data, "GET issues")
        if not isinstance(data, list):
            return []
        out = []
        for issue in data:
            if "pull_request" in issue:
                continue
            if str(issue.get("title", "")).startswith(prefix):
                out.append({"number": issue.get("number"), "title": issue.get("title"), "html_url": issue.get("html_url")})
        return out

    def create_issue(self, repo: str, title: str, body: str) -> dict[str, Any]:
        status, data = self._request("POST", f"/repos/{repo}/issues", {"title": title, "body": body})
        if status >= 400:
            raise self._fail(status, data, "POST issues")
        return {"number": (data or {}).get("number"), "html_url": (data or {}).get("html_url"), "action": "created"}

    def update_issue(self, repo: str, number: int, body: str) -> dict[str, Any]:
        status, data = self._request("PATCH", f"/repos/{repo}/issues/{number}", {"body": body})
        if status >= 400:
            raise self._fail(status, data, f"PATCH issue #{number}")
        return {"number": (data or {}).get("number"), "html_url": (data or {}).get("html_url"), "action": "updated"}


class MockBackend:
    """Filesystem mirror of the GitHub calls, so the demo runs anywhere.

    Everything is stored under ``<data>/mock_github/<owner>/<repo>/``.
    """

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or (data_dir() / "mock_github")

    def _safe(self, *parts: str) -> Path:
        cleaned = []
        for p in parts:
            s = str(p).replace("\\", "/").strip("/")
            if not s or ".." in s.split("/"):
                raise ConnectorError(f"unsafe path: {p}")
            cleaned.append(s)
        path = self.root
        for c in cleaned:
            path = path / c
        return path

    def _repo_dir(self, repo: str) -> Path:
        owner, _, name = repo.partition("/")
        if not owner or not name:
            raise ConnectorError("MISE_GITHUB_REPO must look like owner/repo")
        return self._safe(owner, name)

    def get_file(self, repo: str, path: str) -> dict[str, Any] | None:
        parts = str(path).strip("/").split("/")
        if ".." in parts:
            raise ConnectorError("unsafe path")
        f = self._repo_dir(repo) / "/".join(parts)
        if not f.exists():
            return None
        text = f.read_text(encoding="utf-8")
        sha = hashlib.sha1(text.encode("utf-8")).hexdigest()
        return {"sha": sha, "text": text, "html_url": f"mock://{repo}/{path}"}

    def put_file(self, repo: str, path: str, text: str, message: str, sha: str | None = None) -> dict[str, Any]:
        f = self._repo_dir(repo) / "/".join(str(path).strip("/").split("/"))
        if ".." in f.parts:
            raise ConnectorError("unsafe path")
        if sha is not None and f.exists():
            current = hashlib.sha1(f.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
            if current != sha:
                raise ConnectorError("GitHub API 409 on PUT: sha mismatch")
        elif sha is not None and not f.exists():
            raise ConnectorError("GitHub API 422 on PUT: sha given for a file that does not exist")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        f.with_suffix(f.suffix + ".commit.txt").write_text(message, encoding="utf-8")
        new_sha = hashlib.sha1(text.encode("utf-8")).hexdigest()
        return {"sha": new_sha, "commit": f"mock-commit-{new_sha[:7]}"}

    def _issues_path(self, repo: str) -> Path:
        return self._repo_dir(repo) / ".issues.json"

    def _load_issues(self, repo: str) -> dict[str, Any]:
        p = self._issues_path(repo)
        if not p.exists():
            return {"next": 1, "issues": []}
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {"next": 1, "issues": []}

    def _save_issues(self, repo: str, store: dict[str, Any]) -> None:
        p = self._issues_path(repo)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_open_issues(self, repo: str, prefix: str) -> list[dict[str, Any]]:
        store = self._load_issues(repo)
        return [
            {"number": i["number"], "title": i["title"], "html_url": f"mock://{repo}/issues/{i['number']}"}
            for i in store["issues"]
            if i.get("state", "open") == "open" and str(i.get("title", "")).startswith(prefix)
        ]

    def create_issue(self, repo: str, title: str, body: str) -> dict[str, Any]:
        store = self._load_issues(repo)
        number = int(store.get("next", 1))
        store["issues"].append({"number": number, "title": title, "body": body, "state": "open"})
        store["next"] = number + 1
        self._save_issues(repo, store)
        return {"number": number, "html_url": f"mock://{repo}/issues/{number}", "action": "created"}

    def update_issue(self, repo: str, number: int, body: str) -> dict[str, Any]:
        store = self._load_issues(repo)
        for i in store["issues"]:
            if i["number"] == number:
                i["body"] = body
                self._save_issues(repo, store)
                return {"number": number, "html_url": f"mock://{repo}/issues/{number}", "action": "updated"}
        raise ConnectorError(f"mock issue #{number} not found")

    def get_issue_body(self, repo: str, number: int) -> str | None:
        store = self._load_issues(repo)
        for i in store["issues"]:
            if i["number"] == number:
                return i.get("body")
        return None


# --------------------------------------------------------------------------
# High-level state
# --------------------------------------------------------------------------


def connector_status() -> dict[str, Any]:
    cfg = discover_github()
    repo = configured_repo(cfg["mode"])
    meta = load_meta()
    return {
        "provider": "github",
        "mode": cfg["mode"],
        "how": cfg["how"],
        "detail": cfg["detail"],
        "repo": repo or None,
        "live_ready": bool(cfg["mode"] == "live" and repo),
        "last_sync_at": meta.get("last_sync_at"),
        "last_restore_at": meta.get("last_restore_at"),
    }


def _backend_and_repo() -> tuple[Any, str, dict[str, Any]]:
    cfg = discover_github()
    repo = configured_repo(cfg["mode"])
    if cfg["mode"] == "live":
        if not repo:
            raise ConnectorError(
                "GitHub connector is connected, but MISE_GITHUB_REPO is not set (owner/repo). "
                "Create a private repo, then set MISE_GITHUB_REPO."
            )
        return LiveBackend(cfg["gateway_base_url"]), repo, cfg
    return MockBackend(), repo, cfg


def _now_label() -> str:
    return now_kst().strftime("%Y-%m-%d %H:%M KST")


def render_digest(pantry: dict[str, Any], state: dict[str, Any], today: date) -> str:
    views = [item_view(it, today) for it in pantry.get("items", [])]
    views.sort(key=lambda v: (v["days_left"] is None, v["days_left"] if v["days_left"] is not None else 0, v["name"]))
    urgent = [v for v in views if v["status"] in ("expired", "today", "urgent")]
    soon = [v for v in views if v["status"] == "soon"]
    recs = recipes_mod.recommend(pantry.get("items", []), today, limit=3)

    lines = [
        "# Mise — Eat Me First",
        "",
        f"_Generated by Mise on a Fly.io Sprite · {_now_label()}_",
        "",
        "## Eat first (next 48 hours)",
        "",
    ]
    if urgent:
        lines.append("| Item | Qty | Storage | Use by | Status |")
        lines.append("|---|---|---|---|---|")
        for v in urgent:
            lines.append(
                f"| {v['name']} | {v['qty']:g}{v['unit']} | {v['storage']} | {v.get('expires') or '-'} | {v['badge']} |"
            )
    else:
        lines.append("_Nothing urgent right now. Nice fridge._")

    lines += ["", "## Soon (3–5 days)", ""]
    if soon:
        for v in soon:
            lines.append(f"- {v['name']} — {v['qty']:g}{v['unit']} — {v['badge']} (use by {v.get('expires')})")
    else:
        lines.append("- _Nothing in the 3–5 day window._")

    lines += ["", "## Tonight's rescue", ""]
    if recs:
        for i, s in enumerate(recs, start=1):
            r = s["recipe"]
            lines.append(f"{i}. **{r['name']}** ({r['name_en']}, {r['time_min']} min) — match {s['coverage']}%")
            lines.append(f"   - uses: {', '.join(s['matched'])}")
            if s["urgent_used"]:
                lines.append(f"   - rescues: {', '.join(s['urgent_used'])}")
            if s["missing"]:
                lines.append(f"   - missing: {', '.join(s['missing'])}")
    else:
        lines.append("- _Not enough matching ingredients — add a few staples._")

    lines += ["", "## Shopping list", ""]
    shopping = state.get("shopping", [])
    if shopping:
        for s in shopping:
            mark = "x" if s.get("done") else " "
            qty = f" ({s['qty']})" if s.get("qty") else ""
            lines.append(f"- [{mark}] {s['name']}{qty}")
    else:
        lines.append("- _Shopping list is empty._")

    lines += [
        "",
        "## Mise's sweater",
        "",
        f"- Rescued cooks: {pantry.get('rescued', 0)}",
        f"- Wasted items: {pantry.get('wasted', 0)}",
        f"- Patches knitted: {' '.join(state.get('patches', [])) or '—'}",
        "",
        "_Mise is a hackathon demo, not a food-safety tool. It never certifies that something is safe to eat — check dates and smell for yourself._",
        "",
    ]
    return "\n".join(lines)


def render_shopping_issue(state: dict[str, Any]) -> str:
    lines = [
        "Auto-written by **Mise** from a Fly.io Sprite through the Sprites GitHub connector.",
        "The GitHub token never enters the Sprite. Tick items off here and run **Restore** in Mise to pull this list back.",
        "",
        "## 🛒 To buy",
        "",
    ]
    shopping = state.get("shopping", [])
    if shopping:
        for s in shopping:
            mark = "x" if s.get("done") else " "
            qty = f" — {s['qty']}" if s.get("qty") else ""
            note = f" ({s['note']})" if s.get("note") else ""
            lines.append(f"- [{mark}] {s['name']}{qty}{note}")
    else:
        lines.append("_Nothing on the list right now._")
    lines += [
        "",
        "---",
        f"_Last synced {_now_label()} by Mise._",
        "",
    ]
    return "\n".join(lines)


def sync_ledger(today: date | None = None) -> dict[str, Any]:
    """Push pantry.json + EAT_ME_FIRST.md + the shopping-list issue to GitHub."""
    today = today or today_kst()
    backend, repo, cfg = _backend_and_repo()

    pantry = load_pantry()
    state = load_state()
    # Include the sweater (patches/dropped stitches) so a restored Sprite gets it back too.
    payload = dict(pantry)
    payload["sweater"] = {
        "patches": list(state.get("patches", [])),
        "dropped": int(state.get("dropped", 0)),
    }
    pantry_text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    digest_text = render_digest(pantry, state, today)
    message = f"mise: sync kitchen ledger ({_now_label()})"

    files: list[dict[str, Any]] = []
    for path, text in ((PANTRY_PATH, pantry_text), (DIGEST_PATH, digest_text)):
        for attempt in range(2):
            existing = backend.get_file(repo, path)
            sha = existing.get("sha") if existing else None
            try:
                res = backend.put_file(repo, path, text, message, sha)
                files.append({"path": path, "status": "updated" if existing else "created", "sha": res.get("sha")})
                break
            except ConnectorError:
                if attempt == 1:
                    raise
                # sha changed between GET and PUT — loop once with a fresh sha

    issue_body = render_shopping_issue(state)
    open_issues = backend.list_open_issues(repo, "[Mise]")
    if open_issues:
        issue_res = backend.update_issue(repo, int(open_issues[0]["number"]), issue_body)
    else:
        issue_res = backend.create_issue(repo, ISSUE_TITLE, issue_body)

    meta = load_meta()
    meta.update(
        {
            "last_sync_at": iso_now(),
            "repo": repo,
            "mode": cfg["mode"],
            "how": cfg["how"],
            "issue_number": issue_res.get("number"),
            "issue_url": issue_res.get("html_url"),
        }
    )
    save_meta(meta)

    return {
        "ok": True,
        "mode": cfg["mode"],
        "how": cfg["how"],
        "repo": repo,
        "files": files,
        "issue": issue_res,
        "synced_at": meta["last_sync_at"],
    }


def restore_ledger() -> dict[str, Any]:
    """Pull pantry.json (and the shopping issue's checkboxes) back from GitHub."""
    backend, repo, cfg = _backend_and_repo()

    remote = backend.get_file(repo, PANTRY_PATH)
    if remote is None:
        raise ConnectorError(f"No {PANTRY_PATH} in {repo} yet — run Sync first.")

    try:
        remote_pantry = json.loads(remote["text"])
    except json.JSONDecodeError as exc:
        raise ConnectorError(f"Remote {PANTRY_PATH} is not valid JSON: {exc}") from exc
    if not isinstance(remote_pantry, dict) or not isinstance(remote_pantry.get("items"), list):
        raise ConnectorError(f"Remote {PANTRY_PATH} does not look like a Mise pantry.")

    current_pantry = load_pantry()
    merged = dict(remote_pantry)
    # keep the local sweater stats if the remote file has none
    for key in ("rescued", "wasted", "cooked"):
        if not merged.get(key) and current_pantry.get(key):
            merged[key] = current_pantry[key]
    save_pantry(merged)

    sweater = merged.get("sweater")
    if isinstance(sweater, dict) and (sweater.get("patches") or sweater.get("dropped")):
        state = load_state()
        state["patches"] = list(sweater.get("patches", state.get("patches", [])))
        state["dropped"] = int(sweater.get("dropped", state.get("dropped", 0)))
        save_state(state)

    # Pull the shopping-list issue checkboxes back into state.
    shopping_restored = 0
    issues = backend.list_open_issues(repo, "[Mise]")
    if issues and isinstance(backend, MockBackend):
        body = backend.get_issue_body(repo, int(issues[0]["number"])) or ""
        state = load_state()
        new_list = []
        for line in body.splitlines():
            line = line.strip()
            if line.startswith("- [") and "] " in line:
                done = line.startswith("- [x]") or line.startswith("- [X]")
                text = line.split("] ", 1)[1].strip()
                if text and not text.startswith("_"):
                    new_list.append({"id": f"shp_restored_{len(new_list)}", "name": text, "qty": "", "done": done, "note": ""})
        if new_list:
            state["shopping"] = new_list
            save_state(state)
            shopping_restored = len(new_list)
    elif issues and isinstance(backend, LiveBackend):
        # Live: read the issue body via the GitHub API (same connector).
        status, data = backend._request("GET", f"/repos/{repo}/issues/{int(issues[0]['number'])}")
        if status < 400 and isinstance(data, dict):
            body = str(data.get("body") or "")
            state = load_state()
            new_list = []
            for line in body.splitlines():
                line = line.strip()
                if line.startswith("- [") and "] " in line:
                    done = line.startswith("- [x]") or line.startswith("- [X]")
                    text = line.split("] ", 1)[1].strip()
                    if text and not text.startswith("_"):
                        new_list.append(
                            {"id": f"shp_restored_{len(new_list)}", "name": text, "qty": "", "done": done, "note": ""}
                        )
            if new_list:
                state["shopping"] = new_list
                save_state(state)
                shopping_restored = len(new_list)

    meta = load_meta()
    meta.update({"last_restore_at": iso_now(), "repo": repo, "mode": cfg["mode"]})
    save_meta(meta)

    return {
        "ok": True,
        "mode": cfg["mode"],
        "repo": repo,
        "items": len(merged.get("items", [])),
        "shopping": shopping_restored,
        "restored_at": meta["last_restore_at"],
    }
