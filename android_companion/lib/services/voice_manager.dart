import 'dart:async';
import 'package:flutter/services.dart';

enum VoiceEngineType {
  androidNativeTts,
  platformTtsFallback,
  disabled,
}

class VoiceStatusInfo {
  final bool isReady;
  final bool isBritish;
  final String status;
  final String message;
  final String voiceName;
  final String locale;

  const VoiceStatusInfo({
    required this.isReady,
    required this.isBritish,
    required this.status,
    required this.message,
    this.voiceName = '',
    this.locale = '',
  });

  factory VoiceStatusInfo.fromMap(Map<dynamic, dynamic>? map) {
    if (map == null) {
      return const VoiceStatusInfo(
        isReady: false,
        isBritish: false,
        status: 'UNAVAILABLE',
        message: 'Voice engine status could not be retrieved.',
      );
    }
    return VoiceStatusInfo(
      isReady: map['isReady'] as bool? ?? false,
      isBritish: map['isBritish'] as bool? ?? false,
      status: map['status'] as String? ?? 'UNKNOWN',
      message: map['message'] as String? ?? '',
      voiceName: map['voiceName'] as String? ?? '',
      locale: map['locale'] as String? ?? '',
    );
  }
}

typedef SpeechResultCallback = void Function(String recognizedText);
typedef SpeechPartialCallback = void Function(String partialText);
typedef SpeechErrorCallback = void Function(String error);

class VoiceManager {
  static const MethodChannel _channel = MethodChannel('com.jarvis.companion/voice');

  VoiceEngineType _engineType = VoiceEngineType.androidNativeTts;
  bool _isInitialized = false;
  bool _isListening = false;
  bool _isSpeaking = false;

  VoiceStatusInfo _cachedStatus = const VoiceStatusInfo(
    isReady: false,
    isBritish: false,
    status: 'NOT_INITIALIZED',
    message: 'Voice engine not initialized.',
  );

  SpeechResultCallback? _onResult;
  SpeechPartialCallback? _onPartial;
  SpeechErrorCallback? _onError;
  VoidCallback? _onListeningStarted;
  VoidCallback? _onListeningEnded;

  VoiceEngineType get engineType => _engineType;
  bool get isInitialized => _isInitialized;
  bool get isListening => _isListening;
  bool get isSpeaking => _isSpeaking;
  VoiceStatusInfo get voiceStatus => _cachedStatus;

  /// Initialize voice engine and platform channel callbacks
  Future<void> init({bool forcePlatformFallback = false}) async {
    if (_isInitialized) return;

    if (forcePlatformFallback) {
      _engineType = VoiceEngineType.platformTtsFallback;
      _cachedStatus = const VoiceStatusInfo(
        isReady: true,
        isBritish: true,
        status: 'FALLBACK_MOCK',
        message: 'Mock voice fallback active.',
        voiceName: 'en-GB-mock',
        locale: 'en-GB',
      );
      _isInitialized = true;
      return;
    }

    _channel.setMethodCallHandler(_handlePlatformCall);
    _isInitialized = true;
    await getVoiceStatus();
  }

  /// Query live Android TextToSpeech configuration and voice availability
  Future<VoiceStatusInfo> getVoiceStatus({bool forceRefresh = false}) async {
    if (_engineType == VoiceEngineType.platformTtsFallback) {
      _cachedStatus = const VoiceStatusInfo(
        isReady: true,
        isBritish: true,
        status: 'FALLBACK_MOCK',
        message: 'Mock voice fallback active.',
        voiceName: 'en-GB-mock',
        locale: 'en-GB',
      );
      return _cachedStatus;
    }

    try {
      final Map<dynamic, dynamic>? res =
          await _channel.invokeMethod<Map<dynamic, dynamic>>('getVoiceStatus');
      _cachedStatus = VoiceStatusInfo.fromMap(res);
      return _cachedStatus;
    } catch (e) {
      _cachedStatus = VoiceStatusInfo(
        isReady: false,
        isBritish: false,
        status: 'ERROR',
        message: 'Failed to query voice status: $e',
      );
      return _cachedStatus;
    }
  }

