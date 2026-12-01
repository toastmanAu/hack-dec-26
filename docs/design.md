# Design: Pay-per-use Outlet on Fiber

**Status:** design, written 1 Dec 2026, during the hackathon prep window. Build starts 4 Dec.
**Companion:** `spike-plan.md` (the weekend 5–6 Dec bring-up order).

This doc holds the decisions and rules. It is not the code. Build from this during the build period.

---

## 1. Product

Scan a QR code or tap an NFC tag at a socket or charger. Pay a few cents' worth of CKB over Fiber. Power comes on for the time you paid for, then switches off by itself.

- **Demo loads,** both switched by a **5 V relay module** driven from the Uno Q's GPIO (D4):
  - a 5 V USB phone charger: low voltage, **the primary demo**, no mains risk;
  - a 240 V AU socket for a lamp, fan or air purifier. See **section 4a, mains safety**, before building this part.
- **Pitch:** retrofit laundromats, café charging bars, shared tools and arcade cabinets with no card reader and no 30c + % fee.
- **Why Fiber:** payments are instant and tiny, at a price card rails can't serve. The payment itself is the proof.

## 2. Architecture

```
Customer phone (browser Fiber node / wallet)
      │ pays invoice, routed via hub (N100 node)
      ▼
Arduino Uno Q
 ├─ Linux (QRB2210, Debian)
 │   ├─ fnn v0.10.1 (aarch64 portable), RPC on 127.0.0.1 only
 │   └─ outlet service: checkout page + API, ledger (SQLite), settlement, reconcile
 └─ MCU (STM32U585)
     └─ owns the paid deadline; drives GPIO → 5 V relay module → load; LED matrix countdown
```

- **Liquidity:** the outlet's node needs **inbound** capacity. The hub opens and funds the channel *towards* the outlet. A brand-new channel can only send.
- **Product framing:** one gateway per site, many plugs. The demo uses one Uno Q per outlet.

## 3. Decisions log

