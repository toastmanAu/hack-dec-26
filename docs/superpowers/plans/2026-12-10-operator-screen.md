# FiberFR Operator Screen Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A full-screen, read-only operator view ("FiberFR") on the gateway Pi's 1024×600 display: a countdown dial per socket, recent activity, today's takings, plug link light, Fiber node and channel summary.

**Architecture:** The outlet service opens a second, loopback-only HTTP listener serving one page and one JSON route, `GET /api/operator`. The JSON is assembled by pure functions from ledger rows, the settler's record of its own radio exchanges, and a 5-second cache of two read-only node calls. Firefox in kiosk mode shows the page; it polls once a second and animates between polls.

**Tech Stack:** Python 3 standard library only (`unittest`, `http.server`, `sqlite3`); plain HTML, CSS, JavaScript, inline SVG; Firefox `--kiosk`; a desktop autostart entry.

**Spec:** `docs/superpowers/specs/2026-12-10-operator-screen-design.md`

## Global Constraints

- Code lives only in this repository. Nothing is copied from other projects, including `~/.fiber-testnet/dashboard` on the Pi.
- Service code is Python standard library only. The page has no build step and no third-party script.
- The node token never appears in any reply. No peer addresses, no invoice strings in `/api/operator`.
- The operator view adds no radio traffic.
- The operator listener binds `127.0.0.1` only. There is no config key for its host.
- A fault in the operator view must not stop settling or delivery.
- The customer listener gains no routes.
- Test first. Each guard gets a mutation probe: break it, see its named test fail, restore, `touch` the file.
- Application name on screen: `FiberFR`. Tagline: `Fiber For Real`.
- Page text is set with `textContent` only.
- Commit messages: `<type>: <description>`, ending `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`. Never commit `secrets/`, tokens or keys.
- Run all service tests with `cd service && python3 -m unittest discover -s tests -t .` (204 pass before this plan).

## Review Focus

1. **Time that does not add up** (clock stepped back, or a session whose end is further away than was bought): the dial must stay between empty and full and the service must not raise. Pinned in Task 3.
2. **A ledger from before this change** (no `delivered_at` column; old delivered rows with it empty): the service starts, and old runs still show "switched on", timed from payment. Pinned in Tasks 1 and 3.
3. **Many channels or none** (the live node has 6; a new shop has 0): the node panel never overflows 1024×600; it shows totals, the 3 largest, and "+N more"; with none it says so. Pinned in Tasks 3 and 6.
4. **The service stops while the page is open:** after 5 seconds the page says "No data from the service", keeps the last dials frozen, and recovers by itself when the service returns. Pinned in Task 6.
5. **A plug that has never answered since start-up:** its light is red and its age is unknown, not zero and not a crash. Pinned in Task 2.

---

## File Structure

| File | Responsibility |
|---|---|
| `service/outlet/ledger.py` (modify) | `delivered_at` column and migration; two read queries |
| `service/outlet/settle.py` (modify) | record radio outcomes; `link_health()` |
| `service/outlet/fnn.py` (modify) | `node_summary()` |
| `service/outlet/opview.py` (create) | pure assembly of the operator snapshot; `NodeCache` |
| `service/outlet/ophttp.py` (create) | `OperatorApp`: static allowlist and `/api/operator` |
| `service/outlet/config.py` (modify) | `operator_port`, `board_sockets` |
| `service/outlet/main.py` (modify) | start operator listener before the start-up waits; phase |
| `service/static/operator.html`, `operator.js` (create) | the page |
| `service/tools/operator_demo.py` (create) | serve the page with canned data for visual checks |
| `deploy/fiberfr-screen.sh`, `deploy/fiberfr-screen.desktop` (create) | kiosk launcher and autostart |
| `deploy/outlet.pi.json`, `README.md` (modify) | config and docs |

---

### Task 1: Ledger records delivery time and serves operator queries

**Files:**
- Modify: `service/outlet/ledger.py`
- Modify: `service/outlet/settle.py` (the one `mark_delivered` call)
- Test: `service/tests/test_ledger.py`, `service/tests/test_settle.py`

**Interfaces:**
- Produces:
  - `Ledger.mark_delivered(plug_id: str, payment_hashes, now) -> None` — as before, and sets `delivered_at = int(now)` on the rows it moves to `unlocked`.
  - `Ledger.recent_sessions(limit: int = 200) -> list[dict]` — whole rows, newest `created_at` first, at most `limit`.
  - `Ledger.taken_since(since) -> tuple[int, int]` — `(sum of amount_shannons, count)` over rows with `claimed_at >= since`, any state.
  - Row dicts gain key `delivered_at` (int or `None`).

