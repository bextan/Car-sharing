"""Builds the PDFs with headless Chrome:  python docs/other/build.py [decisions]"""
import base64
import re
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

import charts
import figures

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs" / "other"
CHROME = next(p for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                          "/usr/bin/google-chrome", "/usr/bin/chromium") if Path(p).exists())
TMP = Path(tempfile.mkdtemp(prefix="kerb-docs-"))


def faults() -> str:
    cols = {"see map": "see map", "reserve": "reserve", "start": "start", "end": "end", "report": "report damage", "sign in": "register"}
    rows = "".join(f"<tr><th>{v.capitalize()}</th>" + "".join(
        f'<td class="{"ok" if charts.BENCH["e3"][v][c] else "no"}">{"works" if charts.BENCH["e3"][v][c] else "down"}</td>' for c in cols) + "</tr>"
        for v in ("accounts", "pricing", "payments", "damage", "map", "one of two maps", "fleet", "trips"))
    return (f'<table class="faults"><thead><tr><th>Stopped service</th>{"".join(f"<th>{c}</th>" for c in cols.values())}'
            f'</tr></thead><tbody>{rows}</tbody></table>')


CRITERIA = [("Failure isolation", 5, 1, 3, 4, 5), ("Correctness of money and car", 5, 5, 4, 2, 3), ("Independent release", 4, 2, 3, 4, 5),
            ("Scope of card data", 3, 2, 3, 4, 5), ("Independent scaling", 3, 1, 3, 5, 5), ("Ease of development", 3, 5, 4, 2, 2),
            ("Response time", 2, 5, 4, 2, 3), ("Ease of operation", 2, 5, 4, 2, 1)]


def matrix() -> str:
    """The decision matrix of ADR-01. The sums are calculated, and compared with the record."""
    sums = [sum(c[1] * c[i] for c in CRITERIA) for i in (2, 3, 4, 5)]
    record = (ROOT / "docs" / "ADR.md").read_text("utf-8")
    for c in CRITERIA:
        assert re.search(rf"\| {c[0]}.*?\| {c[1]} \| {c[2]} \| {c[3]} \| {c[4]} \| {c[5]} \|", record), c
    assert "| " + " | ".join(f"**{s}**" for s in sums) + " |" in record
    head = "".join(f"<th>{h}</th>" for h in ("Criterion", "Weight", "Modular monolith", "Few services, one database", "Only events", "Microservices"))
    rows = "".join(f"<tr><th>{c[0]}</th><td>{c[1]}</td>" + "".join(f'<td class="s{v}{" us" if i == 3 else ""}">{v}</td>' for i, v in enumerate(c[2:]))
                   + "</tr>" for c in CRITERIA)
    total = "".join(f'<td class="{"us" if i == 3 else ""}">{s}</td>' for i, s in enumerate(sums))
    return f'<table class="score"><thead><tr>{head}</tr></thead><tbody>{rows}<tr class="sum"><th>Weighted sum</th><td></td>{total}</tr></tbody></table>'


def code(m) -> str:
    lines = (ROOT / m[1]).read_text("utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(m[2]))
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end].startswith(" ")):
        end += 1
    return "<pre><code>" + escape("\n".join(lines[start:end]).rstrip(), quote=False) + "</code></pre>"


def expand(name: str) -> str:
    html = (DOCS / name).read_text("utf-8")
    html = re.sub(r"\{\{img:([\w.]+)\|(.*?)\}\}", lambda m: f'<img alt="{m[2]}" src="data:image/png;base64,'
                  + base64.b64encode((DOCS / "img" / m[1]).read_bytes()).decode() + '">', html)
    html = re.sub(r"\{\{fig:(\w+)\}\}", lambda m: charts.ALL[m[1]](), html)
    html = re.sub(r"\{\{code:([\w/.]+):([\w ]+)\}\}", code, html)
    return html.replace("{{matrix}}", matrix()).replace("{{faults}}", faults())


def to_pdf(html: str, target: Path) -> None:
    page, made = TMP / (target.stem + ".html"), TMP / target.name
    page.write_text(html, "utf-8")
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", f"--user-data-dir={TMP / 'p'}", "--no-pdf-header-footer",
                    f"--print-to-pdf={made}", page.as_uri()], check=True, capture_output=True, timeout=120)
    target.write_bytes(made.read_bytes())


def report() -> None:
    """Two passes: print, look up the page of every section, print again with a table of contents."""
    html, target = expand("report.html"), ROOT / "Project_Explained.pdf"
    heads = re.findall(r'<h1 class="ch[^"]*">(.*?)</h1>', html)

    def toc(pages):
        return "".join(f'<div class="tocrow"><span>{h}</span><i></i><b>{pages.get(h, "")}</b></div>' for h in heads)
    to_pdf(html.replace("{{toc}}", toc({})), target)
    text = subprocess.run(["pdftotext", "-enc", "UTF-8", "-layout", str(target), "-"], capture_output=True).stdout.decode()
    pages = text.replace("\r", "").split("\f")
    found = {h: next((i for i, p in enumerate(pages, 1) if i > 2 and re.search(rf"^ *{re.escape(h)}( {{3,}}|$)", p, re.M)), 0) for h in heads}
    assert all(found.values()), found
    to_pdf(html.replace("{{toc}}", toc(found)), target)


if __name__ == "__main__":
    if sys.argv[1:] == ["decisions"]:
        figures.WIDTH = 700
        to_pdf(expand("decisions.html"), ROOT / "presentations" / "Architecture_Decisions.pdf")
        print("built presentations/Architecture_Decisions.pdf")
    else:
        report()
        figures.WIDTH = 700
        to_pdf(expand("slides.html"), ROOT / "Presentation.pdf")
        print("built Project_Explained.pdf and Presentation.pdf")