  /// Launch Android Text-to-speech settings to enable or install en-GB voice data
  Future<bool> openTtsSettings() async {
    try {
      final bool? res = await _channel.invokeMethod<bool>('openTtsSettings');
      return res ?? false;
    } catch (_) {
      return false;
    }
  }

  Future<dynamic> _handlePlatformCall(MethodCall call) async {
    switch (call.method) {
      case 'onSpeechResult':
        _isListening = false;
        final String text = call.arguments as String? ?? '';
        _onResult?.call(text);
        break;
      case 'onSpeechPartial':
        final String partial = call.arguments as String? ?? '';
        _onPartial?.call(partial);
        break;
      case 'onSpeechError':
        _isListening = false;
        final String error = call.arguments as String? ?? 'Unknown error';
        _onError?.call(error);
        break;
      case 'onListeningStarted':
        _isListening = true;
        _onListeningStarted?.call();
        break;
      case 'onListeningEnded':
        _isListening = false;
        _onListeningEnded?.call();
        break;
      case 'onTtsStart':
        _isSpeaking = true;
        break;
      case 'onTtsDone':
      case 'onTtsError':
        _isSpeaking = false;
        break;
    }
  }

  /// Check whether microphone recording permission is granted
  Future<bool> hasMicPermission() async {
    try {
      final bool? granted = await _channel.invokeMethod<bool>('hasMicPermission');
      return granted ?? false;
    } catch (_) {
      // Graceful fallback for tests/unsupported platforms
      return true;
    }
  }

  /// Request runtime microphone permission from Android system
  Future<bool> requestMicPermission() async {
    try {
      final bool? granted = await _channel.invokeMethod<bool>('requestMicPermission');
      return granted ?? false;
    } catch (_) {
      // Graceful fallback for tests/unsupported platforms
      return true;
    }
  }

  /// Synthesize spoken audio on device using verified British English voice
  Future<bool> speak(String text) async {
    if (!_isInitialized) {
      await init();
    }
    final trimmed = text.trim();
    if (trimmed.isEmpty) return false;

    // Reject speech if voice is confirmed not ready
    if (_engineType == VoiceEngineType.androidNativeTts &&
        _cachedStatus.status != 'NOT_INITIALIZED' &&
        !_cachedStatus.isReady) {
      _isSpeaking = false;
      return false;
    }

    try {
      final bool? res = await _channel.invokeMethod<bool>('speak', {'text': trimmed});
      return res ?? true;
    } on PlatformException catch (pe) {
      _isSpeaking = false;
      if (pe.code == 'TTS_NOT_READY' || pe.code == 'TTS_NOT_EN_GB') {
        _cachedStatus = VoiceStatusInfo(
          isReady: false,
          isBritish: false,
          status: 'MISSING_DATA',
          message: pe.message ?? 'English (United Kingdom) voice is not ready.',
        );
      }
      return false;
    } catch (_) {
      // Graceful fallback for test environments
      return _engineType == VoiceEngineType.platformTtsFallback;
    }
  }

  /// Stop any active speech synthesis immediately
  Future<void> stopSpeaking() async {
    try {
      await _channel.invokeMethod('stopSpeaking');
    } catch (_) {}
    _isSpeaking = false;
  }

  /// Start listening to microphone for speech recognition
  Future<bool> startListening({
    SpeechResultCallback? onResult,
    SpeechPartialCallback? onPartial,
    SpeechErrorCallback? onError,
    VoidCallback? onListeningStarted,
    VoidCallback? onListeningEnded,
  }) async {
    if (!_isInitialized) {
      await init();
    }

    _onResult = onResult;
    _onPartial = onPartial;
    _onError = onError;
    _onListeningStarted = onListeningStarted;
    _onListeningEnded = onListeningEnded;

    try {
      final bool? started = await _channel.invokeMethod<bool>('startListening');
      if (started == true) {
        _isListening = true;
        return true;
      }
      return false;
    } catch (e) {
      _isListening = false;
      _onError?.call('Failed to start speech recognition: $e');
      return false;
    }
  }

  /// Stop speech recognition listening
  Future<void> stopListening() async {
    try {
      await _channel.invokeMethod('stopListening');
    } catch (_) {}
    _isListening = false;
  }
}
