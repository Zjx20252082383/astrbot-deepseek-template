# dsh-Go ↔ 小满 记忆桥（已接好）

## 一、装 dsh-Go

安装包：`releases/dsh-go-1.3.0-arm64.apk`（239MB，v1.3.0，sha256 校验过与官方 SHA256SUMS 一致）。
手机上传过去点安装；安卓会提示"未知来源"，允许一次即可。

首次打开会问你：本机跑 DSH（在 App 内装 Ubuntu+Node，慢一点），还是连电脑上的 DSH（你电脑上没 DSH，选本机）。
之后要填模型：走你现在那把阿里云百炼的兼容端点

- Base URL：`https://ws-znxp0lzzpe4mk1x0.cn-beijing.maas.aliyuncs.com/compatible-mode/v1`
- Model：`deepseek-v4.1-flash-1017`
- API Key：`data/cmd_config.json` 里 `aliyun_bailian_source` 那把（别贴到聊天里）

## 二、把记忆桥接上（MCP）

电脑这边已经在跑了，两个端口：

| 端口 | 服务 | 作用 |
| --- | --- | --- |
| 6191 | `front_end/serve.py` | 小满的宿主，记忆真正存在这里 |
| 6192 | `scripts/dshgo_memory_mcp.py` | MCP Server，给 dsh-Go 调的窗口 |

MCP 端点（Streamable HTTP）：`http://100.120.103.33:6192/mcp`
（100.120.103.33 是你电脑的 Tailscale 地址；手机和电脑同一个 Tailscale 网就行）

dsh-Go 里装 `dsh-mcp-center`（设置 → MCP Center → ＋ Add MCP server）：

- 类型：Streamable HTTP
- 名称：`shihai`
- URL：`http://100.120.103.33:6192/mcp`
- 认证：none

保存后状态应显示 `Connected (2 tools)`，两个工具：

- `memory_ingest(text, role)` —— 把一轮对话写进小满的记忆，一问一答各调一次
- `memory_recall(query, limit, hours)` —— 按关键词取，空关键词取最近几条

## 三、桥是怎么工作的

```
dsh-Go 聊完一轮
   └─ MCP memory_ingest ─→ POST 127.0.0.1:6191/api/memory/ingest
                              └─ 追加 front_end/dshgo_memory.jsonl
小满接 QQ / 悬浮球消息
   └─ _chat_with_live() 里垫一句 _bridge_note(60)
      「手机上的 dsh-Go 那边，最近这会儿你们聊过：…」
```

- 还是单向落库、双向读取：dsh-Go 不主动写，小满就看不到；小满这边不会回灌给 dsh-Go 的历史。
- 只垫最近 60 分钟、最多 3 条、每条 120 字，不会把上下文灌爆。
- 文件超过 4MB 自动只留最近 2000 行。

## 四、手动测一下桥通不通

电脑上：

```powershell
# 写一条
Invoke-WebRequest http://127.0.0.1:6191/api/memory/ingest -Method POST `
  -Body '{"role":"assistant","text":"桥测试"}' -ContentType application/json

# 取回来
Invoke-WebRequest "http://127.0.0.1:6191/api/memory/recall?q=桥&limit=5"
```

手机上用 dsh-Go 问它一句"调用 memory_recall 看看最近记了什么"，它能列出条目就通了。

## 五、开机自启

`识海记忆桥.lnk` 已放进启动目录，指向 `pythonw.exe scripts\dshgo_memory_mcp.py`。
`serve.py` 由 `识海控制台.lnk` 管，两个都起来才完整。
手动重启 MCP 桥：

```powershell
Stop-Process -Id (Get-NetTCPConnection -LocalPort 6192).OwningProcess -Force
Start-Process "C:\Users\zjx\AppData\Local\Programs\Python\Python311\pythonw.exe" `
  -ArgumentList "scripts\dshgo_memory_mcp.py" `
  -WorkingDirectory "E:\Users\zjx\Desktop\deepseek接QQ小号"
```
