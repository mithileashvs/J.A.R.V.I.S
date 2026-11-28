import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../models/note.dart';
import '../services/note_service.dart';
import '../services/sync_engine.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';

enum NoteFilter { all, pinned, archived }

/// Screen 6 — Notes
/// Matches the portrait screen labelled '6. NOTES' in the reference image.
class NotesScreen extends StatefulWidget {
  final NoteService noteService;
  final SyncEngine? syncEngine;

  const NotesScreen({
    super.key,
    required this.noteService,
    this.syncEngine,
  });

  @override
  State<NotesScreen> createState() => _NotesScreenState();
}

class _NotesScreenState extends State<NotesScreen> {
  NoteFilter _activeFilter = NoteFilter.all;
  bool _isSyncing = false;

  @override
  void initState() {
    super.initState();
    _seedInitialNotesIfEmpty();
  }

  Future<void> _seedInitialNotesIfEmpty() async {
    final existing = widget.noteService.getAllNotes();
    if (existing.isEmpty) {
      await widget.noteService.addNote(
        title: 'Shopping list',
        content: 'Milk, Bread, Eggs, Fruits',
        isPinned: true,
      );
      await widget.noteService.addNote(
        title: 'Project ideas',
        content: 'AI automation, Home setup',
      );
      await widget.noteService.addNote(
        title: 'Lecture notes',
        content: 'Data structures, Algorithms',
      );
      if (mounted) setState(() {});
    }
  }

  List<Note> _getFilteredNotes() {
    final all = widget.noteService.getAllNotes();
    switch (_activeFilter) {
      case NoteFilter.all:
        return all.where((n) => !n.isArchived).toList();
      case NoteFilter.pinned:
        return all.where((n) => n.isPinned && !n.isArchived).toList();
      case NoteFilter.archived:
        return all.where((n) => n.isArchived).toList();
    }
  }

  String _formatTimestamp(DateTime dt) {
    final now = DateTime.now();
    final timeStr = DateFormat('h:mm a').format(dt);
    if (dt.year == now.year && dt.month == now.month && dt.day == now.day) {
      return 'Today, $timeStr';
    } else if (dt.year == now.year && dt.month == now.month && dt.day == now.day - 1) {
      return 'Yesterday, $timeStr';
    }
    return '${DateFormat('MMM d').format(dt)}, $timeStr';
  }

