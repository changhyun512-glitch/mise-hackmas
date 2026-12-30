"""Local tests for Mise (stdlib unittest, no network, no API keys).

Run from the hackmas-2026-flyio directory:

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mise import agent, connectors, parser, recipes, store, web  # noqa: E402

TODAY = date(2026, 12, 29)


class BaseCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        env = {
            "MISE_DATA_DIR": self._tmp.name,
            "SPRITES_GATEWAY_LIST_URL": "http://127.0.0.1:9/never",
            "MISE_GITHUB_GATEWAY_URL": "",
            "MISE_GITHUB_REPO": "",
        }
        self._patch = mock.patch.dict(os.environ, env, clear=False)
        self._patch.start()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()


class ParserTests(BaseCase):
    def test_korean_item_with_relative_date(self):
        p = parser.parse_item_text("두부 1모 냉장 +1d", TODAY)
        self.assertEqual(p["name"], "두부")
        self.assertEqual(p["qty"], 1.0)
        self.assertEqual(p["unit"], "모")
        self.assertEqual(p["storage"], "fridge")
        self.assertEqual(p["expires"], "2026-12-30")

    def test_year_rollover_md_date(self):
        p = parser.parse_item_text("계란 6개 냉장 1/5", TODAY)
        self.assertEqual(p["name"], "계란")
        self.assertEqual(p["qty"], 6.0)
        self.assertEqual(p["unit"], "개")
        self.assertEqual(p["expires"], "2027-01-05")

    def test_iso_date_and_freezer(self):
        p = parser.parse_item_text("돼지고기 300g 냉동 2027-01-15", TODAY)
        self.assertEqual(p["name"], "돼지고기")
        self.assertEqual(p["qty"], 300.0)
        self.assertEqual(p["unit"], "g")
        self.assertEqual(p["storage"], "freezer")
        self.assertEqual(p["expires"], "2027-01-15")

    def test_english_and_korean_month_day(self):
        p = parser.parse_item_text("tofu 1 pack fridge 2026-12-31", TODAY)
        self.assertEqual(p["name"], "tofu")
        self.assertEqual(p["unit"], "pack")
        self.assertEqual(p["storage"], "fridge")
        self.assertEqual(p["expires"], "2026-12-31")

        p2 = parser.parse_item_text("김치 500g 냉장 1월 20일", TODAY)
        self.assertEqual(p2["name"], "김치")
        self.assertEqual(p2["unit"], "g")
        self.assertEqual(p2["expires"], "2027-01-20")

    def test_no_date_defaults(self):
        p = parser.parse_item_text("양파 3개 팬트리", TODAY)
        self.assertEqual(p["name"], "양파")
        self.assertEqual(p["storage"], "pantry")
        self.assertIsNone(p["expires"])

    def test_empty_name_raises(self):
        with self.assertRaises(ValueError):
            parser.parse_item_text("냉장 1/5", TODAY)

    def test_duration(self):
        sec, label = parser.parse_duration_seconds("타이머 9분 김치찌개")
        self.assertEqual(sec, 540)
        self.assertEqual(label, "김치찌개")
        sec2, _ = parser.parse_duration_seconds("timer 1시간 30분 스튜")
        self.assertEqual(sec2, 5400)
        sec3, _ = parser.parse_duration_seconds("90s")
        self.assertEqual(sec3, 90)
        none_sec, _ = parser.parse_duration_seconds("타이머")
        self.assertIsNone(none_sec)


class StoreAndRecipeTests(BaseCase):
    def test_seed_and_snapshot(self):
        res = store.seed_sample(TODAY)
        self.assertEqual(res["items"], 23)
        snap = store.snapshot(TODAY)
        names = [v["name"] for v in snap["eat_first"]]
        self.assertEqual(names[0], "두부")  # D-1 ties, sorted by name
        self.assertIn("밥", names)
        self.assertIn("대파", names)
        self.assertEqual(len(snap["stats"]["patches"]), 0)

    def test_expiry_statuses(self):
        store.add_item("두부", 1, "모", "fridge", (TODAY - timedelta(days=1)).isoformat(), today=TODAY)
        store.add_item("계란", 2, "개", "fridge", TODAY.isoformat(), today=TODAY)
        store.add_item("양파", 1, "개", "pantry", (TODAY + timedelta(days=4)).isoformat(), today=TODAY)
        store.add_item("소금", 1, "봉", "pantry", None, today=TODAY)
        views = {v["name"]: v for v in store.list_items(TODAY)}
        self.assertEqual(views["두부"]["status"], "expired")
        self.assertEqual(views["계란"]["status"], "today")
        self.assertEqual(views["양파"]["status"], "soon")
        self.assertEqual(views["소금"]["status"], "undated")

    def test_recommend_rescues_urgent_items(self):
        store.seed_sample(TODAY)
        recs = recipes.recommend(store.load_pantry()["items"], TODAY, limit=3)
        self.assertEqual(len(recs), 3)
        names = [r["recipe"]["name"] for r in recs]
        self.assertIn("김치두부찌개", names)
        for r in recs:
            self.assertGreaterEqual(r["coverage"], 50)
            self.assertNotIn("missing", r["recipe"])  # recipe payload only
        top = recs[0]
        self.assertTrue(any("두부" in u for u in top["urgent_used"]))

    def test_expired_item_not_matched(self):
        store.add_item("두부", 1, "모", "fridge", (TODAY - timedelta(days=2)).isoformat(), today=TODAY)
        store.add_item("김치", 200, "g", "fridge", (TODAY + timedelta(days=10)).isoformat(), today=TODAY)
        store.add_item("대파", 1, "단", "fridge", (TODAY + timedelta(days=1)).isoformat(), today=TODAY)
        store.add_item("양파", 1, "개", "pantry", (TODAY + timedelta(days=10)).isoformat(), today=TODAY)
        rec = recipes.get_recipe("kimchi-tofu-jjigae")
        m = recipes.match_recipe(rec, store.load_pantry()["items"], TODAY)
        self.assertIn("두부", m["missing_keys"])
        self.assertNotIn("두부", m["matched_keys"])

    def test_cook_consumes_and_knits_patch(self):
        store.seed_sample(TODAY)
        res = store.cook_recipe("kimchi-tofu-jjigae", leftover=True, today=TODAY)
        self.assertIn("두부", res["consumed"])
        self.assertIn("김치", res["consumed"])
        self.assertEqual(res["rescued"], 1)
        self.assertEqual(res["patch"], store.PATCHES[0])
        pantry = store.load_pantry()
        names = [it["name"] for it in pantry["items"]]
        self.assertNotIn("두부", names)
        self.assertIn("김치두부찌개 남은 것", names)
        leftover = [it for it in pantry["items"] if it["name"] == "김치두부찌개 남은 것"][0]
        self.assertEqual(leftover["expires"], (TODAY + timedelta(days=2)).isoformat())
        state = store.load_state()
        self.assertEqual(state["patches"], [store.PATCHES[0]])

    def test_toss_and_dropped_stitch(self):
        store.seed_sample(TODAY)
        tofu = [v for v in store.list_items(TODAY) if v["name"] == "두부"][0]
        removed = store.toss_item(tofu["id"])
        self.assertEqual(removed["name"], "두부")
        self.assertEqual(store.load_pantry()["wasted"], 1)
        self.assertEqual(store.load_state()["dropped"], 1)

    def test_timers_and_prep_and_shopping(self):
        t = store.add_timer("김치찌개", 9)
        view = store.timer_view(t)
        self.assertFalse(view["due"])
        self.assertTrue(500 <= view["remaining_sec"] <= 540)
        prep = store.set_prep("kimchi-tofu-jjigae")
        self.assertEqual(len(prep), 4)
        toggled = store.toggle_prep(prep[0]["id"])
        self.assertTrue(toggled["done"])
        s1 = store.add_shopping("고춧가루", "1봉")
        s2 = store.add_shopping("고춧가루", "1봉")
        self.assertEqual(s1["id"], s2["id"])  # no duplicate open item
        self.assertEqual(len(store.load_state()["shopping"]), 1)
        self.assertTrue(store.complete_timer(t["id"]) is not None)


class ConnectorMockTests(BaseCase):
    def test_discovery_falls_back_to_mock(self):
        cfg = connectors.discover_github()
        self.assertEqual(cfg["mode"], "mock")
        status = connectors.connector_status()
        self.assertEqual(status["mode"], "mock")
        self.assertEqual(status["repo"], connectors.MOCK_REPO)
        self.assertFalse(status["live_ready"])

    def test_sync_creates_files_and_issue_then_updates(self):
        store.seed_sample(TODAY)
        store.add_shopping("고춧가루", "1봉")
        res1 = connectors.sync_ledger(TODAY)
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["mode"], "mock")
        self.assertEqual({f["status"] for f in res1["files"]}, {"created"})
        self.assertEqual(res1["issue"]["action"], "created")
        self.assertEqual(res1["issue"]["number"], 1)

        repo_dir = Path(self._tmp.name) / "mock_github" / "demo-chef" / "mise-kitchen"
        pantry_file = repo_dir / "mise" / "pantry.json"
        digest_file = repo_dir / "mise" / "EAT_ME_FIRST.md"
        self.assertTrue(pantry_file.exists())
        self.assertTrue(digest_file.exists())
        digest = digest_file.read_text(encoding="utf-8")
        self.assertIn("Eat Me First", digest)
        self.assertIn("두부", digest)
        self.assertIn("고춧가루", digest)

        issues = json.loads((repo_dir / ".issues.json").read_text(encoding="utf-8"))
        self.assertEqual(len(issues["issues"]), 1)
        self.assertEqual(issues["issues"][0]["title"], "[Mise] Shopping list")
        self.assertIn("- [ ] 고춧가루 — 1봉", issues["issues"][0]["body"])

        res2 = connectors.sync_ledger(TODAY)
        self.assertEqual({f["status"] for f in res2["files"]}, {"updated"})
        self.assertEqual(res2["issue"]["action"], "updated")
        self.assertEqual(res2["issue"]["number"], 1)
        issues = json.loads((repo_dir / ".issues.json").read_text(encoding="utf-8"))
        self.assertEqual(len(issues["issues"]), 1)  # no duplicate issue

        meta = store.load_meta()
        self.assertIsNotNone(meta["last_sync_at"])
        self.assertEqual(meta["mode"], "mock")

    def test_restore_roundtrip(self):
        store.seed_sample(TODAY)
        store.add_shopping("계란", "10개")
        store.cook_recipe("kimchi-tofu-jjigae", today=TODAY)
        connectors.sync_ledger(TODAY)
        store.reset_all()
        self.assertEqual(len(store.load_pantry()["items"]), 0)

        res = connectors.restore_ledger()
        self.assertTrue(res["ok"])
        self.assertEqual(res["items"], 19)
        self.assertEqual(res["shopping"], 1)
        self.assertEqual(len(store.load_pantry()["items"]), 19)
        names = [it["name"] for it in store.load_pantry()["items"]]
        self.assertIn("된장", names)
        self.assertNotIn("두부", names)
        self.assertEqual(store.load_state()["patches"], [store.PATCHES[0]])


class AgentTests(BaseCase):
    def test_add_via_agent(self):
        res = agent.handle("두부 1모 냉장 +1d", TODAY)
        self.assertTrue(res["ok"])
        self.assertEqual(res["intent"], "add")
        self.assertEqual(res["data"]["item"]["expires"], "2026-12-30")
        self.assertIn("두부", res["reply"])

    def test_recommend_and_eat_first(self):
        store.seed_sample(TODAY)
        r1 = agent.handle("뭐 먹지", TODAY)
        self.assertEqual(r1["intent"], "recommend")
        self.assertEqual(len(r1["data"]["recipes"]), 3)
        r2 = agent.handle("먼저 먹어", TODAY)
        self.assertEqual(r2["intent"], "eat_first")
        self.assertIn("두부", r2["reply"])

    def test_timer_note_and_status(self):
        r = agent.handle("타이머 9분 김치찌개", TODAY)
        self.assertEqual(r["intent"], "timer")
        self.assertIn("김치찌개", r["reply"])
        r2 = agent.handle("타이머", TODAY)
        self.assertEqual(r2["intent"], "timers")
        self.assertIn("김치찌개", r2["reply"])
        r3 = agent.handle("메모 다음엔 소금 줄이기", TODAY)
        self.assertEqual(r3["intent"], "note")
        r4 = agent.handle("상태", TODAY)
        self.assertEqual(r4["intent"], "status")

    def test_sync_via_agent(self):
        store.seed_sample(TODAY)
        r = agent.handle("동기화", TODAY)
        self.assertTrue(r["ok"])
        self.assertEqual(r["intent"], "sync")
        self.assertIn("MOCK", r["reply"])

    def test_help_on_gibberish(self):
        r = agent.handle("냉장 1/5", TODAY)
        self.assertFalse(r["ok"])
        self.assertIn("이해하지 못했어요", r["reply"])


class WebTests(BaseCase):
    def test_http_roundtrip(self):
        server = web.MiseServer(("127.0.0.1", 0), web.MiseHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"

        def get(path):
            with urllib.request.urlopen(base + path, timeout=5) as r:
                return r.status, r.read().decode("utf-8")

        def post(path, payload):
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                base + path, data=data, method="POST", headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))

        try:
            status, body = get("/api/health")
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body)["ok"])

            status, html = get("/")
            self.assertEqual(status, 200)
            self.assertIn("Mise", html)
            self.assertIn("Eat-First Radar", html)

            status, res = post("/api/seed", {})
            self.assertEqual(status, 200)
            self.assertEqual(res["state"]["stats"]["items"], 23)
            self.assertEqual(res["state"]["connector"]["mode"], "mock")

            status, res = post("/api/ask", {"text": "뭐 먹지"})
            self.assertTrue(res["ok"])
            self.assertIn("recipes", res["result"])

            status, res = post("/api/cook", {"recipe_id": "kimchi-tofu-jjigae", "leftover": False})
            self.assertTrue(res["ok"])
            self.assertEqual(res["state"]["stats"]["rescued"], 1)
            self.assertEqual(len(res["state"]["stats"]["patches"]), 1)

            status, res = post("/api/sync", {})
            self.assertTrue(res["ok"])
            self.assertEqual(res["result"]["mode"], "mock")

            try:
                post("/api/ask", {"text": ""})
            except Exception:
                pass
            # unknown route -> 400
            req = urllib.request.Request(
                base + "/api/nope", data=b"{}", method="POST", headers={"Content-Type": "application/json"}
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 400)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
