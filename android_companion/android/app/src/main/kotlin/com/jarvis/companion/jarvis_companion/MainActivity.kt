package com.jarvis.companion.jarvis_companion

import android.Manifest
import android.app.ActivityManager
import android.app.AlarmManager
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.media.AudioManager
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.AlarmClock
import android.provider.MediaStore
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.util.Locale

class MainActivity : FlutterActivity(), TextToSpeech.OnInitListener {
    companion object {
        private const val VOICE_CHANNEL = "com.jarvis.companion/voice"
        private const val REMINDERS_CHANNEL = "com.jarvis.companion/reminders"
        private const val DEVICE_CHANNEL = "com.jarvis.companion/device"
        private const val PERMISSION_REQUEST_RECORD_AUDIO = 2001
        private const val PERMISSION_REQUEST_POST_NOTIFICATIONS = 2002

        private var activeInstance: MainActivity? = null

        fun forwardReminderAction(method: String, args: Map<String, Any?>): Boolean {
            val instance = activeInstance ?: return false
            instance.runOnUiThread {
                instance.remindersChannel?.invokeMethod(method, args)
            }
            return true
        }
    }

    private var voiceChannel: MethodChannel? = null
    var remindersChannel: MethodChannel? = null
        private set
    private var deviceChannel: MethodChannel? = null
    private var isTorchOn = false

    private var tts: TextToSpeech? = null
    private var isTtsReady = false
    private var isBritishVoiceConfigured = false
    private var ttsVoiceStatus = "INITIALIZING"
    private var ttsStatusMessage = "Initializing Android Text-to-speech engine..."

