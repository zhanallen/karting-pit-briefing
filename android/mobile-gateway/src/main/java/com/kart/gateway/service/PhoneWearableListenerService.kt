package com.kart.gateway.service

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.util.Log
import androidx.core.app.NotificationCompat
import com.google.android.gms.wearable.ChannelClient
import com.google.android.gms.wearable.Wearable
import com.google.android.gms.wearable.WearableListenerService
import com.kart.gateway.MainActivity
import com.kart.gateway.worker.UploadWorker
import java.io.File

class PhoneWearableListenerService : WearableListenerService() {

    private val TAG = "PhoneWearableListener"
    private val CHANNEL_ID = "kart_gateway_channel"
    private val NOTIF_ID = 2001

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
    }

    override fun onChannelOpened(channel: ChannelClient.Channel) {
        if (channel.path == "/stint-sync") {
            Log.i(TAG, "Channel opened from watch for stint sync: ${channel.nodeId}")
            MainActivity.addLog("📥 收到手錶資料通道開啟 (${channel.nodeId})，準備接收遙測...")
            sendNotification("🏎️ 正在自手錶接收卡丁車遙測檔案...")

            val channelClient = Wearable.getChannelClient(this)
            val destFile = File(filesDir, "received_${System.currentTimeMillis()}.json.gz")

            channelClient.receiveFile(channel, android.net.Uri.fromFile(destFile), false)
                .addOnSuccessListener {
                    Log.i(TAG, "receiveFile scheduled for ${destFile.name}")
                    // Monitor file completion on background thread until flushed
                    Thread {
                        var waited = 0
                        var lastSize = -1L
                        var stableTicks = 0
                        while (waited < 45000) {
                            Thread.sleep(600)
                            waited += 600
                            if (destFile.exists() && destFile.length() > 0) {
                                val currentSize = destFile.length()
                                if (currentSize == lastSize) {
                                    stableTicks++
                                    if (stableTicks >= 2) {
                                        // File size stabilized for 2 consecutive checks
                                        break
                                    }
                                } else {
                                    stableTicks = 0
                                }
                                lastSize = currentSize
                            }
                        }

                        if (destFile.exists() && destFile.length() > 0) {
                            Log.i(TAG, "File received completely from watch: ${destFile.absolutePath} (${destFile.length()} bytes)")
                            MainActivity.addLog("📦 檔案接收完成: ${destFile.name} (${destFile.length() / 1024} KB)")
                            sendNotification("📡 正在將遙測檔案自動上傳至家中主機...")

                            UploadWorker.enqueueUpload(this@PhoneWearableListenerService, destFile.absolutePath) { success, msg ->
                                if (success) {
                                    MainActivity.addLog("✅ 主機上傳成功！$msg")
                                    sendNotification("🎉 遙測數據已成功上傳至家中主機！")
                                } else {
                                    MainActivity.addLog("⚠️ 主機上傳失敗: $msg")
                                    sendNotification("⚠️ 上傳失敗：$msg，可於手機 APP 點選手動補傳")
                                }
                                MainActivity.refreshInstance()
                            }
                        } else {
                            Log.e(TAG, "Timeout waiting for received file to complete: ${destFile.absolutePath}")
                            MainActivity.addLog("⚠️ 接收逾時，檔案未完全寫入")
                        }
                    }.start()
                }
                .addOnFailureListener { e ->
                    Log.e(TAG, "Failed to receive file from watch: ${e.message}")
                    MainActivity.addLog("❌ 接收手錶檔案失敗: ${e.message}")
                    sendNotification("❌ 接收手錶檔案失敗: ${e.message}")
                }
        }
    }

    private fun createNotificationChannel() {
        val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val channel = NotificationChannel(
            CHANNEL_ID,
            "Kart Gateway Sync",
            NotificationManager.IMPORTANCE_DEFAULT
        )
        manager.createNotificationChannel(channel)
    }

    private fun sendNotification(msg: String) {
        try {
            val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val notif = NotificationCompat.Builder(this, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle("Kart Telemetry Gateway")
                .setContentText(msg)
                .setPriority(NotificationCompat.PRIORITY_DEFAULT)
                .setAutoCancel(true)
                .build()
            manager.notify(NOTIF_ID, notif)
        } catch (e: Exception) {
            Log.w(TAG, "Failed to send notification: ${e.message}")
        }
    }
}
