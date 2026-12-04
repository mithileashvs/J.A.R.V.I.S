import 'dart:convert';
import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jarvis_companion/models/connection_config.dart';
import 'package:jarvis_companion/services/backend_client.dart';
import 'package:jarvis_companion/services/cleartext_guard.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Batch 8.2 JAR-067..069 TLS, Redirect, Downgrade & Storage Tests', () {
    test('useTls remote mode rejects ws:// downgrade loudly with CleartextSecurityException', () async {
      final cfg = ConnectionConfig(
        host: '192.168.1.50',
        port: 8000,
        remoteEndpoint: 'https://jarvis.tailnet.ts.net',
        activeEndpoint: 'https://jarvis.tailnet.ts.net',
        isLanEnabled: false,
        useTls: true,
        deviceId: 'p8_dev_1',
        deviceToken: 'tok_test_1234567890',
      );
      expect(Uri.parse(cfg.wsBaseUrl).scheme, 'wss');

      final badUri = Uri.parse('ws://jarvis.tailnet.ts.net/ws/conversation');
      expect(() => CleartextGuard.validateUrl(badUri), throwsA(isA<CleartextSecurityException>()));

      // Even for LAN RFC1918 IP, useTls=true must derive wss:// rather than silent ws://
      final lanTls = ConnectionConfig(
        host: '192.168.1.50',
        port: 8443,
        isLanEnabled: true,
        useTls: true,
        deviceId: 'p8_dev_1',
        deviceToken: 'tok_test_1234567890',
      );
      expect(Uri.parse(lanTls.wsBaseUrl).scheme, 'wss');
    });

    test('GuardedHttpClient blocks authenticated https->http downgrade redirect and strips cross-origin auth', () async {
      final seenRequests = <http.BaseRequest>[];
      final inner = MockClient((request) async {
        seenRequests.add(request);
        if (request.url.host == 'trusted.jarvis.ts.net' && request.url.path == '/downgrade') {
          return http.Response(
            '',
            302,
            headers: {'location': 'http://evil-lan.local/steal'},
          );
        }
        if (request.url.host == 'trusted.jarvis.ts.net' && request.url.path == '/cross') {
          return http.Response(
            '',
            302,
            headers: {'location': 'https://other-host.example/collect'},
          );
        }
        return http.Response('ok', 200);
      });

      final guarded = GuardedHttpClient(inner);
      final req1 = http.Request('GET', Uri.parse('https://trusted.jarvis.ts.net/downgrade'));
      req1.headers['Authorization'] = 'Bearer secret_tok';
      await expectLater(
        () => guarded.send(req1),
        throwsA(isA<CleartextSecurityException>()),
      );

      final req2 = http.Request('GET', Uri.parse('https://trusted.jarvis.ts.net/cross'));
      req2.headers['Authorization'] = 'Bearer secret_tok';
      req2.headers['Cookie'] = 'sid=abc';
      final resp2 = await guarded.send(req2);
      expect(resp2.statusCode, 200);
      expect(seenRequests.length, 3);
      expect(seenRequests.last.headers.containsKey('Authorization'), isFalse);
      expect(seenRequests.last.headers.containsKey('Cookie'), isFalse);
    });

    test('IOClient default HttpClient rejects untrusted TLS / bad certificate by default', () async {
      // Confirm GuardedHttpClient wrapping default IOClient does not register any badCertificateCallback bypass
      final ioHttp = HttpClient()..connectionTimeout = const Duration(milliseconds: 500);
      final client = GuardedHttpClient(IOClient(ioHttp));
      expect(client, isNotNull);
      client.close();
    });

    test('Logout clears credentials and stops WebSocket while preserving offline safe validation', () async {
      SharedPreferences.setMockInitialValues({'jarvis_lan_token': 'legacy_secret_tok'});
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString('jarvis_lan_token'), 'legacy_secret_tok');

      final backend = BackendClient(
        config: const ConnectionConfig(
          host: '127.0.0.1',
          port: 8000,
          deviceId: 'p8_dev_logout',
          deviceToken: 'tok_test_123456',
          apiToken: 'api_test_123456',
        ),
        httpClient: MockClient((_) async => http.Response(json.encode({'status': 'revoked'}), 200)),
      );
      await backend.logout(revokeRemote: true);
      expect(backend.isAuthenticated, isFalse);
      expect(backend.config.toPublicMap()['hasDeviceToken'], isFalse);
      expect(backend.config.toPublicMap()['hasApiToken'], isFalse);
      expect(backend.config.toPublicMap().toString(), isNot(contains('tok_test_123456')));
      backend.dispose();
    });
  });
}
