package com.jarvis.companion.jarvis_companion

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone

class BootReceiver : BroadcastReceiver() {
    companion object {
        private const val FLUTTER_LIST_PREFIX = "VGhpcyBpcyB0aGUgcHJlZml4IGZvciBhIGxpc3Qu!"

        fun parseIsoTimestamp(dueTimeStr: String): Long? {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                try {
                    return java.time.Instant.parse(dueTimeStr).toEpochMilli()
                } catch (_: Exception) {}
                try {
                    val cleanStr = dueTimeStr.replace("Z", "").substringBefore(".")
                    return java.time.LocalDateTime.parse(cleanStr)
                        .atZone(java.time.ZoneId.systemDefault())
                        .toInstant()
                        .toEpochMilli()
                } catch (_: Exception) {}
            }
            val patterns = arrayOf(
                "yyyy-MM-dd'T'HH:mm:ss",
                "yyyy-MM-dd'T'HH:mm",
                "yyyy-MM-dd HH:mm:ss"
            )
            for (pattern in patterns) {
                try {
                    val sdf = SimpleDateFormat(pattern, Locale.US).apply {
                        timeZone = TimeZone.getDefault()
                    }
                    val cleanStr = dueTimeStr.replace("Z", "").substringBefore(".")
                    val d = sdf.parse(cleanStr)
                    if (d != null) return d.time
                } catch (_: Exception) {}
            }
            return null
        }
    }

    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action ?: return
        if (action == Intent.ACTION_BOOT_COMPLETED ||
            action == "android.intent.action.QUICKBOOT_POWERON" ||
            action == "com.htc.intent.action.QUICKBOOT_POWERON"
        ) {
            rescheduleRemindersAfterBoot(context)
        }
    }

    private fun rescheduleRemindersAfterBoot(context: Context) {
        try {
            // Flutter shared_preferences stores data under "FlutterSharedPreferences" with "flutter." prefix
            val prefs = context.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE)
            val jsonListRaw = prefs.getString("flutter.jarvis_companion_reminders", null) ?: return

            // Strip Flutter SharedPreferences list prefix if present
            val jsonStr = if (jsonListRaw.startsWith(FLUTTER_LIST_PREFIX)) {
                jsonListRaw.removePrefix(FLUTTER_LIST_PREFIX)
            } else {
                jsonListRaw
            }

            val jsonArray = JSONArray(jsonStr)
            val alarmManager = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager

            val now = System.currentTimeMillis()

            for (i in 0 until jsonArray.length()) {
                val itemStr = jsonArray.optString(i)
                if (itemStr.isNullOrEmpty()) continue

                val obj = JSONObject(itemStr)
                val isCompleted = obj.optBoolean("isCompleted", false)
                val status = obj.optString("status", "pending")
                if (isCompleted || status == "completed") continue

                val id = obj.optString("id", "")
                val title = obj.optString("title", "Reminder")
                val details = obj.optString("details", "")
                val notificationId = obj.optInt("notificationId", (id.hashCode().and(0x7fffffff)))

                val dueTimeStr = obj.optString("snoozedUntil", "").takeIf { it.isNotEmpty() }
                    ?: obj.optString("dueTime", "")
                if (dueTimeStr.isEmpty()) continue

                val triggerAtMs = parseIsoTimestamp(dueTimeStr) ?: continue

                // Reschedule if in future or within past 2 hours
                if (triggerAtMs > now - (2 * 3600 * 1000)) {
                    val alarmIntent = Intent(context, ReminderAlarmReceiver::class.java).apply {
                        this.action = ReminderAlarmReceiver.ACTION_ALARM_TRIGGER
                        putExtra("id", id)
                        putExtra("title", title)
                        putExtra("details", details)
                        putExtra("notificationId", notificationId)
                    }

                    val pendingIntent = PendingIntent.getBroadcast(
                        context,
                        notificationId,
                        alarmIntent,
                        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                    )

                    val finalTriggerMs = if (triggerAtMs <= now) now + 5000 else triggerAtMs

                    try {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                            if (alarmManager.canScheduleExactAlarms()) {
                                alarmManager.setExactAndAllowWhileIdle(
                                    AlarmManager.RTC_WAKEUP,
                                    finalTriggerMs,
                                    pendingIntent
                                )
                            } else {
                                alarmManager.setAndAllowWhileIdle(
                                    AlarmManager.RTC_WAKEUP,
                                    finalTriggerMs,
                                    pendingIntent
                                )
                            }
                        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                            alarmManager.setExactAndAllowWhileIdle(
                                AlarmManager.RTC_WAKEUP,
                                finalTriggerMs,
                                pendingIntent
                            )
                        } else {
                            alarmManager.setExact(
                                AlarmManager.RTC_WAKEUP,
                                finalTriggerMs,
                                pendingIntent
                            )
                        }
                    } catch (_: SecurityException) {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                            alarmManager.setAndAllowWhileIdle(
                                AlarmManager.RTC_WAKEUP,
                                finalTriggerMs,
                                pendingIntent
                            )
                        } else {
                            alarmManager.set(
                                AlarmManager.RTC_WAKEUP,
                                finalTriggerMs,
                                pendingIntent
                            )
                        }
                    }
                }
            }
        } catch (_: Exception) {
            // Graceful recovery failure handling
        }
    }
}
