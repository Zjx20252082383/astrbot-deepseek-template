package com.example.shihai_client

import android.animation.ObjectAnimator
import android.animation.PropertyValuesHolder
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.ImageDecoder
import android.graphics.PixelFormat
import android.graphics.Point
import android.graphics.Typeface
import android.graphics.drawable.AnimatedImageDrawable
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.Image
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import android.text.InputType
import android.text.TextUtils
import android.util.Base64
import android.util.Log
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.view.animation.DecelerateInterpolator
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.NetworkInterface
import java.net.SocketTimeoutException
import java.net.URL
import java.util.Collections
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/** 截屏授权中转页把结果交回常驻服务用的同进程桥。 */
object ProjectionBridge {
    @Volatile
    var onResult: ((Int, Intent?) -> Unit)? = null
}

/**
 * 手机悬浮球（识海 / 小满）——重构版。
 *
 * 一只球、一张卡、一条截屏会话，别的东西都围着这三样转：
 *
 *   IDLE ──点一下──▶ CAPTURING ──截到帧──▶ THINKING ──回包──▶ IDLE（结果卡）
 *     ▲                   │                   │
 *     └── 出错 / 取消 ─────┴───────────────────┘
 *
 * 交互只保留三件，且互不重叠：
 *   - 单击：弹出球旁聊天小窗（自带输入框，点完就能直接打字）；连点两下截屏问一句
 *   - 拖动：挪位置，松手贴边、记住坐标
 *   - 长按：打开「识海」App 本体
 *
 * 为什么这么设计：
 *   1. **地址要能自己找回来**。电脑的局域网 IP 会变，写死在手机里迟早连不上。
 *      所以每次真正发请求前先走 [ServerFinder]：试保存的 → 试上次成功的 →
 *      扫同网段带 /api/ping 的主机。找到就顺手把地址更新掉，下次直接命中。
 *   2. **失败必须说人话**。旧版只说"连不上后端"，用户不知道是地址错、电脑没开，
 *      还是手机根本不在同一个 Wi-Fi。新卡片会带上目标 host:port、异常类型，
 *      以及"手机现在走的是移动数据 / 本机 IP 段"这类能直接指导动作的诊断。
 *   3. **表情只有一个来源**。后端回包里的 expr（等于她自己挑的 mood）统一喂给
 *      球和卡片头像，和电脑桌宠是同一张脸；另开 setExpression 通道给聊天页推。
 *   4. 投影会话复用、空闲 90 秒自动关（否则状态栏一直挂着"正在截屏"）。
 *      授权被系统收回就清空会话，下次重新申请，不会拿着过期 token 死循环。
 *   5. 帧的 RGBA→Bitmap→JPEG 全在截图线程做完，主线程只贴 UI。
 *
 * 模型 key 只在电脑后端，APK 里不落任何密钥。
 */
class FloatingService : Service() {

    companion object {
        const val ACTION_START = "com.example.shihai_client.floating.START"
        const val ACTION_STOP = "com.example.shihai_client.floating.STOP"
        const val EXTRA_ADDRESS = "address"

        const val PREFS = "shihai_floating"
        const val KEY_ADDRESS = "server_address"
        const val KEY_LAST_GOOD = "server_last_good"

        private const val KEY_X = "bubble_x"
        private const val KEY_Y = "bubble_y"
        private const val KEY_EXPR = "bubble_expr"
        private const val KEY_NOTICE_TS = "notice_ts"
        private const val CHANNEL_ID = "shihai_floating"
        private const val NOTICE_CHANNEL_ID = "shihai_notice"
        private const val NOTIF_ID = 4301
        private const val TAG = "shihai-float"

        /** 截图长边上限：够看清界面文字，又不至于把 base64 撑到十几兆。 */
        private const val MAX_SIDE = 1600
        /** 投影会话空闲多久后自动关闭（关掉状态栏的"正在截屏"）。 */
        private const val SESSION_IDLE_MS = 90_000L
        /** 结果卡片放着不动多久后自动收起。 */
        private const val CARD_IDLE_MS = 8_000L
        /** 从 createVirtualDisplay 到应该出帧的时间上限。 */
        private const val FRAME_TIMEOUT_MS = 8_000L
        private const val LONG_PRESS_MS = 600L
        private const val TAP_SLOP_DP = 6
        /** 两下之间的间隔上限：超过就算单击，开聊天小窗不截图。 */
        private const val DOUBLE_TAP_MS = 300L
        /** 她换表情可能是 QQ / 桌宠那边聊出来的，球这边只能隔一会儿去对一次。 */
        private const val EXPR_POLL_MS = 1_500L
        /** 小窗里「一起看」的采样间隔：7 秒一帧，刷抖音/打游戏够用又不至于压垮电脑。 */
        private const val LIVE_INTERVAL_MS = 7_000L
        /** 流式回包轮询：1.2 秒一次，跟 App 聊天页同一个节奏。 */
        private const val CHAT_POLL_MS = 1_200L
        /** 首条气泡之后多久没新内容就收手（她被打断、只回一半的情况）。 */
        private const val CHAT_POLL_IDLE_MS = 12_000L
        /** 一直等不到回话的上限，别让轮询空转一晚上。 */
        private const val CHAT_POLL_MAX_MS = 100_000L
        /** 小满下发的指令：服务端那头会挂 2 秒等活，所以本机只需在两轮之间喘一下。 */
        private const val PHONE_POLL_GAP = 400L
        private const val PHONE_POLL_WAIT = 2

        @Volatile
        var isRunning = false
            private set

        private var instance: FloatingService? = null

        /** 同进程给悬浮球推表情（聊天页回包里的 expr 直接喂进来）。
         *  2026-11-24 鑫鑫说「老是无缘无故变生气」：聊天里的情绪只做几秒的临时脸，
         *  不能把球的常驻表情永久改成 sulk —— 她一句「才不呢」就让他一直看着生气脸。 */
        fun pushExpression(expr: String?) {
            val id = (expr ?: "").trim().lowercase()
            if (id.isEmpty()) return
            val svc = instance ?: return
            svc.mainHandler.post { svc.flashExpr(id, 6000L) }
        }

        /** 球没开着也记住这张脸，下次启动直接是上次那个表情。 */
        fun saveExpression(ctx: Context, expr: String?) {
            val id = (expr ?: "").trim().lowercase()
            if (id.isEmpty()) return
            ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().putString(KEY_EXPR, id).apply()
        }

        fun savedAddress(ctx: Context): String =
            ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString(KEY_ADDRESS, "") ?: ""

        fun saveAddress(ctx: Context, address: String) {
            ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().putString(KEY_ADDRESS, address).apply()
        }

        /** 兼容旧调用点：把任意用户输入收敛成 http://host:port。 */
        fun normalizeBase(raw: String): String = ServerFinder.normalize(raw)
    }

    private enum class Phase { IDLE, CAPTURING, THINKING }

    private lateinit var wm: WindowManager
    private val mainHandler = Handler(Looper.getMainLooper())
    private val netExecutor = Executors.newSingleThreadExecutor()
    private val exprExecutor = Executors.newSingleThreadExecutor()
    private var exprPoll: Runnable? = null
    /** 小满下达的手机操作：单独一条线程，别跟表情轮询/截图抢。 */
    private val phoneExecutor = Executors.newSingleThreadExecutor()
    private var phonePoll: Runnable? = null
    /** 轮询连不上时多久才重扫一次地址（手机换网/换 Tailscale 地址的自愈）。 */
    private var phoneLastFix = 0L
    private var phoneFailStreak = 0
    /** 上一次从历史里读到的表情：只有它变了才动球，免得把看图换的脸又刷回去。 */
    private var lastHistExpr = ""
    /** 已经收到了哪个时间点之前的提醒，防止重启后把旧早报又弹一遍。 */
    private var lastNoticeTs = 0L

    // ---- 球 ----
    private var bubble: ImageView? = null
    private var bubbleParams: WindowManager.LayoutParams? = null
    private var collapsed = false

    // ---- 卡 ----
    private var card: View? = null
    private var cardParams: WindowManager.LayoutParams? = null
    private var cardBody: TextView? = null
    private var cardFace: ImageView? = null
    private var cardTitle: TextView? = null
    private var cardPills: LinearLayout? = null
    private var tickStart = 0L
    private var tickRunnable: Runnable? = null

    @Volatile
    private var phase = Phase.IDLE

    // ---- 手势 ----
    private var downRawX = 0f
    private var downRawY = 0f
    private var startX = 0
    private var startY = 0
    private var longPressFired = false
    /** 2026-11-23 鑫鑫定的新手势：球要先长按「提起来」才能拖，随手一划不动它。 */
    private var dragging = false
    /** 按下到抬起之间手指动过——动过就不算单击，别开窗。 */
    private var downMoved = false
    /** 单击后挂着的延时任务：300ms 内又点了一下就取消它、改走「识图 / 一起看」列表。 */
    private var pendingTap: Runnable? = null
    /** 上一次点掉小窗的时间：紧接着再点一下也算连点两下。 */
    private var lastPanelCloseAt = 0L

    @Volatile
    private var currentExpr = "calm"

    // ---- 截屏 ----
    private var capThread: HandlerThread? = null
    private var capHandler: Handler? = null
    private var projection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var frameTimeout: Runnable? = null
    private var sessionIdle: Runnable? = null

    // ---- 网络 ----
    @Volatile
    private var callSeq = 0
    @Volatile
    private var activeConn: HttpURLConnection? = null
    /** 本轮请求最终用的地址，卡片里要原样显示，方便对照。 */
    @Volatile
    private var activeTarget = ""

    private var idleRunnable: Runnable? = null

    // ---- 悬浮聊天小窗（不用跳 App，直接在球旁边聊） ----
    private var chatPanel: View? = null
    private var chatHead: View? = null
    private var chatBar: View? = null
    /** 小窗现在是「迷你态」（只有一行输入 + 识图 + 发送）还是展开了历史。 */
    private var panelExpanded = false
    // 截屏前小窗是不是展开着的：决定回包走聊天窗还是球角气泡
    private var chatWasExpanded = false
    private var chatParams: WindowManager.LayoutParams? = null
    private var chatList: LinearLayout? = null
    private var chatScroll: ScrollView? = null
    private var chatInput: EditText? = null
    private var chatSend: TextView? = null
    private var chatFace: ImageView? = null
    private val chatExecutor = Executors.newSingleThreadExecutor()
    private var chatBusy = false

    // ---- 流式回包轮询（小窗也要一条条出，不要挤成一大段） ----
    private var chatPollRun: Runnable? = null
    private var chatPollSince = 0.0
    private var chatPollStart = 0L
    private var chatPollLastItem = 0L
    private var chatPollGot = 0
    private var chatPollBusy = false

    // ---- 「一起看」：每隔几秒看一眼屏幕，只描述、不回复 ----
    private var liveWatch = false
    private var liveBusy = false
    private var liveAskedPermission = false
    private var projectionForLive = false
    /** 「一起看」的按钮可能有不止一个（头像行头上、输入框右边、双击弹出的列表），
     *  开/停状态要一起刷。 */
    private val liveToggles = mutableListOf<TextView>()
    private var liveStartAt = 0L
    private var liveReader: android.media.ImageReader? = null
    private val liveTickRun = object : Runnable {
        override fun run() {
            if (!liveWatch) return
            liveTick()
            mainHandler.postDelayed(this, LIVE_INTERVAL_MS)
        }
    }

    // 小窗拖拽 / 缩放用的临时量：按下时的指针位置、窗口起点、窗口尺寸
    private var chatDownRawX = 0f
    private var chatDownRawY = 0f
    private var chatDragStartX = 0
    private var chatDragStartY = 0
    private var chatResizeW = 0
    private var chatResizeH = 0

