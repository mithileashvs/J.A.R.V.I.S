import 'package:flutter_test/flutter_test.dart';
import 'package:jarvis_companion/models/intent_result.dart';
import 'package:jarvis_companion/services/offline_intent_parser.dart';

void main() {
  group('Offline Capabilities & Autonomous Phone Routing Tests', () {
    test('Immediate stop / cancel commands resolve to CompanionAction.stop', () {
      final stopPhrases = [
        'stop',
        'cancel',
        'halt',
        'be quiet',
        'shut up',
        'stop speaking',
        'stop talking',
        'stop listening',
        'abort',
        'jarvis stop',
      ];

      for (final phrase in stopPhrases) {
        final result = OfflineIntentParser.parse(phrase);
        expect(result.action, CompanionAction.stop, reason: 'Failed for: $phrase');
        expect(result.requiresBackend, isFalse);
        expect(result.speechResponse, 'Stopping.');
      }
    });

    test('Reminder action commands parse deterministically offline', () {
      // Snooze default
      final snoozeDef = OfflineIntentParser.parse('snooze');
      expect(snoozeDef.action, CompanionAction.snoozeReminder);
      expect(snoozeDef.parameters['minutes'], 10);
      expect(snoozeDef.requiresBackend, isFalse);

      // Snooze with duration
      final snoozeCustom = OfflineIntentParser.parse('snooze reminder for 20 minutes');
      expect(snoozeCustom.action, CompanionAction.snoozeReminder);
      expect(snoozeCustom.parameters['minutes'], 20);

      // Complete reminder
      final complete = OfflineIntentParser.parse('complete reminder');
      expect(complete.action, CompanionAction.completeReminder);
      expect(complete.requiresBackend, isFalse);

      // Dismiss reminder
      final dismiss = OfflineIntentParser.parse('dismiss alert');
      expect(dismiss.action, CompanionAction.dismissReminder);
      expect(dismiss.requiresBackend, isFalse);
    });

    test('Recurrence patterns parsed into reminder parameters', () {
      // Daily
      final daily = OfflineIntentParser.parse('remind me to take medicine in 1 hour every day');
      expect(daily.action, CompanionAction.setReminder);
      expect(daily.parameters['recurrence'], 'daily');

      // Weekly
      final weekly = OfflineIntentParser.parse('remind me to check server in 2 hours weekly');
      expect(weekly.action, CompanionAction.setReminder);
      expect(weekly.parameters['recurrence'], 'weekly');

      // None
      final oneTime = OfflineIntentParser.parse('remind me to submit report in 30 minutes');
      expect(oneTime.action, CompanionAction.setReminder);
      expect(oneTime.parameters['recurrence'], 'none');
    });

    test('Phone-native offline tasks require zero backend connectivity', () {
      final nativeInputs = [
        'status',
        'list reminders',
        'list notes',
        'take a note buy milk',
        'set a timer for 10 minutes',
        'set an alarm for 7:00 am',
        'open camera',
        'open calculator',
      ];

      for (final input in nativeInputs) {
        final res = OfflineIntentParser.parse(input);
        expect(res.requiresBackend, isFalse, reason: 'Must not require backend: $input');
        expect(res.action, isNot(CompanionAction.routeToBackend));
      }
    });

    test('Complex desktop & AI tasks properly route to backend', () {
      final complexInputs = [
        'write a binary search in rust',
        'what is the weather in London?',
        'explain quantum entanglement',
        'review git diff on my project',
      ];

      for (final input in complexInputs) {
        final res = OfflineIntentParser.parse(input);
        expect(res.requiresBackend, isTrue, reason: 'Must require backend: $input');
        expect(res.action, CompanionAction.routeToBackend);
      }
    });
  });
}
