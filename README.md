# 识海（ShiHai）

一个跑在自己电脑上的「小满」：AstrBot 插件承载人格、记忆与行为，RVC 负责翻唱，手机端 `serve.py` 把手伸到安卓上。这份 README 只讲**目录与架构**，其余说明文档在 `docs/` 里。

2026-12-04 做过一次目录重构：源码统一收进 `src/`，运维收进 `ops/`，文档收进 `docs/`，开发工具收进 `dev/`，外部可执行件收进 `deps/`。旧路径（`scripts/`、`tools/`、`tests/`、`sim/`、`paper/`、`engines/`、`watchdog/`）已不存在。

## 一、七层结构

```
├── .gitignore
├── README.md
├── config/                  # 静态配置 (runtime.json, webui.json, onebot_*.json)
├── data/                    # 纯运行时数据 (已在 gitignore 中)
├── deps/                    # 外部依赖及可执行文件 (pikafish 引擎、cloudflared)
├── docs/                    # 交付文档：只放最新一版项目计划书
│   └── 识海项目计划书.pdf   #   32 页唯一交付件；源稿在 dev/plan_src
├── ops/                     # 运维与启停
│   ├── startup/             #   restart_bot.ps1、各 *_hidden.vbs 与 启动/在线/离线 bat
│   ├── watchdog/            #   watchdog.ps1、模式切换、冷却时间戳、boot 日志
│   ├── maintenance/         #   账单分析、缓存探针、token_budget、网络修复
│   ├── douyin_post/         #   抖音发布/巡查/浏览
│   └── local_vlm/           #   本地读图
├── src/                     # 所有源码
│   ├── plugins/             #   主插件与同伴插件（真身）
│   │   └── astrbot_plugin_shihai_behavior/
│   ├── front_end/           #   serve.py、chess_service.py、观测台网页、APK、assets
│   └── clients/             #   flutter_client / snowluma / desktop_pet
├── demo/                    # 独立可跑的对话 Demo（自带插件与部署脚本，不依赖主系统）
├── tools/                   # 兼容入口：voice_archive_merge.py 转发 dev/tools 真身
└── dev/                     # 开发者工具
    ├── tests/               #   单元测试与回归自测
    ├── sim/                 #   仿真脚本
    ├── tools/               #   开发辅助脚本（voice_archive_merge、build_*、_probe_*）
    └── plan_src/            #   计划书构建源（tex/、figs/），交付件在 docs/
```

## 二、为什么还留着三个 junction

AstrBot 自己写死了「插件必须在 `data/plugins`」，几处老代码也还认 `front_end`、`snowluma` 这种老名字。为了让它照常跑，根目录保留三个目录联接（`mklink /J`），都指向 `src/` 下的真身：

| 联接 | 指向 | 谁在用 |
| --- | --- | --- |
| `data/plugins` | `src/plugins` | AstrBot 插件加载器（硬编码） |
| `front_end` | `src/front_end` | 少量老脚本的历史路径 |
| `snowluma` | `src/clients/snowluma` | 仍在跑的 node 进程 |

**改代码只改 `src/` 下的真身**，改 junction 那一侧等于改真身（同一个目录）。

## 三、路径锚点（改布局前先看这段）

重构后不能再靠 `parents[N]` 数层数，新增了两个锚点：

- `src/front_end/serve.py`：`ROOT = _find_root(BASE)`，往上找同时有 `config/` 与 `data/` 的那一层；`DATA_ROOT`、`CONFIG_FILE`、`LOG_FILE`、`RELEASES_DIR` 全由它推出。
- `src/plugins/astrbot_plugin_shihai_behavior/_paths.py`：`REPO / DATA / PLUGIN_DATA / FRONT_END`。根级文件 `from ._paths import REPO`，`modules/`、`tools/` 里 `from .._paths import REPO`。

以后目录再动，只改这两处，别再散落写 `Path(__file__).resolve().parents[3]`。

## 四、运行时与进程（端口）

| 进程 | 启动方式 | 端口 |
| --- | --- | --- |
| AstrBot | 计划任务 `BotAstrBot` → `wscript ops\startup\astrbot_service_hidden.vbs`（cwd=仓库根） | 6199 aiocqhttp / 6185 WebUI |
| serve.py | `pythonw serve.py`（cwd=`src\front_end`） | 6191 |
| 遥测录制 | watchdog 拉起 `遥测录制.py`（cwd=`src\front_end`） | 写 `data/telemetry/` |
| RVC | `E:\AI\rvc-ai-cover\tools\ai_cover_service.py` | 18888 |
| Ollama | `ollama serve` | 11434 |
| snowluma | `src\clients\snowluma\node.exe src\clients\snowluma\index.mjs` | 3000 / 3001 / 5099 |

计划任务 `BotWatchdog` 每 3 分钟跑 `wscript ops\watchdog\watchdog_hidden.vbs`，检查 RVC / AstrBot / serve / snowluma，掉了按冷却时间拉起来。

