import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../models/note.dart';
import '../models/reminder.dart';
import '../services/backend_client.dart';
import '../services/note_service.dart';
import '../services/reminder_service.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';

class DailyBriefingScreen extends StatefulWidget {
  final BackendClient backendClient;
  final ReminderService reminderService;
  final NoteService noteService;
  final bool isBackendOnline;

  const DailyBriefingScreen({
    super.key,
    required this.backendClient,
    required this.reminderService,
    required this.noteService,
    required this.isBackendOnline,
  });

  @override
  State<DailyBriefingScreen> createState() => _DailyBriefingScreenState();
}

class _DailyBriefingScreenState extends State<DailyBriefingScreen> {
  bool _isLoading = false;
  Map<String, dynamic>? _backendBriefing;
  late List<Reminder> _todayReminders;
  late List<Note> _pinnedNotes;

  @override
  void initState() {
    super.initState();
    _loadLocalData();
    _fetchBackendBriefing();
  }

  void _loadLocalData() {
    final now = DateTime.now();
    _todayReminders = widget.reminderService.getAllReminders().where((r) {
      return r.dueTime.year == now.year &&
          r.dueTime.month == now.month &&
          r.dueTime.day == now.day &&
          r.isActive;
    }).toList();

    _pinnedNotes = widget.noteService.getAllNotes().where((n) => n.isPinned && !n.isArchived).toList();
  }

  Future<void> _fetchBackendBriefing() async {
    setState(() => _isLoading = true);
    final data = await widget.backendClient.fetchDailyBriefing();
    if (mounted) {
      setState(() {
        _isLoading = false;
        _backendBriefing = data;
        _loadLocalData();
      });
    }
  }

  String _getGreeting() {
    final hour = DateTime.now().hour;
    if (hour < 12) return 'Good morning.';
    if (hour < 18) return 'Good afternoon.';
    return 'Good evening.';
  }

