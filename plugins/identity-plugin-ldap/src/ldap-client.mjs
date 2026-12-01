import net from "node:net";
import tls from "node:tls";
import { PluginContractError } from "@ontomato/identity-plugin-sdk";

// Minimal RFC 4511 LDAPv3 BER encoder/decoder supporting Simple Bind and Search over ldap:// and ldaps://.

export function escapeDnValue(value) {
  const str = String(value);
  let out = "";
  for (let i = 0; i < str.length; i += 1) {
    const ch = str[i];
    if (ch === "\0") {
      out += "\\00";
    } else if (
      ch === "\\" ||
      ch === "," ||
      ch === "+" ||
      ch === '"' ||
      ch === "<" ||
      ch === ">" ||
      ch === ";" ||
      ch === "=" ||
      (i === 0 && (ch === " " || ch === "#")) ||
      (i === str.length - 1 && ch === " ")
    ) {
      out += `\\${ch}`;
    } else {
      out += ch;
    }
  }
  return out;
}

export function escapeFilterValue(value) {
  return String(value).replace(/[\\*()\0]/g, (ch) => {
    const hex = ch.charCodeAt(0).toString(16).padStart(2, "0");
    return `\\${hex}`;
  });
}

function encodeLength(len) {
  if (len < 0x80) return Buffer.from([len]);
  const bytes = [];
  let n = len;
  while (n > 0) {
    bytes.unshift(n & 0xff);
    n >>>= 8;
  }
  return Buffer.from([0x80 | bytes.length, ...bytes]);
}

function encodeTlv(tag, valueBuf) {
  return Buffer.concat([Buffer.from([tag]), encodeLength(valueBuf.length), valueBuf]);
}

function encodeInteger(num, tag = 0x02) {
  if (num === 0) return encodeTlv(tag, Buffer.from([0]));
  const bytes = [];
  let n = num;
  while (n > 0) {
    bytes.unshift(n & 0xff);
    n >>>= 8;
  }
  if (bytes[0] & 0x80) bytes.unshift(0x00);
  return encodeTlv(tag, Buffer.from(bytes));
}

function encodeOctetString(str, tag = 0x04) {
  return encodeTlv(tag, Buffer.from(String(str), "utf8"));
}

function encodeSequence(parts, tag = 0x30) {
  return encodeTlv(tag, Buffer.concat(parts));
}

export function encodeBindRequest(messageId, dn, password) {
  const bindOp = encodeSequence(
    [
      encodeInteger(3), // LDAPv3
      encodeOctetString(dn),
      encodeOctetString(password, 0x80), // simple auth choice [0]
    ],
    0x60
  );
  return encodeSequence([encodeInteger(messageId), bindOp]);
}

export function encodeUnbindRequest(messageId) {
  return encodeSequence([encodeInteger(messageId), Buffer.from([0x42, 0x00])]);
}

/** Encodes a simple RFC 4515 filter: supports (attr=val), (&(...)(...)), (|(...)(...)), (!(...)). */
function encodeFilter(rawFilter) {
  const f = rawFilter.trim();
  const inner = f.startsWith("(") && f.endsWith(")") ? f.slice(1, -1).trim() : f;
  if (inner.startsWith("&") || inner.startsWith("|")) {
    const tag = inner.startsWith("&") ? 0xa0 : 0xa1;
    const subfilters = splitBalancedFilters(inner.slice(1).trim()).map(encodeFilter);
    return encodeSequence(subfilters, tag);
  }
  if (inner.startsWith("!")) {
    return encodeSequence([encodeFilter(inner.slice(1).trim())], 0xa2);
  }
  const eqIdx = inner.indexOf("=");
  if (eqIdx <= 0) {
    throw new Error(`Unsupported LDAP search filter: ${rawFilter}`);
  }
  const attr = inner.slice(0, eqIdx).trim();
  const val = inner.slice(eqIdx + 1);
  if (val === "*") {
    return encodeOctetString(attr, 0x87); // present
  }
  if (val.includes("*")) {
    const parts = val.split("*");
    const subParts = [];
    if (parts[0]) subParts.push(encodeOctetString(unescapeFilterValue(parts[0]), 0x80));
    for (let i = 1; i < parts.length - 1; i += 1) {
      if (parts[i]) subParts.push(encodeOctetString(unescapeFilterValue(parts[i]), 0x81));
    }
    if (parts[parts.length - 1]) {
      subParts.push(encodeOctetString(unescapeFilterValue(parts[parts.length - 1]), 0x82));
    }
    return encodeSequence([encodeOctetString(attr), encodeSequence(subParts)], 0xa4);
  }
  return encodeSequence([encodeOctetString(attr), encodeOctetString(unescapeFilterValue(val))], 0xa3);
}

