# Wire protocol

Two layers. The radio frames are authenticated end to end between the outlet
service and a plug (design §4.1). The serial framing only carries them between
the Pi and the gateway dongle, which holds no keys (D6).

Test vectors: `proto/vectors.json`, written by `proto/gen_vectors.py`. The C core
(`firmware/core`) and the Python service (`service/outlet/proto.py`) are both
tested against that file.

## Radio frames (ESP-NOW payload)

All integers are big-endian. `ver` is 1.

| Frame | Direction | Bytes |
|---|---|---|
| HELLO (1) | service → plug | `ver type plug_id(2)` = 4 |
| NONCE (2) | plug → service | `ver type plug_id(2) nonce(16)` = 20 |
| CMD (3) | service → plug | `ver type plug_id(2) op(1) arg(4) nonce(16) tag(16)` = 41 |
| RESULT (4) | plug → service | `ver type plug_id(2) code(1) remaining(4) nonce(16) tag(16)` = 41 |

```
CMD tag    = HMAC-SHA256(K_plug, "C" ‖ ver ‖ plug_id ‖ op   ‖ arg       ‖ nonce)[:16]
RESULT tag = HMAC-SHA256(K_plug, "R" ‖ ver ‖ plug_id ‖ code ‖ remaining ‖ nonce)[:16]
```

The `"C"` / `"R"` prefix means a command tag can never pass as a result tag
(design §4.1 only had the prefix on the result; both now have one).

- **Ops:** 1 `unlock(arg = seconds)`, 2 `lock`, 3 `status`. All three go through CMD, so
  `status` and `lock` are authenticated exactly like `unlock`.
- **Codes:** 0 ok, 1 zero, 2 over the per-unlock cap, 3 over the total cap, 5 unknown op.
  `remaining` is the plug's whole seconds left (rounded up) after the op.
- **A CMD that fails authentication gets no reply at all** (wrong tag, wrong or expired
  nonce, no HELLO first). The plug counts it and stays silent. The service sees a
  timeout, which is a device error: ambiguous, retried by reconcile. Design code 4 is
  therefore never on the wire.
- The nonce is spent by the first CMD addressed to the plug, valid or not, and expires
  5 s after the HELLO. A new HELLO replaces it.
- Frames with another `plug_id`, version, type or length are ignored and do not spend
  the nonce.

**Consequence for the service:** anyone in radio range can spend a plug's nonce by
sending a junk CMD first, which makes our real CMD time out. That is the same as
jamming (accepted residual, design §8). The service must retry with a fresh HELLO and
must never treat a timeout as a refusal.

## Serial framing (Pi ⇄ dongle, USB CDC)

```
A5 5A | len(1) | type(1) | payload[len] | crc16(2, big-endian)
```

CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over `len`, `type` and `payload`.
The dongle's USB port also carries boot-ROM text after a reset, so readers scan for
the start bytes and drop anything whose CRC fails.

| Type | Direction | Payload |
|---|---|---|
| `01` PING | Pi → dongle | empty |
| `02` TX | Pi → dongle | `mac(6)` + radio frame |
| `81` PONG | dongle → Pi | `fw_version(1) mac(6) channel(1)` |
| `82` TX_STATUS | dongle → Pi | `mac(6) delivered(1)`: 1 acked, 0 no ack, 2 not sent |
| `83` RX | dongle → Pi | `mac(6) rssi(int8)` + radio frame |

`TX_STATUS` is a link-layer hint only. Nothing is trusted until a RESULT tag verifies.
