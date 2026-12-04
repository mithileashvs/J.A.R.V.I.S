import 'dart:ui';
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'models/connection_config.dart';
import 'screens/home_screen.dart';
import 'screens/splash_screen.dart';
import 'services/backend_client.dart';
import 'services/device_control_service.dart';
import 'services/local_assistant_engine.dart';
import 'services/note_service.dart';
import 'services/reminder_service.dart';
import 'services/secure_storage_service.dart';
import 'services/sync_engine.dart';
import 'services/voice_manager.dart';
import 'theme/jarvis_theme.dart';
import 'widgets/circuit_background.dart';
import 'widgets/iron_man_helmet.dart';

// Backward compatibility alias for any existing imports/tests
typedef CompanionHomeScreen = HomeScreen;

void main() async {
  WidgetsFlutterBinding.ensureInitialized();

  // Global error telemetry to prevent silent unhandled crashes
  FlutterError.onError = (FlutterErrorDetails details) {
    FlutterError.presentError(details);
    debugPrint('[JARVIS Framework Error] ${details.exceptionAsString()}');
  };

  PlatformDispatcher.instance.onError = (Object error, StackTrace stack) {
    debugPrint('[JARVIS Async Error] $error\n$stack');
    return true; // handled
  };

  try {
    SharedPreferences prefs;
    try {
      prefs = await SharedPreferences.getInstance();
    } catch (e, stack) {
      debugPrint('[JARVIS] SharedPreferences.getInstance() failed ($e). Falling back to mock initial values.');
      debugPrint(stack.toString());
      // ignore: invalid_use_of_visible_for_testing_member
      SharedPreferences.setMockInitialValues({});
      prefs = await SharedPreferences.getInstance();
    }

    final reminderService = ReminderService(prefs);
    final noteService = NoteService(prefs);
    final voiceManager = VoiceManager();
    await Future.wait([
      reminderService.init().catchError((Object e) {
        debugPrint('[JARVIS] ReminderService init failed: $e');
      }),
      noteService.init().catchError((Object e) {
        debugPrint('[JARVIS] NoteService init failed: $e');
      }),
      voiceManager.init().catchError((Object e) {
        debugPrint('[JARVIS] VoiceManager init failed: $e');
      }),
    ]);

    final deviceControl = DeviceControlService();

    // Load connection settings with secure-storage migration (scrubs plaintext tokens from SharedPreferences)
    final secureStorage = SecureStorageService();
    final savedToken = await secureStorage.migrateLegacyToken(prefs);
    final storageResults = await Future.wait<String?>([
      secureStorage.getOrCreateDeviceId(),
      secureStorage.getDeviceToken(),
      secureStorage.getOrCreateSessionId(),
      secureStorage.getRemoteEndpoint(),
    ]);
    final savedDeviceId = storageResults[0] ?? '';
    final savedDeviceToken = storageResults[1] ?? '';
    final savedSessionId = storageResults[2] ?? '';
    final savedRemoteEndpoint = storageResults[3] ?? '';

    final savedHost = prefs.getString('jarvis_lan_host') ?? '10.0.2.2';
    final savedPort = prefs.getInt('jarvis_lan_port') ?? 8000;
    final savedLanEnabled = prefs.getBool('jarvis_lan_enabled') ?? false;

    final config = ConnectionConfig(
      host: savedHost,
      port: savedPort,
      apiToken: savedToken,
      deviceId: savedDeviceId,
      deviceToken: savedDeviceToken,
      sessionId: savedSessionId,
      requireVerifiedAuth: true,
      isLanEnabled: savedLanEnabled,
      remoteEndpoint: savedRemoteEndpoint,
    );

    final backendClient = BackendClient(
      config: config,
      secureStorage: secureStorage,
    );
    final syncEngine = SyncEngine(
      backendClient: backendClient,
      reminderService: reminderService,
      noteService: noteService,
    );

    final assistantEngine = LocalAssistantEngine(
      deviceControl: deviceControl,
      reminderService: reminderService,
      noteService: noteService,
      voiceManager: voiceManager,
      backendClient: backendClient,
    );

    runApp(JarvisCompanionApp(
      reminderService: reminderService,
      noteService: noteService,
      backendClient: backendClient,
      syncEngine: syncEngine,
      voiceManager: voiceManager,
      deviceControl: deviceControl,
      assistantEngine: assistantEngine,
      prefs: prefs,
      showSplash: true,
    ));
  } catch (e, stack) {
    debugPrint('[JARVIS Catastrophic Startup Exception] $e\n$stack');
    runApp(JarvisEmergencyFallbackApp(errorMessage: e.toString()));
  }
}