function unescapeFilterValue(val) {
  return val.replace(/\\([0-9a-fA-F]{2})/g, (_, hex) => String.fromCharCode(parseInt(hex, 16)));
}

function splitBalancedFilters(str) {
  const result = [];
  let depth = 0;
  let start = -1;
  for (let i = 0; i < str.length; i += 1) {
    if (str[i] === "(") {
      if (depth === 0) start = i;
      depth += 1;
    } else if (str[i] === ")") {
      depth -= 1;
      if (depth === 0 && start >= 0) {
        result.push(str.slice(start, i + 1));
        start = -1;
      }
    }
  }
  return result;
}

export function encodeSearchRequest(messageId, { baseDn, scope = 2, sizeLimit = 2, timeLimit = 10, filter, attributes = [] }) {
  const attrSeq = encodeSequence(attributes.map((a) => encodeOctetString(a)));
  const searchOp = encodeSequence(
    [
      encodeOctetString(baseDn),
      encodeInteger(scope, 0x0a), // 0=base, 1=onelevel, 2=sub
      encodeInteger(0, 0x0a), // neverDerefAliases
      encodeInteger(sizeLimit),
      encodeInteger(timeLimit),
      encodeTlv(0x01, Buffer.from([0x00])), // typesOnly = false
      encodeFilter(filter),
      attrSeq,
    ],
    0x63
  );
  return encodeSequence([encodeInteger(messageId), searchOp]);
}

export function decodeTlv(buf, offset = 0) {
  if (offset + 2 > buf.length) return null;
  const tag = buf[offset];
  const firstLen = buf[offset + 1];
  let len = 0;
  let valueStart = offset + 2;
  if ((firstLen & 0x80) === 0) {
    len = firstLen;
  } else {
    const numBytes = firstLen & 0x7f;
    if (numBytes === 0 || offset + 2 + numBytes > buf.length) return null;
    for (let i = 0; i < numBytes; i += 1) {
      len = (len << 8) | buf[offset + 2 + i];
    }
    valueStart = offset + 2 + numBytes;
  }
  const end = valueStart + len;
  if (end > buf.length) return null;
  return { tag, value: buf.subarray(valueStart, end), nextOffset: end };
}

function decodeChildren(buf) {
  const items = [];
  let offset = 0;
  while (offset < buf.length) {
    const tlv = decodeTlv(buf, offset);
    if (!tlv) break;
    items.push(tlv);
    offset = tlv.nextOffset;
  }
  return items;
}

function decodeInt(buf) {
  let n = 0;
  for (const byte of buf) {
    n = (n << 8) | byte;
  }
  return n;
}

function parseLdapMessage(tlv) {
  const parts = decodeChildren(tlv.value);
  const messageId = decodeInt(parts[0].value);
  const op = parts[1];
  if (op.tag === 0x61 || op.tag === 0x65) {
    const opParts = decodeChildren(op.value);
    const resultCode = decodeInt(opParts[0].value);
    const matchedDn = opParts[1] ? opParts[1].value.toString("utf8") : "";
    const diagnosticMessage = opParts[2] ? opParts[2].value.toString("utf8") : "";
    return { messageId, type: op.tag === 0x61 ? "bindResponse" : "searchDone", resultCode, matchedDn, diagnosticMessage };
  }
  if (op.tag === 0x64) {
    const opParts = decodeChildren(op.value);
    const dn = opParts[0].value.toString("utf8");
    const attrs = {};
    if (opParts[1]) {
      for (const attrSeq of decodeChildren(opParts[1].value)) {
        const pair = decodeChildren(attrSeq.value);
        const name = pair[0].value.toString("utf8").toLowerCase();
        const values = pair[1] ? decodeChildren(pair[1].value).map((v) => v.value.toString("utf8")) : [];
        attrs[name] = values;
      }
    }
    return { messageId, type: "searchEntry", dn, attributes: attrs };
  }
  return { messageId, type: "other", tag: op.tag };
}

