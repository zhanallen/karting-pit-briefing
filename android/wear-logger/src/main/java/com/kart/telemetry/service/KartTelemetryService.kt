package com.kart.telemetry.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.location.GnssStatus
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.util.Log
import com.kart.telemetry.sync.DataLayerSync
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.util.zip.GZIPOutputStream
import kotlin.math.pow

class KartTelemetryService : Service(), SensorEventListener, LocationListener {

    private val TAG = "KartTelemetry"
    private var wakeLock: PowerManager.WakeLock? = null
    private var sensorManager: SensorManager? = null
    private var locationManager: LocationManager? = null
    private val mainHandler = Handler(Looper.getMainLooper())

    private var isRecording = false
    private var sessionId = ""
    private var startTimeMs = 0L
    private var lastEmitTsMs = 0L

    // --- Full-Spectrum Pixel Watch 4 State Cache ---
    // 1. GNSS & Location
    private var currentLat: Double? = null
    private var currentLon: Double? = null
    private var currentAlt: Double? = null
    private var currentMslAlt: Double? = null
    private var currentSpeedMps: Float? = null
    private var currentGpsAccM: Float? = null
    private var currentVertAccM: Float? = null
    private var currentSpeedAccMps: Float? = null
    private var currentBearingDeg: Float? = null
    private var currentBearingAccDeg: Float? = null
    private var currentSatellites: Int? = null
    private var currentCn0Mean: Float? = null
    private var currentCn0Max: Float? = null

    // 2. Physiological & Biometric
    private var currentHeartRate: Int? = null
    private var currentHeartRateAcc: Int? = null
    private var currentSkinTempC: Float? = null
    private var currentOffBody: Boolean? = null

    // 3. 9-Axis IMU & Attitude Fusion
    private var currentLinAx: Float? = null
    private var currentLinAy: Float? = null
    private var currentLinAz: Float? = null
    private var currentRawAx: Float? = null
    private var currentRawAy: Float? = null
    private var currentRawAz: Float? = null
    private var currentGravX: Float? = null
    private var currentGravY: Float? = null
    private var currentGravZ: Float? = null
    private var currentGyroX: Float? = null
    private var currentGyroY: Float? = null
    private var currentGyroZDeg: Double? = null
    private var currentRotQx: Float? = null
    private var currentRotQy: Float? = null
    private var currentRotQz: Float? = null
    private var currentRotQw: Float? = null
    private var currentMagQx: Float? = null
    private var currentMagQy: Float? = null
    private var currentMagQz: Float? = null
    private var currentMagQw: Float? = null
    private var currentHeadingAccRad: Float? = null
    private var currentMagX: Float? = null
    private var currentMagY: Float? = null
    private var currentMagZ: Float? = null

    // 4. Barometric Altimeter
    private var baselinePressureHpa: Float? = null
    private var currentPressureHpa: Float? = null
    private var currentBaroAltM: Float? = null

    // Sensor Manifest tracking which hardware channels were registered
    private val sensorManifest = JSONObject()

    // Buffered points
    private val telemetryArray = JSONArray()

