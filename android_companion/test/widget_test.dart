import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jarvis_companion/main.dart';
import 'package:jarvis_companion/services/backend_client.dart';
import 'package:jarvis_companion/services/reminder_service.dart';
import 'package:jarvis_companion/services/note_service.dart';
import 'package:jarvis_companion/services/sync_engine.dart';
import 'package:jarvis_companion/services/voice_manager.dart';

import 'package:jarvis_companion/services/device_control_service.dart';
import 'package:jarvis_companion/services/local_assistant_engine.dart';

void main() {
  testWidgets('JarvisCompanionApp mounts and displays HUD title and input bar', (WidgetTester tester) async {
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();

    final reminderService = ReminderService(prefs);
    await reminderService.init();

    final noteService = NoteService(prefs);
    await noteService.init();

    final voiceManager = VoiceManager();
    await voiceManager.init(forcePlatformFallback: true);

    final backendClient = BackendClient();
    final syncEngine = SyncEngine(
      backendClient: backendClient,
      reminderService: reminderService,
      noteService: noteService,
    );

    final deviceControl = DeviceControlService();
    final assistantEngine = LocalAssistantEngine(
      deviceControl: deviceControl,
      reminderService: reminderService,
      noteService: noteService,
      voiceManager: voiceManager,
      backendClient: backendClient,
    );

    await tester.pumpWidget(JarvisCompanionApp(
      reminderService: reminderService,
      noteService: noteService,
      backendClient: backendClient,
      syncEngine: syncEngine,
      voiceManager: voiceManager,
      deviceControl: deviceControl,
      assistantEngine: assistantEngine,
      prefs: prefs,
    ));

    // Verify J.A.R.V.I.S. brand title exists
    expect(find.byWidgetPredicate((w) => w is Text && (w.data == 'J . A . R . V . I . S .' || w.data == 'J.A.R.V.I.S.')), findsOneWidget);

    // Verify input bar exists
    expect(find.byType(TextField), findsOneWidget);

    // Verify mic button exists
    expect(find.byIcon(Icons.mic), findsOneWidget);
  });
}