日志：`data/logs/astrbot.log`（主）、`data/watchdog.log`（守护）、`ops/watchdog/astrbot_boot.log` 与 `snowluma_boot.log`（启动 stdout）、`src/front_end/logs/vision_local.log`（读图）。

## 五、插件分工（`src/plugins/`）

- `astrbot_plugin_shihai_behavior` — 主体：人格、记忆、行为、工具网关（`main.py` + `modules/` + `behavior/` + `suite.py`）。
- `astrbot_plugin_shihai` — 记忆库与图结构。`shihai_psyche` — 心理状态。`shihai_guard` — 表达归界。
- `shihai_sms` — 短信待办。`shihai_phone` — 手机能力（`phone_control` / `phone_status`）。
- `shihai_tools` — 通用工具。`ai_cover` + `clonetts` — 翻唱与音色。`desk_bridge` — 桌宠桥。`autobackup` — 定时备份。

主插件内部：`modules/` 放单一职责模块（`will` 意愿格、`self_book` 本子、`self_drive` 内驱力、`douyin_watch` 抖音、`cover` 翻唱、`tool_registry` 工具名唯一真相源、`tool_gateway` 转发），`behavior/` 放生成与发送，`tools/` 放自测脚本。

## 六、她的数据（`data/plugin_data/`）

- `shihai/book.jsonl` — 本子：她自己写的「想做什么、什么时候再开口」事件流（add / surface / close / offer），回放即状态。
- `shihai/will.json` — 意愿格（只由她填、必留痕）。`shihai/self_ledger.jsonl` — 内驱力账本（含 `wish_id`）。
- `shihai/douyin_watch.json` — 抖音流水（`rounds` / `notes` / 汇报日）。`shihai/cover_library/` — 本地曲库。
- `astrbot_plugin_qq_toolbox/memory_v2/` — 记忆真身：`fact.json`、`event_snapshot.json`、`event_archive.json`、`transcript.db`。
- 聊天记录与记忆库不进清理范围：`src/front_end/assets/history.jsonl`、`data/10000001/`、`src/clients/snowluma/data/`。

## 七、三条硬规则

1. **只有 `data/plugins/`（= `src/plugins/`）是真身**：改动要重启才生效；重启前必须经鑫鑫同意，改动攒一批只重启一次。
2. **备份不落仓库**：临时 `.bak_*`、旧版本、构建产物用完即删；要回溯就去 git 历史，仓库里不再堆归档副本。
3. **命名不带版本号**：一个东西一个名字（`识海悬浮客户端.apk`、`识海项目计划书.pdf`），历史版本交给 git。

## 八、常用命令

```powershell
# 重启机器人（唯一入口；会跑四项启动自检）
pwsh -File ops\startup\restart_bot.ps1

# 只重启手机端
Start-Process pythonw.exe -ArgumentList serve.py -WorkingDirectory src\front_end -WindowStyle Hidden

# 插件级自测（工作目录设在插件根）
cd src\plugins\astrbot_plugin_shihai_behavior
$env:PYTHONIOENCODING="utf-8"; python tools\gateway_selftest.py

# 仓库级回归
cd dev\tests; python test_temporal.py

# 记忆库维护
python src\plugins\astrbot_plugin_shihai_behavior\tools\memory_maint.py
```

## 九、账号（占位符）

仓库里所有 QQ 号与群号都是**占位符**，真实值只存在于本机 `data/`（已 gitignore），不入库。

| 占位 | 含义 |
|---|---|
| `10000001` | owner（机器人的主人） |
| `10000002` | bot 自己 |
| `10000003` / `10000004` | 另外两个测试号 |
| `900000001` ~ `900000003` | 三个实验群 |

要跑起来：复制 `data/config/` 的模板为实际配置，把自己的号填进去即可；代码里不会再有任何真实号段。

## 十、目录逐层说明

**`config/` — 静态配置**：`runtime.json`（模型/工具集）、`onebot_10000001.json` 与 `onebot_10000002.json`（两个号的适配器）、`webui.json`、`ui.json`、`notifications.json`。

**`data/` — 纯运行时**（AstrBot 真正读写的地方，已 gitignore）
- `plugins/` 是到 `src/plugins` 的联接；`plugins_offline/`、`skills/` 是空壳。
- `plugin_data/` 她的一切（见第六节）；`10000001/`、`10000002/` 两个 QQ 号的会话库。
- `douyin_web_profile/` 抖音网页登录态（Playwright profile，353MB，删了要重新扫码）。
- `douyin_media/` 抓回来的图文视频；`voice_dataset/` RVC 训练音频（210MB）。
- `dist/` WebUI 前端静态文件（dashboard 用，运行时必需）；`knowledge_base/`、`t2i_templates/`、`webchat/`、`temp/`、`logs/`、`telemetry/`。
- 单文件：`data_v4.db`（主库）、`cmd_config.json`、`plugins.json`、`mcp_server.json`、`sys-face-catalog.json`。
- `astrbot_backup_*.zip` 4 个（约 23MB）：`autobackup` 插件产物。

