import 'package:flutter/material.dart';

/// Renders subtle dark red and metallic gold HUD circuit line decorations
/// across the screen margins and corners, exactly matching the reference aesthetic.
class CircuitBackground extends StatelessWidget {
  final Widget child;
  final bool showHUDDetails;

  const CircuitBackground({
    super.key,
    required this.child,
    this.showHUDDetails = true,
  });

  @override
  Widget build(BuildContext context) {
    return Stack(
      children: [
        if (showHUDDetails)
          Positioned.fill(
            child: CustomPaint(
              painter: CircuitBackgroundPainter(),
            ),
          ),
        child,
      ],
    );
  }
}

class CircuitBackgroundPainter extends CustomPainter {
  @override
  void paint(Canvas canvas, Size size) {
    final redCircuit = Paint()
      ..color = const Color(0x30A90D17)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.0
      ..isAntiAlias = true;

    final goldAccent = Paint()
      ..color = const Color(0x22D6A83F)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.0
      ..isAntiAlias = true;

    final w = size.width;
    final h = size.height;
    const pad = 12.0;

    // ── 1. Top HUD Brackets ──────────────────────────────────
    // Top-left chamfered bracket
    final tlPath = Path()
      ..moveTo(pad, pad + 36)
      ..lineTo(pad, pad + 14)
      ..lineTo(pad + 14, pad)
      ..lineTo(pad + 60, pad)
      ..lineTo(pad + 72, pad + 12);
    canvas.drawPath(tlPath, redCircuit);

    // Top-right chamfered bracket
    final trPath = Path()
      ..moveTo(w - pad, pad + 36)
      ..lineTo(w - pad, pad + 14)
      ..lineTo(w - pad - 14, pad)
      ..lineTo(w - pad - 60, pad)
      ..lineTo(w - pad - 72, pad + 12);
    canvas.drawPath(trPath, redCircuit);

    // ── 2. Mid Flank Circuit Traces ──────────────────────────
    // Left mid circuit
    final leftMid = Path()
      ..moveTo(pad, h * 0.32)
      ..lineTo(pad + 10, h * 0.34)
      ..lineTo(pad + 10, h * 0.44)
      ..lineTo(pad, h * 0.46);
    canvas.drawPath(leftMid, redCircuit);

    // Right mid circuit
    final rightMid = Path()
      ..moveTo(w - pad, h * 0.32)
      ..lineTo(w - pad - 10, h * 0.34)
      ..lineTo(w - pad - 10, h * 0.44)
      ..lineTo(w - pad, h * 0.46);
    canvas.drawPath(rightMid, redCircuit);

    // ── 3. Bottom HUD Brackets ───────────────────────────────
    // Bottom-left bracket
    final blPath = Path()
      ..moveTo(pad, h - pad - 36)
      ..lineTo(pad, h - pad - 14)
      ..lineTo(pad + 14, h - pad)
      ..lineTo(pad + 50, h - pad);
    canvas.drawPath(blPath, redCircuit);

    // Bottom-right bracket
    final brPath = Path()
      ..moveTo(w - pad, h - pad - 36)
      ..lineTo(w - pad, h - pad - 14)
      ..lineTo(w - pad - 14, h - pad)
      ..lineTo(w - pad - 50, h - pad);
    canvas.drawPath(brPath, redCircuit);

    // Subtle gold corner accent notches
    canvas.drawLine(Offset(pad + 4, pad + 4), Offset(pad + 14, pad + 4), goldAccent);
    canvas.drawLine(Offset(w - pad - 14, pad + 4), Offset(w - pad - 4, pad + 4), goldAccent);
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}
