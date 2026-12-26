package com.example.shihai_client

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.provider.Telephony
import android.util.Log
import org.json.JSONObject
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL

/**
 * 短信进站口：收到短信就转给 serve.py（POST /api/ingest），
 * 由它解析快递/取件码写进账本，再让任务引擎建待办、到点提醒。
 *
 * 为什么必须放在 App 里：2026-11-14 起手机侧没有任何东西把短信转出去
 * （data/plugin_data/shihai_sms/inbound.jsonl 从来没生成过），
 * 所以"快递到了要提醒"整条链路是断的——不是模型不提醒，是它根本不知道有快递。
 */
class SmsReceiver : BroadcastReceiver() {

    companion object {
        private const val TAG = "shihai-sms"
    }

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        val messages = runCatching {
            Telephony.Sms.Intents.getMessagesFromIntent(intent)
        }.getOrNull() ?: return
        if (messages.isEmpty()) return

        val from = messages.firstOrNull()?.originatingAddress ?: ""
        // 长短信会被拆成多条 pdus，拼回去再解析
        val text = messages.joinToString(separator = "") { it.messageBody ?: "" }
        if (text.isBlank()) return

        val appCtx = context.applicationContext
        val pending = goAsync()
        Thread {
            try {
                var base = ServerFinder.cached(appCtx)
                if (base.isEmpty()) base = ServerFinder.resolve(appCtx)
                if (base.isEmpty()) {
                    Log.w(TAG, "没有可用地址，这条短信没转出去：$from")
                    return@Thread
                }
                val body = JSONObject().apply {
                    put("from", from)
                    put("text", text)
                }.toString()
                val conn = (URL("$base/api/ingest").openConnection() as HttpURLConnection)
                try {
                    conn.requestMethod = "POST"
                    conn.connectTimeout = 8000
                    conn.readTimeout = 8000
                    conn.doOutput = true
                    conn.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                    OutputStreamWriter(conn.outputStream, Charsets.UTF_8).use { it.write(body) }
                    val code = conn.responseCode
                    val resp = runCatching {
                        conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                    }.getOrElse { "" }
                    Log.i(TAG, "已转短信 $from -> $code $resp")
                } finally {
                    conn.disconnect()
                }
            } catch (t: Throwable) {
                Log.w(TAG, "转短信失败：${t.message ?: t.javaClass.simpleName}")
            } finally {
                pending.finish()
            }
        }.start()
    }
}
