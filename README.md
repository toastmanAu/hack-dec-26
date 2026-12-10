# Pay-per-use outlet on Fiber

Scan a QR code at a power socket, pay a small amount of CKB over the
[Fiber Network](https://github.com/nervosnetwork/fiber), and the socket switches on for
the time you paid for. It switches itself off when the time runs out.

Built for the Fiber Network hackathon, 4–18 December 2026. Testnet only.

## How it works

```
Customer's Fiber wallet
      │ pays the invoice
      ▼
Gateway (Raspberry Pi)
 ├─ fnn            Fiber node, RPC on localhost only
 ├─ outlet service checkout page, ledger (SQLite), settlement, per-socket keys
 └─ USB ─► ESP32 dongle: a serial ⇄ ESP-NOW forwarder with no keys and no logic
                │ ESP-NOW radio
                ▼
Plug unit: ESP32 + relay board (4 sockets)
 └─ owns the paid deadline, verifies every command, drives the relays
```

1. The page asks the service for an invoice for one socket and one product (for example
   "30 seconds").
2. The customer pays it from any Fiber wallet.
3. The service polls its own Fiber node. When the node reports the invoice paid, the
   service records the claim in its ledger and sends a signed unlock to the plug.
4. The plug checks the signature, switches the relay on and counts down on its own.

Design rules worth knowing:

- **No HTTP route switches power.** The page can only create an invoice. Power follows
  the gateway's own Fiber node reporting it paid.
- **The plug owns the deadline.** Once it accepts an unlock, nothing on the gateway
  (crash, reboot, lost radio) can shorten the paid time.
- **Every radio command is authenticated** with HMAC-SHA256 over a fresh nonce from the
  plug, using a key per socket. Keys live only on the gateway and in the plug firmware;
  the dongle never sees them.
- **Reconcile has one rule:** top each socket up to what the ledger says it is owed.
  That covers new payments, lost replies, plug power cuts and service restarts.
- **Limits:** 4 hours per unlock, 8 hours in total per socket. A refused command changes
  nothing.

The full design, threat model and test plan are in [`docs/design.md`](docs/design.md).
The radio and serial formats are in [`docs/protocol.md`](docs/protocol.md).

## What works and what does not

Checked on real hardware on 8 to 10 December 2026.

**Working**

- End to end on CKB testnet: an invoice created on the gateway, paid from a second Fiber
  node, switches a socket on about 2.5 seconds after payment and off when the time ends.
- Sockets 1 to 3 of the relay board: unlock, top-up, expiry, lock and the refusal cases.
- 240 V loads: a paid session lit a 28 W LED lamp on socket 1, and a paid two-minute
  session powered a USB charger on socket 2 and switched it off on time.
- The customer page: choose a time, QR code and copyable invoice, live countdown,
  "buy more time".
- The service running unprivileged under systemd on the Pi, with a ledger that survives
  restarts.
- **FiberFR, the operator screen:** a full-screen, read-only view on the Pi's 7-inch
  display with a countdown dial per socket, recent activity, today's takings, a plug
  radio light and the Fiber node's channels. It starts at login and is reachable only
  from the Pi itself. Checked on the Pi against the live ledger and node; checked in a
  desktop browser with canned data for the starting, empty, node-down and
  service-stopped states.
- Automated tests: 326 service tests and four C suites for the firmware core (230 checks).

**Not working or not done yet**

- **Socket 4 is permanently on: faulty relay.** With its timer at zero the socket stays
  live, and commanding it on for five seconds produced no click and no change. It is
  left out of the sockets for sale, and nothing in the software can switch it off.
- **A relay stayed closed after the paid time ended.** On the lamp test,
  socket 1 kept the lamp powered for about two minutes after the firmware had switched
  its pin off, and released on the next switching cycle. The likely cause is the relay
  contacts sticking on the LED lamp's switch-on surge; this is not confirmed. Socket 2
  released cleanly with the charger. The firmware cannot detect a stuck relay.
- **Mains noise breaks the radio link.** With the board's 240 V input connected, about a
  third of radio exchanges get no answer and checkouts are refused. With it disconnected
  none are lost. On the charger run the socket switched on 5 seconds after payment
  instead of well under one.
- **Paying from a phone wallet:** every payment so far was sent from a second node's RPC,
  not from a wallet app scanning the QR code.
- **Public access:** the page is served on localhost only. The remote demo (public HTTPS
  page, camera) described in the design is not built.
- **Plug watchdog:** not yet proven on the hardware.
- **Countdown display on the plug, NFC tags, per-kWh pricing:** in the design, not built.
- **Weak radio signal:** about −86 dBm with the gateway and plug 50 cm apart, where
  about −40 dBm is expected. The cause is not found; it leaves no margin against the
  mains noise above.

**Mocked**

- Nothing in the live path is mocked. The automated tests run against a fake Fiber node
  and a fake radio with a model plug.
- Prices in `deploy/outlet.pi.json` are placeholders.

## Repository layout

| Path | What |
|---|---|
| `firmware/core/` | Portable C: timer rules, command authentication, serial framing, with host tests |
| `firmware/plug/` | Plug firmware (ESP32, PlatformIO) |
| `firmware/dongle/` | Gateway dongle firmware (LilyGo T-Dongle-S3, PlatformIO) |
| `service/outlet/` | The outlet service (Python 3, standard library only) |
| `service/static/` | The customer page |
| `service/tests/` | Service tests |
| `service/tools/` | Bench tools for talking to the dongle and plug |
| `proto/` | Protocol test vectors shared by the C and Python sides |
| `tools/provision.py` | Generates the per-socket keys for both ends |
| `deploy/` | Pi config, udev rule, systemd user unit, operator screen launcher and autostart |
| `docs/` | Design, protocol and bring-up plan |

## Running the tests

```bash
cd service && python3 -m unittest discover -s tests -t .
cd firmware/core && make test
```

## Building it

You need a Fiber node (`fnn`) on the gateway with inbound liquidity, an ESP32 relay board
and an ESP32-S3 USB dongle.

```bash
# 1. Keys for both ends (git-ignored; refuses to overwrite existing keys)
python3 tools/provision.py --mac <plug-mac> --sockets 4

# 2. Firmware
cd firmware/plug   && pio run -e plug   -t upload
cd firmware/dongle && pio run -e dongle -t upload

# 3. Check the radio link from the gateway
python3 service/tools/plug_cmd.py secrets/plugs.json /dev/ttyACM0 status

# 4. Run the service (config: see deploy/outlet.pi.json)
cd service && python3 -m outlet.main /path/to/outlet.json
```

Then open `http://127.0.0.1:8750/?plug=p1`. `deploy/` has the udev rule that gives the
dongle a stable name and the systemd user unit used on the Pi.

**Operator screen (FiberFR).** Set `operator_port` in the config (8751 on the Pi) and the
service serves a read-only operator view on `http://127.0.0.1:<port>/`. It listens on
`127.0.0.1` only and has no setting to change that, because it shows channel balances.
`board_sockets` lists every socket on the board so unsold ones are drawn greyed. On the
Pi, `deploy/fiberfr-screen.sh` opens it in Firefox kiosk mode and
`deploy/fiberfr-screen.desktop` (copied to `~/.config/autostart/`) starts that at login.
To look at the screen without hardware:

    python3 service/tools/operator_demo.py 8799            # or: ... 8799 starting|nodedown|empty

After editing `service/static/operator.js`, re-pin its hash with
`python3 service/tools/sri.py service/static/operator.html`.

The service refuses to start with a Fiber RPC address that is not on the same machine,
or with key and token files that other users can read.

## Safety

The relay board can switch 240 V mains. Mains wiring must be done by someone qualified
to do it. See section 4a of the design before connecting anything above 5 V.

## Licence

MIT, see [`LICENSE`](LICENSE). The page includes
[qrcode-generator](https://github.com/kazuhikoarase/qrcode-generator) 1.4.4 by
Kazuhiko Arase, also MIT.
