import 'package:flutter_test/flutter_test.dart';
import 'package:jarvis_companion/models/intent_result.dart';
import 'package:jarvis_companion/services/offline_intent_parser.dart';

void main() {
  group('OfflineIntentParser Tests', () {
    test('Empty and whitespace input returns unsupported', () {
      final res = OfflineIntentParser.parse('   ');
      expect(res.action, CompanionAction.unsupported);
      expect(res.isSuccess, isFalse);
    });

    test('Immediate stop and cancellation commands', () {
      final stop1 = OfflineIntentParser.parse('stop');
      expect(stop1.action, CompanionAction.stop);

      final stop2 = OfflineIntentParser.parse('cancel');
      expect(stop2.action, CompanionAction.stop);

      final stop3 = OfflineIntentParser.parse('be quiet');
      expect(stop3.action, CompanionAction.stop);
    });

    test('Flashlight and torch controls', () {
      final on1 = OfflineIntentParser.parse('turn on flashlight');
      expect(on1.action, CompanionAction.toggleFlashlight);
      expect(on1.parameters['enabled'], isTrue);

      final on2 = OfflineIntentParser.parse('torch on');
      expect(on2.action, CompanionAction.toggleFlashlight);
      expect(on2.parameters['enabled'], isTrue);

      final off1 = OfflineIntentParser.parse('turn off flashlight');
      expect(off1.action, CompanionAction.toggleFlashlight);
      expect(off1.parameters['enabled'], isFalse);

      final off2 = OfflineIntentParser.parse('stop torch');
      expect(off2.action, CompanionAction.toggleFlashlight);
      expect(off2.parameters['enabled'], isFalse);
    });

    test('Battery and power status', () {
      final b1 = OfflineIntentParser.parse('battery level');
      expect(b1.action, CompanionAction.getBatteryStatus);

      final b2 = OfflineIntentParser.parse('is the phone charging?');
      expect(b2.action, CompanionAction.getBatteryStatus);
    });

    test('Volume and ringer controls', () {
      final m1 = OfflineIntentParser.parse('mute phone');
      expect(m1.action, CompanionAction.setRingerMode);
      expect(m1.parameters['mode'], 'silent');

      final v1 = OfflineIntentParser.parse('vibrate mode');
      expect(v1.action, CompanionAction.setRingerMode);
      expect(v1.parameters['mode'], 'vibrate');

      final n1 = OfflineIntentParser.parse('normal sound');
      expect(n1.action, CompanionAction.setRingerMode);
      expect(n1.parameters['mode'], 'normal');

      final volSet = OfflineIntentParser.parse('set volume to 80%');
      expect(volSet.action, CompanionAction.setVolume);
      expect(volSet.parameters['percentage'], 80);
      expect(volSet.parameters['level'], 0.8);

      final volGet = OfflineIntentParser.parse('what is the volume?');
      expect(volGet.action, CompanionAction.getVolume);
    });

    test('Mathematical calculations', () {
      final m1 = OfflineIntentParser.parse('what is 25 times 4');
      expect(m1.action, CompanionAction.calculateMath);
      expect(m1.speechResponse, contains('100'));

      final m2 = OfflineIntentParser.parse('calculate 15 percent of 200');
      expect(m2.action, CompanionAction.calculateMath);
      expect(m2.speechResponse, contains('30'));

      final m3 = OfflineIntentParser.parse('square root of 144');
      expect(m3.action, CompanionAction.calculateMath);
      expect(m3.speechResponse, contains('12'));
    });

    test('Date and time queries', () {
      final t1 = OfflineIntentParser.parse('what time is it');
      expect(t1.action, CompanionAction.queryDateTime);

      final d1 = OfflineIntentParser.parse("what's today's date");
      expect(d1.action, CompanionAction.queryDateTime);

      final day1 = OfflineIntentParser.parse('what day is today');
      expect(day1.action, CompanionAction.queryDateTime);
    });

    test('Phone dialer', () {
      final dial1 = OfflineIntentParser.parse('open dialer');
      expect(dial1.action, CompanionAction.openDialer);

      final dial2 = OfflineIntentParser.parse('call 5551234');
      expect(dial2.action, CompanionAction.openDialer);
      expect(dial2.parameters['phone'], '5551234');
    });

    test('Capability and status queries return checkStatus', () {
      final res1 = OfflineIntentParser.parse('status');
      expect(res1.action, CompanionAction.checkStatus);

      final res2 = OfflineIntentParser.parse('what can you do offline?');
      expect(res2.action, CompanionAction.checkStatus);
    });

    test('Conversational persona queries', () {
      final who = OfflineIntentParser.parse('who are you');
      expect(who.action, CompanionAction.answerLocalFaq);
      expect(who.parameters['topic'], 'identity');

      final hi = OfflineIntentParser.parse('hello');
      expect(hi.action, CompanionAction.answerLocalFaq);
      expect(hi.parameters['topic'], 'greeting');
    });

    test('Relative reminder parsing', () {
      final res = OfflineIntentParser.parse(
          'remind me to check server logs in 15 minutes');
      expect(res.action, CompanionAction.setReminder);
      expect(res.parameters['title'], 'check server logs');
      expect(res.parameters['durationSeconds'], 900);
      expect(res.parameters['type'], 'relative');
      expect(res.requiresBackend, isFalse);
    });

    test('Absolute reminder parsing', () {
      final res = OfflineIntentParser.parse(
          'remind me to join team meeting at 10:30am');
      expect(res.action, CompanionAction.setReminder);
      expect(res.parameters['title'], 'join team meeting');
      expect(res.parameters['targetTime'], '10:30am');
      expect(res.parameters['type'], 'absolute');
    });

    test('Timer parsing', () {
      final res = OfflineIntentParser.parse('set a timer for 5 minutes');
      expect(res.action, CompanionAction.setTimer);
      expect(res.parameters['durationSeconds'], 300);
    });

    test('Alarm parsing', () {
      final res = OfflineIntentParser.parse('wake me up at 7:00am');
      expect(res.action, CompanionAction.setAlarm);
      expect(res.parameters['time'], '7:00am');
    });

    test('Note creation and clearing parsing', () {
      final res = OfflineIntentParser.parse(
          'take a note: verified battery level at 85%');
      expect(res.action, CompanionAction.takeNote);
      expect(res.parameters['content'], 'verified battery level at 85%');

      final clr = OfflineIntentParser.parse('delete all notes');
      expect(clr.action, CompanionAction.clearNotes);
    });

    test('List reminders and notes parsing', () {
      final resRem = OfflineIntentParser.parse('show reminders');
      expect(resRem.action, CompanionAction.listReminders);

      final resNotes = OfflineIntentParser.parse('list notes');
      expect(resNotes.action, CompanionAction.listNotes);
    });

    test('Supported app launch parsing', () {
      final res1 = OfflineIntentParser.parse('open camera');
      expect(res1.action, CompanionAction.launchApp);
      expect(res1.parameters['target'], 'camera');

      final res2 = OfflineIntentParser.parse('launch calendar');
      expect(res2.action, CompanionAction.launchApp);
      expect(res2.parameters['target'], 'calendar');
    });

    test('Complex queries route to Windows backend', () {
      final res = OfflineIntentParser.parse(
          'How does quantum entanglement relate to cryptography?');
      expect(res.action, CompanionAction.routeToBackend);
      expect(res.requiresBackend, isTrue);
      expect(res.target, ExecutionTarget.windowsBackend);
    });

    test('Inverted reminder syntax parsing (DEF-07 fix)', () {
      final rel = OfflineIntentParser.parse('remind me in 10 minutes to take out trash');
      expect(rel.action, CompanionAction.setReminder);
      expect(rel.parameters['title'], 'take out trash');
      expect(rel.parameters['durationSeconds'], 600);
      expect(rel.parameters['type'], 'relative');
      expect(rel.target, ExecutionTarget.androidLocal);

      final abs = OfflineIntentParser.parse('remind me at 3pm to check oven');
      expect(abs.action, CompanionAction.setReminder);
      expect(abs.parameters['title'], 'check oven');
      expect(abs.parameters['targetTime'], '3pm');
      expect(abs.parameters['type'], 'absolute');
      expect(abs.target, ExecutionTarget.androidLocal);

      final tom = OfflineIntentParser.parse('remind me tomorrow at 9am to submit report');
      expect(tom.action, CompanionAction.setReminder);
      expect(tom.parameters['title'], 'submit report');
      expect(tom.parameters['targetTime'], '9am');
      expect(tom.parameters['isTomorrow'], isTrue);
      expect(tom.target, ExecutionTarget.androidLocal);
    });

    test('Natural timer and note variations (DEF-07 fix)', () {
      final t1 = OfflineIntentParser.parse('5 min timer');
      expect(t1.action, CompanionAction.setTimer);
      expect(t1.parameters['durationSeconds'], 300);

      final t2 = OfflineIntentParser.parse('timer 10 minutes');
      expect(t2.action, CompanionAction.setTimer);
      expect(t2.parameters['durationSeconds'], 600);

      final n1 = OfflineIntentParser.parse('note buy groceries');
      expect(n1.action, CompanionAction.takeNote);
      expect(n1.parameters['content'], 'buy groceries');

      final n2 = OfflineIntentParser.parse('make a note to check tires');
      expect(n2.action, CompanionAction.takeNote);
      expect(n2.parameters['content'], 'check tires');
    });

    test('Ambiguous and desktop target routing (DEF-07 fix)', () {
      final amb = OfflineIntentParser.parse('open youtube');
      expect(amb.action, CompanionAction.clarifyTarget);
      expect(amb.target, ExecutionTarget.clarify);

      final phone = OfflineIntentParser.parse('open youtube on phone');
      expect(phone.action, CompanionAction.launchApp);
      expect(phone.target, ExecutionTarget.androidLocal);

      final desk = OfflineIntentParser.parse('open youtube on laptop');
      expect(desk.action, CompanionAction.routeToBackend);
      expect(desk.target, ExecutionTarget.windowsBackend);

      final code = OfflineIntentParser.parse('open vscode');
      expect(code.action, CompanionAction.routeToBackend);
      expect(code.target, ExecutionTarget.windowsBackend);
    });
  });
}
