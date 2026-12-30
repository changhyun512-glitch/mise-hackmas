# Mise — a kitchen-memory personal agent for Fly.io Sprites

**Hack-mas 2026 entry · Personal agent · Runs on a Fly.io Sprite · Uses the Sprites GitHub connector**

> Your fridge has a memory now.

Mise is a personal agent for a cook who lives alone. I'm a working chef in Seoul: my fridge is where
ingredients go to be forgotten, and my hands are busy exactly when I need to remember "what expires
first?" and "what can I cook from what's left?". Mise lives on a [Fly.io Sprite](https://fly.io/sprites),
keeps the kitchen ledger on its durable disk, turns expiring ingredients into tonight's dinner, runs
the kitchen timers and prep notes, and syncs the whole ledger to GitHub **through a Sprites connector**
so the GitHub token never enters the Sprite.

Every rescued cook knits a patch onto Mise's (deliberately ugly) Christmas sweater. Every tossed item
drops a stitch.

- Entry: **Hack-mas 2026** (Fly.io) — Dec 26, 2026 – Jan 1, 2027 (submissions close 11:59 PM PST Jan 1 = 2027-01-02 16:59 KST)
- Requirements met: agent runs on a Sprite + uses at least one Sprites connector (GitHub, OAuth)
- Zero keys, zero build step, Python 3 standard library only

---

## What it does

| Feature | What it does |
|---|---|
| **Pantry ledger** | Add items in plain Korean/English: `두부 1모 냉장 +1d`, `계란 6개 냉장 1/5`, `tofu 1 pack fridge 2026-12-31`. Tracks quantity, storage (fridge/freezer/pantry) and expiry dates. |
| **Eat-First Radar** | Sorts everything by days-left with D-day badges (expired / today / D-2 / D-5 / fresh / undated). |
| **Tonight's Rescue** | A deterministic planner scores 16 house recipes (된장찌개, 김치두부찌개, 두부계란찜, 부대찌개, 감자전, 참치마요덮밥, 제육볶음 …) by how much of the recipe your fridge already covers and how many urgent ingredients it rescues. Expired items are never suggested. Shows matched chips, urgent chips and missing chips (one tap adds them to the shopping list). |
| **Cook & leftover** | "Cook" consumes the matched ingredients, logs a leftover with a +2 day use-by date, and knits a sweater patch. |
| **Service memory** | Multi-timer queue (`타이머 9분 김치찌개`), recipe prep checklist, handover notes — all timestamped on the Sprite disk. |
| **GitHub connector sync** | Pushes `mise/pantry.json`, `mise/EAT_ME_FIRST.md` and a `[Mise] Shopping list` issue to your private GitHub repo through the Sprites gateway. **Restore** rebuilds the ledger (and the sweater) from GitHub if the Sprite is gone. |
| **Ugly sweater** | An unintentionally glorious knitted UI theme (toggleable) with a sweater that gains motifs for every rescue and loses stitches for every wasted item. |

Not a food-safety tool: Mise never certifies that something is safe to eat.

---

## How it works

```
            ┌─────────────────────────── Fly.io Sprite (Sprites 2) ───────────────────────────┐
  browser ─▶│  python3 -m mise web   (stdlib ThreadingHTTPServer, port 8080)                  │
            │      │                                                                          │
            │      ├─ agent.handle(text)  ── deterministic intent router + kitchen tools      │
            │      │      ├─ pantry ledger   data/pantry.json   (durable disk, survives sleep)│
            │      │      ├─ recipes         16 house recipes, deterministic rescue planner     │
            │      │      └─ service memory  timers / prep checklist / notes (data/state.json)  │
            │      │                                                                          │
            │      └─ connectors.sync_ledger()                                                │
            │             │  GET http://sprite.internal/v1/gateway/list  (discover connector) │
            │             ▼  NO Authorization header — the gateway knows this Sprite            │
            └─────────────┼──────────────────────────────────────────────────────────────────┘
                          │  http://sprite.internal/v1/gateway/github/<connection_id>/repos/...
                          ▼
            ┌──────────────────── Fly.io Sprites gateway ────────────────────┐
            │  stores the GitHub OAuth credential outside the Sprite;        │
            │  checks the connector's access policy; attaches the token.     │
            └───────────────────────────────┬────────────────────────────────┘
                                            ▼
                                GitHub API (private repo owner/mise-kitchen)
                                · mise/pantry.json
                                · mise/EAT_ME_FIRST.md
                                · Issue "[Mise] Shopping list"
```

