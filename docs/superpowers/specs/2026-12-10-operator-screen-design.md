# Operator screen: design

Date: 10 December 2026. Status: approved by Phill, 10 December 2026.

## Intent

The gateway Pi has a 7-inch display (1024×600, HDMI). It should show the person taking
payments what the outlet is doing, at a glance: which sockets are powered and for how
long, what was just paid, and whether the Fiber node can keep receiving. Today that
person is Phill, and the camera recording demo videos. It could be a shop owner anywhere.

## Goals

- One full-screen page, readable from across a bench and on video.
- A countdown dial per socket for paid time.
- A feed of recent activity: invoice created, paid, switched on, time ended.
- Fiber node state and each channel's balance, including how much it can still receive.
- Today's takings and session count. (Claude's addition, accepted in conversation.)
- A light showing whether the plug is answering on the radio.
- Nothing the operator has to touch for it to keep working.

## Non-goals

- No controls. The screen cannot switch sockets, create invoices or change settings.
- No customer payment QR on this screen. The customer page stays as it is.
- No history beyond the recent feed and today's totals.
- Does not fix the weak radio signal; that is separate work.

## Anti-goals

- The operator view must never be reachable from outside the Pi, including after the
  customer page is made public through a tunnel. It shows channel balances.
- It must not add radio traffic. The link already loses packets under mains noise, and
  unlock commands must not compete with status polling.
- It must not disturb FiberQuest, which shares this Pi, its Fiber node and its display.
- A fault in the operator view must not stop payments being settled or power delivered.

## Constraints

- Code lives only in this repository. Nothing is copied from other projects, including
  the existing `~/.fiber-testnet/dashboard` on the Pi.
- Service code is Python standard library only, as now. The page is plain HTML, CSS and
  JavaScript with no build step and no third-party script.
- The node token stays inside the service process. It never appears in a reply.
- Test first, with a mutation probe per guard, as for the rest of the service.

## Approaches considered

1. **A second page served by the outlet service, shown full-screen in Firefox.**
   Chosen. It reuses the stack and test approach of the customer page, and the page can
   be opened on a desktop during development. Cost: a browser running on the Pi and an
   autostart entry.
2. **The same page with the service pushing events.** Rejected. It needs long-lived
   connections in a simple request-and-reply server, and on a local screen it looks the
   same as a one-second poll.
3. **A native full-screen program.** Rejected. A second UI toolkit, hand-drawn dials, and
   no way to view it from another machine.

Adding a screen to the FiberQuest app was ruled out by the constraints above.

## Decided with Phill

- Approach 1.
- The application is called **FiberFR**, short for "Fiber For Real". The top bar shows
  the name.
- Layout A from the mockup: a top bar; four dials in one row; below them, activity on
  the left and node details on the right. The mockup is kept at
  `.superpowers/brainstorm/769900-1796870099/content/operator-layout.html` (not in git).

## Claude's calls (correct any of these)

- Dark background with bright dials, for video.
- A socket with an unpaid invoice shows an amber dashed ring and "Waiting for payment".
- A socket on the board but not for sale (socket 4) is shown greyed, "Not for sale".
- Dials show what the ledger says is paid for, not what the relay is physically doing.
- A "run" is an unbroken stretch of paid time on a socket: the first session plus every
  top-up claimed before the time ran out. The dial's full circle is the total bought in
  the run, so a top-up refills it and the dial never jumps without a payment.
- The feed is per run, not per session: "switched on" once at the first delivery,
  "topped up" for each later one, "time ended" once when the run ends.
- A payment that was claimed but could not be delivered shows in the feed in red as
  "Paid but not delivered", because the operator owes that customer. Expired unpaid
  invoices are not shown.
- Today's takings count every claimed payment, delivered or not.
- The operator listener starts before the service's start-up waits, so the screen can
  say what the service is waiting for instead of staying blank.
- "Today" means since local midnight on the Pi.

## How it works

### A separate listener

The service opens a second HTTP listener for the operator view, on its own port
(default 8751). The config loader refuses any operator host other than loopback. The
customer listener gains no new routes, so a tunnel pointed at the customer port cannot
reach the operator view.

It has its own `App`-style class with its own fixed list of static files
(`operator.html`, `operator.js`) and one data route. It reuses the existing `serve()`
and response headers. If the operator port cannot be opened, the service logs it and
carries on selling.

Config gains `operator_port` (optional; absent means no operator listener) and
`board_sockets` (optional list of every socket on the board, for the greyed dial;
default is the sold plugs only).

### One data route: `GET /api/operator`

