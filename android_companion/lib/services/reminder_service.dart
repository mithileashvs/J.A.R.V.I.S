import 'dart:async';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../models/reminder.dart';

class ReminderService {
  static const String _storageKey = 'jarvis_companion_reminders';
  static const MethodChannel _platformChannel = MethodChannel('com.jarvis.companion/reminders');

  final SharedPreferences? _prefs;
  final MethodChannel _channel;
  final List<Reminder> _inMemoryList = [];

  final StreamController<Reminder> _ringingController = StreamController<Reminder>.broadcast();

  Map<String, dynamic> lastScheduleStatus = {'scheduled': true};

  ReminderService([this._prefs, MethodChannel? channel])
      : _channel = channel ?? _platformChannel;

  /// Stream of reminders that are currently ringing / due
  Stream<Reminder> get onReminderRinging => _ringingController.stream;

  /// Check whether notification permission is granted
  Future<bool> hasNotificationPermission() async {
    try {
      final res = await _channel.invokeMethod<bool>('hasNotificationPermission');
      return res ?? true;
    } catch (_) {
      return true;
    }
  }

  /// Request runtime notification permission (Android 13+)
  Future<bool> requestNotificationPermission() async {
    try {
      final res = await _channel.invokeMethod<bool>('requestNotificationPermission');
      return res ?? true;
    } catch (_) {
      return true;
    }
  }

  /// Check whether exact alarm permission is granted (Android 12+)
  Future<bool> canScheduleExactAlarms() async {
    try {
      final res = await _channel.invokeMethod<bool>('canScheduleExactAlarms');
      return res ?? true;
    } catch (_) {
      return true;
    }
  }

  /// Initialize service and load saved reminders from storage
  Future<void> init() async {
    if (_prefs == null) return;
    final raw = _prefs.getStringList(_storageKey) ?? [];
    _inMemoryList.clear();
    for (final item in raw) {
      try {
        _inMemoryList.add(Reminder.fromJson(item));
      } catch (_) {
        // Skip malformed records
      }
    }

    // Set up native platform channel callbacks for alarms and actions
    try {
      _channel.setMethodCallHandler(_handlePlatformCall);
    } catch (_) {}
  }

  Future<dynamic> _handlePlatformCall(MethodCall call) async {
    switch (call.method) {
      case 'onAlarmTriggered':
        final String? id = call.arguments['id'] as String?;
        if (id != null) {
          final reminder = getReminderById(id);
          if (reminder != null && reminder.isActive) {
            markRinging(id);
            _ringingController.add(reminder);
          }
        }
        break;
      case 'onActionAnswer':
        final String? id = call.arguments['id'] as String?;
        if (id != null) {
          final reminder = getReminderById(id);
          if (reminder != null) {
            _ringingController.add(reminder);
          }
        }
        break;
      case 'onActionDecline':
        final String? id = call.arguments['id'] as String?;
        if (id != null) {
          await declineReminder(id);
        }
        break;
      case 'onActionSnooze':
        final String? id = call.arguments['id'] as String?;
        final int? minutes = call.arguments['minutes'] as int?;
        if (id != null) {
          await snoozeReminder(
            id,
            duration: minutes != null ? Duration(minutes: minutes) : null,
          );
        }
        break;
      case 'onActionComplete':
        final String? id = call.arguments['id'] as String?;
        if (id != null) {
          await completeReminder(id);
        }
        break;
      case 'onActionDismiss':
        final String? id = call.arguments['id'] as String?;
        if (id != null) {
          await dismissReminder(id);
        }
        break;
    }
  }

