# 文档索引

工程文档按"读者要解决的问题"分三层。论文本体在 `paper/`，这里只放工程侧材料。

## architecture/ —— 系统怎么设计

| 文档 | 回答什么问题 |
|---|---|
| [论文代码一致性核对](architecture/论文代码一致性核对.md) | 论文第几节对应哪段代码、参数是否一致 |
| [情绪双内核收口方案](architecture/情绪双内核收口方案.md) | 情绪场与人格层为什么会打架、收口口在哪 |
| [人格参数落地表](architecture/人格参数落地表.md) | ψ / 依恋 / 防御等参数落在哪个配置项 |
| [四组审查_可测性判定](architecture/四组审查_可测性判定.md) | 哪些机制可测、用什么指标判定 |
| [core_patch_shihai](architecture/core_patch_shihai.md) | 核心引擎补丁的设计与边界 |

## ops/ —— 怎么部署、怎么排障

| 文档 | 回答什么问题 |
|---|---|
| [文件结构与部署规范](ops/文件结构与部署规范.md) | `plugins/` 与 `data/plugins/` 的关系、同步三模式、例外清单 |
| [重启观测协议](ops/重启观测协议.md) | 重启后看哪几个指标、多久判死 |
| [LOCAL_MODEL_SPEC](ops/LOCAL_MODEL_SPEC.md) | 本地小模型的用途与资源占用 |

## research/ —— 实验与成本

| 文档 | 回答什么问题 |
|---|---|
| [TOKEN_BUDGET](research/TOKEN_BUDGET.md) | 每轮 token 预算怎么切、超了先砍哪块 |
| [cache_layers_review](research/cache_layers_review.md) | 前缀缓存命中率为什么掉、怎么定位 |
| [sticky_review](research/sticky_review.md) | 上下文粘滞与窗口裁剪的取舍 |

## 阅读顺序建议

1. 先读仓库根目录 `README.md` 的"工作原理"与"识海架构"两节，建立整体认识；
2. 再读本目录 `architecture/论文代码一致性核对.md`，把论文与代码对上；
3. 要动部署或排障，读 `ops/`；
4. 要做实验、优化成本，读 `research/`。

## 维护约定

- 每篇文档开头写一句"回答什么问题"，结尾写"最后核对日期"；
- 文档里不写真实 QQ 号、内网 IP、密钥与人格提示词（见 `SECURITY.md`）；
- 代码改动导致结论失效时，同步改文档，不允许留下过期结论。