```json
{
  "now": 1796870007,
  "phase": "selling",
  "sales_open": true,
  "today": {"amount_shannons": 900000000, "sessions": 4},
  "sockets": [
    {"plug_id": "p1", "for_sale": true, "remaining_s": 83, "bought_s": 120,
     "waiting": null,
     "link": {"state": "ok", "age_s": 4}},
    {"plug_id": "p3", "for_sale": true, "remaining_s": 0, "bought_s": 0,
     "waiting": {"seconds": 30, "amount_shannons": 100000000, "expires_in_s": 512},
     "link": {"state": "slow", "age_s": 9}},
    {"plug_id": "p4", "for_sale": false}
  ],
  "activity": [
    {"at": 1796869970, "kind": "on", "plug_id": "p1", "seconds": 120},
    {"at": 1796869968, "kind": "paid", "plug_id": "p1", "amount_shannons": 300000000}
  ],
  "node": {
    "state": "ok",
    "peers": 1,
    "channels": [
      {"id": "0x8a3f…c21e", "state": "Ready", "local_shannons": 8800000000,
       "remote_shannons": 41200000000}
    ]
  }
}
```

- **Phase** is `"starting"` until the start-up waits are done (clock sync, then every
  plug answering), with `"waiting_for": "clock"` or `"plugs"`; then `"selling"`. The
  operator listener is opened before those waits, which means `main()` builds the
  ledger, settler and operator app first and opens the customer listener where it does
  now. While starting, the dials show ledger state and the top bar says what is awaited.
- **Sockets and today's totals** come from the ledger, the same source as
  `/api/status`. `bought_s` is the total seconds of the current run (a new ledger
  query: walk back from the latest end time through sessions whose paid time touches).
  Today's totals count sessions with `claimed_at` since local midnight, any later state.
- **Activity** comes from ledger timestamps, so it survives a restart: `created_at`
  (invoice), `claimed_at` (paid), `ends_at` once passed (time ended, only when it is the end of a run), and
  a new nullable column `delivered_at`, set by `mark_delivered` (switched on, or topped
  up when the socket was already paid at that moment). A session in state `failed`
  gives a `"failed"` event at `claimed_at`. Kinds: `invoice`, `paid`, `on`, `topup`,
  `ended`, `failed`. The newest 8 events are returned. Existing databases get the column added at start-up.
- **Plug link** is recorded by the settler from exchanges it already makes: the forced
  reconcile every 10 seconds asks each plug for status. The settler keeps, per plug,
  the time of its last answer and the outcome of its last 6 reconcile attempts (about a
  minute). States: `down` (no answer for 35 s or more, which is three checks missed in a row; 20 s was tried on the Pi and one missed check under mains noise turned the light red), `slow` (answering, but at least
  one of the last 6 attempts failed), `ok` (all of the last 6 answered). It is measured
  in `settle.py` only, from whether each reconcile call succeeded, so it clears by
  itself after a clean minute. No new radio traffic.
- **Node** comes from two read-only node calls, `node_info` and `list_channels`, added
  to `FnnClient` with the same reply checking as the existing calls. The result is
  cached for 5 seconds so a one-second page poll does not become a one-second node
  poll. If the node cannot be reached, `node.state` is `"down"` and the rest of the
  reply is still served. Channel ids are shortened in the reply. No peer addresses, no
  token, no invoice strings.

### The page

Plain HTML and one script, 1024×600, no scrolling. It fetches `/api/operator` once a
second and animates the dials between fetches from the last known remaining time. If a
fetch fails it keeps the last data and shows "No data from the service" in the top bar
after 5 seconds, so a frozen screen cannot pass for a live one. Text is set with
`textContent` only. The script's hash is pinned by a test, as for `app.js`.

Top bar: name, sales open or paused, today's takings and sessions, clock.
"Can receive" on each channel is the remote balance; the bar shows local against total.

### Starting it on the display

A launcher script and a desktop autostart entry in `deploy/` open Firefox in kiosk mode
on the operator URL, with a profile of its own. The launcher waits for the service to
answer before opening the browser.

The Pi's desktop session is Wayland and Firefox is installed at `/usr/bin/firefox`.

**Decided by Phill:** the operator screen owns the display and starts at login. The
FiberQuest demo autostart is not required. Its entry was moved on 10 December to
`~/.config/autostart-disabled/fiberquest-demo.desktop` on the Pi; the script it pointed
at no longer existed. The build installs this project's autostart entry.

## Left to the builder

- The exact visual details within layout A and the ui-design rules already followed in
  the mockup.
- How the settler exposes link state (a small read-only snapshot method is expected).
- Field names of the node replies, to be confirmed against the live node (v0.10.1)
  before the parsing is written; the Pi's token is full-permission.
- Test layout, following the existing `test_http.py`, `test_static.py`, `test_fnn.py`.

## Checking it worked

- Service tests and mutation probes pass.
- On the Pi: a paid run on a socket shows waiting, then paid, then a dial counting down
  to zero, with matching activity lines and today's total rising by the price.
- Stopping the node shows the node as down while a running dial keeps counting.
- From another machine on the LAN, the operator port refuses connections.
