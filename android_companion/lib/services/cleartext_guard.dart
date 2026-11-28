import 'dart:io';
import 'package:http/http.dart' as http;

/// Exception thrown when a plain cleartext connection (http:// or ws://)
/// is attempted to an address that is not in the allowed local/private ranges.
class CleartextSecurityException implements Exception {
  final String message;
  final String url;

  const CleartextSecurityException(this.message, {this.url = ''});

  @override
  String toString() => message;
}

/// Enforces cleartext traffic policy for the J.A.R.V.I.S. Android companion.
///
/// Plain http:// and ws:// are allowed ONLY for literal IP addresses in:
/// - Loopback (127.0.0.0/8, ::1)
/// - RFC1918 private LAN (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16)
/// - Carrier-Grade NAT (100.64.0.0/10)
/// - The literal host "localhost"
///
/// All hostnames (including *.ts.net) and all other addresses require https:// or wss://.
class CleartextGuard {
  static const String settingsRecommendation =
      'Cleartext (http:// or ws://) is only permitted for local/private IP addresses '
      '(localhost, 127.0.0.0/8, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, and [::1]). '
      'Please update your Server Address to use HTTPS/WSS in Settings.';

  /// Validates whether a given host string is an allowed destination for cleartext http:// or ws://.
  static bool isAllowedHostForCleartext(String rawHost) {
    var host = rawHost.trim().toLowerCase();
    if (host.isEmpty) return false;

    // Literal localhost
    if (host == 'localhost') return true;

    // Strip IPv6 brackets if present
    if (host.startsWith('[') && host.endsWith(']')) {
      host = host.substring(1, host.length - 1);
    }

    // IPv6 loopback check
    if (host == '::1') return true;
    try {
      final addr = InternetAddress.tryParse(host);
      if (addr != null && addr.type == InternetAddressType.IPv6) {
        if (addr.isLoopback) return true;
        final raw = addr.rawAddress;
        if (raw.length == 16 &&
            raw.sublist(0, 15).every((b) => b == 0) &&
            raw[15] == 1) {
          return true;
        }
        return false;
      }
    } catch (_) {}

    // IPv4 literal checks
    final ipv4Parts = host.split('.');
    if (ipv4Parts.length == 4) {
      final octets = <int>[];
      for (final part in ipv4Parts) {
        final val = int.tryParse(part);
        if (val == null || val < 0 || val > 255 || (part.length > 1 && part.startsWith('0'))) {
          return false;
        }
        octets.add(val);
      }

      final a = octets[0];
      final b = octets[1];

      // 127.0.0.0/8 (Loopback)
      if (a == 127) return true;

      // 10.0.0.0/8 (RFC1918)
      if (a == 10) return true;

      // 172.16.0.0/12 (RFC1918: 172.16.0.0 - 172.31.255.255)
      if (a == 172 && (b >= 16 && b <= 31)) return true;

      // 192.168.0.0/16 (RFC1918)
      if (a == 192 && b == 168) return true;

      // 100.64.0.0/10 (CGNAT: 100.64.0.0 - 100.127.255.255)
      if (a == 100 && (b >= 64 && b <= 127)) return true;

      // Any other IPv4 address is blocked for cleartext
      return false;
    }

    // Any hostname (e.g. *.ts.net, custom domain) is blocked for cleartext
    return false;
  }

  /// Returns true if the URI is permitted under the cleartext guard policy.
  static bool isAllowed(Uri uri) {
    final scheme = uri.scheme.toLowerCase();
    if (scheme == 'https' || scheme == 'wss') {
      return true;
    }
    if (scheme == 'http' || scheme == 'ws') {
      return isAllowedHostForCleartext(uri.host);
    }
    return false;
  }

  /// Asserts that a URI conforms to the policy, throwing [CleartextSecurityException] if violated.
  static void validateUrl(Uri uri) {
    if (!isAllowed(uri)) {
      throw CleartextSecurityException(
        'Cleartext connection to "${uri.host}" over ${uri.scheme.toUpperCase()} is rejected. '
        '$settingsRecommendation',
        url: uri.toString(),
      );
    }
  }
}

/// An [http.Client] wrapper that fails closed before opening sockets to
/// prohibited cleartext endpoints and validates all HTTP redirect destinations.
class GuardedHttpClient extends http.BaseClient {
  final http.Client _inner;

  GuardedHttpClient([http.Client? inner]) : _inner = inner ?? http.Client();

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) async {
    // 1. Fail closed BEFORE socket is opened or Authorization header is sent
    CleartextGuard.validateUrl(request.url);

    var currentRequest = request;
    var hops = 0;
    const maxHops = 5;
    final visited = <Uri>{request.url};

    while (true) {
      currentRequest.followRedirects = false;
      final response = await _inner.send(currentRequest);

      final location = response.headers['location'] ?? response.headers['Location'];
      final isRedirectCode = response.statusCode == 301 ||
          response.statusCode == 302 ||
          response.statusCode == 303 ||
          response.statusCode == 307 ||
          response.statusCode == 308;

      if (isRedirectCode && location != null && location.isNotEmpty) {
        hops++;
        if (hops > maxHops) {
          throw http.ClientException(
            'Redirect loop detected (exceeded $maxHops hops)',
            currentRequest.url,
          );
        }

        final redirectUri = currentRequest.url.resolve(location);

        if (visited.contains(redirectUri)) {
          throw http.ClientException(
            'Redirect loop detected: circular redirect to $redirectUri',
            currentRequest.url,
          );
        }
        visited.add(redirectUri);

        // 2. Validate redirect destination before opening socket or following
        CleartextGuard.validateUrl(redirectUri);

        final isSameOrigin = redirectUri.scheme.toLowerCase() == currentRequest.url.scheme.toLowerCase() &&
            redirectUri.host.toLowerCase() == currentRequest.url.host.toLowerCase() &&
            redirectUri.port == currentRequest.url.port;

        final isHttpsDowngrade = currentRequest.url.scheme.toLowerCase() == 'https' &&
            redirectUri.scheme.toLowerCase() == 'http';

        // Reject authenticated HTTPS-to-HTTP downgrade redirects completely (Task 5)
        if (isHttpsDowngrade) {
          final hasAuth = currentRequest.headers.keys.any((k) =>
              k.toLowerCase() == 'authorization' ||
              k.toLowerCase() == 'cookie' ||
              k.toLowerCase() == 'proxy-authorization');
          if (hasAuth) {
            throw CleartextSecurityException(
              'Insecure downgrade rejected: authenticated HTTPS request redirected to plain HTTP ($redirectUri)',
            );
          }
        }

        final method = (response.statusCode == 307 || response.statusCode == 308)
            ? currentRequest.method
            : 'GET';
        final newReq = http.Request(method, redirectUri);
        newReq.headers.addAll(currentRequest.headers);

        if (method == currentRequest.method && currentRequest is http.Request) {
          newReq.bodyBytes = currentRequest.bodyBytes;
        }

        if (!isSameOrigin || isHttpsDowngrade) {
          newReq.headers.removeWhere((k, v) =>
              k.toLowerCase() == 'authorization' ||
              k.toLowerCase() == 'cookie' ||
              k.toLowerCase() == 'proxy-authorization');
        }
        currentRequest = newReq;
      } else {
        return response;
      }
    }
  }

  @override
  void close() {
    _inner.close();
  }
}