    private var speechRecognizer: SpeechRecognizer? = null
    private var isListening = false
    private var pendingMicPermissionResult: MethodChannel.Result? = null
    private var pendingNotifPermissionResult: MethodChannel.Result? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        activeInstance = this
        val notificationManager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        ReminderAlarmReceiver.createNotificationChannel(this, notificationManager)
        handleIncomingIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIncomingIntent(intent)
    }

    private fun handleIncomingIntent(intent: Intent?) {
        val action = intent?.action ?: return
        val reminderId = intent.getStringExtra("id") ?: return

        when (action) {
            "INCOMING_CALL_REMINDER" -> {
                runOnUiThread {
                    remindersChannel?.invokeMethod("onAlarmTriggered", mapOf("id" to reminderId))
                }
            }
            ReminderAlarmReceiver.ACTION_ANSWER -> {
                runOnUiThread {
                    remindersChannel?.invokeMethod("onActionAnswer", mapOf("id" to reminderId))
                }
            }
        }
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)

        // Initialize Android TextToSpeech with British Male Voice preference
        tts = TextToSpeech(this, this)

        // Voice Channel
        voiceChannel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, VOICE_CHANNEL).apply {
            setMethodCallHandler { call, result ->
                when (call.method) {
                    "hasMicPermission" -> {
                        val granted = ContextCompat.checkSelfPermission(
                            this@MainActivity,
                            Manifest.permission.RECORD_AUDIO
                        ) == PackageManager.PERMISSION_GRANTED
                        result.success(granted)
                    }
                    "requestMicPermission" -> {
                        if (ContextCompat.checkSelfPermission(
                                this@MainActivity,
                                Manifest.permission.RECORD_AUDIO
                            ) == PackageManager.PERMISSION_GRANTED
                        ) {
                            result.success(true)
                        } else {
                            pendingMicPermissionResult = result
                            ActivityCompat.requestPermissions(
                                this@MainActivity,
                                arrayOf(Manifest.permission.RECORD_AUDIO),
                                PERMISSION_REQUEST_RECORD_AUDIO
                            )
                        }
                    }
                    "startListening" -> {
                        handleStartListening(result)
                    }
                    "stopListening" -> {
                        handleStopListening(result)
                    }
                    "isListening" -> {
                        result.success(isListening)
                    }
                    "speak" -> {
                        val text = call.argument<String>("text") ?: ""
                        handleSpeak(text, result)
                    }
                    "stopSpeaking" -> {
                        tts?.stop()
                        result.success(true)
                    }
                    "getVoiceStatus" -> {
                        val statusMap = mapOf(
                            "isReady" to isTtsReady,
                            "isBritish" to isBritishVoiceConfigured,
                            "status" to ttsVoiceStatus,
                            "message" to ttsStatusMessage,
                            "voiceName" to (tts?.voice?.name ?: ""),
                            "locale" to (tts?.voice?.locale?.toLanguageTag() ?: (if (isBritishVoiceConfigured) "en-GB" else ""))
                        )
                        result.success(statusMap)
                    }
                    "openTtsSettings" -> {
                        try {
                            val intent = Intent("com.android.settings.TTS_SETTINGS").apply {
                                flags = Intent.FLAG_ACTIVITY_NEW_TASK
                            }
                            startActivity(intent)
                            result.success(true)
                        } catch (_: Exception) {
                            try {
                                val installIntent = Intent(TextToSpeech.Engine.ACTION_INSTALL_TTS_DATA).apply {
                                    flags = Intent.FLAG_ACTIVITY_NEW_TASK
                                }
                                startActivity(installIntent)
                                result.success(true)
                            } catch (e: Exception) {
                                result.error("SETTINGS_ERROR", "Could not open Text-to-speech settings: ${e.message}", null)
                            }
                        }
                    }
                    else -> result.notImplemented()
                }
            }
        }

        // Reminders & Exact Alarm Channel
        remindersChannel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, REMINDERS_CHANNEL).apply {
            setMethodCallHandler { call, result ->
                when (call.method) {
                    "scheduleAlarm" -> {
                        handleScheduleAlarm(call, result)
                    }
                    "cancelAlarm" -> {
                        handleCancelAlarm(call, result)
                    }
                    "canScheduleExactAlarms" -> {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                            val alarmManager = getSystemService(Context.ALARM_SERVICE) as AlarmManager
                            result.success(alarmManager.canScheduleExactAlarms())
                        } else {
                            result.success(true)
                        }
                    }
                    "hasNotificationPermission" -> {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                            val granted = ContextCompat.checkSelfPermission(
                                this@MainActivity,
                                Manifest.permission.POST_NOTIFICATIONS
                            ) == PackageManager.PERMISSION_GRANTED
                            result.success(granted)
                        } else {
                            result.success(true)
                        }
                    }
                    "requestNotificationPermission" -> {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                            if (ContextCompat.checkSelfPermission(
                                    this@MainActivity,
                                    Manifest.permission.POST_NOTIFICATIONS
                                ) == PackageManager.PERMISSION_GRANTED
                            ) {
                                result.success(true)
                            } else {
                                pendingNotifPermissionResult = result
                                ActivityCompat.requestPermissions(
                                    this@MainActivity,
                                    arrayOf(Manifest.permission.POST_NOTIFICATIONS),
                                    PERMISSION_REQUEST_POST_NOTIFICATIONS
                                )
                            }
                        } else {
                            result.success(true)
                        }
                    }
                    else -> result.notImplemented()
                }
            }
        }

        // Device Automation Channel (Local/Offline)
        deviceChannel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, DEVICE_CHANNEL).apply {
            setMethodCallHandler { call, result ->
                when (call.method) {
                    "getBatteryStatus" -> handleGetBatteryStatus(result)
                    "toggleFlashlight" -> handleToggleFlashlight(call, result)
                    "isFlashlightOn" -> result.success(isTorchOn)
                    "getVolume" -> handleGetVolume(result)
                    "setVolume" -> handleSetVolume(call, result)
                    "setRingerMode" -> handleSetRingerMode(call, result)
                    "setSystemAlarm" -> handleSetSystemAlarm(call, result)
                    "setSystemTimer" -> handleSetSystemTimer(call, result)
                    "launchApp" -> handleLaunchApp(call, result)
                    "openDialer" -> handleOpenDialer(call, result)
                    "getDeviceMemoryInfo" -> handleGetDeviceMemoryInfo(result)
                    // Strict Privacy Boundary & Phone Health Removal Enforcement
                    "browseFiles", "readFile", "listFiles", "scanStorage", "readStorage",
                    "getPhotos", "getDownloads", "getDocuments", "readClipboard", "captureScreenshot",
                    "getBatteryHealth", "getPhoneTemperature", "getStorageUsage", "getBatteryDrain" -> {
                        result.error(
                            "PRIVACY_BOUNDARY_VIOLATION",
                            "Access to personal files, storage, clipboard, screenshots, or phone health monitoring is strictly prohibited.",
                            null
                        )
                    }
                    else -> result.notImplemented()
                }
            }
        }
    }

    override fun onInit(status: Int) {
        if (status == TextToSpeech.SUCCESS) {
            val ukLocale = Locale.UK
            var langResult = tts?.setLanguage(ukLocale) ?: TextToSpeech.LANG_NOT_SUPPORTED
            var usingFallbackLocale = false

            // If UK voice assets are missing on the device, fallback smoothly to US/default English
            if (langResult < TextToSpeech.LANG_AVAILABLE) {
                val fallbackLocales = listOf(Locale.US, Locale.ENGLISH, Locale.getDefault())
                for (fallback in fallbackLocales) {
                    val fbRes = tts?.setLanguage(fallback) ?: TextToSpeech.LANG_NOT_SUPPORTED
                    if (fbRes >= TextToSpeech.LANG_AVAILABLE) {
                        langResult = fbRes
                        usingFallbackLocale = true
                        break
                    }
                }
            }

            when {
                langResult >= TextToSpeech.LANG_AVAILABLE -> {
                    var voiceConfigured = false
                    try {
                        val voices = tts?.voices
                        if (voices != null && voices.isNotEmpty()) {
                            val candidateVoices = voices.filter { v ->
                                val matchesLang = if (usingFallbackLocale) {
                                    v.locale.language.equals("en", ignoreCase = true) || v.locale == Locale.getDefault()
                                } else {
                                    (v.locale.language.equals("en", ignoreCase = true) &&
                                     v.locale.country.equals("GB", ignoreCase = true)) ||
                                    v.locale == Locale.UK ||
                                    v.locale.toLanguageTag().equals("en-GB", ignoreCase = true) ||
                                    v.name.contains("en-gb", ignoreCase = true) ||
                                    v.name.contains("en_gb", ignoreCase = true)
                                }
                                val notInstalled = v.features?.contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED) == true
                                matchesLang && !notInstalled
                            }

                            if (candidateVoices.isNotEmpty()) {
                                val explicitMale = candidateVoices.firstOrNull { v ->
                                    v.name.contains("male", ignoreCase = true) ||
                                    v.features?.any { it.contains("male", ignoreCase = true) } == true
                                }
                                val selectedVoice = explicitMale ?: candidateVoices.firstOrNull { v ->
                                    !v.name.contains("female", ignoreCase = true)
                                } ?: candidateVoices.first()

                                val setRes = tts?.setVoice(selectedVoice)
                                if (setRes == TextToSpeech.SUCCESS) {
                                    voiceConfigured = true
                                    isBritishVoiceConfigured = true
                                    isTtsReady = true
                                    ttsVoiceStatus = "READY"
                                    ttsStatusMessage = "Ready: ${selectedVoice.name}"
                                }
                            }
                        }
                    } catch (_: Exception) {}

                    if (!voiceConfigured) {
                        isBritishVoiceConfigured = true
                        isTtsReady = true
                        ttsVoiceStatus = "READY"
                        ttsStatusMessage = if (usingFallbackLocale) "Ready: English standard active" else "Ready: English (United Kingdom) active"
                    }
                    try {
                        tts?.setPitch(0.92f) // Butler tone
                    } catch (_: Exception) {}
                }
                langResult == TextToSpeech.LANG_MISSING_DATA -> {
                    isTtsReady = false
                    isBritishVoiceConfigured = false
                    ttsVoiceStatus = "MISSING_DATA"
                    ttsStatusMessage = "English voice data is not installed. Please install English voice data in Android Text-to-speech settings."
                }
                langResult == TextToSpeech.LANG_NOT_SUPPORTED -> {
                    isTtsReady = false
                    isBritishVoiceConfigured = false
                    ttsVoiceStatus = "NOT_SUPPORTED"
                    ttsStatusMessage = "English is not supported by the current Text-to-speech engine."
                }
                else -> {
                    isTtsReady = false
                    isBritishVoiceConfigured = false
                    ttsVoiceStatus = "LANG_UNAVAILABLE"
                    ttsStatusMessage = "English voice is unavailable (code $langResult)."
                }
            }

            tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(utteranceId: String?) {
                    runOnUiThread {
                        voiceChannel?.invokeMethod("onTtsStart", utteranceId)
                    }
                }
                override fun onDone(utteranceId: String?) {
                    runOnUiThread {
                        voiceChannel?.invokeMethod("onTtsDone", utteranceId)
                    }
                }
                override fun onError(utteranceId: String?) {
                    runOnUiThread {
                        voiceChannel?.invokeMethod("onTtsError", utteranceId)
                    }
                }
            })
        } else {
            isTtsReady = false
            isBritishVoiceConfigured = false
            ttsVoiceStatus = "INIT_FAILED"
            ttsStatusMessage = "Android Text-to-speech initialization failed (code $status)."
        }
    }

    private fun handleSpeak(text: String, result: MethodChannel.Result) {
        if (!isTtsReady || tts == null) {
            result.error(
                "TTS_NOT_READY",
                "Text-to-speech engine is not ready. $ttsStatusMessage",
                mapOf("status" to ttsVoiceStatus, "message" to ttsStatusMessage)
            )
            return
        }
        val utteranceId = "jarvis_tts_${System.currentTimeMillis()}"
        val res = tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, utteranceId)
        if (res == TextToSpeech.SUCCESS) {
            result.success(true)
        } else {
            result.error("TTS_ERROR", "Failed to synthesize speech.", null)
        }
    }

    private fun handleScheduleAlarm(call: MethodCall, result: MethodChannel.Result) {
        try {
            val id = call.argument<String>("id") ?: ""
            val title = call.argument<String>("title") ?: "Reminder"
            val details = call.argument<String>("details") ?: ""
            val dueTimeMs = (call.argument<Number>("dueTimeMs"))?.toLong() ?: System.currentTimeMillis()
            val notificationId = call.argument<Int>("notificationId") ?: (id.hashCode().and(0x7fffffff))

            val alarmManager = getSystemService(Context.ALARM_SERVICE) as AlarmManager

            val intent = Intent(this, ReminderAlarmReceiver::class.java).apply {
                action = ReminderAlarmReceiver.ACTION_ALARM_TRIGGER
                putExtra("id", id)
                putExtra("title", title)
                putExtra("details", details)
                putExtra("notificationId", notificationId)
            }

            val pendingIntent = PendingIntent.getBroadcast(
                this,
                notificationId,
                intent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            )

            val now = System.currentTimeMillis()
            val targetMs = if (dueTimeMs <= now) now + 1000 else dueTimeMs

            var isExact = true
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    if (alarmManager.canScheduleExactAlarms()) {
                        alarmManager.setExactAndAllowWhileIdle(
                            AlarmManager.RTC_WAKEUP,
                            targetMs,
                            pendingIntent
                        )
                    } else {
                        isExact = false
                        alarmManager.setAndAllowWhileIdle(
                            AlarmManager.RTC_WAKEUP,
                            targetMs,
                            pendingIntent
                        )
                    }
                } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                    alarmManager.setExactAndAllowWhileIdle(
                        AlarmManager.RTC_WAKEUP,
                        targetMs,
                        pendingIntent
                    )
                } else {
                    alarmManager.setExact(
                        AlarmManager.RTC_WAKEUP,
                        targetMs,
                        pendingIntent
                    )
                }
            } catch (_: SecurityException) {
                isExact = false
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                    alarmManager.setAndAllowWhileIdle(
                        AlarmManager.RTC_WAKEUP,
                        targetMs,
                        pendingIntent
                    )
                } else {
                    alarmManager.set(
                        AlarmManager.RTC_WAKEUP,
                        targetMs,
                        pendingIntent
                    )
                }
            }

            result.success(mapOf("success" to true, "isExact" to isExact))
        } catch (e: Exception) {
            result.error("SCHEDULE_ALARM_FAILED", "Failed to schedule exact alarm: ${e.message}", null)
        }
    }

    private fun handleCancelAlarm(call: MethodCall, result: MethodChannel.Result) {
        try {
            val notificationId = call.argument<Int>("notificationId") ?: 0
            val alarmManager = getSystemService(Context.ALARM_SERVICE) as AlarmManager

            val intent = Intent(this, ReminderAlarmReceiver::class.java).apply {
                action = ReminderAlarmReceiver.ACTION_ALARM_TRIGGER
            }

            val pendingIntent = PendingIntent.getBroadcast(
                this,
                notificationId,
                intent,
                PendingIntent.FLAG_NO_CREATE or PendingIntent.FLAG_IMMUTABLE
            )

            if (pendingIntent != null) {
                alarmManager.cancel(pendingIntent)
                pendingIntent.cancel()
            }

            result.success(true)
        } catch (e: Exception) {
            result.error("CANCEL_ALARM_FAILED", "Failed to cancel exact alarm: ${e.message}", null)
        }
    }

    private fun handleStartListening(result: MethodChannel.Result) {
        val hasPermission = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED

        if (!hasPermission) {
            result.error("PERMISSION_DENIED", "Microphone permission not granted.", null)
            return
        }

        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            result.error("STT_UNAVAILABLE", "Speech recognition service not available on this device.", null)
            return
        }

        runOnUiThread {
            try {
                if (speechRecognizer == null) {
                    speechRecognizer = SpeechRecognizer.createSpeechRecognizer(this)
                    speechRecognizer?.setRecognitionListener(object : RecognitionListener {
                        override fun onReadyForSpeech(params: Bundle?) {
                            voiceChannel?.invokeMethod("onListeningStarted", null)
                        }
                        override fun onBeginningOfSpeech() {}
                        override fun onRmsChanged(rmsdB: Float) {}
                        override fun onBufferReceived(buffer: ByteArray?) {}
                        override fun onEndOfSpeech() {
                            isListening = false
                            voiceChannel?.invokeMethod("onListeningEnded", null)
                        }
                        override fun onError(error: Int) {
                            isListening = false
                            val errorMsg = when (error) {
                                SpeechRecognizer.ERROR_AUDIO -> "Audio recording error"
                                SpeechRecognizer.ERROR_CLIENT -> "Client error"
                                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Insufficient permissions"
                                SpeechRecognizer.ERROR_NETWORK,
                                SpeechRecognizer.ERROR_NETWORK_TIMEOUT ->
                                    "Network required for cloud recognition. To enable offline speech input, please ensure offline English voice data is downloaded in Google Speech Services settings."
                                SpeechRecognizer.ERROR_NO_MATCH -> "No speech recognized"
                                SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> "Recognition service busy"
                                SpeechRecognizer.ERROR_SERVER -> "Server error"
                                SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "No speech input timeout"
                                else -> "Speech recognition error code: $error"
                            }
                            voiceChannel?.invokeMethod("onSpeechError", errorMsg)
                        }
                        override fun onResults(results: Bundle?) {
                            isListening = false
                            val matches = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                            val recognizedText = matches?.firstOrNull() ?: ""
                            voiceChannel?.invokeMethod("onSpeechResult", recognizedText)
                        }
                        override fun onPartialResults(partialResults: Bundle?) {
                            val matches = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                            val partialText = matches?.firstOrNull() ?: ""
                            voiceChannel?.invokeMethod("onSpeechPartial", partialText)
                        }
                        override fun onEvent(eventType: Int, params: Bundle?) {}
                    })
                }

                val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault())
                    putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                    putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
                }

                speechRecognizer?.startListening(intent)
                isListening = true
                result.success(true)
            } catch (e: Exception) {
                isListening = false
                result.error("STT_START_FAILED", "Failed to start speech recognizer: ${e.message}", null)
            }
        }
    }

    private fun handleGetBatteryStatus(result: MethodChannel.Result) {
        try {
            val ifilter = IntentFilter(Intent.ACTION_BATTERY_CHANGED)
            val batteryStatus: Intent? = registerReceiver(null, ifilter)
            val level: Int = batteryStatus?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
            val scale: Int = batteryStatus?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
            val batteryPct: Float = if (level >= 0 && scale > 0) (level * 100 / scale.toFloat()) else -1f
            val status: Int = batteryStatus?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
            val isCharging: Boolean = status == BatteryManager.BATTERY_STATUS_CHARGING ||
                    status == BatteryManager.BATTERY_STATUS_FULL
            val powerManager = getSystemService(Context.POWER_SERVICE) as? PowerManager
            val isPowerSave = powerManager?.isPowerSaveMode ?: false

            val statusStr = when (status) {
                BatteryManager.BATTERY_STATUS_CHARGING -> "CHARGING"
                BatteryManager.BATTERY_STATUS_FULL -> "FULL"
                BatteryManager.BATTERY_STATUS_DISCHARGING -> "DISCHARGING"
                BatteryManager.BATTERY_STATUS_NOT_CHARGING -> "NOT_CHARGING"
                else -> "UNKNOWN"
            }

            result.success(mapOf(
                "level" to batteryPct.toInt(),
                "isCharging" to isCharging,
                "isPowerSave" to isPowerSave,
                "status" to statusStr
            ))
        } catch (e: Exception) {
            result.error("BATTERY_ERROR", "Failed to retrieve battery status: ${e.message}", null)
        }
    }

    private fun handleToggleFlashlight(call: MethodCall, result: MethodChannel.Result) {
        val cameraManager = getSystemService(Context.CAMERA_SERVICE) as? CameraManager
        if (cameraManager == null) {
            result.error("CAMERA_SERVICE_UNAVAILABLE", "Camera service not found on this device.", null)
            return
        }
        val targetState = call.argument<Boolean>("enabled") ?: !isTorchOn
        try {
            val cameraId = cameraManager.cameraIdList.firstOrNull { id ->
                val chars = cameraManager.getCameraCharacteristics(id)
                chars.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
            }
            if (cameraId != null) {
                cameraManager.setTorchMode(cameraId, targetState)
                isTorchOn = targetState
                result.success(mapOf("enabled" to targetState, "isAvailable" to true))
            } else {
                result.error("NO_FLASH", "Device does not have a supported camera flash.", null)
            }
        } catch (e: Exception) {
            result.error("FLASH_ERROR", "Failed to toggle flashlight: ${e.message}", null)
        }
    }

    private fun handleGetVolume(result: MethodChannel.Result) {
        val audioManager = getSystemService(Context.AUDIO_SERVICE) as? AudioManager
        if (audioManager == null) {
            result.error("AUDIO_UNAVAILABLE", "Audio service unavailable.", null)
            return
        }
        val mediaVol = audioManager.getStreamVolume(AudioManager.STREAM_MUSIC)
        val maxMediaVol = audioManager.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
        val ringVol = audioManager.getStreamVolume(AudioManager.STREAM_RING)
        val maxRingVol = audioManager.getStreamMaxVolume(AudioManager.STREAM_RING)
        val ringerMode = when (audioManager.ringerMode) {
            AudioManager.RINGER_MODE_SILENT -> "SILENT"
            AudioManager.RINGER_MODE_VIBRATE -> "VIBRATE"
            else -> "NORMAL"
        }
        result.success(mapOf(
            "mediaVolume" to (if (maxMediaVol > 0) mediaVol.toFloat() / maxMediaVol else 0f),
            "ringVolume" to (if (maxRingVol > 0) ringVol.toFloat() / maxRingVol else 0f),
            "ringerMode" to ringerMode
        ))
    }

    private fun handleSetVolume(call: MethodCall, result: MethodChannel.Result) {
        val audioManager = getSystemService(Context.AUDIO_SERVICE) as? AudioManager
        if (audioManager == null) {
            result.error("AUDIO_UNAVAILABLE", "Audio service unavailable.", null)
            return
        }
        val level = call.argument<Double>("level") ?: 0.5
        val streamType = if (call.argument<String>("stream") == "ring") AudioManager.STREAM_RING else AudioManager.STREAM_MUSIC
        val max = audioManager.getStreamMaxVolume(streamType)
        val target = (level.coerceIn(0.0, 1.0) * max).toInt()
        audioManager.setStreamVolume(streamType, target, AudioManager.FLAG_SHOW_UI)
        result.success(true)
    }

    private fun handleSetRingerMode(call: MethodCall, result: MethodChannel.Result) {
        val audioManager = getSystemService(Context.AUDIO_SERVICE) as? AudioManager
        if (audioManager == null) {
            result.error("AUDIO_UNAVAILABLE", "Audio service unavailable.", null)
            return
        }
        val modeStr = call.argument<String>("mode")?.lowercase() ?: "normal"
        when (modeStr) {
            "silent" -> audioManager.ringerMode = AudioManager.RINGER_MODE_SILENT
            "vibrate" -> audioManager.ringerMode = AudioManager.RINGER_MODE_VIBRATE
            else -> audioManager.ringerMode = AudioManager.RINGER_MODE_NORMAL
        }
        result.success(true)
    }

    private fun handleSetSystemAlarm(call: MethodCall, result: MethodChannel.Result) {
        try {
            val hour = call.argument<Int>("hour") ?: 8
            val minute = call.argument<Int>("minute") ?: 0
            val title = call.argument<String>("title") ?: "Alarm"
            val skipUi = call.argument<Boolean>("skipUi") ?: true

            val intent = Intent(AlarmClock.ACTION_SET_ALARM).apply {
                putExtra(AlarmClock.EXTRA_HOUR, hour)
                putExtra(AlarmClock.EXTRA_MINUTES, minute)
                putExtra(AlarmClock.EXTRA_MESSAGE, title)
                putExtra(AlarmClock.EXTRA_SKIP_UI, skipUi)
                flags = Intent.FLAG_ACTIVITY_NEW_TASK
            }
            if (intent.resolveActivity(packageManager) != null) {
                startActivity(intent)
                result.success(mapOf("success" to true, "message" to "Alarm scheduled for ${String.format("%02d:%02d", hour, minute)}."))
            } else {
                result.error("NO_ALARM_APP", "No system alarm application found on device.", null)
            }
        } catch (e: Exception) {
            result.error("SET_ALARM_FAILED", "Could not set alarm: ${e.message}", null)
        }
    }

    private fun handleSetSystemTimer(call: MethodCall, result: MethodChannel.Result) {
        try {
            val seconds = call.argument<Int>("seconds") ?: 60
            val title = call.argument<String>("title") ?: "Timer"
            val skipUi = call.argument<Boolean>("skipUi") ?: true

            val intent = Intent(AlarmClock.ACTION_SET_TIMER).apply {
                putExtra(AlarmClock.EXTRA_LENGTH, seconds)
                putExtra(AlarmClock.EXTRA_MESSAGE, title)
                putExtra(AlarmClock.EXTRA_SKIP_UI, skipUi)
                flags = Intent.FLAG_ACTIVITY_NEW_TASK
            }
            if (intent.resolveActivity(packageManager) != null) {
                startActivity(intent)
                result.success(mapOf("success" to true, "message" to "Timer set for $seconds seconds."))
            } else {
                result.error("NO_TIMER_APP", "No system timer application found on device.", null)
            }
        } catch (e: Exception) {
            result.error("SET_TIMER_FAILED", "Could not set timer: ${e.message}", null)
        }
    }

    private fun handleLaunchApp(call: MethodCall, result: MethodChannel.Result) {
        val appName = call.argument<String>("app")?.trim()?.lowercase() ?: ""
        if (appName.isEmpty()) {
            result.error("INVALID_APP", "Application name cannot be empty.", null)
            return
        }

        var targetIntent: Intent? = null
        when (appName) {
            "camera" -> targetIntent = Intent(MediaStore.ACTION_IMAGE_CAPTURE)
            "settings" -> targetIntent = Intent(android.provider.Settings.ACTION_SETTINGS)
            "calculator", "calc" -> {
                targetIntent = packageManager.getLaunchIntentForPackage("com.google.android.calculator")
                    ?: packageManager.getLaunchIntentForPackage("com.android.calculator2")
                    ?: Intent(Intent.ACTION_MAIN).apply { addCategory(Intent.CATEGORY_APP_CALCULATOR) }
            }
            "clock", "alarms" -> {
                targetIntent = packageManager.getLaunchIntentForPackage("com.google.android.deskclock")
                    ?: packageManager.getLaunchIntentForPackage("com.android.deskclock")
            }
            "calendar" -> targetIntent = Intent(Intent.ACTION_MAIN).apply { addCategory(Intent.CATEGORY_APP_CALENDAR) }
            "maps" -> targetIntent = Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q="))
            "browser", "chrome" -> targetIntent = Intent(Intent.ACTION_MAIN).apply { addCategory(Intent.CATEGORY_APP_BROWSER) }
            "dialer", "phone" -> targetIntent = Intent(Intent.ACTION_DIAL)
            "contacts" -> targetIntent = Intent(Intent.ACTION_MAIN).apply { addCategory(Intent.CATEGORY_APP_CONTACTS) }
            "gallery", "photos" -> targetIntent = Intent(Intent.ACTION_MAIN).apply { addCategory(Intent.CATEGORY_APP_GALLERY) }
            else -> {
                targetIntent = packageManager.getLaunchIntentForPackage(appName)
            }
        }

        if (targetIntent != null) {
            try {
                targetIntent.flags = Intent.FLAG_ACTIVITY_NEW_TASK
                startActivity(targetIntent)
                result.success(mapOf("success" to true, "app" to appName))
                return
            } catch (e: Exception) {
                result.error("LAUNCH_FAILED", "Failed to launch $appName: ${e.message}", null)
                return
            }
        }

        result.error("APP_NOT_FOUND", "Could not find an installed application matching '$appName'.", null)
    }

    private fun handleOpenDialer(call: MethodCall, result: MethodChannel.Result) {
        try {
            val phone = call.argument<String>("phone")?.trim() ?: ""
            val uri = if (phone.isNotEmpty()) Uri.parse("tel:${Uri.encode(phone)}") else Uri.parse("tel:")
            val intent = Intent(Intent.ACTION_DIAL, uri).apply {
                flags = Intent.FLAG_ACTIVITY_NEW_TASK
            }
            startActivity(intent)
            result.success(true)
        } catch (e: Exception) {
            result.error("DIALER_FAILED", "Failed to open phone dialer: ${e.message}", null)
        }
    }

    private fun handleGetDeviceMemoryInfo(result: MethodChannel.Result) {
        try {
            val actManager = getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
            val memInfo = ActivityManager.MemoryInfo()
            actManager.getMemoryInfo(memInfo)
            val availMb = memInfo.availMem / (1024 * 1024)
            val totalMb = memInfo.totalMem / (1024 * 1024)
            result.success(mapOf(
                "availMemMb" to availMb,
                "totalMemMb" to totalMb,
                "lowMemory" to memInfo.lowMemory,
                "sdkVersion" to Build.VERSION.SDK_INT,
                "deviceModel" to "${Build.MANUFACTURER} ${Build.MODEL}"
            ))
        } catch (e: Exception) {
            result.error("MEM_ERROR", "Failed to get memory info: ${e.message}", null)
        }
    }

    private fun handleStopListening(result: MethodChannel.Result) {
        runOnUiThread {
            try {
                speechRecognizer?.stopListening()
                isListening = false
                result.success(true)
            } catch (e: Exception) {
                result.error("STT_STOP_FAILED", "Failed to stop speech recognizer: ${e.message}", null)
            }
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        when (requestCode) {
            PERMISSION_REQUEST_RECORD_AUDIO -> {
                val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
                pendingMicPermissionResult?.success(granted)
                pendingMicPermissionResult = null
            }
            PERMISSION_REQUEST_POST_NOTIFICATIONS -> {
                val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
                pendingNotifPermissionResult?.success(granted)
                pendingNotifPermissionResult = null
            }
        }
    }

    override fun onDestroy() {
        if (activeInstance == this) {
            activeInstance = null
        }
        tts?.shutdown()
        speechRecognizer?.destroy()
        super.onDestroy()
    }
}
