import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:jarvis_companion/models/connection_config.dart';
import 'package:jarvis_companion/services/backend_client.dart';

void main() {
  group('Workstation App-Launch Approval Flow Tests', () {
    const config = ConnectionConfig(
      host: '192.168.1.100',
      port: 8000,
      apiToken: 'test-secret-token-123',
      isLanEnabled: true,
    );

    test('resolveConfirmation sends approved=true with Bearer auth', () async {
      final mockClient = MockClient((request) async {
        expect(request.method, 'POST');
        expect(request.url.path, '/confirmations/conf-999');
        expect(request.headers['Authorization'], 'Bearer test-secret-token-123');

        final body = json.decode(request.body) as Map<String, dynamic>;
        expect(body['approved'], isTrue);

        return http.Response(
          json.encode({
            'id': 'conf-999',
            'tool': 'open_application',
            'approved': true,
            'execution': {'status': 'ok', 'result': 'Opened Calculator, Sir.'},
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      });

      final client = BackendClient(config: config, httpClient: mockClient);
      final result = await client.resolveConfirmation(
        confirmationId: 'conf-999',
        approved: true,
      );

      expect(result, isNotNull);
      expect(result!['approved'], isTrue);
      expect(result['tool'], 'open_application');
      expect(result['execution']['status'], 'ok');
    });

    test('resolveConfirmation sends approved=false on user rejection', () async {
      final mockClient = MockClient((request) async {
        expect(request.method, 'POST');
        expect(request.url.path, '/confirmations/conf-888');

        final body = json.decode(request.body) as Map<String, dynamic>;
        expect(body['approved'], isFalse);

        return http.Response(
          json.encode({
            'id': 'conf-888',
            'tool': 'open_application',
            'approved': false,
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      });

      final client = BackendClient(config: config, httpClient: mockClient);
      final result = await client.resolveConfirmation(
        confirmationId: 'conf-888',
        approved: false,
      );

      expect(result, isNotNull);
      expect(result!['approved'], isFalse);
    });

    test('resolveConfirmation handles stale/replay 404 response safely', () async {
      final mockClient = MockClient((request) async {
        return http.Response(
          json.encode({'detail': 'Unknown or expired confirmation id'}),
          404,
          headers: {'content-type': 'application/json'},
        );
      });

      final client = BackendClient(config: config, httpClient: mockClient);
      final result = await client.resolveConfirmation(
        confirmationId: 'already-resolved-id',
        approved: true,
      );

      expect(result, isNotNull);
      expect(result!['status'], 'error');
      expect(result['statusCode'], 404);
    });

    test('fetchPendingConfirmations parses pending confirmation items', () async {
      final mockClient = MockClient((request) async {
        expect(request.method, 'GET');
        expect(request.url.path, '/confirmations/pending');

        return http.Response(
          json.encode({
            'pending': [
              {
                'id': 'conf-101',
                'tool': 'open_application',
                'args': {'app_name': 'calculator'},
                'reason': 'JARVIS wants to launch Calculator.',
                'created_at': '2026-10-24T16:00:00',
              }
            ]
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      });

      final client = BackendClient(config: config, httpClient: mockClient);
      final list = await client.fetchPendingConfirmations();

      expect(list.length, 1);
      expect(list.first['id'], 'conf-101');
      expect(list.first['tool'], 'open_application');
      expect(list.first['args']['app_name'], 'calculator');
    });

    test('resolveConfirmation handles network failure without throwing', () async {
      final mockClient = MockClient((request) async {
        throw Exception('Connection refused');
      });

      final client = BackendClient(config: config, httpClient: mockClient);
      final result = await client.resolveConfirmation(
        confirmationId: 'conf-fail',
        approved: true,
      );

      expect(result, isNotNull);
      expect(result!['status'], 'network_error');
    });
  });
}
