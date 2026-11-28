import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;
import 'package:web_socket_channel/web_socket_channel.dart';
import '../models/connection_config.dart';
import 'cleartext_guard.dart';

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

class ConnectionTestResult {
  final bool isSuccess;
  final int statusCode;
  final String message;
  final int latencyMs;
  final Map<String, dynamic>? data;

  const ConnectionTestResult({
    required this.isSuccess,
    this.statusCode = 0,
    required this.message,
    this.latencyMs = 0,
    this.data,
  });
}

class ChatMessageResult {
  final bool isSuccess;
  final String? response;
  final String? errorMessage;
  final String? errorCategory;

  const ChatMessageResult({
    required this.isSuccess,
    this.response,
    this.errorMessage,
    this.errorCategory,
  });
}

class BackendClient {
  ConnectionConfig config;
  final http.Client _httpClient;
  WebSocketChannel? _wsChannel;
  StreamSubscription? _wsSubscription;
  ConnectionStatus _status = ConnectionStatus.disconnected;

  final StreamController<ConnectionStatus> _statusController =
      StreamController<ConnectionStatus>.broadcast();
  final StreamController<Map<String, dynamic>> _messagesController =
      StreamController<Map<String, dynamic>>.broadcast();
  final StreamController<Map<String, dynamic>> _confirmationsController =
      StreamController<Map<String, dynamic>>.broadcast();

  String? lastChatError;
  String? lastChatErrorCategory;

  ConnectionMode _activeMode = ConnectionMode.offline;
  ConnectionMode get activeMode => _activeMode;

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

