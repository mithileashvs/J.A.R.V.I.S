import 'package:flutter/material.dart';
import '../theme/jarvis_theme.dart';

/// Renders the iconic Iron Man helmet emblem with gold ring and silhouette.
class IronManHelmetWidget extends StatelessWidget {
  final double size;
  final bool hasRedBackground;
  final bool hasCircularBadge;
  final Color? goldColor;
  final Color? backgroundColor;

  const IronManHelmetWidget({
    super.key,
    this.size = 64,
    this.hasRedBackground = false,
    this.hasCircularBadge = false,
    this.goldColor,
    this.backgroundColor,
  });

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: size,
      height: size,
      child: CustomPaint(
        size: Size(size, size),
        painter: IronManHelmetPainter(
          goldColor: goldColor ?? JarvisColors.gold,
          backgroundColor: backgroundColor ?? (hasRedBackground ? JarvisColors.crimson : Colors.transparent),
          hasRedBackground: hasRedBackground,
          hasCircularBadge: hasCircularBadge,
        ),
      ),
    );
  }
}

class IronManHelmetPainter extends CustomPainter {
  final Color goldColor;
  final Color backgroundColor;
  final bool hasRedBackground;
  final bool hasCircularBadge;

  IronManHelmetPainter({
    required this.goldColor,
    required this.backgroundColor,
    required this.hasRedBackground,
    required this.hasCircularBadge,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final scale = size.width / 120.0;
    Offset s(double x, double y) => Offset(x * scale, y * scale);

    // 1. Background
    if (hasRedBackground) {
      final bgPaint = Paint()
        ..color = backgroundColor
        ..style = PaintingStyle.fill;
      final rect = RRect.fromRectAndRadius(
        Rect.fromLTWH(0, 0, size.width, size.height),
        Radius.circular(size.width * 0.22),
      );
      canvas.drawRRect(rect, bgPaint);
    } else if (hasCircularBadge) {
      final bgPaint = Paint()
        ..color = backgroundColor
        ..style = PaintingStyle.fill;
      canvas.drawCircle(Offset(size.width / 2, size.height / 2), size.width / 2, bgPaint);
    }

    final goldPaint = Paint()
      ..color = goldColor
      ..style = PaintingStyle.fill
      ..isAntiAlias = true;

    final goldStroke = Paint()
      ..color = goldColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2.2 * scale
      ..isAntiAlias = true;

    // 2. Outer Gold Circle
    final center = Offset(60.0 * scale, 60.0 * scale);
    final circleRadius = 45.0 * scale;
    canvas.drawCircle(center, circleRadius, goldStroke);

    // 3. Symmetrical Iron Man Helmet Silhouette
    final helmetPath = Path();
    // Start at top center
    helmetPath.moveTo(s(60, 26).dx, s(60, 26).dy);
    // Right half
    helmetPath.lineTo(s(64, 26).dx, s(64, 26).dy);
    helmetPath.lineTo(s(71, 27).dx, s(71, 27).dy);
    helmetPath.lineTo(s(76, 29).dx, s(76, 29).dy);
    helmetPath.lineTo(s(80, 32).dx, s(80, 32).dy);
    helmetPath.lineTo(s(82, 36).dx, s(82, 36).dy);
    helmetPath.lineTo(s(82, 54).dx, s(82, 54).dy);
    helmetPath.lineTo(s(81, 57).dx, s(81, 57).dy);
    helmetPath.lineTo(s(79, 58).dx, s(79, 58).dy);
    helmetPath.lineTo(s(82, 63).dx, s(82, 63).dy);
    helmetPath.lineTo(s(83, 67).dx, s(83, 67).dy);
    helmetPath.lineTo(s(82, 70).dx, s(82, 70).dy);
    helmetPath.lineTo(s(79, 74).dx, s(79, 74).dy);
    helmetPath.lineTo(s(76, 78).dx, s(76, 78).dy);
    helmetPath.lineTo(s(74, 82).dx, s(74, 82).dy);
    helmetPath.lineTo(s(73, 85).dx, s(73, 85).dy);
    helmetPath.lineTo(s(74, 89).dx, s(74, 89).dy);
    helmetPath.lineTo(s(75, 92).dx, s(75, 92).dy);
    helmetPath.lineTo(s(73, 93).dx, s(73, 93).dy);
    helmetPath.lineTo(s(69, 93).dx, s(69, 93).dy);
    helmetPath.lineTo(s(60, 93).dx, s(60, 93).dy);

    // Left half (mirror)
    helmetPath.lineTo(s(120 - 69, 93).dx, s(120 - 69, 93).dy);
    helmetPath.lineTo(s(120 - 73, 93).dx, s(120 - 73, 93).dy);
    helmetPath.lineTo(s(120 - 75, 92).dx, s(120 - 75, 92).dy);
    helmetPath.lineTo(s(120 - 74, 89).dx, s(120 - 74, 89).dy);
    helmetPath.lineTo(s(120 - 73, 85).dx, s(120 - 73, 85).dy);
    helmetPath.lineTo(s(120 - 74, 82).dx, s(120 - 74, 82).dy);
    helmetPath.lineTo(s(120 - 76, 78).dx, s(120 - 76, 78).dy);
    helmetPath.lineTo(s(120 - 79, 74).dx, s(120 - 79, 74).dy);
    helmetPath.lineTo(s(120 - 82, 70).dx, s(120 - 82, 70).dy);
    helmetPath.lineTo(s(120 - 83, 67).dx, s(120 - 83, 67).dy);
    helmetPath.lineTo(s(120 - 82, 63).dx, s(120 - 82, 63).dy);
    helmetPath.lineTo(s(120 - 79, 58).dx, s(120 - 79, 58).dy);
    helmetPath.lineTo(s(120 - 81, 57).dx, s(120 - 81, 57).dy);
    helmetPath.lineTo(s(120 - 82, 54).dx, s(120 - 82, 54).dy);
    helmetPath.lineTo(s(120 - 82, 36).dx, s(120 - 82, 36).dy);
    helmetPath.lineTo(s(120 - 80, 32).dx, s(120 - 80, 32).dy);
    helmetPath.lineTo(s(120 - 76, 29).dx, s(120 - 76, 29).dy);
    helmetPath.lineTo(s(120 - 71, 27).dx, s(120 - 71, 27).dy);
    helmetPath.lineTo(s(120 - 64, 26).dx, s(120 - 64, 26).dy);
    helmetPath.close();

    canvas.drawPath(helmetPath, goldPaint);

    // 4. Negative Cutouts (Slits, Eyes, Mouth)
    final cutPaint = Paint()
      ..color = (hasRedBackground || hasCircularBadge) ? backgroundColor : JarvisColors.background
      ..style = PaintingStyle.fill
      ..isAntiAlias = true;

    // A. Forehead slit
    final foreheadPath = Path()
      ..addRect(Rect.fromLTWH(s(58.5, 26).dx, s(58.5, 26).dy, 3.0 * scale, 13.0 * scale));
    canvas.drawPath(foreheadPath, cutPaint);

    // B. Eyes (slanted angular eye slits)
    // Right eye
    final rightEyePath = Path()
      ..moveTo(s(64, 58).dx, s(64, 58).dy)
      ..lineTo(s(78, 56.5).dx, s(78, 56.5).dy)
      ..lineTo(s(77.5, 60).dx, s(77.5, 60).dy)
      ..lineTo(s(64.5, 61.5).dx, s(64.5, 61.5).dy)
      ..close();
    canvas.drawPath(rightEyePath, cutPaint);

    // Left eye
    final leftEyePath = Path()
      ..moveTo(s(120 - 64, 58).dx, s(120 - 64, 58).dy)
      ..lineTo(s(120 - 78, 56.5).dx, s(120 - 78, 56.5).dy)
      ..lineTo(s(120 - 77.5, 60).dx, s(120 - 77.5, 60).dy)
      ..lineTo(s(120 - 64.5, 61.5).dx, s(120 - 64.5, 61.5).dy)
      ..close();
    canvas.drawPath(leftEyePath, cutPaint);

    // C. Bridge notch
    final bridgePath = Path()
      ..addRect(Rect.fromLTWH(s(58.5, 54).dx, s(58.5, 54).dy, 3.0 * scale, 10.0 * scale));
    canvas.drawPath(bridgePath, cutPaint);

    // D. Mouth / chin line
    final mouthPath = Path()
      ..addRect(Rect.fromLTWH(s(58.5, 85.5).dx, s(58.5, 85.5).dy, 3.0 * scale, 2.5 * scale))
      ..addRect(Rect.fromLTWH(s(64, 85.5).dx, s(64, 85.5).dy, 9.0 * scale, 2.0 * scale))
      ..addRect(Rect.fromLTWH(s(120 - 73, 85.5).dx, s(120 - 73, 85.5).dy, 9.0 * scale, 2.0 * scale));
    canvas.drawPath(mouthPath, cutPaint);

    // E. Temple slits
    final templePath = Path()
      ..addRect(Rect.fromLTWH(s(78, 42).dx, s(78, 42).dy, 4.0 * scale, 2.0 * scale))
      ..addRect(Rect.fromLTWH(s(120 - 82, 42).dx, s(120 - 82, 42).dy, 4.0 * scale, 2.0 * scale));
    canvas.drawPath(templePath, cutPaint);
  }

  @override
  bool shouldRepaint(covariant IronManHelmetPainter oldDelegate) {
    return oldDelegate.goldColor != goldColor ||
        oldDelegate.backgroundColor != backgroundColor ||
        oldDelegate.hasRedBackground != hasRedBackground ||
        oldDelegate.hasCircularBadge != hasCircularBadge;
  }
}
