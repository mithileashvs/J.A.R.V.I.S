import 'dart:convert';

class ConnectionConfig {
  final String host;
  final int port;
  final String apiToken;
  final String deviceId;
  final String deviceToken;
  final String sessionId;
  final bool requireVerifiedAuth;
  final bool isLanEnabled;
  final bool useTls;
  final String remoteEndpoint;
  final String? activeEndpoint;

  const ConnectionConfig({
    this.host = '10.0.2.2', // Standard Android emulator localhost alias
    this.port = 8000,
    this.apiToken = '',
    this.deviceId = '',
    this.deviceToken = '',
    this.sessionId = 'companion-android',
    this.requireVerifiedAuth = false,
    this.isLanEnabled = false,
    this.useTls = false,
    this.remoteEndpoint = '',
    this.activeEndpoint,
  });

  /// Effective Bearer credential used for authenticated requests.
  String get effectiveAuthToken =>
      deviceToken.isNotEmpty ? deviceToken : apiToken;

  bool get hasCredentials => effectiveAuthToken.isNotEmpty;

  String get lanBaseUrl {
    final scheme = useTls ? 'https' : 'http';
    return '$scheme://$host:$port';
  }

  String get httpBaseUrl {
    if (activeEndpoint != null && activeEndpoint!.isNotEmpty) {
      return activeEndpoint!;
    }
    return lanBaseUrl;
  }

  String get wsBaseUrl {
    final base = httpBaseUrl;
    if (base.startsWith('https://')) {
      return '${base.replaceFirst('https://', 'wss://')}/ws/conversation';
    } else if (base.startsWith('http://')) {
      return '${base.replaceFirst('http://', 'ws://')}/ws/conversation';
    }
    final scheme = useTls ? 'wss' : 'ws';
    return '$scheme://$host:$port/ws/conversation';
  }

  ConnectionConfig copyWith({
    String? host,
    int? port,
    String? apiToken,
    String? deviceId,
    String? deviceToken,
    String? sessionId,
    bool? requireVerifiedAuth,
    bool? isLanEnabled,
    bool? useTls,
    String? remoteEndpoint,
    String? activeEndpoint,
  }) {
    return ConnectionConfig(
      host: host ?? this.host,
      port: port ?? this.port,
      apiToken: apiToken ?? this.apiToken,
      deviceId: deviceId ?? this.deviceId,
      deviceToken: deviceToken ?? this.deviceToken,
      sessionId: sessionId ?? this.sessionId,
      requireVerifiedAuth: requireVerifiedAuth ?? this.requireVerifiedAuth,
      isLanEnabled: isLanEnabled ?? this.isLanEnabled,
      useTls: useTls ?? this.useTls,
      remoteEndpoint: remoteEndpoint ?? this.remoteEndpoint,
      activeEndpoint: activeEndpoint ?? this.activeEndpoint,
    );
  }

  /// Redacted non-secret map safe for logging and diagnostics.
  Map<String, dynamic> toPublicMap() {
    return {
      'host': host,
      'port': port,
      'hasApiToken': apiToken.isNotEmpty,
      'deviceId': deviceId,
      'hasDeviceToken': deviceToken.isNotEmpty,
      'sessionId': sessionId,
      'requireVerifiedAuth': requireVerifiedAuth,
      'isLanEnabled': isLanEnabled,
      'useTls': useTls,
      'remoteEndpoint': remoteEndpoint,
      'activeEndpoint': activeEndpoint,
    };
  }

  Map<String, dynamic> toMap() {
    return {
      'host': host,
      'port': port,
      'apiToken': apiToken,
      'deviceId': deviceId,
      'deviceToken': deviceToken,
      'sessionId': sessionId,
      'requireVerifiedAuth': requireVerifiedAuth,
      'isLanEnabled': isLanEnabled,
      'useTls': useTls,
      'remoteEndpoint': remoteEndpoint,
      'activeEndpoint': activeEndpoint,
    };
  }

  factory ConnectionConfig.fromMap(Map<String, dynamic> map) {
    return ConnectionConfig(
      host: map['host'] as String? ?? '10.0.2.2',
      port: map['port'] as int? ?? 8000,
      apiToken: map['apiToken'] as String? ?? '',
      deviceId: map['deviceId'] as String? ?? '',
      deviceToken: map['deviceToken'] as String? ?? '',
      sessionId: map['sessionId'] as String? ?? 'companion-android',
      requireVerifiedAuth: map['requireVerifiedAuth'] as bool? ?? false,
      isLanEnabled: map['isLanEnabled'] as bool? ?? false,
      useTls: map['useTls'] as bool? ?? false,
      remoteEndpoint: map['remoteEndpoint'] as String? ?? '',
      activeEndpoint: map['activeEndpoint'] as String?,
    );
  }

  String toJson() => json.encode(toMap());

  factory ConnectionConfig.fromJson(String source) =>
      ConnectionConfig.fromMap(json.decode(source) as Map<String, dynamic>);
}
