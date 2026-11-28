import 'dart:convert';

class Note {
  final String id;
  final String title;
  final String content;
  final bool isSynced;
  final bool isPinned;
  final bool isArchived;
  final DateTime updatedAt;

  Note({
    required this.id,
    required this.title,
    required this.content,
    this.isSynced = false,
    this.isPinned = false,
    this.isArchived = false,
    DateTime? updatedAt,
  }) : updatedAt = updatedAt ?? DateTime.now();

  Note copyWith({
    String? id,
    String? title,
    String? content,
    bool? isSynced,
    bool? isPinned,
    bool? isArchived,
    DateTime? updatedAt,
  }) {
    return Note(
      id: id ?? this.id,
      title: title ?? this.title,
      content: content ?? this.content,
      isSynced: isSynced ?? this.isSynced,
      isPinned: isPinned ?? this.isPinned,
      isArchived: isArchived ?? this.isArchived,
      updatedAt: updatedAt ?? this.updatedAt,
    );
  }

  Map<String, dynamic> toMap() {
    return {
      'id': id,
      'title': title,
      'content': content,
      'isSynced': isSynced,
      'isPinned': isPinned,
      'isArchived': isArchived,
      'updatedAt': updatedAt.toIso8601String(),
    };
  }

  factory Note.fromMap(Map<String, dynamic> map) {
    return Note(
      id: (map['id'] ?? '') as String,
      title: (map['title'] ?? '') as String,
      content: (map['content'] ?? '') as String,
      isSynced: (map['isSynced'] ?? map['is_synced'] ?? false) as bool,
      isPinned: (map['isPinned'] ?? map['is_pinned'] ?? false) as bool,
      isArchived: (map['isArchived'] ?? map['is_archived'] ?? false) as bool,
      updatedAt: map['updatedAt'] != null
          ? (DateTime.tryParse(map['updatedAt'] as String) ?? DateTime.now())
          : (map['updated_at'] != null
              ? (DateTime.tryParse(map['updated_at'] as String) ?? DateTime.now())
              : DateTime.now()),
    );
  }

  String toJson() => json.encode(toMap());

  factory Note.fromJson(String source) =>
      Note.fromMap(json.decode(source) as Map<String, dynamic>);
}
