import { describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { ErrorDisplay, DataState } from "../index";

const zhLabels = {
  genericMessage: "请求处理失败，请稍后重试。",
  codeLabel: "错误码",
  correlationIdLabel: "关联编号",
  showDetails: "查看技术详情",
  hideDetails: "收起技术详情",
  copyDetails: "复制详情",
  copied: "已复制",
  retry: "重试",
};

describe("ErrorDisplay", () => {
  it("renders owner-localized tier-2 message directly without showing generic fallback", async () => {
    const wrapper = mount(ErrorDisplay, {
      props: {
        error: { code: "MANAGEMENT_FORBIDDEN", message: "当前账号无权操作该角色。" },
        labels: zhLabels,
      },
    });

    expect(wrapper.find('[role="alert"]').text()).toBe("当前账号无权操作该角色。");
    expect(wrapper.attributes("data-error-tier")).toBe("owner");
    expect(wrapper.find("[data-error-meta]").exists()).toBe(false);
    await wrapper.find("[data-error-details-toggle]").trigger("click");
    expect(wrapper.find("[data-error-meta-code]").text()).toContain("MANAGEMENT_FORBIDDEN");
  });

  it("renders tier-3 localized generic fallback with code, correlationId, and collapsible copyable detail", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const wrapper = mount(ErrorDisplay, {
      props: {
        error: {
          code: "UPSTREAM_UNAVAILABLE",
          correlationId: "req-9981",
          detail: "502 Bad Gateway: connect ECONNREFUSED 127.0.0.1:8080",
        },
        labels: zhLabels,
      },
    });

    expect(wrapper.find('[role="alert"]').text()).toBe("请求处理失败，请稍后重试。");
    expect(wrapper.attributes("data-error-tier")).toBe("fallback");
    expect(wrapper.find("[data-error-meta]").exists()).toBe(false);
    expect(wrapper.find("[data-error-detail-body]").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("UPSTREAM_UNAVAILABLE");
    expect(wrapper.text()).not.toContain("req-9981");

    await wrapper.find("[data-error-details-toggle]").trigger("click");
    expect(wrapper.find("[data-error-meta-code]").text()).toContain("UPSTREAM_UNAVAILABLE");
    expect(wrapper.find("[data-error-meta-correlation]").text()).toContain("req-9981");
    expect(wrapper.find("[data-error-detail-body]").text()).toContain("ECONNREFUSED");

    await wrapper.find("[data-error-details-copy]").trigger("click");
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining("code: UPSTREAM_UNAVAILABLE"));
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining("correlationId: req-9981"));
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining("ECONNREFUSED"));
  });

  it("renders tier-3 error body through DataState without message and reveals collapsible detail", async () => {
    const wrapper = mount(DataState, {
      props: {
        result: {
          status: "error",
          error: {
            code: "INTERNAL_ERROR",
            correlationId: "corr-json-1",
            detail: '{"error":"NullPointerException","status":500}',
          },
        },
        labels: {
          empty: "暂无数据",
          noMatch: "无匹配项",
          forbidden: "无权限",
          awaiting: "请先选择",
          retry: "重试",
          error: zhLabels,
        },
      },
    });

    expect(wrapper.find('[role="alert"]').text()).toBe("请求处理失败，请稍后重试。");
    expect(wrapper.find('[role="alert"]').text()).not.toContain("NullPointerException");
    expect(wrapper.find("[data-error-meta]").exists()).toBe(false);
    expect(wrapper.find("[data-error-detail-body]").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("INTERNAL_ERROR");
    expect(wrapper.text()).not.toContain("corr-json-1");

    await wrapper.find("[data-error-details-toggle]").trigger("click");
    expect(wrapper.find("[data-error-meta-code]").text()).toContain("INTERNAL_ERROR");
    expect(wrapper.find("[data-error-meta-correlation]").text()).toContain("corr-json-1");
    expect(wrapper.find("[data-error-detail-body]").text()).toContain("NullPointerException");
  });
});
