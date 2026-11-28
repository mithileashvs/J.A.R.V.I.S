import 'package:flutter/material.dart';
import '../services/backend_client.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';

/// Screen 8 — Connection & AI Status
/// Matches the portrait screen labelled '8. CONNECTION & AI STATUS' in the reference image.
class ConnectionStatusScreen extends StatefulWidget {
  final BackendClient backendClient;
  final bool initialIsOnline;

  const ConnectionStatusScreen({
    super.key,
    required this.backendClient,
    required this.initialIsOnline,
  });

  @override
  State<ConnectionStatusScreen> createState() => _ConnectionStatusScreenState();
}

class _ConnectionStatusScreenState extends State<ConnectionStatusScreen> {
  late bool _isOnline;
  bool _isTesting = false;
  String _address = '';
  String _authStatus = 'Configured';
  String _reachability = 'Reachable';
  String _modelName = 'llama3.1:8b';
  String _modelStatus = 'Model loaded';
  String _responseTime = '1.2 s';

  @override
  void initState() {
    super.initState();
    _isOnline = widget.initialIsOnline;
    _address = widget.backendClient.config.httpBaseUrl;
    _authStatus = widget.backendClient.config.apiToken.isNotEmpty ? 'Configured' : 'Unconfigured';
    _reachability = _isOnline ? 'Reachable' : 'Unreachable';
    _testLiveConnection();
  }

  Future<void> _testLiveConnection() async {
    setState(() => _isTesting = true);
    final sw = Stopwatch()..start();
    final res = await widget.backendClient.testConnection();
    sw.stop();

    if (mounted) {
      setState(() {
        _isTesting = false;
        _isOnline = res.isSuccess;
        _reachability = res.isSuccess ? 'Reachable' : 'Unreachable';
        if (res.isSuccess) {
          final ms = res.latencyMs;
          _responseTime = '${(ms / 1000.0).toStringAsFixed(1)} s';
          _modelStatus = 'Model loaded';
          _modelName = 'llama3.1:8b';
        } else {
          _modelStatus = 'Local autonomous fallback';
          _modelName = 'on-device-rule-engine';
          _responseTime = '0.05 s';
        }
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: JarvisColors.background,
      appBar: AppBar(
        backgroundColor: JarvisColors.background,
        elevation: 0,
        leading: IconButton(
          icon: const Icon(Icons.arrow_back_ios_new, color: JarvisColors.gold, size: 18),
          onPressed: () => Navigator.of(context).pop(),
        ),
        title: const Text(
          'Connection & AI Status',
          style: TextStyle(
            color: JarvisColors.goldLight,
            fontSize: 16,
            fontWeight: FontWeight.bold,
            letterSpacing: 2.0,
          ),
        ),
      ),
      body: CircuitBackground(
        showHUDDetails: false,
        child: SafeArea(
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                // Card 1: Laptop Backend
                _buildBackendCard(),
                const SizedBox(height: 20),
                // Card 2: AI Model (Ollama)
                _buildModelCard(),
                const Spacer(),
                // Test Connection Button
                _buildTestButton(),
                const SizedBox(height: 16),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildBackendCard() {
    final statusColor = _isOnline ? JarvisColors.success : JarvisColors.danger;
    final statusText = _isOnline ? 'Connected' : 'Disconnected';

    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(Icons.laptop_mac_outlined, color: JarvisColors.red, size: 24),
              const SizedBox(width: 12),
              const Text(
                'Laptop Backend',
                style: TextStyle(
                  color: JarvisColors.textWhite,
                  fontSize: 15,
                  fontWeight: FontWeight.bold,
                ),
              ),
              const Spacer(),
              Container(
                width: 8,
                height: 8,
                decoration: BoxDecoration(
                  color: statusColor,
                  shape: BoxShape.circle,
                ),
              ),
              const SizedBox(width: 6),
              Text(
                statusText,
                style: TextStyle(
                  color: statusColor,
                  fontSize: 12.5,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
          ),
          const SizedBox(height: 16),
          _buildRow('Address', _address, statusColor),
          const SizedBox(height: 8),
          _buildRow('Authentication', _authStatus, statusColor),
          const SizedBox(height: 8),
          _buildRow('Status', _reachability, statusColor),
        ],
      ),
    );
  }

  Widget _buildModelCard() {
    final statusColor = _isOnline ? JarvisColors.success : JarvisColors.danger;
    final statusText = _isOnline ? 'Ready' : 'Local Fallback';

    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(Icons.psychology_outlined, color: JarvisColors.red, size: 24),
              const SizedBox(width: 12),
              const Text(
                'AI Model (Ollama)',
                style: TextStyle(
                  color: JarvisColors.textWhite,
                  fontSize: 15,
                  fontWeight: FontWeight.bold,
                ),
              ),
              const Spacer(),
              Container(
                width: 8,
                height: 8,
                decoration: BoxDecoration(
                  color: statusColor,
                  shape: BoxShape.circle,
                ),
              ),
              const SizedBox(width: 6),
              Text(
                statusText,
                style: TextStyle(
                  color: statusColor,
                  fontSize: 12.5,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
          ),
          const SizedBox(height: 16),
          _buildRow('Model', _modelName, statusColor),
          const SizedBox(height: 8),
          _buildRow('Status', _modelStatus, statusColor),
          const SizedBox(height: 8),
          _buildRow('Response time', _responseTime, statusColor),
        ],
      ),
    );
  }

  Widget _buildRow(String label, String value, Color valueColor) {
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: [
        Text(
          label,
          style: const TextStyle(
            color: JarvisColors.textMuted,
            fontSize: 13,
          ),
        ),
        Text(
          value,
          style: TextStyle(
            color: valueColor,
            fontSize: 13,
            fontWeight: FontWeight.w500,
          ),
        ),
      ],
    );
  }

  Widget _buildTestButton() {
    return InkWell(
      borderRadius: BorderRadius.circular(24),
      onTap: _isTesting ? null : _testLiveConnection,
      child: Container(
        height: 48,
        decoration: BoxDecoration(
          color: JarvisColors.surfaceCard,
          borderRadius: BorderRadius.circular(24),
          border: Border.all(color: JarvisColors.red, width: 1.2),
        ),
        child: Center(
          child: _isTesting
              ? const SizedBox(
                  width: 20,
                  height: 20,
                  child: CircularProgressIndicator(
                    strokeWidth: 2,
                    valueColor: AlwaysStoppedAnimation<Color>(JarvisColors.gold),
                  ),
                )
              : const Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.refresh_rounded, color: JarvisColors.red, size: 20),
                    SizedBox(width: 8),
                    Text(
                      'Test Connection',
                      style: TextStyle(
                        color: JarvisColors.textWhite,
                        fontSize: 14.5,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ],
                ),
        ),
      ),
    );
  }
}