- [ ] **Step 1: Write the failing tests** in `test_ledger.py`, class `OperatorQueries`:

```python
def test_delivery_time_is_recorded(self):
    self.add("0x" + "a" * 64, "p1", seconds=120)          # existing helper style in this file
    self.ledger.claim("0x" + "a" * 64, 1000)
    self.ledger.mark_delivered("p1", ["0x" + "a" * 64], 1003)
    self.assertEqual(self.ledger.get("0x" + "a" * 64)["delivered_at"], 1003)

def test_an_old_database_gains_the_column_and_keeps_its_rows(self):
    # build a db file with the pre-change schema (no delivered_at) and one unlocked row,
    # open it with Ledger, expect get(...)["delivered_at"] is None and state unchanged

def test_opening_twice_does_not_fail(self):               # migration is idempotent

def test_recent_sessions_is_newest_first_and_bounded(self):
    # 5 rows created_at 1..5; recent_sessions(3) -> created_at [5, 4, 3]

def test_taken_since_counts_every_claimed_payment(self):
    # claimed at 100 (later unlocked), claimed at 200 (later failed), pending, claimed at 50
    # taken_since(100) == (sum of the first two amounts, 2)

def test_taken_since_with_nothing_is_zero(self):          # (0, 0), not (None, 0)
```

In `test_settle.py` add `test_delivery_stamps_the_ledger_with_the_settlers_clock`.

- [ ] **Step 2: Run** `python3 -m unittest tests.test_ledger tests.test_settle -v` — the new tests fail (`delivered_at` key error, missing methods, `mark_delivered` arity).
- [ ] **Step 3: Implement.** Add `delivered_at INTEGER` to `_SCHEMA`; after `executescript`, add the column with `ALTER TABLE` when `PRAGMA table_info(sessions)` lacks it. `Settler.reconcile` passes `self._clock()`.
- [ ] **Step 4: Run the whole suite** — all pass.
- [ ] **Step 5: Mutation probes:** drop the `ALTER TABLE`; drop `delivered_at` from the update; change `>=` to `>` in `taken_since`. Each turns exactly its named test red.
- [ ] **Step 6: Commit** `feat: ledger records delivery time and serves operator queries`

---

### Task 2: Settler reports plug link health from its own exchanges

**Files:**
- Modify: `service/outlet/settle.py`
- Test: `service/tests/test_settle.py`

**Interfaces:**
- Produces: `Settler.link_health() -> dict[str, dict]` — for every plug in `links`: `{"state": "ok" | "slow" | "down", "age_s": int | None}`. Safe to call from another thread.
- Constants in `settle.py`: `LINK_WINDOW = 6`, `LINK_DOWN_S = 35` (was 20; changed after the Pi test).

Rules: an outcome is recorded only when `reconcile` actually used the radio (not on the early `return True`). Success = `link.status()` returned; failure = `DeviceError` anywhere in the exchange. `down`: never answered, or last answer `>= LINK_DOWN_S` ago. `slow`: not down, and any failure among the last `LINK_WINDOW` outcomes. `ok`: otherwise. `age_s` is seconds since the last answer, `None` if never.

- [ ] **Step 1: Write the failing tests**, class `LinkHealth` (use the existing fake radio and `drop_to_plug`, and an injected clock):

```python
def test_a_plug_never_heard_is_down_with_unknown_age(self):
    self.assertEqual(self.settler.link_health(), {"p1": {"state": "down", "age_s": None}})
def test_an_answer_makes_it_ok(self):                      # reconcile(force=True) at t=100; at t=104 -> ok, age_s 4
def test_twenty_seconds_of_silence_is_down(self):          # answer at 100; clock 120 -> down, age_s 20
def test_nineteen_seconds_is_not_down(self):
def test_one_failure_in_the_window_is_slow(self):          # fail, then answer -> slow
def test_six_clean_answers_clear_slow(self):               # fail, then 6 answers -> ok
def test_an_unforced_idle_reconcile_records_nothing(self): # reconcile("p1") with no claims: health unchanged
def test_a_refused_unlock_still_counts_as_an_answer(self): # code != 0 path: plug answered
```

