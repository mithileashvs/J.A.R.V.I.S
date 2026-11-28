import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jarvis_companion/models/reminder.dart';
import 'package:jarvis_companion/screens/incoming_call_reminder_screen.dart';
import 'package:jarvis_companion/services/reminder_service.dart';
import 'package:jarvis_companion/services/voice_manager.dart';

void main() {
  group('Incoming-Call Reminder Screen UI Tests', () {
    late SharedPreferences prefs;
    late ReminderService reminderService;
    late VoiceManager voiceManager;
    late Reminder testReminder;

    setUp(() async {
      TestWidgetsFlutterBinding.ensureInitialized();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(
        const MethodChannel('com.jarvis.companion/reminders'),
        (MethodCall call) async => true,
      );
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(
        const MethodChannel('com.jarvis.companion/voice'),
        (MethodCall call) async => true,
      );

      SharedPreferences.setMockInitialValues({});
      prefs = await SharedPreferences.getInstance();
      reminderService = ReminderService(prefs);
      await reminderService.init();

      voiceManager = VoiceManager();
      await voiceManager.init(forcePlatformFallback: true);

      testReminder = Reminder(
        id: 'rem_call_101',
        title: 'Project Synchronization Meeting',
        details: 'Review Android Companion and Windows Backend',
        dueTime: DateTime(2026, 10, 24, 17, 30),
        recurrence: ReminderRecurrence.daily,
      );
    });

    tearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(
        const MethodChannel('com.jarvis.companion/reminders'),
        null,
      );
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(
        const MethodChannel('com.jarvis.companion/voice'),
        null,
      );
    });

    testWidgets('Renders incoming call alert header, title, details and action buttons', (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          home: IncomingCallReminderScreen(
            reminder: testReminder,
            reminderService: reminderService,
            voiceManager: voiceManager,
          ),
        ),
      );
      // Use pump with finite duration because pulseController repeats infinitely
      await tester.pump(const Duration(milliseconds: 200));

      expect(find.text('INCOMING JARVIS ALERT'), findsOneWidget);
      expect(find.text('Project Synchronization Meeting'), findsOneWidget);
      expect(find.text('Review Android Companion and Windows Backend'), findsOneWidget);
      expect(find.text('RECURRING: DAILY'), findsOneWidget);
      expect(find.text('ANSWER'), findsOneWidget);
      expect(find.text('DECLINE'), findsOneWidget);
      expect(find.text('SNOOZE'), findsOneWidget);
      expect(find.text('MARK COMPLETE'), findsOneWidget);
      expect(find.text('DISMISS'), findsOneWidget);

      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(milliseconds: 100));
    });

    testWidgets('Tapping ANSWER executes callback and stops speaking', (tester) async {
      bool answered = false;

      await tester.pumpWidget(
        MaterialApp(
          home: IncomingCallReminderScreen(
            reminder: testReminder,
            reminderService: reminderService,
            voiceManager: voiceManager,
            onAnswer: () {
              answered = true;
            },
          ),
        ),
      );
      await tester.pump(const Duration(milliseconds: 200));

      await tester.tap(find.text('ANSWER'));
      await tester.pump(const Duration(milliseconds: 200));

      expect(answered, isTrue);

      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(milliseconds: 100));
    });

    testWidgets('Tapping DECLINE invokes declineReminder and pops screen', (tester) async {
      final rem = await reminderService.addReminder(
        title: testReminder.title,
        dueTime: testReminder.dueTime,
      );

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (ctx) => TextButton(
                onPressed: () {
                  Navigator.of(ctx).push(
                    MaterialPageRoute(
                      builder: (_) => IncomingCallReminderScreen(
                        reminder: rem!,
                        reminderService: reminderService,
                        voiceManager: voiceManager,
                      ),
                    ),
                  );
                },
                child: const Text('OPEN'),
              ),
            ),
          ),
        ),
      );

      // Open screen
      await tester.tap(find.text('OPEN'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.text('INCOMING JARVIS ALERT'), findsOneWidget);

      await tester.tap(find.text('DECLINE'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));

      // Screen is popped back to root
      expect(find.text('INCOMING JARVIS ALERT'), findsNothing);

      final updated = reminderService.getReminderById(rem!.id);
      expect(updated?.status, equals(ReminderStatus.declined));

      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(milliseconds: 100));
    });

    testWidgets('Tapping SNOOZE reschedules reminder and pops screen', (tester) async {
      final rem = await reminderService.addReminder(
        title: 'Review Project Documentation',
        dueTime: DateTime.now().add(const Duration(hours: 1)),
      );

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (ctx) => TextButton(
                onPressed: () {
                  Navigator.of(ctx).push(
                    MaterialPageRoute(
                      builder: (_) => IncomingCallReminderScreen(
                        reminder: rem!,
                        reminderService: reminderService,
                        voiceManager: voiceManager,
                      ),
                    ),
                  );
                },
                child: const Text('OPEN'),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('OPEN'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.text('SNOOZE'), findsOneWidget);

      await tester.tap(find.text('SNOOZE'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));

      expect(find.text('INCOMING JARVIS ALERT'), findsNothing);

      final updated = reminderService.getReminderById(rem!.id);
      expect(updated?.status, equals(ReminderStatus.snoozed));
      expect(updated?.snoozedUntil, isNotNull);

      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(milliseconds: 100));
    });

    testWidgets('Tapping MARK COMPLETE marks reminder complete and pops screen', (tester) async {
      final rem = await reminderService.addReminder(
        title: 'Complete Weekly Sprint',
        dueTime: DateTime.now().add(const Duration(hours: 2)),
      );

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (ctx) => TextButton(
                onPressed: () {
                  Navigator.of(ctx).push(
                    MaterialPageRoute(
                      builder: (_) => IncomingCallReminderScreen(
                        reminder: rem!,
                        reminderService: reminderService,
                        voiceManager: voiceManager,
                      ),
                    ),
                  );
                },
                child: const Text('OPEN'),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('OPEN'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.text('MARK COMPLETE'), findsOneWidget);

      await tester.tap(find.text('MARK COMPLETE'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));

      expect(find.text('INCOMING JARVIS ALERT'), findsNothing);

      final updated = reminderService.getReminderById(rem!.id);
      expect(updated?.isCompleted, isTrue);
      expect(updated?.status, equals(ReminderStatus.completed));

      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(milliseconds: 100));
    });

    testWidgets('Tapping DISMISS dismisses reminder and pops screen', (tester) async {
      final rem = await reminderService.addReminder(
        title: 'Take short walk',
        dueTime: DateTime.now().add(const Duration(minutes: 30)),
      );

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (ctx) => TextButton(
                onPressed: () {
                  Navigator.of(ctx).push(
                    MaterialPageRoute(
                      builder: (_) => IncomingCallReminderScreen(
                        reminder: rem!,
                        reminderService: reminderService,
                        voiceManager: voiceManager,
                      ),
                    ),
                  );
                },
                child: const Text('OPEN'),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('OPEN'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.text('DISMISS'), findsOneWidget);

      await tester.tap(find.text('DISMISS'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 500));

      expect(find.text('INCOMING JARVIS ALERT'), findsNothing);

      final updated = reminderService.getReminderById(rem!.id);
      expect(updated?.status, equals(ReminderStatus.dismissed));

      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(milliseconds: 100));
    });
  });
}