  /// Create a new reminder, persisting it and scheduling native notification
  Future<Reminder?> addReminder({
    required String title,
    String details = '',
    required DateTime dueTime,
    ReminderRecurrence recurrence = ReminderRecurrence.none,
    int snoozeIntervalMinutes = 10,
  }) async {
    final reminder = Reminder(
      id: 'rem_${DateTime.now().millisecondsSinceEpoch}_${_inMemoryList.length}',
      title: title,
      details: details,
      dueTime: dueTime,
      isCompleted: false,
      isSynced: false,
      recurrence: recurrence,
      snoozeIntervalMinutes: snoozeIntervalMinutes,
      status: ReminderStatus.pending,
    );

    _inMemoryList.add(reminder);

    if (_prefs != null) {
      final success = await _persist();
      if (!success) {
        _inMemoryList.removeWhere((r) => r.id == reminder.id);
        return null; // Never claim success without verification
      }
    }

    // Schedule native alarm/notification
    await _scheduleNativeAlarm(reminder);

    return reminder;
  }

  /// Retrieve reminder by ID
  Reminder? getReminderById(String id) {
    try {
      return _inMemoryList.firstWhere((r) => r.id == id);
    } catch (_) {
      return null;
    }
  }

  /// Retrieve all stored reminders
  List<Reminder> getAllReminders() {
    return List.unmodifiable(_inMemoryList);
  }

  /// Retrieve active (uncompleted) reminders
  List<Reminder> getActiveReminders() {
    return _inMemoryList.where((r) => r.isActive).toList();
  }

  /// Retrieve reminders that are currently due / ringing
  List<Reminder> getDueReminders([DateTime? now]) {
    final target = now ?? DateTime.now();
    return _inMemoryList.where((r) {
      if (!r.isActive) return false;
      final due = r.effectiveDueTime;
      return due.isBefore(target) || due.isAtSameMomentAs(target);
    }).toList();
  }

  /// Mark reminder as currently ringing
  Future<bool> markRinging(String id) async {
    final idx = _inMemoryList.indexWhere((r) => r.id == id);
    if (idx == -1) return false;

    _inMemoryList[idx] = _inMemoryList[idx].copyWith(status: ReminderStatus.ringing);
    if (_prefs != null) {
      return await _persist();
    }
    return true;
  }

  /// Snooze reminder by specified duration (default: reminder.snoozeIntervalMinutes)
  Future<bool> snoozeReminder(String id, {Duration? duration}) async {
    final idx = _inMemoryList.indexWhere((r) => r.id == id);
    if (idx == -1) return false;

    final current = _inMemoryList[idx];
    final interval = duration ?? Duration(minutes: current.snoozeIntervalMinutes);
    final snoozedTime = DateTime.now().add(interval);

    final updated = current.copyWith(
      snoozedUntil: snoozedTime,
      status: ReminderStatus.snoozed,
      isCompleted: false,
      isSynced: false,
    );
    _inMemoryList[idx] = updated;

    if (_prefs != null) {
      final success = await _persist();
      if (!success) return false;
    }

    // Reschedule native alarm for snoozed time
    await _cancelNativeAlarm(current);
    await _scheduleNativeAlarm(updated);

    return true;
  }

  /// Decline ringing presentation without completing reminder
  Future<bool> declineReminder(String id) async {
    final idx = _inMemoryList.indexWhere((r) => r.id == id);
    if (idx == -1) return false;

    final current = _inMemoryList[idx];
    _inMemoryList[idx] = current.copyWith(
      status: ReminderStatus.declined,
      isSynced: false,
    );

    if (_prefs != null) {
      await _persist();
    }

    await _cancelNativeAlarm(current);
    return true;
  }

  /// Dismiss reminder alert (if recurring, schedule next occurrence; if one-time, mark dismissed)
  Future<bool> dismissReminder(String id) async {
    final idx = _inMemoryList.indexWhere((r) => r.id == id);
    if (idx == -1) return false;

    final current = _inMemoryList[idx];

    if (current.isRecurring) {
      final nextDue = calculateNextRecurrence(current.dueTime, current.recurrence);
      final updated = current.copyWith(
        dueTime: nextDue,
        snoozedUntil: null,
        status: ReminderStatus.pending,
        isCompleted: false,
        isSynced: false,
      );
      _inMemoryList[idx] = updated;

      if (_prefs != null) {
        await _persist();
      }

      await _cancelNativeAlarm(current);
      await _scheduleNativeAlarm(updated);
      return true;
    } else {
      _inMemoryList[idx] = current.copyWith(
        status: ReminderStatus.dismissed,
        isSynced: false,
      );
      if (_prefs != null) {
        await _persist();
      }
      await _cancelNativeAlarm(current);
      return true;
    }
  }

