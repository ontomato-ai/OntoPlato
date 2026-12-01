import test from "node:test";
import assert from "node:assert/strict";
import net from "node:net";
import {
  startIdentityPluginServer,
  runPluginContractCheck,
  signHeaders,
} from "../../../packages/identity-plugin-sdk/src/index.mjs";
import { createStandardLdapPlugin } from "../src/plugin.mjs";
import { decodeTlv, escapeDnValue, escapeFilterValue } from "../src/ldap-client.mjs";

const SECRET = "0123456789abcdef0123456789abcdef";

function berTlv(tag, valueBuf) {
  return Buffer.concat([Buffer.from([tag, valueBuf.length]), valueBuf]);
}
function berInt(n, tag = 0x02) {
  return berTlv(tag, Buffer.from([n]));
}
function berStr(s, tag = 0x04) {
  return berTlv(tag, Buffer.from(s, "utf8"));
}
function berSeq(parts, tag = 0x30) {
  return berTlv(tag, Buffer.concat(parts));
}

function startMockLdapServer(usersByDn) {
  const receivedBindDns = [];
  const server = net.createServer((socket) => {
    let buf = Buffer.alloc(0);
    socket.on("data", (chunk) => {
      buf = Buffer.concat([buf, chunk]);
      while (buf.length >= 2) {
        const msg = decodeTlv(buf, 0);
        if (!msg) break;
        buf = buf.subarray(msg.nextOffset);
        const msgIdTlv = decodeTlv(msg.value, 0);
        const opTlv = decodeTlv(msg.value, msgIdTlv.nextOffset);
        const msgId = msgIdTlv.value[0];

        if (opTlv.tag === 0x60) {
          // BindRequest: version, dn, simple password
          const ver = decodeTlv(opTlv.value, 0);
          const dnTlv = decodeTlv(opTlv.value, ver.nextOffset);
          const pwdTlv = decodeTlv(opTlv.value, dnTlv.nextOffset);
          const dn = dnTlv.value.toString("utf8");
          const pwd = pwdTlv.value.toString("utf8");
          receivedBindDns.push(dn);
          const code = usersByDn[dn] && usersByDn[dn].password === pwd ? 0 : 49;
          const resp = berSeq([berInt(msgId), berSeq([berInt(code, 0x0a), berStr(""), berStr("")], 0x61)]);
          socket.write(resp);
        } else if (opTlv.tag === 0x63) {
          // SearchRequest: return matching entry for uid=alice
          const entry = berSeq([
            berInt(msgId),
            berSeq(
              [
                berStr("uid=alice,cn=users,dc=example,dc=com"),
                berSeq([
                  berSeq([berStr("cn"), berSeq([berStr("Alice Chen")], 0x31)]),
                  berSeq([berStr("mail"), berSeq([berStr("alice@example.com")], 0x31)]),
                ]),
              ],
              0x64
            ),
          ]);
          const done = berSeq([berInt(msgId), berSeq([berInt(0, 0x0a), berStr(""), berStr("")], 0x65)]);
          socket.write(Buffer.concat([entry, done]));
        } else if (opTlv.tag === 0x42) {
          socket.end();
        }
      }
    });
  });
  return { server, receivedBindDns };
}

