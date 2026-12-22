package com.kart.gateway.worker

import android.content.Context
import android.util.Log
import com.kart.gateway.BuildConfig
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import java.io.File
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

object UploadWorker {
    private const val TAG = "UploadWorker"

    private val client = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .writeTimeout(30, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .build()

    fun testServerHealth(context: Context, callback: (Boolean, String) -> Unit) {
        val prefs = context.getSharedPreferences("kart_gateway_prefs", Context.MODE_PRIVATE)
        val serverHost = prefs.getString("server_host", BuildConfig.DEFAULT_SERVER_HOST) ?: BuildConfig.DEFAULT_SERVER_HOST
        val serverPort = prefs.getInt("server_port", 8090)
        val targetUrl = "http://$serverHost:$serverPort/api/v1/health"

        thread {
            try {
                val start = System.currentTimeMillis()
                val request = Request.Builder().url(targetUrl).get().build()
                val response = client.newCall(request).execute()
                val elapsed = System.currentTimeMillis() - start
                if (response.isSuccessful) {
                    callback(true, "連線正常 (${elapsed}ms)")
                } else {
                    callback(false, "主機回應 HTTP ${response.code}")
                }
            } catch (e: Exception) {
                callback(false, e.message ?: "無法連線至主機")
            }
        }
    }

    fun enqueueUpload(context: Context, filePath: String, onComplete: ((Boolean, String) -> Unit)? = null) {
        val prefs = context.getSharedPreferences("kart_gateway_prefs", Context.MODE_PRIVATE)
        val serverHost = prefs.getString("server_host", BuildConfig.DEFAULT_SERVER_HOST) ?: BuildConfig.DEFAULT_SERVER_HOST
        val serverPort = prefs.getInt("server_port", 8090)

        val targetUrl = "http://$serverHost:$serverPort/api/v1/sessions/upload"

        thread {
            uploadFile(context, filePath, targetUrl, onComplete)
        }
    }

    private fun uploadFile(context: Context, filePath: String, targetUrl: String, onComplete: ((Boolean, String) -> Unit)?) {
        val file = File(filePath)
        if (!file.exists()) {
            Log.e(TAG, "File does not exist: $filePath")
            onComplete?.invoke(false, "檔案不存在")
            return
        }

        try {
            Log.i(TAG, "Uploading ${file.name} (${file.length()} bytes) to $targetUrl...")
            val requestBody = MultipartBody.Builder()
                .setType(MultipartBody.FORM)
                .addFormDataPart(
                    "file",
                    file.name,
                    file.asRequestBody("application/gzip".toMediaTypeOrNull())
                )
                .build()

            val request = Request.Builder()
                .url(targetUrl)
                .post(requestBody)
                .build()

            val response = client.newCall(request).execute()
            val body = response.body?.string() ?: ""

            if (response.isSuccessful) {
                Log.i(TAG, "Upload succeeded! HTTP ${response.code}: $body")
                val uploadPrefs = context.getSharedPreferences("kart_uploaded_files", Context.MODE_PRIVATE)
                uploadPrefs.edit().putBoolean(file.name, true).apply()
                onComplete?.invoke(true, "上傳成功 (HTTP 200)")
            } else {
                Log.e(TAG, "Upload failed! HTTP ${response.code}: $body")
                onComplete?.invoke(false, "HTTP ${response.code}: $body")
            }
        } catch (e: Exception) {
            Log.e(TAG, "Error uploading file to server: ${e.message}", e)
            onComplete?.invoke(false, e.message ?: "網路連線失敗")
        }
    }
}
