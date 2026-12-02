# Design: Pay-per-use Outlet on Fiber

**Status:** design, written 1 Dec 2026, during the hackathon prep window. Build starts 4 Dec.
**Revised 2 Dec (D5):** split into a gateway (FiberQuest Pi + USB ESP32 dongle) and ESP32 plug units over ESP-NOW. The Uno Q is dropped.
**Companion:** `spike-plan.md` (the weekend 5–6 Dec bring-up order).

This doc holds the decisions and rules. It is not the code. Build from this during the build period.

---

## 1. Product

Scan a QR code or tap an NFC tag at a socket or charger. Pay a few cents' worth of CKB over Fiber. Power comes on for the time you paid for, then switches off by itself.

- **Demo loads,** both switched by a **5 V relay module** driven from a plug unit's ESP32 GPIO (D4, D5):
  - a 5 V USB phone charger: low voltage, **the primary demo**, no mains risk;
  - a 240 V AU socket for a lamp, fan or air purifier. See **section 4a, mains safety**, before building this part.
- **Pitch:** retrofit laundromats, café charging bars, shared tools and arcade cabinets with no card reader and no 30c + % fee.
- **Why Fiber:** payments are instant and tiny, at a price card rails can't serve. The payment itself is the proof.

## 2. Architecture

```
Customer phone (browser Fiber node / wallet)
      │ pays invoice, routed via hub (N100 node)
      ▼
Gateway: FiberQuest Pi (192.168.68.80, Ubuntu 24.04 aarch64)
 ├─ fnn v0.10.1 (upgraded from v0.9.0-rc7), biscuit-authed RPC
 ├─ outlet service: checkout page + API, ledger (SQLite), settlement, reconcile,
 │                  holds the per-plug HMAC keys
 └─ USB serial ─► gateway ESP32 (LilyGo USB dongle)
                   dumb USB-serial ⇄ ESP-NOW forwarder: no keys, no logic, fixed channel, WiFi off
                       │ ESP-NOW (radio)
                       ▼
Plug unit (one per socket): ESP32 + 5 V relay module + load, in its own enclosure
 └─ owns the paid deadline (D1); verifies every command (§4.1); drives relay; small display countdown
```

- **Liquidity:** the outlet's node needs **inbound** capacity. The hub opens and funds the channel *towards* the outlet. A brand-new channel can only send.
- **Product framing:** one gateway per site, many plugs. The demo now has this shape: one gateway and one or two plug units.
- **The Pi is shared with FiberQuest** (`fiberquest-agent.service` uses the same fnn). Upgrades and channel changes must not break it.

## 3. Decisions log

