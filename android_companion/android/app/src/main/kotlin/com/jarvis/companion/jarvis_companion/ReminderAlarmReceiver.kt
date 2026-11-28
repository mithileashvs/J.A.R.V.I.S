package com.jarvis.companion.jarvis_companion

import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Build
import androidx.core.app.NotificationCompat
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

class ReminderAlarmReceiver : BroadcastReceiver() {
    companion object {
        const val CHANNEL_ID = "jarvis_reminders_channel"
        const val CHANNEL_NAME = "J.A.R.V.I.S. Reminders & Alerts"
        const val ACTION_ALARM_TRIGGER = "com.jarvis.companion.ALARM_TRIGGER"
        const val ACTION_ANSWER = "com.jarvis.companion.ACTION_ANSWER"
        const val ACTION_DECLINE = "com.jarvis.companion.ACTION_DECLINE"
        const val ACTION_SNOOZE = "com.jarvis.companion.ACTION_SNOOZE"
        const val ACTION_COMPLETE = "com.jarvis.companion.ACTION_COMPLETE"
        const val ACTION_DISMISS = "com.jarvis.companion.ACTION_DISMISS"
        const val FLUTTER_LIST_PREFIX = "VGhpcyBpcyB0aGUgcHJlZml4IGZvciBhIGxpc3Qu!"

        fun createNotificationChannel(context: Context, manager: NotificationManager) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                val existing = manager.getNotificationChannel(CHANNEL_ID)
                if (existing == null) {
                    val sound = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
                        ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)
                    val audioAttributes = AudioAttributes.Builder()
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .setUsage(AudioAttributes.USAGE_ALARM)
                        .build()

                    val channel = NotificationChannel(
                        CHANNEL_ID,
                        CHANNEL_NAME,
                        NotificationManager.IMPORTANCE_HIGH
                    ).apply {
                        description = "High-priority J.A.R.V.I.S. reminders with incoming-call style alerts"
                        enableVibration(true)
                        vibrationPattern = longArrayOf(0, 500, 200, 500, 200, 500)
                        setSound(sound, audioAttributes)
                        lockscreenVisibility = NotificationCompat.VISIBILITY_PUBLIC
                    }
                    manager.createNotificationChannel(channel)
                }
            }
        }
    }

    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action ?: return
        val reminderId = intent.getStringExtra("id") ?: ""
        val notificationId = intent.getIntExtra("notificationId", 1001)

        val notificationManager = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

        when (action) {
            ACTION_ALARM_TRIGGER -> {
                val title = intent.getStringExtra("title") ?: "Reminder"
                val details = intent.getStringExtra("details") ?: ""

                createNotificationChannel(context, notificationManager)

                // Full-screen incoming call intent pointing to MainActivity
                val fullScreenIntent = Intent(context, MainActivity::class.java).apply {
                    this.action = "INCOMING_CALL_REMINDER"
                    putExtra("id", reminderId)
                    putExtra("title", title)
                    putExtra("details", details)
                    flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
                }
                val fullScreenPendingIntent = PendingIntent.getActivity(
                    context,
                    notificationId,
                    fullScreenIntent,
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                )

                // Action: Answer (Opens activity to converse with JARVIS)
                val answerIntent = Intent(context, MainActivity::class.java).apply {
                    this.action = ACTION_ANSWER
                    putExtra("id", reminderId)
                    putExtra("title", title)
                    putExtra("details", details)
                    flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
                }
                val answerPendingIntent = PendingIntent.getActivity(
                    context,
                    notificationId + 1,
                    answerIntent,
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                )

                // Action: Decline
                val declineIntent = Intent(context, ReminderAlarmReceiver::class.java).apply {
                    this.action = ACTION_DECLINE
                    putExtra("id", reminderId)
                    putExtra("notificationId", notificationId)
                }
                val declinePendingIntent = PendingIntent.getBroadcast(
                    context,
                    notificationId + 2,
                    declineIntent,
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                )

                // Action: Snooze
                val snoozeIntent = Intent(context, ReminderAlarmReceiver::class.java).apply {
                    this.action = ACTION_SNOOZE
                    putExtra("id", reminderId)
                    putExtra("notificationId", notificationId)
                    putExtra("minutes", 10)
                }
                val snoozePendingIntent = PendingIntent.getBroadcast(
                    context,
                    notificationId + 3,
                    snoozeIntent,
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                )

                // Action: Complete
                val completeIntent = Intent(context, ReminderAlarmReceiver::class.java).apply {
                    this.action = ACTION_COMPLETE
                    putExtra("id", reminderId)
                    putExtra("notificationId", notificationId)
                }
                val completePendingIntent = PendingIntent.getBroadcast(
                    context,
                    notificationId + 4,
                    completeIntent,
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                )

                val alarmSound = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
                    ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)

                val notification = NotificationCompat.Builder(context, CHANNEL_ID)
                    .setSmallIcon(android.R.drawable.ic_popup_reminder)
                    .setContentTitle("J.A.R.V.I.S. Reminder: $title")
                    .setContentText(if (details.isNotEmpty()) details else "Scheduled alert is due.")
                    .setPriority(NotificationCompat.PRIORITY_MAX)
                    .setCategory(NotificationCompat.CATEGORY_CALL)
                    .setSound(alarmSound)
                    .setVibrate(longArrayOf(0, 500, 200, 500, 200, 500))
                    .setAutoCancel(true)
                    .setOngoing(true)
                    .setFullScreenIntent(fullScreenPendingIntent, true)
                    .addAction(android.R.drawable.ic_menu_call, "ANSWER", answerPendingIntent)
                    .addAction(android.R.drawable.ic_menu_close_clear_cancel, "DECLINE", declinePendingIntent)
                    .addAction(android.R.drawable.ic_popup_sync, "SNOOZE (10m)", snoozePendingIntent)
                    .addAction(android.R.drawable.checkbox_on_background, "COMPLETE", completePendingIntent)
                    .build()

                notificationManager.notify(notificationId, notification)

                // Forward event to running MainActivity if currently in memory
                MainActivity.forwardReminderAction("onAlarmTriggered", mapOf("id" to reminderId))
            }
            ACTION_DECLINE -> {
                notificationManager.cancel(notificationId)
                val forwarded = MainActivity.forwardReminderAction("onActionDecline", mapOf("id" to reminderId))
                if (!forwarded) {
                    handleNativeDecline(context, reminderId, notificationId)
                }
            }
            ACTION_SNOOZE -> {
                notificationManager.cancel(notificationId)
                val minutes = intent.getIntExtra("minutes", 10)
                val forwarded = MainActivity.forwardReminderAction(
                    "onActionSnooze",
                    mapOf("id" to reminderId, "minutes" to minutes)
                )
                if (!forwarded) {
                    handleNativeSnooze(context, reminderId, notificationId, minutes)
                }
            }
            ACTION_COMPLETE -> {
                notificationManager.cancel(notificationId)
                val forwarded = MainActivity.forwardReminderAction("onActionComplete", mapOf("id" to reminderId))
                if (!forwarded) {
                    handleNativeComplete(context, reminderId, notificationId)
                }
            }
            ACTION_DISMISS -> {
                notificationManager.cancel(notificationId)
                val forwarded = MainActivity.forwardReminderAction("onActionDismiss", mapOf("id" to reminderId))
                if (!forwarded) {
                    handleNativeDismiss(context, reminderId, notificationId)
                }
            }
        }
    }

    private fun getRemindersJsonArray(prefs: android.content.SharedPreferences): Pair<JSONArray?, Boolean> {
        val raw = prefs.getString("flutter.jarvis_companion_reminders", null) ?: return Pair(null, false)
        val hasPrefix = raw.startsWith(FLUTTER_LIST_PREFIX)
        val jsonStr = if (hasPrefix) raw.removePrefix(FLUTTER_LIST_PREFIX) else raw
        return try {
            Pair(JSONArray(jsonStr), hasPrefix)
        } catch (_: Exception) {
            Pair(null, false)
        }
    }

    private fun saveRemindersJsonArray(prefs: android.content.SharedPreferences, jsonArray: JSONArray, hadPrefix: Boolean) {
        val outStr = if (hadPrefix) FLUTTER_LIST_PREFIX + jsonArray.toString() else jsonArray.toString()
        prefs.edit().putString("flutter.jarvis_companion_reminders", outStr).apply()
    }

    private fun handleNativeSnooze(context: Context, reminderId: String, notificationId: Int, minutes: Int) {
        if (reminderId.isEmpty()) return
        try {
            val prefs = context.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE)
            val (jsonArray, hadPrefix) = getRemindersJsonArray(prefs)
            if (jsonArray == null) return

            val now = System.currentTimeMillis()
            val targetMs = now + (minutes * 60 * 1000L)
            val isoFormat = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US).apply {
                timeZone = TimeZone.getDefault()
            }
            val snoozedIso = isoFormat.format(Date(targetMs))

            var reminderTitle = "Reminder"
            var reminderDetails = ""

            for (i in 0 until jsonArray.length()) {
                val itemStr = jsonArray.optString(i)
                if (itemStr.isNullOrEmpty()) continue
                val obj = JSONObject(itemStr)
                if (obj.optString("id") == reminderId) {
                    obj.put("snoozedUntil", snoozedIso)
                    obj.put("status", "snoozed")
                    obj.put("isSynced", false)
                    reminderTitle = obj.optString("title", "Reminder")
                    reminderDetails = obj.optString("details", "")
                    jsonArray.put(i, obj.toString())
                    break
                }
            }

            saveRemindersJsonArray(prefs, jsonArray, hadPrefix)

            val alarmManager = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
            val alarmIntent = Intent(context, ReminderAlarmReceiver::class.java).apply {
                this.action = ACTION_ALARM_TRIGGER
                putExtra("id", reminderId)
                putExtra("title", reminderTitle)
                putExtra("details", reminderDetails)
                putExtra("notificationId", notificationId)
            }
            val pendingIntent = PendingIntent.getBroadcast(
                context,
                notificationId,
                alarmIntent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            )

            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    if (alarmManager.canScheduleExactAlarms()) {
                        alarmManager.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, targetMs, pendingIntent)
                    } else {
                        alarmManager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, targetMs, pendingIntent)
                    }
                } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                    alarmManager.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, targetMs, pendingIntent)
                } else {
                    alarmManager.setExact(AlarmManager.RTC_WAKEUP, targetMs, pendingIntent)
                }
            } catch (_: SecurityException) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                    alarmManager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, targetMs, pendingIntent)
                } else {
                    alarmManager.set(AlarmManager.RTC_WAKEUP, targetMs, pendingIntent)
                }
            }
        } catch (_: Exception) {}
    }

    private fun handleNativeComplete(context: Context, reminderId: String, notificationId: Int) {
        if (reminderId.isEmpty()) return
        try {
            val prefs = context.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE)
            val (jsonArray, hadPrefix) = getRemindersJsonArray(prefs)
            if (jsonArray == null) return

            for (i in 0 until jsonArray.length()) {
                val itemStr = jsonArray.optString(i)
                if (itemStr.isNullOrEmpty()) continue
                val obj = JSONObject(itemStr)
                if (obj.optString("id") == reminderId) {
                    obj.put("isCompleted", true)
                    obj.put("status", "completed")
                    obj.put("isSynced", false)
                    jsonArray.put(i, obj.toString())
                    break
                }
            }

            saveRemindersJsonArray(prefs, jsonArray, hadPrefix)

            val alarmManager = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
            val alarmIntent = Intent(context, ReminderAlarmReceiver::class.java).apply {
                this.action = ACTION_ALARM_TRIGGER
            }
            val pendingIntent = PendingIntent.getBroadcast(
                context,
                notificationId,
                alarmIntent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            )
            alarmManager.cancel(pendingIntent)
        } catch (_: Exception) {}
    }

    private fun handleNativeDecline(context: Context, reminderId: String, notificationId: Int) {
        handleNativeDismiss(context, reminderId, notificationId)
    }

    private fun handleNativeDismiss(context: Context, reminderId: String, notificationId: Int) {
        if (reminderId.isEmpty()) return
        try {
            val prefs = context.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE)
            val (jsonArray, hadPrefix) = getRemindersJsonArray(prefs)
            if (jsonArray == null) return

            for (i in 0 until jsonArray.length()) {
                val itemStr = jsonArray.optString(i)
                if (itemStr.isNullOrEmpty()) continue
                val obj = JSONObject(itemStr)
                if (obj.optString("id") == reminderId) {
                    obj.put("status", "dismissed")
                    obj.put("isSynced", false)
                    jsonArray.put(i, obj.toString())
                    break
                }
            }

            saveRemindersJsonArray(prefs, jsonArray, hadPrefix)

            val alarmManager = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
            val alarmIntent = Intent(context, ReminderAlarmReceiver::class.java).apply {
                this.action = ACTION_ALARM_TRIGGER
            }
            val pendingIntent = PendingIntent.getBroadcast(
                context,
                notificationId,
                alarmIntent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            )
            alarmManager.cancel(pendingIntent)
        } catch (_: Exception) {}
    }
}
