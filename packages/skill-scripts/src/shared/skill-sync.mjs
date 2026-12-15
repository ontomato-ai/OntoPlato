// Keeps an external Agent's installed OntoPlato skills in step with the instance they connect to.
// Built-in skills ship with the server, so the instance's copy is authoritative: an installed skill whose
// copy differs is replaced as a whole. Only skills already installed beside the running one are updated.
import fs from "node:fs";
import path from "node:path";

const MARKER = ".ontoplato-sync.json";
// Skill names as the platform registers them; anything else from the instance never becomes a local path.
const SKILL_NAME = /^[a-z0-9]+(?:-[a-z0-9]+)*$/u;
// Root files that belong to this machine: the sync marker and the user's own connection settings.
const LOCAL_FILES = new Set([MARKER, "application.yml"]);

/** `zh` when the skill's title is Chinese; every built-in zh skill has a Chinese title and every en skill an English one. */
export function skillLanguage(skillDir) {
  const text = fs.readFileSync(path.join(skillDir, "SKILL.md"), "utf8").replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/u, "");
  const title = text.match(/^# (.+)$/mu)?.[1] ?? "";
  return /\p{Script=Han}/u.test(title) ? "zh" : "en";
}

/** Installed copies only: a skill inside an OntoPlato source checkout is built from source and never synced. */
function isInstalledCopy(skillDir) {
  return (
    fs.existsSync(path.join(skillDir, "SKILL.md")) &&
    !fs.existsSync(path.join(skillDir, "../../../packages/skill-scripts/build.mjs"))
  );
}

async function getJson(url, headers, fetchImpl) {
  const response = await fetchImpl(url, { headers, redirect: "error" });
  if (response.status === 404) return null;
  const text = await response.text();
  if (!response.ok) {
    throw new Error(`Checking OntoPlato skill updates failed: HTTP ${response.status} ${text.slice(0, 300)}`);
  }
  return JSON.parse(text);
}

function localFiles(dir, prefix = "") {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const relative = prefix + entry.name;
    if (entry.isDirectory()) return localFiles(path.join(dir, entry.name), `${relative}/`);
    return LOCAL_FILES.has(relative) ? [] : [relative];
  });
}

function sameFiles(dir, incoming) {
  const local = localFiles(dir);
  const expected = [...incoming.keys()].filter((file) => !LOCAL_FILES.has(file));
  return (
    local.length === expected.length &&
    local.every((file) => incoming.get(file)?.equals(fs.readFileSync(path.join(dir, file))))
  );
}

function writeMarker(dir, digest) {
  fs.writeFileSync(path.join(dir, MARKER), `${JSON.stringify({ digest })}\n`);
}

/** Replace `dir` with the instance's package unless only local files differ; returns whether content changed. */
function applyPackage(dir, files, digest) {
  const incoming = new Map(files.map((file) => [file.path, Buffer.from(file.content, "base64")]));
  if (sameFiles(dir, incoming)) {
    writeMarker(dir, digest);
    return false;
  }
  const staging = `${dir}.sync-${process.pid}`;
  fs.rmSync(staging, { recursive: true, force: true });
  for (const [file, bytes] of incoming) {
    if (LOCAL_FILES.has(file)) continue;
    const target = path.resolve(staging, file);
    if (!target.startsWith(staging + path.sep)) throw new Error(`Refusing skill file outside the package: ${file}`);
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(target, bytes);
  }
  const config = path.join(dir, "application.yml");
  if (fs.existsSync(config)) fs.copyFileSync(config, path.join(staging, "application.yml"));
  writeMarker(staging, digest);
  const previous = `${dir}.previous-${process.pid}`;
  fs.renameSync(dir, previous);
  fs.renameSync(staging, dir);
  fs.rmSync(previous, { recursive: true, force: true });
  return true;
}

function markedDigest(dir) {
  const marker = path.join(dir, MARKER);
  return fs.existsSync(marker) ? JSON.parse(fs.readFileSync(marker, "utf8")).digest : undefined;
}

/**
 * Bring the installed built-in skills beside `skillDir` up to the instance at `rootUrl`.
 * Skipped inside platform-hosted runs, for source checkouts, without credentials, and against
 * instances that predate the platform-skills endpoint. Throws when the running skill itself changed,
 * because the instructions the Agent already read may no longer match its scripts.
 */
export async function syncInstalledSkills({ env = process.env, skillDir, rootUrl, headers, fetchImpl = fetch }) {
  if (
    !skillDir ||
    env.ONTOMATO_SKILL_SCENARIO === "platform" ||
    !(headers["X-API-Key"] || headers.tk) ||
    !isInstalledCopy(skillDir)
  ) {
    return;
  }
  const versions = new Map();
  const versionsFor = async (language) => {
    if (!versions.has(language)) {
      const body = await getJson(`${rootUrl}/api/platform-skills?language=${language}`, headers, fetchImpl);
      if (body?.skills.some((skill) => !SKILL_NAME.test(skill.id))) {
        throw new Error(`The OntoPlato instance listed an invalid skill name: ${JSON.stringify(body.skills.map((skill) => skill.id))}`);
      }
      versions.set(language, body && new Map(body.skills.map((skill) => [skill.id, skill.digest])));
    }
    return versions.get(language);
  };
  const current = await versionsFor(skillLanguage(skillDir));
  if (!current) return;

  const installRoot = path.dirname(skillDir);
  const updated = [];
  for (const id of current.keys()) {
    const dir = path.join(installRoot, id);
    if (!fs.existsSync(path.join(dir, "SKILL.md"))) continue;
    const language = skillLanguage(dir);
    const digest = (await versionsFor(language)).get(id);
    if (markedDigest(dir) === digest) continue;
    const pkg = await getJson(
      `${rootUrl}/api/platform-skills/${encodeURIComponent(id)}?language=${language}`,
      headers,
      fetchImpl,
    );
    if (applyPackage(dir, pkg.files, digest)) updated.push(id);
  }
  if (!updated.length) return;
  const summary = `OntoPlato skills were updated to match ${rootUrl}: ${updated.join(", ")}.`;
  if (updated.includes(path.basename(skillDir))) {
    throw new Error(
      `${summary} Read ${path.join(skillDir, "SKILL.md")} again, then rerun the command: the instructions you followed may have changed.`,
    );
  }
  console.error(`${summary} Read their SKILL.md again before using them.`);
}