    private val gnssCallback = object : GnssStatus.Callback() {
        override fun onSatelliteStatusChanged(status: GnssStatus) {
            var usedCount = 0
            var cn0Sum = 0f
            var cn0MaxVal = 0f
            val total = status.satelliteCount
            for (i in 0 until total) {
                val cn0 = status.getCn0DbHz(i)
                if (cn0 > cn0MaxVal) cn0MaxVal = cn0
                if (status.usedInFix(i)) {
                    usedCount++
                    cn0Sum += cn0
                }
            }
            currentSatellites = usedCount
            liveSatellites = usedCount
            if (usedCount > 0) {
                currentCn0Mean = cn0Sum / usedCount
            }
            if (cn0MaxVal > 0f) {
                currentCn0Max = cn0MaxVal
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        sensorManager = getSystemService(Context.SENSOR_SERVICE) as SensorManager
        locationManager = getSystemService(Context.LOCATION_SERVICE) as LocationManager
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val action = intent?.action
        if (action == ACTION_START && !isRecording) {
            startRecording()
        } else if (action == ACTION_STOP && isRecording) {
            stopRecording()
            stopSelf()
        }
        return START_STICKY
    }

    private fun resetSensorCache() {
        currentLat = null; currentLon = null; currentAlt = null; currentMslAlt = null
        currentSpeedMps = null; currentGpsAccM = null; currentVertAccM = null
        currentSpeedAccMps = null; currentBearingDeg = null; currentBearingAccDeg = null
        currentSatellites = null; currentCn0Mean = null; currentCn0Max = null
        currentHeartRate = null; currentHeartRateAcc = null
        currentSkinTempC = null; currentOffBody = null
        currentLinAx = null; currentLinAy = null; currentLinAz = null
        currentRawAx = null; currentRawAy = null; currentRawAz = null
        currentGravX = null; currentGravY = null; currentGravZ = null
        currentGyroX = null; currentGyroY = null; currentGyroZDeg = null
        currentRotQx = null; currentRotQy = null; currentRotQz = null; currentRotQw = null
        currentMagQx = null; currentMagQy = null; currentMagQz = null; currentMagQw = null
        currentHeadingAccRad = null
        currentMagX = null; currentMagY = null; currentMagZ = null
        baselinePressureHpa = null; currentPressureHpa = null; currentBaroAltM = null

        liveHeartRate = null
        livePressureHpa = null
        liveBaroAltM = null
        liveSatellites = null
        liveSkinTempC = null
        livePointsCount = 0
        liveActiveSensorsCount = 0
    }

    private fun startRecording() {
        synchronized(telemetryArray) {
            while (telemetryArray.length() > 0) {
                telemetryArray.remove(telemetryArray.length() - 1)
            }
        }
        resetSensorCache()
        isRecording = true
        isRecordingActive = true
        startTimeMs = System.currentTimeMillis()
        lastEmitTsMs = 0L
        sessionId = "stint_${startTimeMs}"

        // 1. Foreground Notification
        createNotificationChannel()
        val notification = Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("🏎️ 卡丁車全頻遙測記錄中")
            .setContentText("正在採集 50Hz 9軸 IMU、氣壓高度、GNSS、心率與膚溫...")
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setOngoing(true)
            .build()
        startForeground(NOTIFICATION_ID, notification)

        // 2. Wake Lock
        val powerManager = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = powerManager.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "KartLogger::TelemetryWakeLock").apply {
            acquire(60 * 60 * 1000L) // Max 60 mins safeguard
        }

        // 3. Register Full-Spectrum Pixel Watch 4 Sensors
        var registeredCount = 0
        sensorManager?.let { sm ->
            fun reg(type: Int, delayUs: Int, key: String): Boolean {
                val s = sm.getDefaultSensor(type) ?: return false
                val ok = runCatching { sm.registerListener(this, s, delayUs) }.getOrDefault(false)
                sensorManifest.put(key, ok)
                if (ok) registeredCount++
                return ok
            }

            // High-Frequency 50Hz (20,000 us) Core Dynamics
            reg(Sensor.TYPE_LINEAR_ACCELERATION, 20_000, "linear_accel_50hz")
            reg(Sensor.TYPE_ACCELEROMETER, 20_000, "raw_accel_50hz")
            reg(Sensor.TYPE_GYROSCOPE, 20_000, "gyro_50hz")
            reg(Sensor.TYPE_GRAVITY, 20_000, "gravity_50hz")
            reg(Sensor.TYPE_GAME_ROTATION_VECTOR, 20_000, "game_rot_vec_50hz")

            // 25Hz (40,000 us) Geomagnetic & Heading Reference
            reg(Sensor.TYPE_ROTATION_VECTOR, 40_000, "rot_vec_25hz")
            reg(Sensor.TYPE_MAGNETIC_FIELD, 40_000, "magnetic_25hz")

            // Barometric Pressure Sensor (~16Hz / 62,500 us) for Track Elevation
            reg(Sensor.TYPE_PRESSURE, 62_500, "pressure_baro")

            // Physiological & Biometric Sensors
            reg(Sensor.TYPE_HEART_RATE, SensorManager.SENSOR_DELAY_FASTEST, "heart_rate")
            reg(34 /* TYPE_LOW_LATENCY_OFFBODY_DETECT */, SensorManager.SENSOR_DELAY_NORMAL, "off_body_detect")

            // Scan Vendor / Extended Sensors (Skin Temperature 65555 & Extended PPG)
            runCatching {
                val allSensors = sm.getSensorList(Sensor.TYPE_ALL)
                for (s in allSensors) {
                    val sType = s.stringType.lowercase()
                    if (s.type == 65555 || sType.contains("skin_temperature")) {
                        val ok = sm.registerListener(this, s, SensorManager.SENSOR_DELAY_NORMAL)
                        sensorManifest.put("skin_temperature", ok)
                        if (ok) registeredCount++
                    } else if (s.type == 131086 || sType.contains("heart_rate_extended")) {
                        val ok = sm.registerListener(this, s, SensorManager.SENSOR_DELAY_FASTEST)
                        sensorManifest.put("heart_rate_extended", ok)
                        if (ok) registeredCount++
                    }
                }
            }
        }

        // 4. Register High-Rate GPS Location & GNSS Status
        try {
            locationManager?.requestLocationUpdates(
                LocationManager.GPS_PROVIDER,
                200L, // Request fastest available GNSS fix rate
                0f,
                this
            )
            locationManager?.registerGnssStatusCallback(gnssCallback, mainHandler)
            sensorManifest.put("gnss_raw_status", true)
            registeredCount++
        } catch (e: SecurityException) {
            Log.e(TAG, "Location permission not granted: ${e.message}")
            sensorManifest.put("gnss_raw_status", false)
        }

        liveActiveSensorsCount = registeredCount
        Log.i(TAG, "Stint recording started: $sessionId with $registeredCount active sensor streams")
    }

    private fun stopRecording() {
        isRecording = false
        isRecordingActive = false
        wakeLock?.let {
            if (it.isHeld) it.release()
        }

        sensorManager?.unregisterListener(this)
        try {
            locationManager?.removeUpdates(this)
            locationManager?.unregisterGnssStatusCallback(gnssCallback)
        } catch (e: Exception) {
            Log.w(TAG, "Error unregistering location/GNSS: ${e.message}")
        }

        livePointsCount = telemetryArray.length()

        // Save session to compressed file
        val file = saveSessionToFile()
        lastSavedFilePath = file.absolutePath
        Log.i(TAG, "Stint recorded. Points: ${telemetryArray.length()}, file: ${file.absolutePath}")

        // Stream file to phone via Google Play Services ChannelClient
        DataLayerSync.sendStintToPhone(this, file)
    }

    private fun saveSessionToFile(): File {
        val root = JSONObject().apply {
            put("session_id", sessionId)
            put("device", "Pixel Watch 4")
            put("start_time", startTimeMs)
            put("sensor_manifest", sensorManifest)
            put("telemetry", telemetryArray)
        }

        val file = File(filesDir, "$sessionId.json.gz")
        FileOutputStream(file).use { fos ->
            GZIPOutputStream(fos).use { gzos ->
                gzos.write(root.toString().toByteArray(Charsets.UTF_8))
            }
        }
        return file
    }

    override fun onSensorChanged(event: SensorEvent?) {
        if (!isRecording || event == null || event.values.isEmpty()) return

        when (event.sensor.type) {
            Sensor.TYPE_HEART_RATE, 131086 -> {
                val hr = event.values[0].toInt()
                currentHeartRateAcc = event.accuracy
                if (hr > 30) {
                    currentHeartRate = hr
                    liveHeartRate = hr
                }
            }
            34 /* TYPE_LOW_LATENCY_OFFBODY_DETECT */ -> {
                // 1.0 = on-body, 0.0 = off-body
                currentOffBody = (event.values[0] == 0.0f)
            }
            65555 /* Skin Temperature */ -> {
                val temp = event.values[0]
                if (temp in 15.0f..48.0f) {
                    currentSkinTempC = temp
                    liveSkinTempC = temp
                }
            }
            Sensor.TYPE_PRESSURE -> {
                val p = event.values[0]
                if (p in 800.0f..1100.0f) {
                    currentPressureHpa = p
                    livePressureHpa = p
                    val base = baselinePressureHpa ?: p.also { baselinePressureHpa = it }
                    // Relative barometric altitude change in meters: 44330 * (1 - (P/P0)^(1/5.255))
                    val relAlt = (44330.0 * (1.0 - (p.toDouble() / base.toDouble()).pow(1.0 / 5.255))).toFloat()
                    currentBaroAltM = relAlt
                    liveBaroAltM = relAlt
                }
            }
            Sensor.TYPE_ACCELEROMETER -> {
                if (event.values.size >= 3) {
                    currentRawAx = event.values[0]
                    currentRawAy = event.values[1]
                    currentRawAz = event.values[2]
                }
            }
            Sensor.TYPE_GRAVITY -> {
                if (event.values.size >= 3) {
                    currentGravX = event.values[0]
                    currentGravY = event.values[1]
                    currentGravZ = event.values[2]
                }
            }
            Sensor.TYPE_GYROSCOPE -> {
                if (event.values.size >= 3) {
                    currentGyroX = event.values[0]
                    currentGyroY = event.values[1]
                    currentGyroZDeg = Math.toDegrees(event.values[2].toDouble())
                }
            }
            Sensor.TYPE_GAME_ROTATION_VECTOR -> {
                if (event.values.size >= 3) {
                    currentRotQx = event.values[0]
                    currentRotQy = event.values[1]
                    currentRotQz = event.values[2]
                    currentRotQw = if (event.values.size >= 4) event.values[3] else null
                }
            }
            Sensor.TYPE_ROTATION_VECTOR -> {
                if (event.values.size >= 3) {
                    currentMagQx = event.values[0]
                    currentMagQy = event.values[1]
                    currentMagQz = event.values[2]
                    if (event.values.size >= 4) currentMagQw = event.values[3]
                    if (event.values.size >= 5 && event.values[4] >= 0f) {
                        currentHeadingAccRad = event.values[4]
                    }
                }
            }
            Sensor.TYPE_MAGNETIC_FIELD -> {
                if (event.values.size >= 3) {
                    currentMagX = event.values[0]
                    currentMagY = event.values[1]
                    currentMagZ = event.values[2]
                }
            }
            Sensor.TYPE_LINEAR_ACCELERATION -> {
                if (event.values.size >= 3) {
                    currentLinAx = event.values[0]
                    currentLinAy = event.values[1]
                    currentLinAz = event.values[2]
                }
                val now = System.currentTimeMillis()
                // Throttle point emission to ~50Hz (>= 18ms interval)
                if (now - lastEmitTsMs >= 18L) {
                    lastEmitTsMs = now
                    emitTelemetryPoint(now)
                }
            }
            else -> {
                if (event.sensor.stringType.lowercase().contains("skin_temperature")) {
                    val temp = event.values[0]
                    if (temp in 15.0f..48.0f) {
                        currentSkinTempC = temp
                        liveSkinTempC = temp
                    }
                }
            }
        }
    }

    private fun emitTelemetryPoint(nowMs: Long) {
        val point = JSONObject().apply {
            put("ts", nowMs)
            // 1. GNSS & Location
            currentLat?.let { put("lat", it) }
            currentLon?.let { put("lon", it) }
            currentAlt?.let { put("alt", it) }
            currentMslAlt?.let { put("msl_alt", it) }
            currentSpeedMps?.let {
                put("speed_mps", it)
                put("speed_kmh", it * 3.6)
            }
            currentGpsAccM?.let { put("gps_acc_m", it) }
            currentVertAccM?.let { put("vert_acc_m", it) }
            currentSpeedAccMps?.let { put("speed_acc_mps", it) }
            currentBearingDeg?.let { put("bearing_deg", it) }
            currentBearingAccDeg?.let { put("bearing_acc_deg", it) }
            currentSatellites?.let { put("satellites", it) }
            currentCn0Mean?.let { put("cn0_mean", it) }
            currentCn0Max?.let { put("cn0_max", it) }

            // 2. Physiological & Biometric
            currentHeartRate?.let { put("hr", it) }
            currentHeartRateAcc?.let { put("hr_acc", it) }
            currentSkinTempC?.let { put("skin_temp_c", it) }
            currentOffBody?.let { put("off_body", it) }

            // 3. Linear & Raw Acceleration + Gravity
            currentLinAx?.let { put("accel_x", it) }
            currentLinAy?.let { put("accel_y", it) }
            currentLinAz?.let { put("accel_z", it) }
            currentRawAx?.let { put("raw_ax", it) }
            currentRawAy?.let { put("raw_ay", it) }
            currentRawAz?.let { put("raw_az", it) }
            currentGravX?.let { put("grav_x", it) }
            currentGravY?.let { put("grav_y", it) }
            currentGravZ?.let { put("grav_z", it) }

            // 4. Gyroscope & Attitude Quaternions
            currentGyroX?.let { put("gyro_x", it) }
            currentGyroY?.let { put("gyro_y", it) }
            currentGyroZDeg?.let { put("gyro_z", it) }
            currentRotQx?.let { put("rot_qx", it) }
            currentRotQy?.let { put("rot_qy", it) }
            currentRotQz?.let { put("rot_qz", it) }
            currentRotQw?.let { put("rot_qw", it) }
            currentMagQx?.let { put("mag_qx", it) }
            currentMagQy?.let { put("mag_qy", it) }
            currentMagQz?.let { put("mag_qz", it) }
            currentMagQw?.let { put("mag_qw", it) }
            currentHeadingAccRad?.let { put("heading_acc_rad", it) }
            currentMagX?.let { put("mag_x", it) }
            currentMagY?.let { put("mag_y", it) }
            currentMagZ?.let { put("mag_z", it) }

            // 5. Barometric Altimeter
            currentPressureHpa?.let { put("pressure_hpa", it) }
            currentBaroAltM?.let { put("baro_alt_m", it) }
        }
        synchronized(telemetryArray) {
            telemetryArray.put(point)
            livePointsCount = telemetryArray.length()
        }
    }

    override fun onLocationChanged(location: Location) {
        if (location.hasAccuracy()) {
            currentGpsAccM = location.accuracy
            // Discard severe indoor multipath outliers > 35m for position lock
            if (location.accuracy > 35.0f) {
                return
            }
        }
        currentLat = location.latitude
        currentLon = location.longitude
        if (location.hasAltitude()) {
            currentAlt = location.altitude
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE && location.hasMslAltitude()) {
            currentMslAlt = location.mslAltitudeMeters
        }
        if (location.hasVerticalAccuracy()) {
            currentVertAccM = location.verticalAccuracyMeters
        }
        if (location.hasSpeedAccuracy()) {
            currentSpeedAccMps = location.speedAccuracyMetersPerSecond
        }
        if (location.hasBearing()) {
            currentBearingDeg = location.bearing
        }
        if (location.hasBearingAccuracy()) {
            currentBearingAccDeg = location.bearingAccuracyDegrees
        }

        // Fallback GNSS extras if callback hasn't populated
        location.extras?.let { ext ->
            if (ext.containsKey("satellites")) {
                val sats = ext.getInt("satellites")
                if (sats > 0) {
                    currentSatellites = sats
                    liveSatellites = sats
                }
            }
            if (ext.containsKey("meanCn0")) {
                val mCn0 = ext.getInt("meanCn0").toFloat()
                if (mCn0 > 0f) currentCn0Mean = mCn0
            }
            if (ext.containsKey("maxCn0")) {
                val xCn0 = ext.getInt("maxCn0").toFloat()
                if (xCn0 > 0f) currentCn0Max = xCn0
            }
        }

        // Apply deadband: speeds under 1.2 m/s (~4.3 km/h) are stationary noise/GPS drift
        val rawSpeed = location.speed
        currentSpeedMps = if (rawSpeed < 1.2f) 0.0f else rawSpeed
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {
        if (sensor?.type == Sensor.TYPE_HEART_RATE) {
            currentHeartRateAcc = accuracy
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun createNotificationChannel() {
        val channel = NotificationChannel(
            CHANNEL_ID,
            "Kart Telemetry Service",
            NotificationManager.IMPORTANCE_LOW
        )
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(channel)
    }

    companion object {
        const val ACTION_START = "com.kart.telemetry.START"
        const val ACTION_STOP = "com.kart.telemetry.STOP"
        private const val CHANNEL_ID = "kart_telemetry_channel"
        private const val NOTIFICATION_ID = 1001

        @Volatile
        var isRecordingActive = false
        @Volatile
        var liveHeartRate: Int? = null
        @Volatile
        var livePressureHpa: Float? = null
        @Volatile
        var liveBaroAltM: Float? = null
        @Volatile
        var liveSatellites: Int? = null
        @Volatile
        var liveSkinTempC: Float? = null
        @Volatile
        var livePointsCount = 0
        @Volatile
        var liveActiveSensorsCount = 0
        @Volatile
        var lastSavedFilePath: String? = null
    }
}
