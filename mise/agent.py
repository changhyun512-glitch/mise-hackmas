"""Mise's deterministic agent loop.

Mise reads a line of text, picks an intent, calls kitchen tools
(pantry, recipes, timers, notes, GitHub connector) and answers.
No LLM key is required, which is why the demo is free and reproducible.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from . import connectors
from . import recipes as recipes_mod
from . import store
from .parser import parse_duration_seconds, parse_item_text

HELP = (
    "냉장고에 이렇게 말 걸어봐요:\n"
    "• 두부 1모 냉장 +1d — 재고 추가 (예: 계란 6개 냉장 1/5)\n"
    "• 뭐 먹지 — 임박 재료로 '오늘의 구조 레시피' 추천\n"
    "• 먼저 먹어 — Eat-First 순위\n"
    "• 먹었어 두부 / 버려 두부 — 재고 정리\n"
    "• 타이머 9분 김치찌개 — 주방 타이머\n"
    "• 메모 다음엔 소금 줄이기 — 인수인계 메모\n"
    "• 동기화 / 복원 — GitHub(Sprites 커넥터)로 원장 동기화\n"
    "• 상태 — 한눈에 요약"
)


def _eat_first_text(items: list[dict[str, Any]], limit: int = 6) -> str:
    if not items:
        return "지금 임박한 재료가 없어요. 냉장고가 평화롭네요 🌿"
    lines = ["먼저 먹어야 할 순서예요:"]
    for v in items[:limit]:
        lines.append(f"  {v['badge']} {v['name']} {v['qty']:g}{v['unit']} ({v.get('expires') or '기한 없음'})")
    if len(items) > limit:
        lines.append(f"  … 외 {len(items) - limit}개")
    return "\n".join(lines)


def _recipe_block(s: dict[str, Any], idx: int) -> str:
    r = s["recipe"]
    parts = [f"{idx}. {r['name']} ({r['name_en']}, {r['time_min']}분) · 매칭 {s['coverage']}%"]
    if s["urgent_used"]:
        parts.append(f"   ⏰ 구조: {', '.join(s['urgent_used'])}")
    if s["missing"]:
        parts.append(f"   🛒 부족: {', '.join(s['missing'])}")
    return "\n".join(parts)


def handle(text: str, today: date | None = None) -> dict[str, Any]:
    today = today or store.today_kst()
    raw = (text or "").strip()
    if not raw:
        return {"ok": True, "intent": "help", "reply": HELP, "data": {}}
    low = raw.lower()

    # --- connector ---
    if low in ("sync", "동기화", "깃헙 동기화", "깃허브 동기화") or low.startswith("sync ") or "동기화" in low:
        try:
            res = connectors.sync_ledger(today)
            issue = res.get("issue") or {}
            reply = (
                f"GitHub에 동기화했어요 ({'LIVE 커넥터' if res['mode'] == 'live' else 'MOCK 로컬'}).\n"
                f"  repo: {res['repo']}\n"
                f"  files: {', '.join(f['path'] for f in res['files'])}\n"
                f"  shopping issue #{issue.get('number')} ({issue.get('action')})"
            )
            return {"ok": True, "intent": "sync", "reply": reply, "data": res}
        except connectors.ConnectorError as exc:
            return {"ok": False, "intent": "sync", "reply": f"동기화 실패: {exc}", "data": {}}

    if low in ("복원", "restore", "깃헙 복원") or low.startswith("restore ") or "복원" in low:
        try:
            res = connectors.restore_ledger()
            reply = f"GitHub에서 원장을 복원했어요 ({'LIVE' if res['mode'] == 'live' else 'MOCK'}). 재고 {res['items']}개, 장보기 {res['shopping']}개."
            return {"ok": True, "intent": "restore", "reply": reply, "data": res}
        except connectors.ConnectorError as exc:
            return {"ok": False, "intent": "restore", "reply": f"복원 실패: {exc}", "data": {}}

    # --- status ---
    if low in ("상태", "status", "현황", "요약", "summary"):
        snap = store.snapshot(today)
        stats = snap["stats"]
        conn = connectors.connector_status()
        reply = (
            f"오늘은 {snap['today']} (KST) · 재고 {stats['items']}개 · 임박 {stats['urgent']}개\n"
            f"🧶 구조한 요리 {stats['rescued']}번 · 버린 재료 {stats['wasted']}개 · 패치 {len(stats['patches'])}개\n"
            f"커넥터: GitHub {conn['mode'].upper()} ({conn['how']}) · repo {conn['repo'] or '미설정'}\n"
            f"마지막 동기화: {conn['last_sync_at'] or '아직 없음'}"
        )
        return {"ok": True, "intent": "status", "reply": reply, "data": snap["stats"]}

    # --- eat first ---
    if any(k in low for k in ("먼저 먹", "먼저먹", "임박", "유통기한", "eat first", "urgent", "expiring", "뭐부터")):
        views = store.list_items(today)
        urgent = [v for v in views if v["status"] in ("expired", "today", "urgent")]
        return {"ok": True, "intent": "eat_first", "reply": _eat_first_text(urgent), "data": {"count": len(urgent)}}

    # --- recipe recommendation ---
    if any(k in low for k in ("뭐 먹", "뭐먹", "추천", "레시피", "rescue", "what should", "저녁 뭐", "dinner", "한끼", "구조")):
        pantry = store.load_pantry()
        recs = recipes_mod.recommend(pantry.get("items", []), today, limit=3)
        if not recs:
            reply = "재료가 부족해 추천할 레시피가 없어요. 재료를 몇 개 더 넣어 보세요."
        else:
            lines = ["오늘의 구조 레시피예요:"]
            for i, s in enumerate(recs, start=1):
                lines.append(_recipe_block(s, i))
            reply = "\n".join(lines)
        return {"ok": True, "intent": "recommend", "reply": reply, "data": {"recipes": recs}}

    # --- toss ---
    for kw in ("버려 ", "버리기 ", "toss "):
        if low.startswith(kw):
            target = raw[len(kw):].strip()
            hits = store.find_items(target, today)
            if not hits:
                return {"ok": False, "intent": "toss", "reply": f"'{target}'에 해당하는 재고가 없어요.", "data": {}}
            removed = store.toss_item(hits[0]["id"])
            return {
                "ok": True,
                "intent": "toss",
                "reply": f"🗑️ {removed['name']} 버렸어요. 스웨터에 한 코 풀렸어요… ({store.load_pantry()['wasted']}개 버림)",
                "data": {"item": removed},
            }

    # --- used / eaten ---
    for kw in ("먹었어 ", "다 먹었어 ", "used ", "use ", "했어 "):
        if low.startswith(kw):
            target = raw[len(kw):].strip()
            hits = store.find_items(target, today)
            if not hits:
                return {"ok": False, "intent": "use", "reply": f"'{target}'에 해당하는 재고가 없어요.", "data": {}}
            removed = store.consume_item(hits[0]["id"])
            return {
                "ok": True,
                "intent": "use",
                "reply": f"✅ {removed['name']} 사용 완료로 정리했어요.",
                "data": {"item": removed},
            }

    # --- timer ---
    if "타이머" in raw or low.startswith("timer"):
        seconds, label = parse_duration_seconds(raw)
        if seconds is None or seconds <= 0:
            timers = [store.timer_view(t) for t in store.load_state().get("timers", [])]
            if not timers:
                return {"ok": True, "intent": "timers", "reply": "걸린 타이머가 없어요. 예: '타이머 9분 김치찌개'", "data": {}}
            lines = ["⏱️ 걸린 타이머:"]
            for t in timers:
                lines.append(f"  {t['label']} — {t['remaining_label']}")
            return {"ok": True, "intent": "timers", "reply": "\n".join(lines), "data": {"timers": timers}}
        label = label.strip(" ,.-") or "타이머"
        timer = store.add_timer(label, seconds / 60.0)
        view = store.timer_view(timer)
        end_hm = timer["ends_at"][11:16]
        reply = f"⏱️ 타이머 시작: {timer['label']} · {view['remaining_label']} (끝나는 시각 {end_hm} KST)"
        return {"ok": True, "intent": "timer", "reply": reply, "data": {"timer": view}}

    # --- note ---
    for kw in ("메모 ", "note "):
        if low.startswith(kw):
            body = raw[len(kw):].strip()
            if not body:
                return {"ok": False, "intent": "note", "reply": "메모 내용을 적어 주세요. 예: '메모 다음엔 소금 줄이기'", "data": {}}
            note = store.add_note(body)
            return {"ok": True, "intent": "note", "reply": f"📝 메모 저장: {note['text']}", "data": {"note": note}}

    # --- add item (explicit prefix or free-form) ---
    add_text = raw
    for prefix in ("추가 ", "add ", "넣어 ", "샀어 "):
        if low.startswith(prefix):
            add_text = raw[len(prefix):].strip()
            break
    try:
        parsed = parse_item_text(add_text, today)
        item = store.add_item(
            name=parsed["name"],
            qty=parsed["qty"],
            unit=parsed["unit"],
            storage=parsed["storage"],
            expires=parsed["expires"],
            today=today,
        )
        view = store.item_view(item, today)
        return {
            "ok": True,
            "intent": "add",
            "reply": f"🧊 {view['name']} {view['qty']:g}{view['unit']} 추가 · {view['badge']} ({view.get('expires') or '기한 없음'})",
            "data": {"item": view},
        }
    except ValueError as exc:
        return {
            "ok": False,
            "intent": "unknown",
            "reply": f"이해하지 못했어요 ({exc}).\n\n{HELP}",
            "data": {},
        }
