# 企业版取数技能的登录

取数脚本和技能说明原样取自公共版。已有授权的 ONTOMATO_TK 时不需要登录。
部署使用账号密码时，在 application.yml 里填好登录信息后运行 `node login.mjs`，
把输出的令牌设为当前 shell 的 ONTOMATO_TK。账号、密码和令牌不要写进对话或生成的文件。
