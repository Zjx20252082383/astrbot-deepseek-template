package com.example.shihai_client

import android.content.Intent
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

// 仅在独立核验包中使用，复用正式账本的文件选择、加密和窗口保护。
class MainActivity : FlutterActivity() {
    private lateinit var bills: BillBridge

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        bills = BillBridge(this, flutterEngine.dartExecutor.binaryMessenger)
        if (packageName.endsWith(".zhizhang.live")) {
            // Explicit ADB launch only. Never put a bearer token into the APK or preferences.
            MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "shihai/demo")
                .setMethodCallHandler { call, result ->
                    if (call.method == "takeSession") {
                        val session = intent.getStringExtra("zhizhang_session")
                        intent.removeExtra("zhizhang_session")
                        result.success(session)
                    } else result.notImplemented()
                }
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == BillBridge.REQUEST) {
            bills.onResult(resultCode, data)
        } else {
            super.onActivityResult(requestCode, resultCode, data)
        }
    }
}