- [ ] **Step 2: Run** `python3 -m unittest tests.test_settle -v` — new tests fail, `link_health` missing.
- [ ] **Step 3: Implement** with a per-plug `collections.deque(maxlen=LINK_WINDOW)` and last-answer time, under a `threading.Lock`.
- [ ] **Step 4: Run the whole suite** — all pass.
- [ ] **Step 5: Mutation probes:** record on the early return; `>=` to `>` at 20 s; window 6 to 5; ignore failures.
- [ ] **Step 6: Commit** `feat: settler reports plug link health from its own exchanges`

---

### Task 3: Operator snapshot assembly

**Files:**
- Create: `service/outlet/opview.py`
- Test: `service/tests/test_opview.py`

**Interfaces:**
- Consumes: row dicts from `Ledger.recent_sessions`; `Ledger.taken_since`; `Settler.link_health()`; a node summary dict from Task 4: `{"peers": int, "channels": [{"id": str, "state": str, "local_shannons": int, "remote_shannons": int}]}`.
- Produces:
  - `sockets(rows, now, board, for_sale, health) -> list[dict]`
  - `activity(rows, now, limit=8) -> list[dict]`
  - `node_view(summary) -> dict`
  - `local_midnight(now) -> int`
  - `class NodeCache(fetch, ttl_s=5.0, clock=time.monotonic)` with `.get() -> dict` returning `node_view(fetch())`, or `{"state": "down"}` when `fetch` raises `FnnError`; result (including a failure) reused for `ttl_s`; one fetch at a time.
  - `snapshot(*, ledger, health, node, now, board, for_sale, phase, sales_open) -> dict` — the JSON of the spec. `phase` is `"clock"`, `"plugs"` or `"selling"`; it becomes `"phase": "starting", "waiting_for": <phase>` or `"phase": "selling"`.

Definitions the tests pin:
- A session's start is `ends_at - seconds`. Sessions counted for a socket: state `claimed` or `unlocked`.
- The current run of a socket: take its session with the latest `ends_at`; if that is `<= now` there is no run (`remaining_s 0, bought_s 0`). Otherwise add each earlier session whose `ends_at` equals the start of the one after it. `bought_s` = sum of `seconds` in the run. `remaining_s` = `min(latest ends_at - now, bought_s)`, never below 0.
- `waiting`: the newest `pending` session of that socket with `expires_at > now`, as `{"seconds", "amount_shannons", "expires_in_s"}`; else `None`.
- A socket in `board` but not in `for_sale`: `{"plug_id": ..., "for_sale": false}` only.
- Events: `invoice` at `created_at` (not for state `expired`); `paid` at `claimed_at`; `failed` at `claimed_at` for state `failed`, ordered after its `paid`; `on` at `delivered_at` (or `claimed_at` when `delivered_at` is empty and state is `unlocked`), kind `topup` instead when the session's start is later than its `claimed_at`; `ended` at `ends_at` when `ends_at <= now` and no counted session of that socket starts at that instant. Each event: `{"at", "kind", "plug_id"}` plus `seconds` (`invoice`, `on`, `topup`) or `amount_shannons` (`paid`, `failed`). Newest first, `limit` of them.
- `node_view`: `{"state": "ok", "peers", "channel_count", "can_receive_shannons" (sum of remote), "holding_shannons" (sum of local), "channels": [3 largest by local+remote, each {"id" shortened to first 6 and last 4 characters with "…", "state", "local_shannons", "remote_shannons"}], "more": count not listed}`. Only channels whose state is `ChannelReady` count toward `can_receive_shannons`.

- [ ] **Step 1: Write the failing tests** in `test_opview.py`. Names (each a few lines against hand-built row dicts):

```
Sockets:  idle_socket_is_zero · one_session_running · a_top_up_extends_the_same_run (120 at T, +120 at T+60: at T+119 -> remaining 121, bought 240; at T+121 -> remaining 119, bought 240)
          a_new_purchase_after_a_gap_is_a_new_run · failed_sessions_do_not_count
          remaining_never_exceeds_bought (ends_at far ahead) · remaining_never_negative (now past the end)
          waiting_shows_the_newest_unexpired_invoice · an_expired_invoice_is_not_waiting
          a_board_socket_not_for_sale_has_no_numbers · link_health_is_attached · a_plug_missing_from_health_is_down
Activity: invoice_paid_on_ended_in_order · a_top_up_is_topup_not_on · no_ended_in_the_middle_of_a_run
          ended_once_at_the_end_of_a_run · failed_follows_paid · expired_invoices_are_hidden
          old_rows_without_delivery_time_use_payment_time · newest_first_and_limited_to_eight
Node:     totals_and_three_largest_with_more (6 channels -> 3 listed, more 3) · no_channels
          a_closing_channel_is_not_receivable · ids_are_shortened
Cache:    reuses_within_ttl · refetches_after_ttl · a_node_error_is_down_and_is_cached
Snapshot: shape_matches_the_spec (exact key sets at each level) · starting_names_what_it_waits_for
          today_uses_local_midnight · carries_no_invoice_strings_or_addresses
          (json.dumps(snapshot) contains none of the fixture's invoice text, token or peer address)
```

