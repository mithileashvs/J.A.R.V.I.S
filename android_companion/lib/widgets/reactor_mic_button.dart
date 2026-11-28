import 'dart:math' as math;
import 'package:flutter/material.dart';
import '../theme/jarvis_theme.dart';

/// Arc Reactor-style circular HUD microphone button with segmented gold & red ring,
/// matching Screen 2 of the visual reference image.
class ReactorMicButton extends StatefulWidget {
  final bool isListening;
  final VoidCallback onPressed;
  final double size;

  const ReactorMicButton({
    super.key,
    required this.isListening,
    required this.onPressed,
    this.size = 156,
  });

  @override
  State<ReactorMicButton> createState() => _ReactorMicButtonState();
}

class _ReactorMicButtonState extends State<ReactorMicButton>
    with SingleTickerProviderStateMixin {
  late AnimationController _animCtrl;

  @override
  void initState() {
    super.initState();
    _animCtrl = AnimationController(
      vsync: this,
      duration: const Duration(seconds: 4),
    );
    if (widget.isListening) {
      _animCtrl.repeat();
    }
  }

  @override
  void didUpdateWidget(covariant ReactorMicButton oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.isListening && !oldWidget.isListening) {
      _animCtrl.repeat();
    } else if (!widget.isListening && oldWidget.isListening) {
      _animCtrl.stop();
      _animCtrl.reset();
    }
  }

  @override
  void dispose() {
    _animCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: widget.onPressed,
      child: AnimatedBuilder(
        animation: _animCtrl,
        builder: (context, child) {
          return SizedBox(
            width: widget.size,
            height: widget.size,
            child: Stack(
              alignment: Alignment.center,
              children: [
                // Outer Reactor HUD Painter with Red Brackets & Concentric Segmented Rings
                CustomPaint(
                  size: Size(widget.size, widget.size),
                  painter: ReactorRingPainter(
                    rotation: _animCtrl.value * 2 * math.pi,
                    isListening: widget.isListening,
                  ),
                ),
                // Center Warm Gold Disc with Centered Black Microphone Icon
                Container(
                  width: widget.size * 0.48,
                  height: widget.size * 0.48,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    gradient: const RadialGradient(
                      colors: [
                        JarvisColors.goldLight,
                        JarvisColors.gold,
                      ],
                      center: Alignment(-0.15, -0.15),
                      radius: 0.85,
                    ),
                    boxShadow: [
                      BoxShadow(
                        color: widget.isListening
                            ? JarvisColors.red.withValues(alpha: 0.5)
                            : JarvisColors.gold.withValues(alpha: 0.25),
                        blurRadius: widget.isListening ? 14 : 8,
                        spreadRadius: widget.isListening ? 2 : 0,
                      ),
                    ],
                  ),
                  child: Center(
                    child: Icon(
                      widget.isListening ? Icons.graphic_eq : Icons.mic,
                      color: Colors.black,
                      size: widget.size * 0.22,
                    ),
                  ),
                ),
              ],
            ),
          );
        },
      ),
    );
  }
}

class ReactorRingPainter extends CustomPainter {
  final double rotation;
  final bool isListening;

  ReactorRingPainter({
    required this.rotation,
    required this.isListening,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final radius = size.width / 2;

    // ── 0. Outer Red Corner Brackets (HUD Flanking Accents) ────────
    final redBracketPaint = Paint()
      ..color = isListening ? JarvisColors.red : JarvisColors.redDeep
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2.0
      ..isAntiAlias = true;

    // 4 outer bracket arcs
    const bracketSweep = math.pi * 0.22;
    for (int i = 0; i < 4; i++) {
      final startAngle = (i * math.pi / 2) + (math.pi / 4) - (bracketSweep / 2);
      canvas.drawArc(
        Rect.fromCircle(center: center, radius: radius - 3),
        startAngle,
        bracketSweep,
        false,
        redBracketPaint,
      );
    }

    // ── 1. Background Dark Track ──────────────────────────────────
    final bgPaint = Paint()
      ..color = const Color(0xFF100B08)
      ..style = PaintingStyle.fill;
    canvas.drawCircle(center, radius * 0.88, bgPaint);

    // ── 2. Concentric Gold Boundary Rings ─────────────────────────
    final thinGold = Paint()
      ..color = JarvisColors.gold
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.2
      ..isAntiAlias = true;

    // Outer gold boundary ring
    canvas.drawCircle(center, radius * 0.88, thinGold);
    // Inner gold boundary ring
    canvas.drawCircle(center, radius * 0.60, thinGold);

    // ── 3. Segmented Ring Arcs (Crimson & Gold HUD Style) ──────────
    final arcPaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round
      ..isAntiAlias = true;

    const numSegments = 6;
    const sweep = (2 * math.pi / numSegments) * 0.65;
    final startOffset = rotation;

    for (int i = 0; i < numSegments; i++) {
      final segStart = startOffset + i * (2 * math.pi / numSegments);
      final isCrimson = i % 2 == 1 || isListening;
      arcPaint.color = isCrimson
          ? (isListening ? JarvisColors.red : JarvisColors.crimson)
          : JarvisColors.gold;
      arcPaint.strokeWidth = isCrimson ? 4.0 : 3.0;

      canvas.drawArc(
        Rect.fromCircle(center: center, radius: radius * 0.74),
        segStart,
        sweep,
        false,
        arcPaint,
      );

      // Gold ticks between segments
      final tickAngle = segStart + sweep + 0.12;
      final p1 = Offset(
        center.dx + (radius * 0.64) * math.cos(tickAngle),
        center.dy + (radius * 0.64) * math.sin(tickAngle),
      );
      final p2 = Offset(
        center.dx + (radius * 0.84) * math.cos(tickAngle),
        center.dy + (radius * 0.84) * math.sin(tickAngle),
      );
      canvas.drawLine(p1, p2, thinGold);
    }
  }

  @override
  bool shouldRepaint(covariant ReactorRingPainter oldDelegate) {
    return oldDelegate.rotation != rotation || oldDelegate.isListening != isListening;
  }
}
