# Weekend Spike: Pay-per-use Outlet (Pi gateway + ESP32 plugs)

**When:** Sat 5 – Sun 6 Dec 2026 (days 2–3 of the build period; the hackathon runs 4–18 Dec).
**Design:** all rules, decisions and the test list live in [`design.md`](design.md). Build from that.
**Revised 2 Dec (D5):** gateway = FiberQuest Pi (fnn + outlet service) + a USB ESP32 dongle; plug units = ESP32 + relay over ESP-NOW. The Uno Q is dropped.

**Goal:** prove the whole loop end to end, as early as possible:

> phone pays a Fiber invoice → `fnn` on the Pi sees it settle → the outlet service sends an authenticated `unlock` through the USB dongle over ESP-NOW → the plug ESP32 switches a 5 V USB charger on for N minutes → it switches off again by itself.

Stretch goal: the same plug design driving a 240 V socket, built per design §4a (mains safety).

> **Eligibility:** write all spike code in this repo (`~/hack-dec-26`) **after 4 Dec**. Do not copy code from
> `~/fiber-tap-pay` (a pre-existing spec) or `~/fiber-hack` (an earlier hackathon entry). The rules say
> "Pre-existing or repurposed projects are not eligible." Reading them for reference is fine. If you want to
> use `fiber-js` as a dependency, check with the organisers first: Build on CKB Telegram,
> https://t.me/+FpFa74ubID4xNzg0
> The Pi's existing fnn install and FiberQuest services are infrastructure we run on, not code we submit.

---

## Node state after the 2 Dec upgrade

- **Pi** (.80): fnn **v0.10.1**, pubkey `024508b9…`. User unit `fiber.service`. RPC now **127.0.0.1:8227** with a **new biscuit key** (token in `~/.fiber-testnet/RPC-BISCUIT-TOKEN.txt`, 0600). `store_sync_writes: true`. `fiber-dash` now works (its old token was mismatched).
  - 6 channels, all with driveThree, all **private and V1**: about 955 CKB inbound to the Pi. One (`0xa13393…`) is stuck in ShuttingDown.
  - Backup + rollback: `~/fnn-upgrade-20261202/backup-pre-v0.10.1.tgz`; old binary `bin/fnn.v0.9.0-rc7`.
- **driveThree** (.102): fnn **v0.10.1**, pubkey `03228fd9…`. User unit `fiber-dt.service`, RPC `0.0.0.0:8231`. Token re-minted (the old one expired 10 Oct) via `~/.fiber-dt/mint-biscuit-token.mjs` (run with `~/fiber-hack/node_modules/.bin/tsx`; 30-day expiry). Backup at `~/data/fnn-v0.10.1/`.
- **N100** (.91 is its **WiFi** address; wired is .112): fnn **v0.10.1** since 2 Dec, pubkey `0301ae73…` unchanged. User unit `fiber.service`, now running `~/fiber/bin/fnn` (the portable release, not the old source build). RPC 127.0.0.1:8226, no biscuit. **0 channels, 0 peers.**
  - v0.7.1 stores are too old for v0.10: run `fnn-migrate --dir <dir>/fiber --skip-confirm` from **v0.8.1** first, then the v0.10 interactive migration.
  - Removed a duplicate **system** `fiber.service` (disabled) and the user unit's `pkill -9 fnn; rm store/LOCK` pre-step: together they could have opened one store from two processes. Backup + original unit in `~/fnn-upgrade-20261202/`.
- **v0.10.1 gotchas found while opening N100 → driveThree (2 Dec):**
  - **Auto-accept must contribute ≥ 100 CKB.** `auto_accept_channel_ckb_funding_amount: 9900000000` (99 CKB, set 10 Sep) now fails with "funding amount should be ≥ 10000000000", and the opener hangs in `NegotiatingFunding` forever. Raised to 100 CKB on the Pi and driveThree. **This would have blocked the hub from opening a channel to the Pi (S2).**
  - **`announce_private_addr` must match across peers.** A node with it off (the default) scores every gossip NodeAnnouncement whose addresses are all private (e.g. `192.168.x`, AWS `172.31.x`) as a policy violation (25 points; 100 = ban, threshold hardcoded). A fresh node therefore **bans driveThree within ~1 s of gossip sync**: TCP stays up but Init never completes ("feature not found, waiting for peer to send Init message"). The N100 now sets it to `true`, like the Pi and driveThree. The reason only shows at `RUST_LOG=fnn::fiber::gossip=trace`.
- The upgrade needs a one-time interactive store migration: fnn prompts `Continue? [y/N]`, which systemd answers with EOF → restart loop. Run fnn once in the foreground and answer `y`, then start the unit.

## Pi as found before the upgrade (2 Dec, for reference)

