import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import PptxGenJS from "pptxgenjs";
import { initWasm, Resvg } from "@resvg/resvg-wasm";
import { z } from "zod";
import { chartAxisBounds, chartBrandColors } from "@ontomato/contracts/chart-presentation";
import { chartMapGeojson } from "@ontomato/contracts/chart-maps";
import { chartMapNames, reportChartOption } from "./chart-option.mjs";
import { storedDataset } from "@ontomato/contracts/data-retrieval";
import { stagedSessionFileSchema } from "@ontomato/contracts/session-file";
import { reportCoverImage, reportCoverMaxBytes } from "./cover-image.mjs";
import { parseProductMarkdown } from "@ontomato/markdown";

const FONT_ROOT = "/usr/share/fonts/truetype";
const FONT_FILES = ["wqy/wqy-microhei.ttc", "dejavu/DejaVuSans.ttf"];
const FONT_FAMILY = "WenQuanYi Micro Hei";
const ARABIC_FONT = "DejaVu Sans";
const arabic = /[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]/;
const textStyle = (text) => ({ fontFace: arabic.test(text) ? ARABIC_FONT : FONT_FAMILY, rtlMode: arabic.test(text) });
const workspacePath = z.string().regex(/^outputs\//).refine(value => !value.split("/").includes(".."));
const summaryMetric = z.object({
  value: z.string().trim().min(1).max(20),
  label: z.string().trim().min(1).max(72),
}).strict();
const slidePoint = z.union([z.string().min(1), z.object({
  title: z.string().trim().min(1).max(80),
  detail: z.string().trim().min(1).max(260).optional(),
}).strict()]);
const heading = {
  title: z.string().min(1),
  section: z.string().trim().min(1).max(48).optional(),
  takeaway: z.string().optional(),
};
const planSchema = z.object({
  report: workspacePath.refine(value => /\.md$/i.test(value)),
  title: z.string().min(1),
  cover: z.union([z.literal(false), z.object({
    title: z.string().trim().min(1).max(120),
    subtitle: z.string().trim().max(160).optional(),
    style: z.enum(["business", "minimal"]).default("business"),
    eyebrow: z.string().trim().min(1).max(48).optional(),
    highlights: z.array(z.string().trim().min(1).max(28)).min(1).max(4).optional(),
    source: z.string().trim().min(1).max(160).optional(),
    accent: z.string().regex(/^#[0-9a-f]{6}$/i).optional(),
    image: stagedSessionFileSchema.shape.path.optional(),
  }).strict()]).optional(),
  slides: z.array(z.discriminatedUnion("layout", [
    z.object({ ...heading, layout: z.literal("text"), bullets: z.array(slidePoint).min(1),
      emphasis: z.enum(["standard", "caution", "numbered"]).default("standard") }).strict(),
    z.object({ ...heading, layout: z.literal("summary"),
      metric: summaryMetric.optional(),
      metrics: z.array(summaryMetric.extend({ note: z.string().trim().min(1).max(72).optional() })).min(1).max(4).optional(),
      bullets: z.array(slidePoint).min(1).max(3),
      caveat: z.string().trim().min(1).max(220).optional(),
    }).strict(),
    z.object({ ...heading, layout: z.literal("chart"), chart: workspacePath.refine(value => value.endsWith(".chart.json")),
      notes: z.array(slidePoint).min(1).max(3).optional() }).strict(),
    z.object({ ...heading, layout: z.literal("table"), dataset: workspacePath.refine(value => value.endsWith(".dataset.json")),
      range: z.tuple([z.number().int().nonnegative(), z.number().int().nonnegative()]).optional(),
      summary: z.string().min(1).optional() }).strict(),
  ])).min(1),
}).strict().superRefine((plan, context) => {
  for (const [index, entry] of plan.slides.entries()) {
    if (entry.layout === "summary" && Boolean(entry.metric) === Boolean(entry.metrics)) {
      context.addIssue({ code: "custom", path: ["slides", index], message: "A summary requires either metric or metrics" });
    }
  }
});

function references(nodes, found = new Set()) {
  for (const node of nodes) {
    if (node.type === "link") found.add(node.href);
    if (node.type === "image") found.add(node.src);
    for (const key of ["children", "items", "rows", "cells"])
      if (Array.isArray(node[key])) references(node[key], found);
    if (node.type === "table") references([node.header], found);
  }
  return found;
}

const palette = {
  canvas: "FFFFFF", ink: "1F2A44", muted: "5B6478", line: "E4E8F0",
  accent: "3B6FE0", tint: "EDF2FE", soft: "F9FAFD", warning: "B45309", warningTint: "FFF7ED",
};
const bodyX = 0.72;
const bodyWidth = 11.9;
const footerY = 6.95;
const bodyStart = entry => entry.takeaway && entry.layout !== "summary" ? 2.05 : 1.63;

function block(slide, deck, x, y, w, h, color) {
  slide.addShape(deck.ShapeType.rect, { x, y, w, h, line: { color, transparency: 100 }, fill: { color } });
}

function writeText(slide, text, options) {
  slide.addText(text, { margin: 0, fit: "shrink", valign: "mid", ...textStyle(text), ...options });
}

function applyPage(slide, deck, source) {
  slide.background = { color: palette.canvas };
  block(slide, deck, bodyX, footerY, bodyWidth, 0.012, palette.line);
  writeText(slide, source, { x: bodyX, y: 7.02, w: 11.25, h: 0.33, fontSize: 9, color: palette.muted });
  writeText(slide, String(deck.slides.indexOf(slide) + 1), {
    x: 12.05, y: 7.02, w: 0.57, h: 0.33, fontSize: 9, align: "right", color: palette.muted,
  });
}

function addHeading(slide, deck, entry) {
  if (entry.section) {
    writeText(slide, entry.section, { x: bodyX, y: 0.27, w: bodyWidth, h: 0.23,
      fontSize: 11, bold: true, color: palette.accent });
  }
  writeText(slide, entry.title, { x: bodyX, y: 0.57, w: bodyWidth, h: 0.65,
    fontSize: 28, bold: true, color: palette.ink });
  block(slide, deck, bodyX, 1.34, 1.1, 0.04, palette.accent);
  if (entry.takeaway && entry.layout !== "summary") {
    writeText(slide, entry.takeaway, { x: bodyX, y: 1.51, w: bodyWidth, h: 0.42,
      fontSize: 15, color: palette.muted });
  }
}

function addPoints(slide, deck, points, { x, y, w, h, columns = 1, emphasis = "standard", compact = false, offset = 0 }) {
  const rows = Math.ceil(points.length / columns);
  const gap = 0.4;
  const width = (w - gap * (columns - 1)) / columns;
  const height = Math.min(h / rows, compact ? 1.05 : 1.32);
  const color = emphasis === "caution" ? palette.warning : palette.accent;
  points.forEach((point, index) => {
    const col = Math.floor(index / rows);
    const row = index % rows;
    const left = x + col * (width + gap);
    const top = y + row * height;
    const numbered = emphasis === "numbered";
    const mark = numbered ? 0.32 : 0.09;
    const indent = numbered ? 0.48 : 0.23;
    slide.addShape(deck.ShapeType.ellipse, { x: left, y: top + (numbered ? 0.07 : 0.18), w: mark, h: mark,
      line: { color, transparency: 100 }, fill: { color } });
    if (numbered) {
      writeText(slide, String(offset + index + 1), { x: left, y: top + 0.07, w: mark, h: mark,
        fontSize: 11, bold: true, color: "FFFFFF", align: "center" });
    }
    if (row > 0) block(slide, deck, left + indent, top - 0.04, width - indent, 0.009, palette.line);
    const title = typeof point === "string" ? point : point.title;
    const detail = typeof point === "string" ? undefined : point.detail;
    writeText(slide, title, { x: left + indent, y: top + 0.02, w: width - indent,
      h: detail ? 0.36 : height - 0.14, valign: "top", fontSize: compact ? 14 : 17,
      bold: typeof point !== "string", color: palette.ink });
    if (detail) {
      writeText(slide, detail, { x: left + indent, y: top + 0.42, w: width - indent,
        h: height - 0.52, valign: "top", fontSize: compact ? 12 : 14, color: palette.muted });
    }
  });
}

function addTextPage(slide, deck, entry, points, offset) {
  const y = bodyStart(entry);
  addPoints(slide, deck, points, { x: bodyX, y, w: bodyWidth, h: 6.75 - y,
    columns: entry.emphasis === "caution" && points.length > 3 ? 2 : 1, emphasis: entry.emphasis, offset });
}

function addSummary(slide, deck, entry) {
  const metrics = entry.metrics ?? [entry.metric];
  const gap = 0.16;
  const width = Math.min(5.75, (bodyWidth - gap * (metrics.length - 1)) / metrics.length);
  metrics.forEach((metric, index) => {
    const x = bodyX + index * (width + gap);
    slide.addShape(deck.ShapeType.roundRect, { x, y: 1.63, w: width, h: 1.54, rectRadius: 0.08,
      fill: { color: palette.canvas }, line: { color: palette.line, width: 1 } });
    writeText(slide, metric.label, { x: x + 0.18, y: 1.79, w: width - 0.36, h: 0.43,
      fontSize: 13, color: palette.muted });
    writeText(slide, metric.value, { x: x + 0.18, y: 2.22, w: width - 0.36, h: 0.56,
      fontSize: 32, bold: true, color: palette.accent });
    if (metric.note) writeText(slide, metric.note, { x: x + 0.18, y: 2.83, w: width - 0.36, h: 0.25,
      fontSize: 10, color: palette.muted });
  });
  let y = 3.36;
  if (entry.takeaway) {
    block(slide, deck, bodyX, y, bodyWidth, 0.66, palette.tint);
    writeText(slide, entry.takeaway, { x: bodyX + 0.17, y: y + 0.08, w: bodyWidth - 0.34, h: 0.5,
      fontSize: 15, bold: true, color: palette.ink });
    y = 4.2;
  }
  const widthForPoints = entry.caveat ? 6.05 : bodyWidth;
  addPoints(slide, deck, entry.bullets, { x: bodyX, y, w: widthForPoints, h: 6.75 - y, compact: true });
  if (entry.caveat) {
    const x = bodyX + widthForPoints + 0.3;
    const w = bodyWidth - widthForPoints - 0.3;
    block(slide, deck, x, y, w, 1.55, palette.warningTint);
    writeText(slide, entry.caveat, { x: x + 0.16, y: y + 0.12, w: w - 0.32, h: 1.31,
      fontSize: 14, valign: "top", color: palette.warning });
  }
}

function renderPng(svg, font) {
  const renderer = new Resvg(svg, font ? { font } : undefined);
  try {
    const image = renderer.render();
    try {
      return "image/png;base64," + Buffer.from(image.asPng()).toString("base64");
    } finally {
      image.free();
    }
  } finally {
    renderer.free();
  }
}

function addCover(deck, cover) {
  const slide = deck.addSlide();
  const business = cover.style === "business";
  const accent = cover.accent?.slice(1).toUpperCase() ?? palette.accent;
  const textWidth = cover.image ? 5.75 : 11.25;
  slide.background = { color: "FFFFFF" };
  if (cover.image) {
    const file = fs.openSync(cover.image, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK);
    try {
      const stat = fs.fstatSync(file);
      if (!stat.isFile() || stat.size > reportCoverMaxBytes) throw new Error("Invalid report cover image");
      const bytes = fs.readFileSync(file);
      const image = reportCoverImage(bytes);
      if (!image) throw new Error("Invalid report cover image");
      const scale = Math.min(5.35 / image.width, 5.6 / image.height);
      const w = image.width * scale, h = image.height * scale;
      const mime = image.extension === "jpg" ? "jpeg" : "png";
      slide.addImage({ data: `image/${mime};base64,${bytes.toString("base64")}`, x: 10 - w / 2, y: 3.75 - h / 2, w, h });
    } finally {
      fs.closeSync(file);
    }
  }
  const left = 1.05;
  if (business) {
    slide.addShape(deck.ShapeType.rect, {
      x: 0, y: 0, w: 0.15, h: 7.5,
      line: { transparency: 100 }, fill: { color: accent },
    });
  }
  if (cover.eyebrow) {
    slide.addText(cover.eyebrow, {
      x: left, y: 1.48, w: textWidth, h: 0.28, fontSize: 11, bold: true,
      color: accent, fit: "shrink", margin: 0, ...textStyle(cover.eyebrow),
    });
  }
  slide.addText(cover.title, {
    x: left, y: 1.93, w: textWidth, h: 0.98, fontSize: 34, bold: true, valign: "top",
    color: palette.ink, fit: "shrink", margin: 0, ...textStyle(cover.title),
  });
  if (cover.subtitle) {
    slide.addText(cover.subtitle, {
      x: left, y: 3, w: textWidth, h: 0.48, fontSize: 15, valign: "top",
      color: palette.muted, fit: "shrink", margin: 0, ...textStyle(cover.subtitle),
    });
  }
  if (business) {
    slide.addShape(deck.ShapeType.rect, {
      x: left, y: 3.64, w: 1.4, h: 0.045,
      line: { transparency: 100 }, fill: { color: accent },
    });
  }
  if (cover.highlights) {
    const gap = 0.14;
    const width = Math.min(1.9, (textWidth - gap * (cover.highlights.length - 1)) / cover.highlights.length);
    for (const [index, label] of cover.highlights.entries()) {
      const x = left + index * (width + gap);
      slide.addShape(deck.ShapeType.roundRect, {
        x, y: 3.92, w: width, h: 0.34, rectRadius: 0.17,
        line: { transparency: 100 }, fill: { color: palette.tint },
      });
      slide.addText(label, {
        x: x + 0.06, y: 3.92, w: width - 0.12, h: 0.34, fontSize: 10,
        color: "244578", align: "center", fit: "shrink", margin: 0, ...textStyle(label),
      });
    }
  }
  if (cover.source) {
    slide.addText(cover.source, {
      x: left, y: 6.5, w: textWidth, h: 0.37, fontSize: 9,
      color: "5B6A85", fit: "shrink", margin: 0, ...textStyle(cover.source),
    });
  }
}

async function main() {
  const [planFile, ...args] = process.argv.slice(2);
  if (!planFile || args.length && (args.length !== 2 || args[0] !== "--font-root"))
    throw new Error("Usage: node skills/ontoplato-report/scripts/render.cjs work/slides.json [--font-root /usr/share/fonts/truetype]");
  const plan = planSchema.parse(JSON.parse(fs.readFileSync(planFile, "utf8")));
  const referenced = references(parseProductMarkdown(fs.readFileSync(plan.report, "utf8")));
  const used = new Set(plan.slides.flatMap(entry => entry.layout === "chart" ? [entry.chart] : entry.layout === "table" ? [entry.dataset] : []));
  const missing = [...referenced].filter(file => (file.endsWith(".chart.json") || file.endsWith(".dataset.json")) && !used.has(file));
  if (missing.length) throw new Error(`Report sources missing from slides:\n${missing.join("\n")}`);
  const fontRoot = args[1] ?? FONT_ROOT;
  const missingFonts = FONT_FILES.filter(file => !fs.existsSync(path.join(fontRoot, file)));
  if (missingFonts.length) {
    throw new Error(
      `Required font files are missing under font root "${fontRoot}": ${missingFonts.join(", ")}. ` +
      `Expected relative paths: ${FONT_FILES.join(", ")}. ` +
      `Pass --font-root <dir> pointing to a directory containing those relative paths (e.g. node scripts/render.cjs work/slides.json --font-root /path/to/font-root).`,
    );
  }
  const fontBuffers = FONT_FILES.map(file => fs.readFileSync(path.join(fontRoot, file)));
  const skillRoot = path.resolve(__dirname, "..");
  const echarts = createRequire(path.join(skillRoot, "vendor/echarts.cjs"))(path.join(skillRoot, "vendor/echarts.cjs"));
  await initWasm(Buffer.from(fs.readFileSync(path.join(skillRoot, "vendor/resvg.wasm.b64"), "utf8"), "base64"));
  const theme = JSON.parse(fs.readFileSync(path.join(skillRoot, "resources/chart-theme.json"), "utf8"));
  const deck = new PptxGenJS();
  deck.layout = "LAYOUT_WIDE";
  deck.title = plan.title;
  deck.subject = plan.report;
  deck.author = "Ontomato";
  deck.theme = { headFontFace: FONT_FAMILY, bodyFontFace: FONT_FAMILY, lang: "zh-CN" };
  if (plan.cover !== false) addCover(deck, plan.cover ?? { title: plan.title.slice(0, 120), style: "business" });
  for (const entry of plan.slides) {
    const source = entry.layout === "chart" ? entry.chart : entry.layout === "table" ? entry.dataset : plan.report;
    if (source !== plan.report && !referenced.has(source)) throw new Error(`Source is not referenced by ${plan.report}: ${source}`);
    if (entry.layout === "text") {
      const capacity = entry.emphasis === "caution" ? 6 : 4;
      for (let offset = 0; offset < entry.bullets.length; offset += capacity) {
        const slide = deck.addSlide();
        applyPage(slide, deck, source);
        addHeading(slide, deck, entry);
        addTextPage(slide, deck, entry, entry.bullets.slice(offset, offset + capacity), offset);
      }
      continue;
    }
    const slide = deck.addSlide();
    if (entry.layout !== "table") {
      applyPage(slide, deck, source);
      addHeading(slide, deck, entry);
    }
    if (entry.layout === "summary") {
      addSummary(slide, deck, entry);
    } else if (entry.layout === "chart") {
      const file = JSON.parse(fs.readFileSync(source, "utf8"));
      const option = file && typeof file === "object" && !Array.isArray(file) && "ontomato" in file
        ? reportChartOption(file, theme, process.env.ONTOMATO_LANGUAGE)
        : { ok: true, option: chartAxisBounds(chartBrandColors(file, theme), 560) };
      if (!option.ok) throw new Error(`Cannot render ${source}: ${option.reason}`);
      const drawn = option.option;
      for (const resource of chartMapNames(drawn)) echarts.registerMap(resource, await chartMapGeojson(resource));
      drawn.animation = false;
      drawn.textStyle = { fontFamily: FONT_FAMILY, ...drawn.textStyle };
      const y = bodyStart(entry);
      const width = entry.notes ? 7.3 : bodyWidth;
      const height = 6.72 - y;
      const chart = echarts.init(null, theme, { renderer: "svg", ssr: true,
        width: Math.round(width * 120), height: Math.round(height * 120) });
      chart.setOption(drawn);
      const svg = chart.renderToSVGString();
      chart.dispose();
      const image = renderPng(svg, { fontBuffers, loadSystemFonts: false, defaultFontFamily: FONT_FAMILY,
        sansSerifFamily: FONT_FAMILY, monospaceFamily: ARABIC_FONT });
      slide.addImage({ data: image, x: bodyX, y, w: width, h: height });
      if (entry.notes) {
        addPoints(slide, deck, entry.notes, { x: bodyX + 7.75, y: y + 0.15, w: 4.15, h: height - 0.15 });
      }
    } else {
      const data = storedDataset(JSON.parse(fs.readFileSync(source, "utf8")));
      const [start, end] = entry.range ?? [0, data.rows.length];
      if (start > end || end > data.rows.length) throw new Error(`Invalid table range: ${start}–${end}/${data.rows.length}`);
      if ((start !== 0 || end !== data.rows.length) && !entry.summary) throw new Error("A table subset must have an explicit summary label");
      const cell = value => value === null ? "null" : typeof value === "object" ? JSON.stringify(value) : String(value);
      const rows = [data.columns.map(column => ({ text: column.label, options: {
        bold: true, fill: { color: palette.soft }, color: palette.muted, ...textStyle(column.label) } })),
        ...data.rows.slice(start, end).map(row => data.columns.map(column => {
          const text = cell(row[column.key]);
          return { text, options: { ...textStyle(text),
            align: typeof row[column.key] === "number" ? "right" : "left" } };
        }))];
      const y = bodyStart(entry);
      const rule = { type: "solid", color: palette.line, pt: 0.6 };
      slide.addTable(rows, { x: bodyX, y, w: bodyWidth, fontFace: FONT_FAMILY, fontSize: 13,
        fill: { color: palette.canvas }, color: palette.ink, valign: "mid",
        border: [rule, { type: "none" }, rule, { type: "none" }], margin: [0.07, 0.12, 0.07, 0.12],
        autoPage: true, autoPageRepeatHeader: true, autoPageHeaderRows: 1, autoPageSlideStartY: y,
        slideMargin: [0.5, 0.71, 0.78, bodyX] });
      const note = [source, `${start}–${end}/${data.rows.length}`, entry.summary,
        data.truncation && `${data.truncation.truncationHint} (rowLimit=${data.truncation.rowLimit})`].filter(Boolean).join(" · ");
      for (const page of [slide, ...slide.newAutoPagedSlides]) {
        addHeading(page, deck, entry);
        applyPage(page, deck, note);
      }
    }
  }
  const output = plan.report.replace(/\.md$/i, ".pptx");
  await deck.writeFile({ fileName: output });
  console.log(output);
}

main().catch((error) => {
  console.error(`✗ ${error instanceof Error ? error.message : String(error)}`);
  process.exit(1);
});
