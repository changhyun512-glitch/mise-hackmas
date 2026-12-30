"""Persistent state for Mise.

Everything lives in two JSON files on the Sprite's durable disk
(``data/pantry.json`` and ``data/state.json``) so the agent wakes up
remembering the kitchen after a Sprite sleep or restart.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

KST = timezone(timedelta(hours=9))

_LOCK = threading.RLock()

# Motifs Mise knits onto its Christmas sweater, one per rescued cook.
PATCHES = ["🍲", "🎄", "⛄", "🦌", "🧦", "🔔", "⭐", "🧶", "🍪", "❄️"]

DEFAULT_PANTRY: dict[str, Any] = {
    "version": 1,
    "updated_at": None,
    "items": [],
    "rescued": 0,
    "wasted": 0,
    "cooked": [],
}

DEFAULT_STATE: dict[str, Any] = {
    "timers": [],
    "prep": [],
    "notes": [],
    "shopping": [],
    "patches": [],
    "dropped": 0,
}

DEFAULT_META: dict[str, Any] = {
    "last_sync_at": None,
    "last_restore_at": None,
    "repo": None,
    "mode": None,
}


def now_kst() -> datetime:
    return datetime.now(KST)


def today_kst() -> date:
    return now_kst().date()


def iso_now() -> str:
    return now_kst().isoformat(timespec="seconds")


def data_dir() -> Path:
    """Directory for mutable data. Override with MISE_DATA_DIR."""
    default = Path(__file__).resolve().parent.parent / "data"
    p = Path(os.environ.get("MISE_DATA_DIR") or default)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _load(name: str, default: dict[str, Any]) -> dict[str, Any]:
    path = data_dir() / name
    if not path.exists():
        return copy.deepcopy(default)
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            return copy.deepcopy(default)
        merged = copy.deepcopy(default)
        merged.update(loaded)
        return merged
    except Exception:
        return copy.deepcopy(default)


def _save(name: str, obj: dict[str, Any]) -> None:
    path = data_dir() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_pantry() -> dict[str, Any]:
    with _LOCK:
        return _load("pantry.json", DEFAULT_PANTRY)


def save_pantry(pantry: dict[str, Any]) -> None:
    with _LOCK:
        pantry["updated_at"] = iso_now()
        _save("pantry.json", pantry)


def load_state() -> dict[str, Any]:
    with _LOCK:
        return _load("state.json", DEFAULT_STATE)


def save_state(state: dict[str, Any]) -> None:
    with _LOCK:
        _save("state.json", state)


def load_meta() -> dict[str, Any]:
    with _LOCK:
        return _load("meta.json", DEFAULT_META)


def save_meta(meta: dict[str, Any]) -> None:
    with _LOCK:
        _save("meta.json", meta)


# --------------------------------------------------------------------------
# Items & expiry
# --------------------------------------------------------------------------


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def days_left(item: dict[str, Any], today: date | None = None) -> int | None:
    exp = _parse_date(item.get("expires"))
    if exp is None:
        return None
    return (exp - (today or today_kst())).days


def item_view(item: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    """Return a copy of the item with computed status fields."""
    out = dict(item)
    d = days_left(item, today)
    out["days_left"] = d
    if d is None:
        out["status"] = "undated"
        out["badge"] = "📦 무기한"
        out["tone"] = "muted"
    elif d < 0:
        out["status"] = "expired"
        out["badge"] = f"🚫 {abs(d)}일 지남"
        out["tone"] = "bad"
    elif d == 0:
        out["status"] = "today"
        out["badge"] = "🔥 오늘까지"
        out["tone"] = "hot"
    elif d <= 2:
        out["status"] = "urgent"
        out["badge"] = f"⏰ D-{d}"
        out["tone"] = "hot"
    elif d <= 5:
        out["status"] = "soon"
        out["badge"] = f"⏳ D-{d}"
        out["tone"] = "warn"
    else:
        out["status"] = "fresh"
        out["badge"] = f"✅ D-{d}"
        out["tone"] = "ok"
    return out


def _sort_key(view: dict[str, Any]) -> tuple[int, int, str]:
    d = view.get("days_left")
    # expired first, then today/urgent, then soon/fresh, then undated
    return (0 if d is not None else 1, d if d is not None else 0, view.get("name", ""))


def list_items(today: date | None = None) -> list[dict[str, Any]]:
    pantry = load_pantry()
    views = [item_view(it, today) for it in pantry.get("items", [])]
    views.sort(key=_sort_key)
    return views


def _new_id(prefix: str = "itm") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _make_item(
    name: str,
    qty: float = 1.0,
    unit: str = "개",
    storage: str = "fridge",
    expires: str | None = None,
    note: str = "",
    today: date | None = None,
) -> dict[str, Any]:
    name = (name or "").strip()
    if not name:
        raise ValueError("재료 이름이 비어 있어요.")
    try:
        qty_num = float(qty)
    except (TypeError, ValueError):
        qty_num = 1.0
    exp_str = None
    if expires:
        parsed = _parse_date(expires)
        if parsed is None:
            raise ValueError(f"유통기한 형식이 올바르지 않아요: {expires}")
        exp_str = parsed.isoformat()
    return {
        "id": _new_id(),
        "name": name,
        "qty": qty_num,
        "unit": unit or "개",
        "storage": storage if storage in ("fridge", "freezer", "pantry") else "fridge",
        "added": (today or today_kst()).isoformat(),
        "expires": exp_str,
        "note": note or "",
    }


def add_item(
    name: str,
    qty: float = 1.0,
    unit: str = "개",
    storage: str = "fridge",
    expires: str | None = None,
    note: str = "",
    today: date | None = None,
) -> dict[str, Any]:
    item = _make_item(name, qty, unit, storage, expires, note, today)
    with _LOCK:
        pantry = load_pantry()
        pantry["items"].append(item)
        save_pantry(pantry)
    return item


def find_items(query: str, today: date | None = None) -> list[dict[str, Any]]:
    """Find pantry items by name substring (case-insensitive)."""
    from .recipes import normalize_key  # local import to avoid a cycle

    q = (query or "").strip().lower()
    if not q:
        return []
    qkey = normalize_key(q)
    hits = []
    for view in list_items(today):
        name = str(view.get("name", ""))
        if q in name.lower() or normalize_key(name) == qkey:
            hits.append(view)
    return hits


def consume_item(item_id: str) -> dict[str, Any] | None:
    """Remove an item that was eaten/used. Returns the removed item."""
    with _LOCK:
        pantry = load_pantry()
        removed = None
        kept = []
        for it in pantry["items"]:
            if it.get("id") == item_id and removed is None:
                removed = it
            else:
                kept.append(it)
        if removed is None:
            return None
        pantry["items"] = kept
        save_pantry(pantry)
        return removed


def toss_item(item_id: str) -> dict[str, Any] | None:
    """Toss an item (wasted). Adds a dropped stitch to the sweater."""
    with _LOCK:
        pantry = load_pantry()
        removed = None
        kept = []
        for it in pantry["items"]:
            if it.get("id") == item_id and removed is None:
                removed = it
            else:
                kept.append(it)
        if removed is None:
            return None
        pantry["items"] = kept
        pantry["wasted"] = int(pantry.get("wasted", 0)) + 1
        save_pantry(pantry)
        state = load_state()
        state["dropped"] = int(state.get("dropped", 0)) + 1
        save_state(state)
        return removed


def cook_recipe(recipe_id: str, leftover: bool = False, today: date | None = None) -> dict[str, Any]:
    """Cook a recipe: consume matched non-expired ingredients, knit a patch."""
    from . import recipes as recipes_mod

    today = today or today_kst()
    recipe = recipes_mod.get_recipe(recipe_id)
    if recipe is None:
        raise ValueError(f"그런 레시피가 없어요: {recipe_id}")

    with _LOCK:
        pantry = load_pantry()
        match = recipes_mod.match_recipe(recipe, pantry.get("items", []), today)
        consumed_ids = [it["id"] for it in match["matched_items"]]
        consumed_names = [it["name"] for it in match["matched_items"]]
        pantry["items"] = [it for it in pantry["items"] if it.get("id") not in consumed_ids]
        pantry["rescued"] = int(pantry.get("rescued", 0)) + 1
        entry = {
            "recipe_id": recipe["id"],
            "name": recipe["name"],
            "at": iso_now(),
            "consumed": consumed_names,
        }
        pantry.setdefault("cooked", []).append(entry)

        state = load_state()
        patches = state.setdefault("patches", [])
        patch = PATCHES[len(patches) % len(PATCHES)]
        patches.append(patch)
        save_state(state)

        leftover_item = None
        if leftover:
            leftover_item = _make_item(
                name=f"{recipe['name']} 남은 것",
                qty=1,
                unit="인분",
                storage="fridge",
                expires=(today + timedelta(days=2)).isoformat(),
                note="조리 후 남은 음식 — 2일 안에 먹기",
                today=today,
            )
            pantry["items"].append(leftover_item)

        save_pantry(pantry)

    return {
        "recipe": {"id": recipe["id"], "name": recipe["name"], "name_en": recipe.get("name_en", "")},
        "consumed": consumed_names,
        "patch": patch,
        "leftover": leftover_item,
        "rescued": pantry["rescued"],
    }


# --------------------------------------------------------------------------
# Service memory: timers, prep checklist, notes, shopping list
# --------------------------------------------------------------------------


def add_timer(label: str, minutes: float) -> dict[str, Any]:
    if minutes <= 0:
        raise ValueError("타이머 시간은 0보다 커야 해요.")
    start = now_kst()
    end = start + timedelta(minutes=float(minutes))
    timer = {
        "id": _new_id("tmr"),
        "label": (label or "타이머").strip() or "타이머",
        "started_at": start.isoformat(timespec="seconds"),
        "ends_at": end.isoformat(timespec="seconds"),
        "minutes": float(minutes),
    }
    with _LOCK:
        state = load_state()
        state.setdefault("timers", []).append(timer)
        save_state(state)
    return timer


def timer_view(timer: dict[str, Any]) -> dict[str, Any]:
    out = dict(timer)
    try:
        end = datetime.fromisoformat(timer["ends_at"])
    except Exception:
        out.update({"remaining_sec": 0, "due": True, "remaining_label": "시간 오류"})
        return out
    remaining = int((end - now_kst()).total_seconds())
    out["remaining_sec"] = remaining
    out["due"] = remaining <= 0
    if remaining <= 0:
        out["remaining_label"] = f"⏰ {abs(remaining) // 60}분 지남"
    else:
        m, s = divmod(remaining, 60)
        out["remaining_label"] = f"{m}분 {s:02d}초 남음" if m < 60 else f"{m // 60}시간 {m % 60}분 남음"
    return out


def complete_timer(timer_id: str) -> dict[str, Any] | None:
    with _LOCK:
        state = load_state()
        removed = None
        kept = []
        for t in state.get("timers", []):
            if t.get("id") == timer_id and removed is None:
                removed = t
            else:
                kept.append(t)
        if removed is None:
            return None
        state["timers"] = kept
        save_state(state)
        return removed


def set_prep(recipe_id: str) -> list[dict[str, Any]]:
    from . import recipes as recipes_mod

    recipe = recipes_mod.get_recipe(recipe_id)
    if recipe is None:
        raise ValueError(f"그런 레시피가 없어요: {recipe_id}")
    items = []
    for idx, step in enumerate(recipe.get("steps", []), start=1):
        items.append(
            {
                "id": _new_id("prp"),
                "label": step,
                "step": idx,
                "recipe": recipe["name"],
                "done": False,
            }
        )
    with _LOCK:
        state = load_state()
        state["prep"] = items
        save_state(state)
    return items


def toggle_prep(prep_id: str) -> dict[str, Any] | None:
    with _LOCK:
        state = load_state()
        found = None
        for p in state.get("prep", []):
            if p.get("id") == prep_id:
                p["done"] = not bool(p.get("done"))
                found = p
                break
        if found is not None:
            save_state(state)
        return found


def add_note(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        raise ValueError("메모 내용이 비어 있어요.")
    note = {"id": _new_id("not"), "at": iso_now(), "text": text}
    with _LOCK:
        state = load_state()
        state.setdefault("notes", []).append(note)
        save_state(state)
    return note


def add_shopping(name: str, qty: str = "", note: str = "") -> dict[str, Any]:
    name = (name or "").strip()
    if not name:
        raise ValueError("장볼 품목 이름이 비어 있어요.")
    entry = {"id": _new_id("shp"), "name": name, "qty": (qty or "").strip(), "done": False, "note": note or ""}
    with _LOCK:
        state = load_state()
        # avoid exact duplicates of an open item
        for existing in state.get("shopping", []):
            if existing.get("name") == name and not existing.get("done"):
                return existing
        state.setdefault("shopping", []).append(entry)
        save_state(state)
    return entry


def toggle_shopping(entry_id: str) -> dict[str, Any] | None:
    with _LOCK:
        state = load_state()
        found = None
        for s in state.get("shopping", []):
            if s.get("id") == entry_id:
                s["done"] = not bool(s.get("done"))
                found = s
                break
        if found is not None:
            save_state(state)
        return found


def remove_shopping(entry_id: str) -> bool:
    with _LOCK:
        state = load_state()
        before = len(state.get("shopping", []))
        state["shopping"] = [s for s in state.get("shopping", []) if s.get("id") != entry_id]
        if len(state["shopping"]) != before:
            save_state(state)
            return True
        return False


# --------------------------------------------------------------------------
# Demo seed & reset
# --------------------------------------------------------------------------


def _sample_rows() -> list[tuple[str, float, str, str, int | None, str]]:
    """(name, qty, unit, storage, days_from_today, note)"""
    return [
        ("두부", 1, "모", "fridge", 1, "찬두부"),
        ("밥", 2, "공기", "fridge", 1, "어제 지은 밥"),
        ("대파", 1, "단", "fridge", 2, ""),
        ("애호박", 1, "개", "fridge", 3, ""),
        ("당근", 2, "개", "fridge", 8, ""),
        ("계란", 10, "개", "fridge", 9, ""),
        ("감자", 4, "개", "pantry", 12, ""),
        ("돼지고기", 300, "g", "freezer", 14, "제육용"),
        ("양파", 3, "개", "pantry", 20, ""),
        ("김치", 500, "g", "fridge", 21, "배추김치"),
        ("소시지", 4, "개", "freezer", 30, ""),
        ("마요네즈", 1, "병", "fridge", 40, ""),
        ("밀가루", 500, "g", "pantry", 60, ""),
        ("된장", 1, "통", "fridge", 90, ""),
        ("라면사리", 2, "개", "pantry", 100, ""),
        ("고추장", 1, "통", "fridge", 120, ""),
        ("간장", 1, "병", "pantry", 180, ""),
        ("참기름", 1, "병", "pantry", 180, ""),
        ("소금", 1, "봉", "pantry", 300, ""),
        ("마늘", 1, "통", "fridge", 150, ""),
        ("카레", 1, "상자", "pantry", 200, ""),
        ("참치", 2, "캔", "pantry", 300, ""),
        ("콩나물", 1, "봉", "fridge", 4, ""),
    ]


def seed_sample(today: date | None = None) -> dict[str, Any]:
    """Load a realistic Seoul-solo-chef December fridge (relative to today)."""
    today = today or today_kst()
    pantry = copy.deepcopy(DEFAULT_PANTRY)
    for name, qty, unit, storage, offset, note in _sample_rows():
        exp = (today + timedelta(days=offset)).isoformat() if offset is not None else None
        pantry["items"].append(_make_item(name, qty, unit, storage, exp, note, today))
    pantry["rescued"] = 0
    pantry["wasted"] = 0
    pantry["cooked"] = []
    with _LOCK:
        save_pantry(pantry)
        state = copy.deepcopy(DEFAULT_STATE)
        save_state(state)
        meta = load_meta()
        meta["demo_seeded_at"] = iso_now()
        save_meta(meta)
    return {"items": len(pantry["items"]), "today": today.isoformat()}


def reset_all() -> None:
    with _LOCK:
        save_pantry(copy.deepcopy(DEFAULT_PANTRY))
        save_state(copy.deepcopy(DEFAULT_STATE))
        meta = copy.deepcopy(DEFAULT_META)
        save_meta(meta)


# --------------------------------------------------------------------------
# Summary snapshot used by the web UI and CLI
# --------------------------------------------------------------------------


def snapshot(today: date | None = None) -> dict[str, Any]:
    from . import recipes as recipes_mod

    today = today or today_kst()
    pantry = load_pantry()
    state = load_state()
    views = [item_view(it, today) for it in pantry.get("items", [])]
    views.sort(key=_sort_key)

    urgent = [v for v in views if v["status"] in ("expired", "today", "urgent")]
    soon = [v for v in views if v["status"] == "soon"]
    recs = recipes_mod.recommend(pantry.get("items", []), today, limit=3)

    timers = sorted((timer_view(t) for t in state.get("timers", [])), key=lambda t: t.get("remaining_sec", 0))

    return {
        "today": today.isoformat(),
        "now_kst": iso_now(),
        "items": views,
        "eat_first": urgent,
        "soon": soon,
        "recipes": recs,
        "timers": timers,
        "prep": state.get("prep", []),
        "notes": list(reversed(state.get("notes", [])))[:10],
        "shopping": state.get("shopping", []),
        "stats": {
            "items": len(views),
            "urgent": len(urgent),
            "soon": len(soon),
            "rescued": int(pantry.get("rescued", 0)),
            "wasted": int(pantry.get("wasted", 0)),
            "patches": state.get("patches", []),
            "dropped": int(state.get("dropped", 0)),
        },
        "cooked": pantry.get("cooked", [])[-5:],
    }