- 192.168.68.80, Ubuntu 24.04.4 aarch64, glibc 2.39, 7.8 GiB RAM, 410 GB free on NVMe.
- **fnn v0.9.0-rc7**, run by the **user** systemd unit `fiber.service` via `~/.fiber-testnet/bin/fnn-wrapper.sh`.
  - Config `~/.fiber-testnet/data/config.yml`: P2P on `0.0.0.0:8228`, RPC on `0.0.0.0:8227` with a biscuit public key, testnet, CKB RPC `https://testnet.ckbapp.dev/`.
- Shared with `fiberquest-agent.service` (it uses this node). `fiber-dash.service` was in auto-restart just after the reboot. Check whether that's normal.

---

## Before Saturday (do on Tue–Fri)

| # | Item | Why |
|---|---|---|
| P1 | **No smart plug (D4).** Check the 5 V relay module: does it trigger from 3.3 V, is it active-high or low, what are its contact ratings? Then build the 240 V side to the checklist in design §4a | The relay module is the only output |
| P2 | **ESP32 dev boards for plugs** (1–2), the **LilyGo USB dongle** for the gateway (note its exact model and chip), a USB-A breakout and a USB charger brick | Plug units + low-voltage demo load |
| P3 | ~~fnn upgrades~~ **Done 2 Dec** (Pi, driveThree, N100 all v0.10.1). The N100 has no channels: give it a V2 channel to driveThree/Pi if it's still wanted as hub/test payer | v0.10 V2 messaging: new channels need v0.10 on both ends |
| P4 | Get testnet CKB from https://faucet.nervos.org/ into a driveThree wallet (for funding channels) | Channels need on-chain capacity |
| P5 | Skim `fiber-hackathon-docs` and the Fiber interactive tutorials; note the RPC names and params for **fnn v0.10.1** | The RPC method names below must be checked against v0.10.1 |
| P6 | Confirm the N100 Fiber node (.91:8226) is up and has testnet liquidity | It acts as hub and test payer |
| P7 | Check whether the Pi has a battery-backed RTC, and that NTP is syncing (`timedatectl`) | M3: paid time is wall-clock |
| P8 | **Remote demo prep (D7):** a Cloudflare account/zone for the tunnel; a USB camera for the Pi; pick a public, well-connected testnet Fiber node to open a public V2 channel with; ask the organisers what judges are expected to pay with | Judges are remote (design §10a) |

---

## Saturday morning: S1 + S2 (node and liquidity)

### S1: fnn v0.10.1 on the Pi — **DONE 2 Dec** (kept for the record / the N100)
FiberQuest also depends on this node, so treat it as a careful upgrade.
1. Note the current state: `node_info`, `list_channels` (save the output), the node pubkey.
2. `systemctl --user stop fiber.service`, then **back up `~/.fiber-testnet/fiber` and the config** (tar with the date in the name).
3. Download `fnn_v0.10.1-aarch64-linux-portable.tar.gz` from the GitHub release and **check its sha256**. Keep the old binary as `fnn.v0.9.0-rc7`.
4. If the release notes call for it, run the store migration (`fnn-migrate`) on the backed-up copy first.
5. Apply any config key changes, start the unit, and compare `node_info` and `list_channels` with step 1: **same pubkey, same channels.**
6. Check that FiberQuest still works (`fiberquest-agent` logs).
7. The key password stays in an environment variable. It must never go in git.

**Done when:** `node_info` reports v0.10.1, the channels are intact, FiberQuest is happy, and the node survives a reboot.
**Rollback:** stop, restore the tarball and the old binary, start.

### S2: Liquidity, so the Pi can *receive*
- A brand-new channel can only send. The outlet needs **inbound** capacity, so the **N100 opens and funds the channel towards the Pi**, not the other way round. First check whether an existing channel from FiberQuest already gives enough inbound.
1. On the N100: `connect_peer` to the Pi, then `open_channel` with a small amount (a few hundred testnet CKB is plenty).
2. Wait for `list_channels` to show the channel as ready.
3. On the Pi: `new_invoice` for 1 CKB in `Fibt`. On the N100, pay it.
4. **Check the channel balances moved, not just the payment status.** A payment can report Success without going through the channel you meant it to. The Pi has more than one channel, so this matters here.

**Done when:** the right channel's balance on the Pi goes up by exactly the invoice amount.

