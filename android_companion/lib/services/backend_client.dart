import 'dart:async';
import 'dart:collection';
import 'dart:convert';
import 'dart:math';
import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;
import 'package:web_socket_channel/io.dart';
import 'package:web_socket_channel/web_socket_channel.dart';
import '../models/connection_config.dart';
import 'cleartext_guard.dart';
import 'secure_storage_service.dart';

typedef WebSocketConnector = WebSocketChannel Function(
  Uri uri, {
  Map<String, dynamic>? headers,
});

enum ConnectionMode {
  offline,
  lan,
  remote,
}

enum ConnectionStatus {
  disconnected,
  connecting,
  connected,
  connectedLan,
  connectedRemote,
  authenticated,
  authError,
  error,
}

enum BackendErrorKind {
  none,
  unauthorized,
  forbidden,
  revoked,
  invalidRequest,
  notFound,
  rateLimited,
  unsupportedVersion,
  serverError,
  timeout,
  network,
  cleartextBlocked,
}

class PairingResult {
  final bool isSuccess;
  final String? deviceId;
  final String? principalId;
  final List<String> scopes;
  final String? errorMessage;
  final BackendErrorKind errorKind;
  final int statusCode;

  const PairingResult({
    required this.isSuccess,
    this.deviceId,
    this.principalId,
    this.scopes = const [],
    this.errorMessage,
    this.errorKind = BackendErrorKind.none,
    this.statusCode = 0,
  });
}

/// Safe offline queue strictly for explicit idempotent reads/syncs.
/// Mutating actions and confirmations are NEVER auto-replayed silently.
class OfflinePendingOperation {
  final String id;
  final String kind;
  final Map<String, dynamic> payload;
  final bool requiresRevalidation;
  final DateTime queuedAt;

  const OfflinePendingOperation({
    required this.id,
    required this.kind,
    required this.payload,
    this.requiresRevalidation = true,
    required this.queuedAt,
  });
}

class ConnectionTestResult {
  final bool isSuccess;
  final int statusCode;
  final String message;
  final int latencyMs;
  final Map<String, dynamic>? data;
  final BackendErrorKind errorKind;

  const ConnectionTestResult({
    required this.isSuccess,
    this.statusCode = 0,
    required this.message,
    this.latencyMs = 0,
    this.data,
    this.errorKind = BackendErrorKind.none,
  });
}

class ChatMessageResult {
  final bool isSuccess;
  final String? response;
  final String? errorMessage;
  final String? errorCategory;
  final BackendErrorKind errorKind;
  final String? traceId;
  final String? intent;
  final String? executionPath;
  final bool requiresConfirmation;
  final Map<String, dynamic>? timings;

  const ChatMessageResult({
    required this.isSuccess,
    this.response,
    this.errorMessage,
    this.errorCategory,
    this.errorKind = BackendErrorKind.none,
    this.traceId,
    this.intent,
    this.executionPath,
    this.requiresConfirmation = false,
    this.timings,
  });
}

class BackendClient {
  ConnectionConfig config;
  final http.Client _httpClient;
  final SecureStorageService? secureStorage;
  final WebSocketConnector _wsConnector;
  final Duration heartbeatInterval;
  final Duration pongTimeout;
  final int maxReconnectAttempts;
  final Duration baseReconnectDelay;
  final int maxEventCacheSize;

  WebSocketChannel? _wsChannel;
  StreamSubscription? _wsSubscription;
  Timer? _heartbeatTimer;
  Timer? _reconnectTimer;
  ConnectionStatus _status = ConnectionStatus.disconnected;
  bool _identityVerified = false;
  bool _disposed = false;
  bool _manualDisconnect = false;
  int _wsGeneration = 0;
  int _reconnectAttempts = 0;
  int _reconnectCount = 0;
  DateTime? _lastPongAt;
  String? _activeStreamTraceId;
  bool _activeStreamInterrupted = false;

  final Queue<String> _seenEventOrder = Queue<String>();
  final Set<String> _seenEventIds = <String>{};
  final Queue<String> _terminatedTraceOrder = Queue<String>();
  final Set<String> _terminatedTraceIds = <String>{};
  final List<OfflinePendingOperation> _offlineQueue = <OfflinePendingOperation>[];

  final StreamController<ConnectionStatus> _statusController =
      StreamController<ConnectionStatus>.broadcast();
  final StreamController<Map<String, dynamic>> _messagesController =
      StreamController<Map<String, dynamic>>.broadcast();
  final StreamController<Map<String, dynamic>> _confirmationsController =
      StreamController<Map<String, dynamic>>.broadcast();

  String? lastChatError;
  String? lastChatErrorCategory;
  BackendErrorKind lastErrorKind = BackendErrorKind.none;
  int? lastStatusCode;

  ConnectionMode _activeMode = ConnectionMode.offline;
  ConnectionMode get activeMode => _activeMode;
  bool get isIdentityVerified => _identityVerified;
  bool get isAuthenticated => config.hasCredentials;
  bool get isStreamInterrupted => _activeStreamInterrupted;
  String? get activeStreamTraceId => _activeStreamTraceId;
  int get reconnectCount => _reconnectCount;
  List<OfflinePendingOperation> get pendingOfflineOperations =>
      List<OfflinePendingOperation>.unmodifiable(_offlineQueue);

  String get connectionStatusLabel {
    switch (_activeMode) {
      case ConnectionMode.lan:
        return 'Connected (LAN)';
      case ConnectionMode.remote:
        return 'Connected (Remote)';
      case ConnectionMode.offline:
        return _status == ConnectionStatus.connecting ? 'Connecting...' : 'Offline';
    }
  }

  static BackendErrorKind classifyHttpStatus(int statusCode, [String? errorCode]) {
    final code = (errorCode ?? '').toLowerCase();
    if (code.contains('revoked') || code == 'device_revoked') {
      return BackendErrorKind.revoked;
    }
    if (statusCode == 401) return BackendErrorKind.unauthorized;
    if (statusCode == 403) return BackendErrorKind.forbidden;
    if (statusCode == 404) return BackendErrorKind.notFound;
    if (statusCode == 400 || statusCode == 422) return BackendErrorKind.invalidRequest;
    if (statusCode == 426) return BackendErrorKind.unsupportedVersion;
    if (statusCode == 429) return BackendErrorKind.rateLimited;
    if (statusCode >= 500) return BackendErrorKind.serverError;
    return BackendErrorKind.none;
  }

