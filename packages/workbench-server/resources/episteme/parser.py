"""Versioned, local document parser. Input paths are created by the server, never by a client."""

import argparse
import base64
import csv
import hashlib
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import statistics
import tempfile
from difflib import SequenceMatcher
from collections import Counter, defaultdict
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from zipfile import ZipFile

VERSION = "episteme-parser/7"
MAX_BYTES = 256 * 1024 * 1024
MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024
MAX_PAGES = 1000
MAX_EMBEDDED_IMAGE_OCR = 64
OFFICE_TIMEOUT_SECONDS = 300


def run(args, timeout=120):
    try:
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              start_new_session=True) as process:
            try:
                output, errors = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as error:
                # Office launches descendants; kill the whole conversion before removing its profile.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()
                raise ValueError("PARSER_TIMEOUT: " + Path(args[0]).name) from error
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, args, output, errors)
        if len(output) > MAX_BYTES:
            raise ValueError("PARSER_OUTPUT_TOO_LARGE")
        return output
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


def table_block(rows, location, path=None, coordinates=None):
    rows = [[str(cell) for cell in row] for row in rows]
    value = block("\n".join("\t".join(row) for row in rows), location, path, "table")
    value["structure"] = {"headers": rows[0] if rows else [], "rows": rows[1:],
                          "rowLocations": coordinates or [dict(location, row=index + 1) for index in range(len(rows))]}
    return value


def ocr(path, page=1, kind="image"):
    language = os.environ.get("EPISTEME_OCR_LANGUAGES", "chi_sim+eng")
    result = run(["tesseract", str(Path(path).resolve()), "stdout", "-l", language, "--psm", "11", "-c", "tessedit_create_tsv=1"]).decode("utf-8")
    groups = {}
    # Tesseract TSV contains literal quotes, not CSV-escaped text fields.
    for row in csv.DictReader(io.StringIO(result), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row["level"] != "5" or not row.get("text", "").strip():
            continue
        key = (row["block_num"], row["par_num"])
        x, y, w, h = (int(row[name]) for name in ["left", "top", "width", "height"])
        group = groups.setdefault(key, {"words": [], "x": x, "y": y, "right": x+w, "bottom": y+h, "confidence": []})
        group["words"].append(row["text"])
        group["confidence"].append(max(0, float(row.get("conf", 0))))
        group["x"], group["y"] = min(group["x"], x), min(group["y"], y)
        group["right"], group["bottom"] = max(group["right"], x+w), max(group["bottom"], y+h)
    return [block(re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", " ".join(group["words"])), {"kind": kind, "page": page,
        "bbox": [group["x"], group["y"], group["right"], group["bottom"]], "unit": "pixel", "ocr": True, "ocrConfidence": sum(group["confidence"]) / max(1, len(group["confidence"]))})
        for group in groups.values()]


def image_payload(source):
    if not source.is_file() or source.stat().st_size > 1_572_864:
        return None
    raw = source.read_bytes()
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif raw.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        return None
    return {"mime": mime, "bytes": base64.b64encode(raw).decode("ascii")}


def image_block(text, location, source=None):
    value = block(text or "[Image]", location, kind="image")
    media = image_payload(source) if source else None
    if media:
        value["image"] = media
    return value


def pdf_images(path, temporary, text_pages):
    if not text_pages:
        return {}
    prefix = Path(temporary).resolve() / "layout"
    layout = ET.fromstring(run(["pdftohtml", "-q", "-xml", "-stdout", "-zoom", "1", "-noroundcoord", str(path), str(prefix)]))
    images, sources, locations = {}, {}, []
    for page in layout.findall("page"):
        number = int(page.attrib["number"])
        if number not in text_pages:
            continue
        for node in page.findall("image"):
            x, y, width, height = [float(node.attrib[key]) for key in ["left", "top", "width", "height"]]
            source = Path(node.attrib["src"]).resolve()
            if width <= 0 or height <= 0 or source.parent != prefix.parent or not source.name.startswith("layout-"):
                continue
            digest = None
            if width >= 40 and height >= 12 and source.is_file() and source.stat().st_size <= MAX_BYTES:
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                if digest not in sources and len(sources) < MAX_EMBEDDED_IMAGE_OCR:
                    sources[digest] = source
            locations.append((number, x, y, width, height, source, digest))
    # Bound OCR concurrency and reuse identical embedded content without changing page order.
    def recognize(source):
        return "\n".join(item["text"] for item in ocr(source))
    with ThreadPoolExecutor(max_workers=2) as workers:
        recognized = dict(zip(sources, workers.map(recognize, sources.values())))
    media_budget = 8
    for number, x, y, width, height, source, digest in locations:
        text = recognized.get(digest, "")
        location = {"kind": "pdf", "page": number, "bbox": [x, y, x + width, y + height], "unit": "point", "ocr": bool(text)}
        item = image_block(text, location, source if media_budget and width >= 40 and height >= 12 else None)
        if "image" in item:
            media_budget -= 1
        images.setdefault(number, []).append(item)
    return images


