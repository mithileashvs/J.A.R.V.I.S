import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Hardware-backed secure storage for sensitive companion credentials (Phase 4 Task 4).
class SecureStorageService {
  final FlutterSecureStorage _storage;

  SecureStorageService({FlutterSecureStorage? storage})
      : _storage = storage ?? const FlutterSecureStorage();

  static const String _keyToken = 'jarvis_auth_token';
  static const String _keySyncCursor = 'jarvis_sync_cursor';
  static const String _keySyncRev = 'jarvis_sync_rev';
  static const String _keyRemoteEndpoint = 'jarvis_remote_endpoint';

  Future<void> saveToken(String token) async {
    await _storage.write(key: _keyToken, value: token);
  }

  Future<String?> getToken() async {
    return await _storage.read(key: _keyToken);
  }

  Future<void> deleteToken() async {
    await _storage.delete(key: _keyToken);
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
