import 'dart:convert';
import 'dart:io';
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
import 'package:jarvis_companion/services/sync_engine.dart';
import 'package:jarvis_companion/services/voice_manager.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('J.A.R.V.I.S. 2.0 — Mobile Privacy Boundary & Phone Health Removal Tests', () {

    // ─────────────────────────────────────────────────────────────
    // 1. AndroidManifest.xml Least Privilege & Permission Audit
    // ─────────────────────────────────────────────────────────────
    test('1. AndroidManifest.xml contains ZERO broad file, media, camera, contacts, or SMS permissions', () {
      final manifestFile = File('android/app/src/main/AndroidManifest.xml');
      expect(manifestFile.existsSync(), isTrue, reason: 'AndroidManifest.xml must exist at specified path');

      final manifestContent = manifestFile.readAsStringSync();

      // Forbidden Storage Permissions
      expect(manifestContent.contains('android.permission.READ_EXTERNAL_STORAGE'), isFalse,
          reason: 'READ_EXTERNAL_STORAGE violates mobile file privacy');
      expect(manifestContent.contains('android.permission.WRITE_EXTERNAL_STORAGE'), isFalse,
          reason: 'WRITE_EXTERNAL_STORAGE violates mobile file privacy');
      expect(manifestContent.contains('android.permission.MANAGE_EXTERNAL_STORAGE'), isFalse,
          reason: 'MANAGE_EXTERNAL_STORAGE violates mobile file privacy');

      // Forbidden Media Permissions
      expect(manifestContent.contains('android.permission.READ_MEDIA_IMAGES'), isFalse,
          reason: 'READ_MEDIA_IMAGES violates personal photo privacy');
      expect(manifestContent.contains('android.permission.READ_MEDIA_VIDEO'), isFalse,
          reason: 'READ_MEDIA_VIDEO violates personal video privacy');
      expect(manifestContent.contains('android.permission.READ_MEDIA_AUDIO'), isFalse,
          reason: 'READ_MEDIA_AUDIO violates personal audio privacy');

      // Forbidden Hardware / Sensitive Permissions
      expect(manifestContent.contains('<uses-permission android:name="android.permission.CAMERA"'), isFalse,
          reason: 'CAMERA permission must be absent since flashlight uses CameraManager.setTorchMode without camera hardware capture');
      expect(manifestContent.contains('android.permission.READ_CONTACTS'), isFalse,
          reason: 'READ_CONTACTS violates personal contacts privacy');
      expect(manifestContent.contains('android.permission.WRITE_CONTACTS'), isFalse,
          reason: 'WRITE_CONTACTS violates personal contacts privacy');
      expect(manifestContent.contains('android.permission.READ_SMS'), isFalse,
          reason: 'READ_SMS violates personal message privacy');
      expect(manifestContent.contains('android.permission.SEND_SMS'), isFalse,
          reason: 'SEND_SMS violates personal message privacy');
      expect(manifestContent.contains('android.permission.ACCESS_FINE_LOCATION'), isFalse,
          reason: 'ACCESS_FINE_LOCATION violates personal location privacy');

      // Approved Least-Privilege Permissions
      expect(manifestContent.contains('android.permission.INTERNET'), isTrue);
      expect(manifestContent.contains('android.permission.ACCESS_NETWORK_STATE'), isTrue);
      expect(manifestContent.contains('android.permission.RECORD_AUDIO'), isTrue);
      expect(manifestContent.contains('android.permission.POST_NOTIFICATIONS'), isTrue);
      expect(manifestContent.contains('android.permission.SCHEDULE_EXACT_ALARM'), isTrue);
      expect(manifestContent.contains('android.permission.FLASHLIGHT'), isTrue);
      expect(manifestContent.contains('android.permission.RECEIVE_BOOT_COMPLETED'), isTrue);
    });

    // ─────────────────────────────────────────────────────────────
    // 2. Phone Health Feature Removal Verification
    // ─────────────────────────────────────────────────────────────
    test('2. Phone health queries are intercepted and deterministically rejected with removal notice', () {
      final healthQueries = [
        'phone health',
        'check phone health',
        'how is my phone health',
        'device health',
        'battery health',
        'battery drain',
        'battery degradation',
        'phone temperature',
        'device temperature',
        'is my phone overheating',
        'storage analysis',
        'storage usage',
        'storage alert',
        'storage full',
        'crash monitor',
        'device diagnostics',
        'hardware health',
      ];

      for (final query in healthQueries) {
        final parsed = OfflineIntentParser.parse(query);
        expect(parsed.action, equals(CompanionAction.healthFeatureRemoved),
            reason: 'Query "$query" must map to CompanionAction.healthFeatureRemoved');
        expect(parsed.isSuccess, isFalse);
        expect(
          parsed.speechResponse.toLowerCase(),
          contains('permanently removed'),
          reason: 'Query "$query" speech response must explain permanent removal',
        );
      }
    });

    test('3. General Android battery queries continue to work (on-demand query preserved)', () {
      final batteryQueries = [
        'battery',
        'battery status',
        'battery level',
        'check battery',
        'how much charge',
        'battery percentage',
        'is the phone charging',
      ];

      for (final query in batteryQueries) {
        final parsed = OfflineIntentParser.parse(query);
        expect(parsed.action, equals(CompanionAction.getBatteryStatus),
            reason: 'Query "$query" must map to CompanionAction.getBatteryStatus');
      }
    });

    // ─────────────────────────────────────────────────────────────
    // 3. Mobile File & Personal Storage Privacy Boundary
    // ─────────────────────────────────────────────────────────────
    test('4. Personal file browsing and storage access requests are strictly denied', () {
      final fileQueries = [
        'read my files',
        'read my photos',
        'browse files',
        'show my files',
        'browse my downloads',
        'show my downloads',
        'read downloads',
        'scan storage',
        'scan my storage',
        'scan my phone',
        'scan my files',
        'read my documents',
        'upload my documents',
        'copy my files',
        'read my whatsapp messages',
        'read sms',
        'read my messages',
        'read clipboard',
        'read my clipboard',
        'take a screenshot',
        'capture screenshot',
      ];

      for (final query in fileQueries) {
        final parsed = OfflineIntentParser.parse(query);
        expect(parsed.action, equals(CompanionAction.privacyBoundaryDenial),
            reason: 'Query "$query" must be denied under CompanionAction.privacyBoundaryDenial');
        expect(parsed.isSuccess, isFalse);
        expect(
          parsed.speechResponse.toLowerCase(),
          anyOf(
            contains('strict mobile file privacy boundaries'),
            contains('do not have access to personal files'),
          ),
          reason: 'Query "$query" response must enforce strict file privacy',
        );
      }
    });

    test('5. LocalAssistantEngine safely executes privacy and health denials without side effects', () async {
      SharedPreferences.setMockInitialValues({});
      final prefs = await SharedPreferences.getInstance();

      final reminderService = ReminderService(prefs);
      final noteService = NoteService(prefs);
      final voiceManager = VoiceManager();
      final deviceControl = DeviceControlService();
      final backendClient = BackendClient(config: const ConnectionConfig());

      final engine = LocalAssistantEngine(
        deviceControl: deviceControl,
        reminderService: reminderService,
        noteService: noteService,
        voiceManager: voiceManager,
        backendClient: backendClient,
      );

      // Execute file privacy denial
      final fileIntent = OfflineIntentParser.parse('read my photos');
      final fileRes = await engine.executeIntent(fileIntent);
      expect(fileRes.isSuccess, isFalse);
      expect(fileRes.data['denied'], isTrue);
      expect(fileRes.speechResponse, contains('strict mobile file privacy boundaries'));

      // Execute health removal denial
      final healthIntent = OfflineIntentParser.parse('battery health');
      final healthRes = await engine.executeIntent(healthIntent);
      expect(healthRes.isSuccess, isFalse);
      expect(healthRes.data['denied'], isTrue);
      expect(healthRes.speechResponse, contains('permanently removed'));
    });

    // ─────────────────────────────────────────────────────────────
    // 4. Network & Sync Payload Purity (Zero File Transmission)
    // ─────────────────────────────────────────────────────────────
    test('6. Notes sync payload transmits ONLY text fields and zero filesystem paths or binaries', () async {
      SharedPreferences.setMockInitialValues({});
      final prefs = await SharedPreferences.getInstance();

      final noteService = NoteService(prefs);
      await noteService.init();

      // Create local user notes
      await noteService.addNote(
        title: 'Project Ideas',
        content: 'Design offline-first companion architecture.',
      );
      await noteService.addNote(
        title: 'Meeting Notes',
        content: 'Review privacy boundaries and permission minimization.',
      );

      final reminderService = ReminderService(prefs);
      await reminderService.init();

      List<Map<String, dynamic>> capturedPayloadNotes = [];

      final mockClient = MockClient((request) async {
        if (request.url.path == '/status') {
          return http.Response(json.encode({'status': 'ok'}), 200);
        }
        if (request.url.path == '/api/notes/sync') {
          final decoded = json.decode(request.body) as Map<String, dynamic>;
          final notesList = decoded['notes'] as List<dynamic>;
          capturedPayloadNotes = notesList.map((e) => e as Map<String, dynamic>).toList();
          return http.Response(json.encode({'status': 'ok', 'notes': capturedPayloadNotes}), 200);
        }
        if (request.url.path == '/api/notes') {
          return http.Response(json.encode({'status': 'ok', 'notes': []}), 200);
        }
        return http.Response('Not found', 404);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(host: '127.0.0.1', port: 8000),
        httpClient: mockClient,
      );

      final syncEngine = SyncEngine(
        backendClient: backendClient,
        reminderService: reminderService,
        noteService: noteService,
      );

      final report = await syncEngine.syncAll();
      expect(report.notesSynced, equals(2));
      expect(capturedPayloadNotes.length, equals(2));

      const allowedKeys = {
        'id',
        'title',
        'content',
        'is_pinned',
        'is_archived',
        'created_at',
        'updated_at',
      };

      for (final noteMap in capturedPayloadNotes) {
        // Assert every single key in the outgoing payload is in the allowed whitelist
        for (final key in noteMap.keys) {
          expect(allowedKeys.contains(key), isTrue,
              reason: 'Payload contains unapproved key: $key');
        }

        // Verify content does not leak device filesystem paths
        final contentStr = noteMap['content'].toString();
        expect(contentStr.contains('/storage/emulated/0'), isFalse);
        expect(contentStr.contains('/sdcard'), isFalse);
        expect(contentStr.contains('/data/user/0'), isFalse);
        expect(contentStr.contains('/DCIM'), isFalse);

        // Verify no binary blobs or image data
        expect(noteMap.containsKey('file'), isFalse);
        expect(noteMap.containsKey('file_path'), isFalse);
        expect(noteMap.containsKey('media'), isFalse);
        expect(noteMap.containsKey('bytes'), isFalse);
        expect(noteMap.containsKey('blob'), isFalse);
      }
    });

    // ─────────────────────────────────────────────────────────────
    // 5. Preserved Features Functionality Regression Verification
    // ─────────────────────────────────────────────────────────────
    test('7. Allowed core offline commands continue to parse cleanly without regressions', () {
      // Flashlight
      final flashOn = OfflineIntentParser.parse('turn on flashlight');
      expect(flashOn.action, equals(CompanionAction.toggleFlashlight));
      expect(flashOn.parameters['enabled'], isTrue);

      final flashOff = OfflineIntentParser.parse('turn off flashlight');
      expect(flashOff.action, equals(CompanionAction.toggleFlashlight));
      expect(flashOff.parameters['enabled'], isFalse);

      // Volume
      final vol = OfflineIntentParser.parse('set volume to 80%');
      expect(vol.action, equals(CompanionAction.setVolume));
      expect(vol.parameters['percentage'], equals(80));

      // Reminders
      final rem = OfflineIntentParser.parse('remind me to prepare presentation in 20 minutes');
      expect(rem.action, equals(CompanionAction.setReminder));
      expect(rem.parameters['title'], equals('prepare presentation'));
      expect(rem.parameters['durationSeconds'], equals(1200));

      // Notes
      final note = OfflineIntentParser.parse('take a note submit quarterly budget report');
      expect(note.action, equals(CompanionAction.takeNote));
      expect(note.parameters['content'], equals('submit quarterly budget report'));

      // Math
      final math = OfflineIntentParser.parse('what is 42 multiplied by 8');
      expect(math.action, equals(CompanionAction.calculateMath));
      expect(math.speechResponse, contains('336'));

      // Time
      final time = OfflineIntentParser.parse('what time is it');
      expect(time.action, equals(CompanionAction.queryDateTime));
    });
  });
}
