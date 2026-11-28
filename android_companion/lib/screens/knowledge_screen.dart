import 'package:flutter/material.dart';
import '../services/backend_client.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';

class KnowledgeScreen extends StatefulWidget {
  final BackendClient backendClient;
  final bool isBackendOnline;

  const KnowledgeScreen({
    super.key,
    required this.backendClient,
    required this.isBackendOnline,
  });

  @override
  State<KnowledgeScreen> createState() => _KnowledgeScreenState();
}

class _KnowledgeScreenState extends State<KnowledgeScreen> {
  bool _isLoading = false;
  List<Map<String, dynamic>> _projects = [];
  Map<String, dynamic>? _selectedProject;
  List<Map<String, dynamic>> _facts = [];
  bool _isLoadingFacts = false;
  String _searchQuery = '';

  @override
  void initState() {
    super.initState();
    _loadProjects();
  }

  Future<void> _loadProjects() async {
    setState(() => _isLoading = true);
    final list = await widget.backendClient.fetchProjects();
    if (mounted) {
      setState(() {
        _isLoading = false;
        _projects = list ?? [];
        if (_projects.isNotEmpty) {
          _selectProject(_projects.first);
        }
      });
    }
  }

  Future<void> _selectProject(Map<String, dynamic> project) async {
    setState(() {
      _selectedProject = project;
      _isLoadingFacts = true;
    });

    final path = project['path'] as String? ?? '';
    final factsList = await widget.backendClient.fetchProjectFacts(path);

    if (mounted) {
      setState(() {
        _isLoadingFacts = false;
        _facts = factsList ?? [];
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final filteredFacts = _searchQuery.isEmpty
        ? _facts
        : _facts.where((f) {
            final content = (f['content'] as String? ?? '').toLowerCase();
            final kind = (f['kind'] as String? ?? '').toLowerCase();
            final q = _searchQuery.toLowerCase();
            return content.contains(q) || kind.contains(q);
          }).toList();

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
          'Project Knowledge Base',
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
                ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: JarvisColors.gold))
                : const Icon(Icons.refresh, color: JarvisColors.gold, size: 22),
            onPressed: _isLoading ? null : _loadProjects,
          ),
        ],
      ),
      body: CircuitBackground(
        showHUDDetails: false,
        child: SafeArea(
          child: _isLoading && _projects.isEmpty
              ? const Center(child: CircularProgressIndicator(color: JarvisColors.gold))
              : !widget.isBackendOnline && _projects.isEmpty
                  ? _buildOfflineNotice()
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        // Project Selector Horizontal Row
                        _buildProjectSelector(),
                        const SizedBox(height: 8),
                        // Search filter bar
                        Padding(
                          padding: const EdgeInsets.symmetric(horizontal: 16),
                          child: Container(
                            height: 40,
                            padding: const EdgeInsets.symmetric(horizontal: 12),
                            decoration: BoxDecoration(
                              color: JarvisColors.surfaceCard,
                              borderRadius: BorderRadius.circular(10),
                              border: Border.all(color: JarvisColors.goldBorder),
                            ),
                            child: TextField(
                              style: const TextStyle(color: JarvisColors.textWhite, fontSize: 13),
                              decoration: const InputDecoration(
                                hintText: 'Search project memory facts...',
                                hintStyle: TextStyle(color: JarvisColors.textMuted, fontSize: 12),
                                border: InputBorder.none,
                                isDense: true,
                                icon: Icon(Icons.search, color: JarvisColors.gold, size: 18),
                              ),
                              onChanged: (val) => setState(() => _searchQuery = val.trim()),
                            ),
                          ),
                        ),
                        const SizedBox(height: 10),
                        // Facts List
                        Expanded(
                          child: _isLoadingFacts
                              ? const Center(child: CircularProgressIndicator(color: JarvisColors.gold))
                              : filteredFacts.isEmpty
                                  ? const Center(
                                      child: Text(
                                        'No memory facts recorded for this repository.',
                                        style: TextStyle(color: JarvisColors.textMuted, fontSize: 12),
                                      ),
                                    )
                                  : ListView.builder(
                                      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
                                      itemCount: filteredFacts.length,
                                      itemBuilder: (context, i) {
                                        final f = filteredFacts[i];
                                        return _buildFactCard(f);
                                      },
                                    ),
                        ),
                      ],
                    ),
        ),
      ),
    );
  }

  Widget _buildOfflineNotice() {
    return Center(
      child: Container(
        margin: const EdgeInsets.all(24),
        padding: const EdgeInsets.all(24),
        decoration: BoxDecoration(
          color: JarvisColors.surfaceCard,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: JarvisColors.goldBorder),
        ),
        child: const Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.cloud_off, color: JarvisColors.goldMuted, size: 40),
            SizedBox(height: 12),
            Text(
              'Workstation Offline',
              style: TextStyle(color: JarvisColors.gold, fontWeight: FontWeight.bold, fontSize: 15),
            ),
            SizedBox(height: 8),
            Text(
              'Project repository knowledge base is stored in the Windows workstation SQLite database. Connect to LAN to view repository facts.',
              textAlign: TextAlign.center,
              style: TextStyle(color: JarvisColors.textMuted, fontSize: 12),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildProjectSelector() {
    if (_projects.isEmpty) {
      return const SizedBox.shrink();
    }

    return SizedBox(
      height: 48,
      child: ListView.builder(
        scrollDirection: Axis.horizontal,
        padding: const EdgeInsets.symmetric(horizontal: 16),
        itemCount: _projects.length,
        itemBuilder: (context, idx) {
          final p = _projects[idx];
          final isSelected = _selectedProject?['path'] == p['path'];
          final name = p['name'] as String? ?? (p['path'] as String? ?? 'Project').split('\\').last;

          return GestureDetector(
            onTap: () => _selectProject(p),
            child: Container(
              margin: const EdgeInsets.only(right: 8, top: 6, bottom: 6),
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
              decoration: BoxDecoration(
                color: isSelected ? JarvisColors.crimson : JarvisColors.surfaceCard,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(
                  color: isSelected ? JarvisColors.red : JarvisColors.goldBorder,
                ),
              ),
              child: Row(
                children: [
                  Icon(
                    Icons.folder_outlined,
                    color: isSelected ? Colors.white : JarvisColors.gold,
                    size: 16,
                  ),
                  const SizedBox(width: 6),
                  Text(
                    name,
                    style: TextStyle(
                      color: isSelected ? Colors.white : JarvisColors.textWhite,
                      fontSize: 12,
                      fontWeight: isSelected ? FontWeight.bold : FontWeight.w500,
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );
  }

  Widget _buildFactCard(Map<String, dynamic> fact) {
    final kind = (fact['kind'] as String? ?? 'fact').toUpperCase();
    final content = fact['content'] as String? ?? '';

    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceCard,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: JarvisColors.goldBorder, width: 0.8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
            decoration: BoxDecoration(
              color: JarvisColors.gold.withValues(alpha: 0.12),
              borderRadius: BorderRadius.circular(4),
              border: Border.all(color: JarvisColors.goldBorder),
            ),
            child: Text(
              kind,
              style: const TextStyle(color: JarvisColors.gold, fontSize: 10, fontWeight: FontWeight.bold),
            ),
          ),
          const SizedBox(height: 6),
          Text(
            content,
            style: const TextStyle(color: JarvisColors.textWhite, fontSize: 12.5, height: 1.35),
          ),
        ],
      ),
    );
  }
}
