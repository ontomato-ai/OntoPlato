"""Versioned, local document parser. Input paths are created by the server, never by a client."""

import argparse
import csv
import io
import json
import os
from pathlib import Path
import re
import subprocess
import statistics
import tempfile
from difflib import SequenceMatcher
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from zipfile import ZipFile

VERSION = "episteme-parser/2"
MAX_BYTES = 64 * 1024 * 1024
MAX_PAGES = 1000
MAX_EMBEDDED_IMAGE_OCR = 64


def run(args):
    try:
        completed = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   timeout=120, check=True)
        if len(completed.stdout) > MAX_BYTES:
            raise ValueError("PARSER_OUTPUT_TOO_LARGE")
        return completed.stdout
    except FileNotFoundError as error:
        raise ValueError("PARSER_DEPENDENCY_MISSING: " + args[0]) from error
    except subprocess.CalledProcessError as error:
        raise ValueError("PARSER_EXECUTION_FAILED: " + args[0]) from error


def node_text(node):
    return "".join(node.itertext()).strip()


def local_name(node):
    return node.tag.split("}")[-1]


def block(text, location, path=None, kind="text"):
    return {"text": text, "kind": kind, "headingPath": list(path or []), "location": location}


def ocr(path, page=1, kind="image"):
    language = os.environ.get("EPISTEME_OCR_LANGUAGES", "chi_sim+eng")
    result = run(["tesseract", str(Path(path).resolve()), "stdout", "-l", language, "--psm", "11", "-c", "tessedit_create_tsv=1"]).decode("utf-8")
    groups = {}
    for row in csv.DictReader(io.StringIO(result), delimiter="\t"):
        if row["level"] != "5" or not row.get("text", "").strip():
            continue
        key = (row["block_num"], row["par_num"])
        x, y, w, h = (int(row[name]) for name in ["left", "top", "width", "height"])
        group = groups.setdefault(key, {"words": [], "x": x, "y": y, "right": x+w, "bottom": y+h})
        group["words"].append(row["text"])
        group["x"], group["y"] = min(group["x"], x), min(group["y"], y)
        group["right"], group["bottom"] = max(group["right"], x+w), max(group["bottom"], y+h)
    return [block(re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", " ".join(group["words"])), {"kind": kind, "page": page,
        "bbox": [group["x"], group["y"], group["right"], group["bottom"]], "unit": "pixel", "ocr": True})
        for group in groups.values()]


def pdf_images(path, temporary, text_pages):
    if not text_pages:
        return {}
    prefix = Path(temporary).resolve() / "layout"
    layout = ET.fromstring(run(["pdftohtml", "-q", "-xml", "-stdout", "-zoom", "1", "-noroundcoord", str(path), str(prefix)]))
    images, recognized, budget = {}, {}, MAX_EMBEDDED_IMAGE_OCR
    for page in layout.findall("page"):
        number = int(page.attrib["number"])
        if number not in text_pages:
            continue
        for node in page.findall("image"):
            x, y, width, height = [float(node.attrib[key]) for key in ["left", "top", "width", "height"]]
            source = Path(node.attrib["src"]).resolve()
            if width <= 0 or height <= 0 or source.parent != prefix.parent or not source.name.startswith("layout-"):
                continue
            text = ""
            if budget and width >= 40 and height >= 12 and source.is_file() and source.stat().st_size <= MAX_BYTES:
                if source not in recognized:
                    budget -= 1
                    recognized[source] = "\n".join(item["text"] for item in ocr(source))
                text = recognized[source]
            location = {"kind": "pdf", "page": number, "bbox": [x, y, x + width, y + height], "unit": "point", "ocr": bool(text)}
            images.setdefault(number, []).append(block(text or "[Image]", location, kind="image"))
    return images


