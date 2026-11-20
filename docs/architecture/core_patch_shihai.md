# AstrBot 核心补丁：主动轮次的工具裁剪（C3）

## 为什么有这个文件

这个改动不在 `data\plugins` 里，而是改了 AstrBot 的核心包。
`pip install -U astrbot` 会把它覆盖掉，而且覆盖时不会报任何错——
只会悄悄回到"每次主动轮次全量送 72 个工具、多付 2.3 万 token"的老样子。
所以单独记一笔，升级后照下面重打一次即可。

## 根因（2026-11-16 实测）

`OnLLMRequestEvent` 钩子只在消息处理管道里分发：

- `astrbot/core/pipeline/process_stage/method/agent_sub_stages/internal.py:192`
- `astrbot/core/pipeline/process_stage/method/agent_sub_stages/third_party.py:116`

而定时任务走的是 `astrbot/core/cron/manager.py` 的 `_woke_main_agent()`，
它自己 `ProviderRequest()` + `build_main_agent()`，**整条链路不经过管道**。

于是 `astr_main_agent.py:401` 那个分支被无条件走中：

```python
if (persona and persona.get("tools") is None) or not persona:
    toolset = tmgr.get_full_tool_set()      # 全部 72 个
...
req.func_tool.merge(toolset)                # 无条件并集
```

结果：`data\plugins` 里 `prune_tools` 的 `[toolrag] 动态裁剪 72→19` 一次都没打印。

## 证据（同一天，同一进程）

```
[2026-11-16 11:49:41] [modules.toolbox:1682] [toolrag] 动态裁剪 72→6，schema 31249→4733（省 26516，84.9%）
[2026-11-16 12:00:00] [sources.openai_source:99] [TOOL_DEBUG][非流式] 发送给LLM的工具: [ ... ]
```

11:49 是用户发消息（走管道 → 有裁剪）；12:00 是 cron「每天中午自己回评论」触发，
三次请求（12:00:00 / 12:00:30 / 12:01:00）全部无裁剪行。

按 schema 31249 字符 ≈ 22,772 token 计：

| 任务 | 时刻 | 轮次 | 白付 token/天 |
|---|---|---|---|
| 每天中午自己回评论 | `0 12 * * *` | 3 | ~68,000 |
| 每晚 23:30 写日记 | `30 23 * * *` | 1–2 | ~23,000–45,000 |

## 改动内容

文件：`C:\Users\zjx\AppData\Local\Programs\Python\Python311\Lib\site-packages\astrbot\core\cron\manager.py`

两处：

1. 文件头新增模块级常量 `_CRON_TOOL_ALLOWLIST`（8 个工具）：
   `send_message_to_user / read_douyin_comments / reply_douyin_comment /
   write_diary / read_diary / shihai_recall / recall_transcript / memory_remember`
2. `_woke_main_agent()` 里，在 `build_main_agent()` 之后、`runner.step_until_done()`
   之前，按白名单裁 `req.func_tool`，并打一行 `[cron-prune] 主动轮次工具 72→N`。

为什么放在这个位置有效：`build_main_agent` 内部是
`agent_runner.reset(request=req, ...)`，传的是 **req 对象本身**而不是工具快照，
所以后面改 `req.func_tool` 对每一轮都生效。

白名单可以用配置覆盖：在 AstrBot 的配置里加 `cron_tool_allowlist`（字符串数组），
两条 cron 任务以后要新工具时改这里，不用动代码。

## 怎么验证生效

1. 重启 bot（`astrbot.exe run`，PID 59140）
2. 等到下一个 cron 时刻，或者手动等 23:30 写日记
3. `data\logs\astrbot.log` 里出现：
   `[cron-prune] 主动轮次工具 72→8，保留=send_message_to_user,...`
4. 同一次请求的 `[TOOL_DEBUG]` 行，工具名从 72 个缩到 8 个

没出现就是补丁被覆盖了，照上面的代码重打。

## 恢复原状

同目录有备份：`manager.py.bak_20261116_cronprune`
直接改名覆盖回去即可。

## 风险

- 白名单是"够用"而不是"万能"。以后新增 cron 任务如果需要别的工具（比如让它
  自己发抖音、自己查天气），要把它加进 `cron_tool_allowlist`，否则模型拿不到工具，
  会表现为"她说要做什么但没做"。
- 裁剪用的 `try/except`：裁剪本身失败时不会中断任务，只是按全量继续，
  并打 `[cron-prune] 裁剪失败` 的 warning。