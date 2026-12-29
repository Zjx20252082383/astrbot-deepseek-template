package com.example.shihai_client

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Intent
import android.graphics.Path
import android.graphics.Point
import android.graphics.Rect
import android.net.Uri
import android.provider.AlarmClock
import android.util.Log
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo

/**
 * 小满的手：点、长按、滑、返回/主页/最近任务/通知栏、开应用，外加「按需看一眼」。
 *
 * 只被 FloatingService 的指令轮询调用，自己不联网、不轮询屏幕。
 * 2026-11-24 鑫鑫定的口径：只做操作，不主动读屏（省 token）；
 * 后来补了一条 look：被叫到时读一次控件文字，读完就停，不常开。
 * 坐标一律用 0~1 的屏幕比例，电脑那边算好再发下来，免得两边分辨率不一致点偏。
 */
class ShihaiAccessibilityService : AccessibilityService() {

    companion object {
        private const val TAG = "shihai-hand"

        @Volatile
        private var inst: ShihaiAccessibilityService? = null

        /** 无障碍服务连上了没有；没连上时所有动作都会明确报错，而不是静默失败。 */
        fun ready(): Boolean = inst != null

        fun hand(): ShihaiAccessibilityService? = inst
    }

    override fun onServiceConnected() {
        super.onServiceConnected()
        inst = this
        // 手一连上就自己开轮询：以前只靠悬浮球，球一关闹钟就再也定不上。
        runCatching { PhonePoller.start(applicationContext) }
            .onFailure { Log.w(TAG, "启动指令轮询失败", it) }
        Log.i(TAG, "无障碍服务已连上")
    }

    override fun onDestroy() {
        if (inst === this) inst = null
        super.onDestroy()
    }

    override fun onInterrupt() {
        // 不需要：我们不做焦点/输入法那类拦截
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // 不需要读屏事件
    }

    /**
     * 按需看一眼：读**一次**当前界面的控件文字，不截图、不轮询。
     *
     * 只取文字（text / contentDescription），不取布局、不取图片，
     * 所以一次开销跟读几行字差不多，远小于截图那 1,098 token。
     * 可点的元素后面带归一化中心坐标，她读完能直接 tap，不用再问「在第几屏」。
     * 输出上限 18 条、总计 900 字，超了就截断——宁可少看几行，不要塞爆上下文。
     */
    fun lookScreen(limit: Int = 18): Pair<Boolean, String> {
        if (BillBridge.sensitive) return false to "当前页面受保护"
        val root = try {
            rootInActiveWindow
        } catch (t: Throwable) {
            Log.w(TAG, "取不到当前界面", t)
            null
        } ?: return false to "读不到当前界面（前台应用可能禁止了无障碍读取）"

        val size = screenSize()
        val lines = ArrayList<String>()
        val seen = HashSet<String>()
        var visited = 0

        // 文字节点往往自己不可点，按钮在外层：往上找最近的可点祖先
        fun clickCenter(node: AccessibilityNodeInfo?): Pair<Float, Float>? {
            var cur = node
            var up = 0
            while (cur != null && up < 4) {
                if (cur.isClickable) {
                    val r = Rect()
                    cur.getBoundsInScreen(r)
                    if (r.width() > 0 && r.height() > 0) {
                        return (r.centerX().toFloat() / size.x).coerceIn(0f, 1f) to
                                (r.centerY().toFloat() / size.y).coerceIn(0f, 1f)
                    }
                }
                cur = try { cur.parent } catch (t: Throwable) { null }
                up++
            }
            return null
        }

        fun walk(node: AccessibilityNodeInfo?, depth: Int) {
            if (node == null || visited > 500 || lines.size >= limit) return
            visited++
            val text = (node.text?.toString() ?: "").trim()
                .ifEmpty { (node.contentDescription?.toString() ?: "").trim() }
            val visible = try { node.isVisibleToUser } catch (t: Throwable) { true }
            if (text.isNotEmpty() && visible) {
                val label = if (text.length > 40) text.take(40) + "…" else text
                if (seen.add(label)) {
                    val c = clickCenter(node)
                    lines.add(
                        if (c == null) label
                        else String.format("%s @%.2f,%.2f", label, c.first, c.second)
                    )
                }
            }
            val n = try { node.childCount } catch (t: Throwable) { 0 }
            for (i in 0 until n) {
                val child = try { node.getChild(i) } catch (t: Throwable) { null }
                walk(child, depth + 1)
            }
        }

        try {
            walk(root, 0)
        } catch (t: Throwable) {
            return false to "读界面的半路出错：" + (t.message ?: t.javaClass.simpleName)
        }
        val pkg = try { root.packageName?.toString().orEmpty() } catch (t: Throwable) { "" }

        if (lines.isEmpty()) {
            return false to "当前界面没有可读文字（多半是纯视频/图片页），要看画面得开「一起看」"
        }
        var body = lines.joinToString("｜")
        if (body.length > 900) body = body.take(900) + "…"
        val head = if (pkg.isEmpty()) "${lines.size} 条界面文字：" else "$pkg：${lines.size} 条界面文字："
        return true to (head + body)
    }

