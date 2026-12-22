package com.kart.gateway

import android.app.Activity
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import com.google.android.gms.wearable.Wearable
import com.kart.gateway.worker.UploadWorker
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.zip.GZIPInputStream
import kotlin.concurrent.thread

class MainActivity : Activity() {

    private val mainHandler = Handler(Looper.getMainLooper())

    private lateinit var watchStatusTv: TextView
    private lateinit var hostStatusTv: TextView
    private lateinit var ipInput: EditText
    private lateinit var portInput: EditText
    private lateinit var stintsContainer: LinearLayout
    private lateinit var logsTv: TextView
    private lateinit var logsScrollView: ScrollView

    companion object {
        private var instance: MainActivity? = null
        private val logEntries = mutableListOf<String>()

        fun addLog(msg: String) {
            val time = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
            val line = "[$time] $msg"
            synchronized(logEntries) {
                logEntries.add(line)
                if (logEntries.size > 50) logEntries.removeAt(0)
            }
            instance?.updateLogsUI()
        }

        fun refreshInstance() {
            instance?.let { act ->
                act.mainHandler.post {
                    act.reloadStintsList()
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        instance = this

        val prefs = getSharedPreferences("kart_gateway_prefs", Context.MODE_PRIVATE)
        val currentSavedHost = prefs.getString("server_host", null)
        if (currentSavedHost == null) {
            prefs.edit().putString("server_host", BuildConfig.DEFAULT_SERVER_HOST).apply()
        }

        val rootScroll = ScrollView(this).apply {
            setBackgroundColor(Color.parseColor("#0F172A")) // Slate 900
            isFillViewport = true
        }

        val mainLayout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(32, 130, 32, 80)
        }

        // Title Header
        val titleView = TextView(this).apply {
            text = "🏎️ Kart Telemetry Gateway"
            textSize = 22f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#38BDF8")) // Sky 400
            setPadding(0, 0, 0, 8)
        }
        val subtitleView = TextView(this).apply {
            text = "Pixel Watch 4 ➔ 手機閘道 ➔ 家中主機連線中心"
            textSize = 12f
            setTextColor(Color.parseColor("#94A3B8")) // Slate 400
            setPadding(0, 0, 0, 24)
        }
        mainLayout.addView(titleView)
        mainLayout.addView(subtitleView)

        // 1. Device Connection Status Card
        val statusCard = createCardLayout()
        val statusTitle = createSectionTitle("📡 裝置與主機連線監控")

        watchStatusTv = TextView(this).apply {
            text = "⌚ 手錶狀態：檢查中..."
            textSize = 14f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FBBF24")) // Amber
            setPadding(0, 8, 0, 8)
        }

        val watchScanBtn = createStyledButton("檢查手錶連線 (Scan Watch)", "#0284C7") {
            checkWatchConnection()
        }

        hostStatusTv = TextView(this).apply {
            text = "🖥️ 主機狀態：檢查中..."
            textSize = 14f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FBBF24"))
            setPadding(0, 16, 0, 8)
        }

        val ipLabel = TextView(this).apply {
            text = "家中主機 IP (區網或 VPN IP):"
            textSize = 12f
            setTextColor(Color.parseColor("#CBD5E1"))
        }

        ipInput = EditText(this).apply {
            setText(prefs.getString("server_host", BuildConfig.DEFAULT_SERVER_HOST))
            hint = "主機的區網 IP 或 VPN IP"
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            setBackgroundColor(Color.parseColor("#1E293B"))
            setPadding(20, 16, 20, 16)
        }

        val portLabel = TextView(this).apply {
            text = "連接埠 (Port):"
            textSize = 12f
            setTextColor(Color.parseColor("#CBD5E1"))
            setPadding(0, 12, 0, 0)
        }

        portInput = EditText(this).apply {
            setText(prefs.getInt("server_port", 8090).toString())
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#1E293B"))
            setPadding(20, 16, 20, 16)
        }

        val hostBtnsRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, 16, 0, 0)
        }

        val pingHostBtn = createStyledButton("測試連線", "#059669") {
            testHostConnection()
        }
        val saveSettingsBtn = createStyledButton("儲存設定", "#475569") {
            val host = ipInput.text.toString().trim()
            val port = portInput.text.toString().trim().toIntOrNull() ?: 8090
            prefs.edit()
                .putString("server_host", host)
                .putInt("server_port", port)
                .apply()
            Toast.makeText(this@MainActivity, "設定已儲存！", Toast.LENGTH_SHORT).show()
            addLog("主機設定更新為 http://$host:$port")
            testHostConnection()
        }

        hostBtnsRow.addView(pingHostBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = 8 })
        hostBtnsRow.addView(saveSettingsBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { leftMargin = 8 })

