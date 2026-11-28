import 'package:flutter_test/flutter_test.dart';
import 'package:jarvis_companion/services/local_math_evaluator.dart';

void main() {
  group('LocalMathEvaluator Tests', () {
    test('isMathQuery identifies arithmetic and word questions', () {
      expect(LocalMathEvaluator.isMathQuery('what is 25 + 15'), isTrue);
      expect(LocalMathEvaluator.isMathQuery('calculate 20 percent of 80'), isTrue);
      expect(LocalMathEvaluator.isMathQuery('compute 144 / 12'), isTrue);
      expect(LocalMathEvaluator.isMathQuery('square root of 81'), isTrue);
      expect(LocalMathEvaluator.isMathQuery('50 * 2'), isTrue);
      expect(LocalMathEvaluator.isMathQuery('what time is it'), isFalse);
      expect(LocalMathEvaluator.isMathQuery('how are you today'), isFalse);
    });

    test('Addition, subtraction, multiplication, division', () {
      final r1 = LocalMathEvaluator.evaluate('what is 12 + 18');
      expect(r1.isSuccess, isTrue);
      expect(r1.value, 30.0);
      expect(r1.speechResponse, contains('30'));

      final r2 = LocalMathEvaluator.evaluate('calculate 100 - 45');
      expect(r2.isSuccess, isTrue);
      expect(r2.value, 55.0);

      final r3 = LocalMathEvaluator.evaluate('25 times 4');
      expect(r3.isSuccess, isTrue);
      expect(r3.value, 100.0);

      final r4 = LocalMathEvaluator.evaluate('144 divided by 12');
      expect(r4.isSuccess, isTrue);
      expect(r4.value, 12.0);
    });

    test('Percentage calculations', () {
      final p1 = LocalMathEvaluator.evaluate('what is 15 percent of 200');
      expect(p1.isSuccess, isTrue);
      expect(p1.value, 30.0);
      expect(p1.speechResponse, contains('15% of 200 is 30'));

      final p2 = LocalMathEvaluator.evaluate('calculate 50% of 120');
      expect(p2.isSuccess, isTrue);
      expect(p2.value, 60.0);
    });

    test('Square root and power calculations', () {
      final s1 = LocalMathEvaluator.evaluate('square root of 144');
      expect(s1.isSuccess, isTrue);
      expect(s1.value, 12.0);

      final pow1 = LocalMathEvaluator.evaluate('2 to the power of 8');
      expect(pow1.isSuccess, isTrue);
      expect(pow1.value, 256.0);
    });

    test('Division by zero handling', () {
      final divZero = LocalMathEvaluator.evaluate('10 / 0');
      expect(divZero.isSuccess, isFalse);
      expect(divZero.speechResponse, contains('unable to evaluate'));
    });
  });
}
