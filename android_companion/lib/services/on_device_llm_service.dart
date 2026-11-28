import 'dart:io';
import 'device_control_service.dart';

class OnDeviceModelProfile {
  final String modelName;
  final String parameterSize;
  final int minRamMb;
  final int fileSizeMb;
  final bool isSupportedOnDevice;

  const OnDeviceModelProfile({
    required this.modelName,
    required this.parameterSize,
    required this.minRamMb,
    required this.fileSizeMb,
    required this.isSupportedOnDevice,
  });
}

class OnDeviceLlmStatus {
  final bool isModelLoaded;
  final String activeModelName;
  final int availableDeviceRamMb;
  final int totalDeviceRamMb;
  final List<OnDeviceModelProfile> compatibleProfiles;
  final String statusMessage;

  const OnDeviceLlmStatus({
    required this.isModelLoaded,
    required this.activeModelName,
    required this.availableDeviceRamMb,
    required this.totalDeviceRamMb,
    required this.compatibleProfiles,
    required this.statusMessage,
  });
}

class OnDeviceLlmService {
  final DeviceControlService _deviceService;
  String? _modelPath;

  OnDeviceLlmService({DeviceControlService? deviceService})
      : _deviceService = deviceService ?? DeviceControlService();

  /// Inspect device RAM and determine which quantized on-device SLMs are viable
  Future<OnDeviceLlmStatus> evaluateCompatibility() async {
    final mem = await _deviceService.getDeviceMemoryInfo();
    final totalRam = mem.totalMemMb;
    final availRam = mem.availMemMb;

    final profiles = [
      OnDeviceModelProfile(
        modelName: 'SmolLM-360M-Instruct (4-bit)',
        parameterSize: '360 Million',
        minRamMb: 1500,
        fileSizeMb: 240,
        isSupportedOnDevice: totalRam >= 1500,
      ),
      OnDeviceModelProfile(
        modelName: 'Qwen2.5-0.5B-Instruct (Q4_K_M)',
        parameterSize: '500 Million',
        minRamMb: 2048,
        fileSizeMb: 380,
        isSupportedOnDevice: totalRam >= 2048,
      ),
      OnDeviceModelProfile(
        modelName: 'Gemma-2-2B-IT (4-bit MediaPipe)',
        parameterSize: '2.0 Billion',
        minRamMb: 4096,
        fileSizeMb: 1350,
        isSupportedOnDevice: totalRam >= 4096,
      ),
    ];

    final isLoaded = _modelPath != null && File(_modelPath!).existsSync();

    String msg;
    if (isLoaded) {
      msg = 'On-device SLM model loaded from local storage.';
    } else {
      msg = totalRam >= 2048
          ? 'Device has sufficient RAM ($totalRam MB) for edge SLM (e.g. Qwen2.5-0.5B or SmolLM). Edge model weights not yet placed in local storage.'
          : 'Device RAM ($totalRam MB) is constrained. Native deterministic autonomous engine active.';
    }

    return OnDeviceLlmStatus(
      isModelLoaded: isLoaded,
      activeModelName: isLoaded ? 'On-Device Edge Model' : 'None (Deterministic NLU Active)',
      availableDeviceRamMb: availRam,
      totalDeviceRamMb: totalRam,
      compatibleProfiles: profiles,
      statusMessage: msg,
    );
  }

  /// Check if an on-device model file exists in local storage
  Future<bool> checkLocalWeights(String path) async {
    final file = File(path);
    if (await file.exists()) {
      _modelPath = path;
      return true;
    }
    return false;
  }
}