- **No secret on the box.** The Sprite only knows the gateway URL for its GitHub connection.
- **Mock is never dressed up as live.** Outside a Sprite (local dev, tests, preview) Mise falls back
  to a filesystem-backed mock of the same GitHub calls and labels it `MOCK (local)` in the API and UI.
  Inside a Sprite with a connected+authorized GitHub connector it reports `live` (via
  `sprite-env connectors find github --json`, or the gateway `/list` endpoint).
- **Deterministic brain, no API key.** The planner and intent router are plain Python, so the demo runs
  with $0 of model spend and is reproducible offline. (An LLM via a connector can be added later; it is
  not required for any feature here.)

---

## Run it locally (no keys, no install)

Requires Python 3.10+ only.

```bash
cd hackmas-2026-flyio

python3 -m mise seed                    # load a Seoul solo-chef December fridge (relative to today)
python3 -m mise list                    # Eat-First ledger in the terminal
python3 -m mise ask "뭐 먹지"            # rescue recipes from what's in the fridge
python3 -m mise ask "두부 1모 냉장 +1d"  # add an item in plain Korean
python3 -m mise sync                    # sync to the MOCK GitHub backend (labelled MOCK)
python3 -m mise web --port 8080         # open http://localhost:8080
```

Other CLI commands: `add`, `cook <recipe_id> [--leftover]`, `restore`, `status`, `connector`, `reset`.

Tests (23 tests, offline, ~0.6 s):

```bash
python3 -m unittest discover -s tests -v
```

60-second demo rehearsal (runs every demo step offline in a temp dir):

```bash
python3 scripts/demo_walkthrough.py
```

---

## Run it on a Fly.io Sprite

Commands follow Fly.io's Sprites 2 docs as of 2026-12-29. You need a Fly.io account (the Free plan
starts with **$1 of welcome credit, no credit card**, valid 7 days — do **not** add a card: the monthly
$5 allowance requires one and exceeding $5 auto-moves the org to Developer billing).

```bash
# 1. Fly CLI (v0.5.34+) and login
curl -L https://fly.io/install.sh | sh
fly auth login

# 2. Create a Sprite (new orgs start on Sprites 2, region iad)
fly sprites create -o <org> mise --skip-console --label hackmas

# 3. Push Mise into the Sprite
fly sprites file push -o <org> -s mise --recursive -p \
  ./mise ./README.md ./scripts /home/sprite/mise/

# 4. Seed the sample fridge once
fly sprites exec -o <org> -s mise -- \
  sh -lc 'cd /home/sprite/mise && python3 -m mise seed'

# 5. Register the http service on port 8080 (must listen on 0.0.0.0)
fly sprites services register -o <org> -s mise http \
  --port 8080 --protocol http --cwd /home/sprite/mise \
  --env MISE_GITHUB_REPO=<owner>/<private-ledger-repo> \
  -- python3 -m mise web --host 0.0.0.0 --port 8080

# 6. Make the app URL public so judges can open it
fly sprites config update -o <org> mise --url-auth public
fly sprites url -o <org> -s mise
```

Then connect GitHub in the Fly.io dashboard (one time):

1. Create a **private** GitHub repo for the ledger, e.g. `<owner>/mise-kitchen`.
2. In the Fly.io dashboard: your organization → **Sprites → Connectors → Add connector → GitHub** →
   authorize (scopes: `repo`).
3. On the connector's detail page, grant access to Sprites whose name starts with `mise`
   (Name Prefix `mise` → check the authorized list → **Save**). A connector with no policy denies every Sprite.
4. Verify from inside the Sprite:

```bash
fly sprites exec -o <org> -s mise -- sh -lc 'sprite-env connectors find github --json'
fly sprites exec -o <org> -s mise -- sh -lc 'cd /home/sprite/mise && python3 -m mise connector && python3 -m mise sync'
```

`python3 -m mise connector` should report `"mode": "live"`, `"live_ready": true`. The web UI pill turns
green: `🟢 GitHub LIVE · gateway · owner/repo`.

