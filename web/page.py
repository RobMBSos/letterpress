#!/usr/bin/env python3
# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""Joins the page, the script, the programs and the chip into docs/play.html, one file that works offline."""
import base64
import json
from pathlib import Path

web = Path(__file__).resolve().parent
built = web.parent / "build" / "web"
data = json.loads(next(line for line in (built / "programs.json").read_text().splitlines() if line.startswith("{")))
data.pop("check")
page = (web / "page.html").read_text()
parts = {
    "/*SCRIPT*/": "\n".join((web / name).read_text().replace("export ", "") for name in ("chip.mjs", "presets.mjs", "page.js")),
    "/*PROGRAMS*/": json.dumps(data).replace("</", "<\\/"),
    "/*CHIP*/": base64.b64encode((built / "chip.wasm").read_bytes()).decode(),
}
for mark, text in parts.items():
    assert page.count(mark) == 1, mark
    page = page.replace(mark, text)
(web.parent / "docs" / "play.html").write_text(page)