  @override
  Widget build(BuildContext context) {
    final nowStr = DateFormat('EEEE, MMMM d, yyyy').format(DateTime.now());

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
          'Daily Briefing',
          style: TextStyle(
            color: JarvisColors.goldLight,
            fontSize: 16,
            fontWeight: FontWeight.bold,
            letterSpacing: 2.0,
          ),
        ),
        actions: [
          IconButton(
            icon: _isLoading
                ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: JarvisColors.gold))
                : const Icon(Icons.refresh, color: JarvisColors.gold, size: 22),
            onPressed: _isLoading ? null : _fetchBackendBriefing,
          ),
        ],
      ),
      body: CircuitBackground(
        showHUDDetails: false,
        child: SafeArea(
          child: RefreshIndicator(
            color: JarvisColors.gold,
            backgroundColor: JarvisColors.surfaceElevated,
            onRefresh: _fetchBackendBriefing,
            child: ListView(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
              children: [
                // Header Banner
                Container(
                  padding: const EdgeInsets.all(16),
                  decoration: BoxDecoration(
                    color: JarvisColors.surfaceCard,
                    borderRadius: BorderRadius.circular(14),
                    border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          const Icon(Icons.wb_sunny_outlined, color: JarvisColors.gold, size: 22),
                          const SizedBox(width: 8),
                          Text(
                            _getGreeting(),
                            style: const TextStyle(
                              color: JarvisColors.goldLight,
                              fontSize: 16,
                              fontWeight: FontWeight.bold,
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 4),
                      Text(
                        nowStr,
                        style: const TextStyle(color: JarvisColors.textMuted, fontSize: 12),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 14),

                // Reminders Due Today Card
                _buildSectionCard(
                  title: 'REMINDERS DUE TODAY',
                  icon: Icons.notifications_active_outlined,
                  color: JarvisColors.red,
                  child: _todayReminders.isEmpty
                      ? const Text(
                          'No pending reminders scheduled for today.',
                          style: TextStyle(color: JarvisColors.textMuted, fontSize: 12),
                        )
                      : Column(
                          children: _todayReminders.map((r) {
                            return Padding(
                              padding: const EdgeInsets.symmetric(vertical: 4),
                              child: Row(
                                children: [
                                  const Icon(Icons.circle, size: 6, color: JarvisColors.red),
                                  const SizedBox(width: 8),
                                  Expanded(
                                    child: Text(
                                      r.title,
                                      style: const TextStyle(color: JarvisColors.textWhite, fontSize: 13),
                                    ),
                                  ),
                                  Text(
                                    DateFormat('h:mm a').format(r.dueTime),
                                    style: const TextStyle(color: JarvisColors.gold, fontSize: 11.5),
                                  ),
                                ],
                              ),
                            );
                          }).toList(),
                        ),
                ),
                const SizedBox(height: 14),

                // Key Pinned Notes / Commitments
                _buildSectionCard(
                  title: 'PINNED COMMITMENTS & NOTES',
                  icon: Icons.push_pin_outlined,
                  color: JarvisColors.gold,
                  child: _pinnedNotes.isEmpty
                      ? const Text(
                          'No pinned commitments on file.',
                          style: TextStyle(color: JarvisColors.textMuted, fontSize: 12),
                        )
                      : Column(
                          children: _pinnedNotes.map((n) {
                            return Padding(
                              padding: const EdgeInsets.symmetric(vertical: 4),
                              child: Row(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  const Icon(Icons.bookmark_outline, size: 14, color: JarvisColors.gold),
                                  const SizedBox(width: 8),
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment: CrossAxisAlignment.start,
                                      children: [
                                        Text(n.title, style: const TextStyle(color: JarvisColors.goldLight, fontWeight: FontWeight.bold, fontSize: 12.5)),
                                        if (n.content.isNotEmpty)
                                          Text(n.content, maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(color: JarvisColors.textSecondary, fontSize: 11.5)),
                                      ],
                                    ),
                                  ),
                                ],
                              ),
                            );
                          }).toList(),
                        ),
                ),
                const SizedBox(height: 14),

                // Workstation Summary
                _buildSectionCard(
                  title: 'WINDOWS WORKSTATION STATUS',
                  icon: Icons.laptop_outlined,
                  color: widget.isBackendOnline ? JarvisColors.green : JarvisColors.goldMuted,
                  child: widget.isBackendOnline
                      ? Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Row(
                              children: [
                                Icon(Icons.check_circle, size: 14, color: JarvisColors.green),
                                SizedBox(width: 6),
                                Text('Core Workstation Online & Ready', style: TextStyle(color: JarvisColors.green, fontSize: 12, fontWeight: FontWeight.bold)),
                              ],
                            ),
                            if (_backendBriefing?['workstation_summary'] != null) ...[
                              const SizedBox(height: 6),
                              Text(
                                'CPU: ${_backendBriefing!['workstation_summary']['cpu_percent'] ?? 0}% | RAM: ${_backendBriefing!['workstation_summary']['ram_percent'] ?? 0}% | Disk: ${_backendBriefing!['workstation_summary']['disk_percent'] ?? 0}%',
                                style: const TextStyle(color: JarvisColors.textMuted, fontSize: 11.5),
                              ),
                            ],
                          ],
                        )
                      : const Row(
                          children: [
                            Icon(Icons.power_settings_new, size: 14, color: JarvisColors.goldMuted),
                            SizedBox(width: 6),
                            Text('Workstation is in offline standby.', style: TextStyle(color: JarvisColors.textMuted, fontSize: 12)),
                          ],
                        ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildSectionCard({
    required String title,
    required IconData icon,
    required Color color,
    required Widget child,
  }) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(icon, size: 16, color: color),
              const SizedBox(width: 8),
              Text(
                title,
                style: TextStyle(
                  color: color,
                  fontWeight: FontWeight.bold,
                  fontSize: 11.5,
                  letterSpacing: 1.0,
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          child,
        ],
      ),
    );
  }
}
