import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jarvis_companion/models/connection_config.dart';
import 'package:jarvis_companion/services/backend_client.dart';
import 'package:jarvis_companion/services/cleartext_guard.dart';

void main() {
  group('CleartextGuard Policy Tests', () {
    test('Allowed cleartext URLs: loopback, RFC1918, CGNAT, and localhost', () {
      final allowed = [
        'http://localhost:8000',
        'ws://localhost:8000/ws',
        'http://127.0.0.1:8000',
        'http://127.0.0.2:8000',
        'http://127.255.255.255:8000',
        'ws://127.0.0.1:8000/ws',
        'http://10.0.0.1:8000',
        'http://10.0.2.2:8000',
        'http://10.255.255.254:8000',
        'http://172.16.0.1:8000',
        'http://172.25.10.20:8000',
        'http://172.31.255.254:8000',
        'http://192.168.0.1:8000',
        'http://192.168.1.100:8000',
        'http://192.168.255.254:8000',
        'http://100.64.0.1:8000',
        'http://100.100.50.25:8000',
        'http://100.127.255.254:8000',
        'http://[::1]:8000',
        'ws://[::1]:8000/ws',
        'http://[0:0:0:0:0:0:0:1]:8000',
      ];

      for (final url in allowed) {
        final uri = Uri.parse(url);
        expect(CleartextGuard.isAllowed(uri), isTrue, reason: 'Expected allowed: $url');
        expect(() => CleartextGuard.validateUrl(uri), returnsNormally);
      }
    });

    test('Allowed encrypted URLs: HTTPS and WSS for any domain or IP', () {
      final encrypted = [
        'https://my-laptop.ts.net:8000',
        'wss://my-laptop.ts.net:8000/ws',
        'https://8.8.8.8:8000',
        'https://google.com',
        'https://192.168.1.100:8000',
      ];

      for (final url in encrypted) {
        final uri = Uri.parse(url);
        expect(CleartextGuard.isAllowed(uri), isTrue, reason: 'Expected allowed: $url');
        expect(() => CleartextGuard.validateUrl(uri), returnsNormally);
      }
    });

    test('Blocked cleartext URLs: hostnames, public IPs, out-of-range IPs, and non-loopback IPv6', () {
      final blocked = [
        'http://my-laptop.ts.net:8000',
        'ws://my-laptop.ts.net:8000/ws',
        'http://example.com',
        'http://laptop.local:8000',
        'http://8.8.8.8:8000',
        'http://1.1.1.1:8000',
        'http://172.15.255.254:8000',
        'http://172.32.0.1:8000',
        'http://192.169.1.1:8000',
        'http://100.63.255.254:8000',
        'http://100.128.0.1:8000',
        'http://[2001:db8::1]:8000',
        'http://[fe80::1]:8000',
      ];

      for (final url in blocked) {
        final uri = Uri.parse(url);
        expect(CleartextGuard.isAllowed(uri), isFalse, reason: 'Expected blocked: $url');
        expect(
          () => CleartextGuard.validateUrl(uri),
          throwsA(isA<CleartextSecurityException>()),
          reason: 'Expected CleartextSecurityException for $url',
        );
      }
    });

    test('CleartextSecurityException provides clear settings guidance', () {
      try {
        CleartextGuard.validateUrl(Uri.parse('http://jarvis-box.ts.net:8000'));
        fail('Should have thrown CleartextSecurityException');
      } on CleartextSecurityException catch (e) {
        expect(e.message, contains('Cleartext connection to "jarvis-box.ts.net" over HTTP is rejected'));
        expect(e.message, contains('Settings'));
        expect(e.message, contains('HTTPS/WSS'));
      }
    });
  });

  group('GuardedHttpClient Tests', () {
    test('Fails closed before sending request to prohibited cleartext destination', () async {
      var innerCalled = false;
      final mockInner = MockClient((request) async {
        innerCalled = true;
        return http.Response('OK', 200);
      });

      final guarded = GuardedHttpClient(mockInner);
      final badUri = Uri.parse('http://external-host.com/api/test');

      expect(
        () => guarded.get(badUri),
        throwsA(isA<CleartextSecurityException>()),
      );
      expect(innerCalled, isFalse, reason: 'Socket must NOT be opened for blocked cleartext');
    });

    test('Blocks cleartext redirect to untrusted external hostname', () async {
      final mockInner = MockClient((request) async {
        if (request.url.path == '/redirect-evil') {
          return http.Response(
            '',
            302,
            headers: {'location': 'http://evil.com/leak'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final guarded = GuardedHttpClient(mockInner);
      final initialUri = Uri.parse('http://127.0.0.1:8000/redirect-evil');

      expect(
        () => guarded.get(initialUri),
        throwsA(isA<CleartextSecurityException>()),
      );
    });

    test('Blocks cleartext redirect to public IP address', () async {
      final mockInner = MockClient((request) async {
        if (request.url.path == '/redirect-public-ip') {
          return http.Response(
            '',
            302,
            headers: {'location': 'http://8.8.8.8/status'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final guarded = GuardedHttpClient(mockInner);
      final initialUri = Uri.parse('http://127.0.0.1:8000/redirect-public-ip');

      expect(
        () => guarded.get(initialUri),
        throwsA(isA<CleartextSecurityException>()),
      );
    });

    test('Allows safe redirect to HTTPS destination', () async {
      final mockInner = MockClient((request) async {
        if (request.url.scheme == 'http' && request.url.path == '/redirect-secure') {
          return http.Response(
            '',
            302,
            headers: {'location': 'https://my-laptop.ts.net:8000/status'},
          );
        } else if (request.url.scheme == 'https' && request.url.host == 'my-laptop.ts.net') {
          return http.Response(
            json.encode({'backend': 'online'}),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final guarded = GuardedHttpClient(mockInner);
      final initialUri = Uri.parse('http://127.0.0.1:8000/redirect-secure');

      final resp = await guarded.get(initialUri);
      expect(resp.statusCode, 200);
      expect(resp.body, contains('online'));
    });

    test('Drops Authorization header on cross-origin redirect', () async {
      String? forwardedAuth;
      final mockInner = MockClient((request) async {
        if (request.url.host == '127.0.0.1' && request.url.port == 8000) {
          return http.Response(
            '',
            302,
            headers: {'location': 'http://127.0.0.1:9000/api/target'},
          );
        } else if (request.url.host == '127.0.0.1' && request.url.port == 9000) {
          forwardedAuth = request.headers['Authorization'] ?? request.headers['authorization'];
          return http.Response('OK', 200);
        }
        return http.Response('Not Found', 404);
      });

      final guarded = GuardedHttpClient(mockInner);
      final initialUri = Uri.parse('http://127.0.0.1:8000/api/source');

      final req = http.Request('GET', initialUri);
      req.headers['Authorization'] = 'Bearer super_secret_token';
      final streamed = await guarded.send(req);
      final resp = await http.Response.fromStream(streamed);

      expect(resp.statusCode, 200);
      expect(forwardedAuth, isNull, reason: 'Authorization header must be stripped on cross-origin redirect');
    });

    test('Throws ClientException on circular redirect loop', () async {
      final mockInner = MockClient((request) async {
        if (request.url.path == '/loop-a') {
          return http.Response('', 302, headers: {'location': '/loop-b'});
        } else if (request.url.path == '/loop-b') {
          return http.Response('', 302, headers: {'location': '/loop-a'});
        }
        return http.Response('Not Found', 404);
      });

      final guarded = GuardedHttpClient(mockInner);
      final initialUri = Uri.parse('http://127.0.0.1:8000/loop-a');

      expect(
        () => guarded.get(initialUri),
        throwsA(isA<http.ClientException>().having((e) => e.message, 'message', contains('Redirect loop detected'))),
      );
    });

    test('Rejects authenticated HTTPS-to-HTTP downgrade redirect with CleartextSecurityException', () async {
      final mockInner = MockClient((request) async {
        if (request.url.scheme == 'https' && request.url.path == '/secure-endpoint') {
          return http.Response(
            '',
            302,
            headers: {'location': 'http://127.0.0.1:8000/insecure-target'},
          );
        }
        return http.Response('Not Found', 404);
      });

      final guarded = GuardedHttpClient(mockInner);
      final initialUri = Uri.parse('https://my-laptop.ts.net:8000/secure-endpoint');

      final req = http.Request('GET', initialUri);
      req.headers['Authorization'] = 'Bearer sensitive_companion_token';

      expect(
        () => guarded.send(req),
        throwsA(isA<CleartextSecurityException>().having(
          (e) => e.message,
          'message',
          contains('Insecure downgrade rejected'),
        )),
      );
    });
  });

  group('BackendClient Integration with CleartextGuard', () {
    test('LAN probe still works for allowed RFC1918 address', () async {
      final mockInner = MockClient((request) async {
        if (request.url.path == '/status') {
          return http.Response(
            json.encode({'backend': 'online'}),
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
          apiToken: '', // untrusted discovery without token
        ),
        httpClient: mockInner,
      );

      final ok = await client.probeConnectionWithFailover();
      expect(ok, isTrue);
      expect(client.activeMode, ConnectionMode.lan);
      expect(client.config.activeEndpoint, 'http://192.168.1.100:8000');
    });

    test('testConnection fails with clear message on prohibited cleartext remote', () async {
      final client = BackendClient(
        config: const ConnectionConfig(
          host: '127.0.0.1',
          port: 8000,
          remoteEndpoint: 'http://my-laptop.ts.net:8000',
          activeEndpoint: 'http://my-laptop.ts.net:8000',
        ),
      );

      final res = await client.testConnection();
      expect(res.isSuccess, isFalse);
      expect(res.message, contains('Cleartext connection'));
      expect(res.message, contains('my-laptop.ts.net'));
      expect(res.message, contains('Settings'));
    });

    test('connectWebSocket rejects prohibited cleartext endpoint', () async {
      final client = BackendClient(
        config: const ConnectionConfig(
          host: '127.0.0.1',
          port: 8000,
          activeEndpoint: 'http://my-laptop.ts.net:8000',
          isLanEnabled: true,
        ),
      );

      await client.connectWebSocket();
      expect(client.status, ConnectionStatus.error);
      expect(client.lastChatError, contains('Cleartext connection'));
      expect(client.lastChatErrorCategory, 'cleartext_security');
    });
  });
}