        statusCard.addView(statusTitle)
        statusCard.addView(watchStatusTv)
        statusCard.addView(watchScanBtn)
        statusCard.addView(hostStatusTv)
        statusCard.addView(ipLabel)
        statusCard.addView(ipInput)
        statusCard.addView(portLabel)
        statusCard.addView(portInput)
        statusCard.addView(hostBtnsRow)
        mainLayout.addView(statusCard)

        // 2. Received Stints & Telemetry Card
        val stintsCard = createCardLayout()
        val stintsTitle = createSectionTitle("🏎️ 已接收遙測節次清單 (Stints)")

        val stintsActionRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, 8, 0, 12)
        }
        val uploadAllBtn = createStyledButton("⚡ 一鍵全部補傳", "#D97706") {
            uploadAllPendingStints()
        }
        val refreshStintsBtn = createStyledButton("🔄 重新整理", "#334155") {
            reloadStintsList()
        }
        stintsActionRow.addView(uploadAllBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.2f).apply { rightMargin = 8 })
        stintsActionRow.addView(refreshStintsBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 0.8f).apply { leftMargin = 8 })

        stintsContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
        }

        stintsCard.addView(stintsTitle)
        stintsCard.addView(stintsActionRow)
        stintsCard.addView(stintsContainer)
        mainLayout.addView(stintsCard)

        // 3. Live Logs Card
        val logsCard = createCardLayout()
        val logsTitleRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val logsTitle = createSectionTitle("📜 即時傳輸日誌")
        val clearLogBtn = TextView(this).apply {
            text = "清除日誌"
            textSize = 12f
            setTextColor(Color.parseColor("#94A3B8"))
            setPadding(16, 0, 0, 0)
            setOnClickListener {
                synchronized(logEntries) { logEntries.clear() }
                updateLogsUI()
            }
        }
        logsTitleRow.addView(logsTitle, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        logsTitleRow.addView(clearLogBtn)

        logsScrollView = ScrollView(this).apply {
            setBackgroundColor(Color.parseColor("#090D16"))
            setPadding(16, 16, 16, 16)
        }
        logsTv = TextView(this).apply {
            text = "系統就緒，等待事件中..."
            textSize = 11f
            setTextColor(Color.parseColor("#34D399")) // Emerald 400
            setTypeface(Typeface.MONOSPACE)
        }
        logsScrollView.addView(logsTv)

        logsCard.addView(logsTitleRow)
        logsCard.addView(logsScrollView, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 260))
        mainLayout.addView(logsCard)

        rootScroll.addView(mainLayout)
        setContentView(rootScroll)

        // Initial Checks
        checkWatchConnection()
        testHostConnection()
        reloadStintsList()
        updateLogsUI()
    }

    override fun onResume() {
        super.onResume()
        checkWatchConnection()
        reloadStintsList()
    }

    private fun checkWatchConnection() {
        watchStatusTv.text = "⌚ 手錶狀態：搜尋連線節點中..."
        watchStatusTv.setTextColor(Color.parseColor("#FBBF24"))

        val nodeClient = Wearable.getNodeClient(this)
        nodeClient.connectedNodes.addOnSuccessListener { nodes ->
            if (nodes.isEmpty()) {
                watchStatusTv.text = "⌚ 手錶狀態：🔴 未連線 (未搜尋到配對手錶)"
                watchStatusTv.setTextColor(Color.parseColor("#F87171"))
                addLog("未搜尋到連線之手錶節點")
            } else {
                val node = nodes[0]
                watchStatusTv.text = "⌚ 手錶狀態：🟢 已連線 (${node.displayName})\n    Node ID: ${node.id.take(8)}..."
                watchStatusTv.setTextColor(Color.parseColor("#34D399"))
                addLog("手錶已連線：${node.displayName} (${node.id})")
            }
        }.addOnFailureListener { e ->
            watchStatusTv.text = "⌚ 手錶狀態：❌ 檢查失敗 (${e.message})"
            watchStatusTv.setTextColor(Color.parseColor("#F87171"))
        }
    }

    private fun testHostConnection() {
        hostStatusTv.text = "🖥️ 主機狀態：連線測試中..."
        hostStatusTv.setTextColor(Color.parseColor("#FBBF24"))

        UploadWorker.testServerHealth(this) { success, msg ->
            mainHandler.post {
                if (success) {
                    hostStatusTv.text = "🖥️ 主機狀態：🟢 $msg"
                    hostStatusTv.setTextColor(Color.parseColor("#34D399"))
                    addLog("主機連線測試成功：$msg")
                } else {
                    hostStatusTv.text = "🖥️ 主機狀態：🔴 $msg"
                    hostStatusTv.setTextColor(Color.parseColor("#F87171"))
                    addLog("主機連線測試失敗：$msg")
                }
            }
        }
    }

    private fun reloadStintsList() {
        stintsContainer.removeAllViews()
        val uploadPrefs = getSharedPreferences("kart_uploaded_files", Context.MODE_PRIVATE)

        val files = filesDir.listFiles { f -> f.name.endsWith(".json.gz") } ?: emptyArray()
        if (files.isEmpty()) {
            val emptyTv = TextView(this).apply {
                text = "目前手機尚無手錶遙測紀錄\n當手錶結束 Stint 時將自動接收顯示於此。"
                textSize = 13f
                setTextColor(Color.parseColor("#64748B"))
                setPadding(0, 16, 0, 16)
            }
            stintsContainer.addView(emptyTv)
            return
        }

        // Sort newest first
        files.sortByDescending { it.lastModified() }

        for (file in files) {
            val stintInfo = parseStintHeader(file)
            val isUploaded = uploadPrefs.getBoolean(file.name, false)

            val itemCard = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                setBackgroundColor(Color.parseColor("#1E293B"))
                setPadding(24, 20, 24, 20)
                val params = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                ).apply {
                    bottomMargin = 16
                }
                layoutParams = params
            }

            val headerRow = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }

            val titleTv = TextView(this).apply {
                text = stintInfo.sessionId
                textSize = 14f
                setTypeface(null, Typeface.BOLD)
                setTextColor(Color.WHITE)
            }

            val statusBadge = TextView(this).apply {
                text = if (isUploaded) "已上傳 ✅" else "待上傳 ⏳"
                textSize = 11f
                setTypeface(null, Typeface.BOLD)
                setTextColor(if (isUploaded) Color.parseColor("#34D399") else Color.parseColor("#F59E0B"))
                setPadding(16, 4, 16, 4)
            }

            headerRow.addView(titleTv, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            headerRow.addView(statusBadge)

            val detailsTv = TextView(this).apply {
                val sizeKb = String.format(Locale.US, "%.1f KB", file.length() / 1024.0)
                text = "時間: ${stintInfo.formattedTime}\n點數: ${stintInfo.pointsCount} 筆 | 感測欄: ${stintInfo.channelsCount} 項 | 大小: $sizeKb | 裝置: ${stintInfo.device}"
                textSize = 12f
                setTextColor(Color.parseColor("#94A3B8"))
                setPadding(0, 6, 0, 12)
            }

            val uploadBtn = createStyledButton(if (isUploaded) "重新上傳至主機" else "🚀 上傳至家中主機", if (isUploaded) "#475569" else "#059669") {
                addLog("正在手動上傳 ${file.name}...")
                UploadWorker.enqueueUpload(this, file.absolutePath) { success, msg ->
                    mainHandler.post {
                        if (success) {
                            Toast.makeText(this@MainActivity, "上傳成功！", Toast.LENGTH_SHORT).show()
                            addLog("手動上傳成功: ${file.name}")
                        } else {
                            Toast.makeText(this@MainActivity, "上傳失敗: $msg", Toast.LENGTH_LONG).show()
                            addLog("手動上傳失敗: $msg")
                        }
                        reloadStintsList()
                    }
                }
            }

            itemCard.addView(headerRow)
            itemCard.addView(detailsTv)
            itemCard.addView(uploadBtn)
            stintsContainer.addView(itemCard)
        }
    }

    private fun uploadAllPendingStints() {
        val files = filesDir.listFiles { f -> f.name.endsWith(".json.gz") } ?: emptyArray()
        val uploadPrefs = getSharedPreferences("kart_uploaded_files", Context.MODE_PRIVATE)
        val pending = files.filter { !uploadPrefs.getBoolean(it.name, false) }

        if (pending.isEmpty()) {
            Toast.makeText(this, "所有節次皆已上傳！", Toast.LENGTH_SHORT).show()
            return
        }

        addLog("開始一鍵補傳 ${pending.size} 個未完成節次...")
        for (file in pending) {
            UploadWorker.enqueueUpload(this, file.absolutePath) { success, msg ->
                mainHandler.post {
                    if (success) {
                        addLog("補傳成功: ${file.name}")
                    } else {
                        addLog("補傳失敗: ${file.name} ($msg)")
                    }
                    reloadStintsList()
                }
            }
        }
    }

    private data class StintMeta(
        val sessionId: String,
        val formattedTime: String,
        val pointsCount: Int,
        val channelsCount: Int,
        val device: String
    )

    private fun parseStintHeader(file: File): StintMeta {
        var sessionId = file.nameWithoutExtension.removeSuffix(".json")
        var formattedTime = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault()).format(Date(file.lastModified()))
        var count = 0
        var channelsCount = 0
        var device = "Pixel Watch 4"

        try {
            FileInputStream(file).use { fis ->
                GZIPInputStream(fis).use { gzis ->
                    val reader = gzis.bufferedReader()
                    val text = reader.readText()
                    val json = JSONObject(text)
                    sessionId = json.optString("session_id", sessionId)
                    val st = json.optLong("start_time", 0L)
                    if (st > 0) {
                        formattedTime = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault()).format(Date(st))
                    }
                    device = json.optString("device", device)
                    val arr = json.optJSONArray("telemetry")
                    count = arr?.length() ?: 0
                    if (arr != null && arr.length() > 0) {
                        val uniqueKeys = mutableSetOf<String>()
                        val sampleIndices = listOf(0, arr.length() / 2, arr.length() - 1)
                        for (idx in sampleIndices) {
                            val pt = arr.optJSONObject(idx)
                            if (pt != null) {
                                val keys = pt.keys()
                                while (keys.hasNext()) {
                                    uniqueKeys.add(keys.next())
                                }
                            }
                        }
                        channelsCount = uniqueKeys.size
                    }
                    if (channelsCount == 0) {
                        val manifest = json.optJSONObject("sensor_manifest")
                        if (manifest != null) {
                            channelsCount = manifest.length()
                        }
                    }
                }
            }
        } catch (e: Exception) {
            // Fallback to filename/size
        }

        return StintMeta(sessionId, formattedTime, count, channelsCount, device)
    }

    private fun updateLogsUI() {
        mainHandler.post {
            val fullText = synchronized(logEntries) {
                if (logEntries.isEmpty()) "系統就緒，等待事件中..." else logEntries.joinToString("\n")
            }
            logsTv.text = fullText
            logsScrollView.post {
                logsScrollView.fullScroll(View.FOCUS_DOWN)
            }
        }
    }

    // UI Helper Builders
    private fun createCardLayout(): LinearLayout {
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#1E293B")) // Slate 800
            setPadding(28, 24, 28, 24)
            val params = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                bottomMargin = 24
            }
            layoutParams = params
        }
    }

    private fun createSectionTitle(title: String): TextView {
        return TextView(this).apply {
            text = title
            textSize = 15f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#38BDF8"))
            setPadding(0, 0, 0, 12)
        }
    }

    private fun createStyledButton(label: String, colorHex: String, onClick: () -> Unit): Button {
        return Button(this).apply {
            text = label
            textSize = 12f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor(colorHex))
            setPadding(24, 16, 24, 16)
            setOnClickListener { onClick() }
        }
    }
}
