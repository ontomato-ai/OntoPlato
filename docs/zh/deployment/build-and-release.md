# 构建与发布

需要从源码本地构建、确认双仓怎么配对，或查找公开镜像与发布制品时，读本页。

## 双仓源码配对

OntoPlato 依赖相邻目录里的公共仓 Ontomato 源码。拉取代码时，把两个仓库放在同一级父目录下，确保 OntoPlato 可以通过 `../ontomato` 访问到公共仓。

为了保证前后端契约和技能版本一致，构建前按当前发行线的[公共源码 pin](../../../scripts/ci-public-pin) 把 `../ontomato` 切到对应提交。共享底座的目录结构与本地构建工具见 [Ontomato 开发文档](https://github.com/ontomato-ai/Ontomato/blob/develop/docs/development.md)。

如果你不需要自己编译源码，只想直接拿现成安装包部署实例，改看[安装](install.md)。

<!-- 草稿：公开流水线跑通后，补齐源码构建入口、GitHub Actions 工作流、GHCR 包和发布制品链接。 -->
