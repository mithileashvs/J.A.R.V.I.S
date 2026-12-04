import 'secure_storage_service.dart';
import 'backend_client.dart';
import 'reminder_service.dart';
import 'note_service.dart';
import '../models/note.dart';
import '../models/reminder.dart';

class SyncReport {
  final int remindersSynced;
  final int notesSynced;
  final bool isBackendOnline;

  const SyncReport({
    required this.remindersSynced,
    required this.notesSynced,
    required this.isBackendOnline,
  });
}

class SyncEngine {
  final BackendClient backendClient;
  final ReminderService reminderService;
  final NoteService noteService;

  SyncEngine({
    required this.backendClient,
    required this.reminderService,
    required this.noteService,
  });

  /// Attempt full sync with backend.
  Future<SyncReport> syncAll() async {
    final status = await backendClient.checkStatus();
    if (status == null) {
      return const SyncReport(
        remindersSynced: 0,
        notesSynced: 0,
        isBackendOnline: false,
      );
    }

    int syncedReminders = 0;
    int syncedNotes = 0;

    // Sync reminders using authenticated REST endpoints (DEF-SYNC-01)
    final pendingReminders = reminderService.getUnsyncedReminders();
    if (pendingReminders.isNotEmpty) {
      final remindersPayload = pendingReminders.map((r) => {
        'id': r.id,
        'client_id': r.id,
        'title': r.title,
        'text': r.title,
        'details': r.details,
        'dueTime': r.dueTime.toUtc().toIso8601String(),
        'due_at': r.dueTime.toUtc().toIso8601String(),
        'isCompleted': r.isCompleted,
        'status': r.status.name,
        'recurrence': r.recurrence.name,
        'created_at': r.createdAt.toUtc().toIso8601String(),
        'updated_at': r.createdAt.toUtc().toIso8601String(),
      }).toList();

      final batchResult = await backendClient.syncRemindersBatch(remindersPayload);
      if (batchResult != null) {
        final syncedIds = pendingReminders.map((r) => r.id).toList();
        await reminderService.markSynced(syncedIds);
        syncedReminders = syncedIds.length;
      }
    }

    // Pull remote reminders from Windows backend and merge locally (DEF-SYNC-01)
    final remoteRemindersData = await backendClient.fetchReminders();
    if (remoteRemindersData != null && remoteRemindersData.isNotEmpty) {
      final remoteReminders = remoteRemindersData.map((m) => Reminder.fromMap(m)).toList();
      await reminderService.mergeRemoteReminders(remoteReminders);
    }

    // Sync notes using authenticated REST endpoints
    final pendingNotes = noteService.getUnsyncedNotes();
    if (pendingNotes.isNotEmpty) {
      final notesPayload = pendingNotes.map((n) => {
        'id': n.id,
        'title': n.title,
        'content': n.content,
        'is_pinned': n.isPinned,
        'is_archived': n.isArchived,
        'created_at': n.updatedAt.toUtc().toIso8601String(),
        'updated_at': n.updatedAt.toUtc().toIso8601String(),
      }).toList();

      final batchResult = await backendClient.syncNotesBatch(notesPayload);
      if (batchResult != null) {
        final syncedIds = pendingNotes.map((n) => n.id).toList();
        await noteService.markSynced(syncedIds);
        syncedNotes = syncedIds.length;
      }
    }

    // Pull remote notes from Windows backend and merge locally
    final remoteNotesData = await backendClient.fetchNotes();
    if (remoteNotesData != null && remoteNotesData.isNotEmpty) {
      final remoteNotes = remoteNotesData.map((m) => Note.fromMap(m)).toList();
      await noteService.mergeRemoteNotes(remoteNotes);
    }

    return SyncReport(
      remindersSynced: syncedReminders,
      notesSynced: syncedNotes,
      isBackendOnline: true,
    );
  }
  /// List of conflict records returned from the most recent sync
  final List<Map<String, dynamic>> lastConflicts = [];

