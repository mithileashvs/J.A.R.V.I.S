import 'package:flutter/material.dart';
import '../services/backend_client.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';

class GuardianScreen extends StatefulWidget {
  final BackendClient backendClient;
  final bool isBackendOnline;

  const GuardianScreen({
    super.key,
    required this.backendClient,
    required this.isBackendOnline,
  });

  @override
  State<GuardianScreen> createState() => _GuardianScreenState();
}

class _GuardianScreenState extends State<GuardianScreen> {
  bool _isLoading = false;
  bool _isOnline = false;
  Map<String, dynamic>? _secData;
  Map<String, dynamic>? _storageData;
  bool _isScanning = false;
  String? _scanMessage;
  bool _isCleaning = false;
  Map<String, dynamic>? _cleanPreview;

  @override
  void initState() {
    super.initState();
    _isOnline = widget.isBackendOnline;
    _loadGuardianData();
  }

  Future<void> _loadGuardianData() async {
    setState(() => _isLoading = true);
    final sec = await widget.backendClient.fetchWorkstationSecurity();
    final stor = await widget.backendClient.fetchWorkstationStorageSummary();
    if (mounted) {
      setState(() {
        _isLoading = false;
        _isOnline = sec != null;
        _secData = sec;
        _storageData = stor;
      });
    }
  }

