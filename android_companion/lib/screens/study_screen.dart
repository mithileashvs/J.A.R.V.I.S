import 'package:flutter/material.dart';
import '../services/backend_client.dart';
import '../theme/jarvis_theme.dart';
import '../widgets/circuit_background.dart';

enum StudyTab { cheatSheets, interactiveQuiz }

class StudyScreen extends StatefulWidget {
  final BackendClient backendClient;
  final bool isBackendOnline;

  const StudyScreen({
    super.key,
    required this.backendClient,
    required this.isBackendOnline,
  });

  @override
  State<StudyScreen> createState() => _StudyScreenState();
}

class _StudyScreenState extends State<StudyScreen> {
  StudyTab _activeTab = StudyTab.cheatSheets;
  final TextEditingController _topicCtrl = TextEditingController(text: 'Binary Trees');
  final TextEditingController _answerCtrl = TextEditingController();

  bool _isSessionActive = false;
  bool _isLoading = false;
  int _currentRound = 1;
  final int _totalRounds = 3;
  String? _currentQuestion;
  String? _lastFeedback;

  final Map<String, String> _staticTopics = {
    'BFS vs DFS':
        '• BFS (Breadth-First Search): Level-by-level traversal using Queue (FIFO). Shortest path in unweighted graphs. Time: O(V+E), Space: O(V).\n• DFS (Depth-First Search): Deep exploration with backtracking using Stack/recursion. Memory-efficient for deep-narrow graphs. Time: O(V+E), Space: O(h).',
    'Four Pillars of OOP':
        '1. Encapsulation: Bundling data and methods together; hiding internal state.\n2. Abstraction: Exposing essential interfaces while hiding implementation.\n3. Inheritance: Reusing/extending properties from parent classes.\n4. Polymorphism: Single interface with type-specific behaviors (overloading/overriding).',
    'Common Time Complexities':
        '• O(1): Constant time (Hash map lookup)\n• O(log n): Logarithmic (Binary search)\n• O(n): Linear (Single loop search)\n• O(n log n): Linearithmic (MergeSort, QuickSort avg)\n• O(n²): Quadratic (Nested loops, BubbleSort)\n• O(2ⁿ): Exponential (Recursive Fibonacci)\n• O(n!): Factorial (Permutations)',
    'Stack vs Queue':
        '• Stack: LIFO (Last-In, First-Out). Push/Pop at top. Used in recursion, call stacks, undo/redo, DFS.\n• Queue: FIFO (First-In, First-Out). Enqueue at back, Dequeue at front. Used in BFS, scheduling, printer queues.',
  };

  @override
  void dispose() {
    _topicCtrl.dispose();
    _answerCtrl.dispose();
    super.dispose();
  }

