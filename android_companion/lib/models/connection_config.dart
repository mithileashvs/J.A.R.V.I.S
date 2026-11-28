import 'dart:convert';

class ConnectionConfig {
  final String host;
  final int port;
  final String apiToken;
  final bool isLanEnabled;
  final bool useTls;
  final String remoteEndpoint;
  final String? activeEndpoint;

  const ConnectionConfig({
    this.host = '10.0.2.2', // Standard Android emulator localhost alias
    this.port = 8000,
    this.apiToken = '',
    this.isLanEnabled = false,
    this.useTls = false,
    this.remoteEndpoint = '',
    this.activeEndpoint,
  });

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
    bool? isLanEnabled,
    bool? useTls,
    String? remoteEndpoint,
    String? activeEndpoint,
  }) {
    return ConnectionConfig(
      host: host ?? this.host,
      port: port ?? this.port,
      apiToken: apiToken ?? this.apiToken,
      isLanEnabled: isLanEnabled ?? this.isLanEnabled,
      useTls: useTls ?? this.useTls,
      remoteEndpoint: remoteEndpoint ?? this.remoteEndpoint,
      activeEndpoint: activeEndpoint ?? this.activeEndpoint,
    );
  }

  Map<String, dynamic> toMap() {
    return {
      'host': host,
      'port': port,
      'apiToken': apiToken,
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
