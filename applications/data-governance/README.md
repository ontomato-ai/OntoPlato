# 数据治理工作台预览

此应用使用 OntoPlato 应用目录和域权限，将 DataGov 原工作台嵌入同一页面。用于前端联调。DataGov 业务身份、数据访问、发布及同步留待后续接入。

## 生成应用目录

在部署侧的隔离测试环境运行下面的命令。替换示例地址和输出目录，应用地址和工作台地址须使用不同的源。

```sh
node render-preview.mjs http://workbench.example.test/project/1/workbench http://platform.example.test /tmp/datagov-preview-app
```

工作台服务须允许指定平台源嵌入。安装材料通过平台应用构建器检查和预览，沿用现有域及应用准入策略。更新已有试点时保留应用 ID 和入口路径，登记前读取面板当前修订号。测试环境的地址及凭据由部署侧管理。

前端联调可使用隔离、只读的演示接口。正常业务联通需要平台会话与域授权，以及 DataGov 的正式前端构建和业务接口。