async function openLdapConnection(urlStr, timeoutMs, rejectUnauthorized) {
  let parsed;
  try {
    parsed = new URL(urlStr);
  } catch {
    throw new PluginContractError(502, "PLUGIN_MISCONFIGURED", `Invalid LDAP_URL: ${urlStr}`, false);
  }
  const isTls = parsed.protocol === "ldaps:";
  if (!isTls && parsed.protocol !== "ldap:") {
    throw new PluginContractError(502, "PLUGIN_MISCONFIGURED", `Unsupported LDAP protocol: ${parsed.protocol}`, false);
  }
  const host = parsed.hostname;
  const port = parsed.port ? Number(parsed.port) : isTls ? 636 : 389;

  return new Promise((resolve, reject) => {
    const socket = isTls
      ? tls.connect({ host, port, rejectUnauthorized, servername: host })
      : net.connect({ host, port });

    const timer = setTimeout(() => {
      socket.destroy();
      reject(new PluginContractError(502, "UPSTREAM_UNAVAILABLE", `LDAP connect timed out after ${timeoutMs}ms`, true));
    }, timeoutMs);

    const onConnect = () => {
      clearTimeout(timer);
      socket.removeListener("error", onError);
      resolve(socket);
    };
    const onError = (err) => {
      clearTimeout(timer);
      socket.destroy();
      reject(new PluginContractError(502, "UPSTREAM_UNAVAILABLE", `LDAP connection failed: ${err.message}`, true));
    };
    socket.once(isTls ? "secureConnect" : "connect", onConnect);
    socket.once("error", onError);
  });
}

function createMessageReader(socket, timeoutMs) {
  let buffer = Buffer.alloc(0);
  const queue = [];
  let waiter = null;
  let closedErr = null;

  socket.on("data", (chunk) => {
    buffer = Buffer.concat([buffer, chunk]);
    while (buffer.length >= 2) {
      const tlv = decodeTlv(buffer, 0);
      if (!tlv) break;
      buffer = buffer.subarray(tlv.nextOffset);
      const msg = parseLdapMessage(tlv);
      if (waiter) {
        const w = waiter;
        waiter = null;
        clearTimeout(w.timer);
        w.resolve(msg);
      } else {
        queue.push(msg);
      }
    }
  });

  socket.on("error", (err) => {
    closedErr = new PluginContractError(502, "UPSTREAM_UNAVAILABLE", `LDAP socket error: ${err.message}`, true);
    if (waiter) {
      const w = waiter;
      waiter = null;
      clearTimeout(w.timer);
      w.reject(closedErr);
    }
  });

  socket.on("close", () => {
    if (!closedErr) {
      closedErr = new PluginContractError(502, "UPSTREAM_UNAVAILABLE", "LDAP server closed connection unexpectedly", true);
    }
    if (waiter) {
      const w = waiter;
      waiter = null;
      clearTimeout(w.timer);
      w.reject(closedErr);
    }
  });

  return function nextMessage() {
    if (queue.length > 0) return Promise.resolve(queue.shift());
    if (closedErr) return Promise.reject(closedErr);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        waiter = null;
        reject(new PluginContractError(502, "UPSTREAM_UNAVAILABLE", `LDAP read timed out after ${timeoutMs}ms`, true));
      }, timeoutMs);
      waiter = { resolve, reject, timer };
    });
  };
}

export async function simpleBind({ url, dn, password, timeoutMs = 5000, rejectUnauthorized = true }) {
  if (!dn || !password) {
    return { ok: false, errorCode: "INVALID_CREDENTIALS" };
  }
  const socket = await openLdapConnection(url, timeoutMs, rejectUnauthorized);
  const nextMessage = createMessageReader(socket, timeoutMs);
  try {
    socket.write(encodeBindRequest(1, dn, password));
    const resp = await nextMessage();
    if (resp.type !== "bindResponse") {
      throw new PluginContractError(502, "UPSTREAM_UNAVAILABLE", "Unexpected LDAP response to bind", true);
    }
    if (resp.resultCode === 0) {
      return { ok: true };
    }
    if (resp.resultCode === 49) {
      return { ok: false, errorCode: "INVALID_CREDENTIALS" };
    }
    if (resp.resultCode === 53 || resp.resultCode === 50) {
      return { ok: false, errorCode: "ACCOUNT_DISABLED" };
    }
    throw new PluginContractError(
      502,
      "UPSTREAM_UNAVAILABLE",
      `LDAP bind failed with resultCode=${resp.resultCode}: ${resp.diagnosticMessage}`,
      true
    );
  } finally {
    try {
      socket.write(encodeUnbindRequest(2));
    } catch {
      // ignore close write errors
    }
    socket.destroy();
  }
}

