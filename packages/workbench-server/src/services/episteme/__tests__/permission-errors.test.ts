import { describe, expect, it } from "vitest";
import { localizedKnowledgeError } from "../errors";
import { HttpError } from "../../../utils/errors";

describe("knowledge permission failures", () => {
  it("localizes a space refusal without changing its status", () => {
    const error = localizedKnowledgeError(new HttpError(403, '403 FORBIDDEN "Knowledge space permission denied"'), "zh-CN") as HttpError;
    expect(error.status).toBe(403);
    expect(error.code).toBe("KNOWLEDGE_SPACE_FORBIDDEN");
    expect(error.message).toContain("操作权限");
  });
  it("explains a missing object source without exposing SQL", () => {
    const error = localizedKnowledgeError(new HttpError(422, 'ERROR: relation "workflow_run" does not exist\nPosition: 64'), "zh-CN") as HttpError;
    expect(error.code).toBe("KNOWLEDGE_OBJECT_SOURCE_UNAVAILABLE");
    expect(error.message).toContain("数据源映射");
    expect(error.message).not.toContain("SELECT");
    expect(error.message).not.toContain("Position");
  });
  it("retains unexpected failures for the owner to diagnose", () => {
    const error = new Error("Unexpected service failure");
    expect(localizedKnowledgeError(error, "zh-CN")).toBe(error);
  });
});
