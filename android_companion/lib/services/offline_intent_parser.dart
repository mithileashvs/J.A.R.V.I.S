import '../models/intent_result.dart';
import '../models/reminder.dart';
import 'local_math_evaluator.dart';
import 'local_datetime_service.dart';

class OfflineIntentParser {
  /// Parse natural language utterance deterministically into a phone action, local tool, or backend routing.
  static IntentResult parse(String input) {
    final raw = input.trim();
    final lower = raw.toLowerCase().replaceAll(RegExp(r'[?!.,;]+$'), '').trim();

    if (raw.isEmpty) {
      return const IntentResult(
        action: CompanionAction.unsupported,
        parameters: {},
        speechResponse: "I didn't catch that.",
        isSuccess: false,
        target: ExecutionTarget.unsupported,
      );
    }

    // ── 0. Immediate Stop / Cancellation ──────────────────
    if (lower == 'stop' ||
        lower == 'cancel' ||
        lower == 'halt' ||
        lower == 'be quiet' ||
        lower == 'shut up' ||
        lower == 'stop speaking' ||
        lower == 'stop talking' ||
        lower == 'stop listening' ||
        lower == 'abort' ||
        lower == 'silence' ||
        lower == 'pause' ||
        lower == 'dismiss all' ||
        lower == 'jarvis stop') {
      return const IntentResult(
        action: CompanionAction.stop,
        parameters: {},
        speechResponse: 'Stopping.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 0A. Phone Health Removal (Permanently Deprecated) ───────────
    final isPhoneHealthQuery = lower == 'phone health' ||
        lower == 'check phone health' ||
        lower == 'how is my phone health' ||
        lower == 'device health' ||
        lower == 'battery health' ||
        lower == 'battery drain' ||
        lower == 'battery degradation' ||
        lower.contains('phone temperature') ||
        lower.contains('device temperature') ||
        lower.contains('battery temperature') ||
        lower.contains('overheating') ||
        lower == 'is my phone overheating' ||
        lower == 'is my phone hot' ||
        lower == 'storage analysis' ||
        lower == 'storage usage' ||
        lower == 'storage alert' ||
        lower == 'storage space' ||
        lower == 'storage full' ||
        lower.contains('storage analysis') ||
        lower.contains('storage alert') ||
        lower.contains('crash monitor') ||
        lower.contains('device diagnostics') ||
        lower.contains('phone diagnostics') ||
        lower.contains('hardware health');

    if (isPhoneHealthQuery) {
      return const IntentResult(
        action: CompanionAction.healthFeatureRemoved,
        parameters: {'category': 'phone_health'},
        speechResponse:
            "The Phone Health feature has been permanently removed. I do not monitor battery drain, temperature, or device storage. You can still ask for current battery level or device status.",
        isSuccess: false,
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 0B. Strict Mobile File & Storage Privacy Boundary ──────────
    final isPrivacyViolation = RegExp(
      r'\b(?:read|browse|scan|view|inspect|list|show|upload|copy|transfer|backup|send|access|search|index)\s+(?:all\s+|my\s+|the\s+|personal\s+|private\s+)?(?:files|photos|pictures|videos|downloads|documents|pdfs|images|whatsapp|sms|messages|clipboard|screenshot|storage|sd\s*card)\b',
      caseSensitive: false,
    ).hasMatch(lower) ||
    RegExp(
      r'\bopen\s+(?:all\s+|my\s+|the\s+|personal\s+|private\s+)(?:files|photos|pictures|videos|downloads|documents|pdfs|images|whatsapp|sms|messages|clipboard|screenshot|storage|sd\s*card)\b',
      caseSensitive: false,
    ).hasMatch(lower) ||
    RegExp(
      r'\b(?:take|capture)\s+(?:a\s+)?screenshot\b',
      caseSensitive: false,
    ).hasMatch(lower) ||
    lower == 'read clipboard' ||
    lower == 'read my clipboard' ||
    lower == 'scan storage' ||
    lower == 'scan my storage' ||
    lower == 'scan my phone' ||
    lower == 'scan files' ||
    lower == 'read my photos' ||
    lower == 'show my files' ||
    lower == 'browse files' ||
    lower == 'browse downloads';

    if (isPrivacyViolation) {
      return const IntentResult(
        action: CompanionAction.privacyBoundaryDenial,
        parameters: {'violation': 'mobile_file_privacy'},
        speechResponse:
            "I do not have access to personal files, photos, downloads, or storage on this device. J.A.R.V.I.S. enforces strict mobile file privacy boundaries.",
        isSuccess: false,
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 1. Flashlight / Torch ──────────────────────────────
    if (lower.contains('flashlight') || lower.contains('torch')) {
      bool enable = true;
      if (lower.contains('off') || lower.contains('disable') || lower.contains('stop')) {
        enable = false;
      } else if (lower.contains('on') || lower.contains('enable') || lower.contains('start')) {
        enable = true;
      }
      return IntentResult(
        action: CompanionAction.toggleFlashlight,
        parameters: {'enabled': enable},
        speechResponse: enable ? 'Switching on the flashlight.' : 'Switching off the flashlight.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 2. Battery & Power Status ──────────────────────────
    if (!lower.startsWith('take a note') &&
        !lower.startsWith('take note') &&
        !lower.startsWith('save note') &&
        !lower.startsWith('add note') &&
        !lower.startsWith('new note') &&
        !lower.startsWith('note:') &&
        !lower.startsWith('note ') &&
        !lower.startsWith('make a note') &&
        !lower.startsWith('remind')) {
      if (lower == 'battery' ||
          lower == 'battery status' ||
          lower == 'battery level' ||
          lower == 'check battery' ||
          lower.contains('power status') ||
          lower.contains('is the phone charging') ||
          lower.contains('how much charge') ||
          lower.contains('battery percentage') ||
          lower.contains('phone battery') ||
          (lower.contains('battery') &&
              (lower.contains('status') ||
                  lower.contains('level') ||
                  lower.contains('check') ||
                  lower.contains('what is') ||
                  lower.contains("what's") ||
                  lower.contains('how much')))) {
        return const IntentResult(
          action: CompanionAction.getBatteryStatus,
          parameters: {},
          speechResponse: 'Checking device battery metrics.',
          target: ExecutionTarget.androidLocal,
        );
      }
    }

    // ── 3. Volume & Ringer Controls ─────────────────────────
    if (lower == 'mute' ||
        lower == 'mute phone' ||
        lower == 'silent mode' ||
        lower == 'set silent' ||
        lower == 'be silent') {
      return const IntentResult(
        action: CompanionAction.setRingerMode,
        parameters: {'mode': 'silent'},
        speechResponse: 'Ringer set to silent.',
        target: ExecutionTarget.androidLocal,
      );
    }

    if (lower == 'vibrate mode' || lower == 'set vibrate' || lower == 'vibration mode') {
      return const IntentResult(
        action: CompanionAction.setRingerMode,
        parameters: {'mode': 'vibrate'},
        speechResponse: 'Ringer set to vibrate.',
        target: ExecutionTarget.androidLocal,
      );
    }

    if (lower == 'unmute' || lower == 'normal sound' || lower == 'sound on' || lower == 'ringer on') {
      return const IntentResult(
        action: CompanionAction.setRingerMode,
        parameters: {'mode': 'normal'},
        speechResponse: 'Ringer restored to normal sound.',
        target: ExecutionTarget.androidLocal,
      );
    }

    final volMatch = RegExp(
      r'^(?:set\s+)?volume\s+(?:to\s+)?(\d+)(?:\s*%)?$',
      caseSensitive: false,
    ).firstMatch(lower);

    if (volMatch != null) {
      final pct = int.parse(volMatch.group(1)!);
      final level = (pct / 100.0).clamp(0.0, 1.0);
      return IntentResult(
        action: CompanionAction.setVolume,
        parameters: {'level': level, 'percentage': pct},
        speechResponse: 'Setting volume to $pct%.',
        target: ExecutionTarget.androidLocal,
      );
    }

    if (lower == 'volume' || lower == 'what is the volume' || lower == "what's the volume") {
      return const IntentResult(
        action: CompanionAction.getVolume,
        parameters: {},
        speechResponse: 'Querying audio levels.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 4. Mathematical Calculations ───────────────────────
    if (LocalMathEvaluator.isMathQuery(raw)) {
      final mathRes = LocalMathEvaluator.evaluate(raw);
      return IntentResult(
        action: CompanionAction.calculateMath,
        parameters: {
          'query': raw,
          'expression': mathRes.expression,
          'value': mathRes.value,
        },
        speechResponse: mathRes.speechResponse,
        isSuccess: mathRes.isSuccess,
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 5. Date & Time Queries ─────────────────────────────
    if (LocalDateTimeService.isDateTimeQuery(raw)) {
      final dtResp = LocalDateTimeService.formatDateTimeResponse(raw);
      return IntentResult(
        action: CompanionAction.queryDateTime,
        parameters: {'query': raw},
        speechResponse: dtResp,
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 6. Phone Calls & Dialer ────────────────────────────
    final callMatch = RegExp(
      r'^(?:call|dial)(?:\s+(?:phone|number))?\s*([0-9\+\-\s]+)?$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (callMatch != null || lower == 'open dialer' || lower == 'open phone') {
      final phone = callMatch?.group(1)?.replaceAll(RegExp(r'\s+'), '') ?? '';
      return IntentResult(
        action: CompanionAction.openDialer,
        parameters: {'phone': phone},
        speechResponse: phone.isNotEmpty ? 'Opening dialer for $phone.' : 'Opening phone dialer.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 7. Status & Capabilities ────────────────────────────
    if (lower == 'status' ||
        lower == 'device status' ||
        lower == 'offline status' ||
        lower == 'system status' ||
        lower.contains('what can you do') ||
        lower.contains('help') ||
        lower == 'capabilities') {
      return const IntentResult(
        action: CompanionAction.checkStatus,
        parameters: {},
        speechResponse:
            "J.A.R.V.I.S. Companion is fully autonomous offline. I can control device hardware, manage reminders, notes, timers, alarms, perform calculations, query date/time, and launch apps without requiring the laptop.",
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 8. Conversational FAQ / Persona ────────────────────
    if (lower == 'who are you' ||
        lower == 'what is your name' ||
        lower == 'tell me about yourself') {
      return const IntentResult(
        action: CompanionAction.answerLocalFaq,
        parameters: {'topic': 'identity'},
        speechResponse:
            "I am J.A.R.V.I.S., your autonomous personal assistant. I run locally on this device with seamless hybrid uplink to your Windows workstation when available.",
        target: ExecutionTarget.androidLocal,
      );
    }

    if (lower == 'hello' ||
        lower == 'hi' ||
        lower == 'hey' ||
        lower == 'good morning' ||
        lower == 'good afternoon' ||
        lower == 'good evening' ||
        lower == 'how are you' ||
        lower == 'jarvis') {
      return const IntentResult(
        action: CompanionAction.answerLocalFaq,
        parameters: {'topic': 'greeting'},
        speechResponse: "Online and ready. Fully operational.",
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 9. Reminder Actions: Snooze, Dismiss, Complete ────
    final snoozeMatch = RegExp(
      r'^(?:please\s+)?snooze(?:\s+reminder)?(?:\s+for\s+(\d+)\s*(?:minutes?|mins?))?$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (snoozeMatch != null) {
      final mins = snoozeMatch.group(1) != null ? int.parse(snoozeMatch.group(1)!) : 10;
      return IntentResult(
        action: CompanionAction.snoozeReminder,
        parameters: {'minutes': mins},
        speechResponse: 'Snoozed for $mins minutes.',
        target: ExecutionTarget.androidLocal,
      );
    }

    if (lower == 'dismiss' ||
        lower == 'dismiss reminder' ||
        lower == 'dismiss alert' ||
        lower == 'decline reminder') {
      return const IntentResult(
        action: CompanionAction.dismissReminder,
        parameters: {},
        speechResponse: 'Reminder dismissed.',
        target: ExecutionTarget.androidLocal,
      );
    }

    if (lower == 'complete reminder' ||
        lower == 'mark reminder complete' ||
        lower == 'mark reminder as complete' ||
        lower == 'mark reminder done' ||
        lower == 'reminder complete') {
      return const IntentResult(
        action: CompanionAction.completeReminder,
        parameters: {},
        speechResponse: 'Reminder marked as completed.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 10. List Reminders ─────────────────────────────────
    if (lower == 'show reminders' ||
        lower == 'list reminders' ||
        lower == 'what are my reminders' ||
        lower == 'my reminders' ||
        lower == 'get reminders') {
      return const IntentResult(
        action: CompanionAction.listReminders,
        parameters: {},
        speechResponse: "Retrieving your active reminders.",
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 11. Notes Management ───────────────────────────────
    if (lower == 'show notes' ||
        lower == 'list notes' ||
        lower == 'what are my notes' ||
        lower == 'my notes' ||
        lower == 'get notes') {
      return const IntentResult(
        action: CompanionAction.listNotes,
        parameters: {},
        speechResponse: "Retrieving your saved notes.",
        target: ExecutionTarget.androidLocal,
      );
    }

    if (lower == 'clear notes' || lower == 'delete all notes' || lower == 'delete notes') {
      return const IntentResult(
        action: CompanionAction.clearNotes,
        parameters: {},
        speechResponse: "Clearing saved notes.",
        target: ExecutionTarget.androidLocal,
      );
    }

    final noteMatch = RegExp(
      r'^(?:take\s+(?:a\s+)?note|note\s+that|save\s+note|add\s+note|new\s+note|create\s+note|make\s+a\s+note(?:\s+(?:to|of))?|write\s+(?:a\s+)?note|write\s+down|record\s+note|note):?\s+(.+)$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (noteMatch != null) {
      final content = noteMatch.group(1)!.trim();
      return IntentResult(
        action: CompanionAction.takeNote,
        parameters: {'content': content},
        speechResponse: 'Note recorded.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 12. Set Reminder ─────────────────────────────────────
    // Pattern A: Standard Relative: "remind me to <task> in <count> <unit>"
    final relReminderMatch = RegExp(
      r'^(?:please\s+)?(?:remind me to|set a reminder to|set a reminder for|remind me|reminder to|reminder for)\s+(.+?)\s+in\s+(\d+)\s*(minutes?|mins?|min|hours?|hrs?|hr|seconds?|secs?|sec)(?:\s+(every\s+day|daily|every\s+week|weekly))?$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (relReminderMatch != null) {
      final task = relReminderMatch.group(1)!.trim();
      final count = int.parse(relReminderMatch.group(2)!);
      final unit = relReminderMatch.group(3)!.toLowerCase();
      final recurrenceStr = relReminderMatch.group(4)?.toLowerCase();

      int seconds = count * 60;
      if (unit.startsWith('sec')) {
        seconds = count;
      } else if (unit.startsWith('hour') || unit.startsWith('hr')) {
        seconds = count * 3600;
      }

      ReminderRecurrence recurrence = _parseRecurrence(recurrenceStr);

      return IntentResult(
        action: CompanionAction.setReminder,
        parameters: {
          'title': task,
          'durationSeconds': seconds,
          'type': 'relative',
          'recurrence': recurrence.name,
        },
        speechResponse: 'Reminder scheduled for $task in $count $unit.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // Pattern B: Inverted Relative: "remind me in <count> <unit> to <task>"
    final invRelReminderMatch = RegExp(
      r'^(?:please\s+)?(?:remind me|set a reminder)\s+in\s+(\d+)\s*(minutes?|mins?|min|hours?|hrs?|hr|seconds?|secs?|sec)\s+to\s+(.+?)(?:\s+(every\s+day|daily|every\s+week|weekly))?$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (invRelReminderMatch != null) {
      final count = int.parse(invRelReminderMatch.group(1)!);
      final unit = invRelReminderMatch.group(2)!.toLowerCase();
      final task = invRelReminderMatch.group(3)!.trim();
      final recurrenceStr = invRelReminderMatch.group(4)?.toLowerCase();

      int seconds = count * 60;
      if (unit.startsWith('sec')) {
        seconds = count;
      } else if (unit.startsWith('hour') || unit.startsWith('hr')) {
        seconds = count * 3600;
      }

      ReminderRecurrence recurrence = _parseRecurrence(recurrenceStr);

      return IntentResult(
        action: CompanionAction.setReminder,
        parameters: {
          'title': task,
          'durationSeconds': seconds,
          'type': 'relative',
          'recurrence': recurrence.name,
        },
        speechResponse: 'Reminder scheduled for $task in $count $unit.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // Pattern C: Tomorrow with Time: "remind me tomorrow at 9am to <task>" or "remind me to <task> tomorrow at 9am"
    final tomReminderMatch1 = RegExp(
      r'^(?:please\s+)?(?:remind me|set a reminder|reminder)\s+tomorrow\s+(?:at\s+)?([0-9]{1,2}(?::[0-9]{2})?\s*(?:am|pm)?)\s+(?:to\s+|for\s+)?(.+?)(?:\s+(every\s+day|daily|every\s+week|weekly|on\s+weekdays))?$',
      caseSensitive: false,
    ).firstMatch(raw);

    final tomReminderMatch2 = RegExp(
      r'^(?:please\s+)?(?:remind me to|set a reminder to|set a reminder for|remind me)\s+(.+?)\s+tomorrow\s+(?:at\s+)?([0-9]{1,2}(?::[0-9]{2})?\s*(?:am|pm)?)(?:\s+(every\s+day|daily|every\s+week|weekly|on\s+weekdays))?$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (tomReminderMatch1 != null || tomReminderMatch2 != null) {
      final task = (tomReminderMatch1 != null ? tomReminderMatch1.group(2) : tomReminderMatch2!.group(1))!.trim();
      final timeStr = (tomReminderMatch1 != null ? tomReminderMatch1.group(1) : tomReminderMatch2!.group(2))!.trim();
      final recurrenceStr = (tomReminderMatch1 != null ? tomReminderMatch1.group(3) : tomReminderMatch2!.group(3))?.toLowerCase();
      final recurrence = _parseRecurrence(recurrenceStr);

      return IntentResult(
        action: CompanionAction.setReminder,
        parameters: {
          'title': task,
          'targetTime': timeStr,
          'isTomorrow': true,
          'type': 'absolute',
          'recurrence': recurrence.name,
        },
        speechResponse: 'Reminder scheduled for $task tomorrow at $timeStr.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // Pattern D: Standard Absolute: "remind me to <task> at <time>"
    final absReminderMatch = RegExp(
      r'^(?:please\s+)?(?:remind me to|set a reminder for|set a reminder to|remind me|reminder to|reminder for)\s+(.+?)\s+at\s+([0-9]{1,2}(?::[0-9]{2})?\s*(?:am|pm)?)(?:\s+(every\s+day|daily|every\s+week|weekly|on\s+weekdays))?$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (absReminderMatch != null) {
      final task = absReminderMatch.group(1)!.trim();
      final timeStr = absReminderMatch.group(2)!.trim();
      final recurrenceStr = absReminderMatch.group(3)?.toLowerCase();
      final recurrence = _parseRecurrence(recurrenceStr);

      return IntentResult(
        action: CompanionAction.setReminder,
        parameters: {
          'title': task,
          'targetTime': timeStr,
          'type': 'absolute',
          'recurrence': recurrence.name,
        },
        speechResponse: 'Reminder scheduled for $task at $timeStr.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // Pattern E: Inverted Absolute: "remind me at <time> to <task>"
    final invAbsReminderMatch = RegExp(
      r'^(?:please\s+)?(?:remind me|set a reminder|reminder)\s+at\s+([0-9]{1,2}(?::[0-9]{2})?\s*(?:am|pm)?)\s+(?:to\s+|for\s+)?(.+?)(?:\s+(every\s+day|daily|every\s+week|weekly|on\s+weekdays))?$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (invAbsReminderMatch != null) {
      final timeStr = invAbsReminderMatch.group(1)!.trim();
      final task = invAbsReminderMatch.group(2)!.trim();
      final recurrenceStr = invAbsReminderMatch.group(3)?.toLowerCase();
      final recurrence = _parseRecurrence(recurrenceStr);

      return IntentResult(
        action: CompanionAction.setReminder,
        parameters: {
          'title': task,
          'targetTime': timeStr,
          'type': 'absolute',
          'recurrence': recurrence.name,
        },
        speechResponse: 'Reminder scheduled for $task at $timeStr.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // Pattern F: Generic fallback reminder: "remind me: <task>", "create a reminder for <task>", etc.
    final genericReminderMatch = RegExp(
      r'^(?:please\s+)?(?:remind me to|set a reminder for|set a reminder to|create a reminder for|create a reminder to|create reminder|add reminder|new reminder|reminder to|reminder for|remind me:?|reminder:?)\s+(.+)$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (genericReminderMatch != null &&
        !lower.startsWith('remind me what') &&
        !lower.startsWith('remind me who') &&
        !lower.startsWith('remind me why') &&
        !lower.startsWith('remind me how')) {
      final task = genericReminderMatch.group(1)!.trim();
      ReminderRecurrence recurrence = _parseRecurrence(lower);

      return IntentResult(
        action: CompanionAction.setReminder,
        parameters: {
          'title': task,
          'durationSeconds': 3600,
          'type': 'relative',
          'recurrence': recurrence.name,
        },
        speechResponse: 'Reminder created: $task.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 13. Timers ─────────────────────────────────────────
    // Standard: "set a timer for 5 minutes", "start 10 second timer"
    final timerMatch1 = RegExp(
      r'^(?:please\s+)?(?:set|start|create)(?:\s+a)?\s+(?:timer\s+(?:for\s+)?)?(\d+)\s*(minutes?|mins?|min|seconds?|secs?|sec|hours?|hrs?|hr)(?:\s+timer)?$',
      caseSensitive: false,
    ).firstMatch(raw);

    // Shorthand: "timer 5 mins", "timer for 10 minutes"
    final timerMatch2 = RegExp(
      r'^(?:please\s+)?timer(?:\s+for)?\s+(\d+)\s*(minutes?|mins?|min|seconds?|secs?|sec|hours?|hrs?|hr)$',
      caseSensitive: false,
    ).firstMatch(raw);

    // Shorthand: "5 min timer", "10 second timer"
    final timerMatch3 = RegExp(
      r'^(?:please\s+)?(\d+)\s*(minutes?|mins?|min|seconds?|secs?|sec|hours?|hrs?|hr)\s+timer$',
      caseSensitive: false,
    ).firstMatch(raw);

    final timerMatch = timerMatch1 ?? timerMatch2 ?? timerMatch3;

    if (timerMatch != null) {
      final count = int.parse(timerMatch.group(1)!);
      final unit = timerMatch.group(2)!.toLowerCase();
      int seconds = count * 60;
      if (unit.startsWith('sec')) {
        seconds = count;
      } else if (unit.startsWith('hour') || unit.startsWith('hr')) {
        seconds = count * 3600;
      }
      return IntentResult(
        action: CompanionAction.setTimer,
        parameters: {'durationSeconds': seconds, 'label': '$count $unit'},
        speechResponse: 'Timer started for $count $unit.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 14. Alarms ─────────────────────────────────────────
    final alarmMatch = RegExp(
      r'^(?:set\s+(?:an?\s+)?alarm\s+for|wake\s+me\s+up\s+at)\s+([0-9]{1,2}(?::[0-9]{2})?\s*(?:am|pm)?)$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (alarmMatch != null) {
      final timeStr = alarmMatch.group(1)!.trim();
      return IntentResult(
        action: CompanionAction.setAlarm,
        parameters: {'time': timeStr},
        speechResponse: 'Alarm set for $timeStr.',
        target: ExecutionTarget.androidLocal,
      );
    }

    // ── 15. Ambiguous Target Disambiguation (Mobile vs Laptop) ──
    final isExplicitMobile = lower.endsWith('on phone') ||
        lower.endsWith('on this phone') ||
        lower.endsWith('on mobile') ||
        lower.contains('on my phone');

    final isExplicitLaptop = lower.endsWith('on laptop') ||
        lower.endsWith('on workstation') ||
        lower.endsWith('on desktop') ||
        lower.endsWith('on pc') ||
        lower.contains('on my laptop');

    // Ambiguous commands: "open youtube", "launch spotify", "play music"
    final ambiguousAppMatch = RegExp(
      r'^(?:open|launch|play)\s+(youtube|spotify|music|media)(?:\s+(?:on|in)\s+(?:the\s+)?(phone|mobile|laptop|workstation|pc|desktop))?$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (ambiguousAppMatch != null) {
      final appName = ambiguousAppMatch.group(1)!.toLowerCase();
      final explicitTarget = ambiguousAppMatch.group(2)?.toLowerCase();

      if (explicitTarget == 'phone' || explicitTarget == 'mobile' || isExplicitMobile) {
        return IntentResult(
          action: CompanionAction.launchApp,
          parameters: {'app': appName, 'target': appName},
          speechResponse: 'Opening $appName on this device.',
          target: ExecutionTarget.androidLocal,
        );
      } else if (explicitTarget == 'laptop' ||
          explicitTarget == 'workstation' ||
          explicitTarget == 'pc' ||
          explicitTarget == 'desktop' ||
          isExplicitLaptop) {
        return IntentResult(
          action: CompanionAction.routeToBackend,
          parameters: {'query': raw},
          speechResponse: 'Routing request to open $appName on your Windows workstation...',
          requiresBackend: true,
          target: ExecutionTarget.windowsBackend,
        );
      } else {
        // Needs clarification
        return IntentResult(
          action: CompanionAction.clarifyTarget,
          parameters: {'app': appName, 'query': raw},
          speechResponse: 'Do you want to open $appName on this phone or on your Windows workstation?',
          target: ExecutionTarget.clarify,
        );
      }
    }

    // ── 16. Desktop-Only Workstation Actions ─────────────────
    final isDesktopCommand = lower.contains('vscode') ||
        lower.contains('visual studio') ||
        lower.contains('pycharm') ||
        lower.contains('terminal') ||
        lower.contains('powershell') ||
        lower.contains('cmd') ||
        lower.contains('git status') ||
        lower.contains('git commit') ||
        lower.contains('git push') ||
        lower.contains('run tests') ||
        lower.contains('pytest') ||
        lower.contains('flutter test') ||
        lower.contains('build project') ||
        lower.contains('project guardian') ||
        lower.contains('guardian') ||
        lower.contains('windows');

    if (isDesktopCommand) {
      return IntentResult(
        action: CompanionAction.routeToBackend,
        parameters: {'query': raw},
        speechResponse: 'Routing desktop workstation command to Windows core...',
        requiresBackend: true,
        target: ExecutionTarget.windowsBackend,
      );
    }

    // ── 17. App Launch (Phone) ─────────────────────────────
    final appMatch = RegExp(
      r'^(?:open|launch)\s+([a-zA-Z0-9\s]+?)(?:\s+on\s+(?:the\s+)?phone)?$',
      caseSensitive: false,
    ).firstMatch(raw);

    if (appMatch != null) {
      final appName = appMatch.group(1)!.trim().toLowerCase();
      final supportedApps = {
        'camera': 'camera',
        'calendar': 'calendar',
        'settings': 'settings',
        'calculator': 'calculator',
        'calc': 'calculator',
        'maps': 'maps',
        'gallery': 'gallery',
        'photos': 'photos',
        'clock': 'clock',
        'alarm': 'clock',
        'alarms': 'clock',
        'timer': 'clock',
        'contacts': 'contacts',
        'browser': 'browser',
        'chrome': 'chrome',
        'phone': 'dialer',
        'dialer': 'dialer',
        'youtube': 'youtube',
      };

      if (supportedApps.containsKey(appName)) {
        return IntentResult(
          action: CompanionAction.launchApp,
          parameters: {'app': appName, 'target': supportedApps[appName]},
          speechResponse: 'Opening $appName.',
          target: ExecutionTarget.androidLocal,
        );
      }
    }

    // ── 18. Queries Requiring Workstation / Backend ─────────
    return IntentResult(
      action: CompanionAction.routeToBackend,
      parameters: {'query': raw},
      speechResponse: 'Routing request to Windows workstation for processing...',
      requiresBackend: true,
      target: ExecutionTarget.windowsBackend,
    );
  }

  static ReminderRecurrence _parseRecurrence(String? str) {
    if (str == null) return ReminderRecurrence.none;
    final lower = str.toLowerCase();
    if (lower.contains('day') || lower.contains('daily')) {
      return ReminderRecurrence.daily;
    } else if (lower.contains('weekdays') || lower.contains('weekday')) {
      return ReminderRecurrence.weekdays;
    } else if (lower.contains('week') || lower.contains('weekly')) {
      return ReminderRecurrence.weekly;
    }
    return ReminderRecurrence.none;
  }
}
