#!/usr/bin/env python3
"""Check file pairs and Markdown structure in the two public documentation trees."""

from html.parser import HTMLParser
from itertools import zip_longest
from pathlib import Path
import re

from markdown_it import MarkdownIt

MARKDOWN = MarkdownIt("commonmark").enable("table")
FRONT_MATTER = re.compile(r"\A---\n.*?\n---(?:\n|$)", re.DOTALL)
DOCS = Path("docs")


class HtmlLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        names = dict(attrs)
        if tag == "a" and "href" in names:
            self.links.append("link")
        if tag in {"img", "source"} and names.keys() & {"src", "srcset"}:
            self.links.append(tag)


def structure(path):
    text = path.read_text(encoding="utf-8")
    # Preserve line numbers in diagnostics when a page has YAML front matter.
    text = FRONT_MATTER.sub(lambda match: "\n" * match[0].count("\n"), text)
    line = 1
    for token in MARKDOWN.parse(text):
        line = token.map[0] + 1 if token.map else line
        if token.type == "heading_open":
            yield token.tag, line
        elif token.type in {"fence", "code_block"}:
            yield "code block", line
        elif token.type in {"table_open", "tr_open", "th_open", "td_open"}:
            yield {"table_open": "table", "tr_open": "table row",
                   "th_open": "header cell", "td_open": "table cell"}[token.type], line
        elif token.type in {"inline", "html_block"}:
            for inline in token.children or [token]:
                if inline.type == "link_open":
                    yield "link", line
                elif inline.type == "image":
                    yield "img", line
                elif inline.type in {"html_inline", "html_block"}:
                    html = HtmlLinks()
                    html.feed(inline.content)
                    for link in html.links:
                        yield link, line


def main():
    zh, en = DOCS / "zh", DOCS / "en"
    zh_files = {p.relative_to(zh) for p in zh.rglob("*") if p.is_file()}
    en_files = {p.relative_to(en) for p in en.rglob("*") if p.is_file()}
    issues = []
    issues.extend(f"{en / p}: missing English pair" for p in sorted(zh_files - en_files))
    issues.extend(f"{zh / p}: missing Chinese pair" for p in sorted(en_files - zh_files))

    pages = sorted(p for p in zh_files & en_files if p.suffix == ".md")
    for page in pages:
        pairs = zip_longest(structure(zh / page), structure(en / page),
                            fillvalue=("end of page", None))
        for (left, left_line), (right, right_line) in pairs:
            if left != right:
                left_location = f"{zh / page}:{left_line}" if left_line else str(zh / page)
                right_location = f"{en / page}:{right_line}" if right_line else str(en / page)
                issues.append(f"{left_location} ({left}) differs from {right_location} ({right})")
                break

    if issues:
        print("\n".join(issues))
        return 1
    print(f"Documentation parity passed for {len(pages)} Markdown pairs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