    /**
     * 长按 = 把球「提起来」，接着就能拖；松手没动过才当成旧的长按（开识海 App）。
     * 2026-11-23 鑫鑫要的：随手拖球太容易误触，改成先按 600ms 再拖。
     */
    private val longPressRunnable = Runnable {
        longPressFired = true
        bubble?.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
        // 提起来的样子：放大一点点，跟呼吸的 translationY 不抢属性
        bubble?.animate()?.scaleX(1.08f)?.scaleY(1.08f)?.setDuration(120)?.start()
        nodBall()
    }

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            // 系统把会话撤了（切到别的截屏 App / 用户点了状态栏停止）。
            mainHandler.post {
                val wasCapturing = phase == Phase.CAPTURING
                projection = null
                releaseCapture()
                if (wasCapturing) {
                    phase = Phase.IDLE
                    restoreBubble()
                    showError("截屏授权被系统收回了", "再点一下小满重新来。")
                }
            }
        }
    }

    // ==================== 生命周期 ====================

    override fun onCreate() {
        super.onCreate()
        isRunning = true
        instance = this
        wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        // 2026-11-24 鑫鑫：别再跨进程把「生气」那张脸恢复回来了 —— 上次关球前她正好在闹，
        // 一开机就顶着生气脸，看着就像无缘无故发火。启动一律平静；
        // 真要有心情，等 /api/expr 广播（3 分钟内有效）或她回话时再临时换。
        currentExpr = "calm"
        getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(KEY_EXPR, "calm").apply()
        createChannel()
        lastNoticeTs = getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getLong(KEY_NOTICE_TS, 0L)
        applyForeground(baseForegroundType())
        if (!Settings.canDrawOverlays(this)) {
            // 没权限就别装前台通知了，让 App 页去引导授权
            stopSelf()
            return
        }
        ensureBubble()
        startBlink()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        val address = intent?.getStringExtra(EXTRA_ADDRESS)
        if (!address.isNullOrBlank()) saveAddress(this, ServerFinder.normalize(address))
        if (!Settings.canDrawOverlays(this)) {
            stopSelf()
            return START_NOT_STICKY
        }
        ensureBubble()
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        // 转屏后坐标可能跑到屏幕外：先收回可见范围，再按新宽度贴边
        bubble?.post {
            clampBubble()
            positionCard()
        }
    }

    override fun onDestroy() {
        isRunning = false
        stopBlink()
        if (instance === this) instance = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        cancelIdle()
        stopTicker()
        runCatching { ProjectionBridge.onResult = null }
        stopProjectionSession()
        mainHandler.removeCallbacksAndMessages(null)
        bubble?.let { runCatching { wm.removeView(it) } }
        bubble = null
        bubbleParams = null
        removeCardInternal(cancelPending = false)
        if (chatPanel != null) closeChatPanel()
        chatExecutor.shutdownNow()
        capThread?.quitSafely()
        capThread = null
        capHandler = null
        netExecutor.shutdownNow()
        stopExprSync()
        stopPhonePoll()
        phoneExecutor.shutdownNow()
        exprExecutor.shutdownNow()
        super.onDestroy()
    }

    // ==================== 前台通知 ====================

    private fun baseForegroundType(): Int =
        if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0

    private fun createChannel() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val channel = NotificationChannel(
            CHANNEL_ID, "识海悬浮球", NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = "常驻悬浮球与截屏问一句"
            setShowBadge(false)
            setSound(null, null)
        }
        nm.createNotificationChannel(channel)
        // 主动提醒走单独一条通道：能出声、能亮横幅，跟常驻通知分开
        val notice = NotificationChannel(
            NOTICE_CHANNEL_ID, "识海提醒", NotificationManager.IMPORTANCE_HIGH
        ).apply {
            description = "早报、课表、快递这类主动提醒"
            setShowBadge(true)
        }
        nm.createNotificationChannel(notice)
    }

    /** 改前台服务类型时不要因为某个 ROM 不认就崩，崩了球就没了。 */
    private fun applyForeground(type: Int) {
        try {
            if (Build.VERSION.SDK_INT >= 29 && type != 0) {
                startForeground(NOTIF_ID, buildNotification(), type)
            } else {
                startForeground(NOTIF_ID, buildNotification())
            }
        } catch (t: Throwable) {
            Log.w(TAG, "startForeground(type=$type) 失败，退回普通通知", t)
            runCatching { startForeground(NOTIF_ID, buildNotification()) }
        }
    }

    private fun buildNotification(): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            putExtra(MainActivity.EXTRA_OPEN_CHAT, true)
        }
        val openPi = PendingIntent.getActivity(
            this, 1, openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val stopPi = PendingIntent.getService(
            this, 2,
            Intent(this, FloatingService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        @Suppress("DEPRECATION")
        val closeAction = Notification.Action.Builder(
            R.drawable.ic_stat_shihai, "关掉悬浮球", stopPi
        ).build()
        return Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("识海 · 小满在旁边")
            .setContentText("点一下开聊天窗 · 连点两下识图/一起看 · 长按拖动")
            .setSmallIcon(R.drawable.ic_stat_shihai)
            .setOngoing(true)
            .setContentIntent(openPi)
            .addAction(closeAction)
            .build()
    }

    // ==================== 球 ====================

    private fun ensureBubble() {
        if (bubble != null) return
        val size = dp(60)
        val view = ImageView(this).apply {
            setImageResource(exprDrawable(currentExpr))
            applyExprImage(this, currentExpr)   // 有帧动画就换成 anim_<expr>.webp
            scaleType = ImageView.ScaleType.CENTER_CROP
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.WHITE)
                setStroke(dp(2), Color.parseColor("#D7E3FB"))
            }
            clipToOutline = true
            setPadding(dp(3), dp(3), dp(3), dp(3))
            elevation = dp(6).toFloat()
            contentDescription = "小满悬浮球：点一下开聊天窗，连点两下弹出识图和一起看，长按后可以拖动"
        }
        val prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val screen = realScreenSize()
        val params = WindowManager.LayoutParams(
            size, size,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = prefs.getInt(KEY_X, max(0, screen.x - size - dp(6)))
            y = prefs.getInt(KEY_Y, (screen.y * 0.38f).toInt())
        }
        view.setOnTouchListener { _, event -> handleTouch(event) }
        try {
            wm.addView(view, params)
        } catch (t: Throwable) {
            Log.w(TAG, "悬浮球加不上，服务退出", t)
            stopSelf()
            return
        }
        bubble = view
        bubbleParams = params
        view.post {
            clampBubble()
            saveBubblePosition()
            scheduleIdleCollapse()
            startBreathing()
        }
        startExprSync()
        startPhonePoll()
    }

    /**
     * 呼吸感：球上下轻轻浮 2–3dp，1.6 秒一个来回。
     * 只动 translationY，不动 scale —— 缩放要留给「眨眼 / 抬头」那一下，
     * 两个动画抢同一属性会互相打断。
     */
    private fun startBreathing() {
        val v = bubble ?: return
        if (phase != Phase.IDLE) return
        val up = -dp(3).toFloat()
        v.animate()
            .translationY(up)
            .setDuration(1600)
            .setInterpolator(android.view.animation.AccelerateDecelerateInterpolator())
            .withEndAction {
                if (bubble !== v || phase != Phase.IDLE) return@withEndAction
                v.animate()
                    .translationY(0f)
                    .setDuration(1600)
                    .setInterpolator(android.view.animation.AccelerateDecelerateInterpolator())
                    .withEndAction { startBreathing() }
                    .start()
            }
            .start()
    }

    /** 看到你了：先眯一下（纵向压扁），再抬一下头，全程 380ms 左右。 */
    private fun blinkPeek() {
        val v = bubble ?: return
        v.animate().cancel()
        v.scaleX = 1f
        v.scaleY = 1f
        v.animate()
            .scaleY(0.84f)
            .scaleX(1.06f)
            .setDuration(110)
            .withEndAction {
                v.animate()
                    .scaleY(1f)
                    .scaleX(1f)
                    .translationY(-dp(5).toFloat())
                    .setDuration(150)
                    .withEndAction {
                        v.animate()
                            .translationY(0f)
                            .setDuration(240)
                            .withEndAction { startBreathing() }
                            .start()
                    }
                    .start()
            }
            .start()
    }

    private fun handleTouch(event: MotionEvent): Boolean {
        val params = bubbleParams ?: return false
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                cancelIdle()
                downRawX = event.rawX
                downRawY = event.rawY
                startX = params.x
                startY = params.y
                longPressFired = false
                dragging = false
                downMoved = false
                if (collapsed) expandBubble()   // 收起时第一下只负责把球拉出来
                mainHandler.postDelayed(longPressRunnable, LONG_PRESS_MS)
                return true
            }

            MotionEvent.ACTION_MOVE -> {
                val dx = event.rawX - downRawX
                val dy = event.rawY - downRawY
                if (abs(dx) > dp(TAP_SLOP_DP) || abs(dy) > dp(TAP_SLOP_DP)) {
                    downMoved = true
                }
                if (longPressFired) {
                    // 长按「提起来」之后这一下才拖球：随手一划不动它（2026-11-23）
                    dragging = true
                    cancelPendingTap()
                    params.x = (startX + dx).toInt()
                    params.y = (startY + dy).toInt()
                    clampBubble()
                    if (speech != null) positionSpeech()
                }
                return true
            }

            MotionEvent.ACTION_UP -> {
                mainHandler.removeCallbacks(longPressRunnable)
                when {
                    dragging -> {                    // 拖完落位
                        settleBall()
                        saveBubblePosition()
                    }
                    longPressFired -> {              // 按住没挪：旧的长按，开「识海」
                        settleBall()
                        openChat()
                    }
                    downMoved -> {
                        // 随手划拉：球没动，也不算点，别开窗
                        clampBubble()
                        saveBubblePosition()
                    }
                    else -> handleTap()
                }
                dragging = false
                scheduleIdleCollapse()
                return true
            }

            MotionEvent.ACTION_CANCEL -> {
                mainHandler.removeCallbacks(longPressRunnable)
                cancelPendingTap()
                if (dragging) saveBubblePosition()
                dragging = false
                settleBall()
                clampBubble()
                scheduleIdleCollapse()
                return true
            }
        }
        return false
    }

    /** 松手：把「提起来」的放大还回去。 */
    private fun settleBall() {
        bubble?.animate()?.scaleX(1f)?.scaleY(1f)?.setDuration(140)?.start()
    }

    /**
     * 点球的反馈：轻轻跳一下，不换脸。
     * 2026-11-23 鑫鑫说「按一下变开心、再按一下生气，变脸太快」—— 单击一次是开窗，
     * 再点一次是收窗，都是操作不是心情，不该让她一会儿笑一会儿闷。手势反馈只做这个小弹跳，
     * 表情只跟着真正的心情走（后端推过来的 mood 和聊天里的情绪）。
     */
    private fun ballBounce() {
        val v = bubble ?: return
        v.animate().cancel()
        v.animate()
            .scaleX(1.1f).scaleY(1.1f).translationY(-dp(5).toFloat())
            .setDuration(110)
            .withEndAction {
                v.animate()
                    .scaleX(1f).scaleY(1f).translationY(0f)
                    .setDuration(160)
                    .start()
            }
            .start()
    }

    /** 单击开聊天小窗（输入框里能直接打字）；连点两下弹出「识图 / 一起看」两个按钮，
     *  不用先把小窗拉开。点球收起小窗时给个闷闷的小情绪。（2026-11-23 鑫鑫定的） */
    private fun handleTap() {
        if (chatPanel != null) {
            bubble?.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
            ballBounce()
            lastPanelCloseAt = SystemClock.uptimeMillis()
            closeChatPanel()
            return
        }
        // 刚点掉小窗又立刻补一下：当成连点两下，直接给功能列表
        if (SystemClock.uptimeMillis() - lastPanelCloseAt < DOUBLE_TAP_MS) {
            lastPanelCloseAt = 0L
            bubble?.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
            ballBounce()
            showQuickActions()
            return
        }
        val pending = pendingTap
        if (pending != null) {                 // 第二下：取消单击，直接给功能列表
            mainHandler.removeCallbacks(pending)
            pendingTap = null
            bubble?.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
            ballBounce()
            showQuickActions()
            return
        }
        val wait = Runnable {
            pendingTap = null
            // 第一下就落到带输入框的小窗，点完能直接打字。
            openChatPanel()
        }
        pendingTap = wait
        bubble?.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
        ballBounce()
        mainHandler.postDelayed(wait, DOUBLE_TAP_MS)
    }

    private fun cancelPendingTap() {
        pendingTap?.let { mainHandler.removeCallbacks(it) }
        pendingTap = null
    }

    private fun clampBubble() {
        val params = bubbleParams ?: return
        val view = bubble ?: return
        val screen = realScreenSize()
        val w = view.width.takeIf { it > 0 } ?: dp(60)
        val h = view.height.takeIf { it > 0 } ?: dp(60)
        // 球不要求贴边：放哪儿都行，只保证不被屏幕外吃掉、不压到导航条
        params.x = params.x.coerceIn(0, max(0, screen.x - w))
        params.y = params.y.coerceIn(dp(24), max(dp(24), screen.y - h - dp(72)))
        runCatching { wm.updateViewLayout(view, params) }
        positionCard()
    }

    private fun saveBubblePosition() {
        val params = bubbleParams ?: return
        getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putInt(KEY_X, params.x).putInt(KEY_Y, params.y).apply()
        if (speech != null) positionSpeech()   // 球挪了，气泡跟着挪
    }

    private fun scheduleIdleCollapse() {
        cancelIdle()
        idleRunnable = Runnable {
            if (!collapsed && card == null && phase == Phase.IDLE) collapseBubble()
        }
        mainHandler.postDelayed(idleRunnable!!, CARD_IDLE_MS)
    }

    private fun cancelIdle() {
        idleRunnable?.let { mainHandler.removeCallbacks(it) }
        idleRunnable = null
    }

    /** 空闲时不再滑出屏幕，只在原地淡下去：留在你放的位置，点一下回到原样。 */
    private fun collapseBubble() {
        val view = bubble ?: return
        collapsed = true
        view.alpha = 0.4f
    }

    private fun expandBubble() {
        val view = bubble ?: return
        if (!collapsed) return
        collapsed = false
        view.alpha = 1f
        clampBubble()
    }

    private fun restoreBubble() {
        bubble?.visibility = View.VISIBLE
        if (!collapsed) bubble?.alpha = 1f
        bubble?.scaleX = 1f
        bubble?.scaleY = 1f
        bubble?.translationY = 0f
        startBreathing()          // 截完回来接着呼吸，别停在半空
    }

    // ==================== 截屏 ====================

    private fun startCapture() {
        if (BillBridge.sensitive) return
        removeQuickActions()
        // 正在截图/等回包时连点不叠加：等这轮结束再说，避免两个请求互相顶掉
        if (phase != Phase.IDLE) {
            bubble?.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
            return
        }
        removeCardInternal(cancelPending = true)
        projectionForLive = false
        chatWasExpanded = panelExpanded
        if (chatPanel != null) closeChatPanel()   // 小窗会挡住结果卡，截屏前先收起
        blinkPeek()                               // 先眨一下：这一下就是「我看到了」
        phase = Phase.CAPTURING
        cancelIdle()
        if (collapsed) expandBubble()
        // 眨完再让开：140ms 足够她动完那一下，又不至于把自己拍进截图
        mainHandler.postDelayed({ bubble?.visibility = View.GONE }, 140)
        mainHandler.postDelayed({
            if (phase == Phase.CAPTURING) {
                val p = projection
                if (p == null) requestProjection() else doCapture(p)
            }
        }, 330)
    }

    private fun requestProjection() {
        ProjectionBridge.onResult = { code, data ->
            mainHandler.post {
                if (code != Activity.RESULT_OK || data == null) {
                    phase = Phase.IDLE
                    restoreBubble()
                    showError("这次没拿到截屏授权", "系统每次会话都要你点一下确认，再点一次小满。")
                    return@post
                }
                // Android 14 起：必须先是 mediaProjection 类型的前台服务，
                // 再拿 token，否则 getMediaProjection 直接抛 SecurityException。
                applyForeground(ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
                val created = try {
                    (getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager)
                        .getMediaProjection(code, data)
                } catch (t: Throwable) {
                    Log.w(TAG, "getMediaProjection 失败", t)
                    null
                }
                if (created == null) {
                    phase = Phase.IDLE
                    restoreBubble()
                    showError("截屏会话没建起来", "再点一下小满重试。")
                    return@post
                }
                created.registerCallback(projectionCallback, mainHandler)
                projection = created
                touchSessionIdle()
                // 等系统授权框淡出，避免把它拍进第一帧
                mainHandler.postDelayed({
                    if (!isRunning) return@postDelayed
                    if (projectionForLive && liveWatch) {
                        projectionForLive = false
                        mainHandler.removeCallbacks(liveTickRun)
                        mainHandler.postDelayed(liveTickRun, 300L)
                    } else if (phase == Phase.CAPTURING) {
                        doCapture(created)
                    }
                }, 500)
            }
        }
        try {
            startActivity(
                Intent(this, ScreenCaptureActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            )
        } catch (t: Throwable) {
            phase = Phase.IDLE
            restoreBubble()
            showError("打不开截屏授权页", t.message ?: t.javaClass.simpleName)
        }
    }

    private fun doCapture(active: MediaProjection) {
        if (BillBridge.sensitive) {
            phase = Phase.IDLE
            restoreBubble()
            return
        }
        val screen = realScreenSize()
        val longest = max(screen.x, screen.y)
        val ratio = if (longest > MAX_SIDE) MAX_SIDE.toFloat() / longest else 1f
        // 虚拟显示直接按目标尺寸建，后面就不再二次缩放
        val width = (screen.x * ratio).toInt().coerceAtLeast(1)
        val height = (screen.y * ratio).toInt().coerceAtLeast(1)
        val dpi = (resources.displayMetrics.densityDpi * ratio).toInt().coerceAtLeast(1)
        try {
            val reader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2)
            imageReader = reader
            val thread = capThread ?: HandlerThread("shihai-capture").also {
                it.start()
                capThread = it
                capHandler = Handler(it.looper)
            }
            val handler = capHandler ?: Handler(thread.looper)
            reader.setOnImageAvailableListener({ r ->
                val image: Image? = try {
                    r.acquireLatestImage()
                } catch (_: Throwable) {
                    null
                }
                if (image == null) return@setOnImageAvailableListener
                // 转码留在这条线程上：主线程只收结果
                val jpeg = try {
                    imageToBitmap(image).let { bmp ->
                        val bytes = ByteArrayOutputStream().use { out ->
                            bmp.compress(Bitmap.CompressFormat.JPEG, 88, out)
                            out.toByteArray()
                        }
                        bmp.recycle()
                        bytes
                    }
                } catch (t: Throwable) {
                    Log.w(TAG, "帧转码失败", t)
                    null
                } finally {
                    runCatching { image.close() }
                }
                runCatching { r.close() }
                mainHandler.post { onFrame(jpeg) }
            }, handler)
            virtualDisplay = active.createVirtualDisplay(
                "shihai-screen",
                width, height, dpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                reader.surface, null, handler
            )
            frameTimeout = Runnable {
                if (phase == Phase.CAPTURING && imageReader != null) {
                    releaseCapture()
                    phase = Phase.IDLE
                    restoreBubble()
                    showError("这一帧没等到", "可能刚锁屏，点一下再试。")
                }
            }
            mainHandler.postDelayed(frameTimeout!!, FRAME_TIMEOUT_MS)
        } catch (t: Throwable) {
            releaseCapture()
            phase = Phase.IDLE
            restoreBubble()
            showError("截屏失败", t.message ?: t.javaClass.simpleName)
        }
    }

    private fun onFrame(jpeg: ByteArray?) {
        releaseCapture()
        // 卡片被用户关掉时会话已回到 IDLE，这一帧就作废，别再发起请求
        if (phase != Phase.CAPTURING) return
        if (jpeg == null || jpeg.isEmpty()) {
            phase = Phase.IDLE
            restoreBubble()
            showError("截出来是空图", "可能刚锁屏了，再试一次。")
            return
        }
        phase = Phase.THINKING
        restoreBubble()
        touchSessionIdle()
        askVision(jpeg)
    }

    private fun releaseCapture() {
        frameTimeout?.let { mainHandler.removeCallbacks(it) }
        frameTimeout = null
        runCatching { virtualDisplay?.release() }
        virtualDisplay = null
        runCatching { imageReader?.close() }
        imageReader = null
    }

    /** 会话空转太久就关掉，状态栏的"正在截屏"提示才不会一直挂着。 */
    private fun touchSessionIdle() {
        sessionIdle?.let { mainHandler.removeCallbacks(it) }
        sessionIdle = Runnable { stopProjectionSession() }
        mainHandler.postDelayed(sessionIdle!!, SESSION_IDLE_MS)
    }

    private fun stopProjectionSession() {
        sessionIdle?.let { mainHandler.removeCallbacks(it) }
        sessionIdle = null
        releaseCapture()
        val p = projection
        projection = null
        if (p != null) {
            runCatching { p.unregisterCallback(projectionCallback) }
            runCatching { p.stop() }
        }
        if (isRunning) applyForeground(baseForegroundType())
    }

    private fun imageToBitmap(image: Image): Bitmap {
        val plane = image.planes[0]
        val buffer = plane.buffer
        val pixelStride = plane.pixelStride
        val rowStride = plane.rowStride
        val rowPadding = rowStride - pixelStride * image.width
        val raw = Bitmap.createBitmap(
            image.width + rowPadding / pixelStride,
            image.height, Bitmap.Config.ARGB_8888
        )
        raw.copyPixelsFromBuffer(buffer)
        if (rowPadding == 0) return raw
        val cropped = Bitmap.createBitmap(raw, 0, 0, image.width, image.height)
        raw.recycle()
        return cropped
    }

    // ==================== 问后端 ====================

    private fun askVision(jpeg: ByteArray) {
        if (BillBridge.sensitive) {
            phase = Phase.IDLE
            restoreBubble()
            return
        }
        val seq = ++callSeq
        showLoading("先连一下电脑…")
        netExecutor.execute {
            // 1) 找一台能通的电脑（保存的 → 上次成功的 → 扫同网段）
            var base = ""
            try {
                base = ServerFinder.resolve(this) { step ->
                    mainHandler.post {
                        if (seq == callSeq) updateLoading("找电脑：$step")
                    }
                }
            } catch (t: Throwable) {
                Log.w(TAG, "地址探测异常", t)
            }
            if (base.isEmpty()) {
                mainHandler.post {
                    if (seq != callSeq) return@post
                    phase = Phase.IDLE
                    val saved = getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                        .getString(KEY_ADDRESS, "") ?: ""
                    val tried = saved.ifBlank { "（还没填地址）" }
                    val net = NetInfo.describe(this, ServerFinder.hostOf(tried))
                    showError(
                        "找不到电脑后端",
                        "试过：$tried\n$net\n电脑上 serve.py 要开着；换了 Wi-Fi 就回控制台改地址。"
                    )
                }
                return@execute
            }
            activeTarget = base
            mainHandler.post {
                if (seq == callSeq) updateLoading("正在看屏幕…（${ServerFinder.hostOf(base)}）")
            }

            // 2) 把截图发过去
            var conn: HttpURLConnection? = null
            try {
                conn = (URL("$base/api/vision").openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 8000
                    // 走桥问她时，她要先看图再回话，慢的时候一两分钟；
                    // 客户端先掐掉只会看到「超时」，图白截。
                    readTimeout = 240_000
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json; charset=utf-8")
                }
                activeConn = conn
                val body = JSONObject()
                    .put("image", Base64.encodeToString(jpeg, Base64.NO_WRAP))
                    .put("prompt", "")
                conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
                val code = conn.responseCode
                val stream = if (code in 200..299) conn.inputStream else conn.errorStream
                val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
                when {
                    code == 404 -> finish(
                        seq,
                        "后端还没有看图接口",
                        "电脑上的 serve.py 是旧版，关掉重开一次。"
                    )
                    code == 401 -> finish(
                        seq,
                        "后端拒绝了这次请求（401）",
                        "手机要跟电脑在同一网段；或把带令牌的地址填进控制台。"
                    )
                    code !in 200..299 -> finish(seq, "后端返回 HTTP $code", "目标：$base")
                    else -> {
                        val obj = runCatching { JSONObject(text) }.getOrNull()
                        val ok = obj?.optString("status") == "ok"
                        val reply = when {
                            obj == null -> "后端回的内容看不懂：${text.take(120)}"
                            ok -> obj.optString("reply")
                            else -> obj.optString("message", "看图失败")
                        }
                        finish(
                            seq,
                            reply.ifBlank { "她没给出内容，再试一次。" },
                            null,
                            if (ok) obj?.optString("expr") else null
                        )
                    }
                }
            } catch (_: SocketTimeoutException) {
                finish(seq, "等太久了", "她可能正忙，过会儿再截一张。")
            } catch (t: Throwable) {
                if (seq == callSeq) {
                    finish(
                        seq,
                        "连不上后端",
                        "目标：$base\n${t.message ?: t.javaClass.simpleName}\n${NetInfo.describe(this, ServerFinder.hostOf(base))}"
                    )
                }
            } finally {
                runCatching { conn?.disconnect() }
                if (activeConn === conn) activeConn = null
            }
        }
    }

    /** 成功回包：换表情、贴结果。没展开小窗时改从球的角上冒气泡。 */
    private fun finish(seq: Int, message: String, detail: String?, expr: String? = null) {
        mainHandler.post {
            if (seq != callSeq) return@post   // 已被取消或被新请求顶掉
            phase = Phase.IDLE
            val rewrap = chatWasExpanded
            chatWasExpanded = false
            if (!expr.isNullOrBlank()) flashExpr(expr, 6000L)
            if (detail != null) {
                showError(message, detail)
                return@post
            }
            if (rewrap) {
                // 刚刚是从展开的聊天窗里点的识图：把窗还原，历史里有这一条
                openChatPanel(expanded = true)
            } else {
                showReplyBubble(message)
            }
        }
    }

    private fun applyExpression(id: String) {
        val clean = id.trim().lowercase()
        if (clean != "calm" && exprDrawable(clean) == R.drawable.expr_calm) {
            // 后端给的 id 不在清单里：先按平静显示，但记一笔，别静默把脸换错
            Log.w(TAG, "未知表情 id=$clean，回落 calm")
        }
        currentExpr = clean
        cancelFlashExpr()   // 真换心情了，顶上刚才点出来的临时表情
        applyExprToAll(clean)
        nodBall()   // 换脸也给一下反馈
        getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(KEY_EXPR, clean).apply()
        // 换表情时如果正赶上"闭眼"，立刻回到正常帧，别让她卡在闭眼那张上
        if (peeking) {
            peeking = false
            if (clean == "calm") applyExprToAll("calm")
        }
    }

    // ── 眨眼 ───────────────────────────────────────────────────────
    // 2026-11-23 改向：平时睁眼（expr_calm_open），每隔几秒闭一下（expr_calm）。
    // 之前是反的 —— 默认闭眼、偶尔睁开，看着像一直在睡。
    private var peeking = false
    private val blinkGapRandom = java.util.Random()
    private val peekMs = 300L
    private val blinkRun = object : Runnable {
        override fun run() {
            if (!isRunning) return
            // 点出来的临时表情还在显示时别插眨眼，等它自己回去；拖着球的时候也别
            if (flashRevert != null || dragging) {
                mainHandler.postDelayed(this, 3500L + blinkGapRandom.nextInt(3500))
                return
            }
            // calm 如果已经有帧动画（anim_calm.webp 里自带睁→半闭→闭→睁），
            // 就不再手动换帧，免得两套眨眼叠在一起。
            if (currentExpr == "calm" && !peeking && !hasAnimExpr("calm")) {
                peeking = true
                val shut = R.drawable.expr_calm
                bubble?.setImageResource(shut)
                cardFace?.setImageResource(shut)
                chatFace?.setImageResource(shut)
                mainHandler.postDelayed({
                    peeking = false
                    if (isRunning && currentExpr == "calm") {
                        applyExprToAll("calm")   // 现在默认是睁眼那张
                    }
                }, peekMs)
            } else if (currentExpr != "calm" && !hasAnimExpr(currentExpr)) {
                // 2026-11-23：只有 calm 有开/闭两张素材，别的表情原来是完全静止的。
                // 不另造素材，改成「纵向轻压一下再回弹」——看着就是眯眼那一瞬，
                // 13 张脸全都能动，APK 不变大。
                softBlink()
            }
            // 3.5~7 秒一次，别规律得像机器
            mainHandler.postDelayed(this, 3500L + blinkGapRandom.nextInt(3500))
        }
    }

    private fun startBlink() {
        mainHandler.removeCallbacks(blinkRun)
        mainHandler.postDelayed(blinkRun, 2400L)
    }

    private fun stopBlink() {
        mainHandler.removeCallbacks(blinkRun)
        peeking = false
    }

    // ── 微动（2026-11-23）────────────────────────────────────────────
    // 呼吸是 translationY（startBreathing 自己循环），眨眼/说话用 scale，
    // 分开成两条 ObjectAnimator，互不 cancel，所以球看起来一直是活的。
    private var soften: ObjectAnimator? = null
    private var nod: ObjectAnimator? = null
    private var lastNodAt = 0L

    /** 眯一下：纵向轻压再回弹。没有闭眼素材的表情靠这个"眨眼"。 */
    private fun softBlink() {
        val v = bubble ?: return
        soften?.cancel()
        soften = ObjectAnimator.ofFloat(v, View.SCALE_Y, 1f, 0.90f, 1f).apply {
            duration = 300
            interpolator = DecelerateInterpolator()
            start()
        }
    }

    /** 说话/换脸时轻轻弹一下，节流 1.8 秒，别把球弹成弹簧。 */
    private fun nodBall() {
        if (bubble == null) return
        val now = SystemClock.uptimeMillis()
        if (now - lastNodAt < 1800L) return
        lastNodAt = now
        val v = bubble ?: return
        nod?.cancel()
        nod = ObjectAnimator.ofPropertyValuesHolder(
            v,
            PropertyValuesHolder.ofFloat(View.SCALE_X, 1f, 1.07f, 1f),
            PropertyValuesHolder.ofFloat(View.SCALE_Y, 1f, 1.07f, 1f)
        ).apply {
            duration = 320
            interpolator = DecelerateInterpolator()
            start()
        }
    }

    /**
     * 她换表情多半发生在 QQ 或电脑桌宠那边，手机收不到任何推送；
     * 所以隔 20 秒去读一次聊天记录，只认最后一条 bot 的 expr，变了才动球。
     */
    private fun startExprSync() {
        stopExprSync()
        val loop = object : Runnable {
            override fun run() {
                exprPoll = this
                mainHandler.postDelayed(this, EXPR_POLL_MS)
                exprExecutor.execute {
                    pollExpressionOnce()
                    pollExprNowOnce()
                    pollNoticesOnce()
                }
            }
        }
        exprPoll = loop
        // 先立刻读一次：以前等满 20 秒才第一轮，球开起来时脸上还是上一次的旧表情
        exprExecutor.execute { pollExpressionOnce() }
        mainHandler.postDelayed(loop, EXPR_POLL_MS)
    }

    private fun stopExprSync() {
        exprPoll?.let { mainHandler.removeCallbacks(it) }
        exprPoll = null
    }

    // ==================== 小满的手：拉指令 → 执行 → 回执 ====================
    /**
     * 手机主动来问电脑「有活吗」，而不是让电脑连手机开端口。
     * 小米会冻后台，电脑连 100.x 的端口息屏十分钟后必然连不上；反过来拉总能摸回去。
     * 只做操作（点/滑/返回/开应用），不读屏 —— 2026-11-24 鑫鑫定的口径，省 token。
     */
    private fun startPhonePoll() {
        stopPhonePoll()
        val loop = object : Runnable {
            override fun run() {
                phonePoll = this
                phoneExecutor.execute {
                    pollPhoneOnce()
                    mainHandler.postDelayed(this, PHONE_POLL_GAP)
                }
            }
        }
        phonePoll = loop
        mainHandler.postDelayed(loop, 500)
    }

    private fun stopPhonePoll() {
        phonePoll?.let { mainHandler.removeCallbacks(it) }
        phonePoll = null
    }

    private fun pollPhoneOnce() {
        if (!isRunning) return
        val base = ServerFinder.cached(this)
        if (base.isEmpty()) return
        var conn: HttpURLConnection? = null
        try {
            conn = (URL("$base/api/phone/next?wait=$PHONE_POLL_WAIT").openConnection()
                as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 2500
                readTimeout = 9000
                setRequestProperty("Accept", "application/json")
            }
            if (conn.responseCode != 200) return
            phoneFailStreak = 0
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
                // 没有手也要回执：不然电脑那边会一直等到超时，还以为网络断了
                postPhoneResult(base, id, false,
                    "无障碍服务没开：系统设置 → 无障碍 → 已安装的应用 → 「识海 · 小满的手」打开它")
                return
            }
            executePhoneAction(hand, action, args) { ok, detail ->
                phoneExecutor.execute { postPhoneResult(base, id, ok, detail) }
            }
        } catch (t: Throwable) {
            Log.w(TAG, "拉手机指令失败", t)
            // 连不上多半是地址过期（换了 Wi-Fi 或 Tailscale 重连改了 IP）：
            // 连错三次、且距上次自愈超过半分钟，才去重新找一个能通的地址，别每 2 秒扫一次网段。
            phoneFailStreak += 1
            val now = SystemClock.uptimeMillis()
            if (phoneFailStreak >= 3 && now - phoneLastFix > 30_000L) {
                phoneLastFix = now
                phoneExecutor.execute {
                    val found = ServerFinder.resolve(this@FloatingService)
                    if (found.isNotEmpty()) {
                        Log.i(TAG, "手机指令轮询地址自愈到 $found")
                        phoneFailStreak = 0
                    }
                }
            }
        } finally {
            runCatching { conn?.disconnect() }
        }
    }

    private fun executePhoneAction(hand: ShihaiAccessibilityService, action: String,
                                   args: JSONObject, done: (Boolean, String) -> Unit) {
        if (BillBridge.sensitive) {
            done(false, "当前页面受保护")
            return
        }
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
                // 按需看一眼：读一次控件文字（不截图），读完就停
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

    private fun postPhoneResult(base: String, id: String, ok: Boolean, detail: String) {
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
                // look 回的是整页控件文字，600 会截掉一半，放宽到 1,000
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

    private fun pollExpressionOnce() {
        if (!isRunning) return
        val base = ServerFinder.cached(this)
        if (base.isEmpty()) return
        var conn: HttpURLConnection? = null
        try {
            conn = (URL("$base/api/chat/history").openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 2000
                readTimeout = 4000
                setRequestProperty("Accept", "application/json")
            }
            if (conn.responseCode != 200) return
            val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            val items = JSONObject(text).optJSONArray("items") ?: return
            var latest = ""
            for (i in items.length() - 1 downTo 0) {
                val item = items.optJSONObject(i) ?: continue
                if (item.optString("role") == "user") continue
                val e = item.optString("expr")
                if (e.isNotBlank()) {
                    latest = e.trim().lowercase()
                    break
                }
            }
            if (latest.isEmpty() || latest == lastHistExpr) return
            lastHistExpr = latest
            mainHandler.post {
                // 聊天里的情绪只闪一下，别把球的常驻表情改成生气（2026-11-24 鑫鑫反馈）
                if (isRunning && latest != currentExpr) flashExpr(latest, 6000L)
            }
        } catch (_: Throwable) {
            // 连不上就等下一轮，别为这个弹卡
        } finally {
            runCatching { conn?.disconnect() }
        }
    }

    /**
     * 读后端广播的「当前脸」：桌宠手动换表情时会写这份，球这边 1.5 秒内跟上。
     * 只认比自己见过的更新的 ts，免得把老值翻回来。
     */
    private var lastExprNowTs = 0.0

    private fun pollExprNowOnce() {
        if (!isRunning) return
        val base = ServerFinder.cached(this)
        if (base.isEmpty()) return
        var conn: HttpURLConnection? = null
        try {
            conn = (URL("$base/api/expr").openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 1500
                readTimeout = 3000
                setRequestProperty("Accept", "application/json")
            }
            if (conn.responseCode != 200) return
            val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            val obj = JSONObject(text)
            val expr = obj.optString("expr").trim().lowercase()
            val ts = obj.optDouble("ts", 0.0)
            if (expr.isBlank() || ts <= lastExprNowTs) return
            // 只认 3 分钟内写进去的脸：文件里躺着的旧「生气」不该在很久以后突然翻上来。
            val age = System.currentTimeMillis() / 1000.0 - ts
            if (age > 180.0 || age < -120.0) {
                lastExprNowTs = ts
                return
            }
            lastExprNowTs = ts
            mainHandler.post {
                if (isRunning && expr != currentExpr) applyExpression(expr)
            }
        } catch (_: Throwable) {
            // 拿不到就下一轮，别为这个弹卡
        } finally {
            runCatching { conn?.disconnect() }
        }
    }

    private fun exprDrawable(id: String?): Int = when (id) {
        "confused" -> R.drawable.expr_confused
        "drool" -> R.drawable.expr_drool
        "excited" -> R.drawable.expr_excited
        "happy" -> R.drawable.expr_happy
        "love" -> R.drawable.expr_love
        "proud" -> R.drawable.expr_proud
        "sad" -> R.drawable.expr_sad
        "sleepy" -> R.drawable.expr_sleepy
        "stare" -> R.drawable.expr_stare
        "sulk" -> R.drawable.expr_sulk
        "surprised" -> R.drawable.expr_surprised
        // 2026-11-23 鑫鑫说反了：平时该睁着眼，偶尔才闭。
        // expr_calm 是闭眼原图，expr_calm_open 是睁眼帧 —— 默认走睁眼那张。
        else -> R.drawable.expr_calm_open
    }

    // ── 帧动画表情（2026-11-23）──────────────────────────────────────
    // res/drawable-nodpi/anim_<id>.webp 是烘焙好的循环帧；能解就用它，
    // 解不了（API < 28 / 文件缺失）退回静态图，行为不变。
    private fun hasAnimExpr(clean: String): Boolean =
        Build.VERSION.SDK_INT >= 28 &&
            resources.getIdentifier("anim_$clean", "drawable", packageName) != 0

    private fun animatedExpr(clean: String): Drawable? {
        if (!hasAnimExpr(clean)) return null
        val id = resources.getIdentifier("anim_$clean", "drawable", packageName)
        return try {
            ImageDecoder.decodeDrawable(ImageDecoder.createSource(resources, id)) { decoder, _, _ ->
                // 球是 60dp，解到 96dp 够清晰，又不至于五帧全尺寸吃内存
                decoder.setTargetSize(dp(96), dp(96))
            }
        } catch (t: Throwable) {
            Log.w(TAG, "动画表情解码失败 $clean", t)
            null
        }
    }

    private fun applyExprImage(v: ImageView?, clean: String) {
        if (v == null) return
        val anim = animatedExpr(clean)
        if (anim != null) {
            v.setImageDrawable(anim)
            (anim as? AnimatedImageDrawable)?.let {
                it.repeatCount = AnimatedImageDrawable.REPEAT_INFINITE
                runCatching { it.start() }
            }
        } else {
            v.setImageResource(exprDrawable(clean))
        }
    }

    private fun applyExprToAll(clean: String) {
        applyExprImage(bubble, clean)
        applyExprImage(cardFace, clean)
        applyExprImage(chatFace, clean)
    }

    /**
     * 逗她一下：临时换一张脸，过一会儿自己回到常态（2026-11-23 鑫鑫要的）。
     * 只改画面、**不写 prefs、不动 currentExpr** —— 点一下不该把她的“心情”永久改掉。
     */
    private var flashRevert: Runnable? = null

    private fun flashExpr(clean: String, ms: Long = 1100L) {
        if (bubble == null) return
        flashRevert?.let { mainHandler.removeCallbacks(it) }
        applyExprToAll(clean)
        val r = Runnable {
            flashRevert = null
            applyExprToAll(currentExpr)
        }
        flashRevert = r
        mainHandler.postDelayed(r, ms)
    }

    private fun cancelFlashExpr() {
        flashRevert?.let { mainHandler.removeCallbacks(it) }
        flashRevert = null
    }

    // ==================== 卡片 ====================

    private fun showLoading(message: String) {
        showCard(message, loading = true, title = "识海 · 正在看", pills = emptyList())
        startTicker()
    }

    private fun updateLoading(message: String) {
        val body = cardBody ?: return
        body.text = message
        tickStart = SystemClock.uptimeMillis()   // 阶段变了，秒表从这一刻重新数
    }

    private fun showReply(message: String) {
        showCard(
            message, loading = false, title = "识海 · 小满说的",
            pills = listOf(
                Pill("再截一张") {
                    removeCard()
                    startCapture()
                },
                Pill("打开识海") {
                    removeCard()
                    openChat()
                },
                Pill("关闭") { removeCard() },
            )
        )
    }

    private fun showError(message: String, detail: String) {
        showCard(
            "$message\n$detail", loading = false, title = "识海 · 没成",
            pills = listOf(
                Pill("再试一次") {
                    removeCard()
                    startCapture()
                },
                Pill("改地址") {
                    removeCard()
                    openSettings()
                },
                Pill("打开识海") {
                    removeCard()
                    openChat()
                },
                Pill("关闭") { removeCard() },
            )
        )
    }

    private data class Pill(val label: String, val onClick: () -> Unit)

    private fun showCard(
        message: String,
        loading: Boolean,
        title: String,
        pills: List<Pill>,
    ) {
        removeCardInternal(cancelPending = false)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(12), dp(16), dp(12))
            background = rounded(
                Color.parseColor("#FDFEFF"), dp(18),
                Color.parseColor("#D6E2FA"), dp(1)
            )
            elevation = dp(8).toFloat()
        }

        val head = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        head.addView(ImageView(this).apply {
            cardFace = this
            setImageResource(exprDrawable(currentExpr))
            applyExprImage(this, currentExpr)   // 有帧动画就换成 anim_<expr>.webp
            scaleType = ImageView.ScaleType.CENTER_CROP
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.WHITE)
            }
            clipToOutline = true
        }, LinearLayout.LayoutParams(dp(28), dp(28)).apply { rightMargin = dp(8) })
        head.addView(TextView(this).apply {
            cardTitle = this
            text = title
            textSize = 14f
            setTypeface(Typeface.DEFAULT_BOLD)
            setTextColor(Color.parseColor("#3B4A6B"))
        }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        head.addView(TextView(this).apply {
            text = "✕"
            textSize = 16f
            setTextColor(Color.parseColor("#8A96AA"))
            setPadding(dp(10), dp(2), dp(2), dp(2))
            setOnClickListener { removeCard() }
        })
        root.addView(head)

        root.addView(TextView(this).apply {
            cardBody = this
            text = message
            textSize = 14f
            setTextColor(Color.parseColor("#20283A"))
            setLineSpacing(dp(4).toFloat(), 1f)
            maxLines = 14
            ellipsize = TextUtils.TruncateAt.END
            setPadding(0, dp(8), 0, if (pills.isEmpty()) dp(4) else dp(10))
        })

        if (pills.isNotEmpty()) {
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.END
            }
            for (p in pills) row.addView(pill(p))
            cardPills = row
            root.addView(row)
        }

        val width = min(realScreenSize().x - dp(28), dp(340))
        val params = WindowManager.LayoutParams(
            width, ViewGroup.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = dp(14)
            y = dp(120)
        }
        card = root
        cardParams = params
        runCatching { wm.addView(root, params) }.onFailure {
            card = null
            cardParams = null
            cardBody = null
            cardFace = null
            cardTitle = null
            cardPills = null
            return
        }
        root.post { positionCard() }
        if (!loading) scheduleIdleCollapse()
    }

    /** 卡片也不压球：同样走上→下→右→左的避让，横向跟着球居中。 */
    private fun positionCard() {
        val params = cardParams ?: return
        val view = card ?: return
        val w = params.width.takeIf { it > 0 } ?: dp(340)
        val h = view.height.takeIf { it > 0 } ?: dp(120)
        val spot = placeAvoidingBall(w, h, dp(12))
        params.x = spot.x
        params.y = spot.y
        runCatching { wm.updateViewLayout(view, params) }
    }

    /** 加载卡的秒数走表：后端在桥上等她时，用户能看出不是卡死。 */
    private fun startTicker() {
        stopTicker()
        tickStart = SystemClock.uptimeMillis()
        val r = object : Runnable {
            override fun run() {
                val secs = ((SystemClock.uptimeMillis() - tickStart) / 1000).toInt()
                val body = cardBody ?: return
                val head = body.text.toString().substringBefore("（已等")
                body.text = if (secs <= 0) head else "$head（已等 $secs 秒）"
                mainHandler.postDelayed(this, 1000)
            }
        }
        tickRunnable = r
        mainHandler.postDelayed(r, 1000)
    }

    private fun stopTicker() {
        tickRunnable?.let { mainHandler.removeCallbacks(it) }
        tickRunnable = null
    }

    private fun pill(p: Pill): TextView = TextView(this).apply {
        text = p.label
        textSize = 13f
        setTextColor(Color.parseColor("#3D5AC7"))
        setPadding(dp(12), dp(7), dp(12), dp(7))
        background = rounded(Color.parseColor("#EDF2FF"), dp(14))
        setOnClickListener { p.onClick() }
        layoutParams = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { leftMargin = dp(8) }
    }

    private fun removeCard() = removeCardInternal(cancelPending = true)

    /**
     * cancelPending=true：连正在跑的网络请求一起取消（用户主动关卡片）。
     * showCard 内部换卡时用 false，不能把新请求掐死。
     */
    private fun removeCardInternal(cancelPending: Boolean) {
        if (cancelPending) {
            callSeq++
            val conn = activeConn
            activeConn = null
            runCatching { conn?.disconnect() }
            if (phase == Phase.THINKING || phase == Phase.CAPTURING) phase = Phase.IDLE
            restoreBubble()
        }
        stopTicker()
        val view = card ?: return
        card = null
        cardParams = null
        cardBody = null
        cardFace = null
        cardTitle = null
        cardPills = null
        runCatching { wm.removeView(view) }
        if (cancelPending) scheduleIdleCollapse()
    }

    // ==================== 悬浮聊天小窗 ====================

    /**
     * 球旁边直接冒一个长方形小窗，能读她的话、也能直接打字回，
     * 不用跳进 App 的 WebView。要进整个 App 点小窗头上的「识海」。
     */
    private fun openChatPanel(expanded: Boolean = false) {
        if (chatPanel != null) {
            if (expanded) applyPanelExpanded(true) else chatInput?.requestFocus()
            return
        }
        if (card != null) removeCardInternal(cancelPending = true)
        removeSpeech()   // 打开聊天窗，球旁那句就不用留着了
        removeQuickActions()
        cancelPendingTap()
        val root = buildChatPanel()
        val screen = realScreenSize()
        val w = min(screen.x - dp(28), dp(340))
        // 默认是「迷你态」：只有输入框 + 识图 + 发送，不铺一大片盖住屏幕。
        // 想看历史就把底边那颗把手往下拉，拉到 170dp 以上自动展开头像行和聊天记录。
        val h = if (expanded) min(dp(360), max(dp(200), screen.y - dp(180))) else dp(94)
        val params = WindowManager.LayoutParams(
            w, h,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = dp(14)
            y = dp(88)
            // 打字时整块窗往上挪，别让输入框被键盘盖住
            softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_PAN
        }
        runCatching { wm.addView(root, params) }.onFailure {
            Log.w(TAG, "聊天小窗加不上", it)
            return
        }
        chatPanel = root
        chatParams = params
        // 小窗贴球那一侧竖着落，别每次都钉在左上角
        val bp = bubbleParams
        val ballW = bubble?.width?.takeIf { it > 0 } ?: dp(60)
        if (expanded) {
            // 展开态是一整张历史面板，本来就铺得开，只保证不越屏
            val ballX = bp?.x ?: (screen.x - ballW)
            val ballY = bp?.y ?: (screen.y / 3)
            params.x = if (ballX + ballW / 2 > screen.x / 2) {
                dp(6)
            } else {
                max(dp(6), screen.x - w - dp(6))
            }
            params.y = ballY.coerceIn(dp(60), max(dp(60), screen.y - h - dp(24)))
        } else {
            // 迷你态只有一条输入栏：别压在球身上（2026-11-23 鑫鑫要求）
            val spot = placeAvoidingBall(w, h, dp(6))
            params.x = spot.x
            params.y = spot.y
        }
        runCatching { wm.updateViewLayout(root, params) }
        applyPanelExpanded(expanded)
        // 窗是后建的，按钮也是刚挂上的：一起看要是还开着，得把「■ 停 计时」补上，
        // 不然新窗里它一直写着「▶ 一起看」，看着像已经停了。
        updateLiveChip()
        if (!expanded) {
            // 点一下就能直接说话：把焦点和键盘一起递到输入框
            root.postDelayed({
                chatInput?.let { input ->
                    input.requestFocus()
                    runCatching {
                        (getSystemService(INPUT_METHOD_SERVICE) as? InputMethodManager)
                            ?.showSoftInput(input, InputMethodManager.SHOW_IMPLICIT)
                    }
                }
            }, 180L)
        }
    }

    /**
     * 小窗随便挪：只有头像和「小满」这行是把手，
     * 放在 head 整体上会把「截屏 / 识海 / ✕」三颗按钮的点击一起吃掉。
     */
    private fun moveChatPanel(e: MotionEvent): Boolean {
        val params = chatParams ?: return false
        val view = chatPanel ?: return false
        val screen = realScreenSize()
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                chatDownRawX = e.rawX
                chatDownRawY = e.rawY
                chatDragStartX = params.x
                chatDragStartY = params.y
            }
            MotionEvent.ACTION_MOVE -> {
                params.x = (chatDragStartX + (e.rawX - chatDownRawX).toInt())
                    .coerceIn(dp(2), max(dp(2), screen.x - params.width - dp(2)))
                params.y = (chatDragStartY + (e.rawY - chatDownRawY).toInt())
                    .coerceIn(dp(28), max(dp(28), screen.y - params.height - dp(2)))
                runCatching { wm.updateViewLayout(view, params) }
            }
        }
        return true
    }

    /** 右下角那颗小把手：横着拉改宽、竖着拉改高，两个方向互不干扰。 */
    private fun resizeChatPanel(e: MotionEvent): Boolean {
        val params = chatParams ?: return false
        val view = chatPanel ?: return false
        val screen = realScreenSize()
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                chatDownRawX = e.rawX
                chatDownRawY = e.rawY
                chatResizeW = params.width
                chatResizeH = params.height
            }
            MotionEvent.ACTION_MOVE -> {
                params.width = (chatResizeW + (e.rawX - chatDownRawX).toInt())
                    .coerceIn(dp(220), max(dp(220), screen.x - params.x - dp(4)))
                params.height = (chatResizeH + (e.rawY - chatDownRawY).toInt())
                    .coerceIn(dp(86), max(dp(86), screen.y - params.y - dp(4)))
                runCatching { wm.updateViewLayout(view, params) }
                // 往下拉到 170dp 以上就把头像行和历史展开，拉回去又收回迷你态
                applyPanelExpanded(params.height > dp(170))
            }
        }
        return true
    }

    /** 迷你态 / 展开态：只是显示不显示头像行和聊天记录，尺寸由把手决定。 */
    private fun applyPanelExpanded(expanded: Boolean) {
        val was = panelExpanded
        panelExpanded = expanded
        // 以前「状态没变就直接 return」，可窗是新造的、视图默认就是收着的，
        // 于是迷你态里 panelExpanded 还留着上一次的 true → 她的回话只写进藏起来的
        // 列表、不冒泡，看起来就是「必须拉开才看得到」。现在每次都按状态刷一遍。
        chatHead?.visibility = if (expanded) View.VISIBLE else View.GONE
        chatBar?.visibility = if (expanded) View.GONE else View.VISIBLE
        chatScroll?.visibility = if (expanded) View.VISIBLE else View.GONE
        if (expanded && !was) loadChatHistory()
    }

    private fun buildChatPanel(): View {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(12), dp(10), dp(12), dp(10))
            background = rounded(
                Color.parseColor("#FDFEFF"), dp(18),
                Color.parseColor("#D6E2FA"), dp(1)
            )
            elevation = dp(10).toFloat()
        }

        val head = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        head.addView(ImageView(this).apply {
            chatFace = this
            setImageResource(exprDrawable(currentExpr))
            applyExprImage(this, currentExpr)   // 有帧动画就换成 anim_<expr>.webp
            scaleType = ImageView.ScaleType.CENTER_CROP
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.WHITE)
            }
            clipToOutline = true
            setOnTouchListener { _, e -> moveChatPanel(e) }
        }, LinearLayout.LayoutParams(dp(28), dp(28)).apply { rightMargin = dp(8) })
        head.addView(TextView(this).apply {
            text = "小满"
            textSize = 15f
            setTypeface(Typeface.DEFAULT_BOLD)
            setTextColor(Color.parseColor("#3B4A6B"))
            setOnTouchListener { _, e -> moveChatPanel(e) }
        }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        head.addView(TextView(this).apply {
            // 「一起看」：点一下才真的开始，长时间连续读时按钮上一直跑着计时，
            // 想停随时点同一个按钮 —— 只写旁白，不问她、不合成语音。
            registerLiveToggle(this)
            text = "▶ 一起看"
            textSize = 11.5f
            setTextColor(Color.parseColor("#4F7FD6"))
            setPadding(dp(8), dp(4), dp(8), dp(4))
            background = rounded(Color.parseColor("#EEF3FB"), dp(12))
            setOnClickListener { toggleLiveWatch() }
        }, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { rightMargin = dp(2) })
        head.addView(TextView(this).apply {
            // 以前这里写"全屏"，点开还是同一个网页聊天；现在改成整个「识海」App
            text = "识海"
            textSize = 12f
            setTextColor(Color.parseColor("#5B76C9"))
            setPadding(dp(8), dp(4), dp(8), dp(4))
            setOnClickListener {
                closeChatPanel()
                openChat()
            }
        })
        head.addView(TextView(this).apply {
            // 2026-11-23 鑫鑫：这颗不是「退出一起看」，是把窗收起来后台跑 —— 所以写成「−」，
            // 别再用 ✕ 让人以为连看也一起关了。要真停就点「■ 停」。
            text = "−"
            textSize = 17f
            setTextColor(Color.parseColor("#8A96AA"))
            setPadding(dp(12), dp(0), dp(4), dp(2))
            setOnClickListener { closeChatPanel() }
        })
        root.addView(head)
        chatHead = head
        head.visibility = View.GONE

        // 迷你态顶条：左边一段握把，按住就能拖窗；右边一颗 × 点一下收起。
        // 展开态把它藏起来（那时候头像行自己就能拖，也自带 ×）。
        val bar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        bar.addView(View(this).apply {
            background = rounded(Color.parseColor("#C9D8F5"), dp(2))
            setOnTouchListener { _, e -> moveChatPanel(e) }
        }, LinearLayout.LayoutParams(dp(30), dp(4)))
        bar.addView(View(this).apply {
            setOnTouchListener { _, e -> moveChatPanel(e) }
        }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f))
        bar.addView(TextView(this).apply {
            // 迷你态同样只收窗不下线：写「−」，跟展开态一颗按钮一个意思。
            text = "−"
            textSize = 16f
            setTextColor(Color.parseColor("#8A96AA"))
            setPadding(dp(12), dp(0), dp(4), dp(2))
            setOnClickListener { closeChatPanel() }
        })
        root.addView(bar, 0, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, dp(20)
        ).apply { bottomMargin = dp(2) })
        chatBar = bar

        val scroll = ScrollView(this).apply {
            isFillViewport = true
            clipToPadding = false
            setPadding(0, dp(6), 0, dp(6))
        }
        val list = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
        }
        scroll.addView(
            list,
            ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        )
        root.addView(scroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        scroll.visibility = View.GONE
        chatScroll = scroll
        chatList = list

        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.BOTTOM or Gravity.CENTER_VERTICAL
        }
        val input = EditText(this).apply {
            background = rounded(Color.parseColor("#F2F5FC"), dp(14))
            setPadding(dp(10), dp(7), dp(10), dp(7))
            textSize = 13f
            setTextColor(Color.parseColor("#20283A"))
            setHintTextColor(Color.parseColor("#96A1B5"))
            hint = "跟她说点什么…"
            maxLines = 4
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
        }
        row.addView(input, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        // 一起看：2026-11-23 鑫鑫要求挪到输入框右边，迷你态直接能点，不用先展开
        row.addView(TextView(this).apply {
            registerLiveToggle(this)
            text = if (liveWatch) "■ 停" else "▶ 一起看"
            textSize = 11.5f
            setTextColor(if (liveWatch) Color.WHITE else Color.parseColor("#4F7FD6"))
            setPadding(dp(8), dp(7), dp(8), dp(7))
            background = rounded(
                if (liveWatch) Color.parseColor("#4F7FD6") else Color.parseColor("#EEF3FB"), dp(12)
            )
            setOnClickListener { toggleLiveWatch() }
        }, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { leftMargin = dp(6) })
        // 识图：迷你态也留着，截完把球藏起来、图甩给她看
        val shot = TextView(this).apply {
            text = "识图"
            textSize = 12f
            setTextColor(Color.parseColor("#5B76C9"))
            setPadding(dp(9), dp(8), dp(9), dp(8))
            setOnClickListener {
                closeChatPanel()
                startCapture()
            }
        }
        row.addView(shot, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { leftMargin = dp(6) })
        val send = TextView(this).apply {
            text = "发送"
            textSize = 13f
            setTextColor(Color.WHITE)
            setPadding(dp(14), dp(8), dp(14), dp(8))
            background = rounded(Color.parseColor("#3D6BF3"), dp(15))
            setOnClickListener { sendChat() }
        }
        row.addView(send, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { leftMargin = dp(8) })
        root.addView(row)
        // 底边那颗把手：迷你态就只有这一条能拉，往下一拉就展开历史；展开后横着拉还能改宽
        root.addView(View(this).apply {
            background = rounded(Color.parseColor("#C9D8F5"), dp(4))
            setOnTouchListener { _, e -> resizeChatPanel(e) }
        }, LinearLayout.LayoutParams(dp(46), dp(8)).apply {
            gravity = Gravity.CENTER_HORIZONTAL
            topMargin = dp(6)
        })
        chatInput = input
        chatSend = send
        return root
    }

    private fun closeChatPanel() {
        val view = chatPanel ?: return
        chatInput?.let { input ->
            val ime = getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager
            runCatching { ime?.hideSoftInputFromWindow(input.windowToken, 0) }
        }
        chatPanel = null
        chatParams = null
        chatHead = null
        chatBar = null
        panelExpanded = false
        chatList = null
        chatScroll = null
        chatInput = null
        chatSend = null
        chatFace = null
        liveToggles.clear()
        // 2026-11-23 鑫鑫：弹窗按「−」只是挪去后台，别顺手把她回话的轮询也停了。
        // 以前这里 stopChatPoll()，窗一收就没人接回包，只能重新拉窗从服务器历史里捞 ——
        // 看着就是「问了不回，拉开才有」。轮询本来就有上限（空闲 12 秒 / 最多 100 秒），
        // 留着它自己跑完。
        runCatching { wm.removeView(view) }
        // 收起只是把它挪到后台，一起看照旧在跑（要停就点球双击列表里的「停止一起看」，
        // 或者再把窗拉出来点「■ 停」）。这里不再冒提示，收起就安安静静收起来。
        scheduleIdleCollapse()
    }

    /**
     * 拉一次电脑上排队等着下发的提醒（早报 / 课表 / 快递）。
     * 只认比 lastNoticeTs 新的条目，避免重启后把旧提醒再弹一遍。
     */
    private fun pollNoticesOnce() {
        if (!isRunning) return
        val base = ServerFinder.cached(this)
        if (base.isEmpty()) return
        var conn: HttpURLConnection? = null
        try {
            conn = (URL("$base/api/notice?since=$lastNoticeTs").openConnection()
                as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 2000
                readTimeout = 4000
                setRequestProperty("Accept", "application/json")
            }
            if (conn.responseCode != 200) return
            val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            val obj = JSONObject(text)
            val items = obj.optJSONArray("items") ?: return
            if (items.length() == 0) return
            val now = obj.optLong("now", lastNoticeTs)
            for (i in 0 until items.length()) {
                val item = items.optJSONObject(i) ?: continue
                val title = item.optString("title").ifBlank { "提醒" }
                val body = item.optString("body")
                val expr = item.optString("expr")
                if (body.isBlank()) continue
                mainHandler.post { deliverNotice(title, body, expr) }
            }
            lastNoticeTs = max(lastNoticeTs, now)
            getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                .putLong(KEY_NOTICE_TS, lastNoticeTs).apply()
        } catch (_: Throwable) {
            // 拉不到就等下一轮，别打扰
        } finally {
            runCatching { conn?.disconnect() }
        }
    }

    /** 一条提醒：亮屏时在她旁边冒气泡；熄屏或球不在才走系统通知（息屏看不到气泡）。 */
    private fun deliverNotice(title: String, body: String, expr: String) {
        if (expr.isNotBlank() && expr != currentExpr) flashExpr(expr, 4000L)
        val awake = (getSystemService(Context.POWER_SERVICE) as PowerManager).isInteractive
        if (awake && bubble != null) {
            showSpeech(body)
        } else {
            notifyAlert(title, body)
        }
    }

    private fun notifyAlert(title: String, text: String) {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val openPi = PendingIntent.getActivity(
            this, 4,
            Intent(this, MainActivity::class.java).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                putExtra(MainActivity.EXTRA_OPEN_CHAT, true)
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val n = Notification.Builder(this, NOTICE_CHANNEL_ID)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setSmallIcon(R.drawable.ic_stat_shihai)
            .setAutoCancel(true)
            .setContentIntent(openPi)
            .build()
        runCatching { nm.notify((SystemClock.uptimeMillis() / 1000L).toInt(), n) }
    }

    /** 一条气泡：她的靠左浅底，我的靠右蓝底。
     *  语音只在她真的用 <voice> 时才出现，不再是每句话都挂一颗喇叭。 */
    private fun appendChat(who: String, text: String, voiceB64: String? = null) {
        val list = chatList ?: return
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = if (who == "me") Gravity.END else Gravity.START
        }
        val isLive = who == "live"
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(
                dp(if (isLive) 0 else 10), dp(if (isLive) 1 else 7),
                dp(if (isLive) 0 else 10), dp(if (isLive) 1 else 7)
            )
            background = when {
                isLive -> null      // 旁白不加气泡，只是给画面配一句话
                who == "me" -> rounded(Color.parseColor("#3D6BF3"), dp(12))
                else -> rounded(Color.parseColor("#F2F5FC"), dp(12))
            }
        }
        if (voiceB64 != null && who != "me") {
            // 语音条目：先给人一条「语音」，文字折在下面（跟 QQ 一样）
            val head = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setOnClickListener { playWavB64(voiceB64) }
            }
            head.addView(chip("▶") { playWavB64(voiceB64) })
            head.addView(TextView(this).apply {
                this.text = "  语音 · 点开听"
                textSize = 12.5f
                setTextColor(Color.parseColor("#3D6BF3"))
            })
            col.addView(head)
            col.addView(TextView(this).apply {
                this.text = text
                textSize = 12f
                setLineSpacing(dp(2).toFloat(), 1f)
                setTextColor(Color.parseColor("#7D8DB8"))
                setPadding(0, dp(4), 0, 0)
                maxWidth = dp(232)
            })
        } else {
            col.addView(TextView(this).apply {
                this.text = if (isLive) "◦ $text" else text
                textSize = if (isLive) 12f else 13f
                setLineSpacing(dp(if (isLive) 2 else 3).toFloat(), 1f)
                setTextColor(
                    when {
                        isLive -> Color.parseColor("#6C7C9C")
                        who == "me" -> Color.WHITE
                        else -> Color.parseColor("#20283A")
                    }
                )
                maxWidth = dp(236)
            })
        }
        row.addView(col)
        list.addView(row, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(6) })
        // 一起看开着时旁白会一直来：列表只留最近 80 条，超了从最早的删，
        // 免得刷一小时抖音把 View 堆到几千个。
        while (list.childCount > 80) {
            list.removeViewAt(0)
        }
        chatScroll?.post { chatScroll?.fullScroll(View.FOCUS_DOWN) }
    }

    /** 把 /api/chat 回的 base64 wav 落地再播，不重新合成一遍。 */
    private fun playWavB64(b64: String) {
        try {
            val bytes = android.util.Base64.decode(b64, android.util.Base64.DEFAULT)
            val f = java.io.File(cacheDir, "shihai_voice_msg.wav")
            f.writeBytes(bytes)
            player?.release()
            player = android.media.MediaPlayer().apply {
                setDataSource(f.absolutePath)
                prepare()
                start()
            }
        } catch (t: Throwable) {
            Log.w(TAG, "语音放不出来", t)
            showSpeech("这条语音放不出来（${t.javaClass.simpleName}）")
        }
    }

    private fun setChatBusy(busy: Boolean) {
        chatBusy = busy
        chatSend?.isEnabled = !busy
        chatSend?.alpha = if (busy) 0.5f else 1f
        chatInput?.isEnabled = !busy
    }

    /** 先把她最近几条搬进来，省得小窗一打开是白板。 */
    private fun loadChatHistory() {
        chatExecutor.execute {
            var conn: HttpURLConnection? = null
            try {
                val base = ServerFinder.cached(this)
                if (base.isEmpty()) return@execute
                conn = (URL("$base/api/chat/history").openConnection() as HttpURLConnection).apply {
                    requestMethod = "GET"
                    connectTimeout = 3000
                    readTimeout = 6000
                }
                if (conn.responseCode != 200) return@execute
                val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                val items = JSONObject(text).optJSONArray("items") ?: return@execute
                val lines = ArrayList<Pair<String, String>>()
                var expr = ""
                val start = max(0, items.length() - 12)
                for (i in start until items.length()) {
                    val item = items.optJSONObject(i) ?: continue
                    val body = item.optString("text")
                    if (body.isBlank()) continue
                    lines.add((if (item.optString("role") == "user") "me" else "her") to body)
                    val e = item.optString("expr")
                    if (e.isNotBlank()) expr = e
                }
                mainHandler.post {
                    if (chatPanel == null) return@post
                    for (line in lines) appendChat(line.first, line.second)
                    if (expr.isNotBlank() && expr != currentExpr) flashExpr(expr, 5000L)
                }
            } catch (_: Throwable) {
                // 拉不到历史就空着，不影响打字
            } finally {
                runCatching { conn?.disconnect() }
            }
        }
    }

    /**
     * 流式回包：每 1.2 秒拉一次 /api/chat/history?since=，新到的每一条各算一个气泡。
     *
     * 为什么不能只靠 /api/chat 的同步回包：她一段话常被拆成好几条发出去（分泡），
     * 同步接口只回"一整段文本"，小窗就只能挤成一个气泡。
     */
    private fun startChatPoll(base: String) {
        stopChatPoll()
        chatPollSince = System.currentTimeMillis() / 1000.0
        chatPollStart = System.currentTimeMillis()
        chatPollLastItem = 0L
        chatPollGot = 0
        val run = object : Runnable {
            override fun run() {
                // 2026-11-23 鑫鑫：窗口发了话就关掉时，她的回话不能丢。
                // 以前窗一关就停轮询，回复全烂在电脑上，只能重新开窗才看得见；
                // 现在照旧轮到底，没窗了就由 deliverHerLine 在球角冒泡。
                val now = System.currentTimeMillis()
                if (now - chatPollStart > CHAT_POLL_MAX_MS ||
                    (chatPollGot > 0 && now - chatPollLastItem > CHAT_POLL_IDLE_MS)) {
                    stopChatPoll()
                    return
                }
                if (!chatPollBusy) pollChatOnce(base)
                mainHandler.postDelayed(this, CHAT_POLL_MS)
            }
        }
        chatPollRun = run
        mainHandler.postDelayed(run, CHAT_POLL_MS)
    }

    private fun stopChatPoll() {
        chatPollRun?.let { mainHandler.removeCallbacks(it) }
        chatPollRun = null
        chatPollBusy = false
    }

    private fun pollChatOnce(base: String) {
        chatPollBusy = true
        chatExecutor.execute {
            var conn: HttpURLConnection? = null
            try {
                conn = (URL("$base/api/chat/history?since=$chatPollSince").openConnection()
                    as HttpURLConnection).apply {
                    requestMethod = "GET"
                    connectTimeout = 3000
                    readTimeout = 8000
                }
                if (conn.responseCode != 200) {
                    chatPollBusy = false
                    return@execute
                }
                val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                val obj = JSONObject(text)
                val items = obj.optJSONArray("items")
                val nowTs = obj.optDouble("now", chatPollSince)
                if (items != null && items.length() > 0) {
                    val rows = ArrayList<Triple<String, String, String>>()
                    for (i in 0 until items.length()) {
                        val it0 = items.optJSONObject(i) ?: continue
                        if (it0.optString("role") != "assistant") continue
                        val body = it0.optString("text")
                        val img = it0.optString("image")
                        val shown = when {
                            body.isNotBlank() -> body
                            img.isNotBlank() -> "［她发了个表情包］"
                            else -> ""
                        }
                        if (shown.isBlank()) continue
                        rows.add(Triple(shown, it0.optString("expr"), ""))
                    }
                    chatPollSince = nowTs
                    if (rows.isNotEmpty()) {
                        chatPollGot += rows.size
                        chatPollLastItem = System.currentTimeMillis()
                        mainHandler.post {
                            rows.forEachIndexed { idx, row ->
                                mainHandler.postDelayed({
                                    if (row.second.isNotBlank()) flashExpr(row.second, 6000L)
                                    deliverHerLine(row.first)
                                }, (idx * 700L))
                            }
                        }
                    }
                } else {
                    chatPollSince = nowTs
                }
            } catch (_: Throwable) {
                // 这轮没拉通就等下一轮，不往外报错（断线时提示已经够了）
            } finally {
                runCatching { conn?.disconnect() }
                chatPollBusy = false
            }
        }
    }

    /** 她的一句到地方了：展开态进列表，迷你态/没开窗就从球边冒泡（多条排队）。 */
    private fun deliverHerLine(text: String) {
        val body = text.trim()
        if (body.isEmpty()) return
        if (chatPanel != null) {
            // 迷你态也先写进列表：回头拉开展开时这段历史还在，不是只冒一下就没了。
            appendChat("her", body)
            if (panelExpanded) return
        }
        showReplyBubble(body, priority = true)
    }

    private fun sendChat() {
        val input = chatInput ?: return
        val text = (input.text?.toString() ?: "").trim()
        if (text.isEmpty() || chatBusy) return
        input.setText("")
        appendChat("me", text)
        // 2026-11-23 鑫鑫：别再先冒一句「（一边看，一边回你消息）」占着气泡了 ——
        // 他看到的就只剩这句、真回话被顶掉。现在安静等她自己那条，几秒就到。

        setChatBusy(true)
        chatExecutor.execute {
            var conn: HttpURLConnection? = null
            try {
                val base = ServerFinder.cached(this).ifEmpty { ServerFinder.resolve(this) }
                if (base.isEmpty()) {
                    replyFromChat("找不到电脑：手机和电脑得在同一个 Wi-Fi，或者回控制台改地址。")
                    return@execute
                }
                conn = (URL("$base/api/chat").openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 8000
                    readTimeout = 180_000
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json; charset=utf-8")
                }
                // 流式：只把话送进去就撒手，回包靠轮询 /api/chat/history 一条条捡。
                // 原来 wait=1 等的是"整段回复"，桥那边几段气泡会被并在一条里 ——
                // 这就是「App 能连发多条、小窗却挤成一段」的根。
                val payload = JSONObject()
                    .put("text", text)
                    .put("voice", false)
                    .put("wait", 0)
                conn.outputStream.use {
                    it.write(payload.toString().toByteArray(Charsets.UTF_8))
                }
                val code = conn.responseCode
                val stream = if (code in 200..299) conn.inputStream else conn.errorStream
                val body = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
                if (code !in 200..299) {
                    replyFromChat("后端回了 HTTP $code，看看电脑上的 serve.py 还开着没。")
                    return@execute
                }
                val obj = JSONObject(body)
                if (obj.optString("status") == "error") {
                    replyFromChat(obj.optString("message", "她这次没接住这句。"))
                    return@execute
                }
                // 送进去了就放开输入框，跟她连发几条的手感一致
                mainHandler.post {
                    setChatBusy(false)
                    startChatPoll(base)
                }
            } catch (t: Throwable) {
                replyFromChat(
                    "连不上电脑了（${t.javaClass.simpleName}）。" +
                        NetInfo.describe(this, ServerFinder.hostOf(ServerFinder.cached(this)))
                )
            } finally {
                runCatching { conn?.disconnect() }
            }
        }
    }

    private fun replyFromChat(text: String) {
        mainHandler.post {
            // 2026-11-23 鑫鑫反馈：在弹窗发消息，回复却糊到球左上角。
            // 展开态列表看得见 → 只进列表；迷你态列表是收起的，写进去等于没写 → 冒泡。
            if (chatPanel != null) {
                if (text.isNotBlank()) appendChat("her", text)
                if (panelExpanded) {
                    setChatBusy(false)
                    return@post
                }
            }
            if (text.isNotBlank()) showReplyBubble(text, priority = true)
            setChatBusy(false)
        }
    }

    // ==================== 一起看（只读，不回复） ====================

    private fun toggleLiveWatch() {
        if (liveWatch) stopLiveWatch() else startLiveWatch()
    }

    private fun fmtElapsed(ms: Long): String {
        val total = (ms / 1000).coerceAtLeast(0L)
        val h = total / 3600
        val m = (total % 3600) / 60
        val s = total % 60
        return if (h > 0) String.format("%d:%02d:%02d", h, m, s)
        else String.format("%02d:%02d", m, s)
    }

    private fun registerLiveToggle(v: TextView) {
        if (!liveToggles.contains(v)) liveToggles.add(v)
    }

    private fun updateLiveChip() {
        mainHandler.removeCallbacks(liveTimerRun)
        if (liveToggles.isEmpty()) return
        val timer = if (liveWatch) "■ 停 " + fmtElapsed(SystemClock.elapsedRealtime() - liveStartAt) else "▶ 一起看"
        for (chip in liveToggles) {
            // 开着的时候按钮就是"计时 + 停止"：长时间连着看也不至于忘了在录屏
            chip.text = timer
            if (liveWatch) {
                chip.setTextColor(Color.WHITE)
                chip.background = rounded(Color.parseColor("#4F7FD6"), dp(12))
            } else {
                chip.setTextColor(Color.parseColor("#4F7FD6"))
                chip.background = rounded(Color.parseColor("#EEF3FB"), dp(12))
            }
        }
        if (liveWatch) mainHandler.postDelayed(liveTimerRun, 1000L)
    }

    private val liveTimerRun = object : Runnable {
        override fun run() {
            if (!liveWatch) return
            val text = "■ 停 " + fmtElapsed(SystemClock.elapsedRealtime() - liveStartAt)
            for (chip in liveToggles) chip.text = text
            mainHandler.postDelayed(this, 1000L)
        }
    }

    private fun startLiveWatch() {
        if (BillBridge.sensitive) return
        if (phase != Phase.IDLE) return          // 正在识图就别抢投影
        liveWatch = true
        liveStartAt = SystemClock.elapsedRealtime()
        liveAskedPermission = false
        updateLiveChip()
        // 立刻先把计时画上，别等第一次 tick 才显示
        if (projection == null) {
            liveAskedPermission = true
            projectionForLive = true
            requestProjection()
        } else {
            mainHandler.postDelayed(liveTickRun, 800L)
        }
        // 2026-11-23 鑫鑫：点了「一起看」别先弹一段说明挡屏幕 —— 按钮自己会变
        // 「■ 停 计时」，看得见在跑。她真有话时才冒，安静的时候就什么都别出现。
    }

    private fun stopLiveWatch() {
        mainHandler.removeCallbacks(liveTimerRun)
        if (!liveWatch) {
            updateLiveChip()
            return
        }
        val watched = SystemClock.elapsedRealtime() - liveStartAt
        liveWatch = false
        projectionForLive = false
        mainHandler.removeCallbacks(liveTickRun)
        liveBusy = false
        updateLiveChip()
        if (chatPanel != null && panelExpanded) {
            appendChat("live", "不看了（这次连着看了 ${fmtElapsed(watched)}）。")
        } else {
            showSpeech("不看了，这次连着看了 ${fmtElapsed(watched)}。", 8)
        }
    }

    private fun liveTick() {
        if (BillBridge.sensitive) {
            stopLiveWatch()
            return
        }
        if (!liveWatch) return
        if (phase != Phase.IDLE || liveBusy) return
        val p = projection
        if (p == null) {
            // 授权被系统撤了（比如切过别的截屏）：再要一次
            if (!liveAskedPermission) {
                liveAskedPermission = true
                projectionForLive = true
                requestProjection()
            }
            return
        }
        touchSessionIdle()      // 一直看就一直接着会话，别 90 秒后被收掉
        liveCapture(p)
    }

    /** 抓一帧就走：不藏球、不关窗，纯粹拍下来给后端看。 */
    private fun liveCapture(active: MediaProjection) {
        if (BillBridge.sensitive) return
        liveBusy = true
        val screen = realScreenSize()
        val longest = max(screen.x, screen.y)
        val ratio = if (longest > MAX_SIDE) MAX_SIDE.toFloat() / longest else 1f
        val width = (screen.x * ratio).toInt().coerceAtLeast(1)
        val height = (screen.y * ratio).toInt().coerceAtLeast(1)
        val dpi = (resources.displayMetrics.densityDpi * ratio).toInt().coerceAtLeast(1)
        try {
            val reader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2)
            liveReader = reader
            val thread = capThread ?: HandlerThread("shihai-capture").also {
                it.start()
                capThread = it
                capHandler = Handler(it.looper)
            }
            val handler = capHandler ?: Handler(thread.looper)
            reader.setOnImageAvailableListener({ r ->
                val image: Image? = try {
                    r.acquireLatestImage()
                } catch (_: Throwable) {
                    null
                }
                if (image == null) return@setOnImageAvailableListener
                val jpeg = try {
                    imageToBitmap(image).let { bmp ->
                        val bytes = ByteArrayOutputStream().use { out ->
                            bmp.compress(Bitmap.CompressFormat.JPEG, 76, out)
                            out.toByteArray()
                        }
                        bmp.recycle()
                        bytes
                    }
                } catch (t: Throwable) {
                    Log.w(TAG, "一起看：帧转码失败", t)
                    null
                } finally {
                    runCatching { image.close() }
                }
                runCatching { r.close() }
                releaseLiveCapture()
                mainHandler.post {
                    liveBusy = false
                    if (liveWatch && jpeg != null) sendLiveFrame(jpeg)
                }
            }, handler)
            virtualDisplay = active.createVirtualDisplay(
                "shihai-live",
                width, height, dpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                reader.surface, null, handler
            )
            mainHandler.postDelayed({
                if (liveBusy) {
                    releaseLiveCapture()
                    liveBusy = false
                }
            }, FRAME_TIMEOUT_MS)
        } catch (t: Throwable) {
            releaseLiveCapture()
            liveBusy = false
            Log.w(TAG, "一起看：建虚拟屏失败", t)
        }
    }

    private fun releaseLiveCapture() {
        runCatching { virtualDisplay?.release() }
        virtualDisplay = null
        runCatching { liveReader?.close() }
        liveReader = null
    }

    /** 一帧给后端，只要一句描述；跟上一帧几乎一样就不往列表里写。 */
    private fun sendLiveFrame(jpeg: ByteArray) {
        if (BillBridge.sensitive) return
        netExecutor.execute {
            var conn: HttpURLConnection? = null
            try {
                var base = ServerFinder.cached(this)
                if (base.isEmpty()) base = ServerFinder.resolve(this)
                if (base.isEmpty()) return@execute
                conn = (URL("$base/api/vision").openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 5000
                    readTimeout = 70_000
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json; charset=utf-8")
                }
                val body = JSONObject()
                    .put("image", Base64.encodeToString(jpeg, Base64.NO_WRAP))
                    .put("live", true)
                    .put("prompt", "")
                conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
                if (conn.responseCode !in 200..299) return@execute
                val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                val obj = runCatching { JSONObject(text) }.getOrNull() ?: return@execute
                if (obj.optString("status") != "ok") return@execute
                // 时机交给服务端判断：她说才冒（say=true）；她选"不说"这一帧就安静过去。
                // who=her 用正常气泡，是她的口气；who=live 才是机器旁白（她那条没生成出来时兜底）。
                val say = if (obj.has("say")) obj.optBoolean("say")
                else (if (obj.has("seg_new")) obj.optBoolean("seg_new") else !obj.optBoolean("same"))
                if (!say) return@execute
                val desc = obj.optString("reply").trim()
                if (desc.isEmpty()) return@execute
                if (obj.optString("model").startsWith("local-fail")) return@execute
                val who = if (obj.optString("who") == "her") "her" else "live"
                mainHandler.post {
                    if (!liveWatch) return@post
                    if (chatPanel != null && panelExpanded) {
                        appendChat(who, desc)
                    } else {
                        // 2026-11-23 鑫鑫说「一起看可以插话」：收起态以前把这条
                        // 直接丢了，所以她只在展开的历史里说话。现在球边也冒一句。
                        // 一起看的气泡只停 5 秒（也能按 × 手动收），
                        // 不然一句句压在屏幕上挡视频。
                        showReplyBubble(desc, seconds = 5)
                    }
                }
            } catch (_: Throwable) {
                // 这帧没看成就算了，7 秒后又有一帧
            } finally {
                runCatching { conn?.disconnect() }
            }
        }
    }

    /**
     * 从球的一角冒一句话：文字气泡，底下带「读 / 唱 / ×」，长短决定停留时间。
     *
     * 迷你态她连发几条时，上一条还在就排进队列，等它自己收了再冒下一条 ——
     * 原来后一条直接顶掉前一条，前面那句等于没发出来。
     */
    private fun showReplyBubble(text: String, priority: Boolean = false, seconds: Int? = null) {
        val body = text.trim()
        if (body.isEmpty()) return
        if (priority) {
            // 2026-11-23 鑫鑫反馈：一起看开着时旁白一句接一句排队，她回他的话排到队尾，
            // 半天冒不出来，看着像「必须拉开窗才看得到回复」。真正回话的这条直接插队。
            // 但插队别硬掐他正在读的那句（他说「发太快来不及看」）：上一句还剩 3 秒以上，
            // 就把回复塞到队头，等这一句读完立刻冒，不抢走。
            val left = speechUntil - System.currentTimeMillis()
            if (speech != null && left > 3_000L) {
                speechQueue.addFirst(body)
                while (speechQueue.size > 4) speechQueue.removeLast()
                return
            }
            speechQueue.clear()
            removeSpeech()
        } else if (speech != null) {
            speechQueue.addLast(body)
            while (speechQueue.size > 4) speechQueue.removeFirst()   // 堵太多就别全攒着
            return
        }
        showSpeech(body, seconds ?: bubbleSeconds(body))
    }

    /**
     * 一句气泡停多久：按字数读，慢一点。以前 5 秒读长句，鑫鑫说「发太快来不及看」。
     * 20 字以下 12 秒，往后每 5 个字加 1 秒，最多 30 秒；手动 × 随时能关。
     */
    private fun bubbleSeconds(text: String): Int = (12 + text.length / 5).coerceIn(12, 30)

    private fun openChat() {
        if (card != null) removeCardInternal(cancelPending = true)
        try {
            startActivity(
                Intent(this, MainActivity::class.java).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                    putExtra(MainActivity.EXTRA_OPEN_CHAT, true)
                }
            )
        } catch (t: Throwable) {
            Log.w(TAG, "打不开聊天页", t)
        }
    }

    private fun openSettings() {
        try {
            startActivity(
                Intent(this, MainActivity::class.java).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                    putExtra(MainActivity.EXTRA_OPEN_SETTINGS, true)
                }
            )
        } catch (t: Throwable) {
            Log.w(TAG, "打不开设置页", t)
        }
    }

    // ==================== 球旁气泡（她主动说话的地方） ====================

    private var speech: View? = null
    private var speechParams: WindowManager.LayoutParams? = null
    /** 迷你态连着来好几条时的排队：一条一条冒，不互相顶掉。 */
    private val speechQueue = ArrayDeque<String>()
    private var speechHide: Runnable? = null
    /** 这句气泡到什么时候收，用来判断新来的回复要不要让一让。 */
    private var speechUntil: Long = 0L
    private var player: android.media.MediaPlayer? = null

    private fun chip(label: String, onClick: () -> Unit): TextView =
        TextView(this).apply {
            text = label
            textSize = 11f
            setTextColor(Color.parseColor("#4F7FD6"))
            setPadding(dp(10), dp(4), dp(10), dp(4))
            background = rounded(Color.parseColor("#EDF3FE"), dp(12),
                                 Color.parseColor("#D8E4F8"), dp(1))
            setOnClickListener { onClick() }
        }

    /**
     * 在她旁边冒一段话：圆角气泡 + 「读/唱/×」三颗小胶囊。
     * 早报、课表、快递、评论汇报、主动开口都从这里出，不再只靠系统通知。
     */
    private fun showSpeech(text: String, seconds: Int = 16) {
        val body = text.trim()
        if (body.isEmpty() || bubble == null) {
            if (body.isNotEmpty()) notifyAlert("识海", body)
            return
        }
        removeSpeech()
        nodBall()   // 她要说话：球先弹一下，别让人分不清是新提醒还是旧气泡
        val bodyView = TextView(this).apply {
            this.text = body
            textSize = 13.5f
            setLineSpacing(dp(3).toFloat(), 1f)
            setTextColor(Color.parseColor("#1D2A3A"))
            maxLines = 9
            ellipsize = TextUtils.TruncateAt.END
            maxWidth = dp(248)
            setPadding(dp(2), dp(2), dp(2), dp(2))
        }
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.END
        }
        // 2026-11-23 鑫鑫：气泡底下原来有「读 / 唱」两颗胶囊，太鸡肋（她说话本来就是
        // 文字，想听语音去 App 里点），只留一颗「×」手动收气泡。
        row.addView(chip("×") { removeSpeech() }, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { setMargins(dp(6), 0, 0, 0) })
        // 气泡本体：白底往上淡出一点冰蓝、1dp 冷色描边、圆角 20，阴影抬到 12。
        // 原来那版是纯浅灰蓝、无描边，贴在系统桌面壁上糊成一团。
        val bubbleBg = GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = dp(20).toFloat()
            colors = intArrayOf(
                Color.parseColor("#FFFFFF"),
                Color.parseColor("#FFFFFF"),
                Color.parseColor("#EDF3FF")
            )
            orientation = GradientDrawable.Orientation.TOP_BOTTOM
            setStroke(dp(1), Color.parseColor("#C2D6F6"))
        }
        val divider = View(this).apply {
            background = rounded(Color.parseColor("#E4ECFA"), dp(1))
        }
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = bubbleBg
            elevation = dp(12).toFloat()
            setPadding(dp(13), dp(10), dp(13), dp(8))
            addView(bodyView)
            addView(divider, LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(1)
            ).apply { topMargin = dp(6) })
            addView(row, LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(5) })
            setOnClickListener { removeSpeech(); openChatPanel() }
        }
        val params = WindowManager.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT
        ).apply { gravity = Gravity.TOP or Gravity.START }
        try {
            wm.addView(root, params)
        } catch (t: Throwable) {
            Log.w(TAG, "气泡加不上，退回系统通知", t)
            notifyAlert("识海", body)
            return
        }
        speech = root
        speechParams = params
        root.post { positionSpeech() }
        speechUntil = System.currentTimeMillis() + seconds * 1000L
        speechHide = Runnable { removeSpeech() }.also {
            mainHandler.postDelayed(it, seconds * 1000L)
        }
    }

    /**
     * 给一块 w×h 的面板找个位置，**保证不压住球**（2026-11-23 鑫鑫要求）。
     *
     * 以前气泡是「底边压在球顶边上、横向再咬进去 12dp」，看着就是从球里长出来的，
     * 但确实遮了球一张脸。现在按 上→下→右→左 依次找第一个放得下的位置，
     * 与球留 gap 的空隙；四边都挤的时候退到屏幕最上沿，至少不和球同一块地方。
     */
    private fun placeAvoidingBall(w: Int, h: Int, marginX: Int = dp(6)): Point {
        val screen = realScreenSize()
        val bp = bubbleParams
        val ballW = bubble?.width?.takeIf { it > 0 } ?: dp(60)
        val ballH = bubble?.height?.takeIf { it > 0 } ?: dp(60)
        val bx = bp?.x ?: (screen.x - ballW - dp(6))
        val by = bp?.y ?: (screen.y / 3)
        val gap = dp(10)
        val safeTop = dp(36)
        val safeBottom = dp(40)
        val clampX: (Int) -> Int = { it.coerceIn(marginX, max(marginX, screen.x - w - marginX)) }
        val clampY: (Int) -> Int = { it.coerceIn(safeTop, max(safeTop, screen.y - h - safeBottom)) }
        val centered = bx + ballW / 2 - w / 2
        val aboveY = by - gap - h
        val belowY = by + ballH + gap
        val sideY = clampY(by + ballH / 2 - h / 2)
        val canAbove = aboveY >= safeTop
        val canBelow = by + ballH + gap + h <= screen.y - safeBottom
        val canRight = bx + ballW + gap + w <= screen.x - marginX
        val canLeft = bx - gap - w >= marginX
        // 2026-11-23：优先放球下方，其次右侧，再才上方/左方。
        // 原来「先上后下」，气泡总是从球左上角冒出来，贴着状态栏，看着像掉在天上。
        return when {
            canBelow -> Point(clampX(centered), belowY)
            canRight -> Point(bx + ballW + gap, sideY)
            canAbove -> Point(clampX(centered), aboveY)
            canLeft -> Point(bx - gap - w, sideY)
            else -> Point(clampX(centered), safeTop)
        }
    }

    /**
     * 气泡挂在球的左上/右上角（2026-11-23 鑫鑫定的样子）：
     * 优先「球左上方」，左边放不下就「球右上方」，气泡底边压在球顶上面一点，
     * 横向咬进球 14dp，看着就是从球肩上冒出来的。球贴着屏幕顶端才退到下方。
     */
    private fun placeAtBallCorner(w: Int, h: Int): Point {
        val screen = realScreenSize()
        val bp = bubbleParams
        val ballW = bubble?.width?.takeIf { it > 0 } ?: dp(60)
        val ballH = bubble?.height?.takeIf { it > 0 } ?: dp(60)
        val bx = bp?.x ?: (screen.x - ballW - dp(6))
        val by = bp?.y ?: (screen.y / 3)
        val m = dp(6)
        val gap = dp(8)
        val bite = dp(14)
        val clampX: (Int) -> Int = { it.coerceIn(m, max(m, screen.x - w - m)) }
        val upY = by - gap - h
        val leftX = bx + bite - w              // 右边缘咬进球左肩
        val rightX = bx + ballW - bite         // 左边缘咬进球右肩
        if (upY >= dp(36)) {
            val x = when {
                leftX >= m -> leftX
                rightX + w <= screen.x - m -> rightX
                else -> bx + ballW / 2 - w / 2
            }
            return Point(clampX(x), upY)
        }
        // 球在屏幕最上头：挂到球的右边或左边，纵向跟球对齐
        val sideY = (by + ballH / 2 - h / 2).coerceIn(dp(36), max(dp(36), screen.y - h - dp(40)))
        val sideRight = bx + ballW + gap
        val sideLeft = bx - gap - w
        return when {
            sideRight + w <= screen.x - m -> Point(sideRight, sideY)
            sideLeft >= m -> Point(sideLeft, sideY)
            else -> Point(clampX(bx + ballW / 2 - w / 2), (by + ballH + gap)
                .coerceIn(dp(36), max(dp(36), screen.y - h - dp(40))))
        }
    }

    private fun positionSpeech() {
        val params = speechParams ?: return
        val view = speech ?: return
        val w = view.width.takeIf { it > 0 } ?: dp(200)
        val h = view.height.takeIf { it > 0 } ?: dp(90)
        val spot = placeAtBallCorner(w, h)
        params.x = spot.x
        params.y = spot.y
        runCatching { wm.updateViewLayout(view, params) }
    }

    private fun removeSpeech() {
        speechHide?.let { mainHandler.removeCallbacks(it) }
        speechHide = null
        speechUntil = 0L
        val view = speech ?: return
        speech = null
        speechParams = null
        runCatching { wm.removeView(view) }
        // 队列里还有就过一会儿接着冒，别让她连发的那几条只到一条
        val next = speechQueue.removeFirstOrNull()
        if (next != null) {
            mainHandler.postDelayed({ showSpeech(next, bubbleSeconds(next)) }, 700)
        }
    }

    /** 把这一句合成语音或直接唱出来：/api/voice/speak 与 /api/voice/sing。 */
    // ---- 连点两下弹出的两个功能按钮（2026-11-23 鑫鑫要的：识图 / 一起看） ----
    private var quick: View? = null
    private var quickParams: WindowManager.LayoutParams? = null
    private var quickHide: Runnable? = null

    private fun showQuickActions() {
        removeQuickActions()
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = rounded(
                Color.parseColor("#FBFDFF"), dp(18),
                Color.parseColor("#C9D9F6"), dp(1)
            )
            elevation = dp(12).toFloat()
        }
        root.addView(TextView(this).apply {
            text = "小满 · 要做什么"
            textSize = 11f
            setTextColor(Color.parseColor("#7C8AA5"))
            setPadding(dp(6), 0, dp(6), dp(2))
        })
        fun action(label: String, onClick: () -> Unit): TextView = TextView(this).apply {
            text = label
            textSize = 13f
            setTextColor(Color.parseColor("#2F4C8F"))
            setPadding(dp(12), dp(9), dp(12), dp(9))
            background = rounded(Color.parseColor("#EEF4FE"), dp(13))
            setOnClickListener { onClick() }
        }
        root.addView(action("识图 · 截一张给她看") {
            removeQuickActions()
            ballBounce()
            startCapture()
        }, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(6) })
        root.addView(action(if (liveWatch) "停止一起看" else "一起看 · 边看边插话") {
            removeQuickActions()
            toggleLiveWatch()
        }, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(6) })
        val params = WindowManager.LayoutParams(
            dp(206), ViewGroup.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT
        ).apply { gravity = Gravity.TOP or Gravity.START }
        if (runCatching { wm.addView(root, params) }.isFailure) return
        quick = root
        quickParams = params
        root.post { positionQuickActions() }
        // 12 秒没人点就自己收掉，别在屏上留一个孤零零的菜单
        quickHide = Runnable { removeQuickActions() }.also { mainHandler.postDelayed(it, 12_000L) }
    }

    private fun positionQuickActions() {
        val params = quickParams ?: return
        val view = quick ?: return
        val w = view.width.takeIf { it > 0 } ?: dp(206)
        val h = view.height.takeIf { it > 0 } ?: dp(130)
        val spot = placeAvoidingBall(w, h, dp(6))
        params.x = spot.x
        params.y = spot.y
        runCatching { wm.updateViewLayout(view, params) }
    }

    private fun removeQuickActions() {
        quickHide?.let { mainHandler.removeCallbacks(it) }
        quickHide = null
        val v = quick ?: return
        quick = null
        quickParams = null
        runCatching { wm.removeView(v) }
    }

    private fun playSpeech(text: String, sing: Boolean) {
        val body = text.trim()
        if (body.isEmpty()) return
        speechHide?.let { mainHandler.removeCallbacks(it) }
        netExecutor.execute {
            var conn: HttpURLConnection? = null
            try {
                var base = ServerFinder.cached(this)
                if (base.isEmpty()) base = ServerFinder.resolve(this)
                if (base.isEmpty()) return@execute
                val path = if (sing) "/api/voice/sing" else "/api/voice/speak"
                conn = (URL(base + path).openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 3000
                    readTimeout = 60000
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json; charset=utf-8")
                }
                val payload = JSONObject().put("text", body)
                conn.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
                val code = conn.responseCode
                val stream = if (code in 200..299) conn.inputStream else conn.errorStream
                val raw = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
                val obj = runCatching { JSONObject(raw) }.getOrNull() ?: return@execute
                if (obj.optString("status") != "ok") return@execute
                val b64 = obj.optString("audio")
                if (b64.isEmpty()) return@execute
                val bytes = Base64.decode(b64, Base64.DEFAULT)
                val file = java.io.File(cacheDir, "speech_${System.currentTimeMillis()}.wav")
                file.writeBytes(bytes)
                mainHandler.post { startPlayer(file) }
            } catch (_: Throwable) {
                // 合成不出来就算了，气泡里的字还在
            } finally {
                runCatching { conn?.disconnect() }
            }
        }
    }

    private fun startPlayer(file: java.io.File) {
        try {
            player?.release()
            player = android.media.MediaPlayer().apply {
                setDataSource(file.absolutePath)
                setOnCompletionListener { mp ->
                    runCatching { mp.release() }
                    if (player === mp) player = null
                    file.delete()
                }
                prepare()
                start()
            }
        } catch (t: Throwable) {
            Log.w(TAG, "语音播不出来", t)
        }
    }

    // ==================== 小工具 ====================

    private fun rounded(
        fill: Int, radius: Int, stroke: Int = 0, strokeWidth: Int = 0
    ): GradientDrawable = GradientDrawable().apply {
        shape = GradientDrawable.RECTANGLE
        cornerRadius = radius.toFloat()
        setColor(fill)
        if (stroke != 0 && strokeWidth > 0) setStroke(strokeWidth, stroke)
    }

    private fun realScreenSize(): Point =
        if (Build.VERSION.SDK_INT >= 30) {
            val bounds = wm.currentWindowMetrics.bounds
            Point(bounds.width(), bounds.height())
        } else {
            val point = Point()
            @Suppress("DEPRECATION")
            wm.defaultDisplay.getRealSize(point)
            point
        }

    private fun dp(value: Int): Int =
        (value * resources.displayMetrics.density).toInt()
}

