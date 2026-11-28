import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jarvis_companion/services/device_control_service.dart';
import 'package:jarvis_companion/services/on_device_llm_service.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('com.jarvis.companion/device');

  group('OnDeviceLlmService Tests', () {
    late OnDeviceLlmService service;

    tearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, null);
    });

    test('evaluateCompatibility identifies edge model feasibility on >=4GB device', () async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (MethodCall call) async {
        if (call.method == 'getDeviceMemoryInfo') {
          return {
            'availMemMb': 3500,
            'totalMemMb': 6144, // 6GB RAM
            'lowMemory': false,
            'sdkVersion': 34,
            'deviceModel': 'Snapdragon 8 Gen 2',
          };
        }
        return null;
      });

      service = OnDeviceLlmService(deviceService: DeviceControlService(channel: channel));
      final status = await service.evaluateCompatibility();

      expect(status.totalDeviceRamMb, 6144);
      expect(status.compatibleProfiles.length, 3);

      final smol = status.compatibleProfiles.firstWhere((p) => p.modelName.contains('SmolLM'));
      expect(smol.isSupportedOnDevice, isTrue);

      final gemma = status.compatibleProfiles.firstWhere((p) => p.modelName.contains('Gemma'));
      expect(gemma.isSupportedOnDevice, isTrue);

      expect(status.statusMessage, contains('sufficient RAM'));
    });

    test('evaluateCompatibility identifies constraints on 1GB RAM device', () async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (MethodCall call) async {
        if (call.method == 'getDeviceMemoryInfo') {
          return {
            'availMemMb': 400,
            'totalMemMb': 1024, // 1GB RAM
            'lowMemory': true,
            'sdkVersion': 28,
            'deviceModel': 'Low End Android',
          };
        }
        return null;
      });

      service = OnDeviceLlmService(deviceService: DeviceControlService(channel: channel));
      final status = await service.evaluateCompatibility();

      expect(status.totalDeviceRamMb, 1024);
      final gemma = status.compatibleProfiles.firstWhere((p) => p.modelName.contains('Gemma'));
      expect(gemma.isSupportedOnDevice, isFalse);

      expect(status.statusMessage, contains('constrained'));
    });
  });
}
