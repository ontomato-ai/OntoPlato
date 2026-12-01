import type { WorkbenchContent } from "@ontomato/workbench-ui";
import { enterpriseProduct } from "../../src/product";

/**
 * 本版工作台的静态内容（原值）。MCP 服务名与观测协议值直接取本版 Node product 的同一值；
 * 其余为迁出前网页源码里的原匹配规则与原句，不随界面语言变化。配色不在这里，由企业品牌色源生成。
 */
export const workbenchContent: WorkbenchContent = {
  analysisMcpServerName: enterpriseProduct.analysisMcpServerName,
  opsMcpServerName: enterpriseProduct.opsMcpServerName,
  observe: {
    appLogSource: enterpriseProduct.logSource,
  },
  text: {
    createDashboardFailed: "创建仪表盘失败",
    unknownError: "未知错误",
    feedback: {
      like: "赞",
      dislike: "踩",
    },
    businessConfigSeparator: "：",
    feedbackRecords: {
      sourceQa: "问数",
      sourceAnalysisTask: "分析任务",
      time: "时间",
      source: "来源",
      rating: "评价",
      user: "用户",
      input: "输入",
      output: "输出",
      feedback: "反馈意见",
      relatedId: "关联 ID",
      actions: "操作",
      details: "详情",
      detailTitle: "反馈详情",
      searchPlaceholder: "搜索用户、输入、输出或反馈意见",
      loadFailed: "反馈记录加载失败",
      exportEmpty: "暂无可导出的反馈记录",
      exportSucceeded: "反馈记录导出成功",
      exportFailed: "反馈记录导出失败",
    },
    observe: {
      welcomePrompts: {
        analyzeSystem: "分析系统状态",
        troubleshootConfig: "排查配置问题",
        checkLLM: "检查 LLM 连通性",
        viewRecentErrors: "查看最近错误",
      },
      cancelled: "已取消",
      fileLoadFailed: "文件内容加载失败",
      largeFilePreview: (loadedSize) =>
        `文件较大，仅加载开头 ${loadedSize}；搜索仅覆盖当前预览。 完整内容可通过下载 artifact 查看。`,
    },
  },
  dashboard: {
    loadingMask: "default",
  },
};
