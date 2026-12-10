"""fnn JSON-RPC client, against a fake node speaking real HTTP (design §6, §9)."""
import os
import unittest

from outlet.fnn import FnnClient, FnnError
from tests.fake_fnn import FakeFnn


class FnnCase(unittest.TestCase):
    def setUp(self):
        self.node = FakeFnn()
        self.addCleanup(self.node.close)
        self.fnn = FnnClient(self.node.url, token="s3cret-token", timeout_s=2)


class NewInvoice(FnnCase):
    def test_sends_hex_amount_fibt_and_expiry_and_no_preimage(self):
        self.fnn.new_invoice(amount_shannons=100_000_000, description="p1 2 min", expiry_s=120)
        method, params, _ = self.node.requests[-1]
        self.assertEqual(method, "new_invoice")
        self.assertEqual(params, [{"amount": "0x5f5e100", "currency": "Fibt",
                                   "description": "p1 2 min", "expiry": "0x78"}])

    def test_returns_payment_hash_and_invoice_string(self):
        inv = self.fnn.new_invoice(amount_shannons=100, description="d", expiry_s=120)
        self.assertEqual(inv, {"payment_hash": "0x" + f"{1:064x}", "invoice": "fibt1fake000001"})

    def test_bearer_token_is_sent(self):
        self.fnn.new_invoice(amount_shannons=100, description="d", expiry_s=120)
        self.assertEqual(self.node.requests[-1][2].get("Authorization"), "Bearer s3cret-token")

    def test_no_authorization_header_without_token(self):
        FnnClient(self.node.url, token=None).new_invoice(amount_shannons=100, description="d", expiry_s=120)
        self.assertNotIn("Authorization", self.node.requests[-1][2])

    def test_rejects_non_positive_or_non_int_amount_before_calling(self):
        for bad in (0, -5, 1.5, "100", True):
            with self.assertRaises(ValueError):
                self.fnn.new_invoice(amount_shannons=bad, description="d", expiry_s=120)
        self.assertEqual(self.node.requests, [])

    def test_malformed_payment_hash_raises(self):
        self.node.override = lambda m, p: (b'{"jsonrpc":"2.0","id":1,"result":{"invoice_address":"fibt1x",'
                                           b'"invoice":{"data":{"payment_hash":"0x1234"}}}}')
        with self.assertRaises(FnnError):
            self.fnn.new_invoice(amount_shannons=100, description="d", expiry_s=120)

    def test_missing_invoice_string_raises(self):
        self.node.override = lambda m, p: (b'{"jsonrpc":"2.0","id":1,"result":{"invoice":{"data":'
                                           b'{"payment_hash":"0x' + b"ab" * 32 + b'"}}}}')
        with self.assertRaises(FnnError):
            self.fnn.new_invoice(amount_shannons=100, description="d", expiry_s=120)


class Status(FnnCase):
    def setUp(self):
        super().setUp()
        self.hash = self.fnn.new_invoice(amount_shannons=100, description="d", expiry_s=120)["payment_hash"]

    def test_each_known_status_is_returned(self):
        for status in ("Open", "Cancelled", "Expired", "Received", "Paid"):
            self.node.set_status(self.hash, status)
            self.assertEqual(self.fnn.invoice_status(self.hash), status)

    def test_unknown_status_raises(self):
        self.node.set_status(self.hash, "Settled-ish")
        with self.assertRaises(FnnError):
            self.fnn.invoice_status(self.hash)

    def test_invoice_not_found_raises_with_not_found_flag(self):
        with self.assertRaises(FnnError) as ctx:
            self.fnn.invoice_status("0x" + "ab" * 32)
        self.assertTrue(ctx.exception.not_found)

    def test_other_rpc_error_is_not_flagged_not_found(self):
        self.node.fail_methods = {"get_invoice"}
        with self.assertRaises(FnnError) as ctx:
            self.fnn.invoice_status(self.hash)
        self.assertFalse(ctx.exception.not_found)

    def test_malformed_hash_argument_is_refused_before_calling(self):
        calls = len(self.node.requests)
        for bad in ("abc", "0x" + "ab" * 31, "0x" + "zz" * 32, None, "0x" + "AB" * 32 + "\n"):
            with self.assertRaises(ValueError):
                self.fnn.invoice_status(bad)
        self.assertEqual(len(self.node.requests), calls)

    def test_cancel_is_sent_and_reports_cancelled(self):
        self.assertEqual(self.fnn.cancel_invoice(self.hash), "Cancelled")
        self.assertEqual(self.node.requests[-1][:2], ("cancel_invoice", [{"payment_hash": self.hash}]))

    def test_cancel_of_non_open_invoice_raises(self):
        self.node.set_status(self.hash, "Paid")
        with self.assertRaises(FnnError):
            self.fnn.cancel_invoice(self.hash)


