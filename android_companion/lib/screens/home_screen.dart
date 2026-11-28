import 'dart:async';
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../models/intent_result.dart';
import '../models/reminder.dart';
import '../services/backend_client.dart';
import '../services/device_control_service.dart';
import '../services/local_assistant_engine.dart';
import '../services/note_service.dart';
import '../services/offline_intent_parser.dart';
import '../services/reminder_service.dart';
import '../services/sync_engine.dart';
import '../services/voice_manager.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/approval_card.dart';
import '../widgets/circuit_background.dart';
import '../widgets/jarvis_drawer.dart';
import '../widgets/reactor_mic_button.dart';
import 'apps_screen.dart';
import 'chat_screen.dart';
import 'connection_status_screen.dart';
import 'daily_briefing_screen.dart';
import 'focus_mode_screen.dart';
import 'guardian_screen.dart';
import 'incoming_call_reminder_screen.dart';
import 'knowledge_screen.dart';
import 'notes_screen.dart';
import 'reminders_screen.dart';
import 'settings_screen.dart';
import 'study_screen.dart';
import 'workstation_dashboard_screen.dart';

class HomeScreen extends StatefulWidget {
  final ReminderService reminderService;
  final NoteService noteService;
  final BackendClient backendClient;
  final SyncEngine syncEngine;
  final VoiceManager voiceManager;
  final DeviceControlService deviceControl;
  final LocalAssistantEngine assistantEngine;
  final SharedPreferences prefs;

  const HomeScreen({
    super.key,
    required this.reminderService,
    required this.noteService,
    required this.backendClient,
    required this.syncEngine,
    required this.voiceManager,
    required this.deviceControl,
    required this.assistantEngine,
    required this.prefs,
  });

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  final GlobalKey<ScaffoldState> _scaffoldKey = GlobalKey<ScaffoldState>();
  final TextEditingController _promptController = TextEditingController();
  final List<ChatMessage> _chatHistory = [];
  bool _isBackendOnline = false;
  bool _isListening = false;
  bool _isProcessing = false;
  String _statusMessage = 'Tap to speak';

  bool _torchOn = false;
  String _ringerMode = 'normal';
  Map<String, dynamic>? _proactiveAlert;
  StreamSubscription? _proactiveSub;

  Map<String, dynamic>? _activeConfirmationRequest;
  StreamSubscription? _reminderRingingSub;
  StreamSubscription? _confirmationSub;
  Timer? _dueCheckTimer;

  @override
  void initState() {
    super.initState();
    widget.voiceManager.init();
    _checkBackendStatus();

    // Notification permission check for Android 13+
    widget.reminderService.hasNotificationPermission().then((hasPermission) {
      if (!hasPermission) {
        widget.reminderService.requestNotificationPermission();
      }
    });

    _chatHistory.add(ChatMessage(
      role: 'assistant',
      content: 'J.A.R.V.I.S. Companion initialized. Operating in local-first autonomous mode.',
    ));

    // Listen to ringing reminders (Incoming-call alerts)
    _reminderRingingSub = widget.reminderService.onReminderRinging.listen((reminder) {
      if (mounted) {
        _triggerIncomingCallScreen(reminder);
      }
    });

    // Connect to WebSocket if LAN is enabled
    if (widget.backendClient.config.isLanEnabled) {
      widget.backendClient.connectWebSocket();
    }

    // Listen to desktop confirmation requests
    _confirmationSub = widget.backendClient.confirmationStream.listen((data) {
      if (mounted) {
        if (data['type'] == 'cancellation') {
          setState(() => _activeConfirmationRequest = null);
        } else if (data['type'] == 'confirmation_request') {
          setState(() => _activeConfirmationRequest = data);
        }
      }
    });

    // Listen to proactive events & system alerts from workstation
    _proactiveSub = widget.backendClient.messageStream.listen((data) {
      if (mounted) {
        final type = data['type']?.toString();
        if (type == 'proactive_event' || type == 'alert' || data.containsKey('alert')) {
          setState(() {
            _proactiveAlert = data;
          });
        }
      }
    });

    // Check for due reminders and backend connectivity periodically
    _dueCheckTimer = Timer.periodic(const Duration(seconds: 15), (_) {
      _checkDueReminders();
      _checkBackendStatus();
    });
  }

