import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../models/reminder.dart';
import '../services/reminder_service.dart';
import '../services/voice_manager.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/iron_man_helmet.dart';

class IncomingCallReminderScreen extends StatefulWidget {
  final Reminder reminder;
  final ReminderService reminderService;
  final VoiceManager voiceManager;
  final VoidCallback? onAnswer;

  const IncomingCallReminderScreen({
    super.key,
    required this.reminder,
    required this.reminderService,
    required this.voiceManager,
    this.onAnswer,
  });

  @override
  State<IncomingCallReminderScreen> createState() =>
      _IncomingCallReminderScreenState();
}

class _IncomingCallReminderScreenState extends State<IncomingCallReminderScreen>
    with SingleTickerProviderStateMixin {
  late AnimationController _pulseController;
  late Animation<double> _pulseAnimation;
  int _selectedSnoozeMinutes = 10;

  @override
  void initState() {
    super.initState();
    _selectedSnoozeMinutes = widget.reminder.snoozeIntervalMinutes;

    _pulseController = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1200),
    )..repeat(reverse: true);

    _pulseAnimation = Tween<double>(begin: 0.95, end: 1.15).animate(
      CurvedAnimation(parent: _pulseController, curve: Curves.easeInOut),
    );

    // Announce reminder via British voice
    widget.voiceManager.speak(
        'Your scheduled reminder: ${widget.reminder.title} is due.');
  }

  @override
  void dispose() {
    _pulseController.dispose();
    widget.voiceManager.stopSpeaking();
    super.dispose();
  }

  void _handleAnswer() {
    widget.voiceManager.stopSpeaking();
    if (Navigator.of(context).canPop()) {
      Navigator.of(context).pop();
    }
    widget.onAnswer?.call();
  }

  Future<void> _handleDecline() async {
    widget.voiceManager.stopSpeaking();
    await widget.reminderService.declineReminder(widget.reminder.id);
    if (mounted && Navigator.of(context).canPop()) {
      Navigator.of(context).pop();
    }
  }

  Future<void> _handleSnooze() async {
    widget.voiceManager.stopSpeaking();
    await widget.reminderService.snoozeReminder(
      widget.reminder.id,
      duration: Duration(minutes: _selectedSnoozeMinutes),
    );
    await widget.voiceManager
        .speak('Snoozed for $_selectedSnoozeMinutes minutes.');
    if (mounted && Navigator.of(context).canPop()) {
      Navigator.of(context).pop();
    }
  }

  Future<void> _handleComplete() async {
    widget.voiceManager.stopSpeaking();
    await widget.reminderService.completeReminder(widget.reminder.id);
    await widget.voiceManager.speak('Reminder marked as completed.');
    if (mounted && Navigator.of(context).canPop()) {
      Navigator.of(context).pop();
    }
  }

  Future<void> _handleDismiss() async {
    widget.voiceManager.stopSpeaking();
    await widget.reminderService.dismissReminder(widget.reminder.id);
    if (mounted && Navigator.of(context).canPop()) {
      Navigator.of(context).pop();
    }
  }

  @override
  Widget build(BuildContext context) {
    final timeStr =
        DateFormat.jm().format(widget.reminder.effectiveDueTime);
    final dateStr =
        DateFormat.yMMMMd().format(widget.reminder.effectiveDueTime);

    return Scaffold(
      backgroundColor: JarvisColors.background,
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 24.0, vertical: 16.0),
          child: Column(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              // Top Header Badge
              Column(
                children: [
                  const SizedBox(height: 8),
                  Row(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 14, vertical: 6),
                        decoration: BoxDecoration(
                          color: JarvisColors.crimson.withValues(alpha: 0.2),
                          borderRadius: BorderRadius.circular(16),
                          border: Border.all(
                              color: JarvisColors.goldBorderSolid, width: 1.2),
                        ),
                        child: const Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Icon(Icons.ring_volume,
                                color: JarvisColors.gold, size: 16),
                            SizedBox(width: 8),
                            Text(
                              'INCOMING JARVIS ALERT',
                              style: TextStyle(
                                color: JarvisColors.gold,
                                fontWeight: FontWeight.bold,
                                letterSpacing: 1.2,
                                fontSize: 12,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ],
              ),

              // Center: Pulsing Helmet Avatar & Reminder Info
              Column(
                children: [
                  ScaleTransition(
                    scale: _pulseAnimation,
                    child: Container(
                      width: 96,
                      height: 96,
                      decoration: BoxDecoration(
                        shape: BoxShape.circle,
                        color: JarvisColors.crimsonDark.withValues(alpha: 0.35),
                        border: Border.all(
                            color: JarvisColors.gold, width: 2.5),
                        boxShadow: [
                          BoxShadow(
                            color: JarvisColors.gold.withValues(alpha: 0.25),
                            blurRadius: 20,
                            spreadRadius: 2,
                          ),
                        ],
                      ),
                      child: const Center(
                        child: IronManHelmetWidget(size: 56),
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),
                  Text(
                    widget.reminder.title,
                    textAlign: TextAlign.center,
                    style: const TextStyle(
                      color: JarvisColors.textWhite,
                      fontSize: 20,
                      fontWeight: FontWeight.bold,
                      letterSpacing: 0.5,
                    ),
                  ),
                  if (widget.reminder.details.isNotEmpty) ...[
                    const SizedBox(height: 6),
                    Text(
                      widget.reminder.details,
                      textAlign: TextAlign.center,
                      style: const TextStyle(
                          color: JarvisColors.textMuted, fontSize: 12),
                    ),
                  ],
                  const SizedBox(height: 6),
                  Text(
                    '$dateStr • $timeStr',
                    style: const TextStyle(
                      color: JarvisColors.gold,
                      fontSize: 14,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  if (widget.reminder.isRecurring) ...[
                    const SizedBox(height: 6),
                    Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 10, vertical: 3),
                      decoration: BoxDecoration(
                        color: JarvisColors.surfaceElevated,
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(color: JarvisColors.goldBorder),
                      ),
                      child: Text(
                        'RECURRING: ${widget.reminder.recurrence.name.toUpperCase()}',
                        style: const TextStyle(
                            color: JarvisColors.goldLight,
                            fontSize: 11,
                            fontWeight: FontWeight.bold),
                      ),
                    ),
                  ],
                ],
              ),

              // Snooze Interval Selector
              Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
                decoration: BoxDecoration(
                  color: JarvisColors.surfaceCard,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: JarvisColors.goldBorder),
                ),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    const Text('Snooze interval:',
                        style: TextStyle(
                            color: JarvisColors.textMuted, fontSize: 13)),
                    DropdownButton<int>(
                      value: _selectedSnoozeMinutes,
                      dropdownColor: JarvisColors.surfaceElevated,
                      underline: const SizedBox(),
                      style: const TextStyle(
                          color: JarvisColors.gold,
                          fontWeight: FontWeight.bold),
                      items: const [
                        DropdownMenuItem(value: 5, child: Text('5 minutes')),
                        DropdownMenuItem(value: 10, child: Text('10 minutes')),
                        DropdownMenuItem(value: 15, child: Text('15 minutes')),
                        DropdownMenuItem(value: 30, child: Text('30 minutes')),
                        DropdownMenuItem(value: 60, child: Text('1 hour')),
                      ],
                      onChanged: (val) {
                        if (val != null) {
                          setState(() => _selectedSnoozeMinutes = val);
                        }
                      },
                    ),
                  ],
                ),
              ),

              // Action Buttons: Answer, Decline, Snooze, Complete, Dismiss
              Column(
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                    children: [
                      _buildCallButton(
                        icon: Icons.call_end,
                        label: 'DECLINE',
                        color: JarvisColors.crimson,
                        onTap: _handleDecline,
                      ),
                      _buildCallButton(
                        icon: Icons.snooze,
                        label: 'SNOOZE',
                        color: JarvisColors.orange,
                        onTap: _handleSnooze,
                      ),
                      _buildCallButton(
                        icon: Icons.call,
                        label: 'ANSWER',
                        color: JarvisColors.green,
                        onTap: _handleAnswer,
                      ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                    children: [
                      TextButton.icon(
                        icon: const Icon(Icons.check_circle_outline,
                            color: JarvisColors.gold, size: 18),
                        label: const Text('MARK COMPLETE',
                            style: TextStyle(
                                color: JarvisColors.gold,
                                fontSize: 12,
                                fontWeight: FontWeight.bold)),
                        onPressed: _handleComplete,
                      ),
                      TextButton.icon(
                        icon: const Icon(Icons.close,
                            color: JarvisColors.textMuted, size: 18),
                        label: const Text('DISMISS',
                            style: TextStyle(
                                color: JarvisColors.textMuted,
                                fontSize: 12)),
                        onPressed: _handleDismiss,
                      ),
                    ],
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildCallButton({
    required IconData icon,
    required String label,
    required Color color,
    required VoidCallback onTap,
  }) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(30),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Container(
            width: 58,
            height: 58,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: color,
              boxShadow: [
                BoxShadow(
                  color: color.withValues(alpha: 0.4),
                  blurRadius: 12,
                  spreadRadius: 1,
                ),
              ],
            ),
            child: Icon(icon, color: JarvisColors.textWhite, size: 26),
          ),
          const SizedBox(height: 6),
          Text(
            label,
            style: TextStyle(
              color: color,
              fontSize: 11.5,
              fontWeight: FontWeight.bold,
              letterSpacing: 0.8,
            ),
          ),
        ],
      ),
    );
  }
}
