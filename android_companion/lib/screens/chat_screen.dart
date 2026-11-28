import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../models/intent_result.dart';
import '../services/backend_client.dart';
import '../services/local_assistant_engine.dart';
import '../services/offline_intent_parser.dart';
import '../services/voice_manager.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';
import '../widgets/iron_man_helmet.dart';

class ChatMessage {
  final String role;
  final String content;
  final DateTime timestamp;

  ChatMessage({
    required this.role,
    required this.content,
    DateTime? timestamp,
  }) : timestamp = timestamp ?? DateTime.now();
}

/// Screen 4 — Chat / Voice Conversation
/// Matches the portrait screen labelled '4. CHAT / VOICE CONVERSATION' in the reference image.
class ChatScreen extends StatefulWidget {
  final List<ChatMessage> initialHistory;
  final LocalAssistantEngine assistantEngine;
  final BackendClient backendClient;
  final VoiceManager voiceManager;
  final bool isBackendOnline;

  const ChatScreen({
    super.key,
    required this.initialHistory,
    required this.assistantEngine,
    required this.backendClient,
    required this.voiceManager,
    required this.isBackendOnline,
  });

  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> {
  final TextEditingController _textCtrl = TextEditingController();
  final ScrollController _scrollCtrl = ScrollController();
  late List<ChatMessage> _history;
  bool _isProcessing = false;
  String _codingMode = 'General';

  @override
  void initState() {
    super.initState();
    _history = List.from(widget.initialHistory);
    if (_history.isEmpty) {
      _history.add(ChatMessage(
        role: 'assistant',
        content: 'Greetings. How can I help?',
      ));
    }
  }

  @override
  void dispose() {
    _textCtrl.dispose();
    _scrollCtrl.dispose();
    super.dispose();
  }

  void _scrollToBottom() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scrollCtrl.hasClients) {
        _scrollCtrl.animateTo(
          _scrollCtrl.position.maxScrollExtent,
          duration: const Duration(milliseconds: 250),
          curve: Curves.easeOut,
        );
      }
    });
  }

  Future<void> _handleSend([String? presetText]) async {
    final rawText = (presetText ?? _textCtrl.text).trim();
    if (rawText.isEmpty) return;

    var query = rawText;
    if (_codingMode != 'General' &&
        (rawText.toLowerCase().contains('code') ||
            rawText.toLowerCase().contains('function') ||
            rawText.toLowerCase().contains('class') ||
            rawText.toLowerCase().contains('explain') ||
            rawText.toLowerCase().contains('error') ||
            rawText.toLowerCase().contains('bug') ||
            rawText.toLowerCase().contains('python') ||
            rawText.toLowerCase().contains('flutter'))) {
      query = '[$_codingMode mode] $rawText';
    }

    _textCtrl.clear();
    setState(() {
      _history.add(ChatMessage(role: 'user', content: rawText));
      _isProcessing = true;
    });
    _scrollToBottom();

    try {
      final parsed = OfflineIntentParser.parse(query);
      final execResult = await widget.assistantEngine.executeIntent(
        parsed,
        isBackendOnline: widget.isBackendOnline,
      );

      final responseText = execResult.speechResponse;

      if (parsed.action != CompanionAction.stop) {
        widget.voiceManager.speak(responseText);
      }

      if (mounted) {
        setState(() {
          _history.add(ChatMessage(role: 'assistant', content: responseText));
          _isProcessing = false;
        });
        _scrollToBottom();
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _history.add(ChatMessage(
            role: 'assistant',
            content: 'An error occurred while processing your request: $e',
          ));
          _isProcessing = false;
        });
        _scrollToBottom();
      }
    }
  }

  void _copyToClipboard(String text) {
    Clipboard.setData(ClipboardData(text: text));
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Text('Copied to clipboard'),
        duration: Duration(seconds: 1),
        backgroundColor: JarvisColors.surfaceElevated,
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
          onPressed: () => Navigator.of(context).pop(_history),
        ),
        title: const Text(
          'J . A . R . V . I . S .',
          style: TextStyle(
            color: JarvisColors.goldLight,
            fontSize: 16,
            fontWeight: FontWeight.bold,
            letterSpacing: 3.5,
          ),
        ),
        actions: [
          PopupMenuButton<String>(
            icon: const Icon(Icons.more_vert, color: JarvisColors.gold, size: 20),
            color: JarvisColors.surfaceElevated,
            onSelected: (val) {
              if (val == 'clear') {
                setState(() => _history.clear());
              }
            },
            itemBuilder: (context) => [
              const PopupMenuItem(
                value: 'clear',
                child: Text('Clear History', style: TextStyle(color: JarvisColors.textWhite)),
              ),
            ],
          ),
        ],
      ),
      body: CircuitBackground(
        showHUDDetails: false,
        child: SafeArea(
          child: Column(
            children: [
              // Message List
              Expanded(
                child: ListView.builder(
                  controller: _scrollCtrl,
                  padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                  itemCount: _history.length,
                  itemBuilder: (context, index) {
                    final msg = _history[index];
                    final isUser = msg.role == 'user';
                    return Padding(
                      padding: const EdgeInsets.symmetric(vertical: 8),
                      child: isUser
                          ? _buildUserBubble(msg.content)
                          : _buildAssistantBubble(msg.content),
                    );
                  },
                ),
              ),
              if (_isProcessing)
                const LinearProgressIndicator(
                  backgroundColor: JarvisColors.surface,
                  valueColor: AlwaysStoppedAnimation<Color>(JarvisColors.gold),
                  minHeight: 2,
                ),
              // Coding Explanation Mode Selector Bar
              _buildCodingModeSelector(),
              // Bottom Input Bar
              _buildInputBar(),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildCodingModeSelector() {
    final modes = ['General', 'Beginner', 'Technical', 'Line-by-Line'];
    return Container(
      height: 32,
      padding: const EdgeInsets.symmetric(horizontal: 14),
      color: JarvisColors.background,
      child: ListView.builder(
        scrollDirection: Axis.horizontal,
        itemCount: modes.length,
        itemBuilder: (context, i) {
          final m = modes[i];
          final isSel = _codingMode == m;
          return GestureDetector(
            onTap: () => setState(() => _codingMode = m),
            child: Container(
              margin: const EdgeInsets.only(right: 6, top: 2, bottom: 4),
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
              decoration: BoxDecoration(
                color: isSel ? JarvisColors.crimson : JarvisColors.surfaceCard,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: isSel ? JarvisColors.red : JarvisColors.goldBorder, width: 0.8),
              ),
              child: Text(
                m,
                style: TextStyle(
                  color: isSel ? Colors.white : JarvisColors.textMuted,
                  fontSize: 10.5,
                  fontWeight: isSel ? FontWeight.bold : FontWeight.w500,
                ),
              ),
            ),
          );
        },
      ),
    );
  }

  Widget _buildUserBubble(String text) {
    return Align(
      alignment: Alignment.centerRight,
      child: Container(
        constraints: BoxConstraints(
          maxWidth: MediaQuery.of(context).size.width * 0.78,
        ),
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        decoration: BoxDecoration(
          color: JarvisColors.crimsonBubble,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: JarvisColors.red.withValues(alpha: 0.7), width: 1.0),
        ),
        child: Text(
          text,
          style: const TextStyle(
            color: JarvisColors.textWhite,
            fontSize: 14.5,
            height: 1.35,
          ),
        ),
      ),
    );
  }

  Widget _buildAssistantBubble(String text) {
    final codeBlockRegex = RegExp(r'```([a-zA-Z0-9_\-\+]*)\n([\s\S]*?)```');
    final hasCode = codeBlockRegex.hasMatch(text);

    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        // Small Iron Man helmet avatar
        const Padding(
          padding: EdgeInsets.only(top: 4, right: 10),
          child: IronManHelmetWidget(size: 28),
        ),
        Expanded(
          child: Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: JarvisColors.surfaceCard,
              borderRadius: BorderRadius.circular(16),
              border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (!hasCode)
                  Text(
                    text,
                    style: const TextStyle(
                      color: JarvisColors.textWhite,
                      fontSize: 14,
                      height: 1.45,
                    ),
                  )
                else
                  ..._renderFormattedContent(text, codeBlockRegex),
                const SizedBox(height: 12),
                // Action row: Speaker, Copy, Thumbs Up, Thumbs Down in gold
                Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    InkWell(
                      onTap: () => widget.voiceManager.speak(text),
                      child: const Padding(
                        padding: EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                        child: Icon(Icons.volume_up_outlined, size: 18, color: JarvisColors.gold),
                      ),
                    ),
                    const SizedBox(width: 8),
                    InkWell(
                      onTap: () => _copyToClipboard(text),
                      child: const Padding(
                        padding: EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                        child: Icon(Icons.copy_outlined, size: 17, color: JarvisColors.gold),
                      ),
                    ),
                    const SizedBox(width: 8),
                    const Padding(
                      padding: EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                      child: Icon(Icons.thumb_up_outlined, size: 17, color: JarvisColors.gold),
                    ),
                    const SizedBox(width: 8),
                    const Padding(
                      padding: EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                      child: Icon(Icons.thumb_down_outlined, size: 17, color: JarvisColors.gold),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  List<Widget> _renderFormattedContent(String fullText, RegExp regex) {
    final widgets = <Widget>[];
    int lastEnd = 0;
    for (final match in regex.allMatches(fullText)) {
      if (match.start > lastEnd) {
        final preceding = fullText.substring(lastEnd, match.start).trim();
        if (preceding.isNotEmpty) {
          widgets.add(Text(
            preceding,
            style: const TextStyle(color: JarvisColors.textWhite, fontSize: 14, height: 1.45),
          ));
          widgets.add(const SizedBox(height: 8));
        }
      }
      final lang = match.group(1)?.trim();
      final code = match.group(2)?.trim() ?? '';
      widgets.add(_buildCodeBlock(lang, code));
      widgets.add(const SizedBox(height: 8));
      lastEnd = match.end;
    }
    if (lastEnd < fullText.length) {
      final trailing = fullText.substring(lastEnd).trim();
      if (trailing.isNotEmpty) {
        widgets.add(Text(
          trailing,
          style: const TextStyle(color: JarvisColors.textWhite, fontSize: 14, height: 1.45),
        ));
      }
    }
    return widgets;
  }

  Widget _buildCodeBlock(String? language, String code) {
    final langLabel = (language != null && language.isNotEmpty) ? language.toUpperCase() : 'CODE';
    return Container(
      decoration: BoxDecoration(
        color: const Color(0xFF0C0908),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: JarvisColors.goldBorder, width: 0.8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
            decoration: const BoxDecoration(
              color: Color(0x33D6A83F),
              borderRadius: BorderRadius.vertical(top: Radius.circular(9)),
            ),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text(
                  langLabel,
                  style: const TextStyle(color: JarvisColors.goldLight, fontSize: 10, fontWeight: FontWeight.bold, letterSpacing: 0.8),
                ),
                InkWell(
                  onTap: () => _copyToClipboard(code),
                  child: const Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(Icons.copy, size: 12, color: JarvisColors.gold),
                      SizedBox(width: 4),
                      Text('Copy Code', style: TextStyle(color: JarvisColors.gold, fontSize: 10, fontWeight: FontWeight.bold)),
                    ],
                  ),
                ),
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.all(10),
            child: Text(
              code,
              style: const TextStyle(
                color: Color(0xFFE6E1DC),
                fontFamily: 'monospace',
                fontSize: 12.5,
                height: 1.4,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildInputBar() {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: const BoxDecoration(
        color: JarvisColors.surface,
        border: Border(top: BorderSide(color: Color(0x33D6A83F))),
      ),
      child: Row(
        children: [
          // Red circular '+' button on left
          GestureDetector(
            onTap: () {
              ScaffoldMessenger.of(context).showSnackBar(
                const SnackBar(
                  content: Text('Quick action: Speak or type your request'),
                  duration: Duration(seconds: 1),
                  backgroundColor: JarvisColors.surfaceElevated,
                ),
              );
            },
            child: Container(
              width: 36,
              height: 36,
              decoration: BoxDecoration(
                color: JarvisColors.surfaceCard,
                shape: BoxShape.circle,
                border: Border.all(color: JarvisColors.red, width: 1.5),
              ),
              child: const Center(
                child: Icon(Icons.add, color: JarvisColors.red, size: 20),
              ),
            ),
          ),
          const SizedBox(width: 10),
          // Input pill
          Expanded(
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 16),
              height: 42,
              decoration: BoxDecoration(
                color: JarvisColors.surfaceCard,
                borderRadius: BorderRadius.circular(21),
                border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
              ),
              child: TextField(
                controller: _textCtrl,
                style: const TextStyle(color: JarvisColors.textWhite, fontSize: 14),
                decoration: const InputDecoration(
                  hintText: 'Ask something...',
                  hintStyle: TextStyle(color: JarvisColors.textMuted, fontSize: 14),
                  border: InputBorder.none,
                  isDense: true,
                  contentPadding: EdgeInsets.symmetric(vertical: 11),
                ),
                onSubmitted: (_) => _handleSend(),
              ),
            ),
          ),
          const SizedBox(width: 10),
          // Red circular send button with right chevron / arrow
          GestureDetector(
            onTap: () => _handleSend(),
            child: Container(
              width: 36,
              height: 36,
              decoration: BoxDecoration(
                color: JarvisColors.surfaceCard,
                shape: BoxShape.circle,
                border: Border.all(color: JarvisColors.red, width: 1.5),
              ),
              child: const Center(
                child: Icon(Icons.arrow_forward_ios_rounded, color: JarvisColors.red, size: 16),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
