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

  group('Forensic Remediation Regression Suite', () {
    const voiceChannel = MethodChannel('com.jarvis.companion/voice');
    const deviceChannel = MethodChannel('com.jarvis.companion/device');
    late SharedPreferences prefs;

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      prefs = await SharedPreferences.getInstance();

      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(deviceChannel, (MethodCall call) async {
        return true;
      });
    });

    tearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(voiceChannel, null);
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(deviceChannel, null);
    });

    test('VoiceManager.speak() succeeds when isReady=true even if isBritish=false (US/Default fallback)', () async {
      final calls = <String>[];
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(voiceChannel, (MethodCall call) async {
        calls.add(call.method);
        if (call.method == 'getVoiceStatus') {
          return {
            'isReady': true,
            'isBritish': false, // Fallback American or default English voice
            'status': 'READY',
            'message': 'Ready: English standard active',
          };
        }
        if (call.method == 'speak') {
          return true;
        }
        return true;
      });

      final vm = VoiceManager();
      await vm.init(forcePlatformFallback: false);

      final spoke = await vm.speak('Good morning, Sir.');
      expect(spoke, isTrue);
      expect(calls, contains('speak'));
    });

    test('LocalAssistantEngine probes backend dynamically when isBackendOnline=false', () async {
      final mockHttp = MockClient((request) async {
        if (request.url.path == '/status') {
          return http.Response(
            json.encode({'backend': 'online'}),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (request.url.path == '/chat') {
          return http.Response(
            json.encode({
              'response': 'Dynamic probe successful, Sir.',
              'session_id': 'test-session',
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not found', 404);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(host: '127.0.0.1', port: 8000),
        httpClient: mockHttp,
      );

      final vm = VoiceManager();
      await vm.init(forcePlatformFallback: true);

      final engine = LocalAssistantEngine(
        deviceControl: DeviceControlService(),
        reminderService: ReminderService(prefs),
        noteService: NoteService(prefs),
        voiceManager: vm,
        backendClient: backendClient,
      );

      final parsed = OfflineIntentParser.parse("What is Python?");
      expect(parsed.action, CompanionAction.routeToBackend);

      // Pass isBackendOnline: false (as if app booted while workstation was starting)
      final result = await engine.executeIntent(parsed, isBackendOnline: false);

      expect(result.isSuccess, isTrue);
      expect(result.speechResponse, contains('Dynamic probe successful, Sir.'));
    });
  });
}
