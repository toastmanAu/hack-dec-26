import json
import os
import tempfile
import unittest

from outlet import config


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.plugs = {"plugs": {
            "p1": {"radio_id": 1, "mac": "5c:01:3b:69:5d:94", "key": "11" * 32},
            "p2": {"radio_id": 2, "mac": "5c:01:3b:69:5d:94", "key": "22" * 32}}}
        self.cfg = {
            "plugs_file": "plugs.json", "plugs": ["p1"],
            "dongle": "/dev/fiber-outlet-gw",
            "fnn_url": "http://127.0.0.1:8227", "fnn_token_file": "token.txt",
            "ledger": "ledger.db", "listen_host": "127.0.0.1", "listen_port": 8750,
            "static_dir": "static",
            "products": {"s30": {"label": "30 seconds", "seconds": 30, "amount_shannons": 100000000}},
        }
        self._write("token.txt", "tok-abc\n", 0o600)

    def _write(self, name, text, mode):
        path = os.path.join(self.dir.name, name)
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, mode)
        return path

    def _load(self, plugs_mode=0o600):
        self._write("plugs.json", json.dumps(self.plugs), plugs_mode)
        return config.load(self._write("outlet.json", json.dumps(self.cfg), 0o644))

    def _refused(self, pattern):
        with self.assertRaisesRegex(config.ConfigError, pattern):
            self._load()

    def test_loads_only_the_enabled_plugs_with_binary_mac_and_key(self):
        c = self._load()
        self.assertEqual(list(c.plugs), ["p1"])
        self.assertEqual(c.plugs["p1"], {"radio_id": 1, "mac": bytes.fromhex("5c013b695d94"),
                                         "key": b"\x11" * 32})

    def test_token_is_read_and_stripped(self):
        self.assertEqual(self._load().fnn_token, "tok-abc")

    def test_relative_paths_are_resolved_beside_the_config_file(self):
        c = self._load()
        self.assertEqual(c.ledger_path, os.path.join(self.dir.name, "ledger.db"))
        self.assertEqual(c.static_dir, os.path.join(self.dir.name, "static"))

    def test_clock_check_is_on_unless_switched_off(self):
        self.assertTrue(self._load().require_clock_sync)
        self.cfg["require_clock_sync"] = False
        self.assertFalse(self._load().require_clock_sync)

    def test_products_are_kept_as_given(self):
        self.assertEqual(self._load().products, self.cfg["products"])

    def test_refuses_fnn_on_another_host(self):
        for url in ("http://192.168.68.80:8227", "http://example.com:8227",
                    "http://127.0.0.1.example.com:8227", "http://user@127.0.0.1:8227",
                    "https://127.0.0.1:8227"):
            self.cfg["fnn_url"] = url
            self._refused("fnn_url")

    def test_accepts_localhost_names(self):
        for url in ("http://localhost:8227", "http://[::1]:8227"):
            self.cfg["fnn_url"] = url
            self.assertEqual(self._load().fnn_url, url)

    def test_token_is_taken_from_a_TOKEN_line_among_comments_and_other_keys(self):
        self._write("token.txt", "# notes\nPUBLIC_KEY=abc\nTOKEN=tok-xyz\n", 0o600)
        self.assertEqual(self._load().fnn_token, "tok-xyz")

    def test_refuses_a_multi_line_token_file_without_a_TOKEN_line(self):
        self._write("token.txt", "# notes\nPUBLIC_KEY=abc\n", 0o600)
        self._refused("token")
        self._write("token.txt", "abc\ndef\n", 0o600)
        self._refused("token")

    def test_refuses_an_empty_TOKEN_line(self):
        self._write("token.txt", "TOKEN=\n", 0o600)
        self._refused("token")

    def test_refuses_a_key_file_others_can_read(self):
        with self.assertRaisesRegex(config.ConfigError, "plugs.json.*permission"):
            self._load(plugs_mode=0o640)

    def test_refuses_a_token_file_others_can_read(self):
        self._write("token.txt", "tok", 0o604)
        self._refused("token.txt.*permission")

    def test_refuses_an_empty_token(self):
        self._write("token.txt", " \n", 0o600)
        self._refused("token")

    def test_refuses_an_enabled_plug_that_is_not_provisioned(self):
        self.cfg["plugs"] = ["p1", "p9"]
        self._refused("p9")

    def test_refuses_no_plugs(self):
        self.cfg["plugs"] = []
        self._refused("plugs")

    def test_refuses_a_short_key(self):
        self.plugs["plugs"]["p1"]["key"] = "11" * 31
        self._refused("p1")

    def test_refuses_bad_products(self):
        good = self.cfg["products"]["s30"]
        for bad in ({"seconds": 0}, {"seconds": 14401}, {"seconds": 1.5}, {"seconds": True},
                    {"amount_shannons": 0}, {"amount_shannons": "5"}, {"label": ""}, {"label": 7}):
            self.cfg["products"] = {"s30": {**good, **bad}}
            self._refused("product")

    def test_refuses_a_bad_product_id_and_an_empty_table(self):
        good = self.cfg["products"]["s30"]
        self.cfg["products"] = {"S 30!": good}
        self._refused("product")
        self.cfg["products"] = {}
        self._refused("product")

    def test_accepts_the_longest_allowed_product(self):
        self.cfg["products"]["s30"]["seconds"] = 14400
        self.assertEqual(self._load().products["s30"]["seconds"], 14400)

    def test_missing_key_is_named(self):
        del self.cfg["ledger"]
        self._refused("ledger")

    def test_unreadable_json_is_a_config_error(self):
        path = self._write("broken.json", "{", 0o644)
        with self.assertRaises(config.ConfigError):
            config.load(path)


if __name__ == "__main__":
    unittest.main()


class OperatorConfig(ConfigTest):
    def test_operator_port_defaults_to_none(self):
        self.assertIsNone(self._load().operator_port)

    def test_operator_port_is_read(self):
        self.cfg["operator_port"] = 8751
        self.assertEqual(self._load().operator_port, 8751)

    def test_operator_port_must_differ_from_listen_port(self):
        self.cfg["operator_port"] = 8750
        self._refused("operator_port")

    def test_operator_port_out_of_range_is_refused(self):
        for port in (0, 65536, -1, "8751", 87.5, True, None):
            self.cfg["operator_port"] = port
            self._refused("operator_port")

    def test_an_operator_host_key_is_refused(self):
        self.cfg["operator_port"] = 8751
        self.cfg["operator_host"] = "0.0.0.0"
        self._refused("operator_host")

    def test_board_sockets_default_to_the_sold_plugs(self):
        self.cfg["plugs"] = ["p2", "p1"]
        self.assertEqual(self._load().board_sockets, ("p1", "p2"))

    def test_board_sockets_are_kept_in_the_given_order(self):
        self.cfg["board_sockets"] = ["p1", "p2", "p3", "p4"]
        self.assertEqual(self._load().board_sockets, ("p1", "p2", "p3", "p4"))

    def test_board_sockets_must_include_every_sold_plug(self):
        self.cfg["board_sockets"] = ["p2", "p4"]
        self._refused("board_sockets")

    def test_board_sockets_refuses_duplicates_and_bad_names(self):
        for board in (["p1", "p1"], ["p1", "P4"], ["p1", ""], ["p1", 4], ["p1", "a" * 17],
                      ["p1", "p 4"], "p1", {"p1": 1}):
            self.cfg["board_sockets"] = board
            self._refused("board_sockets")
