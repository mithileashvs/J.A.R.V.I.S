import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jarvis_companion/main.dart';
import 'package:jarvis_companion/screens/apps_screen.dart';
import 'package:jarvis_companion/screens/chat_screen.dart';
import 'package:jarvis_companion/screens/connection_status_screen.dart';
import 'package:jarvis_companion/screens/notes_screen.dart';
import 'package:jarvis_companion/screens/reminders_screen.dart';
import 'package:jarvis_companion/screens/settings_screen.dart';
import 'package:jarvis_companion/screens/splash_screen.dart';
import 'package:jarvis_companion/services/backend_client.dart';
import 'package:jarvis_companion/services/device_control_service.dart';
import 'package:jarvis_companion/services/local_assistant_engine.dart';
import 'package:jarvis_companion/services/note_service.dart';
import 'package:jarvis_companion/services/reminder_service.dart';
import 'package:jarvis_companion/services/sync_engine.dart';
import 'package:jarvis_companion/services/voice_manager.dart';
import 'package:jarvis_companion/widgets/iron_man_helmet.dart';
import 'package:jarvis_companion/widgets/jarvis_drawer.dart';
import 'package:jarvis_companion/widgets/reactor_mic_button.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const MethodChannel remindersChannel = MethodChannel('com.jarvis.companion/reminders');
  const MethodChannel voiceChannel = MethodChannel('com.jarvis.companion/voice');
  const MethodChannel deviceChannel = MethodChannel('com.jarvis.companion/device_control');

  late SharedPreferences prefs;
  late ReminderService reminderService;
  late NoteService noteService;
  late VoiceManager voiceManager;
  late BackendClient backendClient;
  late SyncEngine syncEngine;
  late DeviceControlService deviceControl;
  late LocalAssistantEngine assistantEngine;

  setUp(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(remindersChannel, (call) async => {'success': true, 'isExact': true});
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(voiceChannel, (call) async => true);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(deviceChannel, (call) async => true);

    SharedPreferences.setMockInitialValues({});
    prefs = await SharedPreferences.getInstance();
    await prefs.clear();
    reminderService = ReminderService(prefs);
    await reminderService.init();
    noteService = NoteService(prefs);
    await noteService.init();
    voiceManager = VoiceManager();
    await voiceManager.init(forcePlatformFallback: true);
    backendClient = BackendClient();
    syncEngine = SyncEngine(
      backendClient: backendClient,
      reminderService: reminderService,
      noteService: noteService,
    );
    deviceControl = DeviceControlService();
    assistantEngine = LocalAssistantEngine(
      deviceControl: deviceControl,
      reminderService: reminderService,
      noteService: noteService,
      voiceManager: voiceManager,
      backendClient: backendClient,
    );
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(remindersChannel, null);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(voiceChannel, null);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(deviceChannel, null);
  });

  group('UI Redesign & Iron Man Theme Suite', () {
    testWidgets('1. SplashScreen mounts and renders helmet emblem and branding', (tester) async {
      bool initialized = false;
      await tester.pumpWidget(MaterialApp(
        home: SplashScreen(
          onInitializationComplete: () => initialized = true,
        ),
      ));

      expect(find.byType(IronManHelmetWidget), findsOneWidget);
      expect(find.byWidgetPredicate((w) => w is Text && (w.data == 'J . A . R . V . I . S .' || w.data == 'J.A.R.V.I.S.')), findsOneWidget);
      expect(find.text('YOUR PERSONAL ASSISTANT'), findsOneWidget);

      await tester.pump(const Duration(milliseconds: 1000));
      expect(initialized, isTrue);
    });

    testWidgets('2. HomeScreen mounts with header, ReactorMicButton, prompt bar, and 4 shortcuts', (tester) async {
      await tester.pumpWidget(JarvisCompanionApp(
        reminderService: reminderService,
        noteService: noteService,
        backendClient: backendClient,
        syncEngine: syncEngine,
        voiceManager: voiceManager,
        deviceControl: deviceControl,
        assistantEngine: assistantEngine,
        prefs: prefs,
        showSplash: false,
      ));

      expect(find.byWidgetPredicate((w) => w is Text && (w.data == 'J . A . R . V . I . S .' || w.data == 'J.A.R.V.I.S.')), findsOneWidget);
      expect(find.text('YOUR PERSONAL ASSISTANT'), findsOneWidget);
      expect(find.byType(ReactorMicButton), findsOneWidget);
      expect(find.text('Tap to speak'), findsOneWidget);
      expect(find.text('How can I help you today?'), findsOneWidget);

      // Verify 4 shortcut cards
      expect(find.text('Reminders'), findsOneWidget);
      expect(find.text('Notes'), findsOneWidget);
      expect(find.text('Apps'), findsOneWidget);
      expect(find.text('Settings'), findsOneWidget);
    });

    testWidgets('3. Side Menu Drawer opens and contains all 6 navigation targets', (tester) async {
      await tester.pumpWidget(JarvisCompanionApp(
        reminderService: reminderService,
        noteService: noteService,
        backendClient: backendClient,
        syncEngine: syncEngine,
        voiceManager: voiceManager,
        deviceControl: deviceControl,
        assistantEngine: assistantEngine,
        prefs: prefs,
        showSplash: false,
      ));

      // Tap hamburger menu
      await tester.tap(find.byIcon(Icons.menu));
      await tester.pumpAndSettle();

      expect(find.byType(JarvisDrawer), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Home')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Reminders')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Notes')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Apps')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Connection & AI')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Settings')), findsOneWidget);
    });

    testWidgets('4. ChatScreen displays conversation messages, avatar, and input bar', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: ChatScreen(
          initialHistory: [
            ChatMessage(role: 'user', content: "What's Python?"),
            ChatMessage(role: 'assistant', content: 'Python is a high-level programming language.'),
          ],
          assistantEngine: assistantEngine,
          backendClient: backendClient,
          voiceManager: voiceManager,
          isBackendOnline: false,
        ),
      ));

      expect(find.text("What's Python?"), findsOneWidget);
      expect(find.text('Python is a high-level programming language.'), findsOneWidget);
      expect(find.byType(IronManHelmetWidget), findsOneWidget);
      expect(find.byIcon(Icons.volume_up_outlined), findsOneWidget);
      expect(find.byIcon(Icons.copy_outlined), findsOneWidget);
      expect(find.text('Ask something...'), findsOneWidget);
    });

    testWidgets('5. RemindersScreen displays filters and upcoming reminder cards', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: RemindersScreen(reminderService: reminderService),
      ));
      await tester.pumpAndSettle();

      expect(find.text('Reminders'), findsOneWidget);
      expect(find.text('All'), findsOneWidget);
      expect(find.text('Upcoming'), findsOneWidget);
      expect(find.text('Completed'), findsOneWidget);
      expect(find.text('Upcoming Reminders'), findsOneWidget);
      expect(find.text('Meeting with Alex'), findsOneWidget);
      expect(find.text('Take medicine'), findsOneWidget);
      expect(find.text('Call Mom'), findsOneWidget);
      expect(find.text('Workout'), findsOneWidget);
    });

    testWidgets('6. NotesScreen displays filter tabs and seeded notes cards', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: NotesScreen(noteService: noteService),
      ));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));

      expect(find.text('Notes'), findsOneWidget);
      expect(find.text('All'), findsOneWidget);
      expect(find.text('Pinned'), findsOneWidget);
      expect(find.text('Archived'), findsOneWidget);
      expect(find.text('Shopping list'), findsOneWidget);
      expect(find.text('Project ideas'), findsOneWidget);
      expect(find.text('Lecture notes'), findsOneWidget);
    });

    testWidgets('7. AppsScreen displays 2-column app grid with approval notice', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: AppsScreen(
          backendClient: backendClient,
          isBackendOnline: false,
        ),
      ));
      await tester.pumpAndSettle();

      expect(find.text('Apps'), findsOneWidget);
      expect(find.text('VS Code'), findsOneWidget);
      expect(find.text('Chrome'), findsOneWidget);
      expect(find.text('Terminal'), findsOneWidget);
      expect(find.text('File Explorer'), findsOneWidget);

      await tester.scrollUntilVisible(find.text('GitHub'), 100);
      expect(find.text('GitHub'), findsOneWidget);

      await tester.scrollUntilVisible(find.text('Spotify'), 100);
      expect(find.text('Spotify'), findsOneWidget);

      // Tapping offline shows safety snackbar
      await tester.tap(find.text('VS Code'));
      await tester.pump();
      expect(find.text('Workstation is offline. Connect to LAN to launch applications.'), findsOneWidget);
    });

    testWidgets('8. ConnectionStatusScreen displays laptop backend and AI model cards', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: ConnectionStatusScreen(
          backendClient: backendClient,
          initialIsOnline: true,
        ),
      ));
      await tester.pump();

      expect(find.text('Connection & AI Status'), findsOneWidget);
      expect(find.text('Laptop Backend'), findsOneWidget);
      expect(find.text('AI Model (Ollama)'), findsOneWidget);
      expect(find.text('Test Connection'), findsOneWidget);
    });

    testWidgets('9. SettingsScreen displays all 6 categories with chevron navigation', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: SettingsScreen(
          backendClient: backendClient,
          voiceManager: voiceManager,
          prefs: prefs,
          onConfigChanged: () {},
        ),
      ));

      expect(find.text('Settings'), findsOneWidget);
      expect(find.text('Voice & Speech'), findsOneWidget);
      expect(find.text('Reminders & Notifications'), findsOneWidget);
      expect(find.text('Connection'), findsOneWidget);
      expect(find.text('AI Models'), findsOneWidget);
      expect(find.text('Appearance'), findsOneWidget);
      expect(find.text('About'), findsOneWidget);
    });
  });
}
