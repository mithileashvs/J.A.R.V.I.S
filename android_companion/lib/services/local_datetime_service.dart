import 'package:intl/intl.dart';

class LocalDateTimeService {
  /// Check if the query is asking about date or time
  static bool isDateTimeQuery(String query) {
    final lower = query.trim().toLowerCase();
    final patterns = [
      'what time is it',
      "what's the time",
      'current time',
      'tell me the time',
      'the time now',
      "today's date",
      'what is the date',
      "what's the date",
      'current date',
      'what day is it',
      'what day is today',
      'what day of the week',
      'what month is it',
      'what year is it',
    ];
    return patterns.any((p) => lower.contains(p));
  }

  /// Format response based on current system clock
  static String formatDateTimeResponse(String query, {DateTime? now}) {
    final dt = now ?? DateTime.now();
    final lower = query.trim().toLowerCase();

    // Time queries
    if (lower.contains('time')) {
      final timeFormatted = DateFormat('h:mm a').format(dt);
      return 'The time is $timeFormatted.';
    }

    // Day of the week
    if (lower.contains('what day is it') ||
        lower.contains('what day is today') ||
        lower.contains('day of the week')) {
      final dayName = DateFormat('EEEE').format(dt);
      return 'Today is $dayName.';
    }

    // Year
    if (lower.contains('year')) {
      return 'The current year is ${dt.year}.';
    }

    // Month
    if (lower.contains('month')) {
      final monthName = DateFormat('MMMM').format(dt);
      return 'The current month is $monthName.';
    }

    // Full Date query
    final dateFormatted = DateFormat('EEEE, MMMM d, y').format(dt);
    return 'Today is $dateFormatted.';
  }
}
