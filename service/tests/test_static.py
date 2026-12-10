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


class OperatorPage(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(STATIC, name)) as f:
            return f.read()

    def test_operator_files_exist(self):
        from outlet import ophttp
        for name, _ in ophttp._STATIC.values():
            self.assertTrue(os.path.isfile(os.path.join(STATIC, name)), name)

    def test_operator_script_integrity_hash_matches_the_file(self):
        tags = re.findall(r'<script src="/([^"]+)" integrity="sha384-([^"]+)">',
                          self.read("operator.html"))
        self.assertEqual([name for name, _ in tags], ["operator.js"])
        with open(os.path.join(STATIC, "operator.js"), "rb") as f:
            got = base64.b64encode(hashlib.sha384(f.read()).digest()).decode()
        self.assertEqual(got, tags[0][1], "update the integrity hash in operator.html")

    def test_operator_page_has_no_other_scripts(self):
        self.assertEqual(self.read("operator.html").count("<script"), 1)
        self.assertNotRegex(self.read("operator.html"), r"\son[a-z]+\s*=")

    def test_operator_page_loads_nothing_from_other_sites(self):
        for name in ("operator.html", "operator.js"):
            self.assertNotRegex(self.read(name), r"https?://|//[a-z]", name)

    def test_operator_script_never_writes_html(self):
        script = self.read("operator.js")
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(banned, script)

    def test_operator_script_only_calls_the_operator_route(self):
        script = self.read("operator.js")
        self.assertEqual(re.findall(r"fetch\(\s*([^,)]+)", script), ["'/api/operator'"])
        self.assertNotIn("XMLHttpRequest", script)
        self.assertNotIn("WebSocket", script)

    def test_page_shows_the_name(self):
        page = self.read("operator.html")
        self.assertIn("FiberFR", page)
        self.assertIn("Fiber For Real", page)