| ID | Decision | Why |
|---|---|---|
| D1 | Once the plug (formerly the MCU) accepts an unlock, it runs the full paid period on its own. Nothing on the Linux side (crash, reboot, hang, heartbeat) can shorten it. | The customer must not lose paid time to our software failure. |
| D2 | Pricing is per session (minutes) for the demo. Per-kWh (needs an energy meter) is a roadmap item. | Simple to explain. |
| D3 | ~~One Uno Q per outlet for the demo~~ **Superseded by D5:** one gateway, many plugs, in the demo as well as the pitch. | Liquidity and ops cost scale per node, not per plug. |
| D4 | **Output is a 5 V relay module + socket. No smart plug** (1 Dec). The smart-plug driver is out of scope (roadmap only). | Use the hardware on hand. Consequence: no second, independent off-timer, so the **plug's watchdog is the only backstop** if `loop()` hangs. |
| D5 | **Split gateway and plug (2 Dec).** fnn + outlet service run on the FiberQuest Pi. A USB ESP32 dongle forwards commands over ESP-NOW to ESP32 plug units, each of which owns its deadline. The Uno Q is dropped. | ESP32 plugs cost about $5 each, so the demo matches the pitch. fnn already runs on the Pi, which removes the S1 risk. Mains stays physically away from the node. Cost: the command link is now radio, so it must be authenticated (§4.1). |
| D7 | **Remote-testable demo (2 Dec):** anyone with a Fiber testnet wallet can pay through a public HTTPS page and watch the plug switch on a live camera. See §10a. | Judges are remote. Public exposure brings TLS, routing, abuse and mains-safety constraints. |
| D6 | **HMAC keys live only in the Linux service. The gateway dongle is a dumb forwarder.** | One key store. Gateway firmware stays trivial, and the serial port alone authorises nothing: commands need the key. |
| H1 | **One open invoice per outlet.** Expiry is 2 min. A new checkout may cancel and replace an invoice abandoned for 30 s or more. It never replaces one fnn reports as `Received` or `Paid`. | Unpaid invoices otherwise let anyone book the outlet out for free. |
| M3 | **Serve nothing and restore nothing until NTP has synced.** | Assume the gateway has no battery-backed RTC (check whether this Pi has one), and paid time is recorded in wall-clock seconds. |
| T1 | Paid time runs from the **moment of payment**, not from when power actually comes on. | One source of truth (the ledger's end time). A short device outage comes out of the session. Revisit if it feels unfair in testing. |

## 4. Plug timer rules (plug ESP32 firmware)

Contract, carried over ESP-NOW and authenticated per §4.1:

| Call | Result |
|---|---|
| `unlock(seconds)` | a code: 0 = ok, 1 = zero, 2 = too long, 3 = over total cap, 4 = bad auth / stale nonce |
| `lock()` | operator action only; never sent by a failure path |
| `status()` | remaining seconds |

### 4.1 Radio link authentication (new with D5)

Anyone in radio range with an ESP32 can sniff and inject ESP-NOW frames. Unauthenticated, that allows:
- **replaying `unlock`** → free power;
- **spoofing `lock()`** → a customer loses paid time, breaking D1;
- **spoofing a `status()` reply** → reconcile thinks the plug has the time, and a paid customer gets nothing.

ESP-NOW's built-in encryption (PMK/LMK) is not relied on: its encrypted peer count is small, and its replay protection is not something to trust. Instead, use a challenge–response:

```
service → plug : HELLO(plug_id)
plug    → service : NONCE(plug_id, n)                  n = 16 random bytes (esp_random), held in RAM
service → plug : CMD(plug_id, op, arg, n, tag)         tag = HMAC-SHA256(K_plug, plug_id‖op‖arg‖n), truncated to 16 B
plug    → service : RESULT(plug_id, code, remaining, n, tag')
                                                       tag' = HMAC(K_plug, "R"‖plug_id‖code‖remaining‖n)
```

Rules:
- **A nonce is single-use.** The plug discards it on the first CMD, valid or not, and on a timeout of about 5 s. This blocks replay **and** makes the additive `unlock` exactly-once, even if the radio delivers a frame twice.
- **Only one outstanding nonce per plug.** A new HELLO replaces the old one.
- **The service verifies `tag'`, compared in constant time,** before trusting any `remaining`. An unverifiable reply is a **device error** (ambiguous), never a success. Reconcile already handles ambiguity (§5.3).
- `K_plug` is 32 random bytes per plug. It is stored in the plug's NVS and in the service's 0600 env/key file. It **never goes in git**, and it never passes through the gateway dongle.
- Frame layout: fixed-size binary with a version byte. The ESP-NOW payload limit is 250 bytes, which is ample.
- **Residual:** jamming the radio can stop a top-up from arriving. It cannot cut short time already granted (D1), and reconcile delivers once the link returns.

**Timer rules:**
- **Top-ups add time:** `remaining = remaining + seconds`. They never reset it.
- **Caps:** 4 h per unlock, 8 h total remaining.
  - A top-up that would pass the total is **refused, and nothing changes**. Never trim it, because trimming takes payment for undelivered time.
- **Use the 64-bit `esp_timer_get_time()` (µs) as the clock**, not 32-bit `millis()`. Still store start + duration and compare with unsigned subtraction.
  - If `millis()` is ever used, it wraps every 49.7 days. **Never** use a signed deadline compare: a stale deadline compared as `(int32_t)(deadline - now)` flips positive about 24.8 days later, and the outlet switches itself on unpaid.
- **Clear the session the moment it expires.** A finished session must never revive.

**Boot and hardware rules:**
- Boot drives the output OFF *before* enabling it as an output. Relay polarity is one constant, because many opto relay modules switch on when the pin is low.
- **Relay pin choice:** never use ESP32 strapping pins (GPIO 0, 2, 5, 12, 15), UART0 (1, 3) or flash pins (6–11). Some of them pulse or float during boot and would click the relay on. Use a quiet pin such as GPIO 4 or one in 16–33 (classic ESP32), and **scope it through a reset** to confirm there's no glitch. If the module is active-low, add a pull-up so it is OFF while the pin floats.
- A full power loss leaves the output OFF. Restoring the time is the Linux side's job (see 5.3).
- **Relay module:** confirm it switches with 3.3 V logic (opto-isolated modules usually do; otherwise use a transistor stage) and set the active-high/low polarity constant to match it. Its coil runs from 5 V, not the GPIO pin.
- **A watchdog is required:** the ESP32 task watchdog (TWDT) subscribed to the main loop task, about 8 s, with panic-reset. The rule that the plug owns the deadline only holds while `loop()` runs. A watchdog reset re-runs setup, which drives OFF.
- ESP-NOW receive callbacks run in the WiFi task. **They must not touch timer state.** Copy the frame into a queue and handle it in `loop()`, which also owns `tick()`.

## 4a. Mains safety (240 V socket)

**Scope:** the demo unit is a personal build for our own use, which Phill confirms is permitted. **Selling kits, or installing them for other people, is a different matter:** that needs licensed installation and certified (RCM) equipment. That's a post-hackathon problem (roadmap), not in scope for the build. The demo is also fully provable on the 5 V USB load alone.

Build checklist for the 240 V side:
- a **relay rated ≥10 A / 250 VAC with real isolation spacing.** Many cheap blue relay boards have marginal creepage between the coil side and the contact side;
- the relay switches **Active**, with the load fused;
- supply from an **RCD-protected** circuit;
- **earth continuity** maintained to the socket;
- everything in a closed, **non-conductive enclosure** with cable strain relief and no exposed mains;
- the low-voltage side physically separated from the mains side;
- the plug unit's 5 V supply is an **RCM-certified USB adaptor**, not a bare PCB module (e.g. Hi-Link) wired into the box;
- **bench testing with the USB load first**, connecting mains only after the timer and watchdog behaviour are proven.

The plug's ESP32, its USB port and the relay's control pins must never be reachable from the mains side. The gateway (Pi + dongle) is never in a mains enclosure.

## 5. Outlet service rules (Linux)

Stdlib-only Python (the Pi is shared with FiberQuest, so keep its environment clean). The serial port to the gateway dongle is driven with `termios`/`os`, not pyserial. HMAC uses `hmac` + `hashlib`, with `hmac.compare_digest` for checks.

"Device" below means **one plug, reached through the dongle and authenticated per §4.1**. The ledger, checkout lock, open-invoice slot and caps are all **per plug** (`plug_id`).

### 5.1 Ledger (SQLite, WAL, `synchronous=FULL`)

Session lifecycle:
```
pending -> claimed -> unlocked   (device confirmed it has the time)
                   -> failed     (device definitely refused: manual refund)
pending -> expired               (never paid / cancelled / replaced)
```
- **The claim is committed before anything is sent to the device.** It also fixes the session's wall-clock end: `ends_at = max(now, paid_until) + seconds`, chained after earlier sessions.
- `paid_until` = the latest `ends_at` over claimed and unlocked sessions. That is what the device *should* have.
- The claim is atomic (`BEGIN IMMEDIATE`, and only updates rows still `pending`). A second claim of the same payment loses.
- The shared connection serialises **all** statements, reads included, under one re-entrant lock.

### 5.2 Checkout

Under **one lock** across check → create invoice → record (so parallel requests can't all pass the check):
1. **Free the open slot** (H1):
   - ask fnn for the status of any pending invoice;
   - `Expired` or `Cancelled` → mark expired;
   - `Received` or `Paid` → refuse as busy;
   - `Open` and younger than 30 s → refuse as busy;
   - otherwise → `cancel_invoice` (fnn only allows this while it's Open), then mark expired.
2. **Cap check:** running time + this product must stay ≤ 8 h. Running time = **max(ledger remaining, device's reported remaining)**, because the device owns the deadline and the wall clock may have jumped.
3. `new_invoice`: amount in shannons as hex, currency `Fibt`, a description, 120 s expiry. fnn generates the preimage.
   - **Private last hop (2 Dec finding):** the Pi's channels are private, so payers can't find a path ("PathFind error: no path found"). Payer-side `hop_hints` work, but fnn only accepts them if the invoice has **`allow_trampoline_routing: true`** ("invoice does not support hop hints" otherwise). The hints are **not** carried in the invoice, so only payers we control can supply them. For arbitrary/remote payers, the Pi needs a **public** inbound channel (§10a).
4. Take the record's timestamps **after** the RPC returns, so the local expiry is never earlier than fnn's.

### 5.3 Settlement and reconcile

**Settle pass (every 1 s)**, for each pending invoice:
- `Paid` → claim it;
- `Expired` or `Cancelled` → mark expired;
- an RPC error → skip this invoice only. If it's more than a day past expiry, fnn has lost it, so mark it expired.

Malformed replies are caught per invoice, so one bad invoice never stalls the rest. An invoice paid after its local expiry still counts, because **fnn is the final word on payment**.

**Reconcile: top the device up to what the ledger says it's owed.**
```
have    = device.status()           (unreachable -> retry later)
owed    = max(0, paid_until - now)
deficit = owed - have
while deficit > 3 s tolerance:
    send unlock(min(ceil(deficit), 4 h))
    device error  -> stop, keep claims open (ambiguous; next pass re-reads `have`)
    refusal 1/2/3 -> mark claims failed, log PAID BUT NOT DELIVERED
mark claims unlocked
```
This one rule covers every case:

| Situation | What reconcile does |
|---|---|
| New payment | sends its time |
| Device error after the unlock actually applied | next pass sees the time is there; **no double grant** |
| Device offline at payment time | delivers when it returns, minus the outage (T1) |
| Power cut | restores the remaining time, in ≤ 4 h chunks |
| Crash after claim, before send, earlier session still running | sends just the missing top-up |
| Only Linux restarted | sends nothing |
| Clean boot, empty ledger | sends nothing and logs nothing (`owed` clamped to ≥ 0) |

It runs every pass while claims are open, and at boot (forced, retried with backoff until the device answers).

### 5.4 Boot order

1. Wait for NTP sync (M3). A dev-only override skips this.
2. Open the ledger.
3. Run the forced reconcile, retrying until the device answers.
4. Start the settle loop and the HTTP server.

## 6. HTTP API and customer page

| Route | Purpose |
|---|---|
| `GET /` (+ `/app.js`, `/qrcode.min.js`) | page; **fixed static map**, no path handling at all |
| `GET /api/products` | product list |
| `POST /api/checkout {plug_id, product_id}` | invoice + QR. Errors: 400 unknown plug or product, 409 busy or cap, 503 node or plug link down |
| `GET /api/session/<0x+64 hex>` | status + **server-computed** `remaining_s` |
| `GET /api/status/<plug_id>` | that plug's remaining time |

`plug_id` comes from the per-plug QR/NFC sticker (`/?plug=p1`). It is checked against the service's own plug table (a short fixed pattern), never used as a path or key directly.

**Hardening:**
- 10 s socket timeout and at most 32 handler threads; connections over the limit are closed immediately. Defends against slowloris and idle-connection exhaustion.
- 1 KB body cap. JSON must be an object with a string `product_id`.
- Headers:
  - CSP `default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:`
  - `nosniff`, `no-referrer`, `no-store`
  - a generic `Server:` header
- **The QR library is served locally with an SRI hash.** The outlet must work on a LAN with no internet, and the invoice text shows even if QR drawing fails.
- **Every string goes into the DOM via `textContent`**, never `innerHTML`.
- **Polling never gives up while pending** (backoff up to 10 s). The phone may switch networks mid-payment.
- **The countdown uses the server's remaining time**, re-synced about every 15 s. A wrong phone clock can't skew it.
- **On failure the page shows a reference for staff.** It must not promise a refund that has no mechanism behind it.

**Outbound requests (to fnn)** ignore proxy environment variables and never follow redirects, so the fnn bearer token only goes to the configured URL.

## 7. Smart-plug driver (roadmap only, out of scope per D4)
If a networked plug is ever added: its off-timer typically **resets** rather than extends, so the driver must compute `remaining + top-up` and apply the plug's caps and codes. Measure remaining time on the plug's own clock only, treat any bad reply as a device error, and put the plug behind auth or on an isolated VLAN.

## 8. Threat model (from the 1 Dec security review)

**Holds by design:**
- Nobody gets power without fnn saying `Paid`:
  - no API route unlocks anything;
  - payment hashes and session lengths come only from fnn and the server's own product table;
  - session hashes are checked against a strict pattern.

**Mitigated:**

| Threat | Mitigation |
|---|---|
| Free lockout via unpaid invoices | H1 one-open-invoice policy |
| Slowloris / idle connections | socket timeout + thread cap |
| Parallel-checkout race past the caps | one checkout lock |
| Lost or doubled time on device errors, crashes, power cuts | reconcile (5.3) |
| Stale clock after power loss | NTP gate; device-reported time wins at checkout |
| Page breaks offline / network blip strands the customer | local QR library; polling that never gives up |
| Bearer token leaking via proxy or redirect | no-proxy, no-redirect requests |
| Replayed `unlock` over the air (free power) | §4.1 single-use plug nonce + HMAC |
| Spoofed `lock()` over the air (customer loses paid time) | §4.1: `lock` is authenticated like `unlock` |
| Spoofed `status()` reply (paid customer under-delivered) | §4.1 reply tag bound to the request nonce; unverifiable = device error |
| Radio duplicate double-grants an additive `unlock` | nonce consumed on first use |

**Open before any internet exposure:**
- **TLS reverse proxy** (Caddy), with the service bound to 127.0.0.1. Without TLS, anyone on the network path can swap the invoice.
- Run the service as a dedicated user with a 0600 env file.
- **The Pi's fnn RPC currently listens on `0.0.0.0:8227`** (biscuit-authed, used by FiberQuest). The outlet service talks to it over 127.0.0.1. Decide whether FiberQuest needs LAN access; if not, bind it to localhost.
- **The HMAC key file is 0600 and owned by the service user.** The dongle's serial device is reachable only by that user (udev rule), although the keys, not the port, are what authorise commands.

**Accepted residual risks:**
- **Radio jamming** delays top-ups and restores. It cannot shorten granted time (D1). Reconcile delivers once the link returns, minus the outage (T1).
- **A stolen plug gives up its key** (NVS is not flash-encrypted in the demo). That only affects that plug. Roadmap: flash encryption plus per-plug key rotation.
- **Someone can keep cancelling a customer's invoice** by re-checking out every 30 s. They can't take money or paid time. Fix: proof of physical presence, such as a code on the plug's display (roadmap).
- **fnn is fully trusted.** The paid amount isn't re-checked against the price.
- The ledger isn't pruned yet.

## 9. Test plan (write these first, then implement)

**Firmware timer (host-compiled):**
1. Boots off.
2. Runs exactly the paid time: on at deadline − 1 ms, off at the deadline.
3. A top-up extends rather than resets.
4. A fresh unlock after expiry starts from now.
5. Rejects zero and oversize unlocks; a rejected call never switches on.
6. A top-up past the total cap is refused **with the existing time unchanged**.
7. Survives the `millis()` wrap.
8. **An expired session stays off inside the 10 s just after `millis()` wraps.** A coarse sweep misses this window.
9. `lock()` stops immediately.
10. The relay pin shows no glitch through reset or brown-out (scope test, on the real board).

**Radio link auth (host-compiled plug logic + Python service, shared test vectors):**
- A valid CMD is accepted exactly once. **The same frame sent again is rejected (code 4) and changes nothing.**
- A wrong tag, wrong `plug_id`, stale nonce, or a nonce after its timeout → rejected, nothing changes.
- A new HELLO invalidates the previous nonce.
- An **unauthenticated `lock()` does not stop a session.**
- The service treats a RESULT with a bad tag as a device error, never as success. **Reconcile then neither double-grants nor marks the session `unlocked`.**
- Python and C produce identical tags for the same fixed vectors, so the two implementations can't drift apart.
- Mutation-probe: drop the nonce-consume line → the replay test goes red.

**Checkout:**
- A second checkout while one is open → busy.
- An invoice abandoned for 30 s is cancelled and replaced.
- `Received` (HTLC in flight) is never replaced.
- An invoice that is Paid but not yet settled is never replaced.
- Node down → `node_unavailable`.
- **8 parallel checkouts → exactly 1 invoice.**
- Cap counts running time.
- **Cap trusts the device when the ledger under-reports.**

**Settlement:**
- Unlocks exactly once.
- An unpaid invoice never unlocks.
- A top-up extends the time.
- A garbage fnn reply doesn't stall the batch.
- Expired → marked expired.
- An invoice fnn forgot about expires locally after a day.
- Paid after the local expiry → still delivered.
- A definite device refusal → `failed`.
- **Device down at payment → delivered later, minus the outage.**
- **Unlock applied but reported as an error → not double-granted.**

**Ledger:**
- A second claim of the same payment loses.
- A claim survives closing and reopening the database.
- Back-to-back claims chain their end times.

**Reconcile and boot:**
- A power cut restores the remaining time.
- A Linux-only restart sends nothing.
- More than 4 h is restored in chunks.
- Crash before a top-up was sent, while an earlier session runs → only the missing part is sent.
- Device not ready at boot → retries.
- Finished sessions aren't restored.
- An empty-ledger boot is silent.

**fnn client:**
- Amounts as hex, currency `Fibt`, no preimage sent.
- The bearer token is sent when configured.
- An RPC error raises.
- An unknown status raises.
- A malformed hash raises.
- A non-object reply raises.
- `cancel_invoice` is sent.

**HTTP:**
- Security headers present; the `Server:` header shows no version.
- Only mapped static paths are served (traversal attempts get 404).
- Nested or garbage JSON gets 400.
- Idle connections time out and free their slots.
- Connections over the thread cap are refused.
- **The shipped default timeout is finite.**

**Discipline (lessons from the prototype):**
- **Mutation-probe every guard:** break it and confirm the named test goes red. Three guards looked tested and weren't:
  - the wrap-around window (the sweep was too coarse);
  - double-claim (the normal loop skips it, so call `claim()` twice directly);
  - the default timeout (the test overrode it).
- **Test combined conditions,** for example a crash *while* an earlier session is running. That's where the review found every gap.
- **Run an end-to-end smoke test over real HTTP** against a fake fnn. It caught the empty-ledger bug that the unit tests missed.

## 10. Verify on the hardware (unknowns)
- ~~fnn upgrade on the Pi~~ **Done 2 Dec:** Pi and driveThree on v0.10.1. One interactive store migration (`20260618120000 → 20260925120000`). Pubkeys and channels unchanged. The N100 was unreachable and is not upgraded.
- The `new_invoice` / `get_invoice` / `cancel_invoice` shapes against a live node. Integers travel as hex strings and params are `[ {...} ]`, per the RPC README.
- The biscuit token the outlet service needs: which permissions does it need for invoice read/write/cancel?
- Which LilyGo dongle it is (chip, USB-CDC vs UART bridge), and that it enumerates stably on the Pi (`/dev/ttyACM*`, plus a udev symlink).
- ESP-NOW range and reliability from the dongle to a plug inside its (non-conductive) enclosure, next to a switching relay.
- The relay module triggers reliably from 3.3 V logic, and its polarity matches the firmware constant.
- **The browser payer:** fiber-js WASM node with a passkey, routing phone → hub → outlet. This is the riskiest dependency; confirm before relying on it.

## 10a. Remote demo (D7, 2 Dec)

**Goal:** someone on the other side of the world opens a link, pays the invoice from their own Fiber wallet, and watches the appliance switch on.

Four things must hold:

| Need | Approach | Notes |
|---|---|---|
| **Page reachable over HTTPS** | **Cloudflare Tunnel** (`cloudflared`) from the Pi to the outlet service on 127.0.0.1. No port forwarding. | This also closes the §8 "TLS before internet exposure" item. Only the page and `/api/*` go through the tunnel; **the fnn RPC never does.** |
| **Payment can route to the Pi** | The Pi's channels are all **private** and all with driveThree. A remote payer needs a path: remote node → public testnet graph → driveThree (or the Pi) → Pi. Give driveThree a **public V2 channel to a well-connected public testnet node**, or open one straight to the Pi. Check that invoices carry route hints for the private last hop, or make the last hop public. | v0.10 rule: new channels only open between v0.10 nodes. The existing Pi↔driveThree channels are **V1**: they work now, but V1 support goes away in the next major. Fine for the hackathon. |
| **They can see it happen** | A **live camera** pointed at the plug, embedded in the page (MJPEG from a Pi/USB camera through the same tunnel, or a YouTube/Cloudflare Stream live link). The page also shows the plug's **authenticated** remaining time. | The video is the proof for a remote judge. The countdown alone is just a number we print. |
| **They have a way to pay** | (a) **Real:** any Fiber testnet node or wallet with a route pays the BOLT-style invoice string / QR. (b) **Fallback:** a "demo payer" button backed by a driveThree node, **labelled as simulated** (§11). | Most judges won't have a funded testnet Fiber node. Document both paths in the submission. |

**Extra rules once it's public:**
- **Remote mains switching by strangers is not acceptable unattended.** Public mode drives only the **5 V USB load** (a USB lamp or fan on camera), or the 240 V lamp **only while Phill is present** (demo windows). Add an operator switch, `demo_mode on/off`, that makes checkout return 409 when off.
- **Short products** (1–2 min) and the existing 8 h cap.
- **Rate limits** on `POST /api/checkout` at Cloudflare (per IP). The H1 invoice-cancel griefing residual (§8) becomes a real risk in public. Rate limiting plus short demo windows is the mitigation for now.
- **Remote payers' nodes run default config (`announce_private_addr` off).** If they peer with a hub that relays private-address node announcements (driveThree and the Pi do: their own `192.168.68.x` announcements, plus a third-party `172.31.x` one), **their node bans our hub within a second of gossip sync** (see spike-plan, v0.10.1 gotchas). Before the remote demo: stop announcing LAN addresses on any public-facing node; give it a real public address or none; then test with a **fresh default-config node** connecting to it. If the stored third-party announcement still gets relayed, have remote payers peer with a public testnet hub instead of ours. Worth an upstream issue: an honest relay shouldn't be banned for gossip it can't filter.
- The fnn RPC stays on 127.0.0.1 (done on the Pi, 2 Dec). P2P 8228 doesn't need to be exposed: the Pi keeps outbound connections to its channel peers.

## 11. Eligibility notes
- Build in `~/hack-dec-26` **from 4 Dec**. A prototype written 1 Dec sits in `~/hack-dec-26-prework/` as reference and **must not be copied in**.
- Don't copy from `~/fiber-tap-pay` (a pre-existing spec) or `~/fiber-hack` (an earlier hackathon entry).
- Ask the organisers before using fiber-js as a dependency.
- **The submission must state what is fully working versus mocked.**
