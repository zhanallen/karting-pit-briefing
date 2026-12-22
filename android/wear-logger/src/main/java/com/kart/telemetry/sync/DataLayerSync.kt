package com.kart.telemetry.sync

import android.content.Context
import android.net.Uri
import android.util.Log
import com.google.android.gms.wearable.Wearable
import java.io.File

object DataLayerSync {
    private const val TAG = "DataLayerSync"
    private const val CHANNEL_PATH = "/stint-sync"

    fun sendStintToPhone(context: Context, stintFile: File) {
        if (!stintFile.exists()) return

        val nodeClient = Wearable.getNodeClient(context)
        val channelClient = Wearable.getChannelClient(context)

        nodeClient.connectedNodes.addOnSuccessListener { nodes ->
            if (nodes.isEmpty()) {
                Log.w(TAG, "No connected phone nodes found. File preserved locally: ${stintFile.name}")
                return@addOnSuccessListener
            }

            for (node in nodes) {
                Log.i(TAG, "Opening Channel to phone node: ${node.displayName} (${node.id})")
                channelClient.openChannel(node.id, CHANNEL_PATH).addOnSuccessListener { channel ->
                    Log.i(TAG, "Channel opened. Streaming file ${stintFile.name}...")
                    channelClient.sendFile(channel, Uri.fromFile(stintFile)).addOnSuccessListener {
                        Log.i(TAG, "Stint file successfully sent to phone!")
                    }.addOnFailureListener { e ->
                        Log.e(TAG, "Failed to send file over channel: ${e.message}")
                    }
                }.addOnFailureListener { e ->
                    Log.e(TAG, "Failed to open channel to phone: ${e.message}")
                }
            }
        }.addOnFailureListener { e ->
            Log.e(TAG, "Failed to get connected nodes: ${e.message}")
        }
    }
}
