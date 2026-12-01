# 企业版外部 Agent Skill

[数据域配置 Skill](zh/ontomato-domain-config/SKILL.md)用于同一服务的域间复制、覆盖发布及恢复，已纳入中文套件；历史独立交付入口保留在 `standalone/`。

本体与数据、书籍本体构建、查询分析、应用构建、智能体配置、适配器开发、企业权限七类 Skill（智能体配置为本轮新增源码，尚未发布），中英文各一套，中文另含数据域配置。每个 Skill 连同自己的脚本和参考文件可独立安装；套件版本由 `release.json` 维护，各版本支持范围由 `compatibility.json` 维护，打包时生成每个 Skill 的 `COMPATIBILITY.md` 快照并在入口引用。

套件内容变更才升号；仅确认或调整支持范围时，单独更新发布说明中的 `COMPATIBILITY.md`。支持范围有明确的起止版本，范围外尚未确认；包内声明记录发布时的范围。适配器开发指对应版本的源码工作区。书籍 Skill 负责阅读、建模和交付材料，真正接入应用由同套件的本体建模 Skill 执行。

取数和应用构建 Skill 的正文、脚本和参考只维护在相邻公共仓 `../ontomato/agent-skills/` 的同名目录，ontomap-builder 的 `client.mjs` 也取自公共取数 Skill；智能体配置 Skill 的脚本和参考取自公共仓 `../ontomato/packages/workbench-server/resources/runtime-skills/ontomato-agent-builder/`。取用清单在 `package.py` 的 `assembly()`，打包时组装。本仓语言目录只放企业补充：登录配置、README 和语言入口（取数只有 zh 入口，只给标题和一句说明，正文接公共版）；登录助手 `analyst-login.mjs`、身份适配 `app-builder-identity.mjs` 各一份。不要向语言目录复制公共文件。

本目录是 develop 的开发源码，`release.json` 与 `compatibility.json` 记录当前候选套件的版本和支持范围。`1.4.0` 对齐 5.0 平台契约中的概念组件维护、Praxis 产品入口和双源账本配置；候选包不代表已发布制品或已打发布标签。
