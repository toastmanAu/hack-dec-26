"""Test doubles for the radio side. FakePlug is a small independent model of the plug
(built from hmac directly, not from outlet.proto) sitting behind a FakeRadio that can
drop, duplicate or forge frames."""
import hashlib
import hmac
import struct

MAC = bytes.fromhex("aabbccddeeff")


def _tag(key, prefix, plug_id, op, arg, nonce):
    return hmac.new(key, prefix + struct.pack(">BHBI", 1, plug_id, op, arg) + nonce,
                    hashlib.sha256).digest()[:16]


class FakePlug:
    def __init__(self, key, plug_id=1):
        self.key, self.plug_id = key, plug_id
        self.remaining = 0
        self.nonce = None
        self.counter = 0
        self.unlocks = []                     # every unlock actually applied
        self.refuse_with = None               # force this refusal code on unlock

    def handle(self, frame):
        if len(frame) == 4 and frame[:2] == b"\x01\x01":
            self.counter += 1
            self.nonce = self.counter.to_bytes(16, "big")
            return frame[:1] + b"\x02" + frame[2:4] + self.nonce
        if len(frame) == 41 and frame[:2] == b"\x01\x03":
            _, _, pid, op, arg = struct.unpack_from(">BBHBI", frame)
            nonce, tag = frame[9:25], frame[25:]
            live, self.nonce = self.nonce, None
            if live != nonce or tag != _tag(self.key, b"C", pid, op, arg, nonce):
                return None
            code = 0
            if op == 1:
                if self.refuse_with:
                    code = self.refuse_with
                elif arg == 0:
                    code = 1
                elif arg > 14400:
                    code = 2
                elif self.remaining + arg > 28800:
                    code = 3
                else:
                    self.remaining += arg
                    self.unlocks.append(arg)
            elif op == 2:
                self.remaining = 0
            body = struct.pack(">BBHBI", 1, 4, pid, code, self.remaining)
            return body + nonce + _tag(self.key, b"R", pid, code, self.remaining, nonce)
        return None


class FakeRadio:
    """Stands in for the dongle. `script` lets a test interfere with specific frames."""

    def __init__(self, plug, mac=MAC):
        self.plug, self.mac = plug, mac
        self.inbox = []
        self.sent = []
        self.drop_to_plug = set()             # indexes (0-based) of sends to lose
        self.drop_from_plug = set()           # indexes of replies to lose
        self.mangle_reply = None              # fn(reply_bytes) -> bytes
        self.inject_before_reply = []         # extra (mac, frame) delivered first
        self.replies = 0

    def send(self, mac, frame):
        index = len(self.sent)
        self.sent.append((mac, frame))
        if index in self.drop_to_plug or mac != self.mac:
            return
        reply = self.plug.handle(frame)
        if reply is None:
            return
        reply_index, self.replies = self.replies, self.replies + 1
        if reply_index in self.drop_from_plug:
            return
        if self.mangle_reply:
            reply = self.mangle_reply(reply)
        self.inbox += self.inject_before_reply
        self.inject_before_reply = []
        self.inbox.append((self.mac, reply))

    def recv(self, timeout_s):
        return self.inbox.pop(0) if self.inbox else None