  Future<bool> probeConnectionWithFailover({
    Duration lanTimeout = const Duration(milliseconds: 1500),
    Duration remoteTimeout = const Duration(milliseconds: 3000),
    Future<void> Function()? onReconnected,
    bool requireIdentityVerification = false,
  }) async {
    final priorMode = _activeMode;
    _identityVerified = false;
    _status = ConnectionStatus.connecting;
    _statusController.add(_status);

    final mustVerify = requireIdentityVerification ||
        config.requireVerifiedAuth ||
        config.hasCredentials;

    if ((requireIdentityVerification || config.requireVerifiedAuth) && !config.hasCredentials) {
      _activeMode = ConnectionMode.offline;
      _status = ConnectionStatus.authError;
      _statusController.add(_status);
      lastErrorKind = BackendErrorKind.unauthorized;
      lastChatErrorCategory = 'auth_failed';
      lastChatError = 'Credentials required before connecting.';
      return false;
    }

    // 1. Try LAN first (fast 1.5s timeout)
    try {
      final lanUri = Uri.parse('${config.lanBaseUrl}/status');
      // Unauthenticated discovery: NEVER send auth headers during probing
      final resp = await _httpClient
          .get(lanUri, headers: _buildHeaders(includeAuth: false))
          .timeout(lanTimeout);
      if (resp.statusCode == 200) {
        // Treat /status as untrusted discovery: verify server identity via challenge-response when required/configured
        final identityVerified = config.hasCredentials
            ? await verifyServerIdentity(
                config.lanBaseUrl,
                timeout: lanTimeout,
              )
            : !mustVerify;

        if (identityVerified) {
          _identityVerified = config.hasCredentials;
          config = config.copyWith(activeEndpoint: config.lanBaseUrl);
          _activeMode = ConnectionMode.lan;
          _status = ConnectionStatus.connectedLan;
          _statusController.add(_status);
          lastErrorKind = BackendErrorKind.none;
          if (priorMode == ConnectionMode.offline && onReconnected != null) {
            await onReconnected();
          }
          return true;
        }
      }
    } on CleartextSecurityException catch (e) {
      _status = ConnectionStatus.error;
      _statusController.add(_status);
      lastChatError = e.message;
      lastChatErrorCategory = 'cleartext_security';
      lastErrorKind = BackendErrorKind.cleartextBlocked;
      return false;
    } catch (_) {}

    // 2. Fall back to Remote endpoint if configured
    if (config.remoteEndpoint.isNotEmpty) {
      try {
        final remoteBase = config.remoteEndpoint.trim().replaceAll(RegExp(r'/+$'), '');
        final remoteUri = Uri.parse('$remoteBase/status');
        // Unauthenticated discovery: NEVER send auth headers during probing
        final resp = await _httpClient
            .get(remoteUri, headers: _buildHeaders(includeAuth: false))
            .timeout(remoteTimeout);
        if (resp.statusCode == 200) {
          final identityVerified = config.hasCredentials
              ? await verifyServerIdentity(
                  remoteBase,
                  timeout: remoteTimeout,
                )
              : !mustVerify;

          if (identityVerified) {
            _identityVerified = config.hasCredentials;
            config = config.copyWith(activeEndpoint: remoteBase);
            _activeMode = ConnectionMode.remote;
            _status = ConnectionStatus.connectedRemote;
            _statusController.add(_status);
            lastErrorKind = BackendErrorKind.none;
            if (priorMode == ConnectionMode.offline && onReconnected != null) {
              await onReconnected();
            }
            return true;
          }
        }
      } on CleartextSecurityException catch (e) {
        _status = ConnectionStatus.error;
        _statusController.add(_status);
        lastChatError = e.message;
        lastChatErrorCategory = 'cleartext_security';
        lastErrorKind = BackendErrorKind.cleartextBlocked;
        return false;
      } catch (_) {}
    }

    _activeMode = ConnectionMode.offline;
    _identityVerified = false;
    config = config.copyWith(activeEndpoint: '');
    _status = ConnectionStatus.disconnected;
    _statusController.add(_status);
    return false;
  }

  BackendClient({
    ConnectionConfig? config,
    http.Client? httpClient,
    this.secureStorage,
    WebSocketConnector? wsConnector,
    this.heartbeatInterval = const Duration(seconds: 20),
    this.pongTimeout = const Duration(seconds: 45),
    this.maxReconnectAttempts = 5,
    this.baseReconnectDelay = const Duration(milliseconds: 500),
    this.maxEventCacheSize = 500,
  })  : config = config ?? const ConnectionConfig(),
        _httpClient = GuardedHttpClient(httpClient),
        _wsConnector = wsConnector ??
            ((uri, {headers}) => IOWebSocketChannel.connect(uri, headers: headers));

  ConnectionStatus get status => _status;
  Stream<ConnectionStatus> get statusStream => _statusController.stream;
  Stream<Map<String, dynamic>> get messageStream => _messagesController.stream;
  Stream<Map<String, dynamic>> get confirmationStream => _confirmationsController.stream;

  Map<String, String> _buildHeaders({bool includeAuth = true}) {
    final headers = <String, String>{
      'Content-Type': 'application/json',
      'Origin': config.httpBaseUrl,
      'X-Device': 'phone',
      'X-Client-Platform': 'android',
    };
    if (config.deviceId.isNotEmpty) {
      headers['X-Jarvis-Device-ID'] = config.deviceId;
      headers['X-Client-ID'] = config.deviceId;
    }
    if (config.sessionId.isNotEmpty) {
      headers['X-Session-ID'] = config.sessionId;
    }
    if (includeAuth && config.effectiveAuthToken.isNotEmpty) {
      headers['Authorization'] = 'Bearer ${config.effectiveAuthToken}';
    }
    return headers;
  }

  /// Securely validates the server's identity using challenge-response.
  /// Fails closed when credentials are absent; never downgrades to anonymous verification.
  Future<bool> verifyServerIdentity(String baseUrl, {Duration timeout = const Duration(seconds: 2)}) async {
    final cleanBase = baseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (cleanBase.isEmpty) return false;

    if (!config.hasCredentials) {
      return false;
    }

    try {
      // 1. Generate random 16-byte nonce
      final rand = Random.secure();
      final nonceBytes = List<int>.generate(16, (_) => rand.nextInt(256));
      final nonce = nonceBytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();

      // 2. Request challenge proof from server WITHOUT auth headers
      final challengeUri = Uri.parse('$cleanBase/api/auth/challenge');
      final payload = <String, dynamic>{'nonce': nonce};
      if (config.deviceId.isNotEmpty) {
        payload['device_id'] = config.deviceId;
      }
      final resp = await _httpClient.post(
        challengeUri,
        headers: _buildHeaders(includeAuth: false),
        body: json.encode(payload),
      ).timeout(timeout);

      if (resp.statusCode != 200) return false;

      final data = json.decode(resp.body) as Map<String, dynamic>;
      final serverId = data['server_id'] as String?;
      if (serverId != 'jarvis-backend') {
        return false;
      }

      // Support paired per-device challenge key verification or shared API token verification
      if (config.deviceToken.isNotEmpty && data['device_proof'] is String) {
        final challengeKey =
            sha256.convert(utf8.encode('jarvis_challenge:${config.deviceToken}')).toString();
        final hmac = Hmac(sha256, utf8.encode(challengeKey));
        final expectedDigest = hmac.convert(utf8.encode(nonce)).toString();
        return (data['device_proof'] as String).toLowerCase() ==
            expectedDigest.toLowerCase();
      }

      final serverProof = data['proof'] as String?;
      if (serverProof == null) return false;

      // Compute expected HMAC-SHA256 proof locally using our active secret token
      final hmac = Hmac(sha256, utf8.encode(config.effectiveAuthToken));
      final expectedDigest = hmac.convert(utf8.encode(nonce)).toString();

      return serverProof.toLowerCase() == expectedDigest.toLowerCase();
    } catch (_) {
      return false;
    }
  }

