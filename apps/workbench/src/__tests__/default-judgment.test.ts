import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { overrideContentPaths } from "@ontomato/workbench-server/content/layout";
import { workbenchServerResourceRoot } from "@ontomato/workbench-server/content/resources";
import { syncDefaultPrompts } from "@ontomato/workbench-server/core/prompts/loader";
import { executeSingleCase } from "@ontomato/workbench-server/platform/diagnosis/autotest/runner/single-case";

/** Default judgment from protocol.json: reports and results must carry this exact value. */
const { defaultJudgment } = JSON.parse(
  fs.readFileSync(
    path.join(workbenchServerResourceRoot, "prompts", "autotest", "answer-evaluator", "protocol.json"),
    "utf8"
  )
) as { defaultJudgment: string };

const mocks = vi.hoisted(() => ({
  executeApiChat: vi.fn(),
  evaluateAnswer: vi.fn(),
  buildTurnEvidenceWorkspace: vi.fn(),
}));

vi.mock(
  "../../../../packages/workbench-server/src/platform/diagnosis/autotest/strategies/api-chat",
  () => ({ executeApiChat: mocks.executeApiChat })
);
vi.mock(
  "../../../../packages/workbench-server/src/platform/diagnosis/autotest/evaluation/answer-evaluator",
  () => ({ evaluateAnswer: mocks.evaluateAnswer })
);
vi.mock(
  "../../../../packages/workbench-server/src/platform/diagnosis/observe/workspaces/turn-evidence-workspace",
  () => ({ buildTurnEvidenceWorkspace: mocks.buildTurnEvidenceWorkspace })
);

const runtimeRoot = fs.mkdtempSync(path.join(os.tmpdir(), "workbench-judgment-"));

beforeAll(() => {
  overrideContentPaths({ runtimeRoot });
  syncDefaultPrompts();
});

afterAll(() => {
  overrideContentPaths(null);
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

describe("autotest default judgment", () => {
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
