# 贡献指南

## 目录职责（改代码前先读这一节）

| 目录 | 职责 | 能不能手改 |
|---|---|---|
| `plugins/` | 插件源码，**唯一事实源** | ✅ 改这里 |
| `data/plugins/` | AstrBot 运行时加载的部署副本 | ❌ 不手改，用 `tools/plugins_sync.ps1` |
| `front_end/` | 本地 HTTP 服务与三张网页、Flutter 客户端 | ✅ |
| `paper/` | 论文源（md 主源 → html → PDF） | ✅ 改 md，重跑构建 |
| `sim/` | 数值仿真与出图脚本 | ✅ |
| `docs/` | 工程文档，索引见 `docs/README.md` | ✅ |
| `core/` | 研究知识库（理论、决策记录、术语） | ✅ |
| `scripts/` `watchdog/` | 启动与守护脚本 | ✅ |
| `data/` `backups/` `archive/` | 运行态、备份、本机归档 | ❌ 不入库 |

## 插件改动流程

```powershell
# 1) 改 plugins/ 下的源码
# 2) 只读检查：源码与运行副本是否一致
.\tools\plugins_sync.ps1 -Mode check

# 3) 确认要上线：源码 → 运行副本（整目录备份 + hash 复验）
.\tools\plugins_sync.ps1 -Mode deploy -Apply

# 4) 热修过的运行副本回灌源码（部署方向的反向，避免下次部署覆盖掉现场修复）
.\tools\plugins_sync.ps1 -Mode import -Apply
```

纪律：

1. **不要两边同时改**——`plugins/` 与 `data/plugins/` 双改必然漂移；
2. 运行副本上做的临时修复，必须用 `-Mode import` 回灌，否则下次 `deploy` 会被覆盖；
3. 例外清单（`_conf_schema.json`、`mind/relationship.py`）见 `docs/ops/文件结构与部署规范.md`；
4. 部署本身不会让新代码生效，**重启 AstrBot 才会**；改动请攒成一批，只重启一次。

## 代码约定

- Python 3.11，插件内相对导入（`from .modules import ...`），禁止跨插件直接 import；
- 一律 `pathlib.Path` / `os.path.join` 拼路径，**不写死本机绝对路径**；外部二进制用 `shutil.which()` + 环境变量兜底；
- 配置读取走 `self.config.get(key, default)`，默认值必须能安全降级；
- 日志用 `logger`，禁止 `print`；异常捕获后要么处理、要么带上上下文再抛；
- 新增配置项必须同时改 `_conf_schema.json`（描述 + 类型 + 默认值 + hint）与 README；
- 注释写"为什么"，不写"是什么"；实验性改动注明日期与依据。

## 隐私红线

提交前必须通过 `SECURITY.md` 的四条自检。任何真实 QQ 号、内网 IP、本机用户名路径、API Key、人格提示词、聊天记录、日记都不得进入 diff。

## 提交信息

```
<type>(<scope>): <一句话说明>

<body：为什么改、影响面、验证方式>
```

类型用 `feat` / `fix` / `docs` / `refactor` / `test` / `chore`。一次提交只做一件事，结构整理与逻辑修改分开。
