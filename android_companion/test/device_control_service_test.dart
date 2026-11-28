import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jarvis_companion/services/device_control_service.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('com.jarvis.companion/device');

  group('DeviceControlService Tests', () {
    late DeviceControlService service;
    late Map<String, dynamic> lastMethodArgs;
    String? lastMethodCalled;

    setUp(() {
      lastMethodArgs = {};
      lastMethodCalled = null;

      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (MethodCall call) async {
        lastMethodCalled = call.method;
        if (call.arguments is Map) {
          lastMethodArgs = Map<String, dynamic>.from(call.arguments as Map);
        }

        switch (call.method) {
          case 'getBatteryStatus':
            return {
              'level': 85,
              'isCharging': true,
              'isPowerSave': false,
              'status': 'CHARGING',
            };
          case 'toggleFlashlight':
            final enabled = call.arguments['enabled'] as bool? ?? false;
            return {'enabled': enabled, 'isAvailable': true};
          case 'isFlashlightOn':
            return true;
          case 'getVolume':
            return {
              'mediaVolume': 0.7,
              'ringVolume': 0.8,
              'ringerMode': 'NORMAL',
            };
          case 'setVolume':
            return true;
          case 'setRingerMode':
            return true;
          case 'setSystemAlarm':
            return {'success': true, 'message': 'Alarm scheduled.'};
          case 'setSystemTimer':
            return {'success': true, 'message': 'Timer scheduled.'};
          case 'launchApp':
            final app = call.arguments['app'] as String?;
            if (app == 'camera') {
              return {'success': true, 'app': 'camera'};
            }
            throw PlatformException(code: 'APP_NOT_FOUND', message: 'Not found');
          case 'openDialer':
            return true;
          case 'getDeviceMemoryInfo':
            return {
              'availMemMb': 3200,
              'totalMemMb': 8192,
              'lowMemory': false,
              'sdkVersion': 34,
              'deviceModel': 'Google Pixel',
            };
          default:
            return null;
        }
      });

      service = DeviceControlService(channel: channel);
    });

    tearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, null);
    });

    test('getBatteryStatus parses native metrics', () async {
      final b = await service.getBatteryStatus();
      expect(lastMethodCalled, 'getBatteryStatus');
      expect(b.level, 85);
      expect(b.isCharging, isTrue);
      expect(b.isPowerSave, isFalse);
      expect(b.status, 'CHARGING');
    });

    test('setFlashlight invokes toggle and returns confirmation', () async {
      final ok = await service.setFlashlight(true);
      expect(lastMethodCalled, 'toggleFlashlight');
      expect(lastMethodArgs['enabled'], isTrue);
      expect(ok, isTrue);
    });

    test('volume and ringer mode commands', () async {
      final vol = await service.getVolume();
      expect(vol.mediaVolume, closeTo(0.7, 0.01));
      expect(vol.ringerMode, 'NORMAL');

      final okVol = await service.setVolume(level: 0.5);
      expect(okVol, isTrue);

      final okRinger = await service.setRingerMode('silent');
      expect(okRinger, isTrue);
    });

    test('system alarm and timer scheduling', () async {
      final alarmRes = await service.setSystemAlarm(hour: 7, minute: 30);
      expect(alarmRes['success'], isTrue);

      final timerRes = await service.setSystemTimer(seconds: 300);
      expect(timerRes['success'], isTrue);
    });

    test('app launch succeeds for valid app and fails gracefully for invalid', () async {
      final valid = await service.launchApp('camera');
      expect(valid['success'], isTrue);

      final invalid = await service.launchApp('nonexistent_game_xyz');
      expect(invalid['success'], isFalse);
      expect(invalid['message'], contains('Not found'));
    });

    test('openDialer invokes intent', () async {
      final ok = await service.openDialer('123456');
      expect(lastMethodCalled, 'openDialer');
      expect(lastMethodArgs['phone'], '123456');
      expect(ok, isTrue);
    });

    test('getDeviceMemoryInfo queries RAM', () async {
      final mem = await service.getDeviceMemoryInfo();
      expect(mem.availMemMb, 3200);
      expect(mem.totalMemMb, 8192);
      expect(mem.lowMemory, isFalse);
    });
  });
}
