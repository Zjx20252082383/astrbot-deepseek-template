# 识海委派层（shihai_delegation）

把“她派单、别人干活、她验收、她转述”做成一支能跑的代码。
子执行器不写记忆、不改仓库，只在 `out/<task_id>/` 里产出文件；验收由机器判，不听它汇报。

## 一、放到哪

```
C:\shihai\
├─ delegation\        ← 把本目录整个拷进来（包名可以不改）
├─ out\               ← 收货箱，一单一个目录
└─ state\             ← 账本与配额
```

依赖只有 `Pillow`（图像验收用）：`pip install pillow`

## 二、先自检

```powershell
cd C:\shihai
python -m delegation selfcheck
```

会告诉你：收货箱能不能写、账本目录在哪、四种执行器各自配没配、今天还剩多少张图。

## 三、四种执行器

| executor | 干什么 | 需要什么 | 稳度 |
|---|---|---|---|
| `local` | 用你自己的 LLM 直接写完 | 调用 `register_llm(fn)` 注入模型 | 稳 |
| `handoff` | 落盘 + `READY` 标记，交给 Trae / WorkBuddy / 人 | 外部去读 `prompt.md` | 稳（推荐演示） |
| `http_image` | 调 OpenAI 兼容生图接口，**有参考图走 edits** | `SHIHAI_IMG_BASE`、`SHIHAI_IMG_KEY`、`SHIHAI_IMG_MODEL` | 稳（有额度即用） |
| `comfy_image` | 调本地 ComfyUI，参考图先上传 | `SHIHAI_COMFY`、`SHIHAI_COMFY_WORKFLOW` | 稳（断网也能演示） |
| `manual` | 只建目录 + 写说明，人等产物 | 无 | 保底 |

### 生图带参考图怎么传

```python
from delegation import service
r = service.dispatch(
    goal="按这张参考图生成一张海报底图，色调偏冷",
    deliver="image",
    executor="http_image",          # 或 comfy_image / manual
    ref_images=[r"C:\shihai\assets\ref.png"],
)
print(r)   # {'ok': True, 'task_id': '12112130-ab12cd', 'path': 'C:/shihai/out/.../result.png', ...}
```

参考图会被**拷进工单目录的 `ref/`**，下游只认目录内路径——这样它不可能顺手读你别的文件夹。
参考图来源有白名单（默认 `C:\shihai\assets`），可用 `SHIHAI_REF_ROOTS` 改（多个用 `;` 分隔）。

### ComfyUI 的工单模板

导出一份 API 格式的 workflow json，把三处写成占位符：

- 提示词 → `__PROMPT__`
- 参考图文件名 → `__IMAGE__`（img2img / IPAdapter 的 LoadImage 节点）
- 随机种子 → `__SEED__`

然后设 `SHIHAI_COMFY_WORKFLOW=C:\shihai\wf_img2img.json`。

## 四、接进 serve.py（两处）

```python
from delegation import service as delegation

# 在路由处
if path.startswith("/delegation"):
    code, body = delegation.handle_http(path, params)
    return respond(code, body)
```

于是手机/浏览器可以直接：

- `POST /delegation/dispatch`  参数同上（`goal`、`deliver`、`executor`、`ref_images`…）
- `GET  /delegation/status?task_id=...`
- `GET  /delegation/selfcheck`

产物本身走原来的静态目录即可：`http://<本机IP>:6191/out/<task_id>/result.png`

## 五、接进小满（给她一个工具，而不是让她自由发挥）

给她两个工具，schema 就这两条：

```json
{"name": "delegate_task",
 "description": "把费力的活派给一次性执行器。适合整理长文、写脚本、生图。你只写工单，不写产物。",
 "params": {"goal": "str", "deliver": "text|file|image|audio",
            "executor": "local|handoff|http_image|comfy_image|manual",
            "output_spec": "str?", "ref_images": "list[str]?",
            "why": "str（来自你的记忆，必填）"}}
{"name": "check_delegation",
 "description": "查一单的结果。只有文件真的在、且验收通过才算成功。",
 "params": {"task_id": "str"}}
```

`why` 必填不是形式——它逼她写出“为什么现在派这一单”，也是现场能看出“情绪与记忆真的进了决策”的唯一证据。

## 六、验收与配额（写死的规矩）

| deliver | 验收 |
|---|---|
| text / file | 存在、>200 字节、不含密钥/手机号/身份证样式串 |
| image | 能解码、最短边 ≥256、灰度标准差 ≥8（不是纯色） |
| audio | 存在、>10KB |