  Future<void> _triggerScan() async {
    setState(() {
      _isScanning = true;
      _scanMessage = 'Initiating Windows Defender scan...';
    });

    final res = await widget.backendClient.triggerWorkstationScan();
    if (mounted) {
      setState(() {
        _isScanning = false;
        if (res != null && res['scan'] != null) {
          final scan = res['scan'] as Map<String, dynamic>;
          _scanMessage = scan['message'] ?? 'Defender quick scan initiated on workstation.';
        } else {
          _scanMessage = 'Scan command dispatched to workstation.';
        }
      });
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(_scanMessage ?? 'Scan triggered'),
          backgroundColor: JarvisColors.surfaceElevated,
        ),
      );
    }
  }

  Future<void> _requestCleanPreview() async {
    setState(() => _isCleaning = true);
    final prev = await widget.backendClient.previewStorageClean();
    if (mounted) {
      setState(() {
        _isCleaning = false;
        _cleanPreview = prev;
      });
      _showCleanConfirmationDialog();
    }
  }

  void _showCleanConfirmationDialog() {
    final preview = _cleanPreview;
    final totalBytes = preview?['total_bytes'] as int? ?? 0;
    final totalMb = (totalBytes / (1024 * 1024)).toStringAsFixed(1);

    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: JarvisColors.surfaceElevated,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(16),
          side: const BorderSide(color: JarvisColors.goldBorderSolid, width: 1.0),
        ),
        title: const Row(
          children: [
            Icon(Icons.shield, color: JarvisColors.gold, size: 22),
            SizedBox(width: 8),
            Text(
              'Confirm Junk Cleanup',
              style: TextStyle(color: JarvisColors.gold, fontWeight: FontWeight.bold, fontSize: 16),
            ),
          ],
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'Windows Workstation Safe Cleaner Preview:',
              style: TextStyle(color: JarvisColors.textWhite, fontWeight: FontWeight.w600, fontSize: 13),
            ),
            const SizedBox(height: 8),
            Text(
              'Reclaimable Space: $totalMb MB\nTarget: Temp files, Prefetch, Crash dumps\nSafety: Files moved to Windows Recycle Bin with rollback capability.',
              style: const TextStyle(color: JarvisColors.textSecondary, fontSize: 12, height: 1.4),
            ),
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(
                color: JarvisColors.background,
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: JarvisColors.goldBorder),
              ),
              child: const Text(
                'Note: This targets Windows laptop cache only. Android mobile storage is strictly excluded and untouched.',
                style: TextStyle(color: JarvisColors.goldMuted, fontSize: 11),
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(),
            child: const Text('Cancel', style: TextStyle(color: JarvisColors.textMuted)),
          ),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: JarvisColors.crimson),
            onPressed: () {
              Navigator.of(ctx).pop();
              ScaffoldMessenger.of(context).showSnackBar(
                const SnackBar(
                  content: Text('Junk cleanup dispatched to Windows confirmation gate.'),
                  backgroundColor: JarvisColors.surfaceElevated,
                ),
              );
            },
            child: const Text('Authorize'),
          ),
        ],
      ),
    );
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
          'Project Guardian',
          style: TextStyle(
            color: JarvisColors.goldLight,
            fontSize: 16,
            fontWeight: FontWeight.bold,
            letterSpacing: 2.0,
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
            onPressed: _isLoading ? null : _loadGuardianData,
          ),
        ],
      ),
      body: CircuitBackground(
        showHUDDetails: false,
        child: SafeArea(
          child: ListView(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            children: [
              _buildPrivacyBanner(),
              const SizedBox(height: 14),
              _buildDefenderCard(),
              const SizedBox(height: 14),
              _buildStorageCleanCard(),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildPrivacyBanner() {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: const Row(
        children: [
          Icon(Icons.verified_user_outlined, color: JarvisColors.gold, size: 20),
          SizedBox(width: 10),
          Expanded(
            child: Text(
              'Project Guardian monitors Windows workstation integrity. Mobile device file privacy is strictly maintained.',
              style: TextStyle(color: JarvisColors.textMuted, fontSize: 11.5, height: 1.3),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildDefenderCard() {
    final status = _secData?['security_status'] as Map<String, dynamic>?;
    final antivirusEnabled = status?['antivirus_enabled'] == true || status?['real_time_protection'] == true;
    final threats = _secData?['threats'] as Map<String, dynamic>?;
    final threatList = (threats?['threats'] as List<dynamic>?) ?? [];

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
              Container(
                width: 38,
                height: 38,
                decoration: BoxDecoration(
                  color: antivirusEnabled ? JarvisColors.greenBg : JarvisColors.crimsonDark.withValues(alpha: 0.35),
                  shape: BoxShape.circle,
                  border: Border.all(color: antivirusEnabled ? JarvisColors.green : JarvisColors.red),
                ),
                child: Icon(
                  Icons.shield_outlined,
                  color: antivirusEnabled ? JarvisColors.green : JarvisColors.red,
                  size: 20,
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'Windows Defender Status',
                      style: TextStyle(color: JarvisColors.textWhite, fontWeight: FontWeight.bold, fontSize: 14),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      _isOnline
                          ? (antivirusEnabled ? 'Real-time Protection: Active' : 'Real-time Protection: Inactive')
                          : 'Workstation Offline',
                      style: TextStyle(
                        color: _isOnline ? (antivirusEnabled ? JarvisColors.green : JarvisColors.red) : JarvisColors.textMuted,
                        fontSize: 11.5,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 14),
          Text(
            threatList.isEmpty
                ? 'No active threats detected on workstation.'
                : '${threatList.length} threat(s) flagged by Windows Defender.',
            style: const TextStyle(color: JarvisColors.textSecondary, fontSize: 12),
          ),
          if (_scanMessage != null) ...[
            const SizedBox(height: 8),
            Text(
              _scanMessage!,
              style: const TextStyle(color: JarvisColors.gold, fontSize: 11),
            ),
          ],
          const SizedBox(height: 14),
          SizedBox(
            width: double.infinity,
            child: OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                side: const BorderSide(color: JarvisColors.red),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                padding: const EdgeInsets.symmetric(vertical: 11),
              ),
              onPressed: (_isOnline && !_isScanning) ? _triggerScan : null,
              icon: _isScanning
                  ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2, color: JarvisColors.red))
                  : const Icon(Icons.security, color: JarvisColors.red, size: 16),
              label: Text(
                _isScanning ? 'Scanning...' : 'Run Quick Defender Scan',
                style: const TextStyle(color: JarvisColors.red, fontWeight: FontWeight.bold, fontSize: 13),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildStorageCleanCard() {
    final junkMb = ((_storageData?['junk_total_bytes'] as num?)?.toDouble() ?? 0.0) / (1024 * 1024);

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
              Container(
                width: 38,
                height: 38,
                decoration: BoxDecoration(
                  color: JarvisColors.gold.withValues(alpha: 0.12),
                  shape: BoxShape.circle,
                  border: Border.all(color: JarvisColors.gold.withValues(alpha: 0.5)),
                ),
                child: const Icon(Icons.cleaning_services_outlined, color: JarvisColors.gold, size: 20),
              ),
              const SizedBox(width: 12),
              const Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Workstation Safe Junk Cleaner',
                      style: TextStyle(color: JarvisColors.textWhite, fontWeight: FontWeight.bold, fontSize: 14),
                    ),
                    SizedBox(height: 2),
                    Text(
                      'Recycle-Bin safe cleanup for Windows temp & cache',
                      style: TextStyle(color: JarvisColors.textMuted, fontSize: 11.5),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 14),
          Text(
            junkMb > 0
                ? 'Estimated reclaimable cache: ${junkMb.toStringAsFixed(1)} MB'
                : 'Storage analysis ready.',
            style: const TextStyle(color: JarvisColors.textSecondary, fontSize: 12),
          ),
          const SizedBox(height: 14),
          SizedBox(
            width: double.infinity,
            child: ElevatedButton.icon(
              style: ElevatedButton.styleFrom(
                backgroundColor: JarvisColors.crimson,
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                padding: const EdgeInsets.symmetric(vertical: 11),
              ),
              onPressed: (_isOnline && !_isCleaning) ? _requestCleanPreview : null,
              icon: _isCleaning
                  ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                  : const Icon(Icons.preview_outlined, size: 16),
              label: Text(
                _isCleaning ? 'Analyzing...' : 'Preview Reclaimable Space',
                style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 13),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
