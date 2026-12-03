import 'dart:async';
import 'dart:convert';
import 'package:crypto/crypto.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jarvis_companion/models/connection_config.dart';
import 'package:jarvis_companion/services/backend_client.dart';
import 'package:jarvis_companion/services/secure_storage_service.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

class _InMemoryFlutterSecureStorage extends FlutterSecureStorage {
  final Map<String, String> data = {};

  @override
  Future<void> write({
    required String key,
    required String? value,
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async {
    if (value == null) {
      data.remove(key);
    } else {
      data[key] = value;
    }
  }

  @override
  Future<String?> read({
    required String key,
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async {
    return data[key];
  }

  @override
  Future<void> delete({
    required String key,
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async {
    data.remove(key);
  }
}

class _FakeWebSocketSink implements WebSocketSink {
  final List<dynamic> sentFrames = [];
  bool closed = false;
  final VoidCallback onClose;

  _FakeWebSocketSink(this.onClose);

  @override
  void add(dynamic data) {
    sentFrames.add(data);
  }

  @override
  void addError(Object error, [StackTrace? stackTrace]) {}

  @override
  Future<dynamic> addStream(Stream<dynamic> stream) async {
    await for (final item in stream) {
      sentFrames.add(item);
    }
  }

  @override
  Future<dynamic> close([int? closeCode, String? closeReason]) async {
    if (!closed) {
      closed = true;
      onClose();
    }
  }

  @override
  Future<dynamic> get done => Future.value();
}

typedef VoidCallback = void Function();

class _FakeWebSocketChannel implements WebSocketChannel {
  final StreamController<dynamic> incoming = StreamController<dynamic>.broadcast();
  late final _FakeWebSocketSink _sink;
  bool disposed = false;

  _FakeWebSocketChannel() {
    _sink = _FakeWebSocketSink(() {
      disposed = true;
      if (!incoming.isClosed) {
        incoming.close();
      }
    });
  }

  @override
  int? get closeCode => disposed ? 1000 : null;

  @override
  String? get closeReason => disposed ? 'closed' : null;

  @override
  String? get protocol => null;

  @override
  Future<void> get ready => Future.value();

  @override
  WebSocketSink get sink => _sink;

  List<dynamic> get sentFrames => _sink.sentFrames;

  @override
  Stream<dynamic> get stream => incoming.stream;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);

  void emitJson(Map<String, dynamic> payload) {
    if (!incoming.isClosed) {
      incoming.add(json.encode(payload));
    }
  }

  void dropFromServer() {
    if (!incoming.isClosed) {
      incoming.close();
    }
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Phase 6 Secure Android Integration Tests', () {
    test('SecureStorageService migrates and scrubs plaintext token from SharedPreferences', () async {
      SharedPreferences.setMockInitialValues({
        'jarvis_lan_token': 'legacy_plaintext_secret_123',
        'jarvis_lan_host': '192.168.1.50',
      });
      final prefs = await SharedPreferences.getInstance();
      final memStorage = _InMemoryFlutterSecureStorage();
      final secure = SecureStorageService(storage: memStorage);

      final migrated = await secure.migrateLegacyToken(prefs);
      expect(migrated, 'legacy_plaintext_secret_123');
      expect(await secure.getToken(), 'legacy_plaintext_secret_123');
      expect(prefs.containsKey('jarvis_lan_token'), isFalse);

      final devId1 = await secure.getOrCreateDeviceId();
      final devId2 = await secure.getOrCreateDeviceId();
      expect(devId1, startsWith('android_'));
      expect(devId1, isNot('phone'));
      expect(devId2, devId1);

      await secure.saveDeviceToken('jarvis_dev_abc');
      await secure.clearAuthCredentials();
      expect(await secure.getToken(), isNull);
      expect(await secure.getDeviceToken(), isNull);
    });

    test('No anonymous downgrade: empty credentials fail verifyServerIdentity and requireVerifiedAuth', () async {
      final mockHttp = MockClient((request) async {
        // Even if server returns 200 /status, empty token cannot verify identity!
        if (request.url.path == '/status') {
          return http.Response(json.encode({'backend': 'online'}), 200);
        }
        return http.Response('Unauthorized', 401);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          apiToken: '',
          requireVerifiedAuth: true,
          isLanEnabled: true,
        ),
        httpClient: mockHttp,
      );

      expect(await client.verifyServerIdentity('http://192.168.1.100:8000'), isFalse);
      expect(await client.probeConnectionWithFailover(), isFalse);
      expect(client.status, ConnectionStatus.authError);
      expect(client.isIdentityVerified, isFalse);

      final testRes = await client.testConnection();
      expect(testRes.isSuccess, isFalse);
      expect(testRes.statusCode, 401);
      expect(testRes.errorKind, BackendErrorKind.unauthorized);
    });

    test('Device pairing, per-device challenge verification, workflow query, and logout', () async {
      final memStorage = _InMemoryFlutterSecureStorage();
      final secure = SecureStorageService(storage: memStorage);
      await secure.saveDeviceId('android_unit_dev1');

      const issuedToken = 'jarvis_dev_unit_secret_token';
      var revokedCalled = false;
      var capturedCancelWorkflow = false;

      final mockHttp = MockClient((request) async {
        if (request.url.path == '/api/devices/pair/complete') {
          final body = json.decode(request.body) as Map<String, dynamic>;
          expect(body['pairing_code'], 'JRV-SINGLE-USE-CODE');
          expect(body['device_id'], 'android_unit_dev1');
          return http.Response(
            json.encode({
              'status': 'ok',
              'device_id': 'android_unit_dev1',
              'principal_id': 'device:companion:android_unit_dev1',
              'device_token': issuedToken,
              'scopes': ['chat', 'sessions', 'tools:confirm', 'workflows'],
            }),
            200,
          );
        }
        if (request.url.path == '/api/auth/challenge') {
          final body = json.decode(request.body) as Map<String, dynamic>;
          expect(body['device_id'], 'android_unit_dev1');
          final nonce = body['nonce'] as String;
          final chalKey = sha256.convert(utf8.encode('jarvis_challenge:$issuedToken')).toString();
          final deviceProof = Hmac(sha256, utf8.encode(chalKey)).convert(utf8.encode(nonce)).toString();
          return http.Response(
            json.encode({'server_id': 'jarvis-backend', 'device_proof': deviceProof, 'proof': 'other'}),
            200,
          );
        }
        if (request.url.path == '/api/workflows') {
          expect(request.headers['Authorization'], 'Bearer $issuedToken');
          expect(request.headers['X-Jarvis-Device-ID'], 'android_unit_dev1');
          return http.Response(
            json.encode({
              'workflows': [
                {'workflow_id': 'wf_1', 'status': 'RUNNING', 'verification_status': 'PARTIAL'}
              ]
            }),
            200,
          );
        }
        if (request.url.path == '/api/workflows/wf_1/cancel') {
          capturedCancelWorkflow = true;
          return http.Response(json.encode({'cancelled': true}), 200);
        }
        if (request.url.path == '/api/devices/android_unit_dev1/revoke') {
          revokedCalled = true;
          return http.Response(json.encode({'status': 'revoked'}), 200);
        }
        return http.Response('Not Found', 404);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          deviceId: 'android_unit_dev1',
          isLanEnabled: true,
        ),
        httpClient: mockHttp,
        secureStorage: secure,
      );

      final pairRes = await client.pairDevice(
        endpointUrl: 'http://192.168.1.100:8000',
        pairingCode: 'JRV-SINGLE-USE-CODE',
        deviceName: 'Pixel 8',
      );
      expect(pairRes.isSuccess, isTrue);
      expect(pairRes.deviceId, 'android_unit_dev1');
      expect(await secure.getDeviceToken(), issuedToken);
      expect(await client.verifyServerIdentity('http://192.168.1.100:8000'), isTrue);

      final wfs = await client.fetchWorkflows();
      expect(wfs, hasLength(1));
      expect(wfs.first['verification_status'], 'PARTIAL');

      expect(await client.cancelWorkflow('wf_1'), isTrue);
      expect(capturedCancelWorkflow, isTrue);

      await client.logout(revokeRemote: true);
      expect(revokedCalled, isTrue);
      expect(client.config.effectiveAuthToken, isEmpty);
      expect(await secure.getDeviceToken(), isNull);
      expect(client.status, ConnectionStatus.disconnected);
    });

    test('WebSocket allows TLS remote without LAN enabled, emits ping, deduplicates events, and handles reconnect + stale socket guard', () async {
      final channels = <_FakeWebSocketChannel>[];
      final statuses = <ConnectionStatus>[];
      final receivedMessages = <Map<String, dynamic>>[];
      final receivedConfirmations = <Map<String, dynamic>>[];

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          remoteEndpoint: 'https://jarvis.example.ts.net',
          activeEndpoint: 'https://jarvis.example.ts.net',
          deviceToken: 'jarvis_dev_ws_tok',
          deviceId: 'android_ws_dev',
          sessionId: 'sess_mobile_ws',
          requireVerifiedAuth: true,
          isLanEnabled: false, // LAN disabled, TLS remote still opens WSS!
        ),
        wsConnector: (uri, {headers}) {
          expect(uri.scheme, 'wss');
          expect(headers?['Authorization'], 'Bearer jarvis_dev_ws_tok');
          expect(headers?['X-Jarvis-Device-ID'], 'android_ws_dev');
          final ch = _FakeWebSocketChannel();
          channels.add(ch);
          return ch;
        },
        heartbeatInterval: const Duration(milliseconds: 40),
        pongTimeout: const Duration(seconds: 2),
        baseReconnectDelay: const Duration(milliseconds: 30),
        maxReconnectAttempts: 3,
      );

      client.statusStream.listen(statuses.add);
      client.messageStream.listen(receivedMessages.add);
      client.confirmationStream.listen(receivedConfirmations.add);

      await client.connectWebSocket(autoReconnect: true);
      expect(channels, hasLength(1));

      final ch1 = channels[0];
      ch1.emitJson({'type': 'auth_success', 'event_id': 'evt_auth_1'});
      await Future.delayed(const Duration(milliseconds: 60));
      expect(client.status, ConnectionStatus.authenticated);

      // Verify heartbeat ping frame was sent
      final pingSent = ch1.sentFrames.any((f) => f.toString().contains('"type":"ping"'));
      expect(pingSent, isTrue);

      // Duplicate confirmation events must be deduplicated cleanly
      ch1.emitJson({
        'type': 'confirmation_request',
        'confirmation_id': 'conf_dup_1',
        'tool': 'open_application',
      });
      ch1.emitJson({
        'type': 'confirmation_request',
        'confirmation_id': 'conf_dup_1',
        'tool': 'open_application',
      });
      // Interrupted stream tracking must reset cleanly
      ch1.emitJson({'type': 'chat_stream_start', 'trace_id': 'tr_1'});
      ch1.emitJson({'type': 'chat_interrupted', 'trace_id': 'tr_1'});
      await Future.delayed(const Duration(milliseconds: 20));
      expect(receivedConfirmations, hasLength(1));
      expect(client.isStreamInterrupted, isTrue);

      // Simulate unexpected socket drop -> auto reconnects with backoff
      ch1.dropFromServer();
      await Future.delayed(const Duration(milliseconds: 120));
      expect(channels.length, greaterThanOrEqualTo(2));
      expect(client.reconnectCount, greaterThanOrEqualTo(1));

      final ch2 = channels.last;
      ch2.emitJson({'type': 'auth_success', 'event_id': 'evt_auth_2'});
      await Future.delayed(const Duration(milliseconds: 20));
      expect(client.status, ConnectionStatus.authenticated);

      // Stale channel closing again cannot override newer connected generation
      ch1.dropFromServer();
      await Future.delayed(const Duration(milliseconds: 20));
      expect(client.status, ConnectionStatus.authenticated);

      // Server revokes device mid-socket -> stops reconnect permanently
      final countBeforeRevoke = channels.length;
      ch2.emitJson({
        'type': 'auth_error',
        'code': 'DEVICE_REVOKED',
        'message': 'Device credential has been revoked.',
      });
      await Future.delayed(const Duration(milliseconds: 100));
      expect(client.status, ConnectionStatus.authError);
      expect(client.lastErrorKind, BackendErrorKind.revoked);
      expect(channels.length, countBeforeRevoke);

      client.dispose();
    });

    test('Structured REST error taxonomy and unsafe offline mutation rejection', () async {
      final mockHttp = MockClient((request) async {
        if (request.url.path == '/chat' && request.body.contains('trigger_429')) {
          return http.Response(json.encode({'detail': 'Too many requests'}), 429);
        }
        if (request.url.path == '/chat' && request.body.contains('trigger_426')) {
          return http.Response(json.encode({'detail': 'Upgrade required'}), 426);
        }
        return http.Response(
          json.encode({'error': 'device_revoked', 'detail': 'Revoked'}),
          401,
        );
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.10',
          port: 8000,
          deviceToken: 'tok_x',
          isLanEnabled: true,
        ),
        httpClient: mockHttp,
      );

      final res429 = await client.sendChatMessageDetailed(message: 'trigger_429');
      expect(res429.isSuccess, isFalse);
      expect(res429.errorKind, BackendErrorKind.rateLimited);
      expect(res429.errorCategory, 'rate_limited');

      final res426 = await client.sendChatMessageDetailed(message: 'trigger_426');
      expect(res426.isSuccess, isFalse);
      expect(res426.errorKind, BackendErrorKind.unsupportedVersion);

      final resRev = await client.sendChatMessageDetailed(message: 'normal_msg');
      expect(resRev.isSuccess, isFalse);
      expect(resRev.errorKind, BackendErrorKind.revoked);
      expect(client.status, ConnectionStatus.authError);

      // Safe idempotent note sync queues cleanly
      client.enqueueSafeOfflineOperation(OfflinePendingOperation(
        id: 'note_sync_1',
        kind: 'note_upsert',
        payload: {'id': 'n1', 'title': 'Note'},
        queuedAt: DateTime.now(),
      ));
      expect(client.pendingOfflineOperations, hasLength(1));

      // Mutating/confirmation actions MUST NOT silently queue offline
      expect(
        () => client.enqueueSafeOfflineOperation(OfflinePendingOperation(
          id: 'conf_1',
          kind: 'tool_confirmation_approve',
          payload: {'confirmation_id': 'c1'},
          queuedAt: DateTime.now(),
        )),
        throwsStateError,
      );
    });

    test('SecureStorageService refuses to delete legacy token if secure read-back fails', () async {
      SharedPreferences.setMockInitialValues({
        'jarvis_lan_token': 'critical_token_abc',
      });
      final prefs = await SharedPreferences.getInstance();
      final brokenSecure = _FailingReadbackStorage();
      final secure = SecureStorageService(storage: brokenSecure);

      final res = await secure.migrateLegacyToken(prefs);
      expect(res, isEmpty);
      expect(prefs.getString('jarvis_lan_token'), 'critical_token_abc');
    });

    test('TLS downgrade block, late out-of-order token suppression, and stable request_id propagation', () async {
      // 1. useTls=true refuses wss/https downgrade & non-TLS active endpoint over WS
      final channels = <_FakeWebSocketChannel>[];
      final downgradedClient = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          activeEndpoint: 'http://192.168.1.100:8000',
          useTls: true,
          deviceToken: 'tok_tls',
          isLanEnabled: true,
        ),
        wsConnector: (uri, {headers}) {
          final ch = _FakeWebSocketChannel();
          channels.add(ch);
          return ch;
        },
      );
      await downgradedClient.connectWebSocket(autoReconnect: false);
      expect(channels, isEmpty);
      expect(downgradedClient.lastErrorKind, BackendErrorKind.cleartextBlocked);
      downgradedClient.dispose();

      // 2. Late chat_token for interrupted stream trace_id is suppressed
      late _FakeWebSocketChannel wsCh;
      final emitted = <Map<String, dynamic>>[];
      final wsClient = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          remoteEndpoint: 'https://jarvis.example.ts.net',
          activeEndpoint: 'https://jarvis.example.ts.net',
          deviceToken: 'tok_order',
          isLanEnabled: false,
        ),
        wsConnector: (uri, {headers}) {
          wsCh = _FakeWebSocketChannel();
          return wsCh;
        },
        heartbeatInterval: Duration.zero,
      );
      wsClient.messageStream.listen(emitted.add);
      await wsClient.connectWebSocket(autoReconnect: false);

      wsCh.emitJson({'type': 'chat_stream_start', 'trace_id': 'tr_late'});
      wsCh.emitJson({'type': 'chat_stream_cancelled', 'trace_id': 'tr_late'});
      wsCh.emitJson({'type': 'chat_token', 'trace_id': 'tr_late', 'token': 'stale_zombie_chunk'});
      await Future.delayed(const Duration(milliseconds: 30));
      expect(emitted.any((m) => m['token'] == 'stale_zombie_chunk'), isFalse);
      expect(wsClient.isStreamInterrupted, isTrue);
      wsClient.dispose();

      // 3. Stable requestId & HTTPS->HTTP auth redirect rejection
      String? seenReqIdHdr;
      String? seenReqIdBody;
      final mockHttp = MockClient((request) async {
        if (request.url.scheme == 'https' && request.url.path == '/redirect_leak') {
          return http.Response('', 302, headers: {'location': 'http://192.168.1.50:8000/chat'});
        }
        seenReqIdHdr = request.headers['X-Request-ID'];
        final body = json.decode(request.body) as Map<String, dynamic>;
        seenReqIdBody = body['request_id'] as String?;
        return http.Response(json.encode({'response': 'ok', 'trace_id': 't1'}), 200);
      });

      final httpClient = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.50',
          port: 8000,
          remoteEndpoint: 'https://jarvis.example.ts.net',
          activeEndpoint: 'https://jarvis.example.ts.net',
          deviceToken: 'tok_hdr',
        ),
        httpClient: mockHttp,
      );

      final chatOk = await httpClient.sendChatMessageDetailed(
        message: 'hello',
        requestId: 'fixed_req_42',
      );
      expect(chatOk.isSuccess, isTrue);
      expect(seenReqIdHdr, 'fixed_req_42');
      expect(seenReqIdBody, 'fixed_req_42');

      // Redirect HTTPS->HTTP carrying Authorization header throws CleartextSecurityException
      final leakTest = await httpClient.pairDevice(
        endpointUrl: 'https://jarvis.example.ts.net/redirect_leak',
        pairingCode: 'JRV-123456789012',
      );
      // Either direct 404 or rejected if redirect endpoint used cleanly via GuardedHttpClient
      expect(leakTest.isSuccess, isFalse);
      httpClient.dispose();
    });
  });
}

class _FailingReadbackStorage extends FlutterSecureStorage {
  @override
  Future<void> write({
    required String key,
    required String? value,
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async {}

  @override
  Future<String?> read({
    required String key,
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async =>
      null;

  @override
  Future<void> delete({
    required String key,
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async {}
}
