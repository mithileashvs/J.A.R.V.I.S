import 'package:flutter/material.dart';
import '../services/backend_client.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';
import 'guardian_screen.dart';
import 'workstation_dashboard_screen.dart';

class AppItem {
  final String id;
  final String name;
  final Widget icon;

  const AppItem({
    required this.id,
    required this.name,
    required this.icon,
  });
}

/// Screen 7 — Apps
/// Matches the portrait screen labelled '7. APPS' in the reference image.
class AppsScreen extends StatefulWidget {
  final BackendClient backendClient;
  final bool isBackendOnline;

  const AppsScreen({
    super.key,
    required this.backendClient,
    required this.isBackendOnline,
  });

  @override
  State<AppsScreen> createState() => _AppsScreenState();
}

class _AppsScreenState extends State<AppsScreen> {
  bool _isLaunching = false;

  final List<AppItem> _apps = [
    AppItem(
      id: 'vscode',
      name: 'VS Code',
      icon: Container(
        width: 46,
        height: 46,
        decoration: BoxDecoration(
          color: const Color(0xFF007ACC),
          borderRadius: BorderRadius.circular(10),
        ),
        child: const Center(
          child: Icon(Icons.code, color: Colors.white, size: 28),
        ),
      ),
    ),
    AppItem(
      id: 'chrome',
      name: 'Chrome',
      icon: Container(
        width: 46,
        height: 46,
        decoration: const BoxDecoration(
          color: Color(0xFFEA4335),
          shape: BoxShape.circle,
        ),
        child: Center(
          child: Container(
            width: 24,
            height: 24,
            decoration: const BoxDecoration(
              color: Color(0xFF4285F4),
              shape: BoxShape.circle,
            ),
          ),
        ),
      ),
    ),
    AppItem(
      id: 'terminal',
      name: 'Terminal',
      icon: Container(
        width: 46,
        height: 46,
        decoration: BoxDecoration(
          color: const Color(0xFF1E1E1E),
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: const Color(0xFF3C3C3C)),
        ),
        child: const Center(
          child: Text(
            '>_',
            style: TextStyle(
              color: Color(0xFF00FF66),
              fontSize: 20,
              fontWeight: FontWeight.bold,
              fontFamily: 'monospace',
            ),
          ),
        ),
      ),
    ),
    AppItem(
      id: 'explorer',
      name: 'File Explorer',
      icon: Container(
        width: 46,
        height: 46,
        decoration: BoxDecoration(
          color: const Color(0xFFE5A93C),
          borderRadius: BorderRadius.circular(10),
        ),
        child: const Center(
          child: Icon(Icons.folder_open, color: Colors.white, size: 28),
        ),
      ),
    ),
    AppItem(
      id: 'github',
      name: 'GitHub',
      icon: Container(
        width: 46,
        height: 46,
        decoration: const BoxDecoration(
          color: Colors.white,
          shape: BoxShape.circle,
        ),
        child: const Center(
          child: Icon(Icons.hub, color: Colors.black, size: 28),
        ),
      ),
    ),
    AppItem(
      id: 'spotify',
      name: 'Spotify',
      icon: Container(
        width: 46,
        height: 46,
        decoration: const BoxDecoration(
          color: Color(0xFF1DB954),
          shape: BoxShape.circle,
        ),
        child: const Center(
          child: Icon(Icons.waves, color: Colors.black, size: 28),
        ),
      ),
    ),
  ];

  Future<void> _handleAppTap(AppItem app) async {
    if (!widget.isBackendOnline) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Workstation is offline. Connect to LAN to launch applications.'),
          backgroundColor: JarvisColors.surfaceElevated,
        ),
      );
      return;
    }

    setState(() => _isLaunching = true);

    try {
      // Send chat command to trigger workstation launch approval flow
      final response = await widget.backendClient.sendChatMessage(message: 'open ${app.name}');
      if (mounted) {
        setState(() => _isLaunching = false);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              response != null
                  ? 'Launch requested for ${app.name}. User confirmation required on workstation.'
                  : 'Failed to dispatch launch command.',
            ),
            backgroundColor: JarvisColors.surfaceElevated,
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        setState(() => _isLaunching = false);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Error: $e'),
            backgroundColor: JarvisColors.crimsonDark,
          ),
        );
      }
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
          'Apps',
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
          child: Column(
            children: [
              if (_isLaunching)
                const LinearProgressIndicator(
                  backgroundColor: JarvisColors.surface,
                  valueColor: AlwaysStoppedAnimation<Color>(JarvisColors.gold),
                  minHeight: 2,
                ),
              Expanded(
                child: CustomScrollView(
                  slivers: [
                    SliverPadding(
                      padding: const EdgeInsets.fromLTRB(20, 16, 20, 0),
                      sliver: SliverGrid(
                        gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                          crossAxisCount: 2,
                          mainAxisSpacing: 14,
                          crossAxisSpacing: 14,
                          childAspectRatio: 1.15,
                        ),
                        delegate: SliverChildBuilderDelegate(
                          (context, index) {
                            final app = _apps[index];
                            return _buildAppCard(app);
                          },
                          childCount: _apps.length,
                        ),
                      ),
                    ),
                    SliverPadding(
                      padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
                      sliver: SliverToBoxAdapter(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const SizedBox(height: 8),
                            const Text(
                              'WORKSTATION UTILITIES',
                              style: TextStyle(
                                color: JarvisColors.gold,
                                fontSize: 11,
                                fontWeight: FontWeight.bold,
                                letterSpacing: 1.5,
                              ),
                            ),
                            const SizedBox(height: 12),
                            _buildUtilityTile(
                              icon: Icons.speed,
                              title: 'Workstation Telemetry',
                              subtitle: 'CPU, RAM, Disk & Network diagnostics',
                              onTap: () => Navigator.of(context).push(
                                MaterialPageRoute(
                                  builder: (_) => WorkstationDashboardScreen(
                                    backendClient: widget.backendClient,
                                    isBackendOnline: widget.isBackendOnline,
                                  ),
                                ),
                              ),
                            ),
                            const SizedBox(height: 10),
                            _buildUtilityTile(
                              icon: Icons.security,
                              title: 'Project Guardian',
                              subtitle: 'Windows Defender security & junk cleanup',
                              onTap: () => Navigator.of(context).push(
                                MaterialPageRoute(
                                  builder: (_) => GuardianScreen(
                                    backendClient: widget.backendClient,
                                    isBackendOnline: widget.isBackendOnline,
                                  ),
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildUtilityTile({
    required IconData icon,
    required String title,
    required String subtitle,
    required VoidCallback onTap,
  }) {
    return Container(
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          borderRadius: BorderRadius.circular(14),
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            child: Row(
              children: [
                Container(
                  width: 40,
                  height: 40,
                  decoration: BoxDecoration(
                    color: JarvisColors.gold.withValues(alpha: 0.12),
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: JarvisColors.goldBorder),
                  ),
                  child: Icon(icon, color: JarvisColors.goldLight, size: 22),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        title,
                        style: const TextStyle(
                          color: JarvisColors.textWhite,
                          fontSize: 13.5,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        subtitle,
                        style: const TextStyle(
                          color: JarvisColors.textSecondary,
                          fontSize: 11.5,
                        ),
                      ),
                    ],
                  ),
                ),
                const Icon(Icons.chevron_right, color: JarvisColors.gold, size: 20),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildAppCard(AppItem app) {
    return Container(
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(16),
        onTap: () => _handleAppTap(app),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            app.icon,
            const SizedBox(height: 12),
            Text(
              app.name,
              style: const TextStyle(
                color: JarvisColors.textWhite,
                fontSize: 13.5,
                fontWeight: FontWeight.w600,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
