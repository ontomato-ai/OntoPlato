import JSZip from "jszip";
import type { TableData } from "@ontomato/foundation-ui/preview";
import { OFFICE_ZIP_LIMITS } from "./office-preview-limits";

/** The largest workbook the preview opens, and how much of each sheet it shows. */
export const XLSX_INPUT_LIMIT_BYTES = 8_388_608;
export const XLSX_PREVIEW_MAX_ROWS = 1_000;
export const XLSX_PREVIEW_MAX_COLUMNS = 50;

export class XlsxTooLargeError extends Error {}

export interface XlsxSheet {
  name: string;
  /** The first row is the header, as in the CSV preview; null for a sheet without cells. */
  table: TableData | null;
  /** The sheet has more rows or columns than the preview shows. */
  truncated: boolean;
}

const MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
const REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships";

/** Built-in number formats that show a date or a time (ECMA-376 18.8.30). */
const DATE_FORMAT_IDS = new Set([14, 15, 16, 17, 18, 19, 20, 21, 22, 45, 46, 47]);
const TIME_ONLY_FORMAT_IDS = new Set([18, 19, 20, 21, 45, 46, 47]);

/** JSZip documents `ZipObject#internalStream`, which its type declarations leave out. */
interface InflatingStream {
  on(event: "data", listener: (chunk: Uint8Array) => void): InflatingStream;
  on(event: "error", listener: (error: Error) => void): InflatingStream;
  on(event: "end", listener: () => void): InflatingStream;
  pause(): InflatingStream;
  resume(): InflatingStream;
}
type StreamingEntry = JSZip.JSZipObject & { internalStream(type: "uint8array"): InflatingStream };

/** Reads an entry of the package, refusing one that inflates past the shared Office budget. */
async function entryText(zip: JSZip, path: string, budget: { left: number }): Promise<string | null> {
  const entry = zip.file(path) as StreamingEntry | null;
  if (!entry) return null;
  const chunks: Uint8Array[] = [];
  await new Promise<void>((resolve, reject) => {
    const stream = entry.internalStream("uint8array");
    stream
      .on("data", (chunk) => {
        budget.left -= chunk.length;
        if (budget.left < 0) {
          stream.pause();
          reject(new XlsxTooLargeError(path));
          return;
        }
        chunks.push(chunk);
      })
      .on("error", reject)
      .on("end", () => resolve())
      .resume();
  });
  const bytes = new Uint8Array(chunks.reduce((total, chunk) => total + chunk.length, 0));
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.length;
  }
  return new TextDecoder().decode(bytes);
}

const xml = (text: string) => new DOMParser().parseFromString(text, "application/xml");
const children = (node: Element | Document, ns: string, local: string) => Array.from(node.getElementsByTagNameNS(ns, local));
const textOf = (node: Element) => children(node, MAIN_NS, "t")
  .filter((t) => t.parentElement?.localName !== "rPh")
  .map((t) => t.textContent ?? "")
  .join("");

/** Zero-based column of a cell reference such as `AB12`. */
function columnIndex(reference: string) {
  let index = 0;
  for (const char of reference) {
    const code = char.charCodeAt(0);
    if (code < 65 || code > 90) break;
    index = index * 26 + code - 64;
  }
  return index - 1;
}

function resolveTarget(target: string) {
  const path = target.startsWith("/") ? target.slice(1) : `xl/${target}`;
  const parts: string[] = [];
  for (const part of path.split("/")) {
    if (part === "..") parts.pop();
    else if (part !== ".") parts.push(part);
  }
  return parts.join("/");
}

/** Which style indexes show numbers as dates, and which of those as times of day only. */
function dateStyles(styles: Document | null) {
  const date = new Set<number>();
  const timeOnly = new Set<number>();
  if (!styles) return { date, timeOnly };
  const custom = new Map(children(styles, MAIN_NS, "numFmt").map((format) => [
    Number(format.getAttribute("numFmtId")), format.getAttribute("formatCode") ?? "",
  ]));
  const cellXfs = children(styles, MAIN_NS, "cellXfs")[0];
  const formats = cellXfs ? children(cellXfs, MAIN_NS, "xf") : [];
  formats.forEach((format, index) => {
    const id = Number(format.getAttribute("numFmtId") ?? 0);
    const code = custom.get(id);
    // Quoted text, escapes and bracketed colours or locales are not date tokens.
    const tokens = code?.replace(/"[^"]*"|\\.|\[[^\]]*\]/g, "") ?? "";
    if (DATE_FORMAT_IDS.has(id) || /[ymd]/i.test(tokens)) date.add(index);
    else if (/[hs]/i.test(tokens)) {
      date.add(index);
      timeOnly.add(index);
    }
    if (TIME_ONLY_FORMAT_IDS.has(id)) timeOnly.add(index);
  });
  return { date, timeOnly };
}