class BadReplies(FnnCase):
    def call(self):
        return self.fnn.invoice_status("0x" + "ab" * 32)

    def test_non_object_and_garbage_replies_raise(self):
        for raw in (b"[]", b'"ok"', b"null", b"not json", b"", b'{"result": []}', b'{"result": null}',
                    b'{"result": {"status": 5}}', b'{"error": "boom"}', b"\xff\xfe"):
            self.node.override = lambda m, p, raw=raw: raw
            with self.assertRaises(FnnError, msg=repr(raw)):
                self.call()

    def test_node_down_raises(self):
        self.node.close()
        self.addCleanup(setattr, self, "node", FakeFnn())     # tearDown closes a live one
        with self.assertRaises(FnnError):
            self.call()

    def test_redirect_is_not_followed_so_the_token_stays_put(self):
        other = FakeFnn()
        self.addCleanup(other.close)
        self.node.redirect_to = other.url
        with self.assertRaises(FnnError):
            self.call()
        self.assertEqual(other.requests, [])

    def test_proxy_environment_is_ignored(self):
        os.environ["http_proxy"] = os.environ["HTTP_PROXY"] = "http://127.0.0.1:9"   # dead port
        self.addCleanup(os.environ.pop, "http_proxy", None)
        self.addCleanup(os.environ.pop, "HTTP_PROXY", None)
        fnn = FnnClient(self.node.url, token="t", timeout_s=2)
        inv = fnn.new_invoice(amount_shannons=100, description="d", expiry_s=120)
        self.assertEqual(fnn.invoice_status(inv["payment_hash"]), "Open")

    def test_oversized_reply_raises(self):
        self.node.override = lambda m, p: b'{"result": {"status": "' + b"A" * 2_000_000 + b'"}}'
        with self.assertRaises(FnnError):
            self.call()


class Config(unittest.TestCase):
    def test_only_http_urls_are_accepted(self):
        for bad in ("file:///etc/passwd", "ftp://x", "127.0.0.1:8227", ""):
            with self.assertRaises(ValueError):
                FnnClient(bad, token=None)


if __name__ == "__main__":
    unittest.main()


def raw_channel(n, local, remote, state="ChannelReady"):
    return {"channel_id": "0x" + f"{n:02x}" * 32, "is_public": True, "pubkey": "02peerpubkey",
            "state": {"state_name": state}, "local_balance": local, "remote_balance": remote,
            "enabled": True, "channel_outpoint": "0x" + "cd" * 36}


class NodeSummary(FnnCase):
    def test_summary_of_a_node_with_two_channels(self):
        self.node.channels = [raw_channel(1, "0xa0eebb00", "0xe5dfaa7100"),
                              raw_channel(2, "0x0", "0x64", state="ShuttingDown")]
        self.assertEqual(self.fnn.node_summary(), {"peers": 2, "channels": [
            {"id": "0x" + "01" * 32, "state": "ChannelReady",
             "local_shannons": 0xa0eebb00, "remote_shannons": 0xe5dfaa7100},
            {"id": "0x" + "02" * 32, "state": "ShuttingDown",
             "local_shannons": 0, "remote_shannons": 100}]})

    def test_it_asks_with_one_empty_params_object_and_the_token(self):
        self.fnn.node_summary()
        self.assertEqual([(m, p) for m, p, _ in self.node.requests],
                         [("node_info", [{}]), ("list_channels", [{}])])
        self.assertEqual(self.node.requests[-1][2]["Authorization"], "Bearer s3cret-token")

    def test_a_node_with_no_channels(self):
        self.assertEqual(self.fnn.node_summary(), {"peers": 2, "channels": []})

    def test_returns_only_the_listed_fields(self):
        self.node.channels = [raw_channel(1, "0x1", "0x2")]
        summary = self.fnn.node_summary()
        self.assertEqual(set(summary), {"peers", "channels"})
        self.assertEqual(set(summary["channels"][0]),
                         {"id", "state", "local_shannons", "remote_shannons"})
        self.assertNotIn("pubkey", repr(summary))
        self.assertNotIn("ip4", repr(summary))

    def bad(self):
        with self.assertRaises(FnnError):
            self.fnn.node_summary()

    def test_a_missing_peers_count_is_an_error(self):
        del self.node.node_info["peers_count"]
        self.bad()

    def test_a_non_hex_balance_is_an_error(self):
        for balance in ("12", "0x", "0xZZ", "", None, 12, "0x1 ", "0X1f"):
            self.node.channels = [raw_channel(1, balance, "0x1")]
            self.bad()
            self.node.channels = [raw_channel(1, "0x1", balance)]
            self.bad()

    def test_a_negative_or_decimal_balance_is_an_error(self):
        for balance in ("-0x1", "0x-1", "0x1.5", "1e9"):
            self.node.channels = [raw_channel(1, balance, "0x1")]
            self.bad()

    def test_a_non_hex_peers_count_is_an_error(self):
        self.node.node_info["peers_count"] = 2
        self.bad()

    def test_channels_not_a_list_is_an_error(self):
        for channels in ({"0": raw_channel(1, "0x1", "0x1")}, None, 3, "channels"):
            self.node.channels = channels
            self.bad()

    def test_a_channel_that_is_not_an_object_is_an_error(self):
        self.node.channels = ["nope"]
        self.bad()

    def test_a_channel_without_state_name_is_an_error(self):
        for state in (None, "ChannelReady", {}, {"state_name": 7}, {"state_name": ""}):
            channel = raw_channel(1, "0x1", "0x1")
            channel["state"] = state
            self.node.channels = [channel]
            self.bad()

    def test_a_malformed_channel_id_is_an_error(self):
        for channel_id in (None, 5, "abc", "0x12", "0x" + "G" * 64):
            channel = raw_channel(1, "0x1", "0x1")
            channel["channel_id"] = channel_id
            self.node.channels = [channel]
            self.bad()

    def test_a_node_refusal_is_an_error(self):
        self.node.fail_methods = {"list_channels"}
        self.bad()

    def test_an_unreachable_node_is_an_error(self):
        self.node.close()
        self.addCleanup(setattr, self.node, "close", lambda: None)
        self.bad()
