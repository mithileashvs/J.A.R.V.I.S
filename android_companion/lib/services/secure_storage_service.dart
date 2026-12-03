import 'dart:math';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Hardware-backed secure storage for sensitive companion credentials (Phase 4 & Phase 6).
class SecureStorageService {
  final FlutterSecureStorage _storage;

  SecureStorageService({FlutterSecureStorage? storage})
      : _storage = storage ?? const FlutterSecureStorage();

  static const String _keyToken = 'jarvis_auth_token';
  static const String _keyDeviceId = 'jarvis_device_id';
  static const String _keyDeviceToken = 'jarvis_device_token';
  static const String _keySessionId = 'jarvis_session_id';
  static const String _keySyncCursor = 'jarvis_sync_cursor';
  static const String _keySyncRev = 'jarvis_sync_rev';
  static const String _keyRemoteEndpoint = 'jarvis_remote_endpoint';
  static const String _legacyPrefsTokenKey = 'jarvis_lan_token';

  static String _generateOpaqueId(String prefix) {
    final rand = Random.secure();
    final bytes = List<int>.generate(12, (_) => rand.nextInt(256));
    final hex = bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
    return '${prefix}_$hex';
  }

  Future<void> saveToken(String token) async {
    await _storage.write(key: _keyToken, value: token);
  }

  Future<String?> getToken() async {
    return await _storage.read(key: _keyToken);
  }

  Future<void> deleteToken() async {
    await _storage.delete(key: _keyToken);
  }

  Future<void> saveDeviceId(String deviceId) async {
    await _storage.write(key: _keyDeviceId, value: deviceId);
  }

  Future<String?> getDeviceId() async {
    return await _storage.read(key: _keyDeviceId);
  }

  Future<String> getOrCreateDeviceId() async {
    final existing = await _storage.read(key: _keyDeviceId);
    if (existing != null && existing.trim().isNotEmpty) {
      return existing.trim();
    }
    final generated = _generateOpaqueId('android');
    await _storage.write(key: _keyDeviceId, value: generated);
    return generated;
  }

  Future<void> saveDeviceToken(String deviceToken) async {
    await _storage.write(key: _keyDeviceToken, value: deviceToken);
  }

  Future<String?> getDeviceToken() async {
    return await _storage.read(key: _keyDeviceToken);
  }

  Future<void> deleteDeviceToken() async {
    await _storage.delete(key: _keyDeviceToken);
  }

  Future<void> saveSessionId(String sessionId) async {
    await _storage.write(key: _keySessionId, value: sessionId);
  }

  Future<String> getOrCreateSessionId() async {
    final existing = await _storage.read(key: _keySessionId);
    if (existing != null && existing.trim().isNotEmpty) {
      return existing.trim();
    }
    final generated = _generateOpaqueId('companion');
    await _storage.write(key: _keySessionId, value: generated);
    return generated;
  }

  /// Clear all authentication tokens on logout or credential revocation.
  Future<void> clearAuthCredentials() async {
    await _storage.delete(key: _keyToken);
    await _storage.delete(key: _keyDeviceToken);
  }

  /// Migrate any legacy plaintext token stored in SharedPreferences into SecureStorage,
  /// verify secure read-back before removing the plaintext entry from SharedPreferences.
  Future<String> migrateLegacyToken(SharedPreferences prefs) async {
    final secureTok = (await getToken())?.trim() ?? '';
    final legacyTok = (prefs.getString(_legacyPrefsTokenKey) ?? '').trim();
    String resolved = secureTok;
    if (legacyTok.isNotEmpty) {
      if (resolved.isEmpty || resolved != legacyTok) {
        await saveToken(legacyTok);
        final verified = (await getToken())?.trim() ?? '';
        if (verified != legacyTok) {
          // SecureStorage did not persist reliably; do not claim migration or delete blindly
          return secureTok;
        }
        resolved = verified;
      }
      await prefs.remove(_legacyPrefsTokenKey);
    } else if (prefs.containsKey(_legacyPrefsTokenKey)) {
      await prefs.remove(_legacyPrefsTokenKey);
    }
    return resolved;
  }

  Future<void> saveSyncCursor(String cursor) async {
    await _storage.write(key: _keySyncCursor, value: cursor);
  }

  Future<String?> getSyncCursor() async {
    return await _storage.read(key: _keySyncCursor);
  }

  Future<void> saveSyncRev(int rev) async {
    await _storage.write(key: _keySyncRev, value: rev.toString());
  }

  Future<int?> getSyncRev() async {
    final str = await _storage.read(key: _keySyncRev);
    if (str == null) return null;
    return int.tryParse(str);
  }

  Future<void> saveRemoteEndpoint(String endpoint) async {
    await _storage.write(key: _keyRemoteEndpoint, value: endpoint);
  }

  Future<String?> getRemoteEndpoint() async {
    return await _storage.read(key: _keyRemoteEndpoint);
  }
}
