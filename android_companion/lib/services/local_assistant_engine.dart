import '../models/intent_result.dart';
import '../models/reminder.dart';
import 'backend_client.dart';
import 'device_control_service.dart';
import 'note_service.dart';
import 'reminder_service.dart';
import 'voice_manager.dart';

class ExecutionResult {
  final bool isSuccess;
  final String speechResponse;
  final Map<String, dynamic> data;

  const ExecutionResult({
    required this.isSuccess,
    required this.speechResponse,
    this.data = const {},
  });
}

class LocalAssistantEngine {
  final DeviceControlService deviceControl;
  final ReminderService reminderService;
  final NoteService noteService;
  final VoiceManager voiceManager;
  final BackendClient backendClient;

  LocalAssistantEngine({
    required this.deviceControl,
    required this.reminderService,
    required this.noteService,
    required this.voiceManager,
    required this.backendClient,
  });

  /// Execute an intent result locally with real device-level verification
  Future<ExecutionResult> executeIntent(IntentResult intent, {bool isBackendOnline = false}) async {
    switch (intent.action) {
      case CompanionAction.stop:
        await voiceManager.stopSpeaking();
        await voiceManager.stopListening();
        return const ExecutionResult(
          isSuccess: true,
          speechResponse: 'Stopping.',
        );

      case CompanionAction.toggleFlashlight:
        final enable = intent.parameters['enabled'] as bool? ?? true;
        final ok = await deviceControl.setFlashlight(enable);
        final msg = ok
            ? (enable ? 'Flashlight is now on.' : 'Flashlight is now off.')
            : 'Unable to toggle flashlight on this device.';
        return ExecutionResult(isSuccess: ok, speechResponse: msg);

      case CompanionAction.getBatteryStatus:
        final b = await deviceControl.getBatteryStatus();
        String msg;
        if (b.level >= 0) {
          final state = b.isCharging ? 'charging' : 'discharging';
          final saver = b.isPowerSave ? ' (power saving mode enabled)' : '';
          msg = 'Device battery is at ${b.level}%, $state$saver.';
        } else {
          msg = 'Unable to read battery metrics on this device.';
        }
        return ExecutionResult(isSuccess: b.level >= 0, speechResponse: msg, data: {
          'level': b.level,
          'isCharging': b.isCharging,
          'isPowerSave': b.isPowerSave,
        });

      case CompanionAction.getVolume:
        final vol = await deviceControl.getVolume();
        final mediaPct = (vol.mediaVolume * 100).toInt();
        final ringPct = (vol.ringVolume * 100).toInt();
        final msg = 'Media volume is at $mediaPct%, ring volume is at $ringPct%, ringer mode is ${vol.ringerMode.toLowerCase()}.';
        return ExecutionResult(isSuccess: true, speechResponse: msg);

      case CompanionAction.setVolume:
        final level = (intent.parameters['level'] as num?)?.toDouble() ?? 0.5;
        final pct = (level * 100).toInt();
        final ok = await deviceControl.setVolume(level: level);
        final msg = ok ? 'Volume adjusted to $pct%.' : 'Failed to adjust volume level.';
        return ExecutionResult(isSuccess: ok, speechResponse: msg);

      case CompanionAction.setRingerMode:
        final mode = intent.parameters['mode'] as String? ?? 'normal';
        final ok = await deviceControl.setRingerMode(mode);
        final msg = ok ? 'Ringer mode set to $mode.' : 'Failed to change ringer mode.';
        return ExecutionResult(isSuccess: ok, speechResponse: msg);

      case CompanionAction.calculateMath:
        return ExecutionResult(
          isSuccess: intent.isSuccess,
          speechResponse: intent.speechResponse,
          data: intent.parameters,
        );

      case CompanionAction.queryDateTime:
        return ExecutionResult(
          isSuccess: true,
          speechResponse: intent.speechResponse,
        );

      case CompanionAction.openDialer:
        final phone = intent.parameters['phone'] as String? ?? '';
        final ok = await deviceControl.openDialer(phone.isNotEmpty ? phone : null);
        final msg = ok
            ? (phone.isNotEmpty ? 'Opening dialer for $phone.' : 'Opening phone dialer.')
            : 'Could not open the phone dialer.';
        return ExecutionResult(isSuccess: ok, speechResponse: msg);

      case CompanionAction.launchApp:
        final app = intent.parameters['app'] as String? ?? '';
        final target = intent.parameters['target'] as String? ?? app;
        final res = await deviceControl.launchApp(target);
        final ok = res['success'] == true;
        final detail = res['message'] as String?;
        final msg = ok
            ? 'Launching $app.'
            : (detail != null && detail.isNotEmpty
                ? 'Could not launch $app: $detail.'
                : 'Could not launch $app.');
        return ExecutionResult(isSuccess: ok, speechResponse: msg);

      case CompanionAction.setAlarm:
        final timeStr = intent.parameters['time'] as String? ?? '';
        final parts = _parseHourMinute(timeStr);
        if (parts != null) {
          final res = await deviceControl.setSystemAlarm(
            hour: parts[0],
            minute: parts[1],
            title: 'J.A.R.V.I.S. Alarm',
          );
          final ok = res['success'] == true;
          final msg = ok
              ? 'Alarm set for $timeStr.'
              : (res['message'] as String? ?? 'Failed to schedule alarm.');
          return ExecutionResult(isSuccess: ok, speechResponse: msg);
        } else {
          return const ExecutionResult(
            isSuccess: false,
            speechResponse: 'Could not determine the exact time for the alarm.',
          );
        }

      case CompanionAction.setTimer:
        final seconds = intent.parameters['durationSeconds'] as int? ?? 60;
        final label = intent.parameters['label'] as String? ?? '$seconds seconds';
        final res = await deviceControl.setSystemTimer(
          seconds: seconds,
          title: 'Timer ($label)',
        );
        final ok = res['success'] == true;
        final msg = ok
            ? 'Timer started for $label.'
            : (res['message'] as String? ?? 'Failed to schedule timer.');
        return ExecutionResult(isSuccess: ok, speechResponse: msg);

      case CompanionAction.setReminder:
        final title = intent.parameters['title'] as String? ?? 'Reminder';
        DateTime due;
        if (intent.parameters['type'] == 'relative') {
          final sec = intent.parameters['durationSeconds'] as int? ?? 3600;
          due = DateTime.now().add(Duration(seconds: sec));
        } else {
          final targetTimeStr = intent.parameters['targetTime'] as String? ?? '';
          final isTomorrow = intent.parameters['isTomorrow'] as bool? ?? false;
          final parts = _parseHourMinute(targetTimeStr);
          if (parts != null) {
            final now = DateTime.now();
            DateTime targetDt = DateTime(now.year, now.month, now.day, parts[0], parts[1]);
            if (isTomorrow) {
              targetDt = targetDt.add(const Duration(days: 1));
            } else if (targetDt.isBefore(now)) {
              // Time has already passed today, schedule for tomorrow
              targetDt = targetDt.add(const Duration(days: 1));
            }
            due = targetDt;
          } else {
            due = DateTime.now().add(const Duration(hours: 1));
          }
        }

        ReminderRecurrence recurrence = ReminderRecurrence.none;
        final recStr = intent.parameters['recurrence'] as String?;
        if (recStr != null) {
          for (final r in ReminderRecurrence.values) {
            if (r.name == recStr) {
              recurrence = r;
              break;
            }
          }
        }

        final created = await reminderService.addReminder(
          title: title,
          dueTime: due,
          recurrence: recurrence,
        );

        if (created != null) {
          final hasNotif = await reminderService.hasNotificationPermission();
          final sched = reminderService.lastScheduleStatus;
          final recLabel = recurrence != ReminderRecurrence.none ? ' (recurring ${recurrence.name})' : '';

          String warning = '';
          if (!hasNotif) {
            warning = ' Warning: notification permission is not granted. Please allow notifications in Android settings so the alert can ring.';
          } else if (sched['scheduled'] == false) {
            warning = ' Note: saved to storage, but alarm scheduling encountered: ${sched['error'] ?? 'an issue'}.';
          } else if (sched['isExact'] == false) {
            warning = ' (Exact alarm permission not granted; using battery-safe inexact scheduling).';
          }

          return ExecutionResult(
            isSuccess: true,
            speechResponse: 'Verified. Reminder scheduled: "$title"$recLabel.$warning',
            data: {'id': created.id, 'scheduled': sched['scheduled'] ?? true},
          );
        } else {
          return const ExecutionResult(
            isSuccess: false,
            speechResponse: 'Error: could not persist reminder to local storage.',
          );
        }

      case CompanionAction.listReminders:
        final active = reminderService.getActiveReminders();
        if (active.isEmpty) {
          return const ExecutionResult(
            isSuccess: true,
            speechResponse: 'No active reminders on file.',
          );
        }
        final msg = 'You have ${active.length} active reminders:\n${active.map((r) => '• ${r.title} (${r.recurrence.name})').join('\n')}';
        return ExecutionResult(isSuccess: true, speechResponse: msg);

      case CompanionAction.snoozeReminder:
        final active = reminderService.getActiveReminders();
        if (active.isEmpty) {
          return const ExecutionResult(
            isSuccess: false,
            speechResponse: 'There are no active reminders to snooze.',
          );
        }
        final target = active.first;
        final mins = intent.parameters['minutes'] as int? ?? 10;
        await reminderService.snoozeReminder(target.id, duration: Duration(minutes: mins));
        return ExecutionResult(
          isSuccess: true,
          speechResponse: 'Snoozed "${target.title}" for $mins minutes.',
        );

      case CompanionAction.completeReminder:
        final active = reminderService.getActiveReminders();
        if (active.isEmpty) {
          return const ExecutionResult(
            isSuccess: false,
            speechResponse: 'There are no active reminders to complete.',
          );
        }
        final target = active.first;
        await reminderService.completeReminder(target.id);
        return ExecutionResult(
          isSuccess: true,
          speechResponse: 'Marked "${target.title}" as completed.',
        );

      case CompanionAction.dismissReminder:
        final active = reminderService.getActiveReminders();
        if (active.isEmpty) {
          return const ExecutionResult(
            isSuccess: false,
            speechResponse: 'There are no active reminders to dismiss.',
          );
        }
        final target = active.first;
        await reminderService.dismissReminder(target.id);
        return ExecutionResult(
          isSuccess: true,
          speechResponse: 'Dismissed "${target.title}".',
        );

      case CompanionAction.takeNote:
        final content = intent.parameters['content'] as String? ?? '';
        final note = await noteService.addNote(
          title: 'Note ${DateTime.now().hour}:${DateTime.now().minute}',
          content: content,
        );
        if (note != null) {
          return ExecutionResult(
            isSuccess: true,
            speechResponse: 'Verified. Note saved: "$content".',
          );
        } else {
          return const ExecutionResult(
            isSuccess: false,
            speechResponse: 'Error: could not persist note to storage.',
          );
        }

      case CompanionAction.listNotes:
        final notes = noteService.getAllNotes();
        if (notes.isEmpty) {
          return const ExecutionResult(
            isSuccess: true,
            speechResponse: 'No notes currently saved.',
          );
        }
        final msg = 'Saved notes (${notes.length}):\n${notes.map((n) => '• ${n.content}').join('\n')}';
        return ExecutionResult(isSuccess: true, speechResponse: msg);

      case CompanionAction.clearNotes:
        final notes = noteService.getAllNotes();
        for (final n in notes) {
          await noteService.deleteNote(n.id);
        }
        return const ExecutionResult(
          isSuccess: true,
          speechResponse: 'All local notes cleared.',
        );

      case CompanionAction.checkStatus:
      case CompanionAction.answerLocalFaq:
        return ExecutionResult(
          isSuccess: true,
          speechResponse: intent.speechResponse,
        );

      case CompanionAction.routeToBackend:
        final query = intent.parameters['query'] as String? ?? '';
        bool canRoute = isBackendOnline;
        if (!canRoute) {
          // Dynamic probe in case workstation came online or Wi-Fi connected after initial screen render
          final probed = await backendClient.checkStatus();
          if (probed != null) {
            canRoute = true;
          }
        }
        if (canRoute) {
          final res = await backendClient.sendChatMessageDetailed(message: query);
          if (res.isSuccess && res.response != null && res.response!.isNotEmpty) {
            return ExecutionResult(isSuccess: true, speechResponse: res.response!);
          } else {
            final reason = res.errorMessage ?? 'Workstation backend did not return a response.';
            return ExecutionResult(
              isSuccess: false,
              speechResponse: '$reason Retaining local standby on this device.',
            );
          }
        } else {
          final host = backendClient.config.host.trim();
          final isPrivateLan = host.startsWith('192.168.') ||
              host.startsWith('10.') ||
              RegExp(r'^172\.(1[6-9]|2[0-9]|3[0-1])\.').hasMatch(host);
          String netHint = '';
          if (isPrivateLan) {
            netHint = ' Ensure your PC is running (port 8000) and both devices are connected to the same Wi-Fi network.';
          }
          return ExecutionResult(
            isSuccess: false,
            speechResponse: 'That request requires the Windows workstation neural reasoning core, which is currently offline.$netHint All local phone controls, reminders, notes, timers, alarms, and offline utilities remain active on this phone.',
          );
        }

      case CompanionAction.clarifyTarget:
        return ExecutionResult(
          isSuccess: true,
          speechResponse: intent.speechResponse,
          data: {
            'action': 'clarifyTarget',
            'needsClarification': true,
            'parameters': intent.parameters,
            'target': 'clarify',
          },
        );

      case CompanionAction.privacyBoundaryDenial:
      case CompanionAction.healthFeatureRemoved:
        return ExecutionResult(
          isSuccess: false,
          speechResponse: intent.speechResponse,
          data: {
            'action': intent.action.name,
            'denied': true,
          },
        );

      case CompanionAction.unsupported:
        return const ExecutionResult(
          isSuccess: false,
          speechResponse: "I am unable to process that command offline.",
        );
    }
  }

  List<int>? _parseHourMinute(String timeStr) {
    try {
      final clean = timeStr.trim().toLowerCase();
      final isPm = clean.contains('pm');
      final isAm = clean.contains('am');
      final digits = clean.replaceAll(RegExp(r'[^0-9:]'), '');
      if (digits.contains(':')) {
        final p = digits.split(':');
        var h = int.parse(p[0]);
        final m = int.parse(p[1]);
        if (isPm && h < 12) h += 12;
        if (isAm && h == 12) h = 0;
        return [h, m];
      } else if (digits.isNotEmpty) {
        var h = int.parse(digits);
        if (isPm && h < 12) h += 12;
        if (isAm && h == 12) h = 0;
        return [h, 0];
      }
    } catch (_) {}
    return null;
  }
}
