# 抖音发作品（真机 + adb）

让小满能在抖音发一条作品。**只做发布，不读私信、不回复评论。**

这个目录不进 git：`.git/info/exclude` 里加了 `scripts/douyin_post/`，
只存在于这台机器。

## 为什么是这条路

| 路径 | 结论 |
|---|---|
| 抖音开放平台 | 发布能力对企业开放，个人辅助账号申请不到 |
| 协议逆向 | 抖音有签名与设备指纹校验，改版即失效，且违反用户协议 |
| 模拟器 + adb | 本机没装模拟器；MuMu 官网直链抓不到，暂缓 |
| **真机 + 无线 adb** | **当前采用**，代价是手机要开着无线调试、端口每次重开都会变 |

## 环境（实测于 2026-11，荣耀 200 Pro / ELP-AN00 / 1224x2700）

### 连接

USB 走不通：荣耀用私有 HDB 协议而不是标准 ADB 接口，
设备管理器里 `MI_01` 那个 HDB Interface 是 `Status=Error`（缺驱动），
所以 `adb devices` 永远为空。要修得装 Honor Suite，暂时没必要。

改用无线调试：

1. 手机：设置 → 关于本机 → 连点版本号开开发者选项 → 无线调试 → 打开
2. 点"使用配对码配对设备"，会给出**配对码 + IP:配对端口**
3. 电脑上：
   ```
   E:\platform-tools\adb.exe pair <IP>:<配对端口>    # 然后按提示输配对码
   E:\platform-tools\adb.exe connect <IP>:<主连接端口>
   ```
   主连接端口是"无线调试"页面顶部 **IP 地址和端口** 那一行，和配对端口不是一个。
4. `adb devices -l` 能看到 `device product:ELP-AN00` 就成了

坑：
- 校园网不同子网、网关挡配对端口入站，配对端口经常连不上。
  同一个网络里多试几次、或者用手机热点能好一些。
- `adb mdns services` 在这里是空的（多播被禁），端口只能人肉看。
- 每次关掉无线调试，**主连接端口都会变**，得重新看、重新 connect。

### 中文输入

`input text` 只认 ASCII，中文直接 `NullPointerException`；
`cmd clipboard set text` 这台机器没有实现；`keyevent 279` 粘贴也没用。
唯一能用的办法是装 ADBKeyboard 走广播：

```
E:\platform-tools\adb.exe install -r ADBKeyboard.apk
E:\platform-tools\adb.exe shell ime enable com.android.adbkeyboard/.AdbIME
E:\platform-tools\adb.exe shell ime set com.android.adbkeyboard/.AdbIME
```

首次 `ime enable` 报 `Unknown input method` 是正常的，**再跑一遍就好**。
`settings get secure default_input_method` 应回 `com.android.adbkeyboard/.AdbIME`。

## 用法

```
set ADB=E:\platform-tools\adb.exe
set ADB_SERIAL=<手机IP>:44535      :: 换成你当前的主连接端口

python douyin_post.py --inspect           :: 打印当前页面控件，改选择器时用
python douyin_post.py --caption "文案" --dry   :: 走到发布页停住，不点发作品
python douyin_post.py --caption "文案"        :: 真发
```

`--media-index` 选相册里第几张（1 是最新一张）。

## 实测控件表（荣耀 200 Pro，抖音当前版本）

| 步骤 | 定位方式 | 值 |
|---|---|---|
| 首页 → 拍摄页 | **只能坐标** | 底部 ＋ 在 `(612, 2585)`，屏幕比例 `(0.500, 0.957)` |
| 首页 dump | 不可用 | 视频流永不 idle，`uiautomator dump` 必报 `could not get idle state` |
| 拍摄页 → 相册 | `content-desc="相册"` | `id` 尾 `cnv`，bounds `[774,2076][1178,2417]` |
| 相册分类 tab | `text="图片"` | `id` 全为 `3yr`，bounds `[562,532][660,598]` |
| 相册格子 | 位置 | 无 text/desc，按 3 列网格；第一格中心约 `(168, 658)` |
| 预览页 → 编辑页 | `text="下一步"` | 底部红按钮，兜底坐标 `(874, 2580)` |
| 编辑页 → 发布页 | `text="下一步"` | `id` 尾 `ths`，bounds `[818,2560][1005,2626]` |
| 描述框 | `id` 尾 `h-i` | 标题框 `id` 尾 `imv`；描述框 bounds `[52,1179][1198,1498]` |
| **发作品** | **只能坐标** | 自绘按钮无文本节点，`(990, 2590)`，比例 `(0.809, 0.959)` |
| 权限弹窗 | 坐标 | `GrantPermissionsActivity`，"仅使用期间允许" `(612, 1846)` |

相机/录音/相册读权限用 `pm grant` 一次性授完，之后不再弹：

```
adb shell pm grant com.ss.android.ugc.aweme android.permission.CAMERA
adb shell pm grant com.ss.android.ugc.aweme android.permission.RECORD_AUDIO
adb shell pm grant com.ss.android.ugc.aweme android.permission.READ_MEDIA_IMAGES
adb shell pm grant com.ss.android.ugc.aweme android.permission.READ_MEDIA_VIDEO
```

## 素材入库

抖音只认相册里"最新"的图当第一格，所以要先推进去再让媒体库扫一遍：

```
adb push local.png /sdcard/Pictures/
adb shell am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file:///sdcard/Pictures/local.png
```

核对（`content query` 不支持 `--limit` 和 `--where ... LIKE`，只能 sort + 自己过滤）：

```
adb shell content query --uri content://media/external/images/media --projection _display_name:date_added --sort "date_added DESC"
```

## 已知限制

- **没有真正发布过**。全链路走到发布页、文案落进描述框都验证了，
  但"发作品"那一下没点过 —— 那是不可逆的外部动作，要发也是先问过再发。
- 首页只能按坐标点，所以**换了分辨率或抖音改了底部栏高度就会崩**。
  换机型时先 `--inspect` 不了首页，只能靠截图量坐标。
- 相册格子是位置选择，第一格永远是相册里最新的一张图（或视频），
  选错素材就发错内容 —— 推送图片顺序要自己控制。
- 账号有被判定为异常设备的风险，这是自动化本身带来的，代码层面消除不掉。
- 发布后抖音可能弹"发布成功"页或引导页，脚本没处理，需要手动退出。

## 文件

- `adb_ui.py` —— adb + uiautomator 封装：`dump` 带重试、按 text/desc/id 找节点、
  `type_text` 走 ADBKeyboard 的 base64 广播、`clear_text` 清空输入框
- `douyin_post.py` —— 发布流程：首页 → 拍摄页 → 相册 → 选图 → 编辑页 → 发布页 → 文案 → 发作品
- `dump_nodes.py` —— 解析导出的 uiautomator xml，打印 text/desc/id/bounds/clickable
- `ADBKeyboard.apk` —— 中文输入用的输入法（17,374 字节）
- `_shots/` —— 真机截图和控件树，改选择器时对照用