  Future<void> _showAddNoteDialog([Note? existingNote]) async {
    final titleCtrl = TextEditingController(text: existingNote?.title ?? '');
    final contentCtrl = TextEditingController(text: existingNote?.content ?? '');

    await showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: JarvisColors.surfaceElevated,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(16),
          side: const BorderSide(color: JarvisColors.goldBorderSolid, width: 1.0),
        ),
        title: Text(
          existingNote == null ? 'New Note' : 'Edit Note',
          style: const TextStyle(color: JarvisColors.gold, fontWeight: FontWeight.bold),
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: titleCtrl,
              style: const TextStyle(color: JarvisColors.textWhite, fontWeight: FontWeight.bold),
              decoration: const InputDecoration(
                hintText: 'Note Title',
                hintStyle: TextStyle(color: JarvisColors.textMuted),
                enabledBorder: UnderlineInputBorder(
                  borderSide: BorderSide(color: JarvisColors.goldBorder),
                ),
                focusedBorder: UnderlineInputBorder(
                  borderSide: BorderSide(color: JarvisColors.gold),
                ),
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: contentCtrl,
              maxLines: 4,
              style: const TextStyle(color: JarvisColors.textWhite),
              decoration: const InputDecoration(
                hintText: 'Note contents...',
                hintStyle: TextStyle(color: JarvisColors.textMuted),
                border: InputBorder.none,
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(),
            child: const Text('Cancel', style: TextStyle(color: JarvisColors.textMuted)),
          ),
          ElevatedButton(
            style: ElevatedButton.styleFrom(
              backgroundColor: JarvisColors.crimson,
              foregroundColor: JarvisColors.textWhite,
            ),
            onPressed: () async {
              final title = titleCtrl.text.trim();
              final content = contentCtrl.text.trim();
              if (title.isNotEmpty || content.isNotEmpty) {
                if (existingNote == null) {
                  await widget.noteService.addNote(
                    title: title.isEmpty ? 'Untitled' : title,
                    content: content,
                  );
                } else {
                  await widget.noteService.updateNote(
                    existingNote.copyWith(title: title, content: content),
                  );
                }
                if (mounted) setState(() {});
              }
              if (ctx.mounted) Navigator.of(ctx).pop();
            },
            child: Text(existingNote == null ? 'Save' : 'Update'),
          ),
        ],
      ),
    );
  }

  Future<void> _handleSync() async {
    if (_isSyncing) return;
    if (widget.syncEngine == null) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Sync engine not configured.'),
          backgroundColor: JarvisColors.surfaceElevated,
        ),
      );
      return;
    }

    setState(() => _isSyncing = true);

    try {
      final report = await widget.syncEngine!.syncAll();
      if (mounted) {
        setState(() => _isSyncing = false);
        final msg = report.isBackendOnline
            ? 'Sync complete: ${report.notesSynced} notes and ${report.remindersSynced} reminders synchronized.'
            : 'Workstation is offline. All local notes remain safely preserved.';
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(msg),
            backgroundColor: report.isBackendOnline ? JarvisColors.surfaceElevated : JarvisColors.crimsonDark,
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        setState(() => _isSyncing = false);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Sync error: $e'),
            backgroundColor: JarvisColors.crimsonDark,
          ),
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final filtered = _getFilteredNotes();

    return Scaffold(
      backgroundColor: JarvisColors.background,
      appBar: AppBar(
        backgroundColor: JarvisColors.background,
        elevation: 0,
        leading: IconButton(
          icon: const Icon(Icons.arrow_back_ios_new, color: JarvisColors.gold, size: 18),
          onPressed: () => Navigator.of(context).pop(),
        ),
        title: const Text(
          'Notes',
          style: TextStyle(
            color: JarvisColors.goldLight,
            fontSize: 16,
            fontWeight: FontWeight.bold,
            letterSpacing: 2.0,
          ),
        ),
        actions: [
          IconButton(
            icon: _isSyncing
                ? const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2, color: JarvisColors.gold),
                  )
                : const Icon(Icons.sync, color: JarvisColors.gold, size: 22),
            tooltip: 'Sync with Workstation',
            onPressed: _handleSync,
          ),
          IconButton(
            icon: const Icon(Icons.add, color: JarvisColors.red, size: 24),
            onPressed: () => _showAddNoteDialog(),
          ),
        ],
      ),
      body: CircuitBackground(
        showHUDDetails: false,
        child: SafeArea(
          child: Column(
            children: [
              // Segmented Filter Tabs Row
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                child: Container(
                  height: 40,
                  decoration: BoxDecoration(
                    color: JarvisColors.surfaceCard,
                    borderRadius: BorderRadius.circular(20),
                    border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
                  ),
                  child: Row(
                    children: [
                      Expanded(child: _buildTab('All', NoteFilter.all)),
                      Expanded(child: _buildTab('Pinned', NoteFilter.pinned)),
                      Expanded(child: _buildTab('Archived', NoteFilter.archived)),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 6),
              // Notes List
              Expanded(
                child: filtered.isEmpty
                    ? Center(
                        child: Text(
                          'No notes in this view',
                          style: TextStyle(color: JarvisColors.textMuted.withValues(alpha: 0.6)),
                        ),
                      )
                    : ListView.builder(
                        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
                        itemCount: filtered.length,
                        itemBuilder: (context, index) {
                          final n = filtered[index];
                          return _buildNoteCard(n);
                        },
                      ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildTab(String label, NoteFilter filter) {
    final isActive = _activeFilter == filter;
    return GestureDetector(
      onTap: () => setState(() => _activeFilter = filter),
      child: Container(
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: isActive ? JarvisColors.red : Colors.transparent,
          borderRadius: BorderRadius.circular(20),
        ),
        child: Text(
          label,
          style: TextStyle(
            color: isActive ? Colors.white : JarvisColors.textSecondary,
            fontWeight: isActive ? FontWeight.bold : FontWeight.w500,
            fontSize: 13,
          ),
        ),
      ),
    );
  }

  Widget _buildNoteCard(Note n) {
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: () => _showAddNoteDialog(n),
        child: Padding(
          padding: const EdgeInsets.all(14.0),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(
                      n.title,
                      style: const TextStyle(
                        color: JarvisColors.goldLight,
                        fontSize: 15,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
                  ),
                  if (n.isPinned)
                    const Padding(
                      padding: EdgeInsets.only(right: 6),
                      child: Icon(Icons.push_pin, color: JarvisColors.gold, size: 16),
                    ),
                  PopupMenuButton<String>(
                    icon: const Icon(Icons.more_vert, color: JarvisColors.goldMuted, size: 18),
                    color: JarvisColors.surfaceElevated,
                    onSelected: (val) async {
                      if (val == 'pin') {
                        await widget.noteService.togglePin(n.id);
                      } else if (val == 'archive') {
                        await widget.noteService.toggleArchive(n.id);
                      } else if (val == 'delete') {
                        await widget.noteService.deleteNote(n.id);
                      }
                      if (mounted) setState(() {});
                    },
                    itemBuilder: (context) => [
                      PopupMenuItem(
                        value: 'pin',
                        child: Text(
                          n.isPinned ? 'Unpin' : 'Pin',
                          style: const TextStyle(color: JarvisColors.textWhite),
                        ),
                      ),
                      PopupMenuItem(
                        value: 'archive',
                        child: Text(
                          n.isArchived ? 'Unarchive' : 'Archive',
                          style: const TextStyle(color: JarvisColors.textWhite),
                        ),
                      ),
                      const PopupMenuItem(
                        value: 'delete',
                        child: Text('Delete', style: TextStyle(color: JarvisColors.danger)),
                      ),
                    ],
                  ),
                ],
              ),
              const SizedBox(height: 4),
              Text(
                n.content,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  color: JarvisColors.textSecondary,
                  fontSize: 13,
                  height: 1.35,
                ),
              ),
              const SizedBox(height: 8),
              Text(
                _formatTimestamp(n.updatedAt),
                style: const TextStyle(
                  color: JarvisColors.textMuted,
                  fontSize: 11,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
