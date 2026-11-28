import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jarvis_companion/main.dart';
import 'package:jarvis_companion/screens/chat_screen.dart';
import 'package:jarvis_companion/screens/daily_briefing_screen.dart';
import 'package:jarvis_companion/screens/focus_mode_screen.dart';
import 'package:jarvis_companion/screens/guardian_screen.dart';
import 'package:jarvis_companion/screens/knowledge_screen.dart';
import 'package:jarvis_companion/screens/notes_screen.dart';
import 'package:jarvis_companion/screens/reminders_screen.dart';
import 'package:jarvis_companion/screens/study_screen.dart';
import 'package:jarvis_companion/screens/workstation_dashboard_screen.dart';
import 'package:jarvis_companion/services/backend_client.dart';
import 'package:jarvis_companion/services/device_control_service.dart';
import 'package:jarvis_companion/services/local_assistant_engine.dart';
import 'package:jarvis_companion/services/note_service.dart';
import 'package:jarvis_companion/services/reminder_service.dart';
import 'package:jarvis_companion/services/sync_engine.dart';
import 'package:jarvis_companion/services/voice_manager.dart';
import 'package:jarvis_companion/widgets/jarvis_drawer.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const MethodChannel remindersChannel = MethodChannel('com.jarvis.companion/reminders');
  const MethodChannel voiceChannel = MethodChannel('com.jarvis.companion/voice');
  const MethodChannel deviceChannel = MethodChannel('com.jarvis.companion/device');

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
        .setMockMethodCallHandler(deviceChannel, (call) async {
      if (call.method == 'getBatteryStatus') {
        return {'level': 85, 'isCharging': false, 'isPowerSave': false, 'status': 'DISCHARGING'};
      }
      if (call.method == 'toggleFlashlight') {
        final enabled = (call.arguments as Map)['enabled'] as bool? ?? false;
        return {'enabled': enabled};
      }
      if (call.method == 'setRingerMode') {
        return true;
      }
      return true;
    });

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

  group('Missing Feature UI Integrations Suite', () {
    testWidgets('1. NotesScreen and RemindersScreen expose sync action in AppBar', (tester) async {
      // Test NotesScreen sync button
      await tester.pumpWidget(MaterialApp(
        home: NotesScreen(noteService: noteService, syncEngine: syncEngine),
      ));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));

      final notesSyncBtn = find.byTooltip('Sync with Workstation');
      expect(notesSyncBtn, findsOneWidget);
      await tester.tap(notesSyncBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));

      // Test RemindersScreen sync button
      await tester.pumpWidget(MaterialApp(
        home: RemindersScreen(reminderService: reminderService, syncEngine: syncEngine),
      ));
      await tester.pumpAndSettle();

      final remindersSyncBtn = find.byTooltip('Sync with Workstation');
      expect(remindersSyncBtn, findsOneWidget);
      await tester.tap(remindersSyncBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
    });

    testWidgets('2. WorkstationDashboardScreen renders telemetry cards and offline fallback', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: WorkstationDashboardScreen(
          backendClient: backendClient,
          isBackendOnline: false,
        ),
      ));
      await tester.pumpAndSettle();

      expect(find.text('Workstation Dashboard'), findsOneWidget);
      expect(find.text('OFFLINE'), findsOneWidget);
      expect(find.text('Workstation Telemetry Unavailable'), findsOneWidget);
      expect(
        find.descendant(of: find.byType(AppBar), matching: find.byIcon(Icons.refresh)),
        findsOneWidget,
      );
    });

    testWidgets('3. GuardianScreen renders Defender status, Quick Scan, and Junk Cleanup preview', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: GuardianScreen(
          backendClient: backendClient,
          isBackendOnline: false,
        ),
      ));
      await tester.pumpAndSettle();

      expect(find.text('Project Guardian'), findsOneWidget);
      expect(find.text('Windows Defender Status'), findsOneWidget);
      expect(find.text('Run Quick Defender Scan'), findsOneWidget);
      expect(find.text('Workstation Safe Junk Cleaner'), findsOneWidget);
      expect(find.text('Preview Reclaimable Space'), findsOneWidget);
      expect(
        find.text('Project Guardian monitors Windows workstation integrity. Mobile device file privacy is strictly maintained.'),
        findsOneWidget,
      );
    });

    testWidgets('4. StudyScreen renders offline cheat sheets and quiz mode toggle', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: StudyScreen(
          backendClient: backendClient,
          isBackendOnline: false,
        ),
      ));
      await tester.pumpAndSettle();

      expect(find.text('Study & Learning'), findsOneWidget);
      expect(find.text('Cheat Sheets (Offline)'), findsOneWidget);
      expect(find.text('Interactive Quiz'), findsOneWidget);

      // Verify offline cheat sheets
      expect(find.text('BFS vs DFS'), findsOneWidget);
      expect(find.text('Four Pillars of OOP'), findsOneWidget);
      expect(find.text('Common Time Complexities'), findsOneWidget);

      // Switch to Quiz Mode
      await tester.tap(find.text('Interactive Quiz'));
      await tester.pumpAndSettle();
      expect(find.text('Begin Quiz Session'), findsOneWidget);
    });

    testWidgets('5. FocusModeScreen renders HUD circular timer and preset buttons', (tester) async {
      await tester.pumpWidget(const MaterialApp(
        home: FocusModeScreen(),
      ));
      await tester.pumpAndSettle();

      expect(find.text('Focus Mode'), findsOneWidget);
      expect(find.text('25:00'), findsOneWidget);
      expect(find.text('PAUSED'), findsOneWidget);
      expect(find.text('25 mins'), findsOneWidget);
      expect(find.text('45 mins'), findsOneWidget);
      expect(find.text('60 mins'), findsOneWidget);
      expect(find.text('Start Focus'), findsOneWidget);

      // Switch preset to 45 mins
      await tester.tap(find.text('45 mins'));
      await tester.pump();
      expect(find.text('45:00'), findsOneWidget);

      // Start timer
      await tester.tap(find.text('Start Focus'));
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.text('Pause'), findsOneWidget);

      // Pause timer to clean up periodic timer
      await tester.tap(find.text('Pause'));
      await tester.pump(const Duration(milliseconds: 100));
      expect(find.text('Start Focus'), findsOneWidget);

      // Reset timer
      await tester.tap(find.text('Reset'));
      await tester.pump(const Duration(milliseconds: 100));
    });

    testWidgets('6. KnowledgeScreen renders repository memory and facts filter', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: KnowledgeScreen(
          backendClient: backendClient,
          isBackendOnline: false,
        ),
      ));
      await tester.pumpAndSettle();

      expect(find.text('Project Knowledge Base'), findsOneWidget);
      expect(find.text('Workstation Offline'), findsOneWidget);
    });

    testWidgets('7. DailyBriefingScreen renders butler greeting, reminders, and workstation status', (tester) async {
      final now = DateTime.now();
      await reminderService.addReminder(
        title: 'Complete System Verification',
        dueTime: DateTime(now.year, now.month, now.day, now.hour, now.minute),
      );

      await tester.pumpWidget(MaterialApp(
        home: DailyBriefingScreen(
          reminderService: reminderService,
          noteService: noteService,
          backendClient: backendClient,
          isBackendOnline: false,
        ),
      ));
      await tester.pumpAndSettle();

      expect(find.text('Daily Briefing'), findsOneWidget);
      expect(find.text('REMINDERS DUE TODAY'), findsOneWidget);
      expect(find.text('Complete System Verification'), findsOneWidget);
      expect(find.text('WINDOWS WORKSTATION STATUS'), findsOneWidget);
      expect(find.text('Workstation is in offline standby.'), findsOneWidget);
    });

    testWidgets('8. ChatScreen renders code block renderer and explanation modes', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: ChatScreen(
          initialHistory: [
            ChatMessage(
              role: 'assistant',
              content: 'Here is an implementation:\n```python\ndef greet():\n    return "Hello"\n```',
            ),
          ],
          assistantEngine: assistantEngine,
          backendClient: backendClient,
          voiceManager: voiceManager,
          isBackendOnline: false,
        ),
      ));
      await tester.pumpAndSettle();

      // Explanation mode chips
      expect(find.text('General'), findsOneWidget);
      expect(find.text('Beginner'), findsOneWidget);
      expect(find.text('Technical'), findsOneWidget);
      expect(find.text('Line-by-Line'), findsOneWidget);

      // Code block renderer
      expect(find.text('PYTHON'), findsOneWidget);
      expect(find.text('Copy Code'), findsOneWidget);
      expect(find.text('def greet():\n    return "Hello"'), findsOneWidget);
    });

    testWidgets('9. HomeScreen renders Quick Action chips and handles device controls', (tester) async {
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
      await tester.pumpAndSettle();

      // Verify Quick Action chips
      expect(find.text('Torch'), findsOneWidget);
      expect(find.text('NORMAL'), findsOneWidget);
      expect(find.text('Battery'), findsOneWidget);
      expect(find.text('Focus'), findsOneWidget);

      // Tap battery quick action
      await tester.tap(find.text('Battery'));
      await tester.pumpAndSettle();
      expect(find.text('Battery: 85%'), findsOneWidget);

      // Tap torch quick action
      await tester.tap(find.text('Torch'));
      await tester.pumpAndSettle();
      expect(find.text('Torch On'), findsOneWidget);

      // Tap ringer quick action
      await tester.tap(find.text('NORMAL'));
      await tester.pumpAndSettle();
      expect(find.text('VIBRATE'), findsOneWidget);
    });

    testWidgets('10. JarvisDrawer exposes all 6 new secondary destinations', (tester) async {
      tester.view.physicalSize = const Size(1080, 2400);
      tester.view.devicePixelRatio = 2.0;
      addTearDown(() => tester.view.resetPhysicalSize());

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
      await tester.pumpAndSettle();

      // Open drawer
      await tester.tap(find.byIcon(Icons.menu));
      await tester.pumpAndSettle();

      // Verify primary items
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Home')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Reminders')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Notes')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Apps')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Connection & AI')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Settings')), findsOneWidget);

      // Verify secondary items
      expect(find.text('WORKSTATION & PRODUCTIVITY'), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Workstation Dashboard')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Project Guardian')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Study & Learning')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Daily Briefing')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Focus Mode')), findsOneWidget);
      expect(find.descendant(of: find.byType(JarvisDrawer), matching: find.text('Knowledge Base')), findsOneWidget);
    });
  });
}
