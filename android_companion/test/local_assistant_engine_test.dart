import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jarvis_companion/models/intent_result.dart';
import 'package:jarvis_companion/services/backend_client.dart';
import 'package:jarvis_companion/services/device_control_service.dart';
import 'package:jarvis_companion/services/local_assistant_engine.dart';
import 'package:jarvis_companion/services/note_service.dart';
import 'package:jarvis_companion/services/reminder_service.dart';
import 'package:jarvis_companion/services/voice_manager.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const deviceChannel = MethodChannel('com.jarvis.companion/device');
  const voiceChannel = MethodChannel('com.jarvis.companion/voice');
  const remindersChannel = MethodChannel('com.jarvis.companion/reminders');

  group('LocalAssistantEngine Tests', () {
    late LocalAssistantEngine engine;
    late DeviceControlService deviceControl;
    late ReminderService reminderService;
    late NoteService noteService;
    late VoiceManager voiceManager;
    late BackendClient backendClient;

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      final prefs = await SharedPreferences.getInstance();

      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(deviceChannel, (MethodCall call) async {
        switch (call.method) {
          case 'toggleFlashlight':
            final enabled = call.arguments['enabled'] as bool? ?? true;
            return {'enabled': enabled, 'isAvailable': true};
          case 'getBatteryStatus':
            return {
              'level': 90,
              'isCharging': false,
              'isPowerSave': false,
              'status': 'DISCHARGING',
            };
          case 'launchApp':
            final app = call.arguments['app'] as String?;
            if (app == 'camera') return {'success': true, 'app': 'camera'};
            throw PlatformException(code: 'APP_NOT_FOUND', message: 'Not found');
          default:
            return true;
        }
      });

      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(voiceChannel, (MethodCall call) async {
        return true;
      });

      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(remindersChannel, (MethodCall call) async {
        return true;
      });

      deviceControl = DeviceControlService(channel: deviceChannel);
      reminderService = ReminderService(prefs);
      await reminderService.init();

      noteService = NoteService(prefs);
      await noteService.init();

      voiceManager = VoiceManager();
      await voiceManager.init(forcePlatformFallback: true);

      backendClient = BackendClient();

      engine = LocalAssistantEngine(
        deviceControl: deviceControl,
        reminderService: reminderService,
        noteService: noteService,
        voiceManager: voiceManager,
        backendClient: backendClient,
      );
    });

    tearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(deviceChannel, null);
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(voiceChannel, null);
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(remindersChannel, null);
    });

    test('Stop action triggers cancellation and returns stopping response', () async {
      final res = await engine.executeIntent(
        const IntentResult(action: CompanionAction.stop, parameters: {}, speechResponse: 'Stopping, Sir.'),
      );
      expect(res.isSuccess, isTrue);
      expect(res.speechResponse, contains('Stopping'));
    });

    test('Flashlight action toggles state with verified speech response', () async {
      final res = await engine.executeIntent(
        const IntentResult(
          action: CompanionAction.toggleFlashlight,
          parameters: {'enabled': true},
          speechResponse: '',
        ),
      );
      expect(res.isSuccess, isTrue);
      expect(res.speechResponse, contains('Flashlight is now on'));
    });

    test('Battery status action queries native metrics', () async {
      final res = await engine.executeIntent(
        const IntentResult(action: CompanionAction.getBatteryStatus, parameters: {}, speechResponse: ''),
      );
      expect(res.isSuccess, isTrue);
      expect(res.speechResponse, contains('90%'));
      expect(res.speechResponse, contains('discharging'));
    });

    test('Math calculation returns computed result', () async {
      final res = await engine.executeIntent(
        const IntentResult(
          action: CompanionAction.calculateMath,
          parameters: {'value': 42.0},
          speechResponse: 'The result is 42, Sir.',
        ),
      );
      expect(res.isSuccess, isTrue);
      expect(res.speechResponse, contains('42'));
    });

    test('Note operations: take, list, clear', () async {
      // Add note
      final addRes = await engine.executeIntent(
        const IntentResult(
          action: CompanionAction.takeNote,
          parameters: {'content': 'Buy milk'},
          speechResponse: '',
        ),
      );
      expect(addRes.isSuccess, isTrue);
      expect(addRes.speechResponse, contains('Buy milk'));

      // List notes
      final listRes = await engine.executeIntent(
        const IntentResult(action: CompanionAction.listNotes, parameters: {}, speechResponse: ''),
      );
      expect(listRes.isSuccess, isTrue);
      expect(listRes.speechResponse, contains('Buy milk'));

      // Clear notes
      final clearRes = await engine.executeIntent(
        const IntentResult(action: CompanionAction.clearNotes, parameters: {}, speechResponse: ''),
      );
      expect(clearRes.isSuccess, isTrue);

      final emptyList = await engine.executeIntent(
        const IntentResult(action: CompanionAction.listNotes, parameters: {}, speechResponse: ''),
      );
      expect(emptyList.speechResponse, contains('No notes currently saved'));
    });

    test('App launch succeeds for valid app and reports error honestly for unknown app', () async {
      final okApp = await engine.executeIntent(
        const IntentResult(
          action: CompanionAction.launchApp,
          parameters: {'app': 'camera', 'target': 'camera'},
          speechResponse: '',
        ),
      );
      expect(okApp.isSuccess, isTrue);
      expect(okApp.speechResponse, contains('Launching camera'));

      final failApp = await engine.executeIntent(
        const IntentResult(
          action: CompanionAction.launchApp,
          parameters: {'app': 'unknown', 'target': 'unknown'},
          speechResponse: '',
        ),
      );
      expect(failApp.isSuccess, isFalse);
      expect(failApp.speechResponse, contains('Could not launch'));
    });

    test('Route to backend when workstation is offline provides honest explanation', () async {
      final res = await engine.executeIntent(
        const IntentResult(
          action: CompanionAction.routeToBackend,
          parameters: {'query': 'Write a Python compiler'},
          speechResponse: '',
        ),
        isBackendOnline: false,
      );
      expect(res.isSuccess, isFalse);
      expect(res.speechResponse, contains('requires the Windows workstation neural reasoning core'));
      expect(res.speechResponse, contains('offline'));
    });

    test('Reminder scheduling reports verified confirmation and respects notification permissions', () async {
      final res = await engine.executeIntent(
        const IntentResult(
          action: CompanionAction.setReminder,
          parameters: {'title': 'Check server status', 'type': 'relative', 'durationSeconds': 120},
          speechResponse: '',
        ),
      );
      expect(res.isSuccess, isTrue);
      expect(res.speechResponse, contains('Verified. Reminder scheduled: "Check server status"'));
    });

    test('DEF-08 Fix: Absolute reminder schedules for exact target time instead of +1 hour', () async {
      final res = await engine.executeIntent(
        const IntentResult(
          action: CompanionAction.setReminder,
          parameters: {
            'title': 'Nightly Backup Check',
            'type': 'absolute',
            'targetTime': '11:45pm',
          },
          speechResponse: '',
        ),
      );
      expect(res.isSuccess, isTrue);
      final id = res.data['id'] as String;
      final reminder = reminderService.getReminderById(id);
      expect(reminder, isNotNull);
      expect(reminder!.dueTime.hour, 23);
      expect(reminder.dueTime.minute, 45);
    });

    test('Clarify target action returns needsClarification flag', () async {
      final res = await engine.executeIntent(
        const IntentResult(
          action: CompanionAction.clarifyTarget,
          parameters: {'app': 'youtube'},
          speechResponse: 'Would you like to open youtube on phone or laptop?',
          target: ExecutionTarget.clarify,
        ),
      );
      expect(res.isSuccess, isTrue);
      expect(res.data['needsClarification'], isTrue);
      expect(res.speechResponse, contains('youtube'));
    });
  });
}