export async function searchEntries({
  url,
  bindDn,
  bindPassword,
  baseDn,
  filter,
  scope = 2,
  sizeLimit = 2,
  attributes = [],
  timeoutMs = 5000,
  rejectUnauthorized = true,
}) {
  const socket = await openLdapConnection(url, timeoutMs, rejectUnauthorized);
  const nextMessage = createMessageReader(socket, timeoutMs);
  try {
    socket.write(encodeBindRequest(1, bindDn, bindPassword));
    const bindResp = await nextMessage();
    if (bindResp.type !== "bindResponse" || bindResp.resultCode !== 0) {
      throw new PluginContractError(
        502,
        "UPSTREAM_UNAVAILABLE",
        `LDAP service bind failed (resultCode=${bindResp.resultCode})`,
        true
      );
    }
    socket.write(
      encodeSearchRequest(2, {
        baseDn,
        scope,
        sizeLimit,
        timeLimit: Math.max(1, Math.ceil(timeoutMs / 1000)),
        filter,
        attributes,
      })
    );
    const entries = [];
    while (true) {
      const msg = await nextMessage();
      if (msg.type === "searchEntry") {
        entries.push({ dn: msg.dn, attributes: msg.attributes });
      } else if (msg.type === "searchDone") {
        // resultCode 0 (success) or 4 (sizeLimitExceeded when caller checks >1) are expected.
        if (msg.resultCode !== 0 && msg.resultCode !== 4) {
          throw new PluginContractError(
            502,
            "UPSTREAM_UNAVAILABLE",
            `LDAP search failed (resultCode=${msg.resultCode}): ${msg.diagnosticMessage}`,
            true
          );
        }
        return entries;
      }
    }
  } finally {
    try {
      socket.write(encodeUnbindRequest(3));
    } catch {
      // ignore
    }
    socket.destroy();
  }
}

export async function authenticateLdapUser(config, username, password) {
  const cleanUser = String(username || "").trim();
  if (!cleanUser || !password) {
    return { authenticated: false, errorCode: "INVALID_CREDENTIALS" };
  }
  const timeoutMs = config.timeoutMs ?? 5000;
  const rejectUnauthorized = config.rejectUnauthorized !== false;

  if (config.searchBase && config.searchFilter) {
    if (!config.bindDn || !config.bindPassword) {
      throw new PluginContractError(
        502,
        "PLUGIN_MISCONFIGURED",
        "LDAP_BIND_DN and LDAP_BIND_PASSWORD are required when LDAP_SEARCH_BASE is set",
        false
      );
    }
    const filter = config.searchFilter.replaceAll("${username}", escapeFilterValue(cleanUser));
    const attrs = [config.displayNameAttr || "cn", config.emailAttr || "mail"];
    const entries = await searchEntries({
      url: config.url,
      bindDn: config.bindDn,
      bindPassword: config.bindPassword,
      baseDn: config.searchBase,
      filter,
      scope: 2,
      sizeLimit: 2,
      attributes: attrs,
      timeoutMs,
      rejectUnauthorized,
    });
    if (entries.length !== 1) {
      return { authenticated: false, errorCode: "INVALID_CREDENTIALS" };
    }
    const entry = entries[0];
    const bindResult = await simpleBind({
      url: config.url,
      dn: entry.dn,
      password,
      timeoutMs,
      rejectUnauthorized,
    });
    if (!bindResult.ok) {
      return { authenticated: false, errorCode: bindResult.errorCode || "INVALID_CREDENTIALS" };
    }
    const nameKey = (config.displayNameAttr || "cn").toLowerCase();
    const mailKey = (config.emailAttr || "mail").toLowerCase();
    return {
      authenticated: true,
      identity: {
        loginCode: cleanUser,
        userName: entry.attributes[nameKey]?.[0] || cleanUser,
        email: entry.attributes[mailKey]?.[0] || null,
      },
    };
  }

  if (!config.userDnTemplate || !config.userDnTemplate.includes("${username}")) {
    throw new PluginContractError(
      502,
      "PLUGIN_MISCONFIGURED",
      "Either LDAP_USER_DN (containing ${username}) or LDAP_SEARCH_BASE + LDAP_SEARCH_FILTER must be configured",
      false
    );
  }
  const userDn = config.userDnTemplate.replaceAll("${username}", escapeDnValue(cleanUser));
  const bindResult = await simpleBind({
    url: config.url,
    dn: userDn,
    password,
    timeoutMs,
    rejectUnauthorized,
  });
  if (!bindResult.ok) {
    return { authenticated: false, errorCode: bindResult.errorCode || "INVALID_CREDENTIALS" };
  }
  return {
    authenticated: true,
    identity: {
      loginCode: cleanUser,
      userName: cleanUser,
    },
  };
}
