import 'dart:convert';

enum ReminderRecurrence {
  none,
  daily,
  weekly,
  weekdays,
  monthly,
}

enum ReminderStatus {
  pending,
  ringing,
  snoozed,
  completed,
  declined,
  dismissed,
}

class Reminder {
  final String id;
  final String title;
  final String details;
  final DateTime dueTime;
  final bool isCompleted;
  final bool isSynced;
  final DateTime createdAt;
  final ReminderRecurrence recurrence;
  final int snoozeIntervalMinutes;
  final DateTime? snoozedUntil;
  final ReminderStatus status;
  final int notificationId;

  Reminder({
    required this.id,
    required this.title,
    this.details = '',
    required this.dueTime,
    this.isCompleted = false,
    this.isSynced = false,
    DateTime? createdAt,
    this.recurrence = ReminderRecurrence.none,
    this.snoozeIntervalMinutes = 10,
    this.snoozedUntil,
    ReminderStatus? status,
    int? notificationId,
  })  : createdAt = createdAt ?? DateTime.now(),
        status = status ?? (isCompleted ? ReminderStatus.completed : ReminderStatus.pending),
        notificationId = notificationId ?? (id.hashCode.abs() % 2147483647);

  /// Check whether the reminder is currently active (not completed or dismissed)
  bool get isActive => status != ReminderStatus.completed && !isCompleted;

  /// Effective due time taking into account active snooze
  DateTime get effectiveDueTime => snoozedUntil ?? dueTime;

  /// Whether the reminder is recurring
  bool get isRecurring => recurrence != ReminderRecurrence.none;

  Reminder copyWith({
    String? id,
    String? title,
    String? details,
    DateTime? dueTime,
    bool? isCompleted,
    bool? isSynced,
    DateTime? createdAt,
    ReminderRecurrence? recurrence,
    int? snoozeIntervalMinutes,
    DateTime? snoozedUntil,
    ReminderStatus? status,
    int? notificationId,
  }) {
    return Reminder(
      id: id ?? this.id,
      title: title ?? this.title,
      details: details ?? this.details,
      dueTime: dueTime ?? this.dueTime,
      isCompleted: isCompleted ?? this.isCompleted,
      isSynced: isSynced ?? this.isSynced,
      createdAt: createdAt ?? this.createdAt,
      recurrence: recurrence ?? this.recurrence,
      snoozeIntervalMinutes: snoozeIntervalMinutes ?? this.snoozeIntervalMinutes,
      snoozedUntil: snoozedUntil ?? this.snoozedUntil,
      status: status ?? this.status,
      notificationId: notificationId ?? this.notificationId,
    );
  }

  Map<String, dynamic> toMap() {
    return {
      'id': id,
      'title': title,
      'details': details,
      'dueTime': dueTime.toIso8601String(),
      'isCompleted': isCompleted,
      'isSynced': isSynced,
      'createdAt': createdAt.toIso8601String(),
      'recurrence': recurrence.name,
      'snoozeIntervalMinutes': snoozeIntervalMinutes,
      'snoozedUntil': snoozedUntil?.toIso8601String(),
      'status': status.name,
      'notificationId': notificationId,
    };
  }

  factory Reminder.fromMap(Map<String, dynamic> map) {
    final completed = map['isCompleted'] as bool? ?? (map['status'] == 'DELIVERED' || map['status'] == 'COMPLETED');
    final statusStr = map['status'] as String?;
    final recurrenceStr = map['recurrence'] as String?;

    ReminderRecurrence parseRecurrence(String? val) {
      if (val == null) return ReminderRecurrence.none;
      for (final r in ReminderRecurrence.values) {
        if (r.name.toLowerCase() == val.toLowerCase()) return r;
      }
      return ReminderRecurrence.none;
    }

    ReminderStatus parseStatus(String? val) {
      if (val == null) return completed ? ReminderStatus.completed : ReminderStatus.pending;
      for (final s in ReminderStatus.values) {
        if (s.name.toLowerCase() == val.toLowerCase()) return s;
      }
      return completed ? ReminderStatus.completed : ReminderStatus.pending;
    }

    final idVal = (map['client_id'] ?? map['id'] ?? '').toString();
    final titleVal = (map['title'] ?? map['text'] ?? '').toString();
    final dueRaw = (map['dueTime'] ?? map['due_at']) as String?;
    final dueVal = dueRaw != null ? DateTime.parse(dueRaw) : DateTime.now();
    final createdRaw = (map['createdAt'] ?? map['created_at']) as String?;
    final createdVal = createdRaw != null ? DateTime.parse(createdRaw) : DateTime.now();

    return Reminder(
      id: idVal,
      title: titleVal,
      details: map['details'] as String? ?? '',
      dueTime: dueVal,
      isCompleted: completed,
      isSynced: map['isSynced'] as bool? ?? true,
      createdAt: createdVal,
      recurrence: parseRecurrence(recurrenceStr),
      snoozeIntervalMinutes: map['snoozeIntervalMinutes'] as int? ?? 10,
      snoozedUntil: map['snoozedUntil'] != null ? DateTime.parse(map['snoozedUntil'] as String) : null,
      status: parseStatus(statusStr),
      notificationId: map['notificationId'] as int?,
    );
  }

  String toJson() => json.encode(toMap());

  factory Reminder.fromJson(String source) => Reminder.fromMap(json.decode(source) as Map<String, dynamic>);
}
