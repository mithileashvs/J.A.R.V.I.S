import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jarvis_companion/models/connection_config.dart';
import 'package:jarvis_companion/services/backend_client.dart';

void main() {
  group('BackendClient Tests', () {
    test('ConnectionConfig calculates proper URLs', () {
      const config = ConnectionConfig(
        host: '192.168.1.50',
        port: 8000,
        apiToken: 'secret_token_123',
        isLanEnabled: true,
      );

      expect(config.httpBaseUrl, 'http://192.168.1.50:8000');
      expect(config.wsBaseUrl, 'ws://192.168.1.50:8000/ws/conversation');
    });

    test('checkStatus injects Bearer token and Origin header', () async {
      String? capturedAuth;
      String? capturedOrigin;

      final mockClient = MockClient((request) async {
        if (request.url.path == '/status') {
          capturedAuth = request.headers['Authorization'];
          capturedOrigin = request.headers['Origin'];
          return http.Response(
            json.encode({
              'backend': 'online',
              'agent': 'online',
              'voice_ready': true,
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '127.0.0.1',
          port: 8000,
          apiToken: 'jarvis_bearer_token',
        ),
        httpClient: mockClient,
      );

      final status = await client.checkStatus();
      expect(status, isNotNull);
      expect(status!['backend'], 'online');
      expect(status['voice_ready'], isTrue);
      expect(capturedAuth, 'Bearer jarvis_bearer_token');
      expect(capturedOrigin, 'http://127.0.0.1:8000');
    });

    test('sendChatMessage sends query and parses response', () async {
      final mockClient = MockClient((request) async {
        if (request.url.path == '/chat') {
          final payload = json.decode(request.body) as Map<String, dynamic>;
          expect(payload['message'], 'What is the speed of sound?');
          expect(payload['session_id'], 'companion-android');
          return http.Response(
            json.encode({
              'response': 'Approximately 343 meters per second, Sir.',
              'session_id': 'companion-android',
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Error', 500);
      });

      final client = BackendClient(
        config: const ConnectionConfig(),
        httpClient: mockClient,
      );

      final reply = await client.sendChatMessage(
        message: 'What is the speed of sound?',
      );
      expect(reply, 'Approximately 343 meters per second, Sir.');
    });

    test('Gracefully handles offline / server errors by returning null', () async {
      final mockClient = MockClient((request) async {
        return http.Response('Internal Server Error', 500);
      });

      final client = BackendClient(
        config: const ConnectionConfig(),
        httpClient: mockClient,
      );

      final status = await client.checkStatus();
      expect(status, isNull);

      final chat = await client.sendChatMessage(message: 'Hello');
      expect(chat, isNull);
    });

    test('testConnection returns success with latency on 200 /api/auth/verify', () async {
      final mockClient = MockClient((request) async {
        if (request.url.path == '/api/auth/verify') {
          expect(request.headers['Authorization'], 'Bearer secure_token_abc');
          return http.Response(
            json.encode({
              'authenticated': true,
              'lan_enabled': true,
              'engine': 'ollama/llama3.1:8b',
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.150',
          port: 8000,
          apiToken: 'secure_token_abc',
          isLanEnabled: true,
        ),
        httpClient: mockClient,
      );

      final result = await client.testConnection();
      expect(result.isSuccess, isTrue);
      expect(result.statusCode, 200);
      expect(result.message, contains('Connected & Authenticated'));
      expect(result.message, contains('ollama/llama3.1:8b'));
    });

    test('testConnection identifies 401 Bearer token authentication failure', () async {
      final mockClient = MockClient((request) async {
        if (request.url.path == '/api/auth/verify') {
          return http.Response(
            json.encode({'detail': 'Unauthorized: valid Bearer token required'}),
            401,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.150',
          port: 8000,
          apiToken: 'wrong_token',
          isLanEnabled: true,
        ),
        httpClient: mockClient,
      );

      final result = await client.testConnection();
      expect(result.isSuccess, isFalse);
      expect(result.statusCode, 401);
      expect(result.message, contains('Authentication failed (401)'));
    });

    test('testConnection identifies 403 Forbidden origin error', () async {
      final mockClient = MockClient((request) async {
        return http.Response(
          json.encode({'detail': 'Forbidden: Origin not allowed'}),
          403,
          headers: {'content-type': 'application/json'},
        );
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.150',
          port: 8000,
        ),
        httpClient: mockClient,
      );

      final result = await client.testConnection();
      expect(result.isSuccess, isFalse);
      expect(result.statusCode, 403);
      expect(result.message, contains('Forbidden (403)'));
    });

    test('testConnection identifies connection refused as backend offline or loopback only', () async {
      final mockClient = MockClient((request) async {
        throw http.ClientException('Connection refused');
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.150',
          port: 8000,
        ),
        httpClient: mockClient,
      );

      final result = await client.testConnection();
      expect(result.isSuccess, isFalse);
      expect(result.message, contains('Connection refused'));
      expect(result.message, contains('JARVIS_ENABLE_LAN=true'));
    });

    test('sendChatMessageDetailed provides distinct actionable error on private LAN timeout', () async {
      final mockClient = MockClient((request) async {
        throw TimeoutException('Request timed out');
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.29.202',
          port: 8000,
        ),
        httpClient: mockClient,
      );

      final res = await client.sendChatMessageDetailed(message: 'What is Python?');
      expect(res.isSuccess, isFalse);
      expect(res.errorCategory, 'mobile_data_or_unreachable');
      expect(res.errorMessage, contains('mobile data'));
      expect(res.errorMessage, contains('home Wi-Fi'));
    });

    test('sendChatMessageDetailed captures 401 unauthorized rejection', () async {
      final mockClient = MockClient((request) async {
        return http.Response('Unauthorized', 401);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.29.202',
          port: 8000,
        ),
        httpClient: mockClient,
      );

      final res = await client.sendChatMessageDetailed(message: 'What is Python?');
      expect(res.isSuccess, isFalse);
      expect(res.errorCategory, 'auth_failed');
      expect(res.errorMessage, contains('Bearer token'));
    });

    test('sendChatMessageDetailed captures server error with detail', () async {
      final mockClient = MockClient((request) async {
        return http.Response(
          json.encode({'detail': 'I cannot reach Ollama, Sir.'}),
          500,
          headers: {'content-type': 'application/json'},
        );
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.29.202',
          port: 8000,
        ),
        httpClient: mockClient,
      );

      final res = await client.sendChatMessageDetailed(message: 'What is Python?');
      expect(res.isSuccess, isFalse);
      expect(res.errorCategory, 'server_error');
      expect(res.errorMessage, contains('I cannot reach Ollama'));
    });

    test('ConnectionConfig derives plain http:// and ws:// URLs for LAN and Tailscale endpoints', () {
      const lanConfig = ConnectionConfig(
        host: '192.168.1.50',
        port: 8000,
        remoteEndpoint: 'http://100.64.0.10:8000',
        apiToken: 'token_abc',
        isLanEnabled: true,
      );

      expect(lanConfig.useTls, isFalse);
      expect(lanConfig.lanBaseUrl, 'http://192.168.1.50:8000');
      expect(lanConfig.httpBaseUrl, 'http://192.168.1.50:8000');
      expect(lanConfig.wsBaseUrl, 'ws://192.168.1.50:8000/ws/conversation');

      final tailscaleActive = lanConfig.copyWith(activeEndpoint: lanConfig.remoteEndpoint);
      expect(tailscaleActive.httpBaseUrl, 'http://100.64.0.10:8000');
      expect(tailscaleActive.wsBaseUrl, 'ws://100.64.0.10:8000/ws/conversation');
    });

    test('Default dart:io IOClient and WebSocketChannel connect over plain cleartext http:// and ws://', () async {
      const testToken = 'phase46_cleartext_loopback_token';
      final hmac = Hmac(sha256, utf8.encode(testToken));

      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      addTearDown(() async {
        await server.close(force: true);
      });

      final serverSub = server.listen((HttpRequest req) async {
        if (req.uri.path == '/ws/conversation' && WebSocketTransformer.isUpgradeRequest(req)) {
          final socket = await WebSocketTransformer.upgrade(req);
          socket.listen((raw) {
            final msg = json.decode(raw.toString()) as Map<String, dynamic>;
            if (msg['type'] == 'auth' && msg['token'] == testToken) {
              socket.add(json.encode({'type': 'auth_success'}));
            }
          });
          return;
        }

        final bodyStr = await utf8.decoder.bind(req).join();
        if (req.uri.path == '/status') {
          req.response
            ..statusCode = HttpStatus.ok
            ..headers.contentType = ContentType.json
            ..write(json.encode({'backend': 'online', 'agent': 'online'}));
        } else if (req.uri.path == '/api/auth/challenge') {
          final decoded = json.decode(bodyStr) as Map<String, dynamic>;
          final nonce = decoded['nonce'] as String;
          final proof = hmac.convert(utf8.encode(nonce)).toString();
          req.response
            ..statusCode = HttpStatus.ok
            ..headers.contentType = ContentType.json
            ..write(json.encode({'server_id': 'jarvis-backend', 'proof': proof}));
        } else if (req.uri.path == '/api/auth/verify') {
          final auth = req.headers.value('authorization');
          req.response
            ..statusCode = auth == 'Bearer $testToken' ? HttpStatus.ok : HttpStatus.unauthorized
            ..headers.contentType = ContentType.json
            ..write(json.encode({
              'authenticated': auth == 'Bearer $testToken',
              'engine': 'ollama/qwen3.5:4b',
            }));
        } else if (req.uri.path == '/chat') {
          req.response
            ..statusCode = HttpStatus.ok
            ..headers.contentType = ContentType.json
            ..write(json.encode({'response': 'Cleartext loopback verified.'}));
        } else {
          req.response.statusCode = HttpStatus.notFound;
        }
        await req.response.close();
      });
      addTearDown(() async {
        await serverSub.cancel();
      });

      // Use default http.Client() (IOClient -> dart:io HttpClient) and WebSocketChannel.connect (dart:io WebSocket)
      final client = BackendClient(
        config: ConnectionConfig(
          host: '127.0.0.1',
          port: server.port,
          remoteEndpoint: 'http://127.0.0.1:${server.port}',
          apiToken: testToken,
          isLanEnabled: true,
        ),
      );
      addTearDown(client.dispose);

      final probed = await client.probeConnectionWithFailover(
        lanTimeout: const Duration(seconds: 2),
        remoteTimeout: const Duration(seconds: 2),
      );
      expect(probed, isTrue);
      expect(client.activeMode, ConnectionMode.lan);

      final connResult = await client.testConnection();
      expect(connResult.isSuccess, isTrue);
      expect(connResult.statusCode, 200);

      final chatResult = await client.sendChatMessageDetailed(message: 'ping');
      expect(chatResult.isSuccess, isTrue);
      expect(chatResult.response, 'Cleartext loopback verified.');

      final authFuture = client.statusStream
          .firstWhere((s) => s == ConnectionStatus.authenticated)
          .timeout(const Duration(seconds: 3));
      await client.connectWebSocket();
      await authFuture;
      expect(client.status, ConnectionStatus.authenticated);
      await client.disconnectWebSocket();
    });

    test('AndroidManifest preserves usesCleartextTraffic=false and android_test_matrix rows 01-03 and 14 match dart:io behavior', () {
      File resolveRepoFile(String relativeFromRepoRoot) {
        final direct = File(relativeFromRepoRoot);
        if (direct.existsSync()) return direct;
        final fromCompanion = File('../$relativeFromRepoRoot');
        if (fromCompanion.existsSync()) return fromCompanion;
        throw StateError('Could not locate $relativeFromRepoRoot from ${Directory.current.path}');
      }

      final manifestText = resolveRepoFile('android_companion/android/app/src/main/AndroidManifest.xml')
          .readAsStringSync();
      expect(manifestText, contains('android:usesCleartextTraffic="false"'));

      final matrixText = resolveRepoFile('docs/android_test_matrix.md').readAsStringSync();
      expect(matrixText, contains('IOClient'));
      expect(matrixText, contains('IOWebSocketChannel'));
      expect(matrixText, contains('dart:io'));
      expect(matrixText, contains('usesCleartextTraffic="false" does not protect Dart traffic'));

      String extractRow(String rowPrefix) {
        final lines = LineSplitter.split(matrixText);
        return lines.firstWhere(
          (l) => l.trimLeft().startsWith('| **$rowPrefix** |'),
          orElse: () => throw StateError('Missing row $rowPrefix in docs/android_test_matrix.md'),
        );
      }

      final row01 = extractRow('01');
      final row02 = extractRow('02');
      final row03 = extractRow('03');
      final row14 = extractRow('14');

      expect(row01, contains('http://'));
      expect(row01, isNot(contains('raw unencrypted cleartext HTTP to LAN IPs is blocked by Android 9+')));
      expect(row01, contains('NEEDS-MANUAL-TEST'));

      expect(row02, contains('http://'));
      expect(row02, contains('NEEDS-MANUAL-TEST'));

      expect(row03, contains('http://'));
      expect(row03, contains('NEEDS-MANUAL-TEST'));

      expect(row14, contains('dart:io'));
      expect(row14, contains('usesCleartextTraffic="false" does not protect Dart traffic'));
      expect(row14, isNot(contains('Plain HTTP over public WAN and LAN IPs is blocked at Android OS network stack level')));
      expect(row14, contains('NEEDS-MANUAL-TEST'));
    });
  });
}
