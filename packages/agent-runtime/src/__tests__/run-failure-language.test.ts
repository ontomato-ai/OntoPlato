import { afterEach, describe, expect, it } from "vitest";
import { cleanupPiRuns, startPiSession } from "./fixtures/pi-runtime-run";

afterEach(cleanupPiRuns);

/** The body the model gateway sends when the provider rejects the configured credentials. */
const providerAuthRejected = {
  error: {
    message: "Model provider rejected authentication. Check the API key, API base URL, and model access in model settings.",
    type: "AuthenticationError",
    code: "MODEL_PROVIDER_AUTH_REJECTED",
  },
};

describe("a failed model call reaches the conversation in the reader's language", () => {
  it.each([
    { language: "zh-CN", expected: "模型服务商拒绝了认证，请到模型设置检查密钥、基础地址和模型权限" },
    { language: "en", expected: "The model provider rejected authentication. Check the API key, API base URL and model access in model settings." },
  ])("shows MODEL_PROVIDER_AUTH_REJECTED as reader text in $language", async ({ language, expected }) => {
    const session = await startPiSession({ language, gateway: () => ({ kind: "failure", status: 502, body: providerAuthRejected }) });
    const { run, persisted } = await session.runTurn("Hello");
    expect(session.finishes).toEqual([{ runId: run.id, reason: "error", errorMessage: expected }]);
    const failed = persisted.flatMap(({ event }) =>
      event.type === "message_end" && event.message.role === "assistant" ? [event.message.errorMessage] : []);
    expect(failed).toEqual([expected]);
  }, 20_000);

  it("keeps an upstream code passed through by the gateway, as for a model name the provider does not serve", async () => {
    const session = await startPiSession({
      language: "en",
      gateway: () => ({
        kind: "failure", status: 400,
        body: { error: {
          message: "litellm.BadRequestError: Custom_openaiException - The supported API model names are deepseek-flash, but you passed e2e-model.",
          type: "BadRequestError", code: "invalid_request_error",
        } },
      }),
    });
    const { run } = await session.runTurn("Hello");
    expect(session.finishes).toEqual([{
      runId: run.id, reason: "error",
      errorMessage: "The run failed. Please try again later; if it keeps failing, ask an administrator to check the runtime logs. (error code: invalid_request_error)",
    }]);
  }, 20_000);

  it("shows a gateway code without its own text as the generic failure plus the code, without status, JSON or upstream text", async () => {
    const session = await startPiSession({
      language: "zh-CN",
      gateway: () => ({
        kind: "failure", status: 500,
        body: { error: { message: "upstream exploded", type: "InternalServerError", code: "HTTP_500" } },
      }),
    });
    const { run, persisted } = await session.runTurn("Hello");
    const expected = "运行出错，请稍后重试；如果一直出错，请联系管理员查看运行日志（错误码：HTTP_500）";
    expect(session.finishes).toEqual([{ runId: run.id, reason: "error", errorMessage: expected }]);
    const failed = persisted.flatMap(({ event }) =>
      event.type === "message_end" && event.message.role === "assistant" ? [event.message.errorMessage] : []);
    expect(failed).toEqual([expected]);
    for (const text of failed) expect(text).not.toMatch(/[{}]|upstream exploded|InternalServerError/u);
  }, 20_000);
});
