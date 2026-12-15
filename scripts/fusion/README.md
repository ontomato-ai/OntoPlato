# Fusion scripts

融合迁移的运行时与验收工具。这些脚本在隔离测试机上运行；**只有验收与部署脚本会长期保留**，一次性探针用完即删（见 `docs/architecture/fusion/2026-12-09-fusion-design-notes.md` 第七节）。

| 脚本 | 用途 |
| --- | --- |
| `build_fusion_ui.sh` | 用本仓前端源码构建工作台界面（强制 `VITE_DATAGOV_SHELL=ontoplato`，并断言产物里有 `index.html`） |
| `deploy_fusion_preview.sh` | 启动只读预览：托管界面产物 + 同步界面，按同源代理业务 API |
| `serve_readonly_preview.py` | 只读预览服务：托管界面、代理业务 API、把同步界面挂到应用路径下 |
| `verify_fusion.sh` | 验收：平台、业务后端、平台会话、预览、旅程五项 |
| `check_175_journey.cjs` | 端到端旅程：应用画廊 → 三栏模块 → 同步页（只读）→ 知识交接 |
| `check_host_network.sh` | 部署前网络体检：防火墙兜底 REJECT、网络 internal、容器到宿主端口与外部库可达 |
| `check_sync_token.sh` | 部署自检：后端与同步引擎的 `DATA_SYNC_INTERNAL_TOKEN` 必须一致，否则同步接口整体 403（只比哈希，不打印明文） |
| `post_deploy.sh` | 部署收尾：模型投影 → 网络体检 → 可选验收（区分平台引擎与业务引擎） |
| `project_platform_model.py` | 从平台读默认模型、解封密钥、幂等写入治理侧通用/轻量配置 |
| `release_manifest.py` | 发布清单：版本、提交、镜像 id/digest、界面产物校验和、迁移脚本 |
| `build_release_bundle.sh` | 打离线发布包：清单 + 镜像 tar + 安装说明 + SHA256SUMS（`--skip-images` 可预演） |
| `ensure_sync_worker.sh` | 幂等拉起同步引擎发布 worker（没有它 ReleaseBatch 永远停在 running） |
| `check_sync_source.py` | 独立来源库的只读预检（原行视图、列类型、权限、关系函数） |
| `check_gallery_preview.cjs` | 画廊/面板冒烟检查（对着预览源） |
| `workbench-session-layer/` | 会话路由层的镜像构建上下文（平台侧 `/api/datagov-session`） |

## Panel registration

面板源码在 `applications/data-governance/panels/datagov-workbench/`。`panel.html` 保留占位符 `__DATAGOV_WORKBENCH_URL__`，注册时必须替换成实际地址，否则框架加载无效地址、面板停在加载态。**从源码注册**，不要通过改数据库补丁——历史上叠补丁把处理器嵌进了错误分支，静默破坏了中继。

## Requirements

Python 3.11（桥与预检不依赖第三方包），Node 20+ 与 Playwright/Chromium（浏览器检查）。环境相关的值（主机、凭据、会话夹具）通过环境变量或挂载文件传入，不入库。


## 数据同步页

数据同步页现在直接走治理 API（平台 token 换治理会话），不再经过只读桥接。部署只需保证发布 worker 在跑：

```bash
./ensure_sync_worker.sh --docker-host unix:///var/run/docker.sock \
  --api-container data-sync-backend --backend-container backend --network datagov-net
```

`post_deploy.sh` 传 `--sync-project-id`、`--sync-domain`、`--backend-container` 时自动执行；未传则跳过。
