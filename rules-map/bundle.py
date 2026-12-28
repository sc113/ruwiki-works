"""Сборка автономного HTML без сетевых зависимостей."""

import base64
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
OUTPUT = ROOT / "Карта правил.html"


def render(data=None):
    def read(name):
        return (SITE / name).read_text("utf-8")

    def inline_script(match):
        # Экранировать в том числе возможную разметку из вики-текста.
        if match[1] == "data/pages.js" and data is not None:
            source = "window.RULESMAP=" + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n"
        else:
            source = read(match[1])
        if match[1] == "data/pages.js":
            source = source.replace("<", r"\u003c")
        if "</script" in source.lower():
            raise ValueError(f"Недопустимый закрывающий тег в {match[1]}")
        return "<script>\n" + source + "\n</script>"

    html = read("index.html")
    logo = base64.b64encode((SITE / "mark.svg").read_bytes()).decode()
    html = html.replace('"mark.svg"', '"data:image/svg+xml;base64,' + logo + '"')
    html = html.replace(
        '<link rel="stylesheet" href="style.css">', "<style>" + read("style.css") + "</style>"
    )
    scripts = re.compile(r'<script defer src="([^"]+)"></script>')
    licenses = (ROOT / "LICENSE").read_text("utf-8") + "\n" + read("vendor/d3.LICENSE")
    content = "\n".join(inline_script(m) for m in scripts.finditer(html))
    html = scripts.sub("", html).replace("</body>", "<!--\n" + licenses + "-->\n" + content + "\n</body>")
    return html


def bundle():
    OUTPUT.write_text(render(), "utf-8")


if __name__ == "__main__":
    bundle()
