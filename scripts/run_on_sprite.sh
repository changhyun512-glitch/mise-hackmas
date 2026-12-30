#!/usr/bin/env bash
# Mise — Fly.io Sprite bootstrap (run AFTER signup + login; NOT run by the agent)
#
# Prerequisites (human / main agent):
#   1) New Fly.io account (no credit card; $1 welcome credit lasts 7 days).
#   2) flyctl v0.5.34+ installed and `fly auth login` completed.
#   3) A PRIVATE GitHub repo for the ledger, e.g. changhyun512-glitch/mise-kitchen
#   4) A public GitHub repo with this code (the "link to your code" for judges).
#   5) In the Fly dashboard: Sprites -> Connectors -> Add connector -> GitHub,
#      authorize, then grant access to Sprites whose name starts with `mise`.
#
# Usage:
#   ORG=<your-org-slug> REPO=<owner>/<repo> bash scripts/run_on_sprite.sh
#
# Cost note: the demo app uses a few dozen MB of RAM and is idle most of the
# time. Sprites bill CPU/RAM/hot storage only while awake, so the 7-day $1
# welcome credit has plenty of room (Fly's own example: a 4-hour coding
# session ≈ $0.23). Do NOT add a credit card: adding one turns on the $5/month
# allowance and going over $5 auto-moves the org to Developer billing.

set -euo pipefail

SPRITE="${SPRITE:-mise}"
ORG="${ORG:?Set ORG to your Fly.io organization slug}"
REPO="${REPO:?Set REPO to owner/repo of the PRIVATE ledger repo}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "== 1. Create Sprite (idle timeout 5m keeps cost tiny) =="
# Flags such as --max-cpus / --max-ram-gb are optional; check `fly sprites create --help`.
fly sprites create -o "$ORG" "$SPRITE" --skip-console --label hackmas || true

echo "== 2. Push the Mise code =="
fly sprites file push -o "$ORG" -s "$SPRITE" --recursive -p \
  "$ROOT/mise" "$ROOT/README.md" "$ROOT/scripts" \
  "/home/sprite/mise/"

echo "== 3. Seed the sample fridge once =="
fly sprites exec -o "$ORG" -s "$SPRITE" -- \
  sh -lc 'cd /home/sprite/mise && python3 -m mise seed'

echo "== 4. Register the http service on port 8080 =="
fly sprites services register -o "$ORG" -s "$SPRITE" http \
  --port 8080 --protocol http \
  --cwd /home/sprite/mise \
  --env "MISE_GITHUB_REPO=${REPO}" \
  -- python3 -m mise web --host 0.0.0.0 --port 8080

echo "== 5. Make the app URL public (judges must be able to open it) =="
fly sprites config update -o "$ORG" "$SPRITE" --url-auth public
fly sprites url -o "$ORG" -s "$SPRITE"

echo "== 6. Verify the connector from inside the Sprite =="
fly sprites exec -o "$ORG" -s "$SPRITE" -- sh -lc 'sprite-env connectors find github --json'
fly sprites exec -o "$ORG" -s "$SPRITE" -- sh -lc \
  'cd /home/sprite/mise && python3 -m mise connector && python3 -m mise sync'

echo
echo "Done. Open the Sprite URL printed above, press 'Sync GitHub', and record the 60s demo."
echo "IMPORTANT: the $1 welcome credit expires 7 days after signup. Sign up Dec 30-31 so it"
echo "covers the Jan 2 16:59 KST deadline and the Jan 4-7 judging window."