**Result 2 Dec: DONE (N100 → driveThree → Pi).** A 1 CKB invoice paid in 0.56 s with a 0.001 CKB fee. Pi channel `0x9fcb0f62…` local 401 → 402. The N100 channel went 9900 → 9898.999. No other Pi channel moved. The recipe for a private last hop:
- invoice with `allow_trampoline_routing: true`;
- the payer sends `hop_hints: [{pubkey: driveThree, channel_outpoint: <driveThree→Pi private channel>, fee_rate: "0x3e8", tlc_expiry_delta: "0xdbba00"}]` (driveThree's own values for that channel);
- the hint's `pubkey` is the **forwarding** node (the outbound side of the private channel), not the recipient.

**Public inbound for the Pi (2 Dec):** N100 → Pi public channel `0x209467a2…`, 10,000 CKB, funding tx `0x3ca53621…` (block 23,252,295). The Pi auto-accepted with 100 CKB, which confirms the auto-accept fix. A **plain** 1 CKB invoice (no trampoline flag), paid from the N100 with no hints, succeeded in 0.55 s, fee 0, Pi local 0 → 1 on that channel only.
- Caveat: that was a **direct** (one-hop) payment. A true remote test needs a payer that isn't the Pi's channel partner.
- The channel **does** appear in driveThree's gossip graph (a third party), so a public payer can find `… → N100 → Pi`. **Non-adjacent payer test: PASSED (2 Dec, 17:52).**
- A throwaway "stranger" fnn on driveThree (`~/data/fnn-stranger`, ports 8240/8241, fresh key, **stock v0.10.1 testnet config**) opened a public 500 CKB channel to the N100.
- It paid a **plain** 1 CKB Pi invoice with **no hints**: Success in 1.07 s, fee 0.001 CKB.
- Route stranger → N100 → Pi, proven by balances: stranger −1.001; N100 +1.001 on the stranger channel and −1.000 on the Pi channel (kept 0.001 as forwarding fee); Pi +1.000 on `0x209467a2…` only. The invoice is `Paid`.
- **Gossip lag: about 12 min** before the stranger's graph held the Pi's public channel. Until then: "no path found". **A judge's freshly started node needs time to sync before paying**; say so in the demo instructions, or offer the demo-payer fallback.
- **0 gossip bans** on the stock config, peered with the N100 and two public testnet nodes. The private-address ban risk (design §10a) didn't trigger on this path; it hit when a fresh node synced from driveThree. Keep remote payers pointed at the N100, not driveThree.

---

## Saturday afternoon: S3 + S4 (hardware and glue)

### S3a: Plug firmware (ESP32 plug unit)
The plug handles authenticated `unlock(seconds)`, `lock()` and `status()` (design §4, §4.1).

Rules:
- **The output pin defaults to OFF** on reset, boot and brown-out. Use a non-strapping pin (design §4) and scope it through a reset.
- The deadline lives on the plug, so nothing on the gateway (Pi crash, dongle unplugged, radio down) can leave the load on past the paid time, **or end it early** (D1).
  - Only an authenticated `lock()` turns the output off early. The service sends that only for operator actions, never on its own failure path.
  - Repeated `unlock` calls *extend* the deadline (`remaining += seconds`), so a top-up adds time rather than resetting it.
  - Caps: 4 h per unlock, 8 h total; over the total → refused, nothing changes.
- A small display shows a countdown (minutes left), or an idle pattern when nothing is paid for.
- **Complete power loss:** the relay drops OFF and the deadline in RAM is lost. On boot the output stays OFF. Recovering the time is the service's job (reconcile, design §5.3).

**Done when:**
1. `unlock(30)` switches the charger ON, and it is OFF at 30 s.
2. Stopping the outlet service mid-session still ends at the deadline: no earlier, no later.
3. **Unplugging the gateway dongle** mid-session still ends at the deadline.
4. `unlock(30)` then `unlock(30)` 10 s later runs for 60 s in total.
5. **A captured `unlock` frame, replayed, is rejected**, and a forged `lock()` does nothing.
6. A power-cycle comes back up OFF. The service then restores the remaining time from SQLite.

### S3b: Gateway dongle + radio link
- Dongle firmware: USB serial ⇄ ESP-NOW forwarder, fixed channel, WiFi STA off. No keys, no logic (D6).
- Framing on the serial side: length-prefixed binary, so partial reads can't merge frames.
- Pairing for the demo: plug MACs and per-plug keys are provisioned by hand (key into plug NVS over USB once; the same key into the service's 0600 key file).
- Add a udev rule so the dongle shows up as a stable `/dev/fiber-outlet-gw`, owned by the service user.

**Done when:** the service on the Pi completes HELLO → NONCE → CMD → RESULT with a plug across the room, with tags verified both ways. Note the round-trip time.

### S4: Outlet service (on the Pi)
A stdlib Python service (design §5, §6):
- `POST /api/checkout {plug_id, product_id}`: product table lookup → `new_invoice` → invoice string + QR.
- **Settlement:** poll `get_invoice(payment_hash)`. When it's Paid, claim it in SQLite **before** sending anything, then reconcile sends the authenticated `unlock` to that plug.
- Serve the minimal checkout page that a per-plug QR or NFC sticker points to (`/?plug=p1`): product → invoice QR → countdown.
- Runs as its own user systemd unit, separate from FiberQuest's services.

**Done when:** paying the invoice from the N100 command line makes the charger on the plug turn on, and it turns off at the end of the paid minutes.

---

## Week 2: S8 (remote demo, design §10a)
1. `cloudflared` tunnel → outlet service on 127.0.0.1; Cloudflare rate-limit rule on `POST /api/checkout`.
2. A public V2 channel from driveThree (or the Pi) to a public testnet node. Then **pay the Pi's invoice from a node that has no direct channel to us** and check the balance on the expected channel moved.
3. Live camera on the page; `demo_mode` operator switch; USB load only when unattended.

**Done when:** someone off our LAN (a phone on mobile data with its own wallet, or a friend overseas) pays, and the camera shows the load switching.

## Sunday morning: S5 (a real customer paying)

**This is the riskiest step for the whole hackathon. Limit it to 3 hours.**
- A phone-browser Fiber node (fiber-js WASM, with a passkey or local key) is funded by a channel to the N100. It pays the outlet's invoice, routed **phone → N100 → Pi**.
- Measure the time from tapping Pay to the relay switching (now including the ESP-NOW hop). It needs to be under about 3 s for a good video.

**Done when:** the phone alone pays and the charger switches on.
**Fallback if it isn't working by 3 h:** use a "demo payer" page backed by a node on driveThree. Mark it as **simulated** in the submission (the rules require you to say what is mocked), and revisit it in week 2.

---

## Sunday afternoon: S6 + S7 (watchdog, second plug, 240 V)

### S6: Watchdog, then a second plug, then the 240 V socket
- First, the plug's **task watchdog** (design §4). With no smart plug (D4), it is the only backstop if `loop()` hangs.
  **Done when:** a deliberate hang in `loop()` resets the plug and the output comes back OFF.
- Then a **second plug unit** with its own key: two sessions running at once, separately paid. This is the "one gateway, many plugs" shot for the video.
- Then the 240 V socket, only as built or inspected per design §4a, in its own plug unit. Prove the whole sequence on the USB load before connecting mains.
  **Done when:** paying for 2 minutes turns the lamp on for 2 minutes, and it switches off at the deadline.

### S7: Record and write it down
- Record a raw 60 s clip of the phone paying and the device switching. This is a draft of the final demo video.
- Write `docs/spike-findings.md`:
  - latencies (payment → settle → radio → relay)
  - what broke
  - the exact `fnn` config used and the upgrade notes
  - liquidity numbers
  - the go/no-go call for each step

---

## Go / no-go summary

| Step | Go means | If no-go |
|---|---|---|
| S1 | fnn v0.10.1 on the Pi, channels intact, FiberQuest fine | Roll back; stay on v0.9.0-rc7 if its invoice RPCs match, and note it |
| S2 | Inbound payment moves the right channel's balance | Debug liquidity before going any further |
| S3a | Deadline on the plug survives gateway failure; replay rejected | Not optional. It is the safety story |
| S3b | Authenticated round trip across the room | Shorter range / external antenna; worst case a wired UART link for the demo, noted |
| S4 | Paid invoice → plug output on | Core loop |
| S5 | A phone pays unaided | Demo-payer fallback, marked as simulated |
| S6 | Watchdog proven; two plugs; then the socket switches the lamp | Ship with the USB charger(s) only; 240 V as a roadmap item |
| S8 | An off-LAN payer switches the plug, seen on camera | Demo-payer button (simulated, labelled) + recorded video |

## Decisions for you (Phill)

- **D1: DECIDED (1 Dec).** The plug runs the full paid period once it has accepted an `unlock`, completely independent of the gateway. Safety comes from the plug deadline, the caps and the plug watchdog.
- **D5: DECIDED (2 Dec).** Gateway (FiberQuest Pi + USB ESP32 dongle) + ESP32 plugs over authenticated ESP-NOW.
- **D2:** pricing units for the demo: per minute, per session, or per kWh (needs metering).
- **Open:** does FiberQuest need the fnn RPC on the LAN (`0.0.0.0:8227`), or can it move to localhost?

## Security baseline (for the spike too)
- The outlet service talks to fnn on 127.0.0.1 with its own biscuit token. The checkout page never sees node keys.
- Plug HMAC keys: 32 random bytes each, 0600 key file on the Pi, plug NVS. **Never in git.**
- Keep channel capacity small. It is a hot wallet on an unattended device. Sweep earnings out regularly.
- `.env`, key files and fnn key files go in `.gitignore` from the very first commit.
