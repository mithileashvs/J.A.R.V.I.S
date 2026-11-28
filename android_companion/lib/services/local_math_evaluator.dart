import 'dart:math' as math;

class MathResult {
  final bool isSuccess;
  final double value;
  final String expression;
  final String speechResponse;

  const MathResult({
    required this.isSuccess,
    this.value = 0.0,
    required this.expression,
    required this.speechResponse,
  });
}

class LocalMathEvaluator {
  /// Check if the query is a mathematical question
  static bool isMathQuery(String query) {
    final lower = query.trim().toLowerCase().replaceAll(RegExp(r'[?!.,;]+$'), '').trim();
    if (lower.startsWith('square root') ||
        lower.startsWith('sqrt') ||
        lower.contains('square root of') ||
        lower.contains('percent of') ||
        lower.contains('% of')) {
      return true;
    }
    if (lower.startsWith('calculate') ||
        lower.startsWith('what is') ||
        lower.startsWith("what's") ||
        lower.startsWith('how much is') ||
        lower.startsWith('compute') ||
        lower.startsWith('solve')) {
      final terms = [
        'percent of',
        '% of',
        'times',
        'divided by',
        'plus',
        'minus',
        'multiplied by',
        'square root of',
        'squared',
        'cubed',
        'to the power of',
        '+',
        '-',
        '*',
        '/',
        '^',
      ];
      return terms.any((t) => lower.contains(t));
    }
    // Direct math expressions like "25 * 4", "150 / 3", "12 + 45"
    if (RegExp(r'^\s*[-+]?[0-9]+(?:\.[0-9]+)?\s*[\+\-\*\/\^%]\s*[-+]?[0-9]+').hasMatch(lower)) {
      return true;
    }
    return false;
  }

  /// Evaluate the natural language or raw mathematical expression
  static MathResult evaluate(String query) {
    String expr = query.trim();
    final lower = expr.toLowerCase();

    // 1. Percentage check: "15% of 200" or "calculate 20 percent of 500"
    final percentMatch = RegExp(
      r'(?:what\s+is|calculate|how\s+much\s+is)?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:%|percent)\s+of\s+([0-9]+(?:\.[0-9]+)?)',
      caseSensitive: false,
    ).firstMatch(lower);

    if (percentMatch != null) {
      final p = double.tryParse(percentMatch.group(1)!) ?? 0.0;
      final total = double.tryParse(percentMatch.group(2)!) ?? 0.0;
      final res = (p / 100.0) * total;
      final formatted = _formatNumber(res);
      final pFormatted = _formatNumber(p);
      final totalFormatted = _formatNumber(total);
      return MathResult(
        isSuccess: true,
        value: res,
        expression: '$pFormatted% of $totalFormatted',
        speechResponse: '$pFormatted% of $totalFormatted is $formatted.',
      );
    }

    // 2. Square root: "square root of 144" or "sqrt(144)"
    final sqrtMatch = RegExp(
      r'(?:what\s+is\s+the\s+)?(?:square\s+root\s+of|sqrt)\s+([0-9]+(?:\.[0-9]+)?)',
      caseSensitive: false,
    ).firstMatch(lower);

    if (sqrtMatch != null) {
      final n = double.tryParse(sqrtMatch.group(1)!) ?? 0.0;
      if (n < 0) {
        return const MathResult(
          isSuccess: false,
          expression: 'sqrt(negative)',
          speechResponse: 'Cannot compute real square root of a negative number.',
        );
      }
      final res = math.sqrt(n);
      final formatted = _formatNumber(res);
      final nFormatted = _formatNumber(n);
      return MathResult(
        isSuccess: true,
        value: res,
        expression: 'sqrt($nFormatted)',
        speechResponse: 'The square root of $nFormatted is $formatted.',
      );
    }

    // 3. Normalize natural words to operators
    String clean = lower
        .replaceAll(RegExp(r"^(?:what\s+is|what's|how\s+much\s+is|calculate|compute|solve|eval)\s+"), '')
        .replaceAll('multiplied by', '*')
        .replaceAll('times', '*')
        .replaceAll('x', '*')
        .replaceAll('divided by', '/')
        .replaceAll('over', '/')
        .replaceAll('plus', '+')
        .replaceAll('minus', '-')
        .replaceAll('to the power of', '^')
        .replaceAll('squared', '^ 2')
        .replaceAll('cubed', '^ 3')
        .replaceAll('?', '')
        .trim();

    try {
      final parser = _SimpleExpressionParser(clean);
      final val = parser.parse();
      final formatted = _formatNumber(val);
      return MathResult(
        isSuccess: true,
        value: val,
        expression: clean,
        speechResponse: 'The result is $formatted.',
      );
    } catch (_) {
      return MathResult(
        isSuccess: false,
        expression: clean,
        speechResponse: 'I was unable to evaluate that mathematical expression.',
      );
    }
  }

  static String _formatNumber(double n) {
    if (n.isNaN || n.isInfinite) return n.toString();
    if (n == n.toInt().toDouble()) {
      return n.toInt().toString();
    }
    return n.toStringAsFixed(2).replaceAll(RegExp(r'\.?0+$'), '');
  }
}

/// Recursive descent parser for standard arithmetic
class _SimpleExpressionParser {
  final String text;
  int _pos = 0;

  _SimpleExpressionParser(this.text);

  double parse() {
    final res = _parseExpression();
    _skipWhitespace();
    if (_pos < text.length) {
      throw const FormatException('Unexpected character');
    }
    return res;
  }

  double _parseExpression() {
    double res = _parseTerm();
    while (true) {
      _skipWhitespace();
      if (_pos >= text.length) break;
      final ch = text[_pos];
      if (ch == '+') {
        _pos++;
        res += _parseTerm();
      } else if (ch == '-') {
        _pos++;
        res -= _parseTerm();
      } else {
        break;
      }
    }
    return res;
  }

  double _parseTerm() {
    double res = _parseFactor();
    while (true) {
      _skipWhitespace();
      if (_pos >= text.length) break;
      final ch = text[_pos];
      if (ch == '*') {
        _pos++;
        res *= _parseFactor();
      } else if (ch == '/') {
        _pos++;
        final divisor = _parseFactor();
        if (divisor == 0) throw Exception('Division by zero');
        res /= divisor;
      } else if (ch == '^') {
        _pos++;
        final exp = _parseFactor();
        res = math.pow(res, exp).toDouble();
      } else {
        break;
      }
    }
    return res;
  }

  double _parseFactor() {
    _skipWhitespace();
    if (_pos >= text.length) throw const FormatException('Expected factor');

    if (text[_pos] == '+') {
      _pos++;
      return _parseFactor();
    }
    if (text[_pos] == '-') {
      _pos++;
      return -_parseFactor();
    }
    if (text[_pos] == '(') {
      _pos++;
      final res = _parseExpression();
      _skipWhitespace();
      if (_pos < text.length && text[_pos] == ')') {
        _pos++;
      } else {
        throw const FormatException('Missing closing parenthesis');
      }
      return res;
    }

    final start = _pos;
    while (_pos < text.length && (text[_pos].contains(RegExp(r'[0-9\.]')))) {
      _pos++;
    }
    if (start == _pos) throw const FormatException('Expected number');
    final numStr = text.substring(start, _pos);
    return double.parse(numStr);
  }

  void _skipWhitespace() {
    while (_pos < text.length && text[_pos].trim().isEmpty) {
      _pos++;
    }
  }
}