/**
 * 找到电脑：保存的地址 → 上次成功的地址 → 同网段扫描（/api/ping）。
 *
 * 为什么要有这一层：电脑的局域网 IP 说变就变（换路由器、DHCP 重新分配），
 * 手机里写死一个 IP 的结果就是"昨天还好好的，今天连不上"。
 * 只要手机还跟电脑在同一个网段，扫一遍就能自己摸回去，并顺手把新地址存下。
 */
object ServerFinder {

    private const val PORT = 6191
    private const val TAG = "shihai-find"
    private const val PROBE_CONNECT_MS = 600
    private const val PROBE_READ_MS = 1000
    private const val SCAN_TIMEOUT_MS = 7_000L
    private const val SCAN_THREADS = 32

    private val SEG_SUFFIXES = listOf("/chat", "/chat.html", "/nebula", "/nebula.html", "/index.html")

    /** 任意输入 → http://host:port（缺端口补 6191，缺协议补 http）。 */
    fun normalize(raw: String): String {
        var v = (raw ?: "").trim()
        if (v.isEmpty()) return ""
        if (!v.contains("://")) v = "http://$v"
        v = v.replace(Regex("(?i)/+$"), "")
        for (seg in SEG_SUFFIXES) {
            if (v.endsWith(seg, ignoreCase = true)) {
                v = v.dropLast(seg.length)
                break
            }
        }
        v = v.replace(Regex("/+$"), "")
        val hostPort = runCatching {
            val uri = java.net.URI(v)
            val host = uri.host ?: return ""
            val scheme = uri.scheme ?: "http"
            val port = if (uri.port > 0) uri.port else PORT
            "$scheme://$host:$port"
        }.getOrElse { "" }
        return hostPort
    }

