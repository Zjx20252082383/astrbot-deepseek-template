package com.example.shihai_client

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.media.projection.MediaProjectionManager
import android.os.Bundle
import android.util.Log

/**
 * 透明中转页：只做一件事——弹系统截屏授权框，把结果交给 FloatingService。
 *
 * 它不进任务栈、不保持状态，完成或被打断都立刻 finish。
 * 两个细节是为了不留下"卡在授权里"的悬浮球：
 *   - 同一时间只允许一个授权页，连点悬浮球不会叠出两个系统弹窗；
 *   - 没拿到结果就被销毁（用户按返回/系统回收）时，主动回调一次"取消"，
 *     让服务把状态机放回 IDLE，而不是永远等在那里。
 */
class ScreenCaptureActivity : Activity() {

    private var delivered = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (inFlight) {
            // 已经有一个授权框在等结果了，这一个直接让位
            finish()
            overridePendingTransition(0, 0)
            return
        }
        inFlight = true
        val manager = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        try {
            @Suppress("DEPRECATION")
            startActivityForResult(manager.createScreenCaptureIntent(), REQ_CAPTURE)
        } catch (t: Throwable) {
            Log.w(TAG, "截屏授权框打不开", t)
            deliver(RESULT_CANCELED, null)
            finish()
        }
    }

    @Deprecated("Activity Result API 之外的旧路径；这里只跟系统授权框打交道")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != REQ_CAPTURE) return
        deliver(resultCode, data)
        finish()
        overridePendingTransition(0, 0)
    }

    override fun onDestroy() {
        // 走到这里还没交结果，说明流程被打断了
        if (!delivered) deliver(RESULT_CANCELED, null)
        super.onDestroy()
    }

    private fun deliver(code: Int, data: Intent?) {
        if (delivered) return
        delivered = true
        inFlight = false
        val callback = ProjectionBridge.onResult
        ProjectionBridge.onResult = null
        runCatching { callback?.invoke(code, data) }
    }

    companion object {
        private const val REQ_CAPTURE = 7001
        private const val TAG = "shihai-capture-ui"

        @Volatile
        private var inFlight = false
    }
}
