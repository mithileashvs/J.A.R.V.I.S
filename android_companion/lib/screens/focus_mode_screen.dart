import 'dart:async';
import 'package:flutter/material.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';

class FocusModeScreen extends StatefulWidget {
  const FocusModeScreen({super.key});

  @override
  State<FocusModeScreen> createState() => _FocusModeScreenState();
}

class _FocusModeScreenState extends State<FocusModeScreen> {
  int _focusMinutes = 25;
  int _secondsRemaining = 25 * 60;
  bool _isRunning = false;
  bool _isBreak = false;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _secondsRemaining = _focusMinutes * 60;
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  void _startTimer() {
    _timer?.cancel();
    setState(() => _isRunning = true);
    _timer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (_secondsRemaining > 0) {
        setState(() => _secondsRemaining--);
      } else {
        _timer?.cancel();
        setState(() {
          _isRunning = false;
          _isBreak = !_isBreak;
          _secondsRemaining = _isBreak ? 5 * 60 : _focusMinutes * 60;
        });
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(_isBreak ? 'Focus session completed! Time for a 5-minute break.' : 'Break completed. Ready for another focus session.'),
            backgroundColor: JarvisColors.surfaceElevated,
          ),
        );
      }
    });
  }

  void _pauseTimer() {
    _timer?.cancel();
    setState(() => _isRunning = false);
  }

  void _resetTimer([int? minutes]) {
    _timer?.cancel();
    final mins = minutes ?? _focusMinutes;
    setState(() {
      _focusMinutes = mins;
      _isRunning = false;
      _isBreak = false;
      _secondsRemaining = mins * 60;
    });
  }

  String _formatTime(int totalSeconds) {
    final m = (totalSeconds ~/ 60).toString().padLeft(2, '0');
    final s = (totalSeconds % 60).toString().padLeft(2, '0');
    return '$m:$s';
  }

  @override
  Widget build(BuildContext context) {
    final totalSec = _isBreak ? 5 * 60 : _focusMinutes * 60;
    final progress = totalSec > 0 ? (_secondsRemaining / totalSec).clamp(0.0, 1.0) : 0.0;

    return Scaffold(
      backgroundColor: JarvisColors.background,
      appBar: AppBar(
        backgroundColor: JarvisColors.background,
        elevation: 0,
        leading: IconButton(
          icon: const Icon(Icons.arrow_back_ios_new, color: JarvisColors.gold, size: 18),
          onPressed: () => Navigator.of(context).pop(),
        ),
        title: const Text(
          'Focus Mode',
          style: TextStyle(
            color: JarvisColors.goldLight,
            fontSize: 16,
            fontWeight: FontWeight.bold,
            letterSpacing: 2.0,
          ),
        ),
      ),
      body: CircuitBackground(
        showHUDDetails: true,
        child: SafeArea(
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 16),
            child: Column(
              children: [
                Text(
                  _isBreak ? 'BREAK TIME' : 'DEEP WORK FOCUS',
                  style: TextStyle(
                    color: _isBreak ? JarvisColors.green : JarvisColors.gold,
                    fontSize: 14,
                    fontWeight: FontWeight.bold,
                    letterSpacing: 1.5,
                  ),
                ),
                const SizedBox(height: 30),
                // Circular HUD Timer
                Center(
                  child: Stack(
                    alignment: Alignment.center,
                    children: [
                      SizedBox(
                        width: 220,
                        height: 220,
                        child: CircularProgressIndicator(
                          value: progress,
                          strokeWidth: 8,
                          backgroundColor: JarvisColors.surfaceElevated,
                          valueColor: AlwaysStoppedAnimation<Color>(
                            _isBreak ? JarvisColors.green : JarvisColors.red,
                          ),
                        ),
                      ),
                      Container(
                        width: 190,
                        height: 190,
                        decoration: BoxDecoration(
                          color: JarvisColors.surfaceCard,
                          shape: BoxShape.circle,
                          border: Border.all(color: JarvisColors.goldBorder, width: 1.5),
                        ),
                        child: Column(
                          mainAxisAlignment: MainAxisAlignment.center,
                          children: [
                            Text(
                              _formatTime(_secondsRemaining),
                              style: const TextStyle(
                                color: JarvisColors.textWhite,
                                fontSize: 44,
                                fontWeight: FontWeight.bold,
                                letterSpacing: 2.0,
                                fontFamily: 'monospace',
                              ),
                            ),
                            const SizedBox(height: 4),
                            Text(
                              _isRunning ? 'RUNNING' : 'PAUSED',
                              style: TextStyle(
                                color: _isRunning ? JarvisColors.gold : JarvisColors.textMuted,
                                fontSize: 11,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 36),
                // Preset Duration Chips
                Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [25, 45, 60].map((m) {
                    final isSel = _focusMinutes == m && !_isBreak;
                    return GestureDetector(
                      onTap: _isRunning ? null : () => _resetTimer(m),
                      child: Container(
                        margin: const EdgeInsets.symmetric(horizontal: 6),
                        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
                        decoration: BoxDecoration(
                          color: isSel ? JarvisColors.crimson : JarvisColors.surfaceCard,
                          borderRadius: BorderRadius.circular(16),
                          border: Border.all(color: isSel ? JarvisColors.red : JarvisColors.goldBorder),
                        ),
                        child: Text(
                          '$m mins',
                          style: TextStyle(
                            color: isSel ? Colors.white : JarvisColors.textMuted,
                            fontSize: 12,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                      ),
                    );
                  }).toList(),
                ),
                const Spacer(),
                // Control Buttons
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                  children: [
                    OutlinedButton(
                      style: OutlinedButton.styleFrom(
                        side: const BorderSide(color: JarvisColors.goldBorder),
                        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                        padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 14),
                      ),
                      onPressed: () => _resetTimer(),
                      child: const Text('Reset', style: TextStyle(color: JarvisColors.gold)),
                    ),
                    ElevatedButton(
                      style: ElevatedButton.styleFrom(
                        backgroundColor: _isRunning ? JarvisColors.crimsonDark : JarvisColors.crimson,
                        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                        padding: const EdgeInsets.symmetric(horizontal: 36, vertical: 14),
                      ),
                      onPressed: _isRunning ? _pauseTimer : _startTimer,
                      child: Text(
                        _isRunning ? 'Pause' : 'Start Focus',
                        style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 20),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