def aligned_pdf_tables(page, page_number):
    """Detect aligned multi-column regions with repeated column starts."""
    word_rows = []
    for line in (node for node in page.iter() if local_name(node) == "line"):
        for word in (node for node in line if local_name(node) == "word"):
            bounds = [float(word.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax")]
            word_rows.append((bounds, node_text(word)))
    lines = []
    for bounds, text in sorted(word_rows, key=lambda item: item[0][1]):
        if not lines or bounds[1] - lines[-1][0][0][1] > 3:
            lines.append([])
        lines[-1].append((bounds, text))
    groups, current = [], []
    for line in lines:
        cells = []
        for bounds, text in sorted(line, key=lambda item: item[0][0]):
            if not cells or bounds[0] - cells[-1][0][2] > 18:
                cells.append((list(bounds), text))
            else:
                prior, value = cells[-1]
                prior[2] = bounds[2]
                prior[3] = max(prior[3], bounds[3])
                cells[-1] = (prior, value + " " + text)
        row_box = [min(b[0] for b, _ in cells), min(b[1] for b, _ in cells),
                   max(b[2] for b, _ in cells), max(b[3] for b, _ in cells)]
        compatible = current and len(current[0][0]) == len(cells) and row_box[1] - current[-1][1][3] <= 28 and all(
            abs(cell[0][0] - previous[0][0]) <= 5 for cell, previous in zip(cells, current[0][0]))
        if len(cells) < 2 or not compatible:
            if len(current) >= 3:
                groups.append(current)
            current = []
        if len(cells) >= 2:
            current.append((cells, row_box))
    if len(current) >= 3:
        groups.append(current)

    def location(bounds):
        return {"kind": "pdf", "page": page_number, "bbox": bounds, "unit": "point", "ocr": False}

    return [table_block([[text for _, text in cells] for cells, _ in group],
                        location([min(box[0] for _, box in group), group[0][1][1],
                                  max(box[2] for _, box in group), group[-1][1][3]]),
                        coordinates=[location(box) for _, box in group]) for group in groups]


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
            tables = aligned_pdf_tables(page, page_number)
            for table in tables:
                x1, y1, x2, y2 = table["location"]["bbox"]
                page_blocks = [item for item in page_blocks if not (
                    item["location"]["bbox"][0] >= x1 - 1 and item["location"]["bbox"][1] >= y1 - 1 and
                    item["location"]["bbox"][2] <= x2 + 1 and item["location"]["bbox"][3] <= y2 + 1)]
            page_blocks.extend(tables)
            page_blocks.sort(key=lambda item: item["location"]["bbox"][1])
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
            if page_number <= 8:
                page_blocks.append(image_block("", {"kind": "pdf", "page": page_number,
                    "bbox": [0, 0, float(page.attrib["width"]), float(page.attrib["height"])],
                    "unit": "point", "ocr": False}, Path(str(prefix) + ".png")))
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
        self.table_rows, self.table_cells, self.cell_parts = [], [], []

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
            self.table_rows = []
        if self.table:
            if tag == "tr": self.table_cells = []
            if tag in {"td", "th"}: self.cell_parts = []
            return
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
        if self.table:
            if tag in {"td", "th"}: self.table_cells.append("".join(self.cell_parts).strip())
            if tag == "tr" and self.table_cells: self.table_rows.append(list(self.table_cells))
            if tag == "table":
                if self.table_rows:
                    self.blocks.append(table_block(self.table_rows, {"kind": "source", "path": "html/block/" + str(self.position)}, self.headings))
                    self.position += 1
                self.table = max(0, self.table - 1)
            return
        if tag in {"p", "div", "section", "tr", "li"} or re.fullmatch(r"h[1-6]", tag):
            self.flush()
            self.level = 0

    def handle_data(self, data):
        if not self.hidden:
            if self.table: self.cell_parts.append(data)
            else: self.parts.append(data)


def office(path, extension):
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 10000 or sum(entry.file_size for entry in entries) > MAX_ARCHIVE_BYTES:
            raise ValueError("PARSER_ARCHIVE_LIMIT")

        def xml(name):
            if archive.getinfo(name).file_size > 64 * 1024 * 1024:
                raise ValueError("PARSER_XML_LIMIT")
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
                    rows = [["".join(t.text or "" for t in cell.iter() if local_name(t) == "t")
                        for cell in row if local_name(cell) == "tc"] for row in node if local_name(row) == "tr"]
                    if rows:
                        blocks.append(table_block(rows, {"kind": "source", "path": "word/body/" + str(index)}, headings))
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
                        rows = [["".join(t.text or "" for t in cell.iter() if local_name(t) == "t")
                            for cell in row if local_name(cell) == "tc"] for row in node if local_name(row) == "tr"]
                        texts = ["\t".join(row) for row in rows]
                    else:
                        texts = ["".join(t.text or "" for t in p.iter() if local_name(t) == "t")
                                 for p in node.iter() if local_name(p) == "p"]
                    text = "\n".join(texts).strip()
                    if text:
                        if any(local_name(child) == "ph" and child.get("type") in {"title", "ctrTitle"} for child in node.iter()):
                            headings = [text]
                        location = {"kind": "source", "page": page, "path": name + "/shape/" + str(index)}
                        blocks.append(table_block(rows, location, headings) if table else block(text, location, headings))
            return blocks, len(slides)
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = ["".join(t.text or "" for t in node.iter() if local_name(t) == "t") for node in xml("xl/sharedStrings.xml")]
        relationships = {node.get("Id"): node.get("Target", "") for node in xml("xl/_rels/workbook.xml.rels")}
        sheets = []
        for sheet in (node for node in xml("xl/workbook.xml").iter() if local_name(node) == "sheet"):
            relation = next((value for key, value in sheet.attrib.items() if key.endswith("}id")), "")
            target = relationships.get(relation, "")
            name = target.lstrip("/") if target.startswith("/") else "xl/" + target
            if name in archive.namelist():
                sheets.append((name, sheet.get("name", name)))
        for name, title in sheets:
            rows, locations = [], []
            for row in (node for node in xml(name).iter() if local_name(node) == "row"):
                cells = {}
                for cell in row:
                    value = "".join(n.text or "" for n in cell.iter() if local_name(n) in {"v", "t"})
                    if cell.get("t") == "s" and value:
                        value = strings[int(value)]
                    column = re.match(r"[A-Z]+", cell.get("r", "A1"))[0]
                    number = 0
                    for letter in column:
                        number = number * 26 + ord(letter) - 64
                    if number > 16384:
                        raise ValueError("PARSER_TABLE_LIMIT")
                    cells[number - 1] = value
                if cells:
                    rows.append([cells.get(index, "") for index in range(max(cells) + 1)])
                    locations.append({"kind": "source", "path": name + "/row/" + row.get("r", ""), "row": int(row.get("r", "1"))})
            nonempty = [(row, location) for row, location in zip(rows, locations) if any(cell.strip() for cell in row)]
            if nonempty:
                first = next((index for index, (row, _) in enumerate(nonempty) if sum(bool(cell.strip()) for cell in row) > 1), 0)
                for row, location in nonempty[:first]:
                    blocks.append(block(" ".join(cell for cell in row if cell), location, [title]))
                values, positions = zip(*nonempty[first:])
                occupied = [index for row in values for index, cell in enumerate(row) if cell.strip()]
                left, right = min(occupied), max(occupied) + 1
                trimmed = [(row + [""] * right)[left:right] for row in values]
                blocks.append(table_block(trimmed, {"kind": "source", "path": name}, [title], list(positions)))
        return blocks, len(sheets)


def office_pdf(path, temporary):
    run([os.environ.get("EPISTEME_OFFICE_COMMAND", "libreoffice"), "-env:UserInstallation=file://" + temporary + "/profile",
         "--headless", "--convert-to", "pdf", "--outdir", temporary, str(path.resolve())], timeout=OFFICE_TIMEOUT_SECONDS)
    return Path(temporary) / (path.stem + ".pdf")


def attach_layout(blocks, rendered):
    """Locate source text without comparing every paragraph to every PDF block."""
    normalize = lambda text: re.sub(r"\s+", "", text).lower()
    candidates, exact, index = [], defaultdict(list), defaultdict(list)

    def grams(text):
        return {text[offset:offset + 3] for offset in range(0, len(text) - 2)}

    for candidate in rendered:
        text = normalize(candidate["text"])
        if candidate["kind"] == "image" or not text:
            continue
        ordinal = len(candidates)
        candidates.append((text, candidate))
        exact[text].append(ordinal)
        # A large table spans multiple pages and has no single reliable fuzzy rectangle.
        if len(text) <= 4096:
            for gram in grams(text):
                index[gram].append(ordinal)
    used = Counter()
    for item in blocks:
        text = normalize(re.sub(r"\b[A-Z]+\d+: ", "", item["text"]))
        match = None
        if text in exact:
            occurrences = exact[text]
            match = candidates[occurrences[min(used[text], len(occurrences) - 1)]][1]
            used[text] += 1
        elif 3 <= len(text) <= 4096:
            overlap = Counter()
            for gram in grams(text):
                overlap.update(index.get(gram, []))
            score = 0.45
            for ordinal, _ in overlap.most_common(16):
                value, candidate = candidates[ordinal]
                if 2 * min(len(text), len(value)) / (len(text) + len(value)) < score:
                    continue
                matcher = SequenceMatcher(None, text, value)
                if matcher.quick_ratio() < score:
                    continue
                ratio = matcher.ratio()
                if ratio >= score:
                    score, match = ratio, candidate
        if match:
            item["location"].update({key: match["location"][key] for key in ["page", "bbox", "unit"]})


def parse(path, name, prepared_pdf=None):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("PARSER_FILE_LIMIT")
    extension = Path(name).suffix.lower()
    with tempfile.TemporaryDirectory(prefix="episteme-parser-") as temporary:
        if extension == ".pdf":
            blocks, pages = pdf(path, temporary)
        elif extension in {".png", ".jpg", ".jpeg", ".tiff", ".tif", ".bmp", ".webp"}:
            blocks, pages = ocr(path), 1
            blocks.append(image_block("", {"kind": "source", "path": "image/1", "page": 1}, path))
        elif extension in {".docx", ".pptx", ".xlsx"}:
            blocks, pages = office(path, extension)
            rendered, pages = pdf(prepared_pdf or office_pdf(path, temporary), temporary)
            if extension != ".xlsx":
                attach_layout(blocks, rendered)
            blocks.extend(item for item in rendered if item["kind"] == "image")
        elif extension in {".doc", ".ppt", ".xls"}:
            modern = {".doc": ".docx", ".ppt": ".pptx", ".xls": ".xlsx"}[extension]
            run([os.environ.get("EPISTEME_OFFICE_COMMAND", "libreoffice"), "-env:UserInstallation=file://" + temporary + "/profile",
                 "--headless", "--convert-to", modern[1:], "--outdir", temporary, str(path.resolve())], timeout=OFFICE_TIMEOUT_SECONDS)
            converted = Path(temporary) / (path.stem + modern)
            blocks, pages = office(converted, modern)
            rendered, pages = pdf(prepared_pdf or office_pdf(path, temporary), temporary)
            if modern != ".xlsx":
                attach_layout(blocks, rendered)
            blocks.extend(item for item in rendered if item["kind"] == "image")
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
    media_count = 0
    for item in blocks:
        if "image" not in item:
            continue
        media_count += 1
        if media_count > 8:
            del item["image"]
    return {"parser": VERSION, "blocks": blocks, "pageCount": pages}


def main():
    arguments = argparse.ArgumentParser()
    arguments.add_argument("path")
    arguments.add_argument("--name", required=True)
    arguments.add_argument("--prepared-pdf")
    options = arguments.parse_args()
    try:
        print(json.dumps(parse(Path(options.path), options.name, Path(options.prepared_pdf) if options.prepared_pdf else None), ensure_ascii=False))
    except Exception as error:
        print(json.dumps({"error": str(error)[:300]}))
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
