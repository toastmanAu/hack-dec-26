"""Rewrite the integrity hash of each local script tag in a static page.

    python3 service/tools/sri.py service/static/operator.html
"""
import base64
import hashlib
import os
import re
import sys


def main(argv):
    page = argv[1]
    with open(page) as f:
        html = f.read()

    def fix(match):
        with open(os.path.join(os.path.dirname(page), match.group(1)), "rb") as f:
            digest = base64.b64encode(hashlib.sha384(f.read()).digest()).decode()
        return f'<script src="/{match.group(1)}" integrity="sha384-{digest}">'

    with open(page, "w") as f:
        f.write(re.sub(r'<script src="/([^"]+)" integrity="sha384-[^"]*">', fix, html))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
