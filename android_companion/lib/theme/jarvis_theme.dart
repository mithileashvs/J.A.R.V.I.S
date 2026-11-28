import 'package:flutter/material.dart';

/// Centralized Iron Man-inspired J.A.R.V.I.S. theme and color palette.
/// Matches the reference visual specification exactly.
class JarvisColors {
  // Backgrounds (Nearly black & dark charcoal)
  static const Color background = Color(0xFF070605);
  static const Color surface = Color(0xFF100B08);
  static const Color surfaceCard = Color(0xFF100B08);
  static const Color surfaceElevated = Color(0xFF17100C);
  static const Color surfaceDrawer = Color(0xFF0A0705);

  // Gold Accents (Metallic & Warm Gold)
  static const Color gold = Color(0xFFD6A83F);
  static const Color goldLight = Color(0xFFFFE39A);
  static const Color goldMuted = Color(0xFFA88934);
  static const Color goldBorder = Color(0x55D6A83F);
  static const Color goldBorderSolid = Color(0xFFD6A83F);

  // Crimson / Metallic Red Accents (Restrained Iron Man Red)
  static const Color red = Color(0xFFFF1725);
  static const Color redDeep = Color(0xFFA90D17);
  static const Color crimson = Color(0xFFA90D17);
  static const Color crimsonDark = Color(0xFF6B1015);
  static const Color crimsonLight = Color(0xFFFF1725);
  static const Color crimsonBubble = Color(0xFF75151B);
  static const Color crimsonBorder = Color(0xFFA90D17);
  static const Color redBorder = Color(0x88FF1725);

  // Status Indicators
  static const Color success = Color(0xFF00D889);
  static const Color green = Color(0xFF00D889);
  static const Color greenBg = Color(0x2600D889);
  static const Color danger = Color(0xFFFF3038);
  static const Color orange = Color(0xFFD29922);
  static const Color orangeBg = Color(0x26D29922);

  // Text Colors
  static const Color textPrimary = Color(0xFFF5F0E6);
  static const Color textWhite = Color(0xFFF5F0E6);
  static const Color textSecondary = Color(0xFFB7AEA2);
  static const Color textMuted = Color(0xFF8A8278);
  static const Color textGold = Color(0xFFD6A83F);
}

class JarvisTheme {
  static ThemeData get darkTheme {
    return ThemeData(
      brightness: Brightness.dark,
      scaffoldBackgroundColor: JarvisColors.background,
      primaryColor: JarvisColors.gold,
      colorScheme: const ColorScheme.dark(
        primary: JarvisColors.gold,
        secondary: JarvisColors.red,
        surface: JarvisColors.surface,
        error: JarvisColors.danger,
      ),
      appBarTheme: const AppBarTheme(
        backgroundColor: JarvisColors.background,
        elevation: 0,
        centerTitle: true,
        iconTheme: IconThemeData(color: JarvisColors.gold, size: 20),
        titleTextStyle: TextStyle(
          color: JarvisColors.gold,
          fontSize: 16,
          fontWeight: FontWeight.bold,
          letterSpacing: 2.5,
        ),
      ),
      cardTheme: CardThemeData(
        color: JarvisColors.surfaceCard,
        elevation: 0,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(14),
          side: const BorderSide(color: JarvisColors.goldBorder, width: 1.0),
        ),
      ),
      iconTheme: const IconThemeData(
        color: JarvisColors.gold,
        size: 22,
      ),
      dividerColor: const Color(0x33D6A83F),
      textTheme: const TextTheme(
        headlineSmall: TextStyle(
          color: JarvisColors.gold,
          fontWeight: FontWeight.bold,
          letterSpacing: 3.5,
        ),
        titleMedium: TextStyle(
          color: JarvisColors.textWhite,
          fontWeight: FontWeight.w600,
        ),
        bodyMedium: TextStyle(
          color: JarvisColors.textWhite,
          fontSize: 14,
          height: 1.4,
        ),
        bodySmall: TextStyle(
          color: JarvisColors.textSecondary,
          fontSize: 12,
        ),
      ),
    );
  }
}