    fun hostOf(base: String): String {
        val clean = normalize(base)
        if (clean.isEmpty()) return "（空地址）"
        return clean.removePrefix("http://").removePrefix("https://")
    }

    fun saved(ctx: Context): String =
        normalize(ctx.getSharedPreferences(FloatingService.PREFS, Context.MODE_PRIVATE)
            .getString(FloatingService.KEY_ADDRESS, "") ?: "")

    private fun lastGood(ctx: Context): String =
        normalize(ctx.getSharedPreferences(FloatingService.PREFS, Context.MODE_PRIVATE)
            .getString(FloatingService.KEY_LAST_GOOD, "") ?: "")

    /** 不探测，只取当下最可能能用的地址（轮询表情这种小事别再去扫网段）。 */
    fun cached(ctx: Context): String =
        saved(ctx).ifEmpty { lastGood(ctx) }

    private fun saveLastGood(ctx: Context, base: String) {
        ctx.getSharedPreferences(FloatingService.PREFS, Context.MODE_PRIVATE)
            .edit().putString(FloatingService.KEY_LAST_GOOD, base).apply()
        // 自愈成功就把正式地址也更新掉，下次启动直接命中
        ctx.getSharedPreferences(FloatingService.PREFS, Context.MODE_PRIVATE)
            .edit().putString(FloatingService.KEY_ADDRESS, base).apply()
    }