- [ ] **Step 2: Run** `python3 -m unittest tests.test_opview -v` — fails on import.
- [ ] **Step 3: Implement `opview.py`** as pure functions; `snapshot` calls `ledger.recent_sessions(200)` once and `ledger.taken_since(local_midnight(now))`.
- [ ] **Step 4: Run the whole suite** — all pass.
- [ ] **Step 5: Mutation probes:** remove the `min(..., bought_s)` clamp; remove the `max(0, ...)`; treat every delivery as `on`; emit `ended` for every session; count non-ready channels; drop the cache of failures.
- [ ] **Step 6: Commit** `feat: assemble the operator snapshot from ledger, link health and node`

---

### Task 4: Node summary from the Fiber node

**Files:**
- Modify: `service/outlet/fnn.py`, `service/tests/fake_fnn.py`
- Test: `service/tests/test_fnn.py`

**Interfaces:**
- Produces: `FnnClient.node_summary() -> dict` — `{"peers": int, "channels": [{"id": str, "state": str, "local_shannons": int, "remote_shannons": int}]}`. Raises `FnnError` on any unreachable node or malformed reply.

Live reply shapes (fnn v0.10.1, read from the Pi on 10 December 2026): `node_info` → `{"peers_count": "0x2", ...}` (also carries `addresses` and `pubkey`, which must not be returned). `list_channels` → `{"channels": [{"channel_id": "0x…", "state": {"state_name": "ChannelReady"}, "local_balance": "0xa0eebb00", "remote_balance": "0xe5dfaa7100", ...}]}`. Both are called with params `[{}]`. All amounts are `0x` hex strings.

- [ ] **Step 1: Write the failing tests**, class `NodeSummary`:

```
summary_of_a_node_with_two_channels (exact dict) · a_node_with_no_channels
returns_only_the_listed_fields (no pubkey, addresses or other keys, with a fake reply that includes them)
a_missing_peers_count_is_an_error · a_non_hex_balance_is_an_error · a_negative_or_decimal_balance_is_an_error
channels_not_a_list_is_an_error · a_channel_without_state_name_is_an_error · an_unreachable_node_is_an_error
```

- [ ] **Step 2: Run** `python3 -m unittest tests.test_fnn -v` — new tests fail.
- [ ] **Step 3: Implement** with a strict hex parser (`re.fullmatch(r"0x[0-9a-f]+", …)`) and teach `FakeFnn` the two methods with settable replies.
- [ ] **Step 4: Run the whole suite** — all pass.
- [ ] **Step 5: Mutation probes:** return the raw channel dict; accept any string as a balance.
- [ ] **Step 6: Commit** `feat: read-only node summary from the Fiber node`

---

### Task 5: Operator listener, config, and start-up order

**Files:**
- Create: `service/outlet/ophttp.py`
- Modify: `service/outlet/config.py`, `service/outlet/main.py`, `service/outlet/httpd.py` (only if a shared helper must be made importable)
- Test: `service/tests/test_ophttp.py`, `service/tests/test_config.py`, `service/tests/test_main.py`, `service/tests/test_http.py`

**Interfaces:**
- Consumes: `opview.snapshot`, `opview.NodeCache`, `Settler.link_health`, `FnnClient.node_summary`, `httpd.serve`.
- Produces:
  - `ophttp.OperatorApp(snapshot: callable, static_dir: str)` with `handle(method, target, body) -> (status, content_type, bytes)`. Routes: `GET /` → `operator.html`; `GET /operator.js`; `GET /api/operator` → `snapshot()` as JSON; anything else, and every non-GET, → 404. If `snapshot()` raises, reply 500 `{"error": "internal"}` and nothing else.
  - `Config.operator_port: int | None` (default `None`), `Config.board_sockets: tuple[str, ...]` (default: the sold plugs, sorted).
  - `main.OPERATOR_HOST = "127.0.0.1"`; `main.start_operator(conf, snapshot, log, serve=serve)` → server or `None`; logs and returns `None` on `OSError`.
  - `main.Phase` — holds `value`, one of `"clock"`, `"plugs"`, `"selling"`.