  @override
  void dispose() {
    _dueCheckTimer?.cancel();
    _reminderRingingSub?.cancel();
    _confirmationSub?.cancel();
    _proactiveSub?.cancel();
    _promptController.dispose();
    widget.voiceManager.stopListening();
    widget.voiceManager.stopSpeaking();
    super.dispose();
  }

  void _checkDueReminders() {
    final due = widget.reminderService.getDueReminders();
    if (due.isNotEmpty && mounted) {
      final first = due.first;
      widget.reminderService.markRinging(first.id);
      _triggerIncomingCallScreen(first);
    }
  }

  void _triggerIncomingCallScreen(Reminder reminder) {
    final allowFullScreen = widget.prefs.getBool('jarvis_fullscreen_reminders') ?? true;
    if (!allowFullScreen) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('Reminder due: ${reminder.title}'),
          action: SnackBarAction(
            label: 'Complete',
            onPressed: () => widget.reminderService.completeReminder(reminder.id),
          ),
        ),
      );
      return;
    }

    Navigator.of(context).push(
      MaterialPageRoute(
        fullscreenDialog: true,
        builder: (_) => IncomingCallReminderScreen(
          reminder: reminder,
          reminderService: widget.reminderService,
          voiceManager: widget.voiceManager,
          onAnswer: () => _handleAnswerReminder(reminder),
        ),
      ),
    );
  }

  void _handleAnswerReminder(Reminder reminder) {
    final text = 'Your reminder for "${reminder.title}" is due. Do you want to complete it or reschedule?';
    setState(() {
      _chatHistory.add(ChatMessage(role: 'assistant', content: text));
    });
    widget.voiceManager.speak(text);
  }

  Future<void> _checkBackendStatus() async {
    final status = await widget.backendClient.checkStatus();
    if (mounted) {
      setState(() {
        _isBackendOnline = status != null;
      });
    }

    if (_isBackendOnline) {
      final pending = await widget.backendClient.fetchPendingConfirmations();
      if (pending.isNotEmpty && mounted) {
        setState(() {
          _activeConfirmationRequest = pending.last;
        });
      }
    }
  }

  Future<void> _toggleVoiceInput() async {
    if (_isListening) {
      await widget.voiceManager.stopListening();
      if (mounted) {
        setState(() {
          _isListening = false;
          _statusMessage = 'Tap to speak';
        });
      }
      return;
    }

    final hasPerm = await widget.voiceManager.hasMicPermission();
    if (!hasPerm) {
      final granted = await widget.voiceManager.requestMicPermission();
      if (!granted) {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(
              content: Text('Microphone permission is required for voice input.'),
              backgroundColor: JarvisColors.crimsonDark,
            ),
          );
        }
        return;
      }
    }

    setState(() {
      _isListening = true;
      _statusMessage = 'Listening...';
    });

    final started = await widget.voiceManager.startListening(
      onListeningStarted: () {
        if (mounted) {
          setState(() {
            _isListening = true;
            _statusMessage = 'Listening...';
          });
        }
      },
      onListeningEnded: () {
        if (mounted) {
          setState(() {
            _isListening = false;
            _statusMessage = 'Tap to speak';
          });
        }
      },
      onPartial: (partial) {
        if (mounted && partial.isNotEmpty) {
          setState(() {
            _statusMessage = partial;
            _promptController.text = partial;
          });
        }
      },
      onResult: (result) {
        if (mounted) {
          setState(() {
            _isListening = false;
            _statusMessage = 'Tap to speak';
          });
          if (result.trim().isNotEmpty) {
            _promptController.clear();
            _handleCommand(result);
          }
        }
      },
      onError: (err) {
        if (mounted) {
          setState(() {
            _isListening = false;
            _statusMessage = 'Tap to speak';
          });
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text('Voice input error: $err'),
              backgroundColor: JarvisColors.crimsonDark,
            ),
          );
        }
      },
    );

    if (!started && mounted) {
      setState(() {
        _isListening = false;
        _statusMessage = 'Tap to speak';
      });
    }
  }

  Future<void> _handleCommand(String query) async {
    final trimmed = query.trim();
    if (trimmed.isEmpty) return;

    setState(() {
      _chatHistory.add(ChatMessage(role: 'user', content: trimmed));
      _isProcessing = true;
    });

    final parsed = OfflineIntentParser.parse(trimmed);
    final execResult = await widget.assistantEngine.executeIntent(
      parsed,
      isBackendOnline: _isBackendOnline,
    );

    final responseText = execResult.speechResponse;

    if (parsed.action != CompanionAction.stop) {
      await widget.voiceManager.speak(responseText);
    }

    if (mounted) {
      setState(() {
        _chatHistory.add(ChatMessage(role: 'assistant', content: responseText));
        _isProcessing = false;
      });
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(responseText),
          duration: const Duration(seconds: 3),
          backgroundColor: JarvisColors.surfaceElevated,
          action: SnackBarAction(
            label: 'View',
            textColor: JarvisColors.gold,
            onPressed: _openChatScreen,
          ),
        ),
      );
    }
  }

  void _openChatScreen() async {
    final updatedHistory = await Navigator.of(context).push<List<ChatMessage>>(
      MaterialPageRoute(
        builder: (_) => ChatScreen(
          initialHistory: _chatHistory,
          assistantEngine: widget.assistantEngine,
          backendClient: widget.backendClient,
          voiceManager: widget.voiceManager,
          isBackendOnline: _isBackendOnline,
        ),
      ),
    );
    if (updatedHistory != null && mounted) {
      setState(() {
        _chatHistory.clear();
        _chatHistory.addAll(updatedHistory);
      });
    }
  }

  void _openReminders() {
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => RemindersScreen(
          reminderService: widget.reminderService,
          syncEngine: widget.syncEngine,
        ),
      ),
    );
  }

  void _openNotes() {
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => NotesScreen(
          noteService: widget.noteService,
          syncEngine: widget.syncEngine,
        ),
      ),
    );
  }

  void _openApps() {
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => AppsScreen(
          backendClient: widget.backendClient,
          isBackendOnline: _isBackendOnline,
        ),
      ),
    );
  }

  void _openConnectionStatus() {
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => ConnectionStatusScreen(
          backendClient: widget.backendClient,
          initialIsOnline: _isBackendOnline,
        ),
      ),
    );
  }

  void _openSettings() {
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => SettingsScreen(
          backendClient: widget.backendClient,
          voiceManager: widget.voiceManager,
          prefs: widget.prefs,
          onConfigChanged: () {
            _checkBackendStatus();
            if (widget.backendClient.config.isLanEnabled) {
              widget.backendClient.connectWebSocket();
            } else {
              widget.backendClient.disconnectWebSocket();
            }
          },
        ),
      ),
    );
  }

  void _handleDrawerSelection(JarvisDrawerItem item) {
    switch (item) {
      case JarvisDrawerItem.home:
        break;
      case JarvisDrawerItem.reminders:
        _openReminders();
        break;
      case JarvisDrawerItem.notes:
        _openNotes();
        break;
      case JarvisDrawerItem.apps:
        _openApps();
        break;
      case JarvisDrawerItem.connection:
        _openConnectionStatus();
        break;
      case JarvisDrawerItem.settings:
        _openSettings();
        break;
      case JarvisDrawerItem.dashboard:
        Navigator.of(context).push(
          MaterialPageRoute(
            builder: (_) => WorkstationDashboardScreen(
              backendClient: widget.backendClient,
              isBackendOnline: _isBackendOnline,
            ),
          ),
        );
        break;
      case JarvisDrawerItem.guardian:
        Navigator.of(context).push(
          MaterialPageRoute(
            builder: (_) => GuardianScreen(
              backendClient: widget.backendClient,
              isBackendOnline: _isBackendOnline,
            ),
          ),
        );
        break;
      case JarvisDrawerItem.study:
        Navigator.of(context).push(
          MaterialPageRoute(
            builder: (_) => StudyScreen(
              backendClient: widget.backendClient,
              isBackendOnline: _isBackendOnline,
            ),
          ),
        );
        break;
      case JarvisDrawerItem.briefing:
        Navigator.of(context).push(
          MaterialPageRoute(
            builder: (_) => DailyBriefingScreen(
              reminderService: widget.reminderService,
              noteService: widget.noteService,
              backendClient: widget.backendClient,
              isBackendOnline: _isBackendOnline,
            ),
          ),
        );
        break;
      case JarvisDrawerItem.focus:
        _openFocusMode();
        break;
      case JarvisDrawerItem.knowledge:
        Navigator.of(context).push(
          MaterialPageRoute(
            builder: (_) => KnowledgeScreen(
              backendClient: widget.backendClient,
              isBackendOnline: _isBackendOnline,
            ),
          ),
        );
        break;
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      key: _scaffoldKey,
      backgroundColor: JarvisColors.background,
      drawer: JarvisDrawer(
        selectedItem: JarvisDrawerItem.home,
        onItemSelected: _handleDrawerSelection,
      ),
      body: CircuitBackground(
        child: SafeArea(
          child: Column(
            children: [
              // Compact Header: Hamburger on left, Centered Title + Subtitle, Settings on right
              _buildHeader(),

              // Proactive alert banner if received
              _buildProactiveAlertBanner(),

              if (_isProcessing)
                const LinearProgressIndicator(
                  backgroundColor: JarvisColors.surface,
                  valueColor: AlwaysStoppedAnimation<Color>(JarvisColors.gold),
                  minHeight: 2,
                ),

              // Pending Workstation Approval Banner if active
              if (_activeConfirmationRequest != null)
                ApprovalCard(
                  request: _activeConfirmationRequest!,
                  backendClient: widget.backendClient,
                  onDismissed: () {
                    setState(() => _activeConfirmationRequest = null);
                  },
                ),

              // Main Content Area (Microphone HUD + Voice Prompt + Shortcut Cards)
              Expanded(
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 20),
                  child: Column(
                    mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                    children: [
                      const SizedBox(height: 4),
                      // Centered Circular Reactor Microphone Control
                      ReactorMicButton(
                        isListening: _isListening,
                        onPressed: _toggleVoiceInput,
                        size: 156,
                      ),

                      // Tap to speak label (Gold, matching reference)
                      Text(
                        _isListening ? 'Listening...' : _statusMessage,
                        style: TextStyle(
                          color: _isListening ? JarvisColors.goldLight : JarvisColors.gold,
                          fontSize: 13.5,
                          fontWeight: FontWeight.w500,
                          letterSpacing: 0.8,
                        ),
                      ),

                      // Voice / Text Prompt Bar ("How can I help you today?")
                      _buildPromptBar(),

                      const SizedBox(height: 6),

                      // Four Quick Action Chips (Torch, Ringer, Battery, Focus)
                      _buildQuickActionsRow(),

                      const SizedBox(height: 4),

                      // Four Compact Shortcut Cards (2x2 Grid)
                      _buildShortcutGrid(),

                      const SizedBox(height: 4),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildHeader() {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: [
          // Small gold hamburger icon
          IconButton(
            icon: const Icon(Icons.menu, color: JarvisColors.gold, size: 22),
            tooltip: 'Navigation Menu',
            onPressed: () => _scaffoldKey.currentState?.openDrawer(),
          ),
          // Centered Title & Subtitle
          Column(
            mainAxisSize: MainAxisSize.min,
            children: const [
              Text(
                'J . A . R . V . I . S .',
                style: TextStyle(
                  color: JarvisColors.goldLight,
                  fontSize: 15,
                  fontWeight: FontWeight.bold,
                  letterSpacing: 3.5,
                ),
              ),
              SizedBox(height: 2),
              Text(
                'YOUR PERSONAL ASSISTANT',
                style: TextStyle(
                  color: JarvisColors.gold,
                  fontSize: 8.5,
                  fontWeight: FontWeight.w600,
                  letterSpacing: 2.2,
                ),
              ),
            ],
          ),
          // Small gold settings icon
          IconButton(
            icon: const Icon(Icons.settings_outlined, color: JarvisColors.gold, size: 20),
            tooltip: 'Settings',
            onPressed: _openSettings,
          ),
        ],
      ),
    );
  }

  Widget _buildPromptBar() {
    return Container(
      height: 48,
      padding: const EdgeInsets.symmetric(horizontal: 14),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(24),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: Row(
        children: [
          const Icon(Icons.graphic_eq, color: JarvisColors.gold, size: 20),
          const SizedBox(width: 10),
          Expanded(
            child: TextField(
              controller: _promptController,
              style: const TextStyle(
                color: JarvisColors.textWhite,
                fontSize: 13.5,
              ),
              decoration: const InputDecoration(
                hintText: 'How can I help you today?',
                hintStyle: TextStyle(
                  color: JarvisColors.textSecondary,
                  fontSize: 13.5,
                  fontWeight: FontWeight.w400,
                ),
                border: InputBorder.none,
                isDense: true,
                contentPadding: EdgeInsets.symmetric(vertical: 12),
              ),
              onSubmitted: (val) {
                _promptController.clear();
                _handleCommand(val);
              },
            ),
          ),
          GestureDetector(
            onTap: _openChatScreen,
            child: const Icon(Icons.chevron_right, color: JarvisColors.red, size: 20),
          ),
        ],
      ),
    );
  }

  Widget _buildShortcutGrid() {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Row(
          children: [
            Expanded(
              child: _buildShortcutCard(
                icon: Icons.notifications_none_outlined,
                title: 'Reminders',
                onTap: _openReminders,
              ),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: _buildShortcutCard(
                icon: Icons.edit_note_outlined,
                title: 'Notes',
                onTap: _openNotes,
              ),
            ),
          ],
        ),
        const SizedBox(height: 14),
        Row(
          children: [
            Expanded(
              child: _buildShortcutCard(
                icon: Icons.grid_view_outlined,
                title: 'Apps',
                onTap: _openApps,
              ),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: _buildShortcutCard(
                icon: Icons.settings_outlined,
                title: 'Settings',
                onTap: _openSettings,
              ),
            ),
          ],
        ),
      ],
    );
  }

  Widget _buildShortcutCard({
    required IconData icon,
    required String title,
    required VoidCallback onTap,
  }) {
    return Container(
      height: 82,
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(16),
        onTap: onTap,
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(icon, color: JarvisColors.gold, size: 24),
            const SizedBox(height: 6),
            Text(
              title,
              style: const TextStyle(
                color: JarvisColors.textWhite,
                fontSize: 13,
                fontWeight: FontWeight.w500,
                letterSpacing: 0.3,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildProactiveAlertBanner() {
    if (_proactiveAlert == null) return const SizedBox.shrink();
    final level = _proactiveAlert!['level']?.toString().toLowerCase() ?? 'info';
    final title = _proactiveAlert!['title']?.toString() ?? 'SYSTEM NOTICE';
    final message = _proactiveAlert!['message']?.toString() ??
        _proactiveAlert!['event']?.toString() ??
        _proactiveAlert!['alert']?.toString() ??
        '';

    Color borderColor = JarvisColors.goldBorder;
    Color iconColor = JarvisColors.gold;
    IconData icon = Icons.info_outline;

    if (level == 'warning') {
      borderColor = JarvisColors.gold;
      iconColor = JarvisColors.goldLight;
      icon = Icons.warning_amber_outlined;
    } else if (level == 'error' || level == 'danger') {
      borderColor = JarvisColors.red;
      iconColor = JarvisColors.red;
      icon = Icons.error_outline;
    }

    return Container(
      margin: const EdgeInsets.symmetric(horizontal: 20, vertical: 4),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: borderColor, width: 1),
      ),
      child: Row(
        children: [
          Icon(icon, color: iconColor, size: 20),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  title.toUpperCase(),
                  style: TextStyle(
                    color: iconColor,
                    fontSize: 10,
                    fontWeight: FontWeight.bold,
                    letterSpacing: 1.0,
                  ),
                ),
                if (message.isNotEmpty)
                  Text(
                    message,
                    style: const TextStyle(
                      color: JarvisColors.textWhite,
                      fontSize: 12,
                    ),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
              ],
            ),
          ),
          IconButton(
            icon: const Icon(Icons.close, color: JarvisColors.textSecondary, size: 16),
            padding: EdgeInsets.zero,
            constraints: const BoxConstraints(),
            onPressed: () {
              setState(() => _proactiveAlert = null);
            },
          ),
        ],
      ),
    );
  }

  Future<void> _toggleTorch() async {
    final next = !_torchOn;
    final ok = await widget.deviceControl.setFlashlight(next);
    if (mounted) {
      if (ok) {
        setState(() => _torchOn = next);
      } else {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('Flashlight control unavailable or permission denied.'),
            backgroundColor: JarvisColors.crimsonDark,
          ),
        );
      }
    }
  }

  Future<void> _cycleRingerMode() async {
    String nextMode;
    if (_ringerMode == 'normal') {
      nextMode = 'vibrate';
    } else if (_ringerMode == 'vibrate') {
      nextMode = 'silent';
    } else {
      nextMode = 'normal';
    }
    final ok = await widget.deviceControl.setRingerMode(nextMode);
    if (mounted) {
      if (ok) {
        setState(() => _ringerMode = nextMode);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Ringer mode set to ${nextMode.toUpperCase()}'),
            duration: const Duration(seconds: 2),
            backgroundColor: JarvisColors.surfaceElevated,
          ),
        );
      }
    }
  }

  Future<void> _queryBattery() async {
    final status = await widget.deviceControl.getBatteryStatus();
    if (mounted) {
      final level = status.level >= 0 ? status.level : null;
      final charging = status.isCharging;
      final msg = level != null
          ? 'Battery: $level%${charging ? " (Charging)" : ""}'
          : 'Battery status unavailable';
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(msg),
          duration: const Duration(seconds: 2),
          backgroundColor: JarvisColors.surfaceElevated,
        ),
      );
    }
  }

  void _openFocusMode() {
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => const FocusModeScreen(),
      ),
    );
  }

  Widget _buildQuickActionsRow() {
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceEvenly,
      children: [
        _buildQuickActionChip(
          icon: _torchOn ? Icons.flashlight_on : Icons.flashlight_off_outlined,
          label: _torchOn ? 'Torch On' : 'Torch',
          isActive: _torchOn,
          onTap: _toggleTorch,
        ),
        _buildQuickActionChip(
          icon: _ringerMode == 'silent'
              ? Icons.volume_off_outlined
              : (_ringerMode == 'vibrate' ? Icons.vibration : Icons.volume_up_outlined),
          label: _ringerMode.toUpperCase(),
          isActive: _ringerMode != 'normal',
          onTap: _cycleRingerMode,
        ),
        _buildQuickActionChip(
          icon: Icons.battery_charging_full_outlined,
          label: 'Battery',
          isActive: false,
          onTap: _queryBattery,
        ),
        _buildQuickActionChip(
          icon: Icons.hourglass_top_outlined,
          label: 'Focus',
          isActive: false,
          onTap: _openFocusMode,
        ),
      ],
    );
  }

  Widget _buildQuickActionChip({
    required IconData icon,
    required String label,
    required bool isActive,
    required VoidCallback onTap,
  }) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(16),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: isActive ? JarvisColors.gold.withValues(alpha: 0.18) : JarvisColors.surfaceCard,
          borderRadius: BorderRadius.circular(16),
          border: Border.all(
            color: isActive ? JarvisColors.gold : JarvisColors.goldBorder.withValues(alpha: 0.6),
            width: 1,
          ),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 13, color: isActive ? JarvisColors.goldLight : JarvisColors.gold),
            const SizedBox(width: 4),
            Text(
              label,
              style: TextStyle(
                fontSize: 10.5,
                fontWeight: FontWeight.w600,
                color: isActive ? JarvisColors.goldLight : JarvisColors.textWhite,
                letterSpacing: 0.4,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
