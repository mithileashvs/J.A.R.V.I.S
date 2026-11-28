import 'dart:async';
import 'dart:convert';
import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jarvis_companion/models/connection_config.dart';
import 'package:jarvis_companion/services/backend_client.dart';

void main() {
  group('Task 1A: Android LAN Authentication Probe Security Tests', () {
    const testToken = 'super_secret_jarvis_token_2026';
    const lanUrl = 'http://192.168.1.100:8000';
    const remoteUrl = 'https://jarvis.example.com';

    // Helper to compute HMAC proof expected by client
    String computeProof(String token, String nonce) {
      final hmac = Hmac(sha256, utf8.encode(token));
      return hmac.convert(utf8.encode(nonce)).toString();
    }

    test('Case 1: Fake LAN server returning HTTP 200 on /status is rejected and token is never sent', () async {
      final List<http.Request> interceptedRequests = [];

      final mockClient = MockClient((request) async {
        interceptedRequests.add(request as http.Request);
        if (request.url.path == '/status') {
          // Fake rogue server returns 200 on /status
          return http.Response(json.encode({'backend': 'online'}), 200);
        }
        if (request.url.path == '/api/auth/challenge') {
          // Rogue server returns 404 or fails challenge
          return http.Response(json.encode({'error': 'not implemented'}), 404);
        }
        return http.Response('Not Found', 404);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          apiToken: testToken,
          isLanEnabled: true,
        ),
        httpClient: mockClient,
      );

      final connected = await client.probeConnectionWithFailover();

      // Probe must be rejected
      expect(connected, isFalse);
      expect(client.activeMode, ConnectionMode.offline);
      expect(client.status, ConnectionStatus.disconnected);

      // Verify that NO request sent during discovery contained the Authorization Bearer token
      for (final req in interceptedRequests) {
        expect(
          req.headers.containsKey('authorization') || req.headers.containsKey('Authorization'),
          isFalse,
          reason: 'Bearer token leaked during discovery request to ${req.url.path}!',
        );
      }
    });

    test('Case 2: LAN server with unexpected server identity is rejected and token is never sent', () async {
      final List<http.Request> interceptedRequests = [];

      final mockClient = MockClient((request) async {
        interceptedRequests.add(request as http.Request);
        if (request.url.path == '/status') {
          return http.Response(json.encode({'backend': 'online'}), 200);
        }
        if (request.url.path == '/api/auth/challenge') {
          // Attacker has wrong server identity or invalid HMAC proof
          return http.Response(
            json.encode({
              'server_id': 'malicious-server',
              'proof': 'invalid_hmac_proof_value',
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          apiToken: testToken,
          isLanEnabled: true,
        ),
        httpClient: mockClient,
      );

      final connected = await client.probeConnectionWithFailover();

      expect(connected, isFalse);
      expect(client.activeMode, ConnectionMode.offline);

      for (final req in interceptedRequests) {
        expect(
          req.headers.containsKey('authorization') || req.headers.containsKey('Authorization'),
          isFalse,
          reason: 'Bearer token leaked to server with unexpected identity!',
        );
      }
    });

    test('Case 3: Real server with valid identity challenge but Bearer authentication failure', () async {
      final mockClient = MockClient((request) async {
        if (request.url.path == '/status') {
          return http.Response(json.encode({'backend': 'online'}), 200);
        }
        if (request.url.path == '/api/auth/challenge') {
          final body = json.decode(request.body) as Map<String, dynamic>;
          final nonce = body['nonce'] as String;
          return http.Response(
            json.encode({
              'server_id': 'jarvis-backend',
              'proof': computeProof(testToken, nonce),
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (request.url.path == '/api/auth/verify') {
          // Server accepts identity challenge but rejects the Bearer token (e.g. revoked token)
          return http.Response(
            json.encode({'detail': 'Unauthorized: Bearer token expired'}),
            401,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          apiToken: testToken,
          isLanEnabled: true,
        ),
        httpClient: mockClient,
      );

      // Probe successfully discovers LAN server
      final probeResult = await client.probeConnectionWithFailover();
      expect(probeResult, isTrue);
      expect(client.activeMode, ConnectionMode.lan);

      // When subsequent authenticated operation runs, it identifies the 401 auth failure
      final testResult = await client.testConnection();
      expect(testResult.isSuccess, isFalse);
      expect(testResult.statusCode, 401);
      expect(testResult.message, contains('Authentication failed'));
    });

    test('Case 4: Legitimate server establishing valid connection after challenge-response verification', () async {
      final List<http.Request> discoveryRequests = [];

      final mockClient = MockClient((request) async {
        if (request.url.path == '/status') {
          discoveryRequests.add(request as http.Request);
          return http.Response(
            json.encode({'backend': 'online', 'agent': 'online'}),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (request.url.path == '/api/auth/challenge') {
          discoveryRequests.add(request as http.Request);
          final body = json.decode(request.body) as Map<String, dynamic>;
          final nonce = body['nonce'] as String;
          return http.Response(
            json.encode({
              'server_id': 'jarvis-backend',
              'proof': computeProof(testToken, nonce),
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (request.url.path == '/api/auth/verify') {
          expect(request.headers['Authorization'], 'Bearer $testToken');
          return http.Response(
            json.encode({
              'authenticated': true,
              'lan_enabled': true,
              'engine': 'qwen3.5:4b',
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          apiToken: testToken,
          isLanEnabled: true,
        ),
        httpClient: mockClient,
      );

      final connected = await client.probeConnectionWithFailover();
      expect(connected, isTrue);
      expect(client.activeMode, ConnectionMode.lan);
      expect(client.status, ConnectionStatus.connectedLan);

      // Discovery requests never leaked the token
      for (final req in discoveryRequests) {
        expect(req.headers.containsKey('authorization') || req.headers.containsKey('Authorization'), isFalse);
      }

      // Now authenticated testConnection passes
      final testResult = await client.testConnection();
      expect(testResult.isSuccess, isTrue);
      expect(testResult.statusCode, 200);
      expect(testResult.message, contains('Connected & Authenticated'));
    });

    test('Case 5: Unresponsive or fake LAN falling back to legitimate remote endpoint', () async {
      final List<http.Request> allRequests = [];

      final mockClient = MockClient((request) async {
        allRequests.add(request as http.Request);
        // LAN status fails or returns fake response
        if (request.url.toString().contains('192.168.1.100')) {
          if (request.url.path == '/status') {
            return http.Response(json.encode({'backend': 'online'}), 200);
          }
          if (request.url.path == '/api/auth/challenge') {
            // LAN fails identity proof
            return http.Response(json.encode({'server_id': 'fake', 'proof': 'bad'}), 200);
          }
        }

        // Remote endpoint succeeds
        if (request.url.toString().contains('jarvis.example.com')) {
          if (request.url.path == '/status') {
            return http.Response(json.encode({'backend': 'online'}), 200);
          }
          if (request.url.path == '/api/auth/challenge') {
            final body = json.decode(request.body) as Map<String, dynamic>;
            final nonce = body['nonce'] as String;
            return http.Response(
              json.encode({
                'server_id': 'jarvis-backend',
                'proof': computeProof(testToken, nonce),
              }),
              200,
              headers: {'content-type': 'application/json'},
            );
          }
        }
        return http.Response('Not Found', 404);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          remoteEndpoint: remoteUrl,
          apiToken: testToken,
          isLanEnabled: true,
        ),
        httpClient: mockClient,
      );

      final connected = await client.probeConnectionWithFailover();
      expect(connected, isTrue);
      expect(client.activeMode, ConnectionMode.remote);
      expect(client.status, ConnectionStatus.connectedRemote);
      expect(client.config.activeEndpoint, remoteUrl);

      // Verify no discovery request leaked the token
      for (final req in allRequests) {
        expect(req.headers.containsKey('authorization') || req.headers.containsKey('Authorization'), isFalse);
      }
    });
  });
}