class JarvisEmergencyFallbackApp extends StatelessWidget {
  final String errorMessage;

  const JarvisEmergencyFallbackApp({
    super.key,
    required this.errorMessage,
  });

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'J.A.R.V.I.S. Companion',
      debugShowCheckedModeBanner: false,
      theme: JarvisTheme.darkTheme,
      home: Scaffold(
        backgroundColor: JarvisColors.background,
        body: CircuitBackground(
          child: SafeArea(
            child: Center(
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 24.0),
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    const IronManHelmetWidget(size: 96, goldColor: JarvisColors.gold),
                    const SizedBox(height: 24),
                    const Text(
                      'J . A . R . V . I . S .',
                      style: TextStyle(
                        color: JarvisColors.goldLight,
                        fontSize: 22,
                        fontWeight: FontWeight.bold,
                        letterSpacing: 4.0,
                      ),
                    ),
                    const SizedBox(height: 8),
                    const Text(
                      'DIAGNOSTIC RECOVERY MODE',
                      style: TextStyle(
                        color: JarvisColors.gold,
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        letterSpacing: 2.0,
                      ),
                    ),
                    const SizedBox(height: 24),
                    Container(
                      padding: const EdgeInsets.all(16),
                      decoration: BoxDecoration(
                        color: JarvisColors.surface.withAlpha(204),
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(color: JarvisColors.red.withAlpha(128)),
                      ),
                      child: Text(
                        'Initialization anomaly detected:\n$errorMessage',
                        textAlign: TextAlign.center,
                        style: const TextStyle(
                          color: JarvisColors.textSecondary,
                          fontSize: 12,
                          height: 1.4,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class JarvisCompanionApp extends StatefulWidget {
  final ReminderService reminderService;
  final NoteService noteService;
  final BackendClient backendClient;
  final SyncEngine syncEngine;
  final VoiceManager voiceManager;
  final DeviceControlService deviceControl;
  final LocalAssistantEngine assistantEngine;
  final SharedPreferences prefs;
  final bool showSplash;

  const JarvisCompanionApp({
    super.key,
    required this.reminderService,
    required this.noteService,
    required this.backendClient,
    required this.syncEngine,
    required this.voiceManager,
    required this.deviceControl,
    required this.assistantEngine,
    required this.prefs,
    this.showSplash = false,
  });

  @override
  State<JarvisCompanionApp> createState() => _JarvisCompanionAppState();
}

class _JarvisCompanionAppState extends State<JarvisCompanionApp> {
  late bool _showSplash;

  @override
  void initState() {
    super.initState();
    _showSplash = widget.showSplash;
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'J.A.R.V.I.S. Companion',
      debugShowCheckedModeBanner: false,
      theme: JarvisTheme.darkTheme,
      home: _showSplash
          ? SplashScreen(
              onInitializationComplete: () {
                if (mounted) setState(() => _showSplash = false);
              },
            )
          : HomeScreen(
              reminderService: widget.reminderService,
              noteService: widget.noteService,
              backendClient: widget.backendClient,
              syncEngine: widget.syncEngine,
              voiceManager: widget.voiceManager,
              deviceControl: widget.deviceControl,
              assistantEngine: widget.assistantEngine,
              prefs: widget.prefs,
            ),
    );
  }
}
