import 'package:shared_preferences/shared_preferences.dart';
import '../models/note.dart';

class NoteService {
  static const String _storageKey = 'jarvis_companion_notes';
  final SharedPreferences? _prefs;
  final List<Note> _inMemoryList = [];

  NoteService([this._prefs]);

  Future<void> init() async {
    if (_prefs == null) return;
    final raw = _prefs.getStringList(_storageKey) ?? [];
    _inMemoryList.clear();
    for (final item in raw) {
      try {
        _inMemoryList.add(Note.fromJson(item));
      } catch (_) {}
    }
  }

  Future<Note?> addNote({
    required String title,
    required String content,
    bool isPinned = false,
    bool isArchived = false,
  }) async {
    final note = Note(
      id: 'note_${DateTime.now().millisecondsSinceEpoch}_${_inMemoryList.length}',
      title: title,
      content: content,
      isPinned: isPinned,
      isArchived: isArchived,
      isSynced: false,
    );

    _inMemoryList.add(note);

    if (_prefs != null) {
      final success = await _persist();
      if (!success) {
        _inMemoryList.removeWhere((n) => n.id == note.id);
        return null;
      }
    }
    return note;
  }

  List<Note> getAllNotes() => List.unmodifiable(_inMemoryList);

  List<Note> getPinnedNotes() => _inMemoryList.where((n) => n.isPinned && !n.isArchived).toList();

  List<Note> getArchivedNotes() => _inMemoryList.where((n) => n.isArchived).toList();

  List<Note> getActiveNotes() => _inMemoryList.where((n) => !n.isArchived).toList();

  List<Note> getUnsyncedNotes() => _inMemoryList.where((n) => !n.isSynced).toList();

  Future<bool> updateNote(Note updated) async {
    final idx = _inMemoryList.indexWhere((n) => n.id == updated.id);
    if (idx == -1) return false;
    _inMemoryList[idx] = updated.copyWith(updatedAt: DateTime.now(), isSynced: false);
    if (_prefs != null) return await _persist();
    return true;
  }

  Future<bool> togglePin(String id) async {
    final idx = _inMemoryList.indexWhere((n) => n.id == id);
    if (idx == -1) return false;
    final current = _inMemoryList[idx];
    _inMemoryList[idx] = current.copyWith(
      isPinned: !current.isPinned,
      updatedAt: DateTime.now(),
    );
    if (_prefs != null) return await _persist();
    return true;
  }

  Future<bool> toggleArchive(String id) async {
    final idx = _inMemoryList.indexWhere((n) => n.id == id);
    if (idx == -1) return false;
    final current = _inMemoryList[idx];
    _inMemoryList[idx] = current.copyWith(
      isArchived: !current.isArchived,
      updatedAt: DateTime.now(),
    );
    if (_prefs != null) return await _persist();
    return true;
  }

  Future<bool> markSynced(List<String> ids) async {
    final idSet = ids.toSet();
    for (int i = 0; i < _inMemoryList.length; i++) {
      if (idSet.contains(_inMemoryList[i].id)) {
        _inMemoryList[i] = _inMemoryList[i].copyWith(isSynced: true);
      }
    }
    if (_prefs != null) return await _persist();
    return true;
  }

  /// Merge incoming notes from Windows backend into local storage.
  /// Uses last-write-wins: incoming note updates local note if newer or if local is already synced.
  Future<int> mergeRemoteNotes(List<Note> remoteNotes) async {
    int updatedCount = 0;
    for (final remote in remoteNotes) {
      final idx = _inMemoryList.indexWhere((n) => n.id == remote.id);
      if (idx == -1) {
        _inMemoryList.add(remote.copyWith(isSynced: true));
        updatedCount++;
      } else {
        final local = _inMemoryList[idx];
        if (remote.updatedAt.isAfter(local.updatedAt)) {
          _inMemoryList[idx] = remote.copyWith(isSynced: true);
          updatedCount++;
        }
      }
    }
    if (updatedCount > 0 && _prefs != null) {
      await _persist();
    }
    return updatedCount;
  }

  Future<bool> deleteNote(String id) async {
    final initial = _inMemoryList.length;
    _inMemoryList.removeWhere((n) => n.id == id);
    if (_inMemoryList.length == initial) return false;
    if (_prefs != null) return await _persist();
    return true;
  }

  Future<bool> _persist() async {
    if (_prefs == null) return true;
    final encoded = _inMemoryList.map((n) => n.toJson()).toList();
    return await _prefs.setStringList(_storageKey, encoded);
  }
}
