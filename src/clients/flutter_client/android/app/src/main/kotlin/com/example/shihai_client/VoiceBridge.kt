package com.example.shihai_client

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaPlayer
import android.media.MediaRecorder
import android.util.Base64
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.concurrent.thread

/**
 * 聊天页的原生录音与播放。
 *
 * 为什么不用插件：record / just_audio 要重新联网拉 pub，校内网不稳；
 * 而这台机器要的东西就两件——按住说一句 wav、点一下放她的语音条，
 * 用平台自带的 AudioRecord + MediaPlayer 足够，也不多两个依赖要维护。
 */
class VoiceBridge(private val activity: Activity, messenger: BinaryMessenger) :
    MethodChannel.MethodCallHandler {

    private val channel = MethodChannel(messenger, CHANNEL).also {
        it.setMethodCallHandler(this)
    }

    private var recorder: AudioRecord? = null
    private var worker: Thread? = null
    private var pcm: ByteArrayOutputStream? = null
    private var recording = false
    private var startedAt = 0L

    private var player: MediaPlayer? = null

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "start" -> result.success(startRecord())
            "stop" -> result.success(stopRecord(call.argument<Boolean>("cancel") == true))
            "play" -> result.success(play(call))
            "stopPlay" -> {
                stopPlay()
                result.success(true)
            }
            "hasPermission" -> result.success(hasMic())
            else -> result.notImplemented()
        }
    }

    private fun hasMic(): Boolean =
        ContextCompat.checkSelfPermission(activity, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED

    private fun startRecord(): Boolean {
        if (recording) return true
        if (!hasMic()) {
            // 权限被拒过就再问一次；用户还是不给就返回 false，Dart 侧只提示一句。
            ActivityCompat.requestPermissions(
                activity, arrayOf(Manifest.permission.RECORD_AUDIO), REQ_RECORD
            )
            return false
        }
        val min = AudioRecord.getMinBufferSize(
            RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT
        )
        if (min <= 0) return false
        val rec = try {
            AudioRecord(
                MediaRecorder.AudioSource.MIC,
                RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                min * 4
            )
        } catch (_: Throwable) {
            null
        } ?: return false
        if (rec.state != AudioRecord.STATE_INITIALIZED) {
            rec.release()
            return false
        }
        recorder = rec
        pcm = ByteArrayOutputStream()
        recording = true
        startedAt = System.currentTimeMillis()
        try {
            rec.startRecording()
        } catch (_: Throwable) {
            recording = false
            rec.release()
            recorder = null
            return false
        }
        val buf = pcm!!
        worker = thread(name = "shihai-rec") {
            val chunk = ShortArray(1024)
            val bb = ByteBuffer.allocate(chunk.size * 2).order(ByteOrder.LITTLE_ENDIAN)
            while (recording) {
                val n = try {
                    rec.read(chunk, 0, chunk.size)
                } catch (_: Throwable) {
                    -1
                }
                if (n <= 0) continue
                bb.clear()
                for (i in 0 until n) bb.putShort(chunk[i])
                synchronized(buf) { buf.write(bb.array(), 0, n * 2) }
            }
        }
        return true
    }

    private fun stopRecord(cancel: Boolean): Map<String, Any> {
        if (!recording) return mapOf("path" to "", "ms" to 0, "bytes" to 0)
        recording = false
        try {
            worker?.join(800)
        } catch (_: Throwable) {
        }
        worker = null
        val rec = recorder
        recorder = null
        try {
            rec?.stop()
        } catch (_: Throwable) {
        }
        try {
            rec?.release()
        } catch (_: Throwable) {
        }
        val ms = System.currentTimeMillis() - startedAt
        val bytes = synchronized(pcm!!) { pcm!!.toByteArray() }
        pcm = null
        if (cancel || bytes.size < 4000) {
            return mapOf("path" to "", "ms" to ms, "bytes" to bytes.size)
        }
        val file = File(activity.cacheDir, "voice_in.wav")
        return try {
            writeWav(file, bytes)
            mapOf("path" to file.absolutePath, "ms" to ms, "bytes" to bytes.size)
        } catch (_: Throwable) {
            mapOf("path" to "", "ms" to ms, "bytes" to bytes.size)
        }
    }

    private fun writeWav(file: File, pcmBytes: ByteArray) {
        val head = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
        head.put("RIFF".toByteArray(Charsets.US_ASCII))
        head.putInt(36 + pcmBytes.size)
        head.put("WAVE".toByteArray(Charsets.US_ASCII))
        head.put("fmt ".toByteArray(Charsets.US_ASCII))
        head.putInt(16)
        head.putShort(1)                                   // PCM
        head.putShort(1)                                   // 单声道
        head.putInt(RATE)
        head.putInt(RATE * 2)                              // 16bit 单声道 = 2 字节/帧
        head.putShort(2)
        head.putShort(16)
        head.put("data".toByteArray(Charsets.US_ASCII))
        head.putInt(pcmBytes.size)
        file.outputStream().use { out ->
            out.write(head.array())
            out.write(pcmBytes)
        }
    }

    private fun play(call: MethodCall): Boolean {
        stopPlay()
        val path = call.argument<String>("path")
        val url = call.argument<String>("url")
        val data = call.argument<String>("data")
        val file = when {
            !path.isNullOrEmpty() -> File(path)
            !data.isNullOrEmpty() -> runCatching {
                val f = File(activity.cacheDir, "voice_out.wav")
                f.writeBytes(Base64.decode(data, Base64.DEFAULT))
                f
            }.getOrNull()
            else -> null
        }
        if (file == null && url.isNullOrEmpty()) return false
        val mp = MediaPlayer()
        return try {
            if (file != null) {
                mp.setDataSource(file.absolutePath)
            } else {
                mp.setDataSource(url)
            }
            mp.setOnCompletionListener {
                it.release()
                if (player === it) player = null
                channel.invokeMethod("finished", null)
            }
            mp.setOnErrorListener { p, _, _ ->
                p.release()
                if (player === p) player = null
                channel.invokeMethod("failed", null)
                true
            }
            player = mp
            mp.prepareAsync()
            mp.setOnPreparedListener { p ->
                try {
                    p.start()
                } catch (_: Throwable) {
                }
            }
            true
        } catch (_: Throwable) {
            try {
                mp.release()
            } catch (_: Throwable) {
            }
            false
        }
    }

    private fun stopPlay() {
        val mp = player ?: return
        player = null
        try {
            if (mp.isPlaying) mp.stop()
        } catch (_: Throwable) {
        }
        try {
            mp.release()
        } catch (_: Throwable) {
        }
    }

    companion object {
        private const val CHANNEL = "shihai/audio"
        private const val RATE = 16000
        private const val REQ_RECORD = 10
    }
}