  Future<void> _startQuizSession() async {
    final topic = _topicCtrl.text.trim();
    if (topic.isEmpty) return;

    if (!widget.isBackendOnline) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Interactive quiz requires Windows workstation LLM over LAN.'),
          backgroundColor: JarvisColors.crimsonDark,
        ),
      );
      return;
    }

    setState(() {
      _isLoading = true;
      _isSessionActive = true;
      _currentRound = 1;
      _currentQuestion = null;
      _lastFeedback = null;
    });

    final prompt = 'start study session on $topic';
    final res = await widget.backendClient.sendChatMessageDetailed(message: prompt);

    if (mounted) {
      setState(() {
        _isLoading = false;
        _currentQuestion = res.response ?? 'Here is your first question on $topic. Explain the core mechanism.';
      });
    }
  }

  Future<void> _submitAnswer() async {
    final ans = _answerCtrl.text.trim();
    if (ans.isEmpty) return;

    _answerCtrl.clear();
    setState(() => _isLoading = true);

    final res = await widget.backendClient.sendChatMessageDetailed(message: ans);

    if (mounted) {
      setState(() {
        _isLoading = false;
        _lastFeedback = res.response ?? 'Answer evaluated.';
        if (_currentRound < _totalRounds) {
          _currentRound++;
        } else {
          _isSessionActive = false;
        }
      });
    }
  }

  void _endSession() {
    setState(() {
      _isSessionActive = false;
      _currentQuestion = null;
      _lastFeedback = null;
      _currentRound = 1;
    });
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
          'Study & Learning',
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
              // Segmented Tab bar
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                child: Container(
                  height: 40,
                  decoration: BoxDecoration(
                    color: JarvisColors.surfaceCard,
                    borderRadius: BorderRadius.circular(20),
                    border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
                  ),
                  child: Row(
                    children: [
                      Expanded(child: _buildTab('Cheat Sheets (Offline)', StudyTab.cheatSheets)),
                      Expanded(child: _buildTab('Interactive Quiz', StudyTab.interactiveQuiz)),
                    ],
                  ),
                ),
              ),
              Expanded(
                child: _activeTab == StudyTab.cheatSheets
                    ? _buildCheatSheetsView()
                    : _buildInteractiveQuizView(),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildTab(String label, StudyTab tab) {
    final isActive = _activeTab == tab;
    return GestureDetector(
      onTap: () => setState(() => _activeTab = tab),
      child: Container(
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: isActive ? JarvisColors.crimson : Colors.transparent,
          borderRadius: BorderRadius.circular(20),
          border: isActive ? Border.all(color: JarvisColors.red, width: 1.0) : null,
        ),
        child: Text(
          label,
          style: TextStyle(
            color: isActive ? Colors.white : JarvisColors.textMuted,
            fontSize: 12,
            fontWeight: isActive ? FontWeight.bold : FontWeight.w500,
          ),
        ),
      ),
    );
  }

  Widget _buildCheatSheetsView() {
    return ListView(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
      children: _staticTopics.entries.map((e) {
        return Container(
          margin: const EdgeInsets.only(bottom: 12),
          padding: const EdgeInsets.all(14),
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
                  const Icon(Icons.school_outlined, color: JarvisColors.gold, size: 18),
                  const SizedBox(width: 8),
                  Text(
                    e.key,
                    style: const TextStyle(
                      color: JarvisColors.goldLight,
                      fontWeight: FontWeight.bold,
                      fontSize: 14,
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Text(
                e.value,
                style: const TextStyle(color: JarvisColors.textWhite, fontSize: 12.5, height: 1.4),
              ),
            ],
          ),
        );
      }).toList(),
    );
  }

  Widget _buildInteractiveQuizView() {
    return ListView(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
      children: [
        if (!_isSessionActive) ...[
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: JarvisColors.surfaceCard,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: JarvisColors.goldBorder, width: 1.0),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'Start Study Session',
                  style: TextStyle(color: JarvisColors.gold, fontWeight: FontWeight.bold, fontSize: 15),
                ),
                const SizedBox(height: 6),
                const Text(
                  'Select a CSE topic or enter a custom concept to quiz with workstation AI:',
                  style: TextStyle(color: JarvisColors.textMuted, fontSize: 12),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _topicCtrl,
                  style: const TextStyle(color: JarvisColors.textWhite, fontSize: 14),
                  decoration: InputDecoration(
                    labelText: 'Topic',
                    labelStyle: const TextStyle(color: JarvisColors.goldMuted),
                    filled: true,
                    fillColor: JarvisColors.surfaceElevated,
                    border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(10),
                      borderSide: const BorderSide(color: JarvisColors.goldBorder),
                    ),
                  ),
                ),
                const SizedBox(height: 14),
                SizedBox(
                  width: double.infinity,
                  child: ElevatedButton(
                    style: ElevatedButton.styleFrom(backgroundColor: JarvisColors.crimson),
                    onPressed: _isLoading ? null : _startQuizSession,
                    child: _isLoading
                        ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                        : const Text('Begin Quiz Session'),
                  ),
                ),
              ],
            ),
          ),
        ] else ...[
          Container(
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
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Text(
                      'Round $_currentRound of $_totalRounds',
                      style: const TextStyle(color: JarvisColors.gold, fontWeight: FontWeight.bold, fontSize: 13),
                    ),
                    TextButton(
                      onPressed: _endSession,
                      child: const Text('End Session', style: TextStyle(color: JarvisColors.red, fontSize: 12)),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Text(
                  _currentQuestion ?? 'Generating question...',
                  style: const TextStyle(color: JarvisColors.textWhite, fontSize: 13.5, height: 1.4),
                ),
                if (_lastFeedback != null) ...[
                  const Divider(color: JarvisColors.goldBorder, height: 24),
                  const Text('Evaluation & Feedback:', style: TextStyle(color: JarvisColors.goldLight, fontWeight: FontWeight.bold, fontSize: 12)),
                  const SizedBox(height: 4),
                  Text(_lastFeedback!, style: const TextStyle(color: JarvisColors.textSecondary, fontSize: 12, height: 1.3)),
                ],
                const SizedBox(height: 14),
                TextField(
                  controller: _answerCtrl,
                  maxLines: 3,
                  style: const TextStyle(color: JarvisColors.textWhite, fontSize: 13),
                  decoration: InputDecoration(
                    hintText: 'Type your answer here...',
                    hintStyle: const TextStyle(color: JarvisColors.textMuted),
                    filled: true,
                    fillColor: JarvisColors.surfaceElevated,
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                  ),
                ),
                const SizedBox(height: 10),
                SizedBox(
                  width: double.infinity,
                  child: ElevatedButton(
                    style: ElevatedButton.styleFrom(backgroundColor: JarvisColors.crimson),
                    onPressed: _isLoading ? null : _submitAnswer,
                    child: _isLoading
                        ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                        : const Text('Submit Answer'),
                  ),
                ),
              ],
            ),
          ),
        ],
      ],
    );
  }
}
