# Weekend Spike: Pay-per-use Outlet on Arduino Uno Q

**When:** Sat 5 – Sun 6 Dec 2026 (days 2–3 of the build period; the hackathon runs 4–18 Dec).
**Design:** all rules, decisions and the test list live in [`design.md`](design.md). Build from that.

**Goal:** prove the whole loop end to end, as early as possible:

> phone pays a Fiber invoice → `fnn` on the Uno Q sees it settle → the board's microcontroller (MCU) switches a 5 V USB charger on for N minutes → it switches off again by itself.

Stretch goal: the same relay driving a 240 V socket, built per design §4a (mains safety).

> **Eligibility:** write all spike code in this repo (`~/hack-dec-26`) **after 4 Dec**. Do not copy code from
> `~/fiber-tap-pay` (a pre-existing spec) or `~/fiber-hack` (an earlier hackathon entry). The rules say
> "Pre-existing or repurposed projects are not eligible." Reading them for reference is fine. If you want to
> use `fiber-js` as a dependency, check with the organisers first: Build on CKB Telegram,
> https://t.me/+FpFa74ubID4xNzg0

---

## Before Saturday (do on Tue–Fri)

| # | Item | Why |
|---|---|---|
| P1 | **No smart plug (D4).** Check the 5 V relay module: does it trigger from 3.3 V, is it active-high or low, what are its contact ratings? Line up an electrician for the 240 V enclosure (design §4a) | The relay module is the only output |
| P2 | 3.3 V-logic relay module **or** a logic-level MOSFET board, plus a USB-A breakout and a USB charger brick | The low-voltage 5 V demo load |
| P3 | Flash the Uno Q with the current Arduino image, and set up SSH keys + NTP | Invoice expiry depends on the clock being correct |
| P4 | Get testnet CKB from https://faucet.nervos.org/ into a driveThree wallet (for funding channels) | Channels need on-chain capacity |
| P5 | Skim `fiber-hackathon-docs` and the Fiber interactive tutorials; note the RPC names and params for **fnn v0.10.1** | The RPC method names below must be checked against v0.10.1 |
| P6 | Confirm the N100 Fiber node (.91:8226) is up and has testnet liquidity | It acts as hub and test payer |

---

## Saturday morning: S1 + S2 (node and liquidity)

### S1: `fnn` running on the Uno Q
1. `uname -m` should print `aarch64`. Check free RAM and disk.
2. Download `fnn_v0.10.1-aarch64-linux-portable.tar.gz` from the GitHub release and **check its sha256**.
3. Write a testnet config:
   - `rpc_url` = Shannon (192.168.68.115) or a public testnet RPC
   - Fiber P2P listen port, e.g. 8228
   - **Bind the RPC to 127.0.0.1 only**
4. Put the key password in an environment variable. It must never go in git.
5. Write a systemd unit with `Restart=on-failure`.

**Done when:** `node_info` answers over localhost and the node survives a reboot.
**Kill switch:** if the portable build fails to start (for example a glibc mismatch), build `fnn` on driveThree with `cross` for `aarch64-unknown-linux-gnu`. Allow at most 1 h for this.

### S2: Liquidity, so the Uno Q can *receive*
- A brand-new channel can only send. The Uno Q needs **inbound** capacity, so the **N100 opens and funds the channel towards the Uno Q**, not the other way round.
1. On the N100: `connect_peer` to the Uno Q, then `open_channel` with a small amount (a few hundred testnet CKB is plenty).
2. Wait for `list_channels` to show the channel as ready.
3. On the Uno Q: `new_invoice` for 1 CKB in `Fibt`. On the N100, pay it.
4. **Check the channel balances moved, not just the payment status.** A payment can report Success without going through the channel you meant it to.

**Done when:** the channel balance on the Uno Q goes up by exactly the invoice amount.

---

## Saturday afternoon: S3 + S4 (hardware and glue)

### S3: MCU firmware (STM32 side of the Uno Q)
The MCU exposes functions over Arduino's link between the two chips:
- `unlock(seconds)` turns the output ON and sets a deadline (**the MCU owns the timer**)
- `lock()` turns the output OFF immediately
- `status()` returns `{on, seconds_left}`

Rules:
- **The output pin defaults to OFF** on reset, boot and brown-out.
- The deadline lives on the MCU, so a crash or hang on the Linux side **cannot** leave the load on past the paid time.
- **Once `unlock` is accepted, the MCU honours it alone (D1, decided).** Nothing on the Linux side (heartbeat, crash, reboot, a wedged `fnn`) can shorten or cancel paid time. The output depends only on the MCU's own clock and deadline.
  - Only an explicit `lock()` turns the output off early. The Linux side sends that only for operator actions, never on its own failure path.
  - Repeated `unlock` calls *extend* the deadline (`deadline = max(now, deadline) + seconds`), so a customer topping up adds time rather than resetting it.
  - Cap any single `unlock` at a maximum (e.g. 4 h), so a bug can't grant days.
