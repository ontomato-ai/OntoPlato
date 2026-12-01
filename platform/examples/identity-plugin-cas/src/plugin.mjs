import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { defineIdentityPlugin, PluginContractError } from "@ontomato/identity-plugin-sdk";

const REDIRECT_COOKIE = "cas_return_to";
const DEFAULT_ROSTER_PATH = join(dirname(fileURLToPath(import.meta.url)), "..", "sample-roster.json");

export function parseCasValidateXml(xmlText) {
  const successMatch = xmlText.match(/<cas:authenticationSuccess\b[^>]*>([\s\S]*?)<\/cas:authenticationSuccess>/i);
  if (!successMatch) {
    const failMatch = xmlText.match(/<cas:authenticationFailure\b[^>]*code=["']([^"']+)["'][^>]*>([\s\S]*?)<\/cas:authenticationFailure>/i);
    return {
      ok: false,
      code: failMatch ? failMatch[1] : "CAS_TICKET_INVALID",
      message: failMatch ? decodeXmlEntities(failMatch[2].trim()) : "CAS serviceValidate rejected ticket",
    };
  }
  const inner = successMatch[1];
  const userMatch = inner.match(/<cas:user\b[^>]*>([\s\S]*?)<\/cas:user>/i);
  const loginCode = userMatch ? decodeXmlEntities(userMatch[1].trim()) : "";
  if (!loginCode) {
    return { ok: false, code: "CAS_USER_MISSING", message: "CAS response contains no cas:user" };
  }
  const attr = (name) => {
    const m = inner.match(new RegExp(`<cas:${name}\\b[^>]*>([\\s\\S]*?)<\\/cas:${name}>`, "i"));
    return m ? decodeXmlEntities(m[1].trim()) || null : null;
  };
  return {
    ok: true,
    identity: {
      loginCode,
      userName: attr("name") || attr("displayName") || attr("cn") || loginCode,
      email: attr("mail") || attr("email"),
    },
  };
}

function decodeXmlEntities(str) {
  return str
    .replaceAll("&lt;", "<")
    .replaceAll("&gt;", ">")
    .replaceAll("&quot;", '"')
    .replaceAll("&apos;", "'")
    .replaceAll("&amp;", "&");
}

export function createCasExamplePlugin(env = process.env, { fetchImpl = globalThis.fetch } = {}) {
  const id = (env.PLUGIN_ID || "example-cas").trim();
  const casServerUrl = (env.CAS_SERVER_URL || "").trim().replace(/\/+$/, "");
  const casValidatePath = (env.CAS_VALIDATE_PATH || "/serviceValidate").trim();
  const rosterFile = (env.SAMPLE_ROSTER_FILE || DEFAULT_ROSTER_PATH).trim();
  const enableDirectory = env.ENABLE_SAMPLE_DIRECTORY !== "false";

  if (!casServerUrl) {
    throw new Error("CAS_SERVER_URL environment variable is required (e.g. https://cas.example.edu/cas)");
  }

  return defineIdentityPlugin({
    id,
    pluginVersion: "1.0.0",
    displayName: {
      "zh-CN": (env.PLUGIN_DISPLAY_NAME_ZH || "统一身份认证（CAS）").trim(),
      en: (env.PLUGIN_DISPLAY_NAME_EN || "Campus CAS SSO").trim(),
    },
    icon: { type: "builtin", name: "shield" },
    redirect: {
      entryPath: "/login",
      buttonLabel: {
        "zh-CN": (env.PLUGIN_BUTTON_LABEL_ZH || "使用统一身份认证登录").trim(),
        en: (env.PLUGIN_BUTTON_LABEL_EN || "Sign in with CAS").trim(),
      },
      supportsRedirectParam: true,
    },
    ...(enableDirectory
      ? {
          directory: {
            description: {
              "zh-CN": "示例受管子树与花名册同步",
              en: "Sample managed-subtree directory sync",
            },
          },
        }
      : {}),

    async handleRedirect(ctx) {
      const callbackServiceUrl = ctx.publicUrl("/callback");

      if (ctx.path === "/login") {
        const safeReturn = ctx.safeRedirectParam("redirect");
        if (safeReturn) {
          ctx.setCookie(REDIRECT_COOKIE, safeReturn, { maxAgeSeconds: 300 });
        } else {
          ctx.clearCookie(REDIRECT_COOKIE);
        }
        const casLogin = `${casServerUrl}/login?service=${encodeURIComponent(callbackServiceUrl)}`;
        return ctx.redirect(casLogin, 302);
      }

      if (ctx.path === "/callback") {
        const ticket = (ctx.query.get("ticket") || "").trim();
        const savedRedirect = ctx.cookies[REDIRECT_COOKIE] || null;
        ctx.clearCookie(REDIRECT_COOKIE);

        if (!ticket) {
          return ctx.redirect("/#/auth/callback?errorCode=UPSTREAM_UNAVAILABLE", 302);
        }

        const validateUrl = `${casServerUrl}${casValidatePath}?service=${encodeURIComponent(callbackServiceUrl)}&ticket=${encodeURIComponent(ticket)}`;
        let xml;
        try {
          const resp = await fetchImpl(validateUrl, { signal: AbortSignal.timeout(5000) });
          if (!resp.ok) {
            return ctx.redirect("/#/auth/callback?errorCode=UPSTREAM_UNAVAILABLE", 302);
          }
          xml = await resp.text();
        } catch {
          return ctx.redirect("/#/auth/callback?errorCode=UPSTREAM_UNAVAILABLE", 302);
        }

        const parsed = parseCasValidateXml(xml);
        if (!parsed.ok) {
          return ctx.redirect("/#/auth/callback?errorCode=ACCOUNT_NOT_FOUND", 302);
        }

        const assertion = await ctx.assertIdentity({
          identity: parsed.identity,
          redirect: savedRedirect,
        });
        if (assertion.ok && assertion.callbackUrl) {
          return ctx.redirect(assertion.callbackUrl, 302);
        }
        if (assertion.errorCallbackUrl) {
          return ctx.redirect(assertion.errorCallbackUrl, 302);
        }
        return ctx.redirect("/#/auth/callback?errorCode=UPSTREAM_UNAVAILABLE", 302);
      }
    },

    ...(enableDirectory
      ? {
          async fetchDirectorySnapshot({ targetDomainIds }) {
            let roster;
            try {
              roster = JSON.parse(readFileSync(rosterFile, "utf8"));
            } catch (err) {
              throw new PluginContractError(
                422,
                "SOURCE_VALIDATION_FAILED",
                `Unable to load sample roster file [${rosterFile}]: ${err.message}`,
                false
              );
            }
            return {
              snapshotId: `cas-sample-${Date.now()}`,
              generatedAt: new Date().toISOString(),
              domains: targetDomainIds.map((domainId) => ({
                domainId,
                managedScope: roster.managedScope,
                organizations: roster.organizations ?? [],
                members: roster.members ?? [],
                skipped: roster.skipped ?? [],
              })),
            };
          },
        }
      : {}),
  });
}
