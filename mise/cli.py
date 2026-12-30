"""Command line interface: ``python3 -m mise <command>``."""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__, agent, connectors, store
from . import recipes as recipes_mod


def _print_snapshot(today=None) -> None:
    snap = store.snapshot(today)
    print(f"오늘 {snap['today']} (KST) · 재고 {snap['stats']['items']}개 · 임박 {snap['stats']['urgent']}개")
    print("-" * 56)
    for v in snap["items"]:
        print(f"  {v['badge']:<12} {v['name']:<8} {v['qty']:g}{v['unit']:<3} [{v['storage']}] {v.get('expires') or '-'}")
    print("-" * 56)
    stats = snap["stats"]
    print(f"🧶 구조 {stats['rescued']} · 버림 {stats['wasted']} · 패치 {''.join(stats['patches']) or '—'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mise", description="Mise — a personal kitchen-memory agent for Fly.io Sprites")
    parser.add_argument("--version", action="version", version=f"Mise {__version__}")
    sub = parser.add_subparsers(dest="cmd")

    p_web = sub.add_parser("web", help="start the web UI (default 0.0.0.0:8080)")
    p_web.add_argument("--host", default="0.0.0.0")
    p_web.add_argument("--port", type=int, default=8080)

    sub.add_parser("seed", help="load the Seoul solo-chef sample fridge (relative to today)")
    sub.add_parser("reset", help="clear all pantry and state data")
    sub.add_parser("list", help="show the fridge ledger")
    sub.add_parser("status", help="one-line state summary")

    p_add = sub.add_parser("add", help="add an item from free text: 두부 1모 냉장 +1d")
    p_add.add_argument("text", nargs="+")

    p_ask = sub.add_parser("ask", help="talk to Mise: 뭐 먹지 / 먼저 먹어 / 타이머 9분 김치찌개")
    p_ask.add_argument("text", nargs="+")

    p_cook = sub.add_parser("cook", help="cook a recipe: consume matched items, knit a sweater patch")
    p_cook.add_argument("recipe_id")
    p_cook.add_argument("--leftover", action="store_true", help="log the leftovers to the fridge (+2 days)")

    p_sync = sub.add_parser("sync", help="sync the ledger to GitHub via the Sprites connector")
    p_sync.add_argument("--json", action="store_true")
    sub.add_parser("restore", help="restore the ledger from GitHub")
    sub.add_parser("connector", help="show which GitHub connector mode is active")

    args = parser.parse_args(argv)

    if args.cmd in (None, "help"):
        parser.print_help()
        return 0

    try:
        if args.cmd == "web":
            from .web import serve

            serve(args.host, args.port)
            return 0
        if args.cmd == "seed":
            res = store.seed_sample()
            print(f"🌱 샘플 냉장고 {res['items']}개 로드 ({res['today']} 기준)")
            return 0
        if args.cmd == "reset":
            store.reset_all()
            print("🧹 초기화 완료")
            return 0
        if args.cmd == "list":
            _print_snapshot()
            return 0
        if args.cmd == "status":
            res = agent.handle("상태")
            print(res["reply"])
            return 0
        if args.cmd == "add":
            res = agent.handle("추가 " + " ".join(args.text))
            print(res["reply"])
            return 0 if res["ok"] else 1
        if args.cmd == "ask":
            res = agent.handle(" ".join(args.text))
            print(res["reply"])
            return 0 if res["ok"] else 1
        if args.cmd == "cook":
            res = store.cook_recipe(args.recipe_id, leftover=args.leftover)
            print(f"🍲 {res['recipe']['name']} 완성! 차감: {', '.join(res['consumed']) or '—'} · 패치 {res['patch']}")
            if res.get("leftover"):
                print(f"   🥡 남은 음식 추가: {res['leftover']['name']} ({res['leftover']['expires']}까지)")
            return 0
        if args.cmd == "sync":
            res = connectors.sync_ledger()
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(f"☁️  sync OK · mode={res['mode']} ({res['how']}) · repo={res['repo']}")
                for f in res["files"]:
                    print(f"   {f['status']:<7} {f['path']}")
                issue = res["issue"]
                print(f"   issue #{issue['number']} ({issue['action']}) {issue.get('html_url')}")
            return 0
        if args.cmd == "restore":
            res = connectors.restore_ledger()
            print(f"⬇️  restore OK · mode={res['mode']} · repo={res['repo']} · 재고 {res['items']}개 · 장보기 {res['shopping']}개")
            return 0
        if args.cmd == "connector":
            print(json.dumps(connectors.connector_status(), ensure_ascii=False, indent=2))
            return 0
    except connectors.ConnectorError as exc:
        print(f"커넥터 오류: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1

    parser.print_help()
    return 0
