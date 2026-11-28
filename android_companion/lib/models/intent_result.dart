enum ExecutionTarget {
  androidLocal,
  windowsBackend,
  clarify,
  approvalRequired,
  unsupported,
}

enum CompanionAction {
  setReminder,
  listReminders,
  snoozeReminder,
  completeReminder,
  dismissReminder,
  setTimer,
  setAlarm,
  takeNote,
  listNotes,
  clearNotes,
  launchApp,
  toggleFlashlight,
  getBatteryStatus,
  getVolume,
  setVolume,
  setRingerMode,
  calculateMath,
  queryDateTime,
  openDialer,
  answerLocalFaq,
  checkStatus,
  stop,
  routeToBackend,
  clarifyTarget,
  privacyBoundaryDenial,
  healthFeatureRemoved,
  unsupported,
}

class IntentResult {
  final CompanionAction action;
  final Map<String, dynamic> parameters;
  final String speechResponse;
  final bool requiresBackend;
  final bool isSuccess;
  final ExecutionTarget target;

  const IntentResult({
    required this.action,
    required this.parameters,
    required this.speechResponse,
    this.requiresBackend = false,
    this.isSuccess = true,
    ExecutionTarget? target,
  }) : target = target ??
            (requiresBackend
                ? ExecutionTarget.windowsBackend
                : ExecutionTarget.androidLocal);

  @override
  String toString() =>
      'IntentResult(action: $action, params: $parameters, speech: "$speechResponse", requiresBackend: $requiresBackend, target: $target)';
}
