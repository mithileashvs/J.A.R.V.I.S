# Flutter ProGuard and R8 Rules for J.A.R.V.I.S. Companion

# Flutter engine and plugins
-keep class io.flutter.app.** { *; }
-keep class io.flutter.plugin.** { *; }
-keep class io.flutter.util.** { *; }
-keep class io.flutter.view.** { *; }
-keep class io.flutter.** { *; }
-keep class io.flutter.plugins.** { *; }

# Flutter Play Store Split Core (optional deferred components, suppress missing warnings)
-dontwarn com.google.android.play.core.**

# SharedPreferences Pigeon & JNI Keep Rules
# Prevents R8 from stripping or obfuscating SharedPreferencesApiRegistrar and its methods
-keep class io.flutter.plugins.sharedpreferences.** { *; }
-keepclassmembers class io.flutter.plugins.sharedpreferences.** { *; }

# Kotlin Coroutines and reflection classes needed by package:jni and Pigeon JNI
-keep class kotlin.Unit { *; }
-keep class kotlin.Result { *; }
-keep class kotlin.Result$Failure { *; }
-keep class kotlin.coroutines.Continuation { *; }
-keep class kotlin.coroutines.intrinsics.CoroutineSingletons { *; }
-keep class kotlin.coroutines.intrinsics.IntrinsicsKt { *; }
-keepclassmembers class kotlin.coroutines.Continuation { *; }

# Application native classes
-keep class com.jarvis.companion.jarvis_companion.** { *; }
-keepclassmembers class com.jarvis.companion.jarvis_companion.** { *; }