  /// Perform monotonic revision-based incremental synchronization (Phase 4 Task Y1).
  /// Falls back to migrating from old timestamp cursor once if since_rev is not yet set.
  Future<int> syncIncremental(SecureStorageService secureStorage) async {
    lastConflicts.clear();

    // 1. Determine revision cursor; migrate once from timestamp cursor if revision is null
    int? currentRev = await secureStorage.getSyncRev();
    Map<String, dynamic>? data;

    if (currentRev != null) {
      data = await backendClient.fetchSyncChanges(sinceRev: currentRev);
    } else {
      // Migrate once from legacy timestamp cursor
      final legacyCursor = await secureStorage.getSyncCursor();
      data = await backendClient.fetchSyncChanges(since: legacyCursor);
    }

    if (data == null || data['changes'] == null) {
      return 0;
    }

    final changes = data['changes'] as Map<String, dynamic>;
    int count = 0;

    // 2. Process Notes (batch non-deleted updates to avoid O(N^2) preference serialization)
    final rawNotes = changes['notes'] as List<dynamic>? ?? [];
    final notesToMerge = <Note>[];
    for (final item in rawNotes) {
      final n = item as Map<String, dynamic>;
      if (n['deleted_at'] != null) {
        if (notesToMerge.isNotEmpty) {
          await noteService.mergeRemoteNotes(notesToMerge);
          notesToMerge.clear();
        }
        await noteService.deleteNote(n['id'].toString());
      } else {
        notesToMerge.add(Note.fromMap(n));
      }
      count++;
    }
    if (notesToMerge.isNotEmpty) {
      await noteService.mergeRemoteNotes(notesToMerge);
    }

    // 3. Process Reminders (batch non-deleted updates to avoid repeated SharedPreferences writes)
    final rawReminders = changes['reminders'] as List<dynamic>? ?? [];
    final remindersToMerge = <Reminder>[];
    for (final item in rawReminders) {
      final r = item as Map<String, dynamic>;
      if (r['deleted_at'] != null) {
        if (remindersToMerge.isNotEmpty) {
          await reminderService.mergeRemoteReminders(remindersToMerge);
          remindersToMerge.clear();
        }
        await reminderService.deleteReminder(r['id'].toString());
      } else {
        remindersToMerge.add(Reminder.fromMap(r));
      }
      count++;
    }
    if (remindersToMerge.isNotEmpty) {
      await reminderService.mergeRemoteReminders(remindersToMerge);
    }

    // 4. Process Conflicts
    final rawConflicts = data['conflicts'] as List<dynamic>? ?? [];
    for (final c in rawConflicts) {
      if (c is Map<String, dynamic>) {
        lastConflicts.add(c);
      }
    }

    // 5. Update monotonic revision cursor
    final highWater = data['high_water_rev'];
    if (highWater != null) {
      final hwRev = highWater is int ? highWater : int.tryParse(highWater.toString());
      if (hwRev != null && hwRev >= (currentRev ?? 0)) {
        await secureStorage.saveSyncRev(hwRev);
      }
    }

    final serverTime = data['server_time'] as String?;
    if (serverTime != null) {
      await secureStorage.saveSyncCursor(serverTime);
    }
    return count;
  }

  /// Push local unsynced changes to Windows backend with monotonic base_rev and op_id (Phase 4 Task Y1)
  Future<Map<String, dynamic>?> pushSyncWithRevisions(SecureStorageService secureStorage) async {
    final baseRev = (await secureStorage.getSyncRev()) ?? 0;
    final nowMs = DateTime.now().millisecondsSinceEpoch;

    final pendingNotes = noteService.getUnsyncedNotes();
    final notesPayload = pendingNotes.map((n) => {
      'id': n.id,
      'title': n.title,
      'content': n.content,
      'is_pinned': n.isPinned,
      'is_archived': n.isArchived,
      'base_rev': baseRev,
      'op_id': 'op_${nowMs}_note_${n.id}',
      'updated_at': n.updatedAt.toUtc().toIso8601String(),
    }).toList();

    final pendingReminders = reminderService.getUnsyncedReminders();
    final remindersPayload = pendingReminders.map((r) => {
      'id': r.id,
      'client_id': r.id,
      'title': r.title,
      'text': r.title,
      'details': r.details,
      'due_at': r.dueTime.toUtc().toIso8601String(),
      'base_rev': baseRev,
      'op_id': 'op_${nowMs}_rem_${r.id}',
      'status': r.status.name,
      'recurrence': r.recurrence.name,
      'updated_at': r.createdAt.toUtc().toIso8601String(),
    }).toList();

    if (notesPayload.isEmpty && remindersPayload.isEmpty) {
      return {'status': 'ok', 'applied': {'notes': 0, 'reminders': 0, 'tasks': 0}, 'conflicts': []};
    }

    final res = await backendClient.pushSync(
      notes: notesPayload,
      reminders: remindersPayload,
    );

    if (res != null) {
      if (notesPayload.isNotEmpty) {
        await noteService.markSynced(pendingNotes.map((n) => n.id).toList());
      }
      if (remindersPayload.isNotEmpty) {
        await reminderService.markSynced(pendingReminders.map((r) => r.id).toList());
      }
      if (res['conflicts'] is List) {
        lastConflicts.addAll((res['conflicts'] as List).map((c) => c as Map<String, dynamic>));
      }
    }
    return res;
  }
}
