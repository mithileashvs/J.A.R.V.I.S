import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../models/reminder.dart';
import '../services/reminder_service.dart';
import '../services/sync_engine.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';

enum ReminderFilter { all, upcoming, completed }

/// Screen 5 — Reminders
/// Matches the portrait screen labelled '5. REMINDERS' in the reference image.
class RemindersScreen extends StatefulWidget {
  final ReminderService reminderService;
  final SyncEngine? syncEngine;

  const RemindersScreen({
    super.key,
    required this.reminderService,
    this.syncEngine,
  });

  @override
  State<RemindersScreen> createState() => _RemindersScreenState();
}

class _RemindersScreenState extends State<RemindersScreen> {
  ReminderFilter _activeFilter = ReminderFilter.all;
  bool _isSyncing = false;

  @override
  void initState() {
    super.initState();
    _seedInitialRemindersIfEmpty();
  }

  Future<void> _seedInitialRemindersIfEmpty() async {
    final existing = widget.reminderService.getAllReminders();
    if (existing.isEmpty) {
      final now = DateTime.now();
      await widget.reminderService.addReminder(
        title: 'Meeting with Alex',
        dueTime: DateTime(now.year, now.month, now.day, 10, 0),
      );
      await widget.reminderService.addReminder(
        title: 'Take medicine',
        dueTime: DateTime(now.year, now.month, now.day, 14, 0),
      );
      await widget.reminderService.addReminder(
        title: 'Call Mom',
        dueTime: DateTime(now.year, now.month, now.day + 1, 9, 0),
      );
      final workout = await widget.reminderService.addReminder(
        title: 'Workout',
        dueTime: DateTime(now.year, now.month, now.day + 1, 18, 0),
      );
      if (workout != null) {
        await widget.reminderService.completeReminder(workout.id);
      }
      if (mounted) setState(() {});
    }
  }

  List<Reminder> _getFilteredReminders() {
    final all = widget.reminderService.getAllReminders();
    switch (_activeFilter) {
      case ReminderFilter.all:
        return all;
      case ReminderFilter.upcoming:
        return all.where((r) => r.isActive).toList();
      case ReminderFilter.completed:
        return all.where((r) => !r.isActive).toList();
    }
  }

  IconData _getIconForTitle(String title) {
    final t = title.toLowerCase();
    if (t.contains('medicine') || t.contains('pill') || t.contains('doctor')) {
      return Icons.medication_outlined;
    } else if (t.contains('call') || t.contains('phone') || t.contains('mom')) {
      return Icons.phone_outlined;
    } else if (t.contains('workout') || t.contains('gym') || t.contains('exercise')) {
      return Icons.fitness_center_outlined;
    }
    return Icons.calendar_today_outlined;
  }

  Color _getIconColorForTitle(String title) {
    final t = title.toLowerCase();
    if (t.contains('medicine') || t.contains('pill')) {
      return JarvisColors.gold;
    } else if (t.contains('call') || t.contains('phone')) {
      return JarvisColors.gold;
    } else if (t.contains('workout')) {
      return JarvisColors.red;
    }
    return JarvisColors.red;
  }

  String _formatDueTime(DateTime dueTime) {
    final now = DateTime.now();
    final timeStr = DateFormat('h:mm a').format(dueTime);
    if (dueTime.year == now.year && dueTime.month == now.month && dueTime.day == now.day) {
      return 'Today, $timeStr';
    } else if (dueTime.year == now.year && dueTime.month == now.month && dueTime.day == now.day + 1) {
      return 'Tomorrow, $timeStr';
    }
    return '${DateFormat('MMM d').format(dueTime)}, $timeStr';
  }