  /// Complete a reminder (if recurring, advance to next recurrence; if one-time, mark completed)
  Future<bool> completeReminder(String id) async {
    final idx = _inMemoryList.indexWhere((r) => r.id == id);
    if (idx == -1) return false;

    final current = _inMemoryList[idx];

    if (current.isRecurring) {
      final nextDue = calculateNextRecurrence(current.dueTime, current.recurrence);
      final updated = current.copyWith(
        dueTime: nextDue,
        snoozedUntil: null,
        status: ReminderStatus.pending,
        isCompleted: false,
        isSynced: false,
      );
      _inMemoryList[idx] = updated;

      if (_prefs != null) {
        await _persist();
      }

      await _cancelNativeAlarm(current);
      await _scheduleNativeAlarm(updated);
      return true;
    } else {
      _inMemoryList[idx] = current.copyWith(
        isCompleted: true,
        status: ReminderStatus.completed,
        snoozedUntil: null,
        isSynced: false,
      );

      if (_prefs != null) {
        final success = await _persist();
        if (!success) return false;
      }

      await _cancelNativeAlarm(current);
      return true;
    }
  }

  /// Reschedule a reminder to a new specific time
  Future<bool> rescheduleReminder(String id, DateTime newDueTime) async {
    final idx = _inMemoryList.indexWhere((r) => r.id == id);
    if (idx == -1) return false;

    final current = _inMemoryList[idx];
    final updated = current.copyWith(
      dueTime: newDueTime,
      snoozedUntil: null,
      status: ReminderStatus.pending,
      isCompleted: false,
      isSynced: false,
    );
    _inMemoryList[idx] = updated;

    if (_prefs != null) {
      final success = await _persist();
      if (!success) return false;
    }

    await _cancelNativeAlarm(current);
    await _scheduleNativeAlarm(updated);
    return true;
  }

  /// Mark reminder completed (compat helper)
  Future<bool> markCompleted(String id) async {
    return completeReminder(id);
  }

  /// Delete a reminder by ID
  Future<bool> deleteReminder(String id) async {
    final idx = _inMemoryList.indexWhere((r) => r.id == id);
    if (idx == -1) return false;

    final current = _inMemoryList[idx];
    _inMemoryList.removeAt(idx);

    if (_prefs != null) {
      final success = await _persist();
      if (!success) return false;
    }

    await _cancelNativeAlarm(current);
    return true;
  }

  /// Get reminders pending synchronization to Windows backend
  List<Reminder> getUnsyncedReminders() {
    return _inMemoryList.where((r) => !r.isSynced).toList();
  }

  /// Mark specified reminder IDs as synced
  Future<bool> markSynced(List<String> ids) async {
    final idSet = ids.toSet();
    for (int i = 0; i < _inMemoryList.length; i++) {
      if (idSet.contains(_inMemoryList[i].id)) {
        _inMemoryList[i] = _inMemoryList[i].copyWith(isSynced: true);
      }
    }
    if (_prefs != null) {
      return await _persist();
    }
    return true;
  }

  /// Merge incoming reminders from Windows backend into local storage (DEF-SYNC-01).
  Future<int> mergeRemoteReminders(List<Reminder> remoteReminders) async {
    int updatedCount = 0;
    for (final remote in remoteReminders) {
      final idx = _inMemoryList.indexWhere((r) => r.id == remote.id);
      if (idx == -1) {
        _inMemoryList.add(remote.copyWith(isSynced: true));
        if (remote.isActive) {
          await _scheduleNativeAlarm(remote);
        }
        updatedCount++;
      } else {
        final local = _inMemoryList[idx];
        // Protect pending local offline edits from being overwritten by stale remote state
        if (!local.isSynced) {
          continue;
        }
        if (remote.dueTime != local.dueTime || remote.isCompleted != local.isCompleted || remote.status != local.status) {
          _inMemoryList[idx] = remote.copyWith(isSynced: true);
          if (remote.isActive) {
            await _scheduleNativeAlarm(remote);
          } else {
            await _cancelNativeAlarm(local);
          }
          updatedCount++;
        }
      }
    }
    if (updatedCount > 0 && _prefs != null) {
      await _persist();
    }
    return updatedCount;
  }

