import 'package:flutter_test/flutter_test.dart';
import 'package:flutter/services.dart';
import 'package:jarvis_companion/services/voice_manager.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('VoiceManager Tests', () {
    late VoiceManager voiceManager;
    final List<MethodCall> methodCalls = [];

    setUp(() {
      methodCalls.clear();
      voiceManager = VoiceManager();

      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(
        const MethodChannel('com.jarvis.companion/voice'),
        (MethodCall call) async {
          methodCalls.add(call);
          switch (call.method) {
            case 'hasMicPermission':
              return true;
            case 'requestMicPermission':
              return true;
            case 'speak':
              return true;
            case 'stopSpeaking':
              return true;
            case 'startListening':
              return true;
            case 'stopListening':
              return true;
            case 'isListening':
              return false;
            case 'getVoiceStatus':
              return {
                'isReady': true,
                'isBritish': true,
                'status': 'READY',
                'message': 'Ready: en-gb-x-rjs-local',
                'voiceName': 'en-gb-x-rjs-local',
                'locale': 'en-GB',
              };
            case 'openTtsSettings':
              return true;
            default:
              return null;
          }
        },
      );
    });

    tearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(
        const MethodChannel('com.jarvis.companion/voice'),
        null,
      );
    });

    test('Initializes with androidNativeTts by default and queries voice status', () async {
      await voiceManager.init();
      expect(voiceManager.isInitialized, isTrue);
      expect(voiceManager.engineType, equals(VoiceEngineType.androidNativeTts));
      expect(voiceManager.voiceStatus.isReady, isTrue);
      expect(voiceManager.voiceStatus.isBritish, isTrue);
      expect(voiceManager.voiceStatus.locale, 'en-GB');
    });

    test('Force platform fallback initializes correctly', () async {
      await voiceManager.init(forcePlatformFallback: true);
      expect(voiceManager.isInitialized, isTrue);
      expect(voiceManager.engineType, equals(VoiceEngineType.platformTtsFallback));
      expect(voiceManager.voiceStatus.isReady, isTrue);
      expect(voiceManager.voiceStatus.isBritish, isTrue);
    });

    test('Selecting an available en-GB voice reports ready and British', () async {
      await voiceManager.init();
      final status = await voiceManager.getVoiceStatus();
      expect(status.isReady, isTrue);
      expect(status.isBritish, isTrue);
      expect(status.voiceName, 'en-gb-x-rjs-local');
      expect(status.locale, 'en-GB');
    });

    test('Rejecting a voice from another locale as an automatic fallback', () async {
      // Simulate native layer rejecting speech because installed voice is foreign (e.g. Hindi/Spanish)
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(
        const MethodChannel('com.jarvis.companion/voice'),
        (MethodCall call) async {
          if (call.method == 'getVoiceStatus') {
            return {
              'isReady': false,
              'isBritish': false,
              'status': 'NO_EN_GB_VOICE',
              'message': 'No English (United Kingdom) voice installed. Native engine defaulted to hi-IN.',
              'voiceName': 'hi-in-x-cfc-local',
              'locale': 'hi-IN',
            };
          }
          if (call.method == 'speak') {
            throw PlatformException(
              code: 'TTS_NOT_EN_GB',
              message: 'Refusing to synthesize speech in non-en-GB voice: hi-IN',
            );
          }
          return null;
        },
      );

      final foreignVoiceManager = VoiceManager();
      await foreignVoiceManager.init();

      final status = await foreignVoiceManager.getVoiceStatus();
      expect(status.isReady, isFalse);
      expect(status.isBritish, isFalse);
      expect(status.locale, 'hi-IN');

      // Speech must be rejected rather than speaking in a foreign language
      final spoke = await foreignVoiceManager.speak('Good morning, Sir.');
      expect(spoke, isFalse);
      expect(foreignVoiceManager.isSpeaking, isFalse);
    });

    test('Missing en-GB voice data reports missing status and rejects speech', () async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(
        const MethodChannel('com.jarvis.companion/voice'),
        (MethodCall call) async {
          if (call.method == 'getVoiceStatus') {
            return {
              'isReady': false,
              'isBritish': false,
              'status': 'MISSING_DATA',
              'message': 'English (United Kingdom) voice data is not installed.',
              'voiceName': '',
              'locale': '',
            };
          }
          if (call.method == 'speak') {
            throw PlatformException(
              code: 'TTS_NOT_READY',
              message: 'English (United Kingdom) voice is not ready.',
            );
          }
          return null;
        },
      );

      final missingDataManager = VoiceManager();
      await missingDataManager.init();

      final status = await missingDataManager.getVoiceStatus();
      expect(status.isReady, isFalse);
      expect(status.isBritish, isFalse);
      expect(status.status, 'MISSING_DATA');

      final spoke = await missingDataManager.speak('Hello Sir');
      expect(spoke, isFalse);
    });

    test('Text-to-speech initialization failure reports error', () async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(
        const MethodChannel('com.jarvis.companion/voice'),
        (MethodCall call) async {
          if (call.method == 'getVoiceStatus') {
            return {
              'isReady': false,
              'isBritish': false,
              'status': 'INIT_FAILED',
              'message': 'Android Text-to-speech initialization failed.',
              'voiceName': '',
              'locale': '',
            };
          }
          return null;
        },
      );

      final failedManager = VoiceManager();
      await failedManager.init();

      final status = await failedManager.getVoiceStatus();
      expect(status.isReady, isFalse);
      expect(status.status, 'INIT_FAILED');
    });

    test('Speech errors and recovery reset speaking state', () async {
      await voiceManager.init();

      // Trigger TTS Start
      await TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .handlePlatformMessage(
        'com.jarvis.companion/voice',
        const StandardMethodCodec().encodeMethodCall(
          const MethodCall('onTtsStart', 'utterance_1'),
        ),
        (data) {},
      );
      expect(voiceManager.isSpeaking, isTrue);

      // Trigger TTS Error
      await TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .handlePlatformMessage(
        'com.jarvis.companion/voice',
        const StandardMethodCodec().encodeMethodCall(
          const MethodCall('onTtsError', 'utterance_1'),
        ),
        (data) {},
      );
      expect(voiceManager.isSpeaking, isFalse);
    });

    test('openTtsSettings invokes platform channel', () async {
      await voiceManager.init();
      final opened = await voiceManager.openTtsSettings();
      expect(opened, isTrue);
      expect(methodCalls.any((c) => c.method == 'openTtsSettings'), isTrue);
    });

    test('Preserving exact response text passed to speech engine without translation', () async {
      await voiceManager.init();
      const testSpeech = 'At your service, Sir. Calculating trajectory vector.';
      final spoke = await voiceManager.speak(testSpeech);
      expect(spoke, isTrue);

      final speakCall = methodCalls.firstWhere((c) => c.method == 'speak');
      expect(speakCall.arguments['text'], equals(testSpeech));
    });

    test('hasMicPermission invokes platform channel', () async {
      final hasPerm = await voiceManager.hasMicPermission();
      expect(hasPerm, isTrue);
      expect(methodCalls.any((c) => c.method == 'hasMicPermission'), isTrue);
    });

    test('requestMicPermission invokes platform channel', () async {
      final granted = await voiceManager.requestMicPermission();
      expect(granted, isTrue);
      expect(methodCalls.any((c) => c.method == 'requestMicPermission'), isTrue);
    });

    test('speak rejects empty text and invokes channel for valid text', () async {
      final emptyResult = await voiceManager.speak('   ');
      expect(emptyResult, isFalse);
      expect(methodCalls.any((c) => c.method == 'speak'), isFalse);

      final validResult = await voiceManager.speak('Good morning, Sir.');
      expect(validResult, isTrue);
      expect(
        methodCalls.any((c) => c.method == 'speak' && c.arguments['text'] == 'Good morning, Sir.'),
        isTrue,
      );
    });

    test('stopSpeaking invokes platform channel', () async {
      await voiceManager.stopSpeaking();
      expect(methodCalls.any((c) => c.method == 'stopSpeaking'), isTrue);
      expect(voiceManager.isSpeaking, isFalse);
    });

    test('startListening sets state and invokes platform channel', () async {
      String? resultReceived;
      final started = await voiceManager.startListening(
        onResult: (text) => resultReceived = text,
      );
      expect(started, isTrue);
      expect(resultReceived, isNull);
      expect(voiceManager.isListening, isTrue);
      expect(methodCalls.any((c) => c.method == 'startListening'), isTrue);

      await voiceManager.stopListening();
      expect(voiceManager.isListening, isFalse);
      expect(methodCalls.any((c) => c.method == 'stopListening'), isTrue);
    });
  });
}
