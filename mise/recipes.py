"""Recipe library and the deterministic 'what should I eat tonight' planner."""

from __future__ import annotations

import json
import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from .store import days_left, today_kst

ALIASES: dict[str, str] = {
    "달걀": "계란", "계란": "계란", "egg": "계란", "eggs": "계란",
    "찬두부": "두부", "두부": "두부", "tofu": "두부", "순두부": "두부", "연두부": "두부",
    "김치": "김치", "배추김치": "김치", "kimchi": "김치", "묵은지": "김치",
    "대파": "대파", "파": "대파", "쪽파": "대파", "실파": "대파", "green onion": "대파", "scallion": "대파",
    "양파": "양파", "onion": "양파", "onions": "양파",
    "애호박": "애호박", "호박": "애호박", "zucchini": "애호박",
    "감자": "감자", "potato": "감자", "potatoes": "감자",
    "당근": "당근", "carrot": "당근", "carrots": "당근",
    "밥": "밥", "공기밥": "밥", "쌀밥": "밥", "rice": "밥", "leftover rice": "밥",
    "된장": "된장", "doenjang": "된장",
    "고추장": "고추장", "gochujang": "고추장",
    "카레": "카레", "카레가루": "카레", "curry": "카레",
    "밀가루": "밀가루", "부침가루": "밀가루", "flour": "밀가루",
    "참치": "참치", "참치캔": "참치", "tuna": "참치",
    "마요네즈": "마요네즈", "마요": "마요네즈", "mayo": "마요네즈", "mayonnaise": "마요네즈",
    "소시지": "소시지", "비엔나": "소시지", "sausage": "소시지", "sausages": "소시지",
    "돼지고기": "돼지고기", "제육": "돼지고기", "pork": "돼지고기",
    "라면사리": "라면사리", "라면": "라면사리", "ramen": "라면사리",
    "소금": "소금", "salt": "소금",
    "간장": "간장", "soy sauce": "간장", "soysauce": "간장",
    "참기름": "참기름", "sesame oil": "참기름",
    "마늘": "마늘", "garlic": "마늘",
    "콩나물": "콩나물", "beansprout": "콩나물", "beansprouts": "콩나물",
    "토마토": "토마토", "tomato": "토마토", "tomatoes": "토마토",
    "치즈": "치즈", "cheese": "치즈",
    "버터": "버터", "butter": "버터",
    "김가루": "김가루", "김": "김가루", "seaweed": "김가루",
    "멸치육수": "멸치육수", "멸치": "멸치육수", "anchovy": "멸치육수",
    "고춧가루": "고춧가루", "chili powder": "고춧가루",
}


def normalize_key(name: str) -> str:
    """Map a typed ingredient name to a canonical recipe key."""
    if not name:
        return ""
    cleaned = re.sub(r"\s+", " ", str(name).strip().lower())
    # strip bracketed notes like "두부(찬)" or "계란 10개"
    cleaned = re.sub(r"\(.*?\)|\[.*?\]", "", cleaned).strip()
    if cleaned in ALIASES:
        return ALIASES[cleaned]
    # "찬두부 1모" → first word lookup
    first = cleaned.split(" ")[0]
    if first in ALIASES:
        return ALIASES[first]
    return cleaned


@lru_cache(maxsize=1)
def _load_library() -> dict[str, Any]:
    path = Path(__file__).with_name("recipes.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    return data


def all_recipes() -> list[dict[str, Any]]:
    return list(_load_library().get("recipes", []))


def get_recipe(recipe_id: str) -> dict[str, Any] | None:
    for r in all_recipes():
        if r.get("id") == recipe_id:
            return r
    return None


def available_items(items: list[dict[str, Any]], today: date) -> dict[str, list[dict[str, Any]]]:
    """Group non-expired pantry items by canonical key."""
    pool: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        d = days_left(it, today)
        if d is not None and d < 0:
            continue  # expired items are never suggested for cooking
        key = normalize_key(it.get("name", ""))
        pool.setdefault(key, []).append(it)
    return pool


def match_recipe(recipe: dict[str, Any], items: list[dict[str, Any]], today: date) -> dict[str, Any]:
    """Match one recipe against the pantry.

    Returns matched core keys with the pantry items that would be consumed,
    the missing core keys, and coverage.
    """
    pool = available_items(items, today)
    matched_keys: list[str] = []
    missing_keys: list[str] = []
    matched_items: list[dict[str, Any]] = []

    for core in recipe.get("core", []):
        key = core["key"]
        if key in pool and pool[key]:
            matched_keys.append(key)
            # take one pantry item per core ingredient (the one expiring first)
            candidates = sorted(
                pool[key], key=lambda it: (days_left(it, today) is None, days_left(it, today) or 0)
            )
            chosen = candidates[0]
            pool[key] = [c for c in pool[key] if c.get("id") != chosen.get("id")]
            matched_items.append(
                {
                    "id": chosen.get("id"),
                    "name": chosen.get("name"),
                    "key": key,
                    "qty": chosen.get("qty"),
                    "unit": chosen.get("unit"),
                    "days_left": days_left(chosen, today),
                }
            )
        else:
            missing_keys.append(key)

    core_total = len(recipe.get("core", []))
    coverage = (len(matched_keys) / core_total) if core_total else 0.0
    optional_hits = [k for k in recipe.get("optional", []) if k in pool]

    urgent_hits = [m for m in matched_items if m["days_left"] is not None and m["days_left"] <= 2]
    soon_hits = [m for m in matched_items if m["days_left"] is not None and 2 < m["days_left"] <= 5]

    return {
        "matched_keys": matched_keys,
        "missing_keys": missing_keys,
        "matched_items": matched_items,
        "optional_hits": optional_hits,
        "coverage": coverage,
        "urgent_hits": urgent_hits,
        "soon_hits": soon_hits,
    }


def recommend(items: list[dict[str, Any]], today: date | None = None, limit: int = 3) -> list[dict[str, Any]]:
    """Rank rescue recipes: coverage, urgent ingredients saved, few missing."""
    today = today or today_kst()
    suggestions: list[dict[str, Any]] = []
    for idx, recipe in enumerate(all_recipes()):
        m = match_recipe(recipe, items, today)
        if m["coverage"] < 0.5 or len(m["matched_keys"]) < 2:
            continue
        score = (
            m["coverage"] * 100
            + len(m["matched_keys"]) * 2
            + len(m["urgent_hits"]) * 15
            + len(m["soon_hits"]) * 4
            - len(m["missing_keys"]) * 6
        )
        suggestions.append(
            {
                "recipe": {
                    "id": recipe["id"],
                    "name": recipe["name"],
                    "name_en": recipe.get("name_en", ""),
                    "time_min": recipe.get("time_min"),
                    "tags": recipe.get("tags", []),
                    "steps": recipe.get("steps", []),
                    "tip": recipe.get("tip", ""),
                    "core": recipe.get("core", []),
                },
                "score": round(score, 1),
                "coverage": round(m["coverage"] * 100),
                "matched": m["matched_keys"],
                "urgent_used": [f"{it['name']} (D-{it['days_left']})" for it in m["urgent_hits"]],
                "soon_used": [f"{it['name']} (D-{it['days_left']})" for it in m["soon_hits"]],
                "missing": m["missing_keys"],
                "matched_items": m["matched_items"],
                "optional_hits": m["optional_hits"],
                "_order": idx,
            }
        )
    suggestions.sort(key=lambda s: (-s["score"], s["recipe"].get("time_min", 99), s["_order"]))
    out = suggestions[:limit]
    for s in out:
        s.pop("_order", None)
    return out