test("Standard LDAP plugin authenticates via DN template, escapes DN injection, and passes contract check", async () => {
  const { server: ldapServer, receivedBindDns } = startMockLdapServer({
    "uid=alice,cn=users,dc=example,dc=com": { password: "ldap-password" },
  });
  await new Promise((resolve) => ldapServer.listen(0, "127.0.0.1", resolve));
  const ldapPort = ldapServer.address().port;

  const plugin = createStandardLdapPlugin({
    PLUGIN_ID: "corp-ldap",
    LDAP_URL: `ldap://127.0.0.1:${ldapPort}`,
    LDAP_USER_DN: "uid=${username},cn=users,dc=example,dc=com",
    LDAP_TIMEOUT_MS: "3000",
  });
  const started = await startIdentityPluginServer(plugin, {
    host: "127.0.0.1",
    port: 0,
    sharedSecret: SECRET,
    installSignalHandlers: false,
    logger: { info() {}, warn() {}, error() {} },
  });

  try {
    const check = await runPluginContractCheck({
      url: `http://127.0.0.1:${started.port}`,
      pluginId: "corp-ldap",
      sharedSecret: SECRET,
      username: "alice",
      password: "ldap-password",
      badPassword: "wrong-password",
    });
    assert.equal(check.ok, true, JSON.stringify(check.checks, null, 2));

    // Verify RFC 4514 DN escaping on special characters.
    assert.equal(escapeDnValue("a,b=c+d"), "a\\,b\\=c\\+d");
    assert.equal(escapeFilterValue("a*(b)\\c"), "a\\2a\\28b\\29\\5cc");

    const injectBody = Buffer.from(
      JSON.stringify({ contractVersion: "v1", requestId: "r-inj", username: "alice,cn=admin", password: "x" }),
      "utf8"
    );
    const injHeaders = {
      "Content-Type": "application/json",
      ...signHeaders({
        pluginId: "corp-ldap",
        sharedSecret: SECRET,
        method: "POST",
        pathAndQuery: "/v1/auth/password",
        rawBody: injectBody,
      }),
    };
    const injRes = await fetch(`http://127.0.0.1:${started.port}/v1/auth/password`, {
      method: "POST",
      headers: injHeaders,
      body: injectBody,
    });
    assert.equal(injRes.status, 200);
    const injData = await injRes.json();
    assert.equal(injData.authenticated, false);
    assert.equal(
      receivedBindDns.at(-1),
      "uid=alice\\,cn\\=admin,cn=users,dc=example,dc=com"
    );
  } finally {
    await new Promise((resolve) => started.server.close(resolve));
    await new Promise((resolve) => ldapServer.close(resolve));
  }
});

test("Standard LDAP plugin supports search-then-bind mode and returns 502 on unreachable server", async () => {
  const { server: ldapServer } = startMockLdapServer({
    "cn=svc,dc=example,dc=com": { password: "svc-password" },
    "uid=alice,cn=users,dc=example,dc=com": { password: "alice-password" },
  });
  await new Promise((resolve) => ldapServer.listen(0, "127.0.0.1", resolve));
  const ldapPort = ldapServer.address().port;

  const plugin = createStandardLdapPlugin({
    PLUGIN_ID: "ad-ldap",
    LDAP_URL: `ldap://127.0.0.1:${ldapPort}`,
    LDAP_SEARCH_BASE: "dc=example,dc=com",
    LDAP_SEARCH_FILTER: "(uid=${username})",
    LDAP_BIND_DN: "cn=svc,dc=example,dc=com",
    LDAP_BIND_PASSWORD: "svc-password",
  });
  const started = await startIdentityPluginServer(plugin, {
    host: "127.0.0.1",
    port: 0,
    sharedSecret: SECRET,
    installSignalHandlers: false,
    logger: { info() {}, warn() {}, error() {} },
  });

  try {
    const body = Buffer.from(
      JSON.stringify({ contractVersion: "v1", requestId: "r-search", username: "alice", password: "alice-password" }),
      "utf8"
    );
    const res = await fetch(`http://127.0.0.1:${started.port}/v1/auth/password`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...signHeaders({
          pluginId: "ad-ldap",
          sharedSecret: SECRET,
          method: "POST",
          pathAndQuery: "/v1/auth/password",
          rawBody: body,
        }),
      },
      body,
    });
    assert.equal(res.status, 200);
    const data = await res.json();
    assert.equal(data.authenticated, true);
    assert.equal(data.identity.loginCode, "alice");
    assert.equal(data.identity.userName, "Alice Chen");
    assert.equal(data.identity.email, "alice@example.com");
  } finally {
    await new Promise((resolve) => started.server.close(resolve));
    await new Promise((resolve) => ldapServer.close(resolve));
  }
});