    /** 打一次 /api/ping：能回 {"status":"ok","app":"shihai"} 或 {"msg":"pong"} 才算这台电脑。 */
    fun ping(base: String): Boolean {
        val clean = normalize(base)
        if (clean.isEmpty()) return false
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL("$clean/api/ping").openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = PROBE_CONNECT_MS
                readTimeout = PROBE_READ_MS
                setRequestProperty("Accept", "application/json")
            }
            if (conn.responseCode != 200) return false
            val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            // 新服务回 {"status":"ok","app":"shihai"}；老的只回 {"code":0,"msg":"pong"}，
            // 两种都认，免得旧包换新包时互相看不见。
            val obj = JSONObject(text)
            (obj.optString("app") == "shihai" && obj.optString("status") == "ok") ||
                (obj.optInt("code", -1) == 0 && obj.optString("msg") == "pong")
        } catch (_: Throwable) {
            false
        } finally {
            runCatching { conn?.disconnect() }
        }
    }

    /**
     * 返回一个能通的 base；找不到返回空串。
     * onStep 只用来给卡片显示"正在试哪个"，不会阻塞。
     */
    fun resolve(ctx: Context, onStep: (String) -> Unit = {}): String {
        val first = listOfNotNull(
            saved(ctx).takeIf { it.isNotEmpty() },
            lastGood(ctx).takeIf { it.isNotEmpty() }
        ).distinct()
        for (base in first) {
            onStep(hostOf(base))
            if (ping(base)) {
                saveLastGood(ctx, base)
                return base
            }
        }
        // 前两个都不通，扫同网段：优先本地 /24，其次保存地址所在的 /24
        // 手机走移动数据时根本进不了局域网，扫 254 台纯属白等 7 秒，直接放弃
        val kindNow = NetInfo.kind(ctx)
        if (kindNow == "移动数据" || kindNow == "没有网络" || kindNow == "网络未知") return ""
        val candidateBases = scanTargets(ctx, first)
        if (candidateBases.isEmpty()) return ""
        onStep("扫同网段 ${candidateBases.size} 台")
        val hit = AtomicReference<String>()
        val pool = Executors.newFixedThreadPool(SCAN_THREADS)
        val deadline = SystemClock.uptimeMillis() + SCAN_TIMEOUT_MS
        try {
            for (base in candidateBases) {
                pool.execute {
                    if (hit.get() != null) return@execute
                    if (SystemClock.uptimeMillis() > deadline) return@execute
                    if (ping(base)) hit.compareAndSet(null, base)
                }
            }
            pool.shutdown()
            pool.awaitTermination(SCAN_TIMEOUT_MS, TimeUnit.MILLISECONDS)
        } catch (t: Throwable) {
            Log.w(TAG, "网段扫描失败", t)
        } finally {
            runCatching { pool.shutdownNow() }
        }
        val found = hit.get() ?: return ""
        saveLastGood(ctx, found)
        return found
    }

    /** 生成要扫的地址：本机 /24 + 保存地址的 /24，跳过自己。 */
    private fun scanTargets(ctx: Context, known: List<String>): List<String> {
        val prefixes = mutableListOf<String>()
        NetInfo.localIpv4()?.let { ip ->
            ip.substringBeforeLast('.').let { if (it.count { c -> c == '.' } == 2) prefixes.add(it) }
        }
        for (base in known) {
            val host = hostOf(base).substringBefore(':')
            if (host.count { it == '.' } == 3) {
                host.substringBeforeLast('.').let { if (it !in prefixes) prefixes.add(it) }
            }
        }
        if (prefixes.isEmpty()) return emptyList()
        val self = NetInfo.localIpv4()
        val out = ArrayList<String>(prefixes.size * 254)
        for (p in prefixes) {
            for (i in 1..254) {
                val ip = "$p.$i"
                if (ip == self) continue
                out.add("http://$ip:$PORT")
            }
        }
        return out
    }
}