Or run `ORG=<org> REPO=<owner>/<repo> bash scripts/run_on_sprite.sh` to do steps 2–6 in one go.

### Configuration

| Env var | Purpose |
|---|---|
| `MISE_DATA_DIR` | Where `pantry.json`, `state.json`, `meta.json` live (default `./data` next to the package). |
| `MISE_GITHUB_REPO` | `owner/repo` of the private ledger repo (required in `live` mode; defaults to `demo-chef/mise-kitchen` in mock mode). |
| `MISE_GITHUB_GATEWAY_URL` | Optional override for the connector base URL (otherwise discovered via `sprite-env connectors find github --json` or `http://sprite.internal/v1/gateway/list`). |
| `SPRITES_GATEWAY_LIST_URL` | Optional override of the gateway list URL (used by local tests). |

### HTTP API

| Method | Path | Body | Notes |
|---|---|---|---|
| GET | `/` | — | Single-page UI |
| GET | `/api/health` | — | `{ok, app, version, today_kst}` |
| GET | `/api/state` | — | Full snapshot: items, eat_first, recipes, timers, prep, notes, shopping, stats, connector |
| POST | `/api/ask` | `{text}` | Same agent loop as the CLI |
| POST | `/api/add` | `{text}` or `{name,qty,unit,storage,expires}` | Add a pantry item |
| POST | `/api/use` / `/api/toss` | `{id}` | Consume / waste an item |
| POST | `/api/cook` | `{recipe_id, leftover}` | Consume matched items, knit a patch, optional leftover (+2d) |
| POST | `/api/timer` / `/api/timer/complete` | `{label,minutes}` / `{id}` | Service timers |
| POST | `/api/prep` / `/api/prep/toggle` | `{recipe_id}` / `{id}` | Prep checklist |
| POST | `/api/note` | `{text}` | Handover note |
| POST | `/api/shop/add` / `/api/shop/toggle` / `/api/shop/remove` | `{name,qty}` / `{id}` / `{id}` | Shopping list |
| POST | `/api/sync` / `/api/restore` | `{}` | GitHub connector sync / restore |
| POST | `/api/seed` / `/api/reset` | `{}` | Demo data helpers |

---

## Project layout

```
hackmas-2026-flyio/
├── mise/
│   ├── __main__.py / cli.py   CLI entry point (`python3 -m mise ...`)
│   ├── store.py               JSON persistence, expiry math, sweater patches
│   ├── parser.py              Korean/English item + duration parsing
│   ├── recipes.json           16 house recipes (chef-written, original)
│   ├── recipes.py             normalizer + deterministic rescue planner
│   ├── connectors.py          Sprites gateway discovery, live GitHub calls, mock backend, sync/restore
│   ├── agent.py               intent router + tool calls
│   ├── web.py                 stdlib HTTP server + JSON API
│   └── static/index.html      single-page UI (no CDN, no build)
├── scripts/
│   ├── demo_walkthrough.py    offline 60-second demo rehearsal / smoke test
│   └── run_on_sprite.sh       Fly.io Sprite bootstrap helper (after signup)
├── tests/test_mise.py         23 offline tests (unittest)
└── README.md
```

## Honest limits

- **Deterministic planner, not an LLM.** It is an agent in the tool-using sense (state, goals, tools,
  connector actions) but it does not chat freely; the intent set is deliberately small.
- **Single user / single Sprite.** No auth on the web UI: the public URL is a demo running on sample
  data. Don't put real personal data in a public instance; keep the URL private (`--url-auth sprite`) for
  real use.
- **Expiry hints are user-entered.** Mise never invents a use-by date or claims food is safe.
- **`live` connector path is written to Fly.io's documented gateway contract** (gateway list discovery,
  `repos/.../contents/...`, issues create/update; no Authorization header) but was exercised offline
  through the mock in this workspace — the live run has to happen inside a real Sprite with the GitHub
  connector authorized.
- **Trial credit is 7 days.** Without a card the Free plan gives $1 of welcome credit for 7 days; a
  Sprite is cheap while asleep/idle (CPU $0.0385/CPU-hr, RAM $0.021875/GiB-hr, hot storage
  $0.000683/GiB-hr, cold storage $0.000027/GiB-hr), but plan signup timing so the credit covers the
  deadline.

## License

MIT — see `LICENSE`.
