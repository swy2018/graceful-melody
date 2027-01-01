import 'package:flutter/material.dart';

/// Scheme A: Henle Urtext Archival Paper & Violin Burgundy Design Tokens.
class UrtextColors {
  UrtextColors._();

  static const Color titleBar = Color(0xFF171A1E);
  static const Color titleBorder = Color(0xFF2A2E35);
  static const Color railBg = Color(0xFF1C1F24);
  static const Color railActiveBg = Color(0xFF2A2F37);
  static const Color railAccentBar = Color(0xFFC95163);
  static const Color railMuted = Color(0xFF9E9B93);

  static const Color shellBg = Color(0xFFEFECE3);
  static const Color panelBg = Color(0xFFF8F6F0);
  static const Color paperBg = Color(0xFFFFFDF8);
  static const Color matBg = Color(0xFFE5E0D4);
  static const Color statusBarBg = Color(0xFFECE8DC);

  static const Color border = Color(0xFFDDD7C9);
  static const Color borderStrong = Color(0xFFC9C1B0);

  static const Color ink = Color(0xFF1C1B18);
  static const Color inkMuted = Color(0xFF5F5A50);
  static const Color inkFaint = Color(0xFF645F55);

  static const Color accent = Color(0xFF7D1D2B);
  static const Color accentHover = Color(0xFF661622);
  static const Color accentSoft = Color(0xFFF3E5E7);
  static const Color accentBorder = Color(0xFFE3C3C8);

  static const Color ok = Color(0xFF2B6B46);
  static const Color okSoft = Color(0xFFE5F1E9);
  static const Color warn = Color(0xFF9A5B13);
  static const Color warnSoft = Color(0xFFFBF3E4);
  static const Color danger = Color(0xFFB3261E);
  static const Color dangerSoft = Color(0xFFFCEBE9);
}

ThemeData buildUrtextTheme() {
  const uiFont = 'NotoSansSC';
  const fontFallback = ['NotoSansSC', 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI'];
  final baseTextTheme = const TextTheme(
    titleMedium: TextStyle(
      fontFamily: uiFont,
      fontFamilyFallback: fontFallback,
      fontSize: 14,
      fontWeight: FontWeight.w700,
      color: UrtextColors.ink,
    ),
    bodyMedium: TextStyle(
      fontFamily: uiFont,
      fontFamilyFallback: fontFallback,
      fontSize: 12.5,
      color: UrtextColors.ink,
      height: 1.4,
    ),
    bodySmall: TextStyle(
      fontFamily: uiFont,
      fontFamilyFallback: fontFallback,
      fontSize: 11.5,
      color: UrtextColors.inkMuted,
      height: 1.4,
    ),
    labelLarge: TextStyle(
      fontFamily: uiFont,
      fontFamilyFallback: fontFallback,
      fontSize: 12.5,
      fontWeight: FontWeight.w500,
      color: UrtextColors.ink,
    ),
    labelMedium: TextStyle(
      fontFamily: uiFont,
      fontFamilyFallback: fontFallback,
      fontSize: 12,
      fontWeight: FontWeight.w500,
      color: UrtextColors.ink,
    ),
    labelSmall: TextStyle(
      fontFamily: uiFont,
      fontFamilyFallback: fontFallback,
      fontSize: 11,
      fontWeight: FontWeight.w500,
      color: UrtextColors.inkFaint,
      letterSpacing: 0.4,
    ),
  ).apply(fontFamily: uiFont, fontFamilyFallback: fontFallback);

  return ThemeData(
    useMaterial3: true,
    brightness: Brightness.light,
    fontFamily: uiFont,
    fontFamilyFallback: fontFallback,
    scaffoldBackgroundColor: UrtextColors.shellBg,
    colorScheme: const ColorScheme.light(
      primary: UrtextColors.accent,
      onPrimary: UrtextColors.paperBg,
      secondary: UrtextColors.ink,
      onSecondary: UrtextColors.paperBg,
      surface: UrtextColors.panelBg,
      onSurface: UrtextColors.ink,
      error: UrtextColors.danger,
      outline: UrtextColors.borderStrong,
    ),
    dividerColor: UrtextColors.border,
    dividerTheme: const DividerThemeData(
      color: UrtextColors.border,
      thickness: 1,
      space: 1,
    ),
    textTheme: baseTextTheme,
    inputDecorationTheme: InputDecorationTheme(
      isDense: true,
      filled: true,
      fillColor: UrtextColors.paperBg,
      contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(4),
        borderSide: const BorderSide(color: UrtextColors.borderStrong),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(4),
        borderSide: const BorderSide(color: UrtextColors.borderStrong),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(4),
        borderSide: const BorderSide(color: UrtextColors.accent, width: 1.4),
      ),
    ),
    elevatedButtonTheme: ElevatedButtonThemeData(
      style: ElevatedButton.styleFrom(
        backgroundColor: UrtextColors.accent,
        foregroundColor: UrtextColors.paperBg,
        elevation: 0,
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(5)),
        textStyle: const TextStyle(
          fontFamily: uiFont,
          fontFamilyFallback: fontFallback,
          fontSize: 12.5,
          fontWeight: FontWeight.w500,
        ),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: UrtextColors.ink,
        backgroundColor: UrtextColors.paperBg,
        side: const BorderSide(color: UrtextColors.borderStrong),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(5)),
        textStyle: const TextStyle(
          fontFamily: uiFont,
          fontFamilyFallback: fontFallback,
          fontSize: 12,
          fontWeight: FontWeight.w500,
        ),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(
        foregroundColor: UrtextColors.accent,
        textStyle: const TextStyle(
          fontFamily: uiFont,
          fontFamilyFallback: fontFallback,
          fontSize: 12,
          fontWeight: FontWeight.w500,
        ),
      ),
    ),
  );
}