def pdf(path, temporary):
    output = run(["pdftotext", "-bbox-layout", str(path), "-"])
    root = ET.fromstring(output)
    pages = [node for node in root.iter() if local_name(node) == "page"]
    if len(pages) > MAX_PAGES:
        raise ValueError("PARSER_PAGE_LIMIT")
    blocks = []
    text_pages = set()
    sizes = []
    for page_number, page in enumerate(pages, 1):
        page_blocks = []
        for node in page.iter():
            if local_name(node) != "block":
                continue
            lines = [" ".join(node_text(word) for word in line if local_name(word) == "word")
                     for line in node if local_name(line) == "line"]
            text = "\n".join(lines).strip()
            if text:
                heights = [float(word.attrib["yMax"]) - float(word.attrib["yMin"]) for word in node.iter() if local_name(word) == "word"]
                sizes.append((text, statistics.median(heights) if heights else 0))
                page_blocks.append(block(text, {"kind": "pdf", "page": page_number,
                    "bbox": [float(node.attrib[name]) for name in ["xMin", "yMin", "xMax", "yMax"]],
                    "unit": "point", "ocr": False}))
        if page_blocks:
            text_pages.add(page_number)
        else:
            prefix = Path(temporary) / ("page-" + str(page_number))
            run(["pdftoppm", "-f", str(page_number), "-l", str(page_number), "-r", "150",
                 "-png", "-singlefile", str(path), str(prefix)])
            page_blocks = ocr(str(prefix) + ".png", page_number, "pdf")
            for item in page_blocks:
                item["kind"] = "image"
            if not page_blocks:
                page_blocks = [block("[Image]", {"kind": "pdf", "page": page_number,
                    "bbox": [0, 0, float(page.attrib["width"]), float(page.attrib["height"])],
                    "unit": "point", "ocr": False}, kind="image")]
        blocks.extend(page_blocks)
    images = pdf_images(path, temporary, text_pages)
    blocks.extend(item for page_items in images.values() for item in page_items)
    if images:
        blocks.sort(key=lambda item: (item["location"]["page"], item["location"]["bbox"][1]))
    if sizes:
        baseline = statistics.median(size for _, size in sizes)
        levels = sorted({round(size, 1) for text, size in sizes if size > baseline * 1.2 and len(text) < 160}, reverse=True)[:6]
        headings = []
        size_by_text = dict(sizes)
        for item in blocks:
            size = round(size_by_text.get(item["text"], 0), 1)
            if size in levels and len(item["text"]) < 160:
                level = levels.index(size)
                headings = headings[:level] + [item["text"]]
            item["headingPath"] = list(headings)
    return blocks, len(pages)


class HTMLBlocks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks, self.parts, self.headings = [], [], []
        self.hidden, self.level, self.position, self.table = 0, 0, 0, 0

    def flush(self):
        text = re.sub(r"[ \t]+", " ", "".join(self.parts)).strip()
        self.parts = []
        if not text:
            return
        if self.level:
            self.headings = self.headings[:self.level-1]
            self.headings.append(text)
        self.blocks.append(block(text, {"kind": "source", "path": "html/block/" + str(self.position)}, self.headings,
                                 "table" if self.table else "text"))
        self.position += 1

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template"}:
            self.hidden += 1
        if self.hidden:
            return
        if tag == "table":
            self.flush()
            self.table += 1
        if tag == "img":
            self.flush()
            self.blocks.append(block(dict(attrs).get("alt") or "[Image]",
                {"kind": "source", "path": "html/block/" + str(self.position)}, self.headings, "image"))
            self.position += 1
        if tag in {"p", "div", "section", "tr", "li"} or re.fullmatch(r"h[1-6]", tag):
            self.flush()
            self.level = int(tag[1]) if re.fullmatch(r"h[1-6]", tag) else 0
        if tag == "br":
            self.parts.append("\n")
        if tag in {"td", "th"}:
            self.parts.append("\t")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "template"}:
            self.hidden = max(0, self.hidden-1)
            return
        if self.hidden:
            return
        if tag == "table":
            self.flush()
            self.table = max(0, self.table - 1)
        if tag in {"p", "div", "section", "tr", "li"} or re.fullmatch(r"h[1-6]", tag):
            self.flush()
            self.level = 0

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def office(path, extension):
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 10000 or sum(entry.file_size for entry in entries) > MAX_BYTES:
            raise ValueError("PARSER_ARCHIVE_LIMIT")

        def xml(name):
            data = archive.read(name)
            if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
                raise ValueError("PARSER_XML_ENTITY")
            return ET.fromstring(data)

        blocks = []
        if extension == ".docx":
            root = xml("word/document.xml")
            headings = []
            body = next(node for node in root if local_name(node) == "body")
            for index, node in enumerate(body):
                if local_name(node) == "p":
                    text = "".join(n.text or "" for n in node.iter() if local_name(n) == "t").strip()
                    style = next((next(iter(n.attrib.values()), "") for n in node.iter() if local_name(n) == "pStyle"), "")
                    match = re.search(r"[Hh]eading([1-6])", style)
                    if match:
                        level = int(match[1])
                        headings = headings[:level-1] + [text]
                    if text:
                        blocks.append(block(text, {"kind": "source", "path": "word/body/" + str(index)}, headings))
                elif local_name(node) == "tbl":
                    rows = ["\t".join("".join(t.text or "" for t in cell.iter() if local_name(t) == "t")
                        for cell in row if local_name(cell) == "tc") for row in node if local_name(row) == "tr"]
                    if rows:
                        blocks.append(block("\n".join(rows), {"kind": "source", "path": "word/body/" + str(index)}, headings, "table"))
            return blocks, None
        if extension == ".pptx":
            slides = sorted((name for name in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)),
                            key=lambda name: int(re.search(r"(\d+)\.xml", name)[1]))
            for page, name in enumerate(slides, 1):
                root = xml(name)
                headings = []
                for index, node in enumerate(n for n in root.iter() if local_name(n) in {"sp", "tbl"}):
                    table = local_name(node) == "tbl"
                    if table:
                        texts = ["\t".join("".join(t.text or "" for t in cell.iter() if local_name(t) == "t")
                            for cell in row if local_name(cell) == "tc") for row in node if local_name(row) == "tr"]
                    else:
                        texts = ["".join(t.text or "" for t in p.iter() if local_name(t) == "t")
                                 for p in node.iter() if local_name(p) == "p"]
                    text = "\n".join(texts).strip()
                    if text:
                        if any(local_name(child) == "ph" and child.get("type") in {"title", "ctrTitle"} for child in node.iter()):
                            headings = [text]
                        blocks.append(block(text, {"kind": "source", "page": page, "path": name + "/shape/" + str(index)}, headings,
                                            "table" if table else "text"))
            return blocks, len(slides)
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = ["".join(t.text or "" for t in node.iter() if local_name(t) == "t") for node in xml("xl/sharedStrings.xml")]
        sheets = sorted(name for name in archive.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name))
        for name in sheets:
            for row in (node for node in xml(name).iter() if local_name(node) == "row"):
                cells = []
                for cell in row:
                    value = "".join(n.text or "" for n in cell.iter() if local_name(n) in {"v", "t"})
                    if cell.get("t") == "s" and value:
                        value = strings[int(value)]
                    cells.append(cell.get("r", "") + ": " + value)
                if cells:
                    blocks.append(block("\t".join(cells), {"kind": "source", "path": name + "/row/" + row.get("r", "")}, [name], "table"))
        return blocks, len(sheets)


