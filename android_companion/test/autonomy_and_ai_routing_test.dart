import 'dart:async';
import 'dart:convert';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jarvis_companion/models/connection_config.dart';
import 'package:jarvis_companion/models/intent_result.dart';
import 'package:jarvis_companion/services/backend_client.dart';
import 'package:jarvis_companion/services/device_control_service.dart';
import 'package:jarvis_companion/services/local_assistant_engine.dart';
import 'package:jarvis_companion/services/note_service.dart';
import 'package:jarvis_companion/services/offline_intent_parser.dart';
import 'package:jarvis_companion/services/reminder_service.dart';
import 'package:jarvis_companion/services/voice_manager.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Autonomy, AI Routing & Reminder Reliability Suite', () {
    const deviceChannel = MethodChannel('com.jarvis.companion/device');
    const remindersChannel = MethodChannel('com.jarvis.companion/reminders');
    const voiceChannel = MethodChannel('com.jarvis.companion/voice');

    late SharedPreferences prefs;
    late DeviceControlService deviceControl;
    late ReminderService reminderService;
    late NoteService noteService;
    late VoiceManager voiceManager;

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      prefs = await SharedPreferences.getInstance();

      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(deviceChannel, (MethodCall call) async {
        switch (call.method) {
          case 'toggleFlashlight':
            return {'enabled': true, 'isAvailable': true};
          case 'getBatteryStatus':
            return {
              'level': 85,
              'isCharging': false,
              'isPowerSave': false,
              'status': 'DISCHARGING',
            };
          default:
            return true;
        }
      });

      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(voiceChannel, (MethodCall call) async => true);

      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(remindersChannel, (MethodCall call) async {
        switch (call.method) {
          case 'hasNotificationPermission':
            return true;
          case 'canScheduleExactAlarms':
            return true;
          case 'scheduleAlarm':
            return {'success': true, 'isExact': true};
          default:
            return true;
        }
      });

      deviceControl = DeviceControlService(channel: deviceChannel);
      reminderService = ReminderService(prefs, remindersChannel);
      await reminderService.init();

      noteService = NoteService(prefs);
      await noteService.init();

      voiceManager = VoiceManager();
      await voiceManager.init(forcePlatformFallback: true);
    });

    tearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(deviceChannel, null);
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(voiceChannel, null);
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(remindersChannel, null);
    });

    test('Query "What is Python?" routes to backend and returns generated answer from Ollama', () async {
      final mockHttp = MockClient((request) async {
        if (request.url.path == '/chat') {
          return http.Response(
            json.encode({
              'response': 'Python is a high-level, interpreted programming language known for its readability, Sir.',
              'session_id': 'companion-android',
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(host: '192.168.29.202', port: 8000),
        httpClient: mockHttp,
      );

      final engine = LocalAssistantEngine(
        deviceControl: deviceControl,
        reminderService: reminderService,
        noteService: noteService,
        voiceManager: voiceManager,
        backendClient: backendClient,
      );

      final parsed = OfflineIntentParser.parse("What's Python?");
      expect(parsed.action, CompanionAction.routeToBackend);

      final result = await engine.executeIntent(parsed, isBackendOnline: true);
      expect(result.isSuccess, isTrue);
      expect(result.speechResponse, contains('Python is a high-level'));
    });

    test('Query "What is Python?" when Ollama is stopped returns specific service error', () async {
      final mockHttp = MockClient((request) async {
        if (request.url.path == '/chat') {
          return http.Response(
            json.encode({
              'detail': 'I cannot reach Ollama, Sir. The Ollama service is not currently running on this workstation.'
            }),
            500,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(host: '192.168.29.202', port: 8000),
        httpClient: mockHttp,
      );

      final engine = LocalAssistantEngine(
        deviceControl: deviceControl,
        reminderService: reminderService,
        noteService: noteService,
        voiceManager: voiceManager,
        backendClient: backendClient,
      );

      final parsed = OfflineIntentParser.parse("What is Python?");
      final result = await engine.executeIntent(parsed, isBackendOnline: true);
      expect(result.isSuccess, isFalse);
      expect(result.speechResponse, contains('I cannot reach Ollama'));
      expect(result.speechResponse, contains('Retaining local standby'));
    });

    test('Query "What is Python?" when on mobile data off LAN detects private IP timeout', () async {
      final mockHttp = MockClient((request) async {
        throw TimeoutException('Connection timed out');
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(host: '192.168.29.202', port: 8000),
        httpClient: mockHttp,
      );

      final engine = LocalAssistantEngine(
        deviceControl: deviceControl,
        reminderService: reminderService,
        noteService: noteService,
        voiceManager: voiceManager,
        backendClient: backendClient,
      );

      final parsed = OfflineIntentParser.parse("What is Python?");
      final result = await engine.executeIntent(parsed, isBackendOnline: true);
      expect(result.isSuccess, isFalse);
      expect(result.speechResponse, contains('mobile data'));
      expect(result.speechResponse, contains('home Wi-Fi'));
    });

    test('Query "What is Python?" when workstation is completely offline returns honest offline fallback', () async {
      final backendClient = BackendClient(
        config: const ConnectionConfig(host: '192.168.29.202', port: 8000),
      );

      final engine = LocalAssistantEngine(
        deviceControl: deviceControl,
        reminderService: reminderService,
        noteService: noteService,
        voiceManager: voiceManager,
        backendClient: backendClient,
      );

      final parsed = OfflineIntentParser.parse("What is Python?");
      final result = await engine.executeIntent(parsed, isBackendOnline: false);
      expect(result.isSuccess, isFalse);
      expect(result.speechResponse, contains('requires the Windows workstation neural reasoning core'));
      expect(result.speechResponse, contains('currently offline'));
    });

    test('Supported local command executes 100% on-device with laptop and internet offline', () async {
      final backendClient = BackendClient(
        config: const ConnectionConfig(host: '192.168.29.202', port: 8000),
      );

      final engine = LocalAssistantEngine(
        deviceControl: deviceControl,
        reminderService: reminderService,
        noteService: noteService,
        voiceManager: voiceManager,
        backendClient: backendClient,
      );

      // Local math calculation
      final mathParsed = OfflineIntentParser.parse("What is 25 times 4");
      expect(mathParsed.action, CompanionAction.calculateMath);
      final mathRes = await engine.executeIntent(mathParsed, isBackendOnline: false);
      expect(mathRes.isSuccess, isTrue);
      expect(mathRes.speechResponse, contains('100'));

      // Local date & time inquiry
      final timeParsed = OfflineIntentParser.parse("What time is it?");
      expect(timeParsed.action, CompanionAction.queryDateTime);
      final timeRes = await engine.executeIntent(timeParsed, isBackendOnline: false);
      expect(timeRes.isSuccess, isTrue);
      expect(timeRes.speechResponse, contains('The time is'));

      // Local flashlight toggle
      final flashParsed = OfflineIntentParser.parse("Turn on flashlight");
      expect(flashParsed.action, CompanionAction.toggleFlashlight);
      final flashRes = await engine.executeIntent(flashParsed, isBackendOnline: false);
      expect(flashRes.isSuccess, isTrue);
      expect(flashRes.speechResponse, contains('Flashlight is now on'));
    });

    test('Reminder scheduling warns honestly when notification permission is denied', () async {
      // Mock notifications permission denied
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(remindersChannel, (MethodCall call) async {
        if (call.method == 'hasNotificationPermission') return false;
        if (call.method == 'scheduleAlarm') return {'success': true, 'isExact': true};
        return true;
      });

      final backendClient = BackendClient();
      final engine = LocalAssistantEngine(
        deviceControl: deviceControl,
        reminderService: reminderService,
        noteService: noteService,
        voiceManager: voiceManager,
        backendClient: backendClient,
      );

      final parsed = OfflineIntentParser.parse("Remind me to take medication in 30 minutes");
      expect(parsed.action, CompanionAction.setReminder);

      final res = await engine.executeIntent(parsed, isBackendOnline: false);
      expect(res.isSuccess, isTrue);
      expect(res.speechResponse, contains('Verified. Reminder scheduled'));
      expect(res.speechResponse, contains('notification permission is not granted'));
    });

    test('Reminder scheduling indicates inexact battery-safe mode when exact alarms disallowed', () async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(remindersChannel, (MethodCall call) async {
        if (call.method == 'hasNotificationPermission') return true;
        if (call.method == 'canScheduleExactAlarms') return false;
        if (call.method == 'scheduleAlarm') return {'success': true, 'isExact': false};
        return true;
      });

      final backendClient = BackendClient();
      final engine = LocalAssistantEngine(
        deviceControl: deviceControl,
        reminderService: reminderService,
        noteService: noteService,
        voiceManager: voiceManager,
        backendClient: backendClient,
      );

      final parsed = OfflineIntentParser.parse("Remind me to call John in 15 minutes");
      final res = await engine.executeIntent(parsed, isBackendOnline: false);
      expect(res.isSuccess, isTrue);
      expect(res.speechResponse, contains('inexact scheduling'));
    });

    test('Empty or malformed backend response handles error safely', () async {
      final mockHttp = MockClient((request) async {
        return http.Response('{bad json}', 200, headers: {'content-type': 'application/json'});
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(host: '192.168.29.202', port: 8000),
        httpClient: mockHttp,
      );

      final engine = LocalAssistantEngine(
        deviceControl: deviceControl,
        reminderService: reminderService,
        noteService: noteService,
        voiceManager: voiceManager,
        backendClient: backendClient,
      );

      final parsed = OfflineIntentParser.parse("Explain quantum entanglement");
      final res = await engine.executeIntent(parsed, isBackendOnline: true);
      expect(res.isSuccess, isFalse);
      expect(res.speechResponse, contains('Network error'));
      expect(res.speechResponse, contains('Retaining local standby'));
    });
  });
}
