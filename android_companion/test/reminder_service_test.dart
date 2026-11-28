import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jarvis_companion/services/reminder_service.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('ReminderService Tests', () {
    late ReminderService service;

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      final prefs = await SharedPreferences.getInstance();
      service = ReminderService(prefs);
      await service.init();
    });

    test('addReminder persists and returns non-null verified reminder', () async {
      final due = DateTime.now().add(const Duration(minutes: 30));
      final reminder = await service.addReminder(
        title: 'Calibrate optical sensors',
        dueTime: due,
      );

      expect(reminder, isNotNull);
      expect(reminder!.title, 'Calibrate optical sensors');
      expect(reminder.isCompleted, isFalse);
      expect(reminder.isSynced, isFalse);

      final all = service.getAllReminders();
      expect(all.length, 1);
      expect(all.first.id, reminder.id);
    });

    test('getActiveReminders filters out completed reminders', () async {
      final r1 = await service.addReminder(
        title: 'Task 1',
        dueTime: DateTime.now().add(const Duration(minutes: 10)),
      );
      final r2 = await service.addReminder(
        title: 'Task 2',
        dueTime: DateTime.now().add(const Duration(minutes: 20)),
      );

      expect(service.getActiveReminders().length, 2);

      final marked = await service.markCompleted(r1!.id);
      expect(marked, isTrue);

      final active = service.getActiveReminders();
      expect(active.length, 1);
      expect(active.first.id, r2!.id);
    });

    test('deleteReminder removes item cleanly', () async {
      final r = await service.addReminder(
        title: 'Temporary task',
        dueTime: DateTime.now().add(const Duration(minutes: 5)),
      );
      expect(service.getAllReminders().length, 1);

      final deleted = await service.deleteReminder(r!.id);
      expect(deleted, isTrue);
      expect(service.getAllReminders().isEmpty, isTrue);
    });

    test('Unsynced reminders tracked and marked synced', () async {
      final r1 = await service.addReminder(
        title: 'Sync item 1',
        dueTime: DateTime.now().add(const Duration(hours: 1)),
      );
      final r2 = await service.addReminder(
        title: 'Sync item 2',
        dueTime: DateTime.now().add(const Duration(hours: 2)),
      );

      expect(service.getUnsyncedReminders().length, 2);

      await service.markSynced([r1!.id]);

      final pending = service.getUnsyncedReminders();
      expect(pending.length, 1);
      expect(pending.first.id, r2!.id);
    });
  });
}
