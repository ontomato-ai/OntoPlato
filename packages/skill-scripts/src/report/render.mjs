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
const heading = { title: z.string().min(1), takeaway: z.string().optional() };
const planSchema = z.object({
  report: workspacePath.refine(value => /\.md$/i.test(value)),
  title: z.string().min(1),
  cover: z.union([z.literal(false), z.object({
    title: z.string().trim().min(1).max(120),
    subtitle: z.string().trim().max(160).optional(),
    style: z.enum(["business", "minimal"]).default("business"),
    accent: z.string().regex(/^#[0-9a-f]{6}$/i).optional(),
    image: stagedSessionFileSchema.shape.path.optional(),
  }).strict()]).optional(),
  slides: z.array(z.discriminatedUnion("layout", [
    z.object({ ...heading, layout: z.literal("text"), bullets: z.array(z.string()).min(1) }).strict(),
    z.object({ ...heading, layout: z.literal("summary"), metric: summaryMetric,
      bullets: z.array(z.string().trim().min(1).max(150)).min(1).max(3) }).strict(),
    z.object({ ...heading, layout: z.literal("chart"), chart: workspacePath.refine(value => value.endsWith(".chart.json")) }).strict(),
    z.object({ ...heading, layout: z.literal("table"), dataset: workspacePath.refine(value => value.endsWith(".dataset.json")),
      range: z.tuple([z.number().int().nonnegative(), z.number().int().nonnegative()]).optional(),
      summary: z.string().min(1).optional() }).strict(),
  ])).min(1),
}).strict();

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

const DEFAULT_PALETTE = { canvas: "F8F8F8", ink: "080808", muted: "666666",
  line: "E3E3E3", cover: "102543", tint: "EAF2FE", coverText: "D8E8FE" };

function applyPage(slide, deck, palette, source) {
  slide.background = { color: palette.canvas };
  slide.addShape(deck.ShapeType.rect, { x: 0.65, y: 6.79, w: 12.02, h: 0.012,
    line: { transparency: 100 }, fill: { color: palette.line } });
  slide.addText(source, { x: 0.65, y: 6.9, w: 11.1, h: 0.38, fontSize: 9, margin: 0,
    color: palette.muted, fit: "shrink", ...textStyle(source) });
  slide.addText(String(deck.slides.indexOf(slide) + 1), { x: 12.05, y: 6.9, w: 0.6, h: 0.38,
    fontSize: 9, margin: 0, align: "right", color: palette.muted });
}

function addHeading(slide, entry, color) {
  slide.addText(entry.title, { x: 0.65, y: 0.42, w: 12.0, h: 0.7, fontSize: 30, bold: true,
    margin: 0, color, fit: "shrink", ...textStyle(entry.title) });
  if (entry.takeaway) slide.addText(entry.takeaway, { x: 0.65, y: 1.18, w: 12.0, h: 0.45,
    fontSize: 15, margin: 0, color: DEFAULT_PALETTE.muted, fit: "shrink", ...textStyle(entry.takeaway) });
}

function addBullets(slide, entry, palette) {
  const hasMetric = entry.layout === "summary";
  if (hasMetric) {
    slide.addText(entry.metric.value, { x: 0.65, y: 2.2, w: 4.56, h: 1.47, margin: 0,
      bold: true, fontSize: 66, fit: "shrink", color: palette.accent, ...textStyle(entry.metric.value) });
    slide.addText(entry.metric.label, { x: 0.65, y: 3.74, w: 4.56, h: 1.05, margin: 0,
      fontSize: 22, valign: "top", fit: "shrink", color: palette.ink, ...textStyle(entry.metric.label) });
  }
  const body = entry.bullets.map(bullet => `• ${bullet}`).join("\n\n");
  slide.addText(body, { x: hasMetric ? 5.75 : 0.68, y: hasMetric ? 2.25 : 2.05,
    w: hasMetric ? 6.65 : 11.8, h: 4.25, margin: 0, fontSize: hasMetric ? 20 : 23,
    color: palette.ink, valign: "top", fit: "shrink", ...textStyle(body) });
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

function coverArtwork(accent) {
  const levels = [[92, 367, 106, 164], [205, 284, 106, 247], [318, 208, 106, 323], [431, 125, 106, 406]];
  const bars = levels.map(([x, y, w, h], i) =>
    `<path d="M${x} ${y}h${w}v${h}h-${w}z" fill="#${accent}" fill-opacity="${0.35 + i * 0.16}" stroke="#BADEFF" stroke-opacity=".65"/>`).join("");
  const grid = Array.from({ length: 15 }, (_, i) =>
    `<path d="M${i * 44} 0v680 M0 ${i * 48}h640" stroke="#A1C9FB" stroke-opacity=".15"/>`).join("");
  return renderPng(`<svg xmlns="http://www.w3.org/2000/svg" width="640" height="680" viewBox="0 0 640 680">
    <defs><linearGradient id="fade" x2="100%" y2="100%" gradientUnits="objectBoundingBox">
      <stop stop-color="#173C65"/><stop offset="1" stop-color="#102543"/></linearGradient></defs>
    <path d="M0 0h640v680H0z" fill="url(#fade)"/>${grid}
    <circle cx="448" cy="171" r="117" fill="none" stroke="#DBEAFE" stroke-opacity=".6" stroke-width="2"/>
    <circle cx="448" cy="171" r="86" fill="none" stroke="#DBEAFE" stroke-opacity=".4" stroke-width="2"/>
    ${bars}<path d="M66 531h511" stroke="#DBEAFE" stroke-width="2"/>
    <path d="M92 562h178 M92 583h96 M92 604h129" stroke="#DBEAFE" stroke-opacity=".5" stroke-width="2"/>
    </svg>`);
}

function addCover(deck, cover, palette) {
  const slide = deck.addSlide();
  const dark = cover.style === "business";
  const ink = palette.ink;
  const accent = cover.accent?.slice(1).toUpperCase() ?? palette.accent;
  slide.background = { color: dark ? palette.cover : palette.canvas };
  const textWidth = cover.image ? 5.75 : dark ? 4.75 : 10.7;
  if (dark && !cover.image)
    slide.addImage({ data: coverArtwork(accent), x: 6.28, y: 0, w: 7.05, h: 7.5 });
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
  slide.addShape(deck.ShapeType.rect, {
    x: 0.83, y: 2.13, w: 0.12, h: 2.85,
    line: { transparency: 100 }, fill: { color: accent },
  });
  slide.addText(cover.title, {
    x: 1.25, y: 2.2, w: textWidth, h: 1.65, fontSize: 38, bold: true,
    color: dark ? "FFFFFF" : ink, fit: "shrink", margin: 0, ...textStyle(cover.title),
  });
  if (cover.subtitle) {
    slide.addText(cover.subtitle, {
      x: 1.25, y: 4.1, w: textWidth, h: 0.8, fontSize: 20,
      color: dark ? palette.coverText : palette.muted, fit: "shrink", margin: 0, ...textStyle(cover.subtitle),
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
  const palette = { ...DEFAULT_PALETTE, accent: theme.color[0].slice(1).toUpperCase() };
  if (plan.cover !== false) addCover(deck, plan.cover ?? { title: plan.title.slice(0, 120), style: "business" }, palette);
  for (const entry of plan.slides) {
    const source = entry.layout === "chart" ? entry.chart : entry.layout === "table" ? entry.dataset : plan.report;
    if (source !== plan.report && !referenced.has(source)) throw new Error(`Source is not referenced by ${plan.report}: ${source}`);
    const slide = deck.addSlide();
    if (entry.layout !== "table") {
      applyPage(slide, deck, palette, source);
      addHeading(slide, entry, palette.ink);
    }
    if (entry.layout === "text" || entry.layout === "summary") {
      addBullets(slide, entry, palette);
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
      const chart = echarts.init(null, theme, { renderer: "svg", ssr: true, width: 1440, height: 560 });
      chart.setOption(drawn);
      const svg = chart.renderToSVGString();
      chart.dispose();
      const image = renderPng(svg, { fontBuffers, loadSystemFonts: false, defaultFontFamily: FONT_FAMILY,
        sansSerifFamily: FONT_FAMILY, monospaceFamily: ARABIC_FONT });
      slide.addImage({ data: image, x: 0.65, y: 1.82, w: 12.0, h: 4.67 });
    } else {
      const data = storedDataset(JSON.parse(fs.readFileSync(source, "utf8")));
      const [start, end] = entry.range ?? [0, data.rows.length];
      if (start > end || end > data.rows.length) throw new Error(`Invalid table range: ${start}–${end}/${data.rows.length}`);
      if ((start !== 0 || end !== data.rows.length) && !entry.summary) throw new Error("A table subset must have an explicit summary label");
      const cell = value => value === null ? "null" : typeof value === "object" ? JSON.stringify(value) : String(value);
      const rows = [data.columns.map(column => ({ text: column.label, options: {
        bold: true, fill: { color: palette.tint }, color: palette.ink, ...textStyle(column.label) } })),
        ...data.rows.slice(start, end).map(row => data.columns.map(column => {
          const text = cell(row[column.key]);
          return { text, options: textStyle(text) };
        }))];
      slide.addTable(rows, { x: 0.65, y: 1.82, w: 12.0, h: 4.67, fontFace: FONT_FAMILY, fontSize: 14,
        border: { type: "solid", color: "CCCCCC", pt: 0.5 }, margin: 0.08,
        autoPage: true, autoPageRepeatHeader: true, autoPageHeaderRows: 1, autoPageSlideStartY: 1.82, slideMargin: [0.5, 0.5, 0.95, 0.5] });
      const note = [source, `${start}–${end}/${data.rows.length}`, entry.summary,
        data.truncation && `${data.truncation.truncationHint} (rowLimit=${data.truncation.rowLimit})`].filter(Boolean).join(" · ");
      for (const page of [slide, ...slide.newAutoPagedSlides]) {
        addHeading(page, entry, palette.ink);
        applyPage(page, deck, palette, note);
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