  /// Comprehensive workstation connection and authentication test
  Future<ConnectionTestResult> testConnection() async {
    final sw = Stopwatch()..start();
    if (config.requireVerifiedAuth && !config.hasCredentials) {
      sw.stop();
      lastErrorKind = BackendErrorKind.unauthorized;
      return ConnectionTestResult(
        isSuccess: false,
        statusCode: 401,
        latencyMs: sw.elapsedMilliseconds,
        errorKind: BackendErrorKind.unauthorized,
        message: 'Authentication failed (401): No credentials configured.',
      );
    }
    try {
      // First attempt the authenticated verification endpoint
      final verifyUri = Uri.parse('${config.httpBaseUrl}/api/auth/verify');
      final resp = await _httpClient
          .get(verifyUri, headers: _buildHeaders(includeAuth: true))
          .timeout(const Duration(seconds: 4));
      sw.stop();
      lastStatusCode = resp.statusCode;

      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        lastErrorKind = BackendErrorKind.none;
        return ConnectionTestResult(
          isSuccess: true,
          statusCode: 200,
          latencyMs: sw.elapsedMilliseconds,
          message: 'Connected & Authenticated (${sw.elapsedMilliseconds}ms): Linked to ${data['engine'] ?? 'J.A.R.V.I.S.'} backend',
          data: data,
        );
      } else if (resp.statusCode == 401) {
        lastErrorKind = BackendErrorKind.unauthorized;
        return ConnectionTestResult(
          isSuccess: false,
          statusCode: 401,
          latencyMs: sw.elapsedMilliseconds,
          errorKind: BackendErrorKind.unauthorized,
          message: 'Authentication failed (401): Workstation rejected the Bearer token. Ensure credentials match.',
        );
      } else if (resp.statusCode == 403) {
        lastErrorKind = BackendErrorKind.forbidden;
        return ConnectionTestResult(
          isSuccess: false,
          statusCode: 403,
          latencyMs: sw.elapsedMilliseconds,
          errorKind: BackendErrorKind.forbidden,
          message: 'Forbidden (403): Request origin or client IP rejected by workstation policy.',
        );
      } else if (resp.statusCode == 404) {
        // Fallback to /status if /api/auth/verify is not present
        final statusUri = Uri.parse('${config.httpBaseUrl}/status');
        final statusResp = await _httpClient
            .get(statusUri, headers: _buildHeaders())
            .timeout(const Duration(seconds: 4));
        if (statusResp.statusCode == 200) {
          final data = json.decode(statusResp.body) as Map<String, dynamic>;
          if (data['authenticated'] == false ||
              (config.requireVerifiedAuth && data['authenticated'] != true)) {
            lastErrorKind = BackendErrorKind.unauthorized;
            return ConnectionTestResult(
              isSuccess: false,
              statusCode: 401,
              latencyMs: sw.elapsedMilliseconds,
              errorKind: BackendErrorKind.unauthorized,
              message: 'Authentication failed: Bearer token is invalid.',
            );
          }
          lastErrorKind = BackendErrorKind.none;
          return ConnectionTestResult(
            isSuccess: true,
            statusCode: 200,
            latencyMs: sw.elapsedMilliseconds,
            message: 'Connected (${sw.elapsedMilliseconds}ms): Linked to ${data['engine'] ?? 'J.A.R.V.I.S.'} backend',
            data: data,
          );
        } else if (statusResp.statusCode == 401) {
          return ConnectionTestResult(
            isSuccess: false,
            statusCode: 401,
            latencyMs: sw.elapsedMilliseconds,
            message: 'Authentication failed (401): Invalid Bearer token.',
          );
        } else {
          return ConnectionTestResult(
            isSuccess: false,
            statusCode: statusResp.statusCode,
            latencyMs: sw.elapsedMilliseconds,
            message: 'Server error: Workstation returned HTTP ${statusResp.statusCode}.',
          );
        }
      } else if (resp.statusCode >= 500) {
        return ConnectionTestResult(
          isSuccess: false,
          statusCode: resp.statusCode,
          latencyMs: sw.elapsedMilliseconds,
          message: 'Workstation server error (HTTP ${resp.statusCode}). Check Python terminal logs.',
        );
      } else {
        return ConnectionTestResult(
          isSuccess: false,
          statusCode: resp.statusCode,
          latencyMs: sw.elapsedMilliseconds,
          message: 'Unexpected response from workstation: HTTP ${resp.statusCode}.',
        );
      }
    } on CleartextSecurityException catch (e) {
      sw.stop();
      return ConnectionTestResult(
        isSuccess: false,
        statusCode: 0,
        latencyMs: sw.elapsedMilliseconds,
        message: e.message,
      );
    } on TimeoutException {
      sw.stop();
      return ConnectionTestResult(
        isSuccess: false,
        statusCode: 0,
        latencyMs: sw.elapsedMilliseconds,
        message: 'Connection timed out (4s): Host ${config.host} is unreachable. Ensure laptop IP is correct and Windows Firewall allows port ${config.port}.',
      );
    } catch (e) {
      sw.stop();
      final errStr = e.toString().toLowerCase();
      if (errStr.contains('connection refused') || errStr.contains('failed to connect') || errStr.contains('errno = 111')) {
        return ConnectionTestResult(
          isSuccess: false,
          statusCode: 0,
          latencyMs: sw.elapsedMilliseconds,
          message: 'Connection refused: No service listening at ${config.host}:${config.port}. Ensure JARVIS backend is running with JARVIS_ENABLE_LAN=true.',
        );
      }
      return ConnectionTestResult(
        isSuccess: false,
        statusCode: 0,
        latencyMs: sw.elapsedMilliseconds,
        message: 'Network error: Could not reach ${config.host}:${config.port}. Ensure both devices are on the same Wi-Fi.',
      );
    }
  }

  /// Check backend health status
  Future<Map<String, dynamic>?> checkStatus() async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/status');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 4));

      if (resp.statusCode == 200) {
        return json.decode(resp.body) as Map<String, dynamic>;
      } else {
        return null;
      }
    } catch (_) {
      return null;
    }
  }

  /// Query backend /chat endpoint with detailed error diagnostics and idempotency key
  Future<ChatMessageResult> sendChatMessageDetailed({
    required String message,
    String? sessionId,
    String? requestId,
  }) async {
    final host = config.host.trim();
    final isPrivateLan = host.startsWith('192.168.') ||
        host.startsWith('10.') ||
        RegExp(r'^172\.(1[6-9]|2[0-9]|3[0-1])\.').hasMatch(host);
    final effectiveSession = (sessionId != null && sessionId.isNotEmpty)
        ? sessionId
        : (config.sessionId.isNotEmpty ? config.sessionId : 'companion-android');
    final effectiveReqId = (requestId != null && requestId.trim().isNotEmpty)
        ? requestId.trim()
        : 'mob_${DateTime.now().microsecondsSinceEpoch}_${Random.secure().nextInt(1 << 24).toRadixString(16)}';

    try {
      final uri = Uri.parse('${config.httpBaseUrl}/chat');
      final headers = _buildHeaders()..['X-Request-ID'] = effectiveReqId;
      final body = json.encode({
        'message': message,
        'session_id': effectiveSession,
        'request_id': effectiveReqId,
      });

      final resp = await _httpClient
          .post(uri, headers: headers, body: body)
          .timeout(const Duration(seconds: 35));

      lastStatusCode = resp.statusCode;
      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final reply = data['response'] as String?;
        lastErrorKind = BackendErrorKind.none;
        lastChatError = null;
        lastChatErrorCategory = null;
        return ChatMessageResult(
          isSuccess: true,
          response: reply,
          traceId: data['trace_id'] as String?,
          intent: data['intent'] as String?,
          executionPath: data['execution_path'] as String?,
          requiresConfirmation: data['requires_confirmation'] == true,
          timings: data['timings'] as Map<String, dynamic>?,
        );
      }

      String? serverErrorCode;
      String detail = 'Workstation returned HTTP ${resp.statusCode}.';
      try {
        final errData = json.decode(resp.body);
        if (errData is Map) {
          serverErrorCode = errData['error']?.toString();
          if (errData['detail'] != null) {
            detail = errData['detail'].toString();
          }
        }
      } catch (_) {}

      final kind = classifyHttpStatus(resp.statusCode, serverErrorCode);
      lastErrorKind = kind;

      if (kind == BackendErrorKind.revoked) {
        _updateStatus(ConnectionStatus.authError);
        return ChatMessageResult(
          isSuccess: false,
          errorCategory: 'auth_failed',
          errorKind: kind,
          errorMessage: 'Device credential revoked (HTTP 401). Please pair again from workstation.',
        );
      } else if (kind == BackendErrorKind.unauthorized) {
        return const ChatMessageResult(
          isSuccess: false,
          errorCategory: 'auth_failed',
          errorKind: BackendErrorKind.unauthorized,
          errorMessage: 'Authentication rejected (HTTP 401). Please check the Bearer token or device credentials in settings.',
        );
      } else if (kind == BackendErrorKind.forbidden) {
        return const ChatMessageResult(
          isSuccess: false,
          errorCategory: 'forbidden',
          errorKind: BackendErrorKind.forbidden,
          errorMessage: 'Access forbidden (HTTP 403). Workstation security policy rejected the request.',
        );
      } else if (kind == BackendErrorKind.rateLimited) {
        return const ChatMessageResult(
          isSuccess: false,
          errorCategory: 'rate_limited',
          errorKind: BackendErrorKind.rateLimited,
          errorMessage: 'Rate limited (HTTP 429). Please retry momentarily.',
        );
      } else if (kind == BackendErrorKind.unsupportedVersion) {
        return const ChatMessageResult(
          isSuccess: false,
          errorCategory: 'unsupported_version',
          errorKind: BackendErrorKind.unsupportedVersion,
          errorMessage: 'Client protocol version unsupported (HTTP 426).',
        );
      } else if (kind == BackendErrorKind.serverError) {
        return ChatMessageResult(
          isSuccess: false,
          errorCategory: 'server_error',
          errorKind: kind,
          errorMessage: 'Workstation processing error: $detail.',
        );
      } else {
        return ChatMessageResult(
          isSuccess: false,
          errorCategory: 'http_error',
          errorKind: kind,
          errorMessage: 'Workstation returned HTTP ${resp.statusCode}.',
        );
      }
    } on CleartextSecurityException catch (e) {
      lastErrorKind = BackendErrorKind.cleartextBlocked;
      return ChatMessageResult(
        isSuccess: false,
        errorCategory: 'cleartext_security',
        errorKind: BackendErrorKind.cleartextBlocked,
        errorMessage: e.message,
      );
    } on TimeoutException {
      if (isPrivateLan) {
        return ChatMessageResult(
          isSuccess: false,
          errorCategory: 'mobile_data_or_unreachable',
          errorMessage: 'Connection to laptop at $host timed out. If your phone is on mobile data, connect to the home Wi-Fi network or an authenticated VPN to reach the workstation.',
        );
      }
      return ChatMessageResult(
        isSuccess: false,
        errorCategory: 'timeout',
        errorMessage: 'Workstation connection timed out. Please ensure the backend is running.',
      );
    } catch (e) {
      final errStr = e.toString().toLowerCase();
      if (errStr.contains('connection refused') || errStr.contains('errno = 111')) {
        return ChatMessageResult(
          isSuccess: false,
          errorCategory: 'connection_refused',
          errorMessage: 'Connection refused at $host:${config.port}. The Windows laptop is reachable, but the J.A.R.V.I.S. backend service is stopped.',
        );
      } else if (errStr.contains('network is unreachable') || errStr.contains('failed host lookup') || errStr.contains('no route to host')) {
        if (isPrivateLan) {
          return ChatMessageResult(
            isSuccess: false,
            errorCategory: 'mobile_data_off_lan',
            errorMessage: 'Cannot route to private IP $host. Your phone is likely on cellular mobile data instead of the home Wi-Fi network.',
          );
        }
        return ChatMessageResult(
          isSuccess: false,
          errorCategory: 'unreachable',
          errorMessage: 'Cannot route to workstation at $host.',
        );
      }
      return ChatMessageResult(
        isSuccess: false,
        errorCategory: 'network_error',
        errorMessage: 'Network error reaching workstation: $e.',
      );
    }
  }

  /// Query backend /chat endpoint (returns response string or null for backward compatibility)
  Future<String?> sendChatMessage({
    required String message,
    String sessionId = 'companion-android',
  }) async {
    final res = await sendChatMessageDetailed(message: message, sessionId: sessionId);
    lastChatError = res.errorMessage;
    lastChatErrorCategory = res.errorCategory;
    return res.response;
  }

  /// Resolve a pending tool confirmation on the workstation (Approval / Rejection)
  Future<Map<String, dynamic>?> resolveConfirmation({
    required String confirmationId,
    required bool approved,
  }) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/confirmations/$confirmationId');
      final body = json.encode({'approved': approved});

      final resp = await _httpClient
          .post(uri, headers: _buildHeaders(), body: body)
          .timeout(const Duration(seconds: 15));

      if (resp.statusCode == 200) {
        return json.decode(resp.body) as Map<String, dynamic>;
      } else {
        return {'status': 'error', 'statusCode': resp.statusCode};
      }
    } catch (e) {
      return {'status': 'network_error', 'message': e.toString()};
    }
  }

  /// Fetch all active pending confirmations from backend
  Future<List<Map<String, dynamic>>> fetchPendingConfirmations() async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/confirmations/pending');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 5));

      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final list = data['pending'] as List<dynamic>? ?? [];
        return list.map((item) => item as Map<String, dynamic>).toList();
      }
    } catch (_) {}
    return [];
  }

  /// Fetch all notes from Windows backend
  /// Fetch incremental changes from cursor or revision sync endpoint (Phase 4 Task Y1)
  Future<Map<String, dynamic>?> fetchSyncChanges({String? since, int? sinceRev, int limit = 100}) async {
    try {
      final params = <String>[];
      if (sinceRev != null) {
        params.add('since_rev=$sinceRev');
      } else if (since != null && since.isNotEmpty) {
        params.add('since=$since');
      }
      if (limit != 100) {
        params.add('limit=$limit');
      }
      final query = params.isNotEmpty ? '?${params.join('&')}' : '';
      final uri = Uri.parse('${config.httpBaseUrl}/api/sync/changes$query');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 10));

      if (resp.statusCode == 200) {
        return json.decode(resp.body) as Map<String, dynamic>;
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Push changes with monotonic base_rev and op_id (Phase 4 Task Y1)
  Future<Map<String, dynamic>?> pushSync({
    List<Map<String, dynamic>> notes = const [],
    List<Map<String, dynamic>> reminders = const [],
    List<Map<String, dynamic>> tasks = const [],
    String device = 'phone',
  }) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/sync/push');
      final body = json.encode({
        'device': device,
        'notes': notes,
        'reminders': reminders,
        'tasks': tasks,
      });
      final resp = await _httpClient
          .post(uri, headers: _buildHeaders(), body: body)
          .timeout(const Duration(seconds: 10));

      if (resp.statusCode == 200) {
        return json.decode(resp.body) as Map<String, dynamic>;
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  Future<List<Map<String, dynamic>>?> fetchNotes({bool includeArchived = true}) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/notes?include_archived=$includeArchived');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 10));

      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final rawNotes = data['notes'] as List<dynamic>? ?? [];
        return rawNotes.map((e) => e as Map<String, dynamic>).toList();
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Push a single note to Windows backend
  Future<Map<String, dynamic>?> createOrUpdateNoteRemote(Map<String, dynamic> noteData) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/notes');
      final resp = await _httpClient
          .post(uri, headers: _buildHeaders(), body: json.encode(noteData))
          .timeout(const Duration(seconds: 10));

      if (resp.statusCode == 200) {
        return json.decode(resp.body) as Map<String, dynamic>;
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Delete note on Windows backend
  Future<bool> deleteNoteRemote(String noteId) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/notes/$noteId');
      final resp = await _httpClient
          .delete(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 10));
      return resp.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  /// Batch sync notes with Windows backend
  Future<List<Map<String, dynamic>>?> syncNotesBatch(List<Map<String, dynamic>> notesData) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/notes/sync');
      final resp = await _httpClient
          .post(
            uri,
            headers: _buildHeaders(),
            body: json.encode({'notes': notesData}),
          )
          .timeout(const Duration(seconds: 15));

      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final rawNotes = data['notes'] as List<dynamic>? ?? [];
        return rawNotes.map((e) => e as Map<String, dynamic>).toList();
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Fetch all reminders from Windows backend (DEF-SYNC-01)
  Future<List<Map<String, dynamic>>?> fetchReminders({String? status}) async {
    try {
      final query = status != null ? '?status=$status' : '';
      final uri = Uri.parse('${config.httpBaseUrl}/api/reminders$query');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 10));

      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final raw = data['reminders'] as List<dynamic>? ?? [];
        return raw.map((e) => e as Map<String, dynamic>).toList();
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Push a single reminder to Windows backend (DEF-SYNC-01)
  Future<Map<String, dynamic>?> createOrUpdateReminderRemote(Map<String, dynamic> reminderData) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/reminders');
      final resp = await _httpClient
          .post(uri, headers: _buildHeaders(), body: json.encode(reminderData))
          .timeout(const Duration(seconds: 10));

      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        return data['reminder'] as Map<String, dynamic>?;
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Delete reminder on Windows backend (DEF-SYNC-01)
  Future<bool> deleteReminderRemote(String reminderId) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/reminders/$reminderId');
      final resp = await _httpClient
          .delete(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 10));
      return resp.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  /// Batch sync reminders with Windows backend (DEF-SYNC-01)
  Future<List<Map<String, dynamic>>?> syncRemindersBatch(List<Map<String, dynamic>> remindersData) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/reminders/sync');
      final resp = await _httpClient
          .post(
            uri,
            headers: _buildHeaders(),
            body: json.encode({'reminders': remindersData}),
          )
          .timeout(const Duration(seconds: 15));

      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final raw = data['reminders'] as List<dynamic>? ?? [];
        return raw.map((e) => e as Map<String, dynamic>).toList();
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Fetch real Windows workstation CPU, RAM, Disk telemetry
  Future<Map<String, dynamic>?> fetchWorkstationMetrics() async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/workstation/metrics');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 6));
      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        return data['metrics'] as Map<String, dynamic>?;
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Fetch Windows Defender status & threat detection telemetry
  Future<Map<String, dynamic>?> fetchWorkstationSecurity() async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/workstation/security');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 8));
      if (resp.statusCode == 200) {
        return json.decode(resp.body) as Map<String, dynamic>;
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Trigger a quick Windows Defender scan
  Future<Map<String, dynamic>?> triggerWorkstationScan() async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/workstation/security/scan');
      final resp = await _httpClient
          .post(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode == 200) {
        return json.decode(resp.body) as Map<String, dynamic>;
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Fetch Windows storage analysis
  Future<Map<String, dynamic>?> fetchWorkstationStorageSummary() async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/workstation/storage_summary');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        return data['analysis'] as Map<String, dynamic>?;
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Preview safe junk storage cleanup
  Future<Map<String, dynamic>?> previewStorageClean([List<String>? categories]) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/workstation/clean_preview');
      final cats = categories ?? ['temp', 'prefetch', 'crash_dumps'];
      final resp = await _httpClient
          .post(uri, headers: _buildHeaders(), body: json.encode({'category_keys': cats}))
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        return data['preview'] as Map<String, dynamic>?;
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Fetch projects from project memory
  Future<List<Map<String, dynamic>>?> fetchProjects() async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/projects');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 6));
      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final raw = data['projects'] as List<dynamic>? ?? [];
        return raw.map((e) => e as Map<String, dynamic>).toList();
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Fetch facts for a specific project
  Future<List<Map<String, dynamic>>?> fetchProjectFacts(String projectPath, {String? kind}) async {
    try {
      var url = '${config.httpBaseUrl}/api/projects/facts?project_path=${Uri.encodeComponent(projectPath)}';
      if (kind != null) url += '&kind=${Uri.encodeComponent(kind)}';
      final uri = Uri.parse(url);
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 6));
      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final raw = data['facts'] as List<dynamic>? ?? [];
        return raw.map((e) => e as Map<String, dynamic>).toList();
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Fetch structured daily briefing
  Future<Map<String, dynamic>?> fetchDailyBriefing() async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/briefing');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 8));
      if (resp.statusCode == 200) {
        return json.decode(resp.body) as Map<String, dynamic>;
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Exchange a single-use desktop pairing code for a per-device credential.
  Future<PairingResult> pairDevice({
    required String endpointUrl,
    required String pairingCode,
    String? deviceName,
    String? challengeId,
  }) async {
    final cleanUrl = endpointUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (cleanUrl.isEmpty || pairingCode.trim().isEmpty) {
      return const PairingResult(
        isSuccess: false,
        errorKind: BackendErrorKind.invalidRequest,
        errorMessage: 'Endpoint URL and pairing code are required.',
      );
    }

    try {
      final devId = config.deviceId.isNotEmpty
          ? config.deviceId
          : (await secureStorage?.getOrCreateDeviceId() ?? '');
      final uri = Uri.parse('$cleanUrl/api/devices/pair/complete');
      final body = json.encode({
        'pairing_code': pairingCode.trim(),
        if (devId.isNotEmpty) 'device_id': devId,
        if (deviceName != null && deviceName.isNotEmpty) 'device_name': deviceName,
        'platform': 'android',
        if (challengeId != null && challengeId.isNotEmpty) 'challenge_id': challengeId,
      });

      final resp = await _httpClient
          .post(uri, headers: _buildHeaders(includeAuth: false), body: body)
          .timeout(const Duration(seconds: 8));
      lastStatusCode = resp.statusCode;

      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final enrolledId = (data['device_id'] as String?) ?? devId;
        final enrolledToken = (data['device_token'] as String?) ?? '';
        final principalId = data['principal_id'] as String?;
        final scopes = (data['scopes'] as List?)?.map((e) => e.toString()).toList() ?? const <String>[];

        if (enrolledToken.isEmpty || enrolledId.isEmpty) {
          return const PairingResult(
            isSuccess: false,
            errorKind: BackendErrorKind.serverError,
            errorMessage: 'Incomplete pairing response from backend.',
          );
        }

        config = config.copyWith(
          deviceId: enrolledId,
          deviceToken: enrolledToken,
          activeEndpoint: cleanUrl,
          requireVerifiedAuth: true,
        );
        await secureStorage?.saveDeviceId(enrolledId);
        await secureStorage?.saveDeviceToken(enrolledToken);
        _identityVerified = true;
        lastErrorKind = BackendErrorKind.none;

        return PairingResult(
          isSuccess: true,
          deviceId: enrolledId,
          principalId: principalId,
          scopes: scopes,
          statusCode: 200,
        );
      }

      String? errCode;
      String detail = 'Pairing failed (HTTP ${resp.statusCode}).';
      try {
        final err = json.decode(resp.body);
        if (err is Map) {
          errCode = err['error']?.toString();
          if (err['detail'] != null) detail = err['detail'].toString();
        }
      } catch (_) {}
      final kind = classifyHttpStatus(resp.statusCode, errCode);
      lastErrorKind = kind;
      return PairingResult(
        isSuccess: false,
        errorKind: kind,
        errorMessage: detail,
        statusCode: resp.statusCode,
      );
    } on CleartextSecurityException catch (e) {
      lastErrorKind = BackendErrorKind.cleartextBlocked;
      return PairingResult(
        isSuccess: false,
        errorKind: BackendErrorKind.cleartextBlocked,
        errorMessage: e.message,
      );
    } on TimeoutException {
      lastErrorKind = BackendErrorKind.timeout;
      return const PairingResult(
        isSuccess: false,
        errorKind: BackendErrorKind.timeout,
        errorMessage: 'Pairing request timed out.',
      );
    } catch (_) {
      lastErrorKind = BackendErrorKind.network;
      return const PairingResult(
        isSuccess: false,
        errorKind: BackendErrorKind.network,
        errorMessage: 'Network error during pairing.',
      );
    }
  }

  /// Disconnect cleanly and erase local credentials (optionally revoking device server-side).
  Future<void> logout({bool revokeRemote = false}) async {
    if (revokeRemote && config.deviceId.isNotEmpty && config.hasCredentials) {
      try {
        final uri = Uri.parse('${config.httpBaseUrl}/api/devices/${config.deviceId}/revoke');
        await _httpClient
            .post(
              uri,
              headers: _buildHeaders(),
              body: json.encode({'reason': 'user_logout'}),
            )
            .timeout(const Duration(seconds: 4));
      } catch (_) {}
    }

    await disconnectWebSocket();
    await secureStorage?.clearAuthCredentials();
    config = config.copyWith(
      apiToken: '',
      deviceToken: '',
      activeEndpoint: '',
    );
    _identityVerified = false;
    _activeMode = ConnectionMode.offline;
    _offlineQueue.clear();
    _seenEventIds.clear();
    _seenEventOrder.clear();
    _updateStatus(ConnectionStatus.disconnected);
  }

  /// Fetch principal-scoped conversation history for mobile continuity.
  Future<List<Map<String, dynamic>>> fetchSessionHistory({
    String? sessionId,
    int limit = 50,
  }) async {
    final effSess = sessionId ?? config.sessionId;
    try {
      final query = <String, String>{'limit': '$limit'};
      if (effSess.isNotEmpty) query['session_id'] = effSess;
      final uri = Uri.parse('${config.httpBaseUrl}/history').replace(queryParameters: query);
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 6));
      lastStatusCode = resp.statusCode;
      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final msgs = data['messages'] as List?;
        return msgs?.cast<Map<String, dynamic>>() ?? [];
      }
      lastErrorKind = classifyHttpStatus(resp.statusCode);
      if (resp.statusCode == 401) _updateStatus(ConnectionStatus.authError);
      return [];
    } catch (_) {
      return [];
    }
  }

  /// Fetch list of sessions accessible to the current authenticated principal.
  Future<List<Map<String, dynamic>>> fetchSessions() async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/sessions');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 6));
      lastStatusCode = resp.statusCode;
      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final list = data['sessions'] as List?;
        return list?.cast<Map<String, dynamic>>() ?? [];
      }
      lastErrorKind = classifyHttpStatus(resp.statusCode);
      return [];
    } catch (_) {
      return [];
    }
  }

  /// Fetch active/recent Phase 5 multi-step workflows visible to this companion.
  Future<List<Map<String, dynamic>>> fetchWorkflows({
    String? sessionId,
    String? status,
  }) async {
    try {
      final query = <String, String>{};
      if (sessionId != null && sessionId.isNotEmpty) query['session_id'] = sessionId;
      if (status != null && status.isNotEmpty) query['status'] = status;
      final uri = Uri.parse('${config.httpBaseUrl}/api/workflows')
          .replace(queryParameters: query.isEmpty ? null : query);
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 6));
      lastStatusCode = resp.statusCode;
      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final list = data['workflows'] as List?;
        return list?.cast<Map<String, dynamic>>() ?? [];
      }
      lastErrorKind = classifyHttpStatus(resp.statusCode);
      return [];
    } catch (_) {
      return [];
    }
  }

  /// Fetch detailed progress & verification status of a specific workflow.
  Future<Map<String, dynamic>?> fetchWorkflowStatus(String workflowId) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/workflows/$workflowId');
      final resp = await _httpClient
          .get(uri, headers: _buildHeaders())
          .timeout(const Duration(seconds: 6));
      lastStatusCode = resp.statusCode;
      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        return data['workflow'] as Map<String, dynamic>?;
      }
      lastErrorKind = classifyHttpStatus(resp.statusCode);
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Cancel an authorized active workflow cleanly from companion.
  Future<bool> cancelWorkflow(String workflowId) async {
    try {
      final uri = Uri.parse('${config.httpBaseUrl}/api/workflows/$workflowId/cancel');
      final resp = await _httpClient
          .post(uri, headers: _buildHeaders(), body: json.encode({}))
          .timeout(const Duration(seconds: 6));
      lastStatusCode = resp.statusCode;
      if (resp.statusCode == 200) {
        return true;
      }
      lastErrorKind = classifyHttpStatus(resp.statusCode);
      return false;
    } catch (_) {
      return false;
    }
  }

  /// Queue only explicit idempotent offline operations (notes/reminders sync).
  /// Refuses silent queuing of confirmations or mutating tool commands.
  void enqueueSafeOfflineOperation(OfflinePendingOperation op) {
    final k = op.kind.toLowerCase();
    if (k.contains('confirm') || k.contains('tool') || k.contains('exec')) {
      throw StateError(
        'Refusing to auto-queue mutating/confirmation operation "${op.kind}" while offline.',
      );
    }
    _offlineQueue.removeWhere((item) => item.id == op.id);
    _offlineQueue.add(op);
  }

  /// Connect to backend WebSocket for live bidirectional exchange with
  /// generation guard, bounded exponential backoff, heartbeat ping, and dedupe.
  Future<void> connectWebSocket({bool autoReconnect = true}) async {
    _manualDisconnect = false;
    _reconnectAttempts = 0;
    await _openWebSocket(autoReconnect: autoReconnect, isReconnect: false);
  }

  Future<void> _openWebSocket({
    required bool autoReconnect,
    required bool isReconnect,
  }) async {
    if (_disposed || _manualDisconnect) return;

    final uri = Uri.parse(config.wsBaseUrl);
    final isSecureWs = uri.scheme == 'wss';
    if (!config.isLanEnabled && !isSecureWs && config.remoteEndpoint.isEmpty) {
      _updateStatus(ConnectionStatus.disconnected);
      return;
    }

    if (config.requireVerifiedAuth && !config.hasCredentials) {
      lastErrorKind = BackendErrorKind.unauthorized;
      _updateStatus(ConnectionStatus.authError);
      return;
    }

    final gen = ++_wsGeneration;
    _reconnectTimer?.cancel();
    _reconnectTimer = null;
    _heartbeatTimer?.cancel();
    _heartbeatTimer = null;

    await _wsSubscription?.cancel();
    _wsSubscription = null;
    try {
      await _wsChannel?.sink.close();
    } catch (_) {}
    _wsChannel = null;

    _updateStatus(ConnectionStatus.connecting);

    try {
      if (config.useTls && uri.scheme != 'wss') {
        throw CleartextSecurityException(
          'TLS is required by configuration; refusing insecure ${uri.scheme} WebSocket downgrade ($uri).',
          url: uri.toString(),
        );
      }
      CleartextGuard.validateUrl(uri);

      final wsHeaders = <String, dynamic>{
        'Origin': config.httpBaseUrl,
        'X-Device': 'phone',
        if (config.deviceId.isNotEmpty) 'X-Jarvis-Device-ID': config.deviceId,
        if (config.sessionId.isNotEmpty) 'X-Session-ID': config.sessionId,
        if (config.effectiveAuthToken.isNotEmpty)
          'Authorization': 'Bearer ${config.effectiveAuthToken}',
      };

      final channel = _wsConnector(uri, headers: wsHeaders);
      if (gen != _wsGeneration || _disposed || _manualDisconnect) {
        try {
          await channel.sink.close();
        } catch (_) {}
        return;
      }

      _wsChannel = channel;
      _lastPongAt = DateTime.now();
      _reconnectAttempts = 0;
      if (isReconnect) {
        _reconnectCount += 1;
      }

      _updateStatus(ConnectionStatus.connected);

      // Authenticate via frame payload as well (never via URL query params)
      if (config.hasCredentials) {
        channel.sink.add(json.encode({
          'type': 'auth',
          'token': config.effectiveAuthToken,
          if (config.deviceId.isNotEmpty) 'device_id': config.deviceId,
          if (config.sessionId.isNotEmpty) 'session_id': config.sessionId,
        }));
      }

      _startHeartbeat(gen, channel, autoReconnect: autoReconnect);

      _wsSubscription = channel.stream.listen(
        (data) {
          if (gen != _wsGeneration || _disposed) return;
          _lastPongAt = DateTime.now();
          try {
            final parsed = json.decode(data.toString()) as Map<String, dynamic>;
            if (_isDuplicateEvent(parsed)) return;

            final type = parsed['type'];
            final msgTraceId = parsed['trace_id']?.toString();
            if (type == 'chat_token' &&
                msgTraceId != null &&
                _terminatedTraceIds.contains(msgTraceId)) {
              // Drop late/out-of-order tokens belonging to an already closed/interrupted stream
              return;
            }
            if (type == 'auth_success') {
              _updateStatus(ConnectionStatus.authenticated);
            } else if (type == 'auth_error') {
              _manualDisconnect = true;
              final code = parsed['code']?.toString() ?? '';
              lastErrorKind = classifyHttpStatus(401, code);
              lastChatError = parsed['message']?.toString();
              _heartbeatTimer?.cancel();
              _reconnectTimer?.cancel();
              _updateStatus(ConnectionStatus.authError);
              if (!_messagesController.isClosed) _messagesController.add(parsed);
              return;
            } else if (type == 'chat_stream_start') {
              _activeStreamTraceId = msgTraceId;
              _activeStreamInterrupted = false;
            } else if (type == 'chat_interrupted' ||
                type == 'chat_stream_cancelled' ||
                type == 'cancelled' ||
                type == 'chat_error') {
              _markTraceTerminated(msgTraceId ?? _activeStreamTraceId);
              _activeStreamInterrupted = true;
              _activeStreamTraceId = null;
            } else if (type == 'chat_stream_end' || type == 'chat_complete') {
              _markTraceTerminated(msgTraceId ?? _activeStreamTraceId);
              _activeStreamInterrupted = false;
              _activeStreamTraceId = null;
            } else if (type == 'confirmation_request') {
              if (!_confirmationsController.isClosed) {
                _confirmationsController.add(parsed);
              }
            } else if (type == 'cancellation') {
              _markTraceTerminated(_activeStreamTraceId);
              if (!_confirmationsController.isClosed) {
                _confirmationsController.add({'type': 'cancellation'});
              }
            } else if (type == 'pong') {
              _lastPongAt = DateTime.now();
            }
            if (!_messagesController.isClosed) {
              _messagesController.add(parsed);
            }
          } catch (_) {}
        },
        onError: (err) {
          if (gen != _wsGeneration || _disposed) return;
          _heartbeatTimer?.cancel();
          if (_activeStreamTraceId != null) {
            _activeStreamInterrupted = true;
          }
          _updateStatus(ConnectionStatus.error);
          if (autoReconnect && !_manualDisconnect) {
            _scheduleReconnect(gen);
          }
        },
        onDone: () {
          if (gen != _wsGeneration || _disposed) return;
          _heartbeatTimer?.cancel();
          if (_status == ConnectionStatus.authError) return;
          if (_activeStreamTraceId != null) {
            _activeStreamInterrupted = true;
          }
          _updateStatus(ConnectionStatus.disconnected);
          if (autoReconnect && !_manualDisconnect) {
            _scheduleReconnect(gen);
          }
        },
      );
    } on CleartextSecurityException catch (e) {
      if (gen != _wsGeneration || _disposed) return;
      _updateStatus(ConnectionStatus.error);
      lastChatError = e.message;
      lastChatErrorCategory = 'cleartext_security';
      lastErrorKind = BackendErrorKind.cleartextBlocked;
    } catch (_) {
      if (gen != _wsGeneration || _disposed) return;
      _updateStatus(ConnectionStatus.error);
      if (autoReconnect && !_manualDisconnect) {
        _scheduleReconnect(gen);
      }
    }
  }

  void _startHeartbeat(
    int gen,
    WebSocketChannel channel, {
    required bool autoReconnect,
  }) {
    _heartbeatTimer?.cancel();
    if (heartbeatInterval <= Duration.zero) return;
    _heartbeatTimer = Timer.periodic(heartbeatInterval, (_) {
      if (gen != _wsGeneration || _disposed || _manualDisconnect) return;
      final last = _lastPongAt;
      if (last != null &&
          pongTimeout > Duration.zero &&
          DateTime.now().difference(last) > pongTimeout) {
        _heartbeatTimer?.cancel();
        try {
          channel.sink.close();
        } catch (_) {}
        if (autoReconnect) {
          _scheduleReconnect(gen);
        }
        return;
      }
      try {
        channel.sink.add(json.encode({
          'type': 'ping',
          'session_id': config.sessionId,
          'timestamp': DateTime.now().toUtc().toIso8601String(),
        }));
      } catch (_) {
        _heartbeatTimer?.cancel();
        if (autoReconnect) {
          _scheduleReconnect(gen);
        }
      }
    });
  }

  void _scheduleReconnect(int gen) {
    if (_disposed ||
        _manualDisconnect ||
        gen != _wsGeneration ||
        _status == ConnectionStatus.authError ||
        _reconnectAttempts >= maxReconnectAttempts) {
      return;
    }
    _reconnectTimer?.cancel();
    final attempt = _reconnectAttempts;
    _reconnectAttempts += 1;
    final expMs = baseReconnectDelay.inMilliseconds * (1 << min(attempt, 6));
    final jitterMs = Random().nextInt(max(1, min(250, baseReconnectDelay.inMilliseconds)));
    final delayMs = min(30000, expMs + jitterMs);

    _reconnectTimer = Timer(Duration(milliseconds: delayMs), () {
      if (_disposed || _manualDisconnect || gen != _wsGeneration) return;
      _openWebSocket(autoReconnect: true, isReconnect: true);
    });
  }

  bool _isDuplicateEvent(Map<String, dynamic> parsed) {
    final type = parsed['type']?.toString() ?? '';
    String? key;
    if (parsed['event_id'] != null) {
      key = 'evt:${parsed['event_id']}';
    } else if (type == 'confirmation_request' && parsed['confirmation_id'] != null) {
      key = 'conf:${parsed['confirmation_id']}';
    } else if ((type == 'message' || type == 'workflow_update') &&
        parsed['trace_id'] != null) {
      key = '$type:${parsed['trace_id']}';
    }
    if (key == null || key.isEmpty) return false;

    if (_seenEventIds.contains(key)) {
      return true;
    }
    _seenEventIds.add(key);
    _seenEventOrder.addLast(key);
    while (_seenEventOrder.length > maxEventCacheSize) {
      final oldest = _seenEventOrder.removeFirst();
      _seenEventIds.remove(oldest);
    }
    return false;
  }

  /// Send a JSON frame over the active WebSocket if connected.
  bool sendWebSocketMessage(Map<String, dynamic> payload) {
    final ch = _wsChannel;
    if (ch == null) return false;
    try {
      ch.sink.add(json.encode(payload));
      return true;
    } catch (_) {
      return false;
    }
  }

  Future<void> disconnectWebSocket() async {
    _manualDisconnect = true;
    _wsGeneration += 1;
    _reconnectTimer?.cancel();
    _reconnectTimer = null;
    _heartbeatTimer?.cancel();
    _heartbeatTimer = null;
    await _wsSubscription?.cancel();
    _wsSubscription = null;
    try {
      await _wsChannel?.sink.close();
    } catch (_) {}
    _wsChannel = null;
  }

  void _markTraceTerminated(String? traceId) {
    if (traceId == null || traceId.isEmpty) return;
    if (_terminatedTraceIds.add(traceId)) {
      _terminatedTraceOrder.addLast(traceId);
      while (_terminatedTraceOrder.length > 100) {
        _terminatedTraceIds.remove(_terminatedTraceOrder.removeFirst());
      }
    }
  }

  void _updateStatus(ConnectionStatus newStatus) {
    if (_disposed) return;
    _status = newStatus;
    if (!_statusController.isClosed) {
      _statusController.add(_status);
    }
  }

  void dispose() {
    _disposed = true;
    disconnectWebSocket();
    _statusController.close();
    _messagesController.close();
    _confirmationsController.close();
    _httpClient.close();
  }
}