| ID | Decision | Why |
|---|---|---|
| D1 | Once the MCU accepts an unlock, it runs the full paid period on its own. Nothing on the Linux side (crash, reboot, hang, heartbeat) can shorten it. | The customer must not lose paid time to our software failure. |
| D2 | Pricing is per session (minutes) for the demo. Per-kWh (needs an energy meter) is a roadmap item. | Simple to explain. |
| D3 | One Uno Q per outlet for the demo; pitch is one gateway per site. | Liquidity and ops cost scale per node. |
| D4 | **Output is a 5 V relay module + socket. No smart plug** (1 Dec). The smart-plug driver is out of scope (roadmap only). | Use the hardware on hand. Consequence: no second, independent off-timer, so the **MCU watchdog is now the only backstop** if `loop()` hangs. |
| H1 | **One open invoice per outlet.** Expiry is 2 min. A new checkout may cancel and replace an invoice abandoned for 30 s or more. It never replaces one fnn reports as `Received` or `Paid`. | Unpaid invoices otherwise let anyone book the outlet out for free. |
| M3 | **Serve nothing and restore nothing until NTP has synced.** | The Uno Q has no battery-backed RTC, and paid time is recorded in wall-clock seconds. |
| T1 | Paid time runs from the **moment of payment**, not from when power actually comes on. | One source of truth (the ledger's end time). A short device outage comes out of the session. Revisit if it feels unfair in testing. |

## 4. MCU timer rules (firmware)

Contract over the Uno Q Bridge RPC:

| Call | Result |
|---|---|
| `unlock(seconds)` | a code: 0 = ok, 1 = zero, 2 = too long, 3 = over total cap |
| `lock()` | operator action only; never sent by a failure path |
| `status()` | remaining seconds |

**Timer rules:**
- **Top-ups add time:** `remaining = remaining + seconds`. They never reset it.
- **Caps:** 4 h per unlock, 8 h total remaining.
  - A top-up that would pass the total is **refused, and nothing changes**. Never trim it, because trimming takes payment for undelivered time.
- **Store start + duration, compared with unsigned subtraction.** That stays correct through `millis()` wrapping every 49.7 days.
  - **Never** use a signed deadline compare. A stale deadline compared as `(int32_t)(deadline - now)` flips positive about 24.8 days later, and the outlet switches itself on unpaid.
- **Clear the session the moment it expires.** A finished session must never revive.

**Boot and hardware rules:**
- Boot drives the output OFF *before* enabling it as an output. Relay polarity is one constant, because many opto relay modules switch on when the pin is low.
- A full power loss leaves the output OFF. Restoring the time is the Linux side's job (see 5.3).
- **Relay module:** confirm it switches with 3.3 V logic (opto-isolated modules usually do; otherwise use a transistor stage) and set the active-high/low polarity constant to match it. Its coil runs from 5 V, not the MCU pin.
- **A hardware watchdog (STM32 IWDG, ~8 s) is required.** The rule that the MCU owns the deadline only holds while `loop()` runs. A watchdog reset re-runs setup, which drives OFF.
- RPC callbacks must not race `tick()`. Use the bridge's loop-context registration, or guard the shared state.

## 4a. Mains safety (240 V socket)

**Scope:** the demo unit is a personal build for our own use, which Phill confirms is permitted. **Selling kits, or installing them for other people, is a different matter:** that needs licensed installation and certified (RCM) equipment. Section 1's retrofit pitch must account for this in the go-to-market plan (for example, partner electricians, or a certified relay product). The demo is also fully provable on the 5 V USB load alone.

Build checklist for the 240 V side:
- a **relay rated ≥10 A / 250 VAC with real isolation spacing.** Many cheap blue relay boards have marginal creepage between the coil side and the contact side;
- the relay switches **Active**, with the load fused;
- supply from an **RCD-protected** circuit;
- **earth continuity** maintained to the socket;
- everything in a closed, **non-conductive enclosure** with cable strain relief and no exposed mains;
- the low-voltage side physically separated from the mains side;
- **bench testing with the USB load first**, connecting mains only after the timer and watchdog behaviour are proven.

The Uno Q, its USB and the relay's control pins must never be reachable from the mains side.

## 5. Outlet service rules (Linux)

Stdlib-only Python, because nothing gets installed on the board.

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
| `POST /api/checkout {product_id}` | invoice + QR. Errors: 400 unknown product, 409 busy or cap, 503 node down |
| `GET /api/session/<0x+64 hex>` | status + **server-computed** `remaining_s` |
| `GET /api/status` | the outlet's remaining time |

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
If a networked plug is ever added: its off-timer typically **resets** rather than extends, so the driver must compute `remaining + top-up` and apply the MCU's caps and codes. Measure remaining time on the plug's own clock only, treat any bad reply as a device error, and put the plug behind auth or on an isolated VLAN.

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

**Open before any internet exposure:**
- **TLS reverse proxy** (Caddy), with the service bound to 127.0.0.1. Without TLS, anyone on the network path can swap the invoice.
- Run the service as a dedicated user with a 0600 env file.
- **Check the Bridge router socket's permissions.** Any local process that can reach it can call `unlock` or `lock`.

**Accepted residual risks:**
- **Someone can keep cancelling a customer's invoice** by re-checking out every 30 s. They can't take money or paid time. Fix: proof of physical presence, such as a code on the LED matrix (roadmap).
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

## 10. Verify on the board (unknowns)
- The fnn v0.10.1 aarch64 portable build runs on the Uno Q's Debian. Fallback: `cross` build on driveThree.
- The Bridge API names. On the MCU: loop-context `provide`. On Linux: the Python import path when running as a plain systemd service, versus App Lab.
- The `new_invoice` / `get_invoice` / `cancel_invoice` shapes against a live node. Integers travel as hex strings and params are `[ {...} ]`, per the RPC README.
- The STM32 watchdog API in the Uno Q (Zephyr) core.
- The relay module triggers reliably from 3.3 V logic, and its polarity matches the firmware constant.
- **The browser payer:** fiber-js WASM node with a passkey, routing phone → hub → outlet. This is the riskiest dependency; confirm before relying on it.

## 11. Eligibility notes
- Build in `~/hack-dec-26` **from 4 Dec**. A prototype written 1 Dec sits in `~/hack-dec-26-prework/` as reference and **must not be copied in**.
- Don't copy from `~/fiber-tap-pay` (a pre-existing spec) or `~/fiber-hack` (an earlier hackathon entry).
- Ask the organisers before using fiber-js as a dependency.
- **The submission must state what is fully working versus mocked.**