const pad = (value: number) => String(value).padStart(2, "0");
/** A serial date in the workbook's date system as `YYYY-MM-DD`, with the time when it has one. */
function serialDate(serial: number, date1904: boolean, timeOnly: boolean) {
  const epoch = date1904 ? Date.UTC(1904, 0, 1) : Date.UTC(1899, 11, 30);
  const moment = new Date(epoch + Math.round(serial * 86_400_000));
  const time = `${pad(moment.getUTCHours())}:${pad(moment.getUTCMinutes())}:${pad(moment.getUTCSeconds())}`;
  if (timeOnly) return time;
  const day = `${moment.getUTCFullYear()}-${pad(moment.getUTCMonth() + 1)}-${pad(moment.getUTCDate())}`;
  return serial % 1 === 0 ? day : `${day} ${time}`;
}

/**
 * The sheets of an .xlsx workbook in tab order, each as the values saved with the file (a formula shows the result Excel
 * stored, not the formula), the first `maxRows` rows and `maxColumns` columns of each.
 */
export async function readXlsxSheets(
  bytes: ArrayBuffer,
  limits = { maxRows: XLSX_PREVIEW_MAX_ROWS, maxColumns: XLSX_PREVIEW_MAX_COLUMNS },
): Promise<XlsxSheet[]> {
  if (bytes.byteLength > XLSX_INPUT_LIMIT_BYTES) throw new XlsxTooLargeError("workbook");
  const zip = await JSZip.loadAsync(bytes);
  if (Object.keys(zip.files).length > OFFICE_ZIP_LIMITS.maxEntries) throw new XlsxTooLargeError("entries");
  const budget = { left: OFFICE_ZIP_LIMITS.maxUncompressedSize };
  const read = async (path: string) => {
    const text = await entryText(zip, path, budget);
    return text === null ? null : xml(text);
  };
  const workbook = await read("xl/workbook.xml");
  if (!workbook) throw new Error("Not an .xlsx workbook");
  const relations = await read("xl/_rels/workbook.xml.rels");
  const targets = new Map((relations ? children(relations, PACKAGE_REL_NS, "Relationship") : []).map((relation) => [
    relation.getAttribute("Id"), resolveTarget(relation.getAttribute("Target") ?? ""),
  ]));
  const shared = await read("xl/sharedStrings.xml");
  const strings = shared ? children(shared, MAIN_NS, "si").map(textOf) : [];
  const styles = dateStyles(await read("xl/styles.xml"));
  const properties = children(workbook, MAIN_NS, "workbookPr")[0];
  const date1904 = ["1", "true"].includes(properties?.getAttribute("date1904") ?? "");

  const sheets: XlsxSheet[] = [];
  for (const sheet of children(workbook, MAIN_NS, "sheet")) {
    const name = sheet.getAttribute("name") ?? "";
    const target = targets.get(sheet.getAttributeNS(REL_NS, "id"));
    const document = target ? await read(target) : null;
    const grid: string[][] = [];
    const values: (number | string | null)[][] = [];
    let truncated = false;
    let width = 0;
    for (const row of document ? children(document, MAIN_NS, "row") : []) {
      const rowIndex = Number(row.getAttribute("r") ?? grid.length + 1) - 1;
      if (rowIndex >= limits.maxRows) {
        truncated = true;
        break;
      }
      const cells: string[] = [];
      const cellValues: (number | string | null)[] = [];
      children(row, MAIN_NS, "c").forEach((cell, position) => {
        const reference = cell.getAttribute("r");
        const column = reference ? columnIndex(reference) : position;
        if (column >= limits.maxColumns) {
          truncated = true;
          return;
        }
        const type = cell.getAttribute("t") ?? "n";
        const raw = children(cell, MAIN_NS, "v")[0]?.textContent ?? "";
        const style = Number(cell.getAttribute("s") ?? 0);
        let text = raw;
        let value: number | string | null = raw === "" ? null : raw;
        if (type === "s") text = value = strings[Number(raw)] ?? "";
        else if (type === "inlineStr") text = value = textOf(cell);
        else if (type === "b") text = value = raw === "1" ? "TRUE" : "FALSE";
        else if (type === "n" && raw !== "") {
          const number = Number(raw);
          if (styles.date.has(style)) text = value = serialDate(number, date1904, styles.timeOnly.has(style));
          else value = number;
        }
        cells[column] = text;
        cellValues[column] = value;
        width = Math.max(width, column + 1);
      });
      grid[rowIndex] = cells;
      values[rowIndex] = cellValues;
    }
    const rows = Array.from({ length: grid.length }, (_, index) =>
      Array.from({ length: width }, (_, column) => grid[index]?.[column] ?? ""));
    const rowValues = Array.from({ length: values.length }, (_, index) =>
      Array.from({ length: width }, (_, column) => values[index]?.[column] ?? null));
    sheets.push({
      name,
      table: rows.length ? { columns: rows[0]!, rows: rows.slice(1), values: rowValues.slice(1) } : null,
      truncated,
    });
  }
  return sheets;
}
