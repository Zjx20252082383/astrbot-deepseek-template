package com.example.shihai_client

import android.app.Activity
import android.content.Intent
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel
import java.io.ByteArrayOutputStream
import java.io.File
import java.security.KeyStore
import javax.crypto.KeyGenerator
import javax.crypto.Mac

/** 只读取本次系统选取的文件，无持久 URI 权限，不经聊天和头像缓存。 */
class BillBridge(private val activity: Activity, messenger: BinaryMessenger) {
    private var depth = 0
    private var alreadySecure = false
    private var pending: MethodChannel.Result? = null

    init {
        MethodChannel(messenger, "shihai/zhizhang").setMethodCallHandler { call, result ->
            when (call.method) {
                "select" -> select(result)
                "storage" -> background(result) { storage() }
                "protect" -> {
                    val flag = android.view.WindowManager.LayoutParams.FLAG_SECURE
                    if (call.arguments == true) {
                        if (depth++ == 0) {
                            alreadySecure = (activity.window.attributes.flags and flag) != 0
                            sensitive = true
                            activity.window.addFlags(flag)
                        }
                    } else if (depth > 0 && --depth == 0) {
                        if (!alreadySecure) activity.window.clearFlags(flag)
                        sensitive = false
                    }
                    result.success(null)
                }
                else -> result.notImplemented()
            }
        }
    }

    private fun select(result: MethodChannel.Result) {
        if (pending != null) {
            result.error("busy", "正在选择文件", null)
            return
        }
        val picker = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "*/*"
        }
        pending = result
        try {
            activity.startActivityForResult(picker, REQUEST)
        } catch (_: Exception) {
            pending = null
            result.error("picker", "无法打开文件选择器", null)
        }
    }

    fun onResult(code: Int, intent: Intent?) {
        val result = pending ?: return
        pending = null
        val uri = intent?.data
        if (code != Activity.RESULT_OK || uri == null) {
            result.success(null)
            return
        }
        background(result) {
            require(uri.scheme == "content")
            val output = ByteArrayOutputStream()
            requireNotNull(activity.contentResolver.openInputStream(uri)).use { input ->
                val buffer = ByteArray(16384)
                while (true) {
                    val n = input.read(buffer)
                    if (n < 0) break
                    require(output.size() + n <= 8 * 1024 * 1024)
                    output.write(buffer, 0, n)
                }
            }
            output.toByteArray()
        }
    }

    private fun background(result: MethodChannel.Result, operation: () -> Any) {
        Thread {
            try {
                val value = operation()
                activity.runOnUiThread { result.success(value) }
            } catch (_: Exception) {
                activity.runOnUiThread {
                    result.error("local", "本机读取失败，请检查文件大小、权限和设备密钥", null)
                }
            }
        }.start()
    }

    companion object {
        @Volatile var sensitive = false
            private set
        const val REQUEST = 13
        private const val ALIAS = "shihai.zhizhang.master.v1"

        // 主密钥不离开 Android Keystore。为本机账本派生独立的数据密钥。
        @Synchronized
        private fun deriveKey(file: File): ByteArray {
            val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            if (!store.containsAlias(ALIAS)) {
                check(!file.exists())
                KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_HMAC_SHA256, "AndroidKeyStore").apply {
                    init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
                        .setDigests(KeyProperties.DIGEST_SHA256).build())
                    generateKey()
                }
            }
            val mac = Mac.getInstance("HmacSHA256")
            mac.init(store.getKey(ALIAS, null))
            return mac.doFinal("shihai/zhizhang/local/v1".toByteArray())
        }
    }

    private fun storage(): Map<String, Any> {
        val file = File(activity.noBackupFilesDir, "zhizhang.db")
        return mapOf("path" to file.absolutePath, "key" to deriveKey(file))
    }
}