Config rules: `operator_port` optional; if present an int 1..65535 and different from `listen_port`. `board_sockets` optional; if present a list of names matching `[a-z0-9]{1,16}`, no duplicates, containing every sold plug. No `operator_host` key: if the file has one, `ConfigError`.

`main()` order after this task: load config → build ledger, fnn, links, settler, checkout, phase → `start_operator` (if `operator_port`) → clock wait (`phase "clock"`) → plug wait (`"plugs"`) → customer listener → `"selling"` → loop. `sales_open` in the snapshot is `checkout.enabled`. Every exit path closes the operator server.

- [ ] **Step 1: Write the failing tests.**

```
test_ophttp:  serves_the_page · serves_the_script · serves_the_snapshot_as_json
              unknown_paths_are_404 (incl. /app.js, /api/checkout, /api/status/p1, /../secrets)
              post_is_404 · a_failing_snapshot_is_a_bare_500 · replies_carry_the_security_headers
test_http:    the_customer_app_does_not_serve_operator_routes (/api/operator, /operator.js, /operator.html -> 404)
test_config:  operator_port_defaults_to_none · operator_port_is_read · operator_port_must_differ_from_listen_port
              operator_port_out_of_range_is_refused · an_operator_host_key_is_refused
              board_sockets_default_to_the_sold_plugs · board_sockets_must_include_every_sold_plug
              board_sockets_refuses_duplicates_and_bad_names
test_main:    operator_listener_binds_loopback (start_operator with a recording serve: host == "127.0.0.1")
              no_operator_port_means_no_listener · a_port_in_use_is_logged_and_selling_continues
```

- [ ] **Step 2: Run** the four test modules — new tests fail.
- [ ] **Step 3: Implement.** `OperatorApp` reuses the header set and `serve()` from `httpd.py`.
- [ ] **Step 4: Run the whole suite** — all pass.
- [ ] **Step 5: Mutation probes:** add `/api/operator` to the customer `App` (customer test red); bind `conf.listen_host`; let `OSError` propagate; remove the 500 guard.
- [ ] **Step 6: Local smoke run** on the desktop with a scratch config (`require_clock_sync: false`, a dongle path that does not exist): the operator port answers `{"phase": "starting", "waiting_for": "plugs", …}` while the customer port is still closed.
- [ ] **Step 7: Commit** `feat: loopback-only operator listener, started before the start-up waits`

---

### Task 6: The page

**Files:**
- Create: `service/static/operator.html`, `service/static/operator.js`, `service/tools/operator_demo.py`
- Test: `service/tests/test_static.py`

**Interfaces:**
- Consumes: the `/api/operator` JSON exactly as Task 3 produces it.
- Produces: `python3 service/tools/operator_demo.py [port]` — serves `OperatorApp` on `127.0.0.1` with a canned snapshot whose times move (one socket counting down from 2:00 on a loop, one waiting, one idle, one not for sale; 6 channels; all six event kinds). `?scene=starting`, `?scene=nodedown`, `?scene=empty` select other canned states.

Layout is A from the mockup (`.superpowers/brainstorm/769900-1796870099/content/operator-layout.html`; reproduce its look, do not copy other projects): 1024×600, no scrolling, dark. Top bar 64 px: `FiberFR` with `Fiber For Real` beside it in secondary text, sales pill (`Sales open` green, `Sales paused` amber, `Starting · waiting for the plugs` / `… the clock` amber), today's takings and sessions, clock. Dial row: one dial per entry of `sockets`, in order, labelled `Socket N` where N is the digits of `plug_id`. Bottom: Activity (left), Node and channels (right).

Behaviour:
- Fetch every 1000 ms with a 3 s abort. Between fetches, each running dial counts down from the last `remaining_s` using the time since that fetch; the ring is `remaining / bought`, clamped to 0..1. Under 10 s the ring turns amber.
- No successful fetch for 5 s: top bar shows `No data from the service` in red, dials stop counting. The next success clears it.
- Amounts: shannons ÷ 100,000,000, shown as CKB with up to 2 decimals and no trailing zeros (`300000000` → `3 CKB`, `150000000` → `1.5 CKB`).
- Event text: `Invoice created · socket 3 · 30 s` · `Paid 3 CKB · socket 1` · `Socket 1 switched on · 2 min` · `Socket 1 topped up · 2 min` · `Socket 1 time ended` · `Paid but not delivered · 3 CKB · socket 1` (red). Times as `HH:MM:SS` local.
- Link light per socket under its dial: green `Plug answering`, amber `Plug answering slowly`, red `Plug not answering`.
- Node panel: `Fiber node connected · N peers` or red `Fiber node not answering`; `Can receive X CKB · holding Y CKB · N channels`; up to 3 channel rows with a bar of local against total; `+N more`. With no channels: `No channels open`.
- Follow the ui-design rules already applied in the mockup (8-point spacing, two weights, no pure black or grey, colour never the only signal).