    /** 真实屏幕像素尺寸（含刘海，和截图一致）。 */
    private fun screenSize(): Point {
        val wm = getSystemService(WINDOW_SERVICE) as WindowManager
        val p = Point()
        @Suppress("DEPRECATION")
        wm.defaultDisplay.getRealSize(p)
        return p
    }

    private fun px(norm: Float, total: Int): Float =
        (norm.coerceIn(0f, 1f) * total).coerceIn(0f, (total - 1).toFloat())

    /**
     * 点一下。holdMs > 80 就是长按。
     * 用一段「起终点重合」的直线而不是单点 moveTo：部分 ROM 上单点画不出手势。
     */
    fun tap(nx: Float, ny: Float, holdMs: Int, done: (Boolean, String) -> Unit) {
        val size = screenSize()
        val x = px(nx, size.x)
        val y = px(ny, size.y)
        val path = Path().apply {
            moveTo(x, y)
            lineTo(x, y)
        }
        val dur = holdMs.coerceIn(30, 3000).toLong()
        dispatch(path, dur, done, "点击(${x.toInt()},${y.toInt()}) 持续 ${dur}ms")
    }

    /** 滑动：从 (x1,y1) 到 (x2,y2)，用时 ms 毫秒。 */
    fun swipe(x1: Float, y1: Float, x2: Float, y2: Float, ms: Int,
              done: (Boolean, String) -> Unit) {
        val size = screenSize()
        val path = Path().apply {
            moveTo(px(x1, size.x), px(y1, size.y))
            lineTo(px(x2, size.x), px(y2, size.y))
        }
        dispatch(path, ms.coerceIn(50, 3000).toLong(), done,
            "滑动(${x1},${y1})→(${x2},${y2}) ${ms}ms")
    }