  Future<void> _showAddReminderDialog() async {
    final titleCtrl = TextEditingController();
    TimeOfDay selectedTime = TimeOfDay.now();
    DateTime selectedDate = DateTime.now();

    await showDialog(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDlgState) => AlertDialog(
          backgroundColor: JarvisColors.surfaceElevated,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(16),
            side: const BorderSide(color: JarvisColors.goldBorderSolid, width: 1.0),
          ),
          title: const Text(
            'New Reminder',
            style: TextStyle(color: JarvisColors.gold, fontWeight: FontWeight.bold),
          ),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextField(
                controller: titleCtrl,
                style: const TextStyle(color: JarvisColors.textWhite),
                decoration: const InputDecoration(
                  hintText: 'Reminder Title',
                  hintStyle: TextStyle(color: JarvisColors.textMuted),
                  enabledBorder: UnderlineInputBorder(
                    borderSide: BorderSide(color: JarvisColors.goldBorder),
                  ),
                  focusedBorder: UnderlineInputBorder(
                    borderSide: BorderSide(color: JarvisColors.gold),
                  ),
                ),
              ),
              const SizedBox(height: 16),
              ListTile(
                dense: true,
                contentPadding: EdgeInsets.zero,
                leading: const Icon(Icons.access_time, color: JarvisColors.gold),
                title: Text(
                  'Time: ${selectedTime.format(context)}',
                  style: const TextStyle(color: JarvisColors.textWhite),
                ),
                onTap: () async {
                  final t = await showTimePicker(
                    context: context,
                    initialTime: selectedTime,
                  );
                  if (t != null) setDlgState(() => selectedTime = t);
                },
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
                if (title.isNotEmpty) {
                  final due = DateTime(
                    selectedDate.year,
                    selectedDate.month,
                    selectedDate.day,
                    selectedTime.hour,
                    selectedTime.minute,
                  );
                  await widget.reminderService.addReminder(title: title, dueTime: due);
                  if (mounted) setState(() {});
                }
                if (ctx.mounted) Navigator.of(ctx).pop();
              },
              child: const Text('Add'),
            ),
          ],
        ),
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
            ? 'Sync complete: ${report.remindersSynced} reminders and ${report.notesSynced} notes synchronized.'
            : 'Workstation is offline. All local reminders remain active.';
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
    final filtered = _getFilteredReminders();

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
          'Reminders',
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
            onPressed: _showAddReminderDialog,
          ),
        ],
      ),
      body: CircuitBackground(
        showHUDDetails: false,
        child: SafeArea(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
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
                      Expanded(child: _buildTab('All', ReminderFilter.all)),
                      Expanded(child: _buildTab('Upcoming', ReminderFilter.upcoming)),
                      Expanded(child: _buildTab('Completed', ReminderFilter.completed)),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 8),
              // Section Title: "Upcoming Reminders"
              const Padding(
                padding: EdgeInsets.symmetric(horizontal: 16, vertical: 4),
                child: Text(
                  'Upcoming Reminders',
                  style: TextStyle(
                    color: JarvisColors.goldLight,
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                    letterSpacing: 1.0,
                  ),
                ),
              ),
              const SizedBox(height: 8),
              // Reminders List
              Expanded(
                child: filtered.isEmpty
                    ? Center(
                        child: Text(
                          'No reminders in this category',
                          style: TextStyle(color: JarvisColors.textMuted.withValues(alpha: 0.6)),
                        ),
                      )
                    : ListView.builder(
                        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
                        itemCount: filtered.length,
                        itemBuilder: (context, index) {
                          final r = filtered[index];
                          return _buildReminderCard(r);
                        },
                      ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildTab(String label, ReminderFilter filter) {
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

  Widget _buildReminderCard(Reminder r) {
    final isEnabled = r.isActive;
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: Row(
        children: [
          // Icon badge in dark circle with subtle border
          Container(
            width: 40,
            height: 40,
            decoration: BoxDecoration(
              color: JarvisColors.surfaceElevated,
              shape: BoxShape.circle,
              border: Border.all(color: _getIconColorForTitle(r.title).withValues(alpha: 0.4)),
            ),
            child: Icon(
              _getIconForTitle(r.title),
              color: _getIconColorForTitle(r.title),
              size: 20,
            ),
          ),
          const SizedBox(width: 14),
          // Title & Due Time
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  r.title,
                  style: TextStyle(
                    color: isEnabled ? JarvisColors.textWhite : JarvisColors.textMuted,
                    fontSize: 14.5,
                    fontWeight: FontWeight.w600,
                    decoration: isEnabled ? null : TextDecoration.lineThrough,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  _formatDueTime(r.dueTime),
                  style: const TextStyle(
                    color: JarvisColors.textMuted,
                    fontSize: 12,
                  ),
                ),
              ],
            ),
          ),
          // Toggle Switch (Iron Man Red)
          Switch(
            value: isEnabled,
            activeThumbColor: JarvisColors.red,
            activeTrackColor: JarvisColors.redDeep,
            inactiveThumbColor: const Color(0xFF6E6E73),
            inactiveTrackColor: const Color(0xFF2C2C2E),
            onChanged: (val) async {
              if (val) {
                // Reactivate
                await widget.reminderService.rescheduleReminder(r.id, r.dueTime);
              } else {
                // Complete
                await widget.reminderService.completeReminder(r.id);
              }
              if (mounted) setState(() {});
            },
          ),
        ],
      ),
    );
  }
}
