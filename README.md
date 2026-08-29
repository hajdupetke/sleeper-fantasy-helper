# Sleeper Live Draft Assistant

A small, read-only fantasy football draft companion for Sleeper. It polls a live draft, tracks your board and roster, scores an editable rankings file, and sends concise Telegram alerts at 3/2/1 picks away and on the clock. It **never makes picks** and contains no Sleeper write API calls.

The defaults model a 10-team, half-PPR, 16-round snake draft from slot 9 with 1 QB, 2 RB, 2 WR, 1 TE, 2 FLEX, 1 K, 1 DEF, and 6 bench spots. Actual turns are calculated from Sleeper's draft metadata, including traded-pick ownership when Sleeper reports it.

## Architecture and Sleeper API

The implementation uses Sleeper's official read-only API:

| Purpose | Endpoint | Frequency |
| --- | --- | --- |
| Resolve username or validate user ID | `GET /v1/user/{username_or_user_id}` | Startup |
| Draft settings, status, order, roster mapping | `GET /v1/draft/{draft_id}` | Every poll |
| Completed picks and player IDs | `GET /v1/draft/{draft_id}/picks` | Every poll |
| Traded draft-pick ownership | `GET /v1/draft/{draft_id}/traded_picks` | Startup |
| Player names, teams, positions, injuries | `GET /v1/players/nfl` | Cached for 24 hours |