    private fun dispatch(path: Path, durMs: Long,
                         done: (Boolean, String) -> Unit, label: String) {
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0, durMs))
            .build()
        val queued = dispatchGesture(gesture, object : GestureResultCallback() {
            override fun onCompleted(g: GestureDescription?) {
                done(true, "$label 完成")
            }

            override fun onCancelled(g: GestureDescription?) {
                done(false, "$label 被系统取消（可能被别的应用抢了触摸）")
            }
        }, null)
        if (!queued) done(false, "$label 没排上队：无障碍服务可能刚被系统回收了")
    }

    /**
     * 建闹钟。不走「打开时钟→点表盘」那条路：她看不见界面，点不准；
     * 直接让系统闹钟应用按时间建，skipUi=true 时连界面都不闪。
     */
    fun setAlarm(hour: Int, minute: Int, label: String, skipUi: Boolean): Pair<Boolean, String> {
        val h = hour.coerceIn(0, 23)
        val m = minute.coerceIn(0, 59)
        val time = String.format("%02d:%02d", h, m)
        val intent = Intent(AlarmClock.ACTION_SET_ALARM).apply {
            putExtra(AlarmClock.EXTRA_HOUR, h)
            putExtra(AlarmClock.EXTRA_MINUTES, m)
            putExtra(AlarmClock.EXTRA_SKIP_UI, skipUi)
            if (label.isNotEmpty()) putExtra(AlarmClock.EXTRA_MESSAGE, label)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        return try {
            startActivity(intent)
            true to if (skipUi) "闹钟已设 $time" else "已打开闹钟页，$time 等确认"
        } catch (t: Throwable) {
            // 少数 ROM 不认带参数的闹钟 intent，退一步：只把时钟打开，让他自己点
            runCatching {
                startActivity(Intent(AlarmClock.ACTION_SHOW_ALARMS)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            }
            false to "没建成 $time（${t.message ?: t.javaClass.simpleName}），已试着打开闹钟页"
        }
    }

    /**
     * 开 deeplink 或网页。抖音、支付宝这类应用没法靠名字精确进到某个页面，
     * 有 scheme 就能直达。
     */
    fun openUrl(url: String): Pair<Boolean, String> {
        val u = url.trim()
        if (u.isEmpty()) return false to "没给地址"
        return try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(u))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            true to "已打开 ${u.take(60)}"
        } catch (t: Throwable) {
            false to "打不开 ${u.take(60)}：没有能接这个链接的应用"
        }
    }

    /** 全局键：back / home / recents / notifications。 */
    fun global(key: String): Pair<Boolean, String> {
        val action = when (key) {
            "back" -> GLOBAL_ACTION_BACK
            "home" -> GLOBAL_ACTION_HOME
            "recents" -> GLOBAL_ACTION_RECENTS
            "notifications" -> GLOBAL_ACTION_NOTIFICATIONS
            else -> return false to "不认识的操作 $key"
        }
        val ok = performGlobalAction(action)
        return ok to if (ok) "$key 已执行" else "$key 执行失败"
    }

    /**
     * 按应用名或包名打开。名字用「精确 → 包含 → 包名包含」三级兜底，
     * 因为模型嘴里说的往往是「抖音」「微信」这种简称，不是包名。
     */
    fun openApp(query: String): Pair<Boolean, String> {
        val q = query.trim()
        if (q.isEmpty()) return false to "没给应用名或包名"
        val pm = packageManager

        // 1) 当成包名直接开
        runCatching {
            val it = pm.getLaunchIntentForPackage(q) ?: return@runCatching
            it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            startActivity(it)
            return true to "已打开包 $q"
        }

        // 2) 在桌面可见应用里按名字找
        val launch = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val apps = runCatching { pm.queryIntentActivities(launch, 0) }.getOrNull().orEmpty()
        if (apps.isEmpty()) {
            // 一个都查不到 = 被安卓 11+ 的应用可见性挡住了，不是手机真没装
            return false to "查不到应用清单（应用可见性被挡）：装上带 QUERY_ALL_PACKAGES 的版本再试"
        }
        val candidates = apps.mapNotNull { ri ->
            val label = runCatching { ri.loadLabel(pm)?.toString() ?: "" }.getOrDefault("")
            val pkg = ri.activityInfo?.packageName ?: ""
            if (pkg.isEmpty()) null else Triple(label, pkg, ri)
        }
        val hit = candidates.firstOrNull { it.first.equals(q, ignoreCase = true) }
            ?: candidates.firstOrNull { it.first.contains(q, ignoreCase = true) }
            ?: candidates.firstOrNull { it.second.contains(q, ignoreCase = true) }
            ?: return false to "没找到叫「$q」的应用"

        val intent = pm.getLaunchIntentForPackage(hit.second)
            ?: return false to "「${hit.first}」没有可启动的入口"
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        startActivity(intent)
        return true to "已打开 ${hit.first}"
    }
}
