---
name: mcp-connector-offline
description: 客户内网环境下 MCP 服务接入、离线依赖、凭据治理和连接能力登记的系统级指南。
compatibility: data-gov-harness
metadata:
  data-gov/skill-key: mcp_connector_offline
  data-gov/manifest: .data-gov/manifest.yaml
when_to_use:
- 用户要求接入 MCP 服务、外部工具服务、私有 API 网关或内网连接器。
- 用户关心离线部署、依赖包、凭据、权限和连接测试。
- Agent 需要判断某个外部能力应通过 MCP、Tool adapter、业务 Service 还是文件导入接入。
not_when_to_use:
- 客户环境不允许新增外部服务时，不应承诺在线安装或联网拉取依赖。
version: 1.0.0
status: disabled
---

# MCP Connector Offline

本 Skill 指导内网场景下的连接器接入。默认假设客户环境不能访问公网，所有依赖、镜像、模型和连接器都必须随系统交付或通过离线包导入。

## 接入原则

- 不承诺在线安装依赖。
- 凭据进入连接中心或系统设置，不写入 Skill、Tool、Prompt 或日志。
- MCP 适合通用外部工具协议；业务强一致提交动作更适合平台 Tool adapter。
- 需要审计、权限、项目隔离的能力必须通过平台治理层登记。

## 当前平台支持

外部 MCP 连接器尚未上线，服务发现、工具调用与本 Skill 已下架，不向 AI 暴露；MCP 注册中心和凭据绑定页面尚未提供。MCP 是外部工具服务协议，不是 REST API 数据源，不能作为批量采集或定时同步的数据源。平台 Tool adapter 与平台对外提供的本体 MCP 服务属于独立能力，不随此外部连接器下架。
