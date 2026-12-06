# 大肥鱼桌宠 v1

一个常驻 Windows 桌面的透明小窗。点一下就能和本机 AstrBot 里的小满说话，
可以顺手把当前屏幕截图发给她看；**默认不主动开口，只在被唤醒时说话**。

## 启动 / 退出

- 双击 `启动桌宠.bat`（无控制台窗口）
- 退出：在角色上右键 → 退出；位置、大小、表情、开关都会记到 `pet_config.json`

## 交互一览

- 左键拖动：挪位置（松手后记住）
- 左键单击：打开聊天框（点气泡则是把气泡收起）
- 聊天框里回车发送；勾上「带上屏幕截图」，这句话就会附一张刚才的整屏截图
- 聊天框「看屏幕」：直接问一句「看看我屏幕上是什么」
- 右键：说话 / 看屏幕 / 新对话 / 只在唤醒时说话 / 安静模式 / 大小 / 换表情 / 回到右下角 / 退出

## 接的是哪个后端

走 AstrBot 自己的 WebUI 接口（不碰 QQ 那条链路）：

1. `POST /api/auth/login` 拿 JWT —— 账号密码直接读 `../data/cmd_config.json` 的 `dashboard` 段，不再存第二份
2. `POST /api/chat/post_file` 上传截图，拿 `attachment_id`
3. `POST /api/chat/send`（`session_id` + parts 里带 `image`）流式收回复

- 默认地址 `http://127.0.0.1:6185`，端口跟着 `cmd_config.json` 走
- 想改地址/账号：在 `desktop_pet/` 放 `astrbot_client.json`
  `{"base": "http://127.0.0.1:6185", "username": "...", "password": "..."}`
- 会话 ID 存在 `pet_config.json` 的 `session_id`，默认 `desktop_pet_10000001`；右键「新对话」会换一条新的
- 截图只落在本地 `.cache/screen.png`（每次覆盖），再由本机 AstrBot 交给视觉模型；对话流水另存 `chat_log.jsonl`

## 文件

| 文件 | 作用 |
| --- | --- |
| `pet.py` | 主程序（PyQt6 + Win32 分层窗口 + 聊天框） |
| `astrbot_client.py` | 登录 / 传图 / SSE 收回复的最小客户端 |
| `assets/expr/*.png` | 12 张表情图，文件名即表情名 |
| `lines.txt` | 预设台词库，一行一句，格式 `表情|台词` |
| `pet_config.json` | 位置 / 大小 / 表情 / `wake_only` / `attach_screen` / `session_id` |
| `.cache/screen.png` | 最近一次发给模型的截图 |
| `chat_log.jsonl` | 本机聊天流水（role / text / 是否带图） |

## 改台词

`lines.txt` 里这样写，表情名可省略：

```
happy|鑫鑫，我在呢。
calm|打洲呢？我在旁边看着。
stare|血不多了就先撤。
```

可用表情（左为文件名，括号是菜单里显示的中文）：

`calm(平静)` `happy(开心)` `love(喜欢)` `sulk(嘟嘴)` `sleepy(困)` `confused(茫然)` `surprised(惊讶)` `stare(盯)` `proud(得意)` `excited(兴奋)` `drool(馋)` `sad(失落)`

改完保存即可，下一次「说一句」就会用上新词。接上 AstrBot 后，回复的表情是按内容关键词挑的。

## 配置项

`pet_config.json` 里几个关键键：

- `wake_only`：默认 `true`，只在被唤醒时说话；关掉才会空闲自动开口
- `muted`：静音（连预设台词都不主动说）
- `attach_screen`：聊天框里「带上屏幕截图」的默认勾选状态
- `session_id`：AstrBot 里的会话标识

## 技术说明

Windows 上 Qt 的 `WA_TranslucentBackground` 在这台机器渲染不出内容，所以改成自绘 PNG → `UpdateLayeredWindow` 推逐像素 alpha 位图，Qt 只负责窗口与鼠标事件。进程设置为 DPI 感知 + 关闭 Qt 缩放，保证位图与屏幕像素 1:1，不会被系统拉伸糊掉。

网络请求放在后台线程，回复通过 120ms 轮询回主线程上气泡，界面不卡。

## 已知限制

- 桌面这条线是 AstrBot 的 **webchat 会话**：人设、长期记忆和 QQ 私聊共用一份，但对话上下文是各自一条线程（不是 QQ 私聊那条的原窗口）
- 全屏截图会把她自己的桌宠也拍进去，属于预期
- 没有做开机自启，需要的话加一个计划任务即可
