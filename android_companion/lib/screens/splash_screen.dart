import 'dart:async';
import 'package:flutter/material.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';
import '../widgets/iron_man_helmet.dart';

/// Screen 1 — Splash Screen
/// Matches the left-side portrait phone in the reference image.
class SplashScreen extends StatefulWidget {
  final VoidCallback onInitializationComplete;

  const SplashScreen({
    super.key,
    required this.onInitializationComplete,
  });

  @override
  State<SplashScreen> createState() => _SplashScreenState();
}

class _SplashScreenState extends State<SplashScreen> {
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    // Responsive startup delay
    _timer = Timer(const Duration(milliseconds: 900), () {
      if (mounted) {
        widget.onInitializationComplete();
      }
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: JarvisColors.background,
      body: CircuitBackground(
        child: GestureDetector(
          onTap: widget.onInitializationComplete,
          behavior: HitTestBehavior.opaque,
          child: SafeArea(
            child: Center(
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  const Spacer(flex: 3),
                  // Centered Circular Gold Emblem with Helmet Graphic
                  const IronManHelmetWidget(
                    size: 132,
                    goldColor: JarvisColors.gold,
                  ),
                  const SizedBox(height: 32),
                  // Uppercase Gold Title with Letter Spacing
                  const Text(
                    'J . A . R . V . I . S .',
                    style: TextStyle(
                      color: JarvisColors.goldLight,
                      fontSize: 26,
                      fontWeight: FontWeight.bold,
                      letterSpacing: 5.5,
                    ),
                  ),
                  const SizedBox(height: 8),
                  // Subtitle
                  const Text(
                    'YOUR PERSONAL ASSISTANT',
                    style: TextStyle(
                      color: JarvisColors.gold,
                      fontSize: 10.5,
                      fontWeight: FontWeight.w600,
                      letterSpacing: 2.8,
                    ),
                  ),
                  const Spacer(flex: 3),
                  // Gold Horizontal Indicator Near Bottom
                  Container(
                    width: 56,
                    height: 4,
                    decoration: BoxDecoration(
                      color: JarvisColors.gold,
                      borderRadius: BorderRadius.circular(2),
                    ),
                  ),
                  const SizedBox(height: 18),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
