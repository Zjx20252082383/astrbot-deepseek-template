package com.example.shihai_client

import android.content.Context
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.util.Log
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * 小满的手 · 指令通道（手机主动去拉，不让电脑连手机开端口）。
 *
 * 为什么从 FloatingService 搬出来单独一份：
 * 以前只有「悬浮球」在轮询，球一关 / 被系统回收，手就整条断掉——
 * 2026-12-22 之后电脑侧连续 18 小时没收到一次拉取，闹钟自然定不上。
 * 现在无障碍服务（系统自己保活，比前台服务硬得多）连上就开始轮询，
 * 悬浮球那边也调用同一个 poller，两处共用一条线程，不会重复执行
 * （电脑侧队列是 pop 语义，谁先拿到算谁的）。
 */
object PhonePoller {

    private const val TAG = "shihai-hand-poll"
    private const val GAP_MS = 1500L          // 两轮之间歇一下，别空转烧电
    private const val WAIT_SEC = 2             // 电脑那边挂 2 秒等活，相当于长轮询

    private var thread: HandlerThread? = null
    private var handler: Handler? = null
    private var appCtx: Context? = null
    private var failStreak = 0
    private var lastFix = 0L

    @Volatile
    var lastSeenAt: Long = 0L
        private set

    private val loop = object : Runnable {
        override fun run() {
            val ctx = appCtx ?: return
            try {
                pollOnce(ctx)
            } catch (t: Throwable) {
                Log.w(TAG, "轮询出岔", t)
            }
            handler?.postDelayed(this, GAP_MS)
        }
    }

    @Synchronized
    fun start(ctx: Context) {
        if (handler != null) return
        appCtx = ctx.applicationContext
        val t = HandlerThread("shihai-hand-poll").also { it.start() }
        thread = t
        handler = Handler(t.looper)
        handler?.post(loop)
        Log.i(TAG, "指令轮询已启动")
    }

    @Synchronized
    fun stop() {
        handler?.removeCallbacksAndMessages(null)
        thread?.quitSafely()
        handler = null
        thread = null
    }

    fun running(): Boolean = handler != null

    private fun pollOnce(ctx: Context) {
        val base = ServerFinder.cached(ctx)
        if (base.isEmpty()) return
        var conn: HttpURLConnection? = null
        try {
            conn = (URL("$base/api/phone/next?wait=$WAIT_SEC").openConnection()
                as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 2500
                readTimeout = 9000
                setRequestProperty("Accept", "application/json")
            }
            if (conn.responseCode != 200) return
            failStreak = 0
            lastSeenAt = System.currentTimeMillis()
            val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            val obj = JSONObject(text)
            if (obj.optString("status") != "task") return
            val task = obj.optJSONObject("task") ?: return
            val id = task.optString("id")
            if (id.isEmpty()) return
            val action = task.optString("action")
            val args = task.optJSONObject("args") ?: JSONObject()
            val hand = ShihaiAccessibilityService.hand()
            if (hand == null) {
                // 没有手也要回执，否则电脑那边干等到超时，以为网络断了
                postResult(base, id, false,
                    "无障碍服务没开：系统设置 → 无障碍 → 已安装的应用 → 「识海 · 小满的手」打开它")
                return
            }
            Log.i(TAG, "收到指令 $action $id")
            dispatch(hand, action, args) { ok, detail ->
                postResult(base, id, ok, detail)
            }
        } catch (t: Throwable) {
            Log.w(TAG, "拉手机指令失败", t)
            failStreak += 1
            val now = SystemClock.uptimeMillis()
            if (failStreak >= 3 && now - lastFix > 30_000L) {
                lastFix = now
                val found = ServerFinder.resolve(this.appCtx ?: ctx)
                if (found.isNotEmpty()) {
                    Log.i(TAG, "指令轮询地址自愈到 $found")
                    failStreak = 0
                }
            }
        } finally {
            runCatching { conn?.disconnect() }
        }
    }

    private fun dispatch(hand: ShihaiAccessibilityService, action: String,
                         args: JSONObject, done: (Boolean, String) -> Unit) {
        try {
            when (action) {
                "tap" -> hand.tap(
                    args.optDouble("x", 0.5).toFloat(),
                    args.optDouble("y", 0.5).toFloat(), 60, done)
                "long_press" -> hand.tap(
                    args.optDouble("x", 0.5).toFloat(),
                    args.optDouble("y", 0.5).toFloat(),
                    args.optInt("ms", 600), done)
                "swipe" -> hand.swipe(
                    args.optDouble("x1", 0.5).toFloat(),
                    args.optDouble("y1", 0.5).toFloat(),
                    args.optDouble("x2", 0.5).toFloat(),
                    args.optDouble("y2", 0.5).toFloat(),
                    args.optInt("ms", 320), done)
                "back", "home" -> {
                    val r = hand.global(action)
                    done(r.first, r.second)
                }
                "key" -> {
                    val r = hand.global(args.optString("key", "back"))
                    done(r.first, r.second)
                }
                "open" -> {
                    val r = hand.openApp(args.optString("app", ""))
                    done(r.first, r.second)
                }
                "set_alarm" -> {
                    val r = hand.setAlarm(
                        args.optInt("hour", 7), args.optInt("minute", 0),
                        args.optString("label", ""), args.optBoolean("skip_ui", true))
                    done(r.first, r.second)
                }
                "open_url" -> {
                    val r = hand.openUrl(args.optString("url", ""))
                    done(r.first, r.second)
                }
                "look", "peek" -> {
                    val r = hand.lookScreen(args.optInt("n", 18))
                    done(r.first, r.second)
                }
                else -> done(false, "不认识的动作 $action")
            }
        } catch (t: Throwable) {
            done(false, "执行出错：" + (t.message ?: t.javaClass.simpleName))
        }
    }

    private fun postResult(base: String, id: String, ok: Boolean, detail: String) {
        var conn: HttpURLConnection? = null
        try {
            conn = (URL("$base/api/phone/result").openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                doOutput = true
                connectTimeout = 3000
                readTimeout = 5000
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
            }
            val body = JSONObject().apply {
                put("id", id)
                put("ok", ok)
                put("detail", if (detail.length > 1000) detail.substring(0, 1000) else detail)
            }.toString()
            conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            conn.responseCode
        } catch (t: Throwable) {
            Log.w(TAG, "回传执行结果失败", t)
        } finally {
            runCatching { conn?.disconnect() }
        }
    }
}