  /// Calculate next recurrence timestamp. If [referenceTime] is provided,
  /// advances iteratively until the next occurrence is strictly in the future relative to [referenceTime].
  static DateTime calculateNextRecurrence(
    DateTime current,
    ReminderRecurrence recurrence, [
    DateTime? referenceTime,
  ]) {
    if (recurrence == ReminderRecurrence.none) return current;

    DateTime next = _advanceOnePeriod(current, recurrence);
    if (referenceTime != null) {
      int safetyCounter = 0;
      while (!next.isAfter(referenceTime) && safetyCounter < 365) {
        next = _advanceOnePeriod(next, recurrence);
        safetyCounter++;
      }
    }
    return next;
  }

  static DateTime _advanceOnePeriod(DateTime date, ReminderRecurrence recurrence) {
    switch (recurrence) {
      case ReminderRecurrence.daily:
        return date.add(const Duration(days: 1));
      case ReminderRecurrence.weekly:
        return date.add(const Duration(days: 7));
      case ReminderRecurrence.weekdays:
        DateTime next = date.add(const Duration(days: 1));
        while (next.weekday == DateTime.saturday || next.weekday == DateTime.sunday) {
          next = next.add(const Duration(days: 1));
        }
        return next;
      case ReminderRecurrence.monthly:
        int newYear = date.year;
        int newMonth = date.month + 1;
        if (newMonth > 12) {
          newYear += 1;
          newMonth = 1;
        }
        // Handle varying days per month
        int day = date.day;
        final maxDays = DateTime(newYear, newMonth + 1, 0).day;
        if (day > maxDays) day = maxDays;
        return DateTime(newYear, newMonth, day, date.hour, date.minute, date.second);
      case ReminderRecurrence.none:
        return date;
    }
  }

  Future<Map<String, dynamic>> _scheduleNativeAlarm(Reminder reminder) async {
    if (!reminder.isActive) {
      lastScheduleStatus = {'scheduled': false, 'reason': 'inactive'};
      return lastScheduleStatus;
    }
    try {
      final dueEpochMs = reminder.effectiveDueTime.millisecondsSinceEpoch;
      final res = await _channel.invokeMethod('scheduleAlarm', {
        'id': reminder.id,
        'title': reminder.title,
        'details': reminder.details,
        'dueTimeMs': dueEpochMs,
        'notificationId': reminder.notificationId,
        'recurrence': reminder.recurrence.name,
      });
      final bool success = res == true || (res is Map && res['success'] == true);
      final bool isExact = res is Map ? (res['isExact'] == true) : true;
      lastScheduleStatus = {'scheduled': success, 'isExact': isExact};
      return lastScheduleStatus;
    } on PlatformException catch (e) {
      lastScheduleStatus = {'scheduled': false, 'error': e.message ?? e.code};
      return lastScheduleStatus;
    } catch (e) {
      lastScheduleStatus = {'scheduled': false, 'error': e.toString()};
      return lastScheduleStatus;
    }
  }

  Future<void> _cancelNativeAlarm(Reminder reminder) async {
    try {
      await _channel.invokeMethod('cancelAlarm', {
        'id': reminder.id,
        'notificationId': reminder.notificationId,
      });
    } catch (_) {}
  }

  Future<bool> _persist() async {
    if (_prefs == null) return true;
    final encoded = _inMemoryList.map((r) => r.toJson()).toList();
    return await _prefs.setStringList(_storageKey, encoded);
  }

  void dispose() {
    _ringingController.close();
  }
}
