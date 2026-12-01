import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { installContentLayout } from "@ontomato/workbench-server";
import { syncDefaultPrompts } from "@ontomato/workbench-server/core/prompts/loader";
import { executeSingleCase } from "@ontomato/workbench-server/platform/diagnosis/autotest/runner/single-case";
import { configureEnterpriseI18n } from "@enterprise/workbench-server/i18n";
import { enterpriseResourceRoot } from "@enterprise/workbench-server/resources";
import { enterpriseContentLayout } from "../content";

/** 企业协议里的默认判定：报告与结果里的判定文本应当就是它，而不是测试抄写的一份。 */
const { defaultJudgment } = JSON.parse(
  fs.readFileSync(
    path.join(enterpriseResourceRoot, "prompts", "autotest", "answer-evaluator", "protocol.json"),
    "utf8"
  )
) as { defaultJudgment: string };

const mocks = vi.hoisted(() => ({
  executeApiChat: vi.fn(),
  evaluateAnswer: vi.fn(),
  buildTurnEvidenceWorkspace: vi.fn(),
}));

vi.mock(
  "../../../../../ontomato/packages/workbench-server/src/platform/diagnosis/autotest/strategies/api-chat",
  () => ({ executeApiChat: mocks.executeApiChat })
);
vi.mock(
  "../../../../../ontomato/packages/workbench-server/src/platform/diagnosis/autotest/evaluation/answer-evaluator",
  () => ({ evaluateAnswer: mocks.evaluateAnswer })
);
vi.mock(
  "../../../../../ontomato/packages/workbench-server/src/platform/diagnosis/observe/workspaces/turn-evidence-workspace",
  () => ({ buildTurnEvidenceWorkspace: mocks.buildTurnEvidenceWorkspace })
);

const runtimeRoot = fs.mkdtempSync(path.join(os.tmpdir(), "enterprise-judgment-"));

beforeAll(() => {
  configureEnterpriseI18n();
  installContentLayout(enterpriseContentLayout(runtimeRoot));
  syncDefaultPrompts();
});

afterAll(() => {
  fs.rmSync(runtimeRoot, { recursive: true, force: true });
});

beforeEach(() => {
  mocks.executeApiChat.mockResolvedValue({
    status: "success",
    durationMs: 1,
    turnKey: "turn-1",
    finalAnswer: "answer",
  });
  mocks.evaluateAnswer.mockResolvedValue({
    passed: false,
    analysis: "model-analysis",
    answerSummary: "model-summary",
  });
  mocks.buildTurnEvidenceWorkspace.mockImplementation(async (input: { artifactDir: string }) => {
    fs.mkdirSync(input.artifactDir, { recursive: true });
    return {
      status: "success",
      artifactResult: { artifactDir: input.artifactDir, logicMarkdown: "" },
    };
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("enterprise default judgment", () => {
  it("uses the protocol value when the case omits judgment", async () => {
    const result = await run("omitted");
    expect(mocks.evaluateAnswer).not.toHaveBeenCalled();
    expect(result.answerEvaluation).toMatchObject({
      passed: true,
      analysis: defaultJudgment,
    });
    expect(report("omitted")).toContain(defaultJudgment);
  });

});

async function run(caseId: string, judgment?: string) {
  vi.useFakeTimers();
  const pending = executeSingleCase({
    domainId: "domain-1",
    runId: "run-1",
    testCase: { caseId, question: "q", judgment },
  });
  await vi.advanceTimersByTimeAsync(10_000);
  return pending;
}

function report(caseId: string): string {
  return fs.readFileSync(path.join(runtimeRoot, "data", "autotest", "runs", "run-1", caseId, "evaluation.md"), "utf8");
}
