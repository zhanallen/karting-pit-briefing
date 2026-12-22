package com.kart.telemetry.presentation

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.TextView
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.core.app.ActivityCompat
import com.kart.telemetry.service.KartTelemetryService
import com.kart.telemetry.sync.DataLayerSync
import java.io.File
import java.util.Locale

class MainActivity : ComponentActivity() {

    private var isLogging = false
    private val handler = android.os.Handler(android.os.Looper.getMainLooper())
    private lateinit var statusView: TextView
    private lateinit var actionButton: Button
    private lateinit var resyncButton: Button

    private val updateRunnable = object : Runnable {
        override fun run() {
            if (KartTelemetryService.isRecordingActive) {
                isLogging = true
                actionButton.text = "STOP & SYNC"
                actionButton.setBackgroundColor(0xFFDC2626.toInt()) // Red
                resyncButton.visibility = View.GONE

                val hrText = KartTelemetryService.liveHeartRate?.let { "❤️ $it" } ?: "❤️--"
                val baroText = KartTelemetryService.livePressureHpa?.let {
                    String.format(Locale.US, "⛰️ %.0fhPa", it)
                } ?: "⛰️--"
                val satText = KartTelemetryService.liveSatellites?.let { "🛰️ $it" } ?: "🛰️--"
                val chCount = KartTelemetryService.liveActiveSensorsCount

                statusView.text = "🔴 記錄中 (${KartTelemetryService.livePointsCount} 筆 | 📡${chCount}通道)\n$hrText | $baroText | $satText"
                statusView.setTextColor(0xFFF87171.toInt())
            } else {
                isLogging = false
                actionButton.text = "START STINT"
                actionButton.setBackgroundColor(0xFF059669.toInt()) // Emerald Green

                val latestFile = getLatestStintFile()
                if (latestFile != null) {
                    resyncButton.visibility = View.VISIBLE
                } else {
                    resyncButton.visibility = View.GONE
                }

                if (KartTelemetryService.livePointsCount > 0) {
                    statusView.text = "已完成 (${KartTelemetryService.livePointsCount} 筆)\n自動同步至手機"
                } else {
                    statusView.text = "待機中 (全頻 9軸+氣壓+GNSS)"
                }
                statusView.setTextColor(0xFF94A3B8.toInt())
            }
            handler.postDelayed(this, 500)
        }
    }

    private fun getLatestStintFile(): File? {
        val lastPath = KartTelemetryService.lastSavedFilePath
        if (lastPath != null) {
            val f = File(lastPath)
            if (f.exists()) return f
        }
        val files = filesDir.listFiles { f -> f.name.endsWith(".json.gz") } ?: return null
        return files.maxByOrNull { it.lastModified() }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // Check & request permissions
        checkPermissions()

        val layout = android.widget.LinearLayout(this).apply {
            orientation = android.widget.LinearLayout.VERTICAL
            gravity = android.view.Gravity.CENTER
            setPadding(18, 12, 18, 12)
            setBackgroundColor(0xFF0B0F19.toInt())
        }

        val titleView = TextView(this).apply {
            text = "🏎️ KART LOGGER PRO"
            textSize = 12f
            setTextColor(0xFF00F2FE.toInt())
            gravity = android.view.Gravity.CENTER
            setPadding(0, 0, 0, 6)
        }

        statusView = TextView(this).apply {
            text = "待機中 (全頻 9軸+氣壓+GNSS)"
            textSize = 10.5f
            setTextColor(0xFF94A3B8.toInt())
            gravity = android.view.Gravity.CENTER
            setPadding(0, 0, 0, 8)
        }

        actionButton = Button(this).apply {
            text = "START STINT"
            textSize = 11.5f
            setBackgroundColor(0xFF059669.toInt()) // Emerald Green
            setTextColor(0xFFFFFFFF.toInt())
            setOnClickListener {
                if (!isLogging) {
                    val intent = Intent(this@MainActivity, KartTelemetryService::class.java).apply {
                        action = KartTelemetryService.ACTION_START
                    }
                    startForegroundService(intent)
                    isLogging = true
                    text = "STOP & SYNC"
                    setBackgroundColor(0xFFDC2626.toInt()) // Red
                    statusView.text = "🔴 啟動全頻感測器中..."
                    statusView.setTextColor(0xFFF87171.toInt())
                    Toast.makeText(this@MainActivity, "開始全頻遙測記錄", Toast.LENGTH_SHORT).show()
                } else {
                    val intent = Intent(this@MainActivity, KartTelemetryService::class.java).apply {
                        action = KartTelemetryService.ACTION_STOP
                    }
                    startService(intent)
                    isLogging = false
                    text = "START STINT"
                    setBackgroundColor(0xFF059669.toInt())
                    statusView.text = "已停止並排程自動回傳手機"
                    statusView.setTextColor(0xFF94A3B8.toInt())
                    Toast.makeText(this@MainActivity, "停止並傳送至手機", Toast.LENGTH_SHORT).show()
                }
            }
        }

        resyncButton = Button(this).apply {
            text = "🔄 重傳最新節次"
            textSize = 10f
            setBackgroundColor(0xFF334155.toInt())
            setTextColor(0xFFE2E8F0.toInt())
            visibility = View.GONE
            setOnClickListener {
                val file = getLatestStintFile()
                if (file != null && file.exists()) {
                    DataLayerSync.sendStintToPhone(this@MainActivity, file)
                    Toast.makeText(this@MainActivity, "正在重傳 ${file.name}", Toast.LENGTH_SHORT).show()
                } else {
                    Toast.makeText(this@MainActivity, "無可重傳之紀錄檔", Toast.LENGTH_SHORT).show()
                }
            }
        }

        layout.addView(titleView)
        layout.addView(statusView)
        layout.addView(actionButton)
        layout.addView(resyncButton)

        setContentView(layout)
    }

    override fun onResume() {
        super.onResume()
        handler.post(updateRunnable)
    }

    override fun onPause() {
        super.onPause()
        handler.removeCallbacks(updateRunnable)
    }

    private fun checkPermissions() {
        val permissions = arrayOf(
            Manifest.permission.BODY_SENSORS,
            Manifest.permission.ACCESS_FINE_LOCATION,
            Manifest.permission.ACCESS_COARSE_LOCATION,
            Manifest.permission.ACTIVITY_RECOGNITION,
            "android.permission.health.READ_HEART_RATE",
            "android.permission.health.READ_SKIN_TEMPERATURE"
        )
        val missing = permissions.filter {
            ActivityCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isNotEmpty()) {
            ActivityCompat.requestPermissions(this, missing.toTypedArray(), 100)
        }
    }
}
