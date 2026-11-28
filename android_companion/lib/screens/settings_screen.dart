import '../services/secure_storage_service.dart';
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../services/backend_client.dart';
import '../services/voice_manager.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';

class SettingsScreen extends StatefulWidget {
  final BackendClient backendClient;
  final VoiceManager voiceManager;
  final SharedPreferences prefs;
  final VoidCallback onConfigChanged;

  const SettingsScreen({
    super.key,
    required this.backendClient,
    required this.voiceManager,
    required this.prefs,
    required this.onConfigChanged,
  });

  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen> {
  late TextEditingController _hostCtrl;
  late TextEditingController _portCtrl;
  late TextEditingController _tokenCtrl;
  late TextEditingController _remoteCtrl;
  late bool _lanEnabled;
  late int _defaultSnooze;
  late bool _fullScreenReminders;

  bool _isTestingConnection = false;
  String? _testConnectionResult;
  bool _testConnectionSuccess = false;

  bool _micPermGranted = false;
  VoiceStatusInfo? _voiceStatus;

  @override
  void initState() {
    super.initState();
    final cfg = widget.backendClient.config;
    _hostCtrl = TextEditingController(text: cfg.host);
    _portCtrl = TextEditingController(text: cfg.port.toString());
    _tokenCtrl = TextEditingController(text: cfg.apiToken);
    _remoteCtrl = TextEditingController(text: cfg.remoteEndpoint);
    _lanEnabled = cfg.isLanEnabled;
    _defaultSnooze = widget.prefs.getInt('jarvis_default_snooze') ?? 10;
    _fullScreenReminders = widget.prefs.getBool('jarvis_fullscreen_reminders') ?? true;

    _checkPermissions();
    _loadVoiceStatus();
  }

  Future<void> _loadVoiceStatus() async {
    final status = await widget.voiceManager.getVoiceStatus();
    if (mounted) {
      setState(() => _voiceStatus = status);
    }
  }

  @override
  void dispose() {
    _hostCtrl.dispose();
    _portCtrl.dispose();
    _tokenCtrl.dispose();
    _remoteCtrl.dispose();
    super.dispose();
  }

  Future<void> _checkPermissions() async {
    final mic = await widget.voiceManager.hasMicPermission();
    if (mounted) {
      setState(() => _micPermGranted = mic);
    }
  }

  Future<void> _saveSettings() async {
    final port = int.tryParse(_portCtrl.text.trim()) ?? 8000;
    final host = _hostCtrl.text.trim();
    final token = _tokenCtrl.text.trim();
    final remote = _remoteCtrl.text.trim();
    final secureStorage = SecureStorageService();
    await secureStorage.saveToken(token);
    await secureStorage.saveRemoteEndpoint(remote);

    await widget.prefs.setString('jarvis_lan_host', host);
    await widget.prefs.setInt('jarvis_lan_port', port);
    await widget.prefs.setString('jarvis_lan_token', token);
    await widget.prefs.setBool('jarvis_lan_enabled', _lanEnabled);
    await widget.prefs.setInt('jarvis_default_snooze', _defaultSnooze);
    await widget.prefs.setBool('jarvis_fullscreen_reminders', _fullScreenReminders);

    widget.backendClient.config = widget.backendClient.config.copyWith(
      host: host,
      port: port,
      apiToken: token,
      remoteEndpoint: remote,
      isLanEnabled: _lanEnabled,
    );

    widget.onConfigChanged();

    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Settings saved successfully'),
          backgroundColor: JarvisColors.surfaceElevated,
        ),
      );
    }
  }

  Future<void> _testConnection() async {
    setState(() {
      _isTestingConnection = true;
      _testConnectionResult = null;
    });

    final port = int.tryParse(_portCtrl.text.trim()) ?? 8000;
    final tempConfig = widget.backendClient.config.copyWith(
      host: _hostCtrl.text.trim(),
      port: port,
      apiToken: _tokenCtrl.text.trim(),
      isLanEnabled: _lanEnabled,
    );

    final testClient = BackendClient(config: tempConfig);
    final result = await testClient.testConnection();

    if (mounted) {
      setState(() {
        _isTestingConnection = false;
        _testConnectionResult = result.message;
        _testConnectionSuccess = result.isSuccess;
      });
    }
  }

  void _openVoiceDialog() {
    showModalBottomSheet(
      context: context,
      backgroundColor: JarvisColors.surfaceCard,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
        side: BorderSide(color: JarvisColors.goldBorder, width: 1.0),
      ),
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setMState) => Padding(
          padding: const EdgeInsets.all(20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text('Voice & Speech Settings',
                  style: TextStyle(color: JarvisColors.gold, fontSize: 16, fontWeight: FontWeight.bold)),
              const SizedBox(height: 16),
              ListTile(
                dense: true,
                contentPadding: EdgeInsets.zero,
                title: const Text('Microphone Permission', style: TextStyle(color: JarvisColors.textWhite)),
                subtitle: Text(_micPermGranted ? 'Granted' : 'Denied / Needed',
                    style: const TextStyle(color: JarvisColors.textMuted)),
                trailing: ElevatedButton(
                  style: ElevatedButton.styleFrom(backgroundColor: JarvisColors.crimson),
                  onPressed: () async {
                    final ok = await widget.voiceManager.requestMicPermission();
                    setMState(() => _micPermGranted = ok);
                    _checkPermissions();
                  },
                  child: const Text('Request'),
                ),
              ),
              ListTile(
                dense: true,
                contentPadding: EdgeInsets.zero,
                title: const Text('Speech Engine', style: TextStyle(color: JarvisColors.textWhite)),
                subtitle: Text(
                  _voiceStatus != null
                      ? 'Locale: ${_voiceStatus!.locale} • Status: ${_voiceStatus!.status}'
                      : 'British English (en-GB)',
                  style: const TextStyle(color: JarvisColors.textMuted),
                ),
                trailing: TextButton(
                  onPressed: () => widget.voiceManager.speak('Voice pipeline test.'),
                  child: const Text('Test TTS', style: TextStyle(color: JarvisColors.gold)),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  void _openRemindersDialog() {
    showModalBottomSheet(
      context: context,
      backgroundColor: JarvisColors.surfaceCard,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
        side: BorderSide(color: JarvisColors.goldBorder, width: 1.0),
      ),
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setMState) => Padding(
          padding: const EdgeInsets.all(20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text('Reminders & Notifications',
                  style: TextStyle(color: JarvisColors.gold, fontSize: 16, fontWeight: FontWeight.bold)),
              const SizedBox(height: 16),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Full-Screen Incoming Call Reminders',
                    style: TextStyle(color: JarvisColors.textWhite)),
                subtitle: const Text('Wake screen and display full-screen alert when alarm rings',
                    style: TextStyle(color: JarvisColors.textMuted, fontSize: 12)),
                value: _fullScreenReminders,
                activeThumbColor: JarvisColors.crimsonLight,
                onChanged: (val) {
                  setMState(() => _fullScreenReminders = val);
                  setState(() => _fullScreenReminders = val);
                  _saveSettings();
                },
              ),
              const SizedBox(height: 12),
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  const Text('Default Snooze Duration', style: TextStyle(color: JarvisColors.textWhite)),
                  DropdownButton<int>(
                    value: _defaultSnooze,
                    dropdownColor: JarvisColors.surfaceElevated,
                    style: const TextStyle(color: JarvisColors.gold),
                    items: [5, 10, 15, 30]
                        .map((m) => DropdownMenuItem(value: m, child: Text('$m mins')))
                        .toList(),
                    onChanged: (val) {
                      if (val != null) {
                        setMState(() => _defaultSnooze = val);
                        setState(() => _defaultSnooze = val);
                        _saveSettings();
                      }
                    },
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  void _openConnectionDialog() {
    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: JarvisColors.surfaceCard,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
        side: BorderSide(color: JarvisColors.goldBorder, width: 1.0),
      ),
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setMState) => Padding(
          padding: EdgeInsets.only(
            bottom: MediaQuery.of(ctx).viewInsets.bottom + 20,
            left: 20,
            right: 20,
            top: 20,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text('Connection Settings',
                  style: TextStyle(color: JarvisColors.gold, fontSize: 16, fontWeight: FontWeight.bold)),
              const SizedBox(height: 16),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Enable LAN Workstation Link', style: TextStyle(color: JarvisColors.textWhite)),
                subtitle: const Text('Connect to laptop backend on local network',
                    style: TextStyle(color: JarvisColors.textMuted, fontSize: 12)),
                value: _lanEnabled,
                activeThumbColor: JarvisColors.crimsonLight,
                onChanged: (val) {
                  setMState(() => _lanEnabled = val);
                  setState(() => _lanEnabled = val);
                },
              ),
              TextField(
                controller: _hostCtrl,
                style: const TextStyle(color: JarvisColors.textWhite),
                decoration: const InputDecoration(
                  labelText: 'Workstation LAN IP (e.g. 192.168.1.50)',
                  labelStyle: TextStyle(color: JarvisColors.textMuted),
                ),
              ),
              TextField(
                controller: _portCtrl,
                style: const TextStyle(color: JarvisColors.textWhite),
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: 'Backend Port (e.g. 8000)',
                  labelStyle: TextStyle(color: JarvisColors.textMuted),
                ),
              ),
              TextField(
                controller: _tokenCtrl,
                obscureText: true,
                style: const TextStyle(color: JarvisColors.textWhite),
                decoration: const InputDecoration(
                  labelText: 'API Key / Bearer Token',
                  labelStyle: TextStyle(color: JarvisColors.textMuted),
                ),
              ),
              TextField(
                controller: _remoteCtrl,
                style: const TextStyle(color: JarvisColors.textWhite),
                decoration: const InputDecoration(
                  labelText: 'Remote / Tailscale URL (e.g. https://victus:8000)',
                  labelStyle: TextStyle(color: JarvisColors.textMuted),
                ),
              ),
              const SizedBox(height: 16),
              if (_testConnectionResult != null)
                Text(
                  _testConnectionResult!,
                  style: TextStyle(
                    color: _testConnectionSuccess ? JarvisColors.green : JarvisColors.crimsonLight,
                    fontSize: 12,
                  ),
                ),
              const SizedBox(height: 12),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  OutlinedButton(
                    onPressed: _isTestingConnection
                        ? null
                        : () async {
                            await _testConnection();
                            setMState(() {});
                          },
                    child: _isTestingConnection
                        ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Text('Test', style: TextStyle(color: JarvisColors.gold)),
                  ),
                  const SizedBox(width: 10),
                  ElevatedButton(
                    style: ElevatedButton.styleFrom(backgroundColor: JarvisColors.crimson),
                    onPressed: () {
                      _saveSettings();
                      Navigator.of(ctx).pop();
                    },
                    child: const Text('Save'),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  void _openAiModelsDialog() {
    showModalBottomSheet(
      context: context,
      backgroundColor: JarvisColors.surfaceCard,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
        side: BorderSide(color: JarvisColors.goldBorder, width: 1.0),
      ),
      builder: (ctx) => const Padding(
        padding: EdgeInsets.all(20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('AI Models',
                style: TextStyle(color: JarvisColors.gold, fontSize: 16, fontWeight: FontWeight.bold)),
            SizedBox(height: 16),
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              leading: Icon(Icons.memory, color: JarvisColors.gold),
              title: Text('Primary Workstation LLM', style: TextStyle(color: JarvisColors.textWhite)),
              subtitle: Text('llama3.1:8b (via Ollama on laptop)',
                  style: TextStyle(color: JarvisColors.textMuted)),
            ),
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              leading: Icon(Icons.bolt, color: JarvisColors.gold),
              title: Text('On-Device Fallback Engine', style: TextStyle(color: JarvisColors.textWhite)),
              subtitle: Text('Deterministic Local NLU + Rule-Based Assistant',
                  style: TextStyle(color: JarvisColors.textMuted)),
            ),
          ],
        ),
      ),
    );
  }

  void _openAppearanceDialog() {
    showModalBottomSheet(
      context: context,
      backgroundColor: JarvisColors.surfaceCard,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
        side: BorderSide(color: JarvisColors.goldBorder, width: 1.0),
      ),
      builder: (ctx) => const Padding(
        padding: EdgeInsets.all(20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('Appearance',
                style: TextStyle(color: JarvisColors.gold, fontSize: 16, fontWeight: FontWeight.bold)),
            SizedBox(height: 16),
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              leading: Icon(Icons.palette_outlined, color: JarvisColors.gold),
              title: Text('Iron Man HUD Theme', style: TextStyle(color: JarvisColors.textWhite)),
              subtitle: Text('Matte charcoal #0D0D0D, Metallic gold #D4AF37, Crimson #A81C22',
                  style: TextStyle(color: JarvisColors.textMuted)),
              trailing: Icon(Icons.check, color: JarvisColors.green),
            ),
          ],
        ),
      ),
    );
  }

  void _openAboutDialog() {
    showAboutDialog(
      context: context,
      applicationName: 'J.A.R.V.I.S. Companion',
      applicationVersion: '2.0.0',
      applicationIcon: Container(
        width: 44,
        height: 44,
        decoration: BoxDecoration(
          color: JarvisColors.crimson,
          borderRadius: BorderRadius.circular(10),
        ),
        child: const Center(
          child: Icon(Icons.shield, color: JarvisColors.gold, size: 26),
        ),
      ),
      children: const [
        Text(
          'Autonomous Local-First Companion for J.A.R.V.I.S. 2.0 Personal AI Operating System.\n\nOperates independently on device with full offline alarms, device controls, and seamless LAN synchronization.',
          style: TextStyle(fontSize: 13, height: 1.4),
        ),
      ],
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
          'Settings',
          style: TextStyle(
            color: JarvisColors.gold,
            fontSize: 16,
            fontWeight: FontWeight.bold,
            letterSpacing: 2.0,
          ),
        ),
      ),
      body: CircuitBackground(
        showHUDDetails: false,
        child: SafeArea(
          child: ListView(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            children: [
              _buildSettingRow(
                icon: Icons.mic_none_outlined,
                iconColor: JarvisColors.red,
                title: 'Voice & Speech',
                subtitle: 'Speech recognition and TTS settings',
                onTap: _openVoiceDialog,
              ),
              const SizedBox(height: 10),
              _buildSettingRow(
                icon: Icons.notifications_none_outlined,
                iconColor: JarvisColors.red,
                title: 'Reminders & Notifications',
                subtitle: 'Alarm, sound and notification settings',
                onTap: _openRemindersDialog,
              ),
              const SizedBox(height: 10),
              _buildSettingRow(
                icon: Icons.wifi,
                iconColor: JarvisColors.red,
                title: 'Connection',
                subtitle: 'Laptop backend and network settings',
                onTap: _openConnectionDialog,
              ),
              const SizedBox(height: 10),
              _buildSettingRow(
                icon: Icons.psychology_outlined,
                iconColor: JarvisColors.red,
                title: 'AI Models',
                subtitle: 'Ollama and on-device model settings',
                onTap: _openAiModelsDialog,
              ),
              const SizedBox(height: 10),
              _buildSettingRow(
                icon: Icons.palette_outlined,
                iconColor: JarvisColors.gold,
                title: 'Appearance',
                subtitle: 'Theme and display settings',
                onTap: _openAppearanceDialog,
              ),
              const SizedBox(height: 10),
              _buildSettingRow(
                icon: Icons.info_outline,
                iconColor: JarvisColors.gold,
                title: 'About',
                subtitle: 'Version, licenses and help',
                onTap: _openAboutDialog,
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildSettingRow({
    required IconData icon,
    Color iconColor = JarvisColors.red,
    required String title,
    required String subtitle,
    required VoidCallback onTap,
  }) {
    final isGold = iconColor == JarvisColors.gold;
    final badgeBg = isGold
        ? JarvisColors.gold.withValues(alpha: 0.12)
        : JarvisColors.crimsonDark.withValues(alpha: 0.35);
    final badgeBorder = isGold
        ? JarvisColors.gold.withValues(alpha: 0.45)
        : JarvisColors.red.withValues(alpha: 0.45);

    return Container(
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
      ),
      child: Material(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(14),
        child: ListTile(
          onTap: onTap,
          dense: true,
          contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
          leading: Container(
            width: 38,
            height: 38,
            decoration: BoxDecoration(
              color: badgeBg,
              shape: BoxShape.circle,
              border: Border.all(color: badgeBorder),
            ),
            child: Icon(icon, color: iconColor, size: 20),
          ),
          title: Text(
            title,
            style: const TextStyle(
              color: JarvisColors.textWhite,
              fontSize: 14.5,
              fontWeight: FontWeight.w600,
            ),
          ),
          subtitle: Text(
            subtitle,
            style: const TextStyle(
              color: JarvisColors.textMuted,
              fontSize: 11.5,
            ),
          ),
          trailing: const Icon(
            Icons.chevron_right,
            color: JarvisColors.gold,
            size: 20,
          ),
        ),
      ),
    );
  }
}
