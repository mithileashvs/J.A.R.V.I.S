import 'package:flutter/services.dart';

class BatteryInfo {
  final int level;
  final bool isCharging;
  final bool isPowerSave;
  final String status;

  const BatteryInfo({
    required this.level,
    required this.isCharging,
    required this.isPowerSave,
    required this.status,
  });

  factory BatteryInfo.fromMap(Map<dynamic, dynamic> map) {
    return BatteryInfo(
      level: map['level'] as int? ?? -1,
      isCharging: map['isCharging'] as bool? ?? false,
      isPowerSave: map['isPowerSave'] as bool? ?? false,
      status: map['status'] as String? ?? 'UNKNOWN',
    );
  }
}

class VolumeInfo {
  final double mediaVolume;
  final double ringVolume;
  final String ringerMode;

  const VolumeInfo({
    required this.mediaVolume,
    required this.ringVolume,
    required this.ringerMode,
  });

  factory VolumeInfo.fromMap(Map<dynamic, dynamic> map) {
    return VolumeInfo(
      mediaVolume: (map['mediaVolume'] as num?)?.toDouble() ?? 0.0,
      ringVolume: (map['ringVolume'] as num?)?.toDouble() ?? 0.0,
      ringerMode: map['ringerMode'] as String? ?? 'NORMAL',
    );
  }
}

class DeviceMemoryInfo {
  final int availMemMb;
  final int totalMemMb;
  final bool lowMemory;
  final int sdkVersion;
  final String deviceModel;

  const DeviceMemoryInfo({
    required this.availMemMb,
    required this.totalMemMb,
    required this.lowMemory,
    required this.sdkVersion,
    required this.deviceModel,
  });

  factory DeviceMemoryInfo.fromMap(Map<dynamic, dynamic> map) {
    return DeviceMemoryInfo(
      availMemMb: (map['availMemMb'] as num?)?.toInt() ?? 0,
      totalMemMb: (map['totalMemMb'] as num?)?.toInt() ?? 0,
      lowMemory: map['lowMemory'] as bool? ?? false,
      sdkVersion: (map['sdkVersion'] as num?)?.toInt() ?? 0,
      deviceModel: map['deviceModel'] as String? ?? 'Android Device',
    );
  }
}

class DeviceControlService {
  final MethodChannel _channel;

  DeviceControlService({MethodChannel? channel})
      : _channel = channel ?? const MethodChannel('com.jarvis.companion/device');

  /// Query battery percentage, charging state and power save mode
  Future<BatteryInfo> getBatteryStatus() async {
    try {
      final res = await _channel.invokeMethod<Map<dynamic, dynamic>>('getBatteryStatus');
      if (res != null) {
        return BatteryInfo.fromMap(res);
      }
    } catch (_) {}
    return const BatteryInfo(level: -1, isCharging: false, isPowerSave: false, status: 'UNKNOWN');
  }

  /// Turn flashlight on or off
  Future<bool> setFlashlight(bool enabled) async {
    try {
      final res = await _channel.invokeMethod<Map<dynamic, dynamic>>(
        'toggleFlashlight',
        {'enabled': enabled},
      );
      return res != null && res['enabled'] == enabled;
    } catch (_) {
      return false;
    }
  }

  /// Check current flashlight state
  Future<bool> isFlashlightOn() async {
    try {
      final res = await _channel.invokeMethod<bool>('isFlashlightOn');
      return res ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Get current media & ring volume
  Future<VolumeInfo> getVolume() async {
    try {
      final res = await _channel.invokeMethod<Map<dynamic, dynamic>>('getVolume');
      if (res != null) {
        return VolumeInfo.fromMap(res);
      }
    } catch (_) {}
    return const VolumeInfo(mediaVolume: 0.5, ringVolume: 0.5, ringerMode: 'NORMAL');
  }

  /// Set volume level (0.0 to 1.0) for 'media' or 'ring'
  Future<bool> setVolume({required double level, String stream = 'media'}) async {
    try {
      final res = await _channel.invokeMethod<bool>('setVolume', {
        'level': level,
        'stream': stream,
      });
      return res ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Set ringer mode ('normal', 'silent', 'vibrate')
  Future<bool> setRingerMode(String mode) async {
    try {
      final res = await _channel.invokeMethod<bool>('setRingerMode', {'mode': mode});
      return res ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Schedule a real Android system alarm
  Future<Map<String, dynamic>> setSystemAlarm({
    required int hour,
    required int minute,
    String title = 'J.A.R.V.I.S. Alarm',
    bool skipUi = true,
  }) async {
    try {
      final res = await _channel.invokeMethod<Map<dynamic, dynamic>>('setSystemAlarm', {
        'hour': hour,
        'minute': minute,
        'title': title,
        'skipUi': skipUi,
      });
      if (res != null && res['success'] == true) {
        return {'success': true, 'message': res['message'] ?? 'Alarm scheduled.'};
      }
    } on PlatformException catch (e) {
      return {'success': false, 'message': e.message ?? 'Failed to schedule system alarm.'};
    } catch (e) {
      return {'success': false, 'message': e.toString()};
    }
    return {'success': false, 'message': 'System alarm scheduling failed.'};
  }

  /// Schedule a real Android system countdown timer
  Future<Map<String, dynamic>> setSystemTimer({
    required int seconds,
    String title = 'J.A.R.V.I.S. Timer',
    bool skipUi = true,
  }) async {
    try {
      final res = await _channel.invokeMethod<Map<dynamic, dynamic>>('setSystemTimer', {
        'seconds': seconds,
        'title': title,
        'skipUi': skipUi,
      });
      if (res != null && res['success'] == true) {
        return {'success': true, 'message': res['message'] ?? 'Timer scheduled.'};
      }
    } on PlatformException catch (e) {
      return {'success': false, 'message': e.message ?? 'Failed to schedule system timer.'};
    } catch (e) {
      return {'success': false, 'message': e.toString()};
    }
    return {'success': false, 'message': 'System timer scheduling failed.'};
  }

  /// Launch an installed application on device
  Future<Map<String, dynamic>> launchApp(String appNameOrPackage) async {
    try {
      final res = await _channel.invokeMethod<Map<dynamic, dynamic>>('launchApp', {
        'app': appNameOrPackage,
      });
      if (res != null && res['success'] == true) {
        return {'success': true, 'app': res['app'] ?? appNameOrPackage};
      }
    } on PlatformException catch (e) {
      return {'success': false, 'message': e.message ?? 'App not found or cannot be launched.'};
    } catch (e) {
      return {'success': false, 'message': e.toString()};
    }
    return {'success': false, 'message': 'App launch failed.'};
  }

  /// Open phone dialer
  Future<bool> openDialer([String? phoneNumber]) async {
    try {
      final res = await _channel.invokeMethod<bool>('openDialer', {
        'phone': phoneNumber ?? '',
      });
      return res ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Query RAM and hardware specs
  Future<DeviceMemoryInfo> getDeviceMemoryInfo() async {
    try {
      final res = await _channel.invokeMethod<Map<dynamic, dynamic>>('getDeviceMemoryInfo');
      if (res != null) {
        return DeviceMemoryInfo.fromMap(res);
      }
    } catch (_) {}
    return const DeviceMemoryInfo(
      availMemMb: 0,
      totalMemMb: 0,
      lowMemory: false,
      sdkVersion: 0,
      deviceModel: 'Android Device',
    );
  }
}
