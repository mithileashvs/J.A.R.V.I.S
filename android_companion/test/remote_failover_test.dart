import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jarvis_companion/models/connection_config.dart';
import 'package:jarvis_companion/services/backend_client.dart';

void main() {
  group('Remote Failover & Connection State Machine Tests', () {
    test('probeConnectionWithFailover connects to LAN when LAN /status is reachable', () async {
      final mockClient = MockClient((request) async {
        if (request.url.host == '192.168.1.100' && request.url.path == '/status') {
          expect(request.headers['x-device'], 'phone');
          return http.Response(json.encode({'status': 'ok'}), 200);
        }
        return http.Response('Error', 500);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          remoteEndpoint: 'https://jarvis.example.ts.net',
        ),
        httpClient: mockClient,
      );

      final ok = await client.probeConnectionWithFailover(
        lanTimeout: const Duration(milliseconds: 100),
        remoteTimeout: const Duration(milliseconds: 100),
      );

      expect(ok, isTrue);
      expect(client.activeMode, ConnectionMode.lan);
      expect(client.connectionStatusLabel, 'Connected (LAN)');
      expect(client.config.activeEndpoint, 'http://192.168.1.100:8000');
    });

    test('probeConnectionWithFailover falls back to remote when LAN fails and remote succeeds', () async {
      final mockClient = MockClient((request) async {
        if (request.url.host == '192.168.1.100') {
          throw Exception('LAN unreachable');
        }
        if (request.url.host == 'jarvis.example.ts.net' && request.url.path == '/status') {
          expect(request.headers['x-device'], 'phone');
          return http.Response(json.encode({'status': 'ok'}), 200);
        }
        return http.Response('Not Found', 404);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          remoteEndpoint: 'https://jarvis.example.ts.net/',
        ),
        httpClient: mockClient,
      );

      final ok = await client.probeConnectionWithFailover(
        lanTimeout: const Duration(milliseconds: 100),
        remoteTimeout: const Duration(milliseconds: 100),
      );

      expect(ok, isTrue);
      expect(client.activeMode, ConnectionMode.remote);
      expect(client.connectionStatusLabel, 'Connected (Remote)');
      expect(client.config.activeEndpoint, 'https://jarvis.example.ts.net');
    });

    test('probeConnectionWithFailover sets offline when both LAN and remote endpoints fail', () async {
      final mockClient = MockClient((request) async {
        throw Exception('Network completely unreachable');
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          remoteEndpoint: 'https://jarvis.example.ts.net',
        ),
        httpClient: mockClient,
      );

      final ok = await client.probeConnectionWithFailover(
        lanTimeout: const Duration(milliseconds: 50),
        remoteTimeout: const Duration(milliseconds: 50),
      );

      expect(ok, isFalse);
      expect(client.activeMode, ConnectionMode.offline);
      expect(client.connectionStatusLabel, 'Offline');
      expect(client.config.activeEndpoint, '');
    });

    test('probeConnectionWithFailover invokes onReconnected callback when transitioning from offline', () async {
      var callCount = 0;
      var failLan = true;
      final mockClient = MockClient((request) async {
        if (failLan) {
          throw Exception('LAN down');
        }
        return http.Response(json.encode({'status': 'ok'}), 200);
      });

      final client = BackendClient(
        config: const ConnectionConfig(
          host: '192.168.1.100',
          port: 8000,
          remoteEndpoint: '',
        ),
        httpClient: mockClient,
      );

      // Initial probe -> Offline
      await client.probeConnectionWithFailover(
        lanTimeout: const Duration(milliseconds: 50),
      );
      expect(client.activeMode, ConnectionMode.offline);

      // Now network returns
      failLan = false;
      var reconnectedTriggered = false;
      await client.probeConnectionWithFailover(
        lanTimeout: const Duration(milliseconds: 50),
        onReconnected: () async {
          reconnectedTriggered = true;
        },
      );

      expect(client.activeMode, ConnectionMode.lan);
      expect(reconnectedTriggered, isTrue);
    });
  });
}