**`deps/` — 外部可执行件**：`pikafish/`（象棋引擎 exe + `pikafish.nnue` 48MB + `Wiki/`）、`cloudflared/`（内网穿透单文件）。

**`docs/` — 交付文档**
- 只放一件：`识海项目计划书.pdf`（32 页最新版）。不放源稿、不放旧版本，历史交 git。
- LaTeX 源与图源在 `dev/plan_src/`（构建用，不是交付物）。

**`ops/` — 运维**
- `startup/`：`restart_bot.ps1`（唯一重启入口）、`astrbot_service_hidden.vbs` + `astrbot_start.bat`、`serve_service_hidden.vbs` + `serve_start.bat`、`snowluma_service_hidden.vbs` + `snowluma_start.bat`、`启动机器人.bat` / `在线模式.bat` / `离线模式.bat`。
- `watchdog/`：`watchdog.ps1` + `watchdog_hidden.vbs`、`mode.ps1` / `mode.txt`（在线/离线）、冷却时间戳 `cool_*.txt`、`bot_qid.txt`、`qq_bgpath.txt`、boot 日志。
- `maintenance/`：`bill_*.py`（账单）、`cache_diag_probe*.py`（缓存探针）、`token_budget/`（成本）、`网络修复/`、论文构建与检查脚本。
- `douyin_post/`：抖音发布、巡查、消费端浏览（Playwright，profile 在 `data/douyin_web_profile/`）。
- `local_vlm/`：本地读图 `look.py`（rapidocr 抄字为主，VLM 依赖 Ollama）。

**`src/plugins/astrbot_plugin_shihai_behavior/`（主插件）**
- 入口与 mixin：`_paths.py`（路径锚点）、`main.py`、`dafeiyu_core.py`、`cover.py`、`draw.py`、`suite.py`、`persona_loader.py`、`sanitize.py`、`exit_gate.py`、`audience_gate.py`、`scene_registry.py`、`scene_resolve.py`。
- `behavior/`：`generator.py`（生成与发送 `ProactiveSender`）、`actions.py`、`intent.py`、`policy.py`、`schedule.py`、`tasks.py`、`evolution.py`。
- `modules/` 38 个单一职责模块：记忆（`memory.py` 事实/情景两层 + `transcript_store.py`、`context_builder.py`）、意愿与自驱（`will.py`、`self_book.py`、`self_drive.py`、`selfstate.py`）、抖音（`douyin_watch.py`、`douyin_patrol.py`）、工具网关（`tool_registry.py`、`tool_gateway.py`、`tool_families.py`、`tool_retriever.py`）、门与场景（`modes.py`、`quiet_hours.py`、`privacy_gate.py`、`relational.py`、`commitments.py`）、能力接入（`voice.py`、`asr*.py`、`app_push.py`、`chess.py`）。
- `tools/`：插件自带自测与 `memory_maint.py`；`temporal/`：时间槽与冻结间隔；`voice_archive/`、`voice_cache/`、`stickers/`、`views/`。

**`src/front_end/` — 入口**
- `serve.py` 手机端 HTTP 服务（6191：读图、看屏、翻唱转发、指令队列、棋局、观测台数据）；`chess_service.py` 象棋对局（引擎走 `deps/pikafish`）。
- 网页：`chat.html`、`记忆星云.html`、`识海心智观测台.html`；`遥测录制.py` 写 `data/telemetry/`。
- `识海悬浮客户端.apk` 可安装的安卓端（21.3MB arm64）；`assets/`（历史 jsonl 等）、`expressions/`、`_vision_uploads/`。

**`src/clients/` — 客户端**
- `flutter_client/`：安卓端 Flutter 源码（`lib/chess_page.dart`、`main.dart` 第三档「棋局」）。
- `snowluma/`：Electron 客户端（`index.mjs`、自带 `node.exe`、`client/`、`native/`、`config/`、`data/` 29MB 会话数据）。
- `desktop_pet/`：桌宠外壳（`pet.py` tk 窗口 + 气泡、`assets/` 7MB、`启动桌宠.bat`）。

**`dev/` — 开发者工具**
- `tests/`：`test_temporal*.py`、`test_commitment_dual_stamp.py`、`test_gold_temporal.py` 等回归。
- `sim/`：`shihai_sim.py` 主脚本、`relational_check.py`，输出在 `out*/`。
- `tools/`：正式自测 `selfcheck.py` 与一次性诊断脚本（`_patch_*` 改代码、`_probe_*` 探针、`build_*` 构建）；不属于运行链。

**根目录其他**：`demo/`（QQ 侧示例插件与部署脚本）、`tools/`（单文件兼容壳）、`releases/`（对外发布物 `dsh-go-1.3.0-arm64.apk` 228MB + `SHA256SUMS`）、`logs/`（snowluma 日滚日志）、`_elev_marker.txt`、`astrbot.lock`、`.astrbot`。