  Future<bool> probeConnectionWithFailover({
    Duration lanTimeout = const Duration(milliseconds: 1500),
    Duration remoteTimeout = const Duration(milliseconds: 3000),
    Future<void> Function()? onReconnected,
  }) async {
    final priorMode = _activeMode;
    _status = ConnectionStatus.connecting;
    _statusController.add(_status);

    // 1. Try LAN first (fast 1.5s timeout)
    try {
      final lanUri = Uri.parse('${config.lanBaseUrl}/status');
      // Unauthenticated discovery: NEVER send auth headers during probing
      final resp = await _httpClient
          .get(lanUri, headers: _buildHeaders(includeAuth: false))
          .timeout(lanTimeout);
      if (resp.statusCode == 200) {
        // Treat /status as untrusted discovery: verify server identity via challenge-response before trusting
        final identityVerified = config.apiToken.isEmpty
            ? true
            : await verifyServerIdentity(
                config.lanBaseUrl,
                timeout: lanTimeout,
              );

        if (identityVerified) {
          config = config.copyWith(activeEndpoint: config.lanBaseUrl);
          _activeMode = ConnectionMode.lan;
          _status = ConnectionStatus.connectedLan;
          _statusController.add(_status);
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
          final identityVerified = config.apiToken.isEmpty
              ? true
              : await verifyServerIdentity(
                  remoteBase,
                  timeout: remoteTimeout,
                );

          if (identityVerified) {
            config = config.copyWith(activeEndpoint: remoteBase);
            _activeMode = ConnectionMode.remote;
            _status = ConnectionStatus.connectedRemote;
            _statusController.add(_status);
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
        return false;
      } catch (_) {}
    }

    _activeMode = ConnectionMode.offline;
    config = config.copyWith(activeEndpoint: '');
    _status = ConnectionStatus.disconnected;
    _statusController.add(_status);
    return false;
  }

  BackendClient({
    ConnectionConfig? config,
    http.Client? httpClient,
  })  : config = config ?? const ConnectionConfig(),
        _httpClient = GuardedHttpClient(httpClient);

  ConnectionStatus get status => _status;
  Stream<ConnectionStatus> get statusStream => _statusController.stream;
  Stream<Map<String, dynamic>> get messageStream => _messagesController.stream;
  Stream<Map<String, dynamic>> get confirmationStream => _confirmationsController.stream;

  Map<String, String> _buildHeaders({bool includeAuth = true}) {
    final headers = <String, String>{
      'Content-Type': 'application/json',
      'Origin': config.httpBaseUrl,
      'X-Device': 'phone',
    };
    if (includeAuth && config.apiToken.isNotEmpty) {
      headers['Authorization'] = 'Bearer ${config.apiToken}';
    }
    return headers;
  }

  /// Securely validates the server's identity using challenge-response.
  /// Never sends Bearer tokens or secrets during identity discovery.
  Future<bool> verifyServerIdentity(String baseUrl, {Duration timeout = const Duration(seconds: 2)}) async {
    final cleanBase = baseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (cleanBase.isEmpty) return false;

    // If no token is configured, basic connectivity suffices since no secrets exist to protect
    if (config.apiToken.isEmpty) {
      try {
        final statusUri = Uri.parse('/status');
        final resp = await _httpClient
            .get(statusUri, headers: _buildHeaders(includeAuth: false))
            .timeout(timeout);
        return resp.statusCode == 200;
      } catch (_) {
        return false;
      }
    }

    try {
      // 1. Generate random 16-byte nonce
      final rand = Random.secure();
      final nonceBytes = List<int>.generate(16, (_) => rand.nextInt(256));
      final nonce = nonceBytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();

      // 2. Request challenge proof from server WITHOUT auth headers
      final challengeUri = Uri.parse('$cleanBase/api/auth/challenge');
      final resp = await _httpClient.post(
        challengeUri,
        headers: _buildHeaders(includeAuth: false),
        body: json.encode({'nonce': nonce}),
      ).timeout(timeout);

      if (resp.statusCode != 200) return false;

      final data = json.decode(resp.body) as Map<String, dynamic>;
      final serverId = data['server_id'] as String?;
      final serverProof = data['proof'] as String?;

      if (serverId != 'jarvis-backend' || serverProof == null) {
        return false;
      }

      // 3. Compute expected HMAC-SHA256 proof locally using our secret apiToken
      final hmac = Hmac(sha256, utf8.encode(config.apiToken));
      final expectedDigest = hmac.convert(utf8.encode(nonce)).toString();

      // 4. Validate that server proof matches expected proof
      return serverProof.toLowerCase() == expectedDigest.toLowerCase();
    } catch (_) {
      return false;
    }
  }

  /// Comprehensive workstation connection and authentication test
  Future<ConnectionTestResult> testConnection() async {
    final sw = Stopwatch()..start();
    try {
      // First attempt the authenticated verification endpoint
      final verifyUri = Uri.parse('${config.httpBaseUrl}/api/auth/verify');
      final resp = await _httpClient
          .get(verifyUri, headers: _buildHeaders(includeAuth: true))
          .timeout(const Duration(seconds: 4));
      sw.stop();

      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        return ConnectionTestResult(
          isSuccess: true,
          statusCode: 200,
          latencyMs: sw.elapsedMilliseconds,
          message: 'Connected & Authenticated (${sw.elapsedMilliseconds}ms): Linked to ${data['engine'] ?? 'J.A.R.V.I.S.'} backend',
          data: data,
        );
      } else if (resp.statusCode == 401) {
        return ConnectionTestResult(
          isSuccess: false,
          statusCode: 401,
          latencyMs: sw.elapsedMilliseconds,
          message: 'Authentication failed (401): Workstation rejected the Bearer token. Ensure JARVIS_API_KEY matches in .env.',
        );
      } else if (resp.statusCode == 403) {
        return ConnectionTestResult(
          isSuccess: false,
          statusCode: 403,
          latencyMs: sw.elapsedMilliseconds,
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
          if (data['authenticated'] == false) {
            return ConnectionTestResult(
              isSuccess: false,
              statusCode: 401,
              latencyMs: sw.elapsedMilliseconds,
              message: 'Authentication failed: Bearer token is invalid.',
            );
          }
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

  /// Query backend /chat endpoint with detailed error diagnostics
  Future<ChatMessageResult> sendChatMessageDetailed({
    required String message,
    String sessionId = 'companion-android',
  }) async {
    final host = config.host.trim();
    final isPrivateLan = host.startsWith('192.168.') ||
        host.startsWith('10.') ||
        RegExp(r'^172\.(1[6-9]|2[0-9]|3[0-1])\.').hasMatch(host);

    try {
      final uri = Uri.parse('${config.httpBaseUrl}/chat');
      final body = json.encode({
        'message': message,
        'session_id': sessionId,
      });

      final resp = await _httpClient
          .post(uri, headers: _buildHeaders(), body: body)
          .timeout(const Duration(seconds: 35));

      if (resp.statusCode == 200) {
        final data = json.decode(resp.body) as Map<String, dynamic>;
        final reply = data['response'] as String?;
        return ChatMessageResult(
          isSuccess: true,
          response: reply,
        );
      } else if (resp.statusCode == 401) {
        return const ChatMessageResult(
          isSuccess: false,
          errorCategory: 'auth_failed',
          errorMessage: 'Authentication rejected (HTTP 401). Please check the Bearer token in settings.',
        );
      } else if (resp.statusCode == 403) {
        return const ChatMessageResult(
          isSuccess: false,
          errorCategory: 'forbidden',
          errorMessage: 'Access forbidden (HTTP 403). Workstation security policy rejected the request origin.',
        );
      } else if (resp.statusCode == 503 || resp.statusCode == 500) {
        String detail = 'Server returned HTTP ${resp.statusCode}';
        try {
          final errData = json.decode(resp.body);
          if (errData is Map && errData['detail'] != null) {
            detail = errData['detail'].toString();
          }
        } catch (_) {}
        return ChatMessageResult(
          isSuccess: false,
          errorCategory: 'server_error',
          errorMessage: 'Workstation processing error: $detail.',
        );
      } else {
        return ChatMessageResult(
          isSuccess: false,
          errorCategory: 'http_error',
          errorMessage: 'Workstation returned HTTP ${resp.statusCode}.',
        );
      }
    } on CleartextSecurityException catch (e) {
      return ChatMessageResult(
        isSuccess: false,
        errorCategory: 'cleartext_security',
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

  /// Connect to backend WebSocket for live bidirectional exchange
  Future<void> connectWebSocket() async {
    if (!config.isLanEnabled) {
      _updateStatus(ConnectionStatus.disconnected);
      return;
    }

    _updateStatus(ConnectionStatus.connecting);
    await disconnectWebSocket();

    try {
      final uri = Uri.parse(config.wsBaseUrl);
      CleartextGuard.validateUrl(uri);
      _wsChannel = WebSocketChannel.connect(uri);

      _updateStatus(ConnectionStatus.connected);

      // Authenticate via frame payload (never via URL query params)
      if (config.apiToken.isNotEmpty) {
        _wsChannel!.sink.add(json.encode({
          'type': 'auth',
          'token': config.apiToken,
        }));
      }

      _wsSubscription = _wsChannel!.stream.listen(
        (data) {
          try {
            final parsed = json.decode(data.toString()) as Map<String, dynamic>;
            final type = parsed['type'];
            if (type == 'auth_success') {
              _updateStatus(ConnectionStatus.authenticated);
            } else if (type == 'auth_error') {
              _updateStatus(ConnectionStatus.authError);
            } else if (type == 'confirmation_request') {
              _confirmationsController.add(parsed);
            } else if (type == 'cancellation') {
              _confirmationsController.add({'type': 'cancellation'});
            }
            _messagesController.add(parsed);
          } catch (_) {}
        },
        onError: (err) {
          _updateStatus(ConnectionStatus.error);
        },
        onDone: () {
          _updateStatus(ConnectionStatus.disconnected);
        },
      );
    } on CleartextSecurityException catch (e) {
      _updateStatus(ConnectionStatus.error);
      lastChatError = e.message;
      lastChatErrorCategory = 'cleartext_security';
    } catch (_) {
      _updateStatus(ConnectionStatus.error);
    }
  }

  Future<void> disconnectWebSocket() async {
    await _wsSubscription?.cancel();
    _wsSubscription = null;
    await _wsChannel?.sink.close();
    _wsChannel = null;
  }

  void _updateStatus(ConnectionStatus newStatus) {
    _status = newStatus;
    _statusController.add(_status);
  }

  void dispose() {
    disconnectWebSocket();
    _statusController.close();
    _messagesController.close();
    _confirmationsController.close();
    _httpClient.close();
  }
}
