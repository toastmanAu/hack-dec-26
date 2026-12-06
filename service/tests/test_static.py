import base64
import hashlib
import os
import re
import unittest

from outlet import httpd

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")


class StaticFilesTest(unittest.TestCase):
    def test_every_served_file_exists(self):
        for name, _ in httpd._STATIC.values():
            self.assertTrue(os.path.isfile(os.path.join(STATIC, name)), name)

    def test_script_integrity_hashes_match_the_files(self):
        with open(os.path.join(STATIC, "index.html")) as f:
            tags = re.findall(r'<script src="/([^"]+)" integrity="sha384-([^"]+)">', f.read())
        self.assertEqual([name for name, _ in tags], ["qrcode.min.js", "app.js"])
        for name, want in tags:
            with open(os.path.join(STATIC, name), "rb") as f:
                got = base64.b64encode(hashlib.sha384(f.read()).digest()).decode()
            self.assertEqual(got, want, f"{name}: update its integrity hash in index.html")

    def test_page_loads_nothing_from_other_sites(self):
        for name in ("index.html", "app.js"):
            with open(os.path.join(STATIC, name)) as f:
                self.assertNotRegex(f.read(), r"https?://", name)


if __name__ == "__main__":
    unittest.main()