Sleeper documents the API as read-only and unauthenticated, asks clients to stay below 1,000 requests/minute, and specifically recommends caching the large player map. During an active draft this service makes two small Sleeper requests about every five seconds (roughly 24/minute). It slows to 45 seconds pre-draft and 5 minutes after completion. See the [official Sleeper API documentation](https://docs.sleeper.com/).

The process has four lightweight pieces:

- fixed-cadence polling/controller loop with concurrent Sleeper reads, exponential retry, and lifecycle-aware intervals;
- deterministic recommendation engine configured by `data/strategy.json`;
- SQLite state for restart-safe notification deduplication;
- asynchronous Telegram delivery so notification network time cannot block draft polling;
- standard-library HTTP server for `/health`, `/status`, and the optional `/` dashboard.

## Quick local start

Requires Python 3.12+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

The application automatically loads `.env` from the directory where it starts. Run it with:

```bash
python -m app
```

Locally, `.env` takes priority over stale values left in your shell from an earlier `source .env`, so edits apply on every restart. On Railway, managed Railway Variables retain priority; `.env` is excluded from the Docker image.

Then open `http://localhost:8080/health`, `http://localhost:8080/status`, or the minimal dashboard at `http://localhost:8080/`.

Before a real run, review and update `data/rankings.csv` with your neutral player-value board. `data/sample_rankings.csv` only demonstrates the schema with fictional players.

## Rankings and strategy

CSV and JSON rankings are supported. The configured file needs these fields:

```text
rank,player_id,player_name,position,team,tier,injury_status,availability_status,notes,manual_adjustment,avoid_flag,preferred_flag,ecr,market_adp,vbd,vbd_rank
```

The final four columns are optional and older CSV/JSON files remain valid. Values are read only from their structured columns; the application never extracts ECR, ADP, or VBD from `notes`.

- `rank` is the primary intrinsic Half-PPR player-value order; lower is better.
- `ecr` is blended conservatively with rank when present. Rank remains the majority input by default.
- `tier` is a value/VBD band only. It is never interpreted as a projected draft round and never changes score by itself.
- `vbd` or `vbd_rank` provides a bounded secondary positional-value adjustment.
- `market_adp` is excluded from intrinsic value. It supplies only a small, turn-aware availability tie-breaker.

`player_id` is preferred. If it is blank or stale, the loader tries an exact normalized name plus position match against Sleeper's player map and logs unmatched rows. Use current Sleeper IDs wherever possible. Name fallback recommendations work, but an ID provides the safest live drafted-player matching.

Controls:

- `manual_adjustment`: signed points added to recommendation score.
- `preferred_flag`: applies a small configurable preference that is worth less than one ranking spot by default.
- `avoid_flag`: completely removes a player.
- `availability_status`: `DRAFTED`, `UNAVAILABLE`, `EXCLUDE`, or `OUT` removes a player.
- `injury_status`: Sleeper's live status is authoritative for mapped players. `Q` is displayed without an automatic score penalty; `OUT` is strongly penalized; `IR`, `PUP`, `NFI`, and suspension statuses are excluded by default.
- `availability_status=INCLUDE` (or `FORCE_INCLUDE`) manually overrides an exclusionary injury/status from Sleeper; `avoid_flag` and already-drafted filtering still win.

All score weights and round boundaries are in `data/strategy.json`. The baseline is 70% board rank and 30% ECR when ECR exists; otherwise it is rank alone. One intrinsic ranking spot is worth five points, while the default ADP tie-breaker is at most two points and ordinary roster adjustments are similarly bounded. VBD is capped at six points. Set `LOG_LEVEL=DEBUG` to print `base_rank_score`, `vbd_adjustment`, `roster_adjustment`, `position_cap_adjustment`, `turn_adp_adjustment`, `injury_adjustment`, `preferred_adjustment`, `manual_adjustment`, and `final_score` separately.

Mean ADP is treated as a conservative category, never as a survival probability. Relative to the dynamically calculated pick after your upcoming turn, a player is classified as `likely_gone`, `uncertain`, or `plausible_to_survive`. This modest adjustment can resolve a close call at the 9→12 turn, while the 12→29 gap makes the engine less willing to wait. It cannot overcome a substantial intrinsic ranking gap.

Default strategy behavior:

- RB3/RB4 and WR3/WR4 are treated as legitimate FLEX starters, not as positional over-drafting. Both positions receive the same FLEX utility; RB5/RB6 and WR5/WR6 remain useful bench depth.
- Soft construction targets prefer at least 2 RB and 2 WR by the end of Round 6 and approximately 3+ of each by the end of Round 9. These bounded adjustments never override a meaningful rank/ECR gap.
- A small RB3/RB4 scarcity tie-breaker recognizes fragile RB depth. A separate balance adjustment modestly favors the thinner of RB/WR when the counts differ by at least two.
- RB and WR have a soft cap of six; the first positional cap adjustment applies only when considering a seventh. Exactly two RB or WR receives no penalty.
- QB1 follows the normal starter logic. QB2 is strongly suppressed through Round 11, then becomes an adaptive Round 12+ value decision using QBs drafted, opponent roster distribution, remaining QB positional rank, QB1 quality, and the best RB/WR/TE alternative. QB3 is never recommended.
- TE1 follows the normal starter logic. TE2 is strongly suppressed through Round 8, moderately suppressed in Rounds 9-10, and can become a Round 11+ upside choice when TE1 is replaceable and the remaining TE clears the configurable quality gate. TE3 is never recommended.
- Default QB scarcity bands are ≤12 drafted (deep), 13-15 (mild), 16-18 (meaningful), and 19+ (strong). TE has separately configurable bands. Actual players removed from the pool drive the count, including when one opponent drafts three.
- Backup scoring exposes `backup_qb_penalty`, `backup_te_penalty`, `league_qb_scarcity_bonus`, `league_te_scarcity_bonus`, `qb1_quality_adjustment`, `te1_quality_adjustment`, `late_round_backup_bonus`, `backup_quality_adjustment`, and `backup_opportunity_cost_adjustment`.
- K and DEF are ineligible before Round 14. DEF is strongly preferred in Round 15 and K in Round 16 when missing.
- already drafted players and `avoid_flag` rows never reach the scored list.

## Configuration

Required in normal mode:

| Variable | Purpose |
| --- | --- |
| `SLEEPER_USER_ID` or `SLEEPER_USERNAME` | Your Sleeper identity; stable user ID is preferred |
| `SLEEPER_DRAFT_ID` | Draft to monitor |
| `TELEGRAM_BOT_TOKEN` | BotFather token |
| `TELEGRAM_CHAT_ID` | Telegram destination |

Operational settings:

| Variable | Default |
| --- | --- |
| `POLL_INTERVAL_SECONDS` | `5` |
| `INACTIVE_POLL_SECONDS` | `45` |
| `COMPLETED_POLL_SECONDS` | `300` |
| `PORT` | `8080` (Railway supplies this) |
| `DRY_RUN` | `false` unless set |
| `LOG_LEVEL` | `INFO` |
| `RANKINGS_PATH` | `data/rankings.csv` |
| `STRATEGY_PATH` | `data/strategy.json` |
| `STATE_DB_PATH` | `data/state.db` |
| `PLAYER_CACHE_PATH` | `data/player_cache.json` |
| `PLAYER_CACHE_MAX_AGE_HOURS` | `24` |
| `MATERIAL_CHANGE_THRESHOLD` | `8` score points |
| `DASHBOARD_ENABLED` | `true` |

Never commit `.env`. Tokens are not included in status responses or logs.

## Find your Sleeper IDs

For a username, open:

```text
https://api.sleeper.app/v1/user/YOUR_USERNAME
```

Copy `user_id` from the JSON and store it as `SLEEPER_USER_ID`. A username can change; the ID does not.

The draft ID is in a Sleeper draft URL. You can also list a user's drafts for a known NFL season:

```text
https://api.sleeper.app/v1/user/YOUR_USER_ID/drafts/nfl/2026
```

Select the intended draft and copy its `draft_id`. Confirm it directly at `https://api.sleeper.app/v1/draft/YOUR_DRAFT_ID`.

## Telegram setup and test

1. In Telegram, open the verified `@BotFather` account.
2. Send `/newbot`, choose a name/username, and securely copy the token.
3. Open your new bot and send it any message (for example, `hello`). Bots cannot initiate a private chat until you do this.
4. In a browser, request `https://api.telegram.org/botYOUR_TOKEN/getUpdates`.
5. Find `message.chat.id` in the response. Use that value as `TELEGRAM_CHAT_ID`; group IDs are commonly negative.
6. Test the credentials without the service:

```bash
curl --request POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
  --header 'Content-Type: application/json' \
  --data "{\"chat_id\":\"${TELEGRAM_CHAT_ID}\",\"text\":\"Sleeper draft assistant test ✅\"}"
```

Do not paste the token into public logs, screenshots, issues, or chat messages.

## Simulation and dry run

Simulation needs no Sleeper or Telegram credentials and always logs instead of sending:

```bash
python -m app --simulate
```

It replays `tests/fixtures/mock_draft.json` and demonstrates proximity alerts, a drafted top target, two slot-9 picks, roster changes, and the final summary. Use a custom fixture with:

```bash
python -m app --simulate --fixture path/to/fixture.json --simulation-delay 1
```

For your actual live draft with notifications suppressed, configure all Sleeper settings plus rankings and set:

```text
DRY_RUN=true
LOG_LEVEL=DEBUG
```

The app will poll the real board and log complete Telegram messages. Change only `DRY_RUN=false` when ready.

## Railway deployment

1. Push this repository to a private GitHub repository or deploy it with Railway's CLI.
2. Create a Railway project and choose **Deploy from GitHub repo** (or `railway up`). Railway uses the included Dockerfile and `railway.json`.
3. Add a Railway volume mounted at `/persist`. This persists SQLite notification claims and the player cache across deploys/restarts without hiding the committed rankings under `/app/data`. Railway mounts volumes as root, so set `RAILWAY_RUN_UID=0` for this service's non-root Docker image.
4. In Railway variables, set:

   ```text
   SLEEPER_USER_ID=...
   SLEEPER_DRAFT_ID=...
   TELEGRAM_BOT_TOKEN=...
   TELEGRAM_CHAT_ID=...
   DRY_RUN=true
   RANKINGS_PATH=/app/data/rankings.csv
   STRATEGY_PATH=/app/data/strategy.json
   STATE_DB_PATH=/persist/state.db
   PLAYER_CACHE_PATH=/persist/player_cache.json
   POLL_INTERVAL_SECONDS=5
   RAILWAY_RUN_UID=0
   ```

5. Keep your populated `rankings.csv` and `strategy.json` in the private repository at `/app/data`; only mutable SQLite state and the downloaded player cache belong on `/persist`.
6. Deploy. The first boot downloads and caches Sleeper's player map.
7. Generate a Railway public domain, then verify `https://YOUR_DOMAIN/health`. A successful response is `{"status":"ok","ready":true}` after startup.
8. While `DRY_RUN=true`, inspect Railway logs during simulation-equivalent live polling and `/status` output. The process itself can run bundled simulation locally or as a one-off Railway command: `python -m app --simulate`.
9. Confirm the user, draft, rankings mappings, current turn, and target list.
10. Set `DRY_RUN=false` and redeploy to enable Telegram sends.

Railway automatically supplies `PORT`. The Docker image uses one process intentionally; do not scale to multiple replicas, because each replica would poll independently. SQLite dedupe protects messages sharing the same volume, but a single replica is the correct low-resource deployment.

## Health, status, and dashboard

- `GET /health` returns `200` when polling is healthy and `503` after a polling failure. It never includes secrets.
- `GET /status` returns draft lifecycle, current pick/round, picks until your turn, on-clock state, grouped roster, top five targets, drafted count, and last poll time.
- `GET /` is a small auto-refreshing phone/desktop dashboard. Set `DASHBOARD_ENABLED=false` to disable it.

Do not expose `/status` publicly if roster/draft information is sensitive; Railway's public domain has no authentication in this deliberately small service.

## Lifecycle and notifications

- **Pre-draft:** verifies configuration, loads/caches mappings, and polls every 45 seconds by default.
- **Active (`drafting`):** polls about every 5 seconds and sends each 3/2/1/on-clock state once per turn.
- **Target taken:** sends only if the prior top target was just drafted and the new top score drops by at least `MATERIAL_CHANGE_THRESHOLD`.
- **Pause/resume:** reports observed status transitions when Sleeper exposes a changed state.
- **Complete:** sends one final roster/position/value/needs summary, then polls slowly.

SQLite stores the last observed pick, all notification event claims, last top recommendation, last roster, drafted-player IDs, and last lifecycle state. Telegram failures are retried with exponential backoff; if all retries fail, the notification claim is released so a later poll can try again. Sleeper timeout, HTTP, malformed JSON, not-found, and temporary outage failures are logged and retried without crashing the HTTP health process.

Active polling is fixed-cadence: request time is subtracted from `POLL_INTERVAL_SECONDS`, rather than added after it. Draft metadata and picks are fetched concurrently, and Telegram delivery runs on a separate worker. At `LOG_LEVEL=DEBUG`, `poll_cycle duration_ms` shows Sleeper/processing latency; `telegram_delivered queue_latency_ms` shows notification delivery latency. For a faster draft you may set `POLL_INTERVAL_SECONDS=3`, which remains comfortably below Sleeper's documented request limit.

## Tests

```bash
python -m pytest -q
```

The suite covers slot-9 snake picks and following turns, roster extraction, drafted filtering, neutral rank/ECR value, tier semantics, optional ranking columns, bounded VBD, short/long-turn ADP behavior, material ranking-gap protection, adaptive QB2/TE2 decisions, real league-wide scarcity counts, QB3/TE3 exclusion, K/DEF rounds, injury handling, notification persistence/deduplication, and all 3/2/1/on-clock transitions. The bundled fixture allows testing without a live draft.

## Safety boundary

This project only performs documented HTTP `GET` requests to Sleeper. It does not authenticate to Sleeper, discover private endpoints, reverse-engineer write calls, or make draft selections. Telegram is the only external write, and `DRY_RUN=true` disables it.
