import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jarvis_companion/models/connection_config.dart';
import 'package:jarvis_companion/services/backend_client.dart';
import 'package:jarvis_companion/services/note_service.dart';
import 'package:jarvis_companion/services/reminder_service.dart';
import 'package:jarvis_companion/services/secure_storage_service.dart';
import 'package:jarvis_companion/services/sync_engine.dart';

class _Phase7MemorySecureStorage extends SecureStorageService {
  final Map<String, String> store = {};

  @override
  Future<void> saveSyncCursor(String cursor) async => store['sync_cursor'] = cursor;
  @override
  Future<String?> getSyncCursor() async => store['sync_cursor'];
  @override
  Future<void> saveSyncRev(int rev) async => store['sync_rev'] = rev.toString();
  @override
  Future<int?> getSyncRev() async => int.tryParse(store['sync_rev'] ?? '');
  @override
  Future<void> clearAuthCredentials() async {
    store.remove('device_token');
    store.remove('api_token');
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Phase 7 JAR-065 Android Sync Batching & Safety Tests', () {
    late SharedPreferences prefs;
    late NoteService noteService;
    late ReminderService reminderService;

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      prefs = await SharedPreferences.getInstance();
      noteService = NoteService(prefs);
      await noteService.init();
      reminderService = ReminderService(prefs);
      await reminderService.init();
    });

    test('syncIncremental preserves upsert/delete ordering across batched flushes', () async {
      final storage = _Phase7MemorySecureStorage();
      await storage.saveSyncRev(10);

      final client = MockClient((req) async {
        if (req.url.path == '/api/sync/changes') {
          return http.Response(
            json.encode({
              'status': 'ok',
              'high_water_rev': 25,
              'changes': {
                'notes': [
                  {
                    'id': 'n_1',
                    'title': 'Note 1',
                    'content': 'Created first',
                    'category': 'general',
                    'created_at': '2026-12-03T10:00:00Z',
                    'updated_at': '2026-12-03T10:00:00Z',
                  },
                  {
                    'id': 'n_2',
                    'title': 'Note 2',
                    'content': 'Created second',
                    'category': 'general',
                    'created_at': '2026-12-03T10:01:00Z',
                    'updated_at': '2026-12-03T10:01:00Z',
                  },
                  // Interleaved delete of n_1 must flush batch before removing n_1
                  {
                    'id': 'n_1',
                    'deleted_at': '2026-12-03T10:02:00Z',
                  },
                  // Upsert after delete must survive
                  {
                    'id': 'n_3',
                    'title': 'Note 3',
                    'content': 'Survives delete',
                    'category': 'general',
                    'created_at': '2026-12-03T10:03:00Z',
                    'updated_at': '2026-12-03T10:03:00Z',
                  },
                ],
                'reminders': [
                  {
                    'id': 'r_1',
                    'title': 'Rem 1',
                    'due_time': '2026-12-04T09:00:00Z',
                    'created_at': '2026-12-03T10:00:00Z',
                    'updated_at': '2026-12-03T10:00:00Z',
                  },
                  {
                    'id': 'r_1',
                    'deleted_at': '2026-12-03T10:02:00Z',
                  },
                  {
                    'id': 'r_2',
                    'title': 'Rem 2',
                    'due_time': '2026-12-04T10:00:00Z',
                    'created_at': '2026-12-03T10:03:00Z',
                    'updated_at': '2026-12-03T10:03:00Z',
                  },
                ],
              },
              'conflicts': [],
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not found', 404);
      });

      final backend = BackendClient(config: const ConnectionConfig(), httpClient: client);
      final engine = SyncEngine(
        backendClient: backend,
        reminderService: reminderService,
        noteService: noteService,
      );

      final count = await engine.syncIncremental(storage);
      expect(count, 7);
      expect(await storage.getSyncRev(), 25);

      final noteIds = noteService.getAllNotes().map((n) => n.id).toSet();
      expect(noteIds, containsAll(['n_2', 'n_3']));
      expect(noteIds, isNot(contains('n_1')));

      final remIds = reminderService.getAllReminders().map((r) => r.id).toSet();
      expect(remIds, contains('r_2'));
      expect(remIds, isNot(contains('r_1')));
    });

    test('Auth revocation/expiry (401/403) does not lose pending items or auto-replay mutating actions', () async {
      final storage = _Phase7MemorySecureStorage();
      await storage.saveSyncRev(10);

      final client = MockClient((req) async {
        if (req.url.path == '/status') {
          return http.Response(json.encode({'error': 'revoked'}), 401);
        }
        if (req.url.path == '/api/sync/changes') {
          return http.Response(json.encode({'error': 'unauthorized'}), 401);
        }
        return http.Response(json.encode({'error': 'unauthorized'}), 401);
      });

      final backend = BackendClient(config: const ConnectionConfig(), httpClient: client);
      final engine = SyncEngine(
        backendClient: backend,
        reminderService: reminderService,
        noteService: noteService,
      );

      await noteService.addNote(title: 'Pending offline note', content: 'Must not vanish');
      final pulled = await engine.syncIncremental(storage);
      expect(pulled, 0);
      expect(await storage.getSyncRev(), 10);
      expect(noteService.getUnsyncedNotes().length, 1);

      // Unsafe mutating action must still be refused by safe offline queue
      expect(
        () => backend.enqueueSafeOfflineOperation(OfflinePendingOperation(
          id: 'p7_unsafe_op',
          kind: 'tool_confirmation_approve',
          payload: {'tool': 'run_terminal_command'},
          queuedAt: DateTime.now(),
        )),
        throwsStateError,
      );

      backend.dispose();
    });
  });
}
