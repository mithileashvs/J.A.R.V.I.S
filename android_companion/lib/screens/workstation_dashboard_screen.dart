import 'dart:async';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../services/backend_client.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';

class WorkstationDashboardScreen extends StatefulWidget {
  final BackendClient backendClient;
  final bool isBackendOnline;

  const WorkstationDashboardScreen({
    super.key,
    required this.backendClient,
    required this.isBackendOnline,
  });

  @override
  State<WorkstationDashboardScreen> createState() => _WorkstationDashboardScreenState();
}

class _WorkstationDashboardScreenState extends State<WorkstationDashboardScreen> {
  bool _isLoading = false;
  bool _isOnline = false;
  Map<String, dynamic>? _metrics;
  DateTime? _lastRefreshed;
  String? _errorMessage;

  @override
  void initState() {
    super.initState();
    _isOnline = widget.isBackendOnline;
    _fetchTelemetry();
  }

  Future<void> _fetchTelemetry() async {
    setState(() {
      _isLoading = true;
      _errorMessage = null;
    });

    final connTest = await widget.backendClient.testConnection();
    if (!connTest.isSuccess) {
      if (mounted) {
        setState(() {
          _isLoading = false;
          _isOnline = false;
          _errorMessage = 'Workstation unreachable at ${widget.backendClient.config.host}:${widget.backendClient.config.port}';
        });
      }
      return;
    }

    final data = await widget.backendClient.fetchWorkstationMetrics();
    if (mounted) {
      setState(() {
        _isLoading = false;
        _isOnline = true;
        _metrics = data;
        _lastRefreshed = DateTime.now();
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
          'Workstation Dashboard',
          style: TextStyle(
            color: JarvisColors.goldLight,
            fontSize: 16,
            fontWeight: FontWeight.bold,
            letterSpacing: 1.5,
          ),
        ),
        actions: [
          IconButton(
            icon: _isLoading
                ? const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2, color: JarvisColors.gold),
                  )
                : const Icon(Icons.refresh, color: JarvisColors.gold, size: 22),
            onPressed: _isLoading ? null : _fetchTelemetry,
          ),
        ],
      ),
      body: CircuitBackground(
        showHUDDetails: false,
        child: SafeArea(
          child: RefreshIndicator(
            color: JarvisColors.gold,
            backgroundColor: JarvisColors.surfaceElevated,
            onRefresh: _fetchTelemetry,
            child: ListView(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
              children: [
                _buildStatusBanner(),
                const SizedBox(height: 14),
                if (_isLoading && _metrics == null)
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 40),
                    child: Center(
                      child: CircularProgressIndicator(color: JarvisColors.gold),
                    ),
                  )
                else if (!_isOnline && _metrics == null)
                  _buildOfflineState()
                else ...[
                  _buildMetricCard(
                    title: 'CPU UTILIZATION',
                    icon: Icons.memory,
                    percentage: (_metrics?['cpu_percent'] as num?)?.toDouble() ?? 0.0,
                    subtitle: 'Processing load on Windows Workstation',
                    extraInfo: _metrics?['cpu_count'] != null
                        ? 'Cores: ${_metrics!['cpu_count']}'
                        : null,
                  ),
                  const SizedBox(height: 12),
                  _buildMemoryCard(),
                  const SizedBox(height: 12),
                  _buildDiskCard(),
                ],
                const SizedBox(height: 20),
                if (_lastRefreshed != null)
                  Center(
                    child: Text(
                      'Last refreshed: ${DateFormat('h:mm:ss a').format(_lastRefreshed!)}',
                      style: const TextStyle(color: JarvisColors.textMuted, fontSize: 11),
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildStatusBanner() {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(
          color: _isOnline ? JarvisColors.goldBorder : JarvisColors.redBorder,
          width: 1.0,
        ),
      ),
      child: Row(
        children: [
          Container(
            width: 40,
            height: 40,
            decoration: BoxDecoration(
              color: _isOnline ? JarvisColors.greenBg : JarvisColors.crimsonDark.withValues(alpha: 0.35),
              shape: BoxShape.circle,
              border: Border.all(
                color: _isOnline ? JarvisColors.green : JarvisColors.red,
              ),
            ),
            child: Icon(
              Icons.laptop_chromebook,
              color: _isOnline ? JarvisColors.green : JarvisColors.red,
              size: 22,
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  _isOnline ? 'Windows Workstation Online' : 'Workstation Unreachable',
                  style: const TextStyle(
                    color: JarvisColors.textWhite,
                    fontWeight: FontWeight.bold,
                    fontSize: 14,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  'Host: ${widget.backendClient.config.host}:${widget.backendClient.config.port}',
                  style: const TextStyle(color: JarvisColors.textMuted, fontSize: 11.5),
                ),
              ],
            ),
          ),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
            decoration: BoxDecoration(
              color: _isOnline ? JarvisColors.greenBg : JarvisColors.crimsonDark.withValues(alpha: 0.35),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: _isOnline ? JarvisColors.green : JarvisColors.red),
            ),
            child: Text(
              _isOnline ? 'LINKED' : 'OFFLINE',
              style: TextStyle(
                color: _isOnline ? JarvisColors.green : JarvisColors.red,
                fontSize: 11,
                fontWeight: FontWeight.bold,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildOfflineState() {
    return Container(
      padding: const EdgeInsets.all(24),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: Column(
        children: [
          const Icon(Icons.cloud_off, color: JarvisColors.goldMuted, size: 48),
          const SizedBox(height: 12),
          const Text(
            'Workstation Telemetry Unavailable',
            style: TextStyle(color: JarvisColors.gold, fontWeight: FontWeight.bold, fontSize: 15),
          ),
          const SizedBox(height: 8),
          Text(
            _errorMessage ??
                'The laptop backend is stopped or your phone is not on the same Wi-Fi network. Local phone capabilities remain fully active.',
            textAlign: TextAlign.center,
            style: const TextStyle(color: JarvisColors.textMuted, fontSize: 12, height: 1.4),
          ),
          const SizedBox(height: 16),
          ElevatedButton.icon(
            style: ElevatedButton.styleFrom(backgroundColor: JarvisColors.crimson),
            onPressed: _fetchTelemetry,
            icon: const Icon(Icons.refresh, size: 16),
            label: const Text('Retry Connection'),
          ),
        ],
      ),
    );
  }

  Widget _buildMetricCard({
    required String title,
    required IconData icon,
    required double percentage,
    required String subtitle,
    String? extraInfo,
  }) {
    final pct = percentage.clamp(0.0, 100.0);
    final isHigh = pct > 80.0;
    final color = isHigh ? JarvisColors.red : JarvisColors.gold;

    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(icon, color: color, size: 18),
              const SizedBox(width: 8),
              Text(
                title,
                style: const TextStyle(
                  color: JarvisColors.goldLight,
                  fontSize: 12,
                  fontWeight: FontWeight.bold,
                  letterSpacing: 1.0,
                ),
              ),
              const Spacer(),
              Text(
                '${pct.toStringAsFixed(1)}%',
                style: TextStyle(
                  color: color,
                  fontSize: 16,
                  fontWeight: FontWeight.bold,
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          ClipRRect(
            borderRadius: BorderRadius.circular(4),
            child: LinearProgressIndicator(
              value: pct / 100.0,
              minHeight: 8,
              backgroundColor: JarvisColors.surfaceElevated,
              valueColor: AlwaysStoppedAnimation<Color>(color),
            ),
          ),
          const SizedBox(height: 8),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Text(subtitle, style: const TextStyle(color: JarvisColors.textMuted, fontSize: 11.5)),
              if (extraInfo != null)
                Text(extraInfo, style: const TextStyle(color: JarvisColors.textSecondary, fontSize: 11.5)),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildMemoryCard() {
    final mem = _metrics?['memory'] as Map<String, dynamic>?;
    final pct = (mem?['percent'] as num?)?.toDouble() ??
        (_metrics?['ram_percent'] as num?)?.toDouble() ??
        0.0;
    final usedGb = (mem?['used_gb'] as num?)?.toDouble() ?? 0.0;
    final totalGb = (mem?['total_gb'] as num?)?.toDouble() ?? 0.0;

    return _buildMetricCard(
      title: 'RAM UTILIZATION',
      icon: Icons.storage,
      percentage: pct,
      subtitle: usedGb > 0 && totalGb > 0
          ? '${usedGb.toStringAsFixed(1)} GB / ${totalGb.toStringAsFixed(1)} GB'
          : 'System Memory',
      extraInfo: totalGb > 0 ? '${(totalGb - usedGb).toStringAsFixed(1)} GB Free' : null,
    );
  }

  Widget _buildDiskCard() {
    final disk = _metrics?['disk'] as Map<String, dynamic>?;
    final pct = (disk?['percent'] as num?)?.toDouble() ??
        (_metrics?['disk_percent'] as num?)?.toDouble() ??
        0.0;
    final freeGb = (disk?['free_gb'] as num?)?.toDouble() ?? 0.0;
    final totalGb = (disk?['total_gb'] as num?)?.toDouble() ?? 0.0;

    return _buildMetricCard(
      title: 'PRIMARY STORAGE (C:)',
      icon: Icons.disc_full_outlined,
      percentage: pct,
      subtitle: totalGb > 0 ? '${freeGb.toStringAsFixed(1)} GB Available of ${totalGb.toStringAsFixed(0)} GB' : 'Workstation Disk Storage',
      extraInfo: 'NTFS Partition',
    );
  }
}