/** 网络现状诊断：失败时卡片上要能说清"你现在到底在什么网里"。 */
object NetInfo {

    fun kind(ctx: Context): String {
        return try {
            val cm = ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
            val caps = cm.getNetworkCapabilities(cm.activeNetwork)
            when {
                caps == null -> "没有网络"
                caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "Wi-Fi"
                caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "移动数据"
                caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "有线网络"
                else -> "其他网络"
            }
        } catch (_: Throwable) {
            "网络未知"
        }
    }

    fun localIpv4(): String? {
        return try {
            val all = Collections.list(NetworkInterface.getNetworkInterfaces())
            var fallback: String? = null
            for (nif in all) {
                if (!nif.isUp || nif.isLoopback) continue
                for (addr in Collections.list(nif.inetAddresses)) {
                    val ip = addr as? Inet4Address ?: continue
                    if (ip.isLoopbackAddress) continue
                    val text = ip.hostAddress ?: continue
                    if (text.startsWith("192.168.") || text.startsWith("10.")) return text
                    if (fallback == null && !text.startsWith("169.254.")) fallback = text
                }
            }
            fallback
        } catch (_: Throwable) {
            null
        }
    }

    /** 一句话诊断：当前网络类型 + 本机 IP + 跟目标是否同段。 */
    fun describe(ctx: Context, targetHostPort: String): String {
        val kind = kind(ctx)
        val mine = localIpv4() ?: "未取到"
        val host = targetHostPort.substringBefore(':')
        val same = if (host.count { it == '.' } == 3 && mine.count { it == '.' } == 3) {
            host.substringBeforeLast('.') == mine.substringBeforeLast('.')
        } else null
        val verdict = when {
            kind == "移动数据" -> "手机走的是移动数据，进不了家里的局域网，先连上和电脑同一个 Wi-Fi。"
            same == true -> "手机和电脑在同一个网段，问题多半在电脑的 serve.py 没开或被防火墙挡住。"
            same == false -> "手机和电脑不在同一个网段（$mine ↔ $host），检查是不是连了别的路由器或热点。"
            else -> "先确认手机和电脑连的是同一个路由器。"
        }
        return "当前网络：$kind，本机 IP：$mine。$verdict"
    }
}
