"""
Reasoning Sanitizer for J.A.R.V.I.S.
Guarantees that reasoning traces (<think>...</think>) from Qwen or other thinking models
never reach the UI, LiveKit audio/TTS, or transcript storage.
"""

import re
from typing import Optional


def strip_reasoning_traces(text: str) -> str:
    """Strips <think>...</think> blocks, unclosed thinking fragments, and stray tags."""
    if not text:
        return ""
    # Strip complete <think>...</think> tags (including whitespace and multiline)
    cleaned = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL | re.IGNORECASE)
    # Strip unclosed <think>... tags if generation was truncated mid-thought
    cleaned = re.sub(r'<think>.*$', '', cleaned, flags=re.DOTALL | re.IGNORECASE)
    # Strip any stray closing tags
    cleaned = re.sub(r'</think>', '', cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


class StreamingReasoningFilter:
    """Filters out <think>...</think> blocks in real-time from an LLM token/chunk stream.
    
    Guarantees no reasoning tokens reach downstream consumers (audio emitter, TTS, UI).
    """

    def __init__(self):
        self.buffer = ""
        self.inside_think = False
        self.emitted_text = []

    def feed(self, chunk: str) -> Optional[str]:
        """Feed a new chunk of text and return the safe, non-reasoning delta to emit, or None."""
        if not chunk:
            return None

        self.buffer += chunk
        to_emit = []

        while self.buffer:
            if not self.inside_think:
                think_pos = self.buffer.lower().find("<think>")
                if think_pos != -1:
                    # Content before <think> is safe to emit
                    safe_part = self.buffer[:think_pos]
                    if safe_part:
                        to_emit.append(safe_part)
                    # Advance buffer past <think> and switch state
                    self.buffer = self.buffer[think_pos + 7:]
                    self.inside_think = True
                else:
                    lower_buf = self.buffer.lower()
                    partial_match = False
                    for i in range(1, 7):
                        if "<think>"[:i] == lower_buf[-i:]:
                            # Retain the partial prefix in buffer and emit everything before it
                            safe_len = len(self.buffer) - i
                            if safe_len > 0:
                                to_emit.append(self.buffer[:safe_len])
                                self.buffer = self.buffer[safe_len:]
                            partial_match = True
                            break
                    if not partial_match:
                        to_emit.append(self.buffer)
                        self.buffer = ""
                    break
            else:
                # We are inside <think>, look for '</think>'
                end_pos = self.buffer.lower().find("</think>")
                if end_pos != -1:
                    # Advance past </think> and switch state back
                    self.buffer = self.buffer[end_pos + 8:]
                    self.inside_think = False
                else:
                    # Still inside <think>, retain at most last 8 chars in case of partial '</think>'
                    if len(self.buffer) > 8:
                        self.buffer = self.buffer[-8:]
                    break

        delta = "".join(to_emit)
        if delta:
            self.emitted_text.append(delta)
            return delta
        return None

    def flush(self) -> Optional[str]:
        """Flush any remaining non-think buffer when stream finishes."""
        if not self.inside_think and self.buffer:
            out = strip_reasoning_traces(self.buffer)
            self.buffer = ""
            if out:
                self.emitted_text.append(out)
                return out
        self.buffer = ""
        return None

    def get_full_clean_text(self) -> str:
        return strip_reasoning_traces("".join(self.emitted_text))
