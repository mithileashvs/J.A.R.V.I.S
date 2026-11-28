import 'package:flutter/material.dart';
import '../theme/jarvis_theme.dart';
import 'circuit_background.dart';
import 'iron_man_helmet.dart';

enum JarvisDrawerItem {
  home,
  reminders,
  notes,
  apps,
  connection,
  settings,
  dashboard,
  guardian,
  study,
  briefing,
  focus,
  knowledge,
}

/// Screen 3 — Side Menu / Navigation Drawer
/// Matches the narrow portrait panel in the reference image.
class JarvisDrawer extends StatelessWidget {
  final JarvisDrawerItem selectedItem;
  final ValueChanged<JarvisDrawerItem> onItemSelected;

  const JarvisDrawer({
    super.key,
    required this.selectedItem,
    required this.onItemSelected,
  });

  @override
  Widget build(BuildContext context) {
    return Drawer(
      backgroundColor: JarvisColors.surfaceDrawer,
      child: Container(
        decoration: const BoxDecoration(
          color: JarvisColors.surfaceDrawer,
          border: Border(
            right: BorderSide(color: JarvisColors.goldBorder, width: 1.0),
          ),
        ),
        child: CircuitBackground(
          showHUDDetails: false,
          child: SafeArea(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const SizedBox(height: 28),
                // Header: Helmet Emblem and J.A.R.V.I.S. branding
                Center(
                  child: Column(
                    children: const [
                      IronManHelmetWidget(size: 68),
                      SizedBox(height: 14),
                      Text(
                        'J . A . R . V . I . S .',
                        style: TextStyle(
                          color: JarvisColors.goldLight,
                          fontSize: 18,
                          fontWeight: FontWeight.bold,
                          letterSpacing: 4.0,
                        ),
                      ),
                      SizedBox(height: 4),
                      Text(
                        'YOUR PERSONAL ASSISTANT',
                        style: TextStyle(
                          color: JarvisColors.gold,
                          fontSize: 9.5,
                          fontWeight: FontWeight.w600,
                          letterSpacing: 2.2,
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 32),
                // Navigation Entries (Exact Reference Order)
                Expanded(
                  child: ListView(
                    padding: const EdgeInsets.symmetric(horizontal: 16),
                    children: [
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.home,
                        title: 'Home',
                        icon: Icons.home_rounded,
                        iconColor: JarvisColors.red,
                      ),
                      const SizedBox(height: 8),
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.reminders,
                        title: 'Reminders',
                        icon: Icons.calendar_today_outlined,
                        iconColor: JarvisColors.red,
                      ),
                      const SizedBox(height: 8),
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.notes,
                        title: 'Notes',
                        icon: Icons.description_outlined,
                        iconColor: JarvisColors.red,
                      ),
                      const SizedBox(height: 8),
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.apps,
                        title: 'Apps',
                        icon: Icons.grid_view_outlined,
                        iconColor: JarvisColors.red,
                      ),
                      const SizedBox(height: 8),
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.connection,
                        title: 'Connection & AI',
                        icon: Icons.wifi,
                        iconColor: JarvisColors.red,
                      ),
                      const SizedBox(height: 8),
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.settings,
                        title: 'Settings',
                        icon: Icons.settings_outlined,
                        iconColor: JarvisColors.gold,
                      ),
                      const Padding(
                        padding: EdgeInsets.symmetric(vertical: 10),
                        child: Divider(color: JarvisColors.goldBorder, height: 1),
                      ),
                      const Padding(
                        padding: EdgeInsets.only(left: 8, bottom: 8),
                        child: Text(
                          'WORKSTATION & PRODUCTIVITY',
                          style: TextStyle(
                            color: JarvisColors.goldMuted,
                            fontSize: 9.5,
                            fontWeight: FontWeight.bold,
                            letterSpacing: 1.2,
                          ),
                        ),
                      ),
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.dashboard,
                        title: 'Workstation Dashboard',
                        icon: Icons.dashboard_outlined,
                        iconColor: JarvisColors.red,
                      ),
                      const SizedBox(height: 8),
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.guardian,
                        title: 'Project Guardian',
                        icon: Icons.security_outlined,
                        iconColor: JarvisColors.red,
                      ),
                      const SizedBox(height: 8),
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.study,
                        title: 'Study & Learning',
                        icon: Icons.school_outlined,
                        iconColor: JarvisColors.gold,
                      ),
                      const SizedBox(height: 8),
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.briefing,
                        title: 'Daily Briefing',
                        icon: Icons.wb_sunny_outlined,
                        iconColor: JarvisColors.gold,
                      ),
                      const SizedBox(height: 8),
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.focus,
                        title: 'Focus Mode',
                        icon: Icons.timer_outlined,
                        iconColor: JarvisColors.gold,
                      ),
                      const SizedBox(height: 8),
                      _buildMenuItem(
                        context: context,
                        item: JarvisDrawerItem.knowledge,
                        title: 'Knowledge Base',
                        icon: Icons.menu_book_outlined,
                        iconColor: JarvisColors.gold,
                      ),
                    ],
                  ),
                ),
                // Bottom subtle branding / status
                Padding(
                  padding: const EdgeInsets.all(16.0),
                  child: Text(
                    'v2.0 • Autonomous Local-First',
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      color: JarvisColors.textMuted.withValues(alpha: 0.6),
                      fontSize: 11,
                      letterSpacing: 1.2,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildMenuItem({
    required BuildContext context,
    required JarvisDrawerItem item,
    required String title,
    required IconData icon,
    required Color iconColor,
  }) {
    final isSelected = selectedItem == item;

    return Container(
      decoration: BoxDecoration(
        color: isSelected ? JarvisColors.crimson : Colors.transparent,
        borderRadius: BorderRadius.circular(12),
        border: isSelected
            ? Border.all(color: JarvisColors.red, width: 1.0)
            : null,
      ),
      child: Material(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(12),
        child: ListTile(
          dense: true,
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          leading: Icon(
            icon,
            color: isSelected ? Colors.white : iconColor,
            size: 20,
          ),
          title: Text(
            title,
            style: TextStyle(
              color: isSelected ? Colors.white : JarvisColors.textPrimary,
              fontWeight: isSelected ? FontWeight.w600 : FontWeight.w500,
              fontSize: 14,
            ),
          ),
          onTap: () {
            Navigator.of(context).pop(); // Close drawer
            onItemSelected(item);
          },
        ),
      ),
    );
  }
}
