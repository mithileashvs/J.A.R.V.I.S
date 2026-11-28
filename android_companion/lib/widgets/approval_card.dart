import 'package:flutter/material.dart';
import '../services/backend_client.dart';
import '../theme/jarvis_theme.dart';

class ApprovalCard extends StatefulWidget {
  final Map<String, dynamic> request;
  final BackendClient backendClient;
  final VoidCallback onDismissed;

  const ApprovalCard({
    super.key,
    required this.request,
    required this.backendClient,
    required this.onDismissed,
  });

  @override
  State<ApprovalCard> createState() => _ApprovalCardState();
}

class _ApprovalCardState extends State<ApprovalCard> {
  bool _isResolving = false;
  String? _resolvedStatus;

  Future<void> _handleResolution(bool approved) async {
    if (_isResolving) return;

    setState(() {
      _isResolving = true;
      _resolvedStatus = approved ? 'Authorizing execution...' : 'Rejecting request...';
    });

    final id = widget.request['id'] as String? ?? '';
    final result = await widget.backendClient.resolveConfirmation(
      confirmationId: id,
      approved: approved,
    );

    if (mounted) {
      setState(() {
        if (approved) {
          final exec = result?['execution'] as Map<String, dynamic>?;
          if (exec != null && exec['status'] == 'ok') {
            _resolvedStatus = 'Approved & Launched.';
          } else {
            _resolvedStatus = 'Approved.';
          }
        } else {
          _resolvedStatus = 'Rejected. Action cancelled.';
        }
      });

      // Dismiss card after brief visual confirmation
      Future.delayed(const Duration(milliseconds: 1400), () {
        if (mounted) widget.onDismissed();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final tool = widget.request['tool'] as String? ?? 'Application';
    final reason = widget.request['reason'] as String? ?? 'Action requires confirmation';
    final args = widget.request['args'] as Map<String, dynamic>? ?? {};
    final appName = args['app_name'] as String? ?? '';

    return Container(
      margin: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: JarvisColors.surfaceElevated,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: JarvisColors.goldBorderSolid, width: 1.5),
        boxShadow: [
          BoxShadow(
            color: JarvisColors.gold.withValues(alpha: 0.15),
            blurRadius: 12,
            spreadRadius: 1,
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            children: [
              const Icon(Icons.security, color: JarvisColors.gold, size: 18),
              const SizedBox(width: 8),
              const Expanded(
                child: Text(
                  'WORKSTATION APPROVAL REQUIRED',
                  style: TextStyle(
                    color: JarvisColors.gold,
                    fontWeight: FontWeight.bold,
                    fontSize: 12,
                    letterSpacing: 0.8,
                  ),
                ),
              ),
              if (!_isResolving)
                IconButton(
                  icon: const Icon(Icons.close, size: 16, color: JarvisColors.textMuted),
                  padding: EdgeInsets.zero,
                  constraints: const BoxConstraints(),
                  onPressed: widget.onDismissed,
                ),
            ],
          ),
          const SizedBox(height: 10),
          Text(
            appName.isNotEmpty ? 'Launch $appName?' : 'Execute $tool?',
            style: const TextStyle(
              fontSize: 16,
              fontWeight: FontWeight.bold,
              color: JarvisColors.textWhite,
            ),
          ),
          const SizedBox(height: 4),
          Text(
            reason,
            style: const TextStyle(fontSize: 13, color: JarvisColors.textMuted),
          ),
          const SizedBox(height: 14),
          if (_resolvedStatus != null)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Row(
                children: [
                  const SizedBox(
                    width: 14,
                    height: 14,
                    child: CircularProgressIndicator(
                      strokeWidth: 2,
                      valueColor: AlwaysStoppedAnimation<Color>(JarvisColors.gold),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Text(
                    _resolvedStatus!,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                      color: JarvisColors.gold,
                    ),
                  ),
                ],
              ),
            )
          else
            Row(
              children: [
                Expanded(
                  child: OutlinedButton(
                    style: OutlinedButton.styleFrom(
                      foregroundColor: JarvisColors.crimsonLight,
                      side: BorderSide(color: JarvisColors.crimsonBorder),
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(8),
                      ),
                    ),
                    onPressed: _isResolving ? null : () => _handleResolution(false),
                    child: const Text('REJECT'),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: ElevatedButton(
                    style: ElevatedButton.styleFrom(
                      backgroundColor: JarvisColors.crimson,
                      foregroundColor: JarvisColors.textWhite,
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(8),
                      ),
                    ),
                    onPressed: _isResolving ? null : () => _handleResolution(true),
                    child: const Text('APPROVE'),
                  ),
                ),
              ],
            ),
        ],
      ),
    );
  }
}