- [ ] **Step 1: Write the failing tests** in `test_static.py`, class `OperatorPage`:

```
operator_files_exist · operator_script_integrity_hash_matches_the_file
operator_page_loads_nothing_from_other_sites
operator_script_never_writes_html (no "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write" in operator.js)
operator_script_only_calls_the_operator_route (the only fetch target is "/api/operator")
page_shows_the_name (operator.html contains "FiberFR" and "Fiber For Real")
```

- [ ] **Step 2: Run** `python3 -m unittest tests.test_static -v` — new tests fail.
- [ ] **Step 3: Build the page and the demo tool.**
- [ ] **Step 4: Run the whole suite** — all pass.
- [ ] **Step 5: Look at it.** Run the demo tool, open it in a browser sized 1024×600, and take screenshots of the default scene and each `?scene=`. Check: nothing overflows or scrolls; the dial moves between polls; six channels fit; no console errors. Stop the demo tool with the page open: the red banner appears after 5 s; restart it: the banner clears without a reload.
- [ ] **Step 6: Commit** `feat: FiberFR operator page`

---

### Task 7: Put it on the Pi's display

**Files:**
- Create: `deploy/fiberfr-screen.sh`, `deploy/fiberfr-screen.desktop`
- Modify: `deploy/outlet.pi.json`, `README.md`

**Interfaces:**
- Consumes: operator listener on `127.0.0.1:8751`.

`deploy/outlet.pi.json` gains `"operator_port": 8751` and `"board_sockets": ["p1", "p2", "p3", "p4"]`.

`fiberfr-screen.sh`: wait (retrying each second, no limit) until `http://127.0.0.1:8751/api/operator` answers, then `exec firefox --kiosk --no-remote --profile "$HOME/.local/share/fiberfr/firefox" http://127.0.0.1:8751/`, creating the profile directory first. `fiberfr-screen.desktop`: `Type=Application`, `Name=FiberFR`, `Exec=` the installed script.

- [ ] **Step 1:** Write the two deploy files and the config change; run `bash -n deploy/fiberfr-screen.sh` and the service suite.
- [ ] **Step 2: Install on the Pi** (192.168.68.80): sync `service/` to `~/fiber-outlet/service`, copy `deploy/outlet.pi.json` to `~/fiber-outlet/outlet.json`, the script to `~/fiber-outlet/fiberfr-screen.sh` (mode 755), the desktop file to `~/.config/autostart/`. `systemctl --user restart fiber-outlet.service`. The service holds the ledger: check the journal shows `selling [...]` and no traceback, and that the old ledger opened (Task 1 migration).
- [ ] **Step 3: Checks on the Pi.**
  - `curl -s http://127.0.0.1:8751/api/operator` shows `"phase": "selling"`, 4 sockets, the node with 6 channels.
  - From the desktop: `curl -m 3 http://192.168.68.80:8751/` is refused.
  - The reply contains no token, no `fibt` invoice text, no `/ip4/` address.
  - `fiberquest-agent.service` and `fiber.service` are in the state they were in before.
- [ ] **Step 4: Start the screen** without a reboot: run the launcher in the Pi's desktop session. Ask Phill to confirm the display shows FiberFR full-screen. Check after 15 minutes that the display has not blanked; if it has, turn off idle blanking for the session and record how in the README.
- [ ] **Step 5: A paid run with Phill watching** (2 minutes on a working socket, 3 CKB testnet, mains only while he is present): the screen shows waiting, then paid, then a dial counting to zero, the activity lines, and today's total up by 3 CKB. Do not stop `fiber.service` to test the node-down state: the node is shared with FiberQuest. That state is checked only with the demo tool (Task 6).
- [ ] **Step 6: README:** add the operator screen to "What works", its port and the autostart to the build steps, and state what was and was not checked on hardware.
- [ ] **Step 7: Commit** `feat: FiberFR kiosk launcher, autostart and Pi config`