def office_pdf(path, temporary):
    run([os.environ.get("EPISTEME_OFFICE_COMMAND", "libreoffice"), "-env:UserInstallation=file://" + temporary + "/profile",
         "--headless", "--convert-to", "pdf", "--outdir", temporary, str(path.resolve())])
    return Path(temporary) / (path.stem + ".pdf")


def attach_layout(blocks, rendered):
    normalize = lambda text: re.sub(r"\s+", "", text).lower()
    for item in blocks:
        text = normalize(re.sub(r"\b[A-Z]+\d+: ", "", item["text"]))
        candidates = [(SequenceMatcher(None, text, normalize(candidate["text"])).ratio(), candidate)
                      for candidate in rendered if candidate["kind"] != "image" and candidate["text"].strip()]
        if candidates:
            score, candidate = max(candidates, key=lambda match: match[0])
            if score >= 0.45:
                item["location"].update({key: candidate["location"][key] for key in ["page", "bbox", "unit"]})


def parse(path, name):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("PARSER_FILE_LIMIT")
    extension = Path(name).suffix.lower()
    with tempfile.TemporaryDirectory(prefix="episteme-parser-") as temporary:
        if extension == ".pdf":
            blocks, pages = pdf(path, temporary)
        elif extension in {".png", ".jpg", ".jpeg", ".tiff", ".tif", ".bmp", ".webp"}:
            blocks, pages = ocr(path), 1
        elif extension in {".docx", ".pptx", ".xlsx"}:
            blocks, pages = office(path, extension)
            rendered, pages = pdf(office_pdf(path, temporary), temporary)
            attach_layout(blocks, rendered)
            blocks.extend(item for item in rendered if item["kind"] == "image")
        elif extension in {".doc", ".ppt", ".xls"}:
            blocks, pages = pdf(office_pdf(path, temporary), temporary)
        elif extension in {".html", ".htm"}:
            parser = HTMLBlocks()
            parser.feed(path.read_text(encoding="utf-8"))
            parser.flush()
            blocks, pages = parser.blocks, None
        elif extension in {".txt", ".md", ".markdown"}:
            text = path.read_bytes().decode("utf-8-sig")
            blocks, pages = [block(text, {"kind": "source", "path": "text"})] if text.strip() else [], None
        else:
            raise ValueError("PARSER_FORMAT_UNSUPPORTED")
    return {"parser": VERSION, "blocks": blocks, "pageCount": pages}


def main():
    arguments = argparse.ArgumentParser()
    arguments.add_argument("path")
    arguments.add_argument("--name", required=True)
    options = arguments.parse_args()
    try:
        print(json.dumps(parse(Path(options.path), options.name), ensure_ascii=False))
    except Exception as error:
        print(json.dumps({"error": str(error)[:300]}))
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
