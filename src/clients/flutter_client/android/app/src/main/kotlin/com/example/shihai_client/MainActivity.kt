package com.example.shihai_client

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private lateinit var bills: BillBridge
    private var pendingOpenChat = false
    private var pendingOpenSettings = false
    private var channel: MethodChannel? = null
    // 选头像用：系统图库选一张 → 拷到 cacheDir → 把路径回给 Dart
    private var pickResult: MethodChannel.Result? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        pendingOpenChat = intent?.getBooleanExtra(EXTRA_OPEN_CHAT, false) == true
        pendingOpenSettings = intent?.getBooleanExtra(EXTRA_OPEN_SETTINGS, false) == true
        // 聊天页要按住说话，先把麦克风权限要到手；用户点拒绝就保持静音，不影响聊天。
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) {
            ActivityCompat.requestPermissions(
                this,
                arrayOf(Manifest.permission.RECORD_AUDIO),
                REQ_RECORD_AUDIO
            )
        }
        // 快递短信要转给 serve.py 才能提醒，RECEIVE_SMS 是运行时权限，得当面要。
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECEIVE_SMS)
            != PackageManager.PERMISSION_GRANTED
        ) {
            ActivityCompat.requestPermissions(
                this,
                arrayOf(Manifest.permission.RECEIVE_SMS, Manifest.permission.READ_SMS),
                REQ_RECEIVE_SMS
            )
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (intent.getBooleanExtra(EXTRA_OPEN_CHAT, false)) {
            pendingOpenChat = true
            channel?.invokeMethod("openChatRequested", null)
        }
        if (intent.getBooleanExtra(EXTRA_OPEN_SETTINGS, false)) {
            pendingOpenSettings = true
            channel?.invokeMethod("openSettingsRequested", null)
        }
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        bills = BillBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        // 聊天页的录音/放音：AudioRecord 写 wav、MediaPlayer 放她的语音条。
        VoiceBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        val bridge = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL)
        channel = bridge
        bridge.setMethodCallHandler { call, result ->
            when (call.method) {
                "status" -> result.success(
                    mapOf(
                        "overlay" to Settings.canDrawOverlays(this),
                        "running" to FloatingService.isRunning,
                        "address" to FloatingService.savedAddress(this)
                    )
                )
                "requestOverlay" -> {
                    result.success(
                        try {
                            startActivity(
                                Intent(
                                    Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                                    Uri.parse("package:$packageName")
                                )
                            )
                            true
                        } catch (_: Throwable) {
                            false
                        }
                    )
                }
                "requestNotifications" -> {
                    if (Build.VERSION.SDK_INT >= 33 &&
                        ContextCompat.checkSelfPermission(
                            this, Manifest.permission.POST_NOTIFICATIONS
                        ) != PackageManager.PERMISSION_GRANTED
                    ) {
                        ActivityCompat.requestPermissions(
                            this,
                            arrayOf(Manifest.permission.POST_NOTIFICATIONS),
                            REQ_NOTIFY
                        )
                    }
                    result.success(true)
                }
                "startFloating" -> {
                    val address = FloatingService.normalizeBase(
                        call.argument<String>("address") ?: ""
                    )
                    if (!Settings.canDrawOverlays(this)) {
                        result.success(false)
                        return@setMethodCallHandler
                    }
                    FloatingService.saveAddress(this, address)
                    val intent = Intent(this, FloatingService::class.java).apply {
                        action = FloatingService.ACTION_START
                        putExtra(FloatingService.EXTRA_ADDRESS, address)
                    }
                    ContextCompat.startForegroundService(this, intent)
                    result.success(true)
                }
                "stopFloating" -> {
                    stopService(Intent(this, FloatingService::class.java))
                    result.success(true)
                }
                "setExpression" -> {
                    // 聊天页回包里的 expr 和她挑的 mood 是同一个值；
                    // 桌面上那张脸、这颗球、卡片头像都吃它，才不会各挑一个。
                    val expr = call.argument<String>("expr") ?: ""
                    FloatingService.saveExpression(this, expr)
                    FloatingService.pushExpression(expr)
                    result.success(true)
                }
                "consumeOpenChat" -> {
                    val open = pendingOpenChat
                    pendingOpenChat = false
                    result.success(open)
                }
                "consumeOpenSettings" -> {
                    val open = pendingOpenSettings
                    pendingOpenSettings = false
                    result.success(open)
                }
                else -> result.notImplemented()
            }
        }

        // 头像换图：ACTION_GET_CONTENT 打开系统图库，选完把图落到 cacheDir 再回路径。
        // 不引 image_picker，省得再动 Gradle 依赖。
        val picker = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, PICKER_CHANNEL)
        picker.setMethodCallHandler { call, result ->
            if (call.method != "pickImage") {
                result.notImplemented()
                return@setMethodCallHandler
            }
            if (pickResult != null) {
                result.error("busy", "上一张还没选完", null)
                return@setMethodCallHandler
            }
            pickResult = result
            try {
                val intent = Intent(Intent.ACTION_GET_CONTENT).apply {
                    type = "image/*"
                    addCategory(Intent.CATEGORY_OPENABLE)
                }
                startActivityForResult(Intent.createChooser(intent, "选一张图"), REQ_PICK_IMAGE)
            } catch (e: Throwable) {
                pickResult = null
                result.error("no_picker", e.message, null)
            }
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == BillBridge.REQUEST) {
            bills.onResult(resultCode, data)
            return
        }
        if (requestCode != REQ_PICK_IMAGE) {
            super.onActivityResult(requestCode, resultCode, data)
            return
        }
        val result = pickResult
        pickResult = null
        if (result == null) return
        val uri = data?.data
        if (resultCode != RESULT_OK || uri == null) {
            result.success(null)
            return
        }
        try {
            val mime = contentResolver.getType(uri) ?: "image/jpeg"
            val ext = when {
                mime.contains("png") -> "png"
                mime.contains("webp") -> "webp"
                else -> "jpg"
            }
            val bytes = contentResolver.openInputStream(uri)?.use { it.readBytes() }
            if (bytes == null || bytes.isEmpty()) {
                result.error("empty", "这张图读出来是空的", null)
                return
            }
            val file = java.io.File(cacheDir, "avatar_${System.currentTimeMillis()}.$ext")
            file.writeBytes(bytes)
            result.success(file.absolutePath)
        } catch (e: Throwable) {
            result.error("read_fail", e.message, null)
        }
    }

    companion object {
        const val EXTRA_OPEN_CHAT = "shihai_open_chat"
        const val EXTRA_OPEN_SETTINGS = "shihai_open_settings"
        private const val CHANNEL = "shihai/floating"
        private const val PICKER_CHANNEL = "shihai/picker"
        private const val REQ_RECORD_AUDIO = 10
        private const val REQ_NOTIFY = 11
        private const val REQ_PICK_IMAGE = 12
        private const val REQ_RECEIVE_SMS = 13
    }
}
