import 'package:flutter_test/flutter_test.dart';
import 'package:jarvis_companion/services/local_datetime_service.dart';

void main() {
  group('LocalDateTimeService Tests', () {
    test('isDateTimeQuery identifies time and date queries', () {
      expect(LocalDateTimeService.isDateTimeQuery('what time is it'), isTrue);
      expect(LocalDateTimeService.isDateTimeQuery("what's the time"), isTrue);
      expect(LocalDateTimeService.isDateTimeQuery("today's date"), isTrue);
      expect(LocalDateTimeService.isDateTimeQuery('what day of the week is it'), isTrue);
      expect(LocalDateTimeService.isDateTimeQuery('what year is it'), isTrue);
      expect(LocalDateTimeService.isDateTimeQuery('open camera'), isFalse);
    });

    test('formatDateTimeResponse provides accurate time formatting', () {
      final fixed = DateTime(2026, 10, 24, 15, 30); // 3:30 PM
      final res = LocalDateTimeService.formatDateTimeResponse('what time is it', now: fixed);
      expect(res, contains('3:30 PM'));
      expect(res, isNotEmpty);
    });

    test('formatDateTimeResponse provides accurate date formatting', () {
      final fixed = DateTime(2026, 10, 24); // Saturday, October 24, 2026
      final res = LocalDateTimeService.formatDateTimeResponse("what's today's date", now: fixed);
      expect(res, contains('Saturday, October 24, 2026'));

      final dayRes = LocalDateTimeService.formatDateTimeResponse('what day is today', now: fixed);
      expect(dayRes, contains('Saturday'));

      final yrRes = LocalDateTimeService.formatDateTimeResponse('what year is it', now: fixed);
      expect(yrRes, contains('2026'));
    });
  });
}