- The LED matrix shows a countdown (minutes left), or an idle pattern when nothing is paid for.
- **Complete power loss is a different case:** the relay drops OFF and the deadline in RAM is lost. On boot the output stays OFF. Recovering the time is the Linux side's job: it re-sends `unlock(remaining)` from the SQLite payment records (paid_at + minutes − now). It does that once, after boot, and only if time remains.

**Done when:**
1. `unlock(30)` switches the charger ON, and it is OFF at 30 s.
2. `systemctl stop` of the glue service mid-session still ends at the deadline: no earlier, no later.
3. Killing `fnn` and rebooting the Linux side mid-session (if the MCU stays powered) still ends at the deadline.
4. `unlock(30)` then `unlock(30)` 10 s later runs for 60 s in total.
5. A power-cycle comes back up OFF. The Linux side then restores the remaining time from SQLite.

### S4: Glue service (Linux side, on the Uno Q)
A small service (Node or Python):
- `POST /checkout {product}`
  1. look up the price and minutes from a product table
  2. call `new_invoice(amount, Fibt, expiry ≈ 10 min, description)`
  3. return the invoice string and a QR code
- **Settlement watcher:** poll `get_invoice(payment_hash)` (or subscribe, if v0.10.1 supports it). When the invoice is Paid, call `unlock(minutes × 60)`.
- **Each payment_hash unlocks once:** record it in SQLite *before* calling `unlock`, so a restart can't replay it.
- Serve a minimal checkout page that a static QR or NFC sticker points to: product → invoice QR → countdown.

**Done when:** paying the invoice from the N100 command line makes the charger turn on, and it turns off at the end of the paid minutes.

---

## Sunday morning: S5 (a real customer paying)

**This is the riskiest step for the whole hackathon. Limit it to 3 hours.**
- A phone-browser Fiber node (fiber-js WASM, with a passkey or local key) is funded by a channel to the N100. It pays the Uno Q's invoice, routed **phone → N100 → Uno Q**.
- Measure the time from tapping Pay to the relay switching. It needs to be under about 3 s for a good video.

**Done when:** the phone alone pays and the charger switches on.
**Fallback if it isn't working by 3 h:** use a "demo payer" page backed by a node on driveThree. Mark it as **simulated** in the submission (the rules require you to say what is mocked), and revisit it in week 2.

---

## Sunday afternoon: S6 + S7 (240 V, safely)

### S6: Watchdog, then the 240 V socket
- First, the MCU **watchdog** (design §4). With no smart plug (D4), it is the only backstop if `loop()` hangs.
  **Done when:** a deliberate hang in `loop()` resets the MCU and the output comes back OFF.
- Then the 240 V socket, only as built or inspected per design §4a. Prove the whole sequence on the USB load before connecting mains.
  **Done when:** paying for 2 minutes turns the lamp on for 2 minutes, and it switches off at the deadline.

### S7: Record and write it down
- Record a raw 60 s clip of the phone paying and the device switching. This is a draft of the final demo video.
- Write `docs/spike-findings.md`:
  - latencies
  - what broke
  - the exact `fnn` config used
  - liquidity numbers
  - the go/no-go call for each step

---

## Go / no-go summary

| Step | Go means | If no-go |
|---|---|---|
| S1 | fnn running on the Uno Q | Cross-compile; worst case, run fnn on the N100 and the Uno Q does GPIO only |
| S2 | Inbound payment moves the balance | Debug liquidity before going any further |
| S3 | Deadline on the MCU survives a Linux crash | Not optional. It is the safety story |
| S4 | Paid invoice → output on | Core loop |
| S5 | A phone pays unaided | Demo-payer fallback, marked as simulated |
| S6 | Watchdog proven; then the socket switches the lamp | Ship with the USB charger only; 240 V as a roadmap item |

## Decisions for you (Phill)

- **D1: DECIDED (1 Dec).** The MCU runs the full paid period once it has accepted an `unlock`, completely independent of the Linux side. No heartbeat affects the output. Safety comes from the MCU deadline, the per-unlock cap and the MCU watchdog, not from the Linux side staying alive.
- **D2:** pricing units for the demo: per minute, per session, or per kWh (needs S6 metering).
- **D3:** one Uno Q per machine for the demo, but pitch "one gateway per site, many plugs" for the product.

## Security baseline (for the spike too)
- The fnn RPC listens on localhost only. The checkout page never sees node keys.
- Keep channel capacity small. It is a hot wallet on an unattended device. Sweep earnings out regularly.
- `.env` and fnn key files go in `.gitignore` from the very first commit.
