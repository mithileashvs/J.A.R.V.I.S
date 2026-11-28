import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jarvis_companion/models/reminder.dart';
import 'package:jarvis_companion/services/reminder_service.dart';

void main() {
  group('Enhanced Reminder & Recurrence Tests', () {
    late SharedPreferences prefs;
    late ReminderService service;

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      prefs = await SharedPreferences.getInstance();
      service = ReminderService(prefs);
      await service.init();
    });

    test('Reminder serialization preserves recurrence, snooze, and status', () {
      final now = DateTime(2026, 10, 24, 16, 0);
      final snoozed = now.add(const Duration(minutes: 15));

      final rem = Reminder(
        id: 'rem_test_1',
        title: 'Review Project Architecture',
        details: 'Inspect Kotlin and Flutter channels',
        dueTime: now,
        recurrence: ReminderRecurrence.daily,
        snoozeIntervalMinutes: 15,
        snoozedUntil: snoozed,
        status: ReminderStatus.snoozed,
      );

      final jsonStr = rem.toJson();
      final decoded = Reminder.fromJson(jsonStr);

      expect(decoded.id, 'rem_test_1');
      expect(decoded.title, 'Review Project Architecture');
      expect(decoded.details, 'Inspect Kotlin and Flutter channels');
      expect(decoded.recurrence, ReminderRecurrence.daily);
      expect(decoded.snoozeIntervalMinutes, 15);
      expect(decoded.snoozedUntil, snoozed);
      expect(decoded.status, ReminderStatus.snoozed);
      expect(decoded.isActive, isTrue);
      expect(decoded.effectiveDueTime, snoozed);
    });

    test('calculateNextRecurrence calculates correct next timestamps', () {
      final base = DateTime(2026, 10, 24, 10, 30); // A Saturday

      // Daily
      final nextDaily = ReminderService.calculateNextRecurrence(base, ReminderRecurrence.daily);
      expect(nextDaily, DateTime(2026, 10, 25, 10, 30));

      // Weekly
      final nextWeekly = ReminderService.calculateNextRecurrence(base, ReminderRecurrence.weekly);
      expect(nextWeekly, DateTime(2026, 10, 31, 10, 30));

      // Weekdays: base is Saturday -> next weekday is Monday Oct 26
      final nextWeekday = ReminderService.calculateNextRecurrence(base, ReminderRecurrence.weekdays);
      expect(nextWeekday.weekday, DateTime.monday);
      expect(nextWeekday, DateTime(2026, 10, 26, 10, 30));

      // Monthly
      final nextMonthly = ReminderService.calculateNextRecurrence(base, ReminderRecurrence.monthly);
      expect(nextMonthly, DateTime(2026, 11, 24, 10, 30));
    });

    test('snoozeReminder reschedules effective due time and updates status', () async {
      final due = DateTime.now().add(const Duration(hours: 1));
      final created = await service.addReminder(
        title: 'Take vitamins',
        dueTime: due,
        snoozeIntervalMinutes: 10,
      );
      expect(created, isNotNull);

      final snoozed = await service.snoozeReminder(created!.id, duration: const Duration(minutes: 15));
      expect(snoozed, isTrue);

      final updated = service.getReminderById(created.id);
      expect(updated, isNotNull);
      expect(updated!.status, ReminderStatus.snoozed);
      expect(updated.snoozedUntil, isNotNull);
      expect(updated.effectiveDueTime.isAfter(DateTime.now()), isTrue);
      expect(updated.isActive, isTrue);
    });

    test('completing recurring reminder advances to next due occurrence', () async {
      final due = DateTime(2026, 10, 24, 9, 0);
      final created = await service.addReminder(
        title: 'Daily Standup',
        dueTime: due,
        recurrence: ReminderRecurrence.daily,
      );
      expect(created, isNotNull);

      final completed = await service.completeReminder(created!.id);
      expect(completed, isTrue);

      final updated = service.getReminderById(created.id);
      expect(updated, isNotNull);
      expect(updated!.isCompleted, isFalse); // Stays uncompleted for next recurrence
      expect(updated.status, ReminderStatus.pending);
      expect(updated.dueTime, DateTime(2026, 10, 25, 9, 0));
    });

    test('completing one-time reminder marks isCompleted and completed status', () async {
      final due = DateTime.now().add(const Duration(hours: 2));
      final created = await service.addReminder(
        title: 'Doctor appointment',
        dueTime: due,
        recurrence: ReminderRecurrence.none,
      );
      expect(created, isNotNull);

      final completed = await service.completeReminder(created!.id);
      expect(completed, isTrue);

      final updated = service.getReminderById(created.id);
      expect(updated, isNotNull);
      expect(updated!.isCompleted, isTrue);
      expect(updated.status, ReminderStatus.completed);
      expect(updated.isActive, isFalse);
    });

    test('getDueReminders accurately detects due and overdue reminders', () async {
      final now = DateTime(2026, 10, 24, 16, 0);
      final past = now.subtract(const Duration(minutes: 10));
      final future = now.add(const Duration(hours: 2));

      await service.addReminder(title: 'Overdue task', dueTime: past);
      await service.addReminder(title: 'Future task', dueTime: future);

      final due = service.getDueReminders(now);
      expect(due.length, 1);
      expect(due.first.title, 'Overdue task');
    });

    test('rescheduleReminder updates due time and resets status to pending', () async {
      final due = DateTime.now().add(const Duration(hours: 1));
      final created = await service.addReminder(title: 'Meeting', dueTime: due);
      expect(created, isNotNull);

      final newTime = DateTime.now().add(const Duration(days: 2));
      final success = await service.rescheduleReminder(created!.id, newTime);
      expect(success, isTrue);

      final updated = service.getReminderById(created.id);
      expect(updated, isNotNull);
      expect(updated!.dueTime, newTime);
      expect(updated.status, ReminderStatus.pending);
      expect(updated.isSynced, isFalse);
    });

    test('Reminder lifecycle state changes mark reminder as unsynced for reconciliation', () async {
      final due = DateTime.now().add(const Duration(hours: 1));
      final rem = await service.addReminder(title: 'Sync Lifecycle Test', dueTime: due);
      expect(rem, isNotNull);

      // Simulate initial sync success
      await service.markSynced([rem!.id]);
      expect(service.getReminderById(rem.id)!.isSynced, isTrue);

      // Snooze marks isSynced false
      await service.snoozeReminder(rem.id, duration: const Duration(minutes: 5));
      expect(service.getReminderById(rem.id)!.isSynced, isFalse);

      // Mark synced again
      await service.markSynced([rem.id]);
      expect(service.getReminderById(rem.id)!.isSynced, isTrue);

      // Dismiss marks isSynced false
      await service.dismissReminder(rem.id);
      expect(service.getReminderById(rem.id)!.isSynced, isFalse);
    });

    test('mergeRemoteReminders protects offline un-synced local edits from overwrite', () async {
      final due = DateTime.now().add(const Duration(hours: 2));
      final rem = await service.addReminder(title: 'Offline Edit', dueTime: due);
      expect(rem, isNotNull);

      // Complete reminder locally offline (isSynced becomes false)
      await service.completeReminder(rem!.id);
      expect(service.getReminderById(rem.id)!.status, ReminderStatus.completed);
      expect(service.getReminderById(rem.id)!.isSynced, isFalse);

      // Incoming remote sync from backend has old status "pending"
      final staleRemote = Reminder(
        id: rem.id,
        title: 'Offline Edit',
        dueTime: due,
        status: ReminderStatus.pending,
        isCompleted: false,
        isSynced: true,
      );

      final updatedCount = await service.mergeRemoteReminders([staleRemote]);
      expect(updatedCount, 0); // Stale remote is rejected, protecting local edit

      // Verify local status remains completed
      final local = service.getReminderById(rem.id);
      expect(local!.status, ReminderStatus.completed);
      expect(local.isCompleted, isTrue);
    });

    test('calculateNextRecurrence advances past referenceTime when referenceTime is provided', () {
      final base = DateTime(2026, 10, 20, 9, 0); // Past date
      final reference = DateTime(2026, 10, 28, 12, 0); // Later reference date

      final next = ReminderService.calculateNextRecurrence(base, ReminderRecurrence.daily, reference);
      expect(next.isAfter(reference), isTrue);
      expect(next.hour, 9);
      expect(next.minute, 0);
    });
  });
}
