# 安全与隐私策略

本仓库是**公开仓库**，代码与文档均可被任何人读取。因此安全策略只有一条主线：
**运行态数据与身份信息不进入版本库，代码只保留可公开的骨架。**

## 1. 什么绝不入库

| 类别 | 例子 | 存放位置（仅本机，已 gitignore） |
|---|---|---|
| 凭据 | 模型 API Key、WebUI 密码、serve token、QQ 音乐 cookie | `data/config/*_config.json`、`front_end/serve_config.json` |
| 人格提示词 | QQ 侧系统提示词、手机端人格、TTS 音色风格指令 | `data/config/shihai_persona.local.json`、`front_end/persona.local.txt` |
| 身份 | 主人号、机器人号、熟人名单 | 同上的 `owner_qid` / `bot_qid` / `known_people` |
| 对话数据 | 聊天记录、日记、记忆库、归档事件、逐字稿 | `data/plugin_data/`、`data/data_v4.db` |
| 日志 | AstrBot / serve / watchdog 日志 | `data/logs/`、`*.log` |
| 个人资料 | 账单、课表、抓包、审计草稿 | `archive/personal/`（本机归档） |

`.gitignore` 覆盖上述目录；`git status` 在提交前应保持干净。

## 2. 代码层的兜底

配置缺失时，系统按**降级**运行而不是崩溃：

- `owner_qid` 为空 → 所有人按"非主人"处理（`dafeiyu_core.configure_identity`）；
- `bot_qid` 为空 → 自我回声防护退化为只按熟人名单拦截；
- `known_people` 为空 → 不认熟人，但仍按昵称正常聊天；
- 人格文件缺失 → 使用 `persona_loader.TEMPLATE_PERSONA` 的中性模板；
- `watchdog/bot_qid.txt` 缺失 → QQ 守护只重启主号，不登录小号。

因此**误把仓库当部署包直接运行**时，不会因为缺少隐私配置而把任何人的号当成主人。

## 3. 提交前自检

```powershell
# 1) 工作区是否干净（只应有本次要提交的改动）
git status --porcelain

# 2) 已跟踪内容里是否出现凭据样式字符串
git grep -n -I -E "sk-[A-Za-z0-9]{16,}|AKID|LTAI[A-Za-z0-9]{8,}|api_key\s*[:=]\s*['\"][A-Za-z0-9]{20,}"

# 3) 已跟踪内容里是否出现真实号段 / 内网 IP / 本机路径
git grep -n -I -E "<主人号>|<机器人号>|<内网IP>|C:\\\\Users\\\\<用户名>"

# 4) 插件源码与运行副本是否漂移
.\tools\plugins_sync.ps1 -Mode check
```

任何一条命中，都不应提交。

## 4. 报告问题

发现泄露或安全问题，请开 Issue 并**只描述位置，不要贴出真实值**；维护者会先做脱敏提交，再处理根因。
