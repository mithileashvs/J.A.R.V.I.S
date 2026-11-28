import 'package:jarvis_companion/services/secure_storage_service.dart';
import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jarvis_companion/models/connection_config.dart';
import 'package:jarvis_companion/models/note.dart';
import 'package:jarvis_companion/services/backend_client.dart';
import 'package:jarvis_companion/services/reminder_service.dart';
import 'package:jarvis_companion/services/note_service.dart';
import 'package:jarvis_companion/services/sync_engine.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('SyncEngine Tests', () {
    late ReminderService reminderService;
    late NoteService noteService;

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      final prefs = await SharedPreferences.getInstance();
      reminderService = ReminderService(prefs);
      await reminderService.init();

      noteService = NoteService(prefs);
      await noteService.init();
    });

    test('Sync retains unsynced items when backend is offline', () async {
      final mockClient = MockClient((request) async {
        return http.Response('Network unreachable', 503);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(),
        httpClient: mockClient,
      );

      await reminderService.addReminder(
        title: 'Offline reminder',
        dueTime: DateTime.now().add(const Duration(hours: 1)),
      );

      await noteService.addNote(
        title: 'Offline note',
        content: 'Testing offline retention',
      );

      final engine = SyncEngine(
        backendClient: backendClient,
        reminderService: reminderService,
        noteService: noteService,
      );

      final report = await engine.syncAll();
      expect(report.isBackendOnline, isFalse);
      expect(report.remindersSynced, 0);
      expect(report.notesSynced, 0);

      // Verify local items remain pending sync
      expect(reminderService.getUnsyncedReminders().length, 1);
      expect(noteService.getUnsyncedNotes().length, 1);
    });

    test('Sync transmits reminders and notes via REST API and updates sync status when backend is online', () async {
      final syncedNotesPayload = <Map<String, dynamic>>[];
      final syncedRemindersPayload = <Map<String, dynamic>>[];

      final mockClient = MockClient((request) async {
        if (request.url.path == '/status') {
          return http.Response(
            json.encode({'backend': 'online'}),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (request.url.path == '/api/reminders/sync') {
          final payload = json.decode(request.body) as Map<String, dynamic>;
          final rems = payload['reminders'] as List<dynamic>;
          syncedRemindersPayload.addAll(rems.map((e) => e as Map<String, dynamic>));
          return http.Response(
            json.encode({'status': 'ok', 'synced': rems.length, 'reminders': rems}),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (request.url.path == '/api/reminders') {
          return http.Response(
            json.encode({'status': 'ok', 'reminders': []}),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (request.url.path == '/api/notes/sync') {
          final payload = json.decode(request.body) as Map<String, dynamic>;
          final notes = payload['notes'] as List<dynamic>;
          syncedNotesPayload.addAll(notes.map((e) => e as Map<String, dynamic>));
          return http.Response(
            json.encode({'status': 'ok', 'synced': notes.length, 'notes': notes}),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (request.url.path == '/api/notes') {
          return http.Response(
            json.encode({'status': 'ok', 'notes': []}),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(),
        httpClient: mockClient,
      );

      await reminderService.addReminder(
        title: 'Workstation deployment checklist',
        dueTime: DateTime.now().add(const Duration(hours: 2)),
      );

      await noteService.addNote(
        title: 'Deployment note',
        content: 'All tests green',
      );

      final engine = SyncEngine(
        backendClient: backendClient,
        reminderService: reminderService,
        noteService: noteService,
      );

      final report = await engine.syncAll();
      expect(report.isBackendOnline, isTrue);
      expect(report.remindersSynced, 1);
      expect(report.notesSynced, 1);

      // Verify all marked synced
      expect(reminderService.getUnsyncedReminders().isEmpty, isTrue);
      expect(noteService.getUnsyncedNotes().isEmpty, isTrue);
      // Verify reminders and notes were sent via REST endpoints
      expect(syncedRemindersPayload.length, 1);
      expect(syncedRemindersPayload.first['title'], 'Workstation deployment checklist');
      expect(syncedNotesPayload.length, 1);
      expect(syncedNotesPayload.first['title'], 'Deployment note');
    });

    test('Sync pulls remote notes from Windows backend and merges locally', () async {
      final mockClient = MockClient((request) async {
        if (request.url.path == '/status') {
          return http.Response(json.encode({'backend': 'online'}), 200, headers: {'content-type': 'application/json'});
        }
        if (request.url.path == '/api/notes/sync') {
          return http.Response(json.encode({'status': 'ok', 'synced': 0, 'notes': []}), 200, headers: {'content-type': 'application/json'});
        }
        if (request.url.path == '/api/notes') {
          return http.Response(
            json.encode({
              'status': 'ok',
              'notes': [
                {
                  'id': 'remote_note_1',
                  'title': 'Remote Laptop Note',
                  'content': 'Created on Windows workstation',
                  'is_pinned': true,
                  'is_archived': false,
                  'updated_at': '2026-10-25T14:30:00.000Z',
                }
              ]
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(),
        httpClient: mockClient,
      );

      final engine = SyncEngine(
        backendClient: backendClient,
        reminderService: reminderService,
        noteService: noteService,
      );

      expect(noteService.getAllNotes().isEmpty, isTrue);

      final report = await engine.syncAll();
      expect(report.isBackendOnline, isTrue);

      // Verify note pulled and merged
      final localNotes = noteService.getAllNotes();
      expect(localNotes.length, 1);
      expect(localNotes.first.id, 'remote_note_1');
      expect(localNotes.first.title, 'Remote Laptop Note');
      expect(localNotes.first.isPinned, isTrue);
      expect(localNotes.first.isSynced, isTrue);
    });

    test('Sync pulls remote reminders from Windows backend and merges locally (DEF-SYNC-01)', () async {
      final mockClient = MockClient((request) async {
        if (request.url.path == '/status') {
          return http.Response(json.encode({'backend': 'online'}), 200, headers: {'content-type': 'application/json'});
        }
        if (request.url.path == '/api/reminders/sync') {
          return http.Response(json.encode({'status': 'ok', 'synced': 0, 'reminders': []}), 200, headers: {'content-type': 'application/json'});
        }
        if (request.url.path == '/api/reminders') {
          return http.Response(
            json.encode({
              'status': 'ok',
              'reminders': [
                {
                  'id': 101,
                  'client_id': 'remote_rem_1',
                  'text': 'Remote Workstation Reminder',
                  'title': 'Remote Workstation Reminder',
                  'due_at': '2026-10-26T14:00:00.000Z',
                  'dueTime': '2026-10-26T14:00:00.000Z',
                  'status': 'PENDING',
                  'isCompleted': false,
                }
              ]
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (request.url.path == '/api/notes/sync') {
          return http.Response(json.encode({'status': 'ok', 'synced': 0, 'notes': []}), 200, headers: {'content-type': 'application/json'});
        }
        if (request.url.path == '/api/notes') {
          return http.Response(json.encode({'status': 'ok', 'notes': []}), 200, headers: {'content-type': 'application/json'});
        }
        return http.Response('Not Found', 404);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(),
        httpClient: mockClient,
      );

      final engine = SyncEngine(
        backendClient: backendClient,
        reminderService: reminderService,
        noteService: noteService,
      );

      expect(reminderService.getAllReminders().isEmpty, isTrue);

      final report = await engine.syncAll();
      expect(report.isBackendOnline, isTrue);

      // Verify reminder pulled and merged
      final localReminders = reminderService.getAllReminders();
      expect(localReminders.length, 1);
      expect(localReminders.first.id, 'remote_rem_1');
      expect(localReminders.first.title, 'Remote Workstation Reminder');
      expect(localReminders.first.isSynced, isTrue);
    });

    test('Conflict handling: local newer note is not overwritten by older remote note', () async {
      final now = DateTime.now();
      final olderTime = now.subtract(const Duration(hours: 5));

      final mockClient = MockClient((request) async {
        if (request.url.path == '/status') {
          return http.Response(json.encode({'backend': 'online'}), 200, headers: {'content-type': 'application/json'});
        }
        if (request.url.path == '/api/notes/sync') {
          return http.Response(json.encode({'status': 'ok', 'synced': 1, 'notes': []}), 200, headers: {'content-type': 'application/json'});
        }
        if (request.url.path == '/api/notes') {
          return http.Response(
            json.encode({
              'status': 'ok',
              'notes': [
                {
                  'id': 'shared_note_1',
                  'title': 'Old Remote Title',
                  'content': 'Old Remote Content',
                  'is_pinned': false,
                  'is_archived': false,
                  'updated_at': olderTime.toUtc().toIso8601String(),
                }
              ]
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(),
        httpClient: mockClient,
      );

      // Seed local note with newer timestamp
      final localNote = Note(
        id: 'shared_note_1',
        title: 'Newer Local Title',
        content: 'Newer Local Content',
        updatedAt: now,
        isSynced: false,
      );
      await noteService.mergeRemoteNotes([localNote]);

      final engine = SyncEngine(
        backendClient: backendClient,
        reminderService: reminderService,
        noteService: noteService,
      );

      await engine.syncAll();

      // Local newer title remains preserved
      final currentNote = noteService.getAllNotes().firstWhere((n) => n.id == 'shared_note_1');
      expect(currentNote.title, 'Newer Local Title');
    });

    test('Auth rejection: 401 from backend does not corrupt local notes', () async {
      final mockClient = MockClient((request) async {
        if (request.url.path == '/status') {
          return http.Response(json.encode({'backend': 'online'}), 200, headers: {'content-type': 'application/json'});
        }
        // Authentication fails on protected endpoints
        return http.Response(
          json.encode({'detail': 'Unauthorized: valid Bearer token required'}),
          401,
          headers: {'content-type': 'application/json'},
        );
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(),
        httpClient: mockClient,
      );

      await noteService.addNote(
        title: 'Sensitive Note',
        content: 'Must not be lost or corrupted',
      );

      final engine = SyncEngine(
        backendClient: backendClient,
        reminderService: reminderService,
        noteService: noteService,
      );

      final report = await engine.syncAll();
      expect(report.isBackendOnline, isTrue);
      expect(report.notesSynced, 0);

      // Note remains safe and pending sync locally
      expect(noteService.getAllNotes().length, 1);
      expect(noteService.getUnsyncedNotes().length, 1);
      expect(noteService.getAllNotes().first.title, 'Sensitive Note');
    });

    test('Task Y1: Monotonic revision cursor migration and increment', () async {
      final requestedUrls = <String>[];
      final mockClient = MockClient((request) async {
        requestedUrls.add(request.url.toString());
        if (request.url.path == '/api/sync/changes') {
          return http.Response(
            json.encode({
              'status': 'ok',
              'high_water_rev': 42,
              'changes': {
                'notes': [
                  {
                    'id': 'note_rev_1',
                    'title': 'Remote Note 1',
                    'content': 'Content 1',
                    'rev': 42,
                  }
                ],
                'reminders': [],
              },
              'conflicts': [],
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not found', 404);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(),
        httpClient: mockClient,
      );

      final engine = SyncEngine(
        backendClient: backendClient,
        reminderService: reminderService,
        noteService: noteService,
      );

      final mockStorage = _TestSecureStorage();
      // Case A: No sync_rev yet, but legacy sync_cursor exists -> migrates once
      await mockStorage.saveSyncCursor('2026-11-09T00:00:00Z');

      final count = await engine.syncIncremental(mockStorage);
      expect(count, 1);
      expect(requestedUrls.first, contains('since=2026-11-09T00:00:00Z'));
      // Revision cursor updated to 42
      expect(await mockStorage.getSyncRev(), 42);

      // Case B: Subsequent pull uses since_rev=42
      await engine.syncIncremental(mockStorage);
      expect(requestedUrls.last, contains('since_rev=42'));
    });

    test('Task Y1: Base_rev and generated op_id transmission on pushSyncWithRevisions', () async {
      Map<String, dynamic>? capturedBody;
      final mockClient = MockClient((request) async {
        if (request.url.path == '/api/sync/push') {
          capturedBody = json.decode(request.body) as Map<String, dynamic>;
          return http.Response(
            json.encode({
              'status': 'ok',
              'applied': {'notes': 1, 'reminders': 0, 'tasks': 0},
              'conflicts': [],
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not found', 404);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(),
        httpClient: mockClient,
      );

      final engine = SyncEngine(
        backendClient: backendClient,
        reminderService: reminderService,
        noteService: noteService,
      );

      final mockStorage = _TestSecureStorage();
      await mockStorage.saveSyncRev(15);

      await noteService.addNote(
        title: 'Draft for Push',
        content: 'Content to sync with revision',
      );

      final res = await engine.pushSyncWithRevisions(mockStorage);
      expect(res, isNotNull);
      expect(capturedBody, isNotNull);

      final pushedNotes = capturedBody!['notes'] as List<dynamic>;
      expect(pushedNotes.length, 1);
      final firstNote = pushedNotes[0] as Map<String, dynamic>;
      // Verifies base_rev and op_id are transmitted
      expect(firstNote['base_rev'], 15);
      expect(firstNote['op_id'], startsWith('op_'));
    });

    test('Task Y1: Conflict processing stores conflicts returned from backend', () async {
      final mockClient = MockClient((request) async {
        if (request.url.path == '/api/sync/changes') {
          return http.Response(
            json.encode({
              'status': 'ok',
              'high_water_rev': 50,
              'changes': {'notes': [], 'reminders': []},
              'conflicts': [
                {
                  'entity_type': 'tasks',
                  'entity_id': 'task_123',
                  'client_base_rev': 10,
                  'server_rev': 12,
                  'resolution': 'task_completed_won',
                }
              ],
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not found', 404);
      });

      final backendClient = BackendClient(
        config: const ConnectionConfig(),
        httpClient: mockClient,
      );

      final engine = SyncEngine(
        backendClient: backendClient,
        reminderService: reminderService,
        noteService: noteService,
      );

      final mockStorage = _TestSecureStorage();
      await mockStorage.saveSyncRev(10);

      await engine.syncIncremental(mockStorage);
      expect(engine.lastConflicts.length, 1);
      expect(engine.lastConflicts[0]['resolution'], 'task_completed_won');
    });
  });
}

class _TestSecureStorage extends SecureStorageService {
  final Map<String, String> _data = {};

  @override
  Future<void> saveSyncCursor(String cursor) async => _data['jarvis_sync_cursor'] = cursor;
  @override
  Future<String?> getSyncCursor() async => _data['jarvis_sync_cursor'];
  @override
  Future<void> saveSyncRev(int rev) async => _data['jarvis_sync_rev'] = rev.toString();
  @override
  Future<int?> getSyncRev() async {
    final str = _data['jarvis_sync_rev'];
    return str != null ? int.tryParse(str) : null;
  }
}