配额：生图每天 3 张（`SHIHAI_QUOTA_IMAGE` 可改），用完直接拒单，回一句“今天不画了”。
每次委派落一条 `delegation-YYYYMMDD.jsonl`：执行器、token/张数、产物路径、是否采纳、耗时。

## 七、失败怎么处理（别装作办成了）

| 情况 | 返回 | 上层该怎么说 |
|---|---|---|
| 十分钟没产物 | `ok=False, reason="900s 内无产物"` | “这单没办成，我换个办法。” |
| 产物不合格 | `ok=False, reason="几乎是纯色"` 等 | 同上，并把原因说具体 |
| 额度用完 | `ok=False, reason="配额已用完"` | “今天不画了，明天给你。” |
| 越界路径 | `OrderRejected ACCESS_DENIED` | “这个我碰不了。” |

## 八、流水线：一个生成，另一个复核（`pipeline.py`）

```python
from delegation import pipeline
r = pipeline.run_pipeline(
    goal="把这周的实验记录整理成一页周报",
    deliver="text",
    maker_executor="handoff",      # 生成方：Trae / WorkBuddy / local
    reviewer_executor="handoff",   # 复核方：另一个 Agent
)
# r = {ok, task_id, path, verdict, review, reason}
```

规则：

1. 草稿落在 `out/<base>-s1/`，**不进父目录**，用户看不到；
2. 复核只看草稿（`input_files=[draft]`），看不见生成过程，也看不见用户是谁——防止它讨好；
3. 复核输出三行：`结论：通过/不通过`、`问题`、`建议`；
4. **判定是保守的**：没有明确“通过”一律当不通过；复核没产出也当不通过；
5. 只有通过，草稿才被拷贝成 `out/<base>/result.md` 并记账 `accepted`。

复核方的提示词模板已内置（`DEFAULT_REVIEW_SPEC`），也可以自己写一份传 `review_spec=`。

诚实边界：复核 Agent 是**文字审**。它能查“事实有没有来源、有没有禁忌、格式对不对”，查不了“图好不好看、翻唱像不像”——那两样要么人审，要么另配视觉/音频模型。

## 九、后台跑：不占聊天进程（`queue.py`）

```python
from delegation import start_workers, submit, progress

start_workers(workers=2)          # 进程启动时调一次；2 个线程，一个专门留给 RVC/生图
job_id = submit(goal="整理长笔记", deliver="text", maker_executor="handoff",
                reviewer_executor="handoff")   # 立刻返回，不等结果

# 每次要回话时查一次，不阻塞
p = progress(job_id)
p["line"]   # "还在做「整理长笔记」，已经 42 秒" / "还在排队，前面还有 1 单" / "好了" / "没成：复核未通过…"
```

- SQLite 存队列（`state/jobs.db`），进程重启不丢单；
- 启动时 `recover()` 会把僵死的 `running` 回队列，最多重试 2 次，超了标 `interrupted`；
- 聊天进程只做两件事：入队、查进度。**永远不等结果**，也就不可能被长任务卡住。

## 十、RVC 翻唱也走同一条队列（`executor="rvc"`）

```python
job = submit(goal="用这段参考音频翻唱《晴天》第一段", deliver="audio",
             executor="rvc", ref_images=[r"C:\shihai\assets\my_voice.wav"])
```

默认连 `http://127.0.0.1:18888`，接口约定：

| 用途 | 路径 | 传什么 |
|---|---|---|
| 提交 | `POST /submit` | `{text, task_id, ref_audio, input_audio}` → `{job_id}` |
| 查询 | `GET /status?job_id=...` | `{state: running/done/failed, url 或 output_path}` |

可用 `SHIHAI_RVC`、`SHIHAI_RVC_SUBMIT`、`SHIHAI_RVC_STATUS`、`SHIHAI_RVC_POLL`（默认 5s）、`SHIHAI_RVC_DEADLINE`（默认 1800s）改。

因为 RVC 一跑十几分钟，`workers` 设 2：一个被 RVC 占住，另一个还能处理别的单。查询失败不当作失败，继续等；只有 `failed` 或超时才收工。

## 十一、跑测试

```powershell
python -m delegation.test_smoke
```

十五项，全部离线、不烧额度：文字通过、过短被拒、带参考图生图通过、纯色被拒、越界被拦、重复单被拒、敏感串被拒、配额拒单、流水线通过/不通过/含糊、队列不阻塞、RVC 未配置不崩、进度话术、重启恢复、账本有记录。
