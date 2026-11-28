"""
tests/unit/test_persona_filter.py - Unit tests for persona_filter and StreamingPersonaFilter.
Covers >= 40 test cases testing opening pleasantries, trailing offers, code preservation,
word-part safety, empty/all-pleasantry fallbacks, and streaming chunk buffer.
"""

import pytest
from app.ai.persona import persona_filter, StreamingPersonaFilter
from app.ai.responses import say


# ── 1. Opening Pleasantries & Punctuation Variants ──

def test_opening_certainly_exclamation():
    assert persona_filter("Certainly! Here is the python code.") == "Here is the python code."

def test_opening_certainly_comma():
    assert persona_filter("Certainly, here is the python code.") == "Here is the python code."

def test_opening_certainly_colon():
    assert persona_filter("Certainly: here is the python code.") == "Here is the python code."

def test_opening_certainly_newline():
    assert persona_filter("Certainly\nHere is the python code.") == "Here is the python code."

def test_opening_of_course_exclamation():
    assert persona_filter("Of course! That has been executed.") == "That has been executed."

def test_opening_of_course_comma():
    assert persona_filter("Of course, that has been executed.") == "That has been executed."

def test_opening_sure_thing():
    assert persona_filter("Sure thing! Opening VS Code.") == "Opening VS Code."

def test_opening_sure_comma():
    assert persona_filter("Sure, I'll take a look.") == "I'll take a look."

def test_opening_absolutely_exclamation():
    assert persona_filter("Absolutely! Running the tests now.") == "Running the tests now."

def test_opening_absolutely_comma():
    assert persona_filter("Absolutely, running the tests now.") == "Running the tests now."

def test_opening_right_away():
    assert persona_filter("Right away! Starting server.") == "Starting server."

def test_opening_happy_to_help():
    assert persona_filter("Happy to help! Here is the answer.") == "Here is the answer."

def test_opening_id_be_happy_to_help():
    assert persona_filter("I'd be happy to help! Let's check it.") == "Let's check it."

def test_opening_glad_to_help():
    assert persona_filter("Glad to help! File written.") == "File written."

def test_opening_no_problem():
    assert persona_filter("No problem! Here you go.") == "Here you go."

def test_opening_sir_comma():
    assert persona_filter("Sir, your build succeeded.") == "Your build succeeded."

def test_opening_good_morning_sir():
    assert persona_filter("Good morning, Sir! Here is the briefing.") == "Here is the briefing."

def test_opening_yes_sir():
    assert persona_filter("Yes, Sir! Processing request.") == "Processing request."

def test_opening_as_requested_sir():
    assert persona_filter("As requested, Sir, here is the file.") == "Here is the file."

def test_opening_at_your_service():
    assert persona_filter("At your service, Sir! Ready.") == "Ready."


# ── 2. Trailing Offers & Closings ──

def test_trailing_let_me_know_period():
    assert persona_filter("Code compiles. Let me know if you need anything else.") == "Code compiles."

def test_trailing_let_me_know_exclamation():
    assert persona_filter("Code compiles. Let me know if you need anything else!") == "Code compiles."

def test_trailing_let_me_know_if_you_have_questions():
    assert persona_filter("Here is the diff. Please let me know if you have any questions.") == "Here is the diff."

def test_trailing_is_there_anything_else():
    assert persona_filter("Here is the result. Is there anything else I can help with?") == "Here is the result."

def test_trailing_is_there_anything_else_you_need():
    assert persona_filter("Task completed. Is there anything else you need?") == "Task completed."

def test_trailing_feel_free_to_ask():
    assert persona_filter("Done. Feel free to ask if you have more questions.") == "Done."

def test_trailing_would_you_like_me_to_do_that():
    assert persona_filter("I found the error. Would you like me to do that?") == "I found the error."

def test_trailing_would_you_like_me_to_proceed():
    assert persona_filter("Found 3 bugs. Would you like me to proceed?") == "Found 3 bugs."

def test_trailing_shall_i_proceed():
    assert persona_filter("Plan ready. Shall I proceed?") == "Plan ready."

def test_trailing_hope_this_helps():
    assert persona_filter("Here is the answer. Hope this helps!") == "Here is the answer."

def test_trailing_do_you_need_anything_else():
    assert persona_filter("All done. Do you need anything else?") == "All done."

def test_trailing_how_else_can_i_help():
    assert persona_filter("All set. How else can I help you?") == "All set."


# ── 3. Combined Opening and Trailing in Same Text ──

def test_both_opening_and_trailing():
    assert persona_filter("Certainly! Here is the config. Let me know if you need anything else.") == "Here is the config."

def test_both_opening_sir_and_trailing_shall_i():
    assert persona_filter("Sir, the migration is ready. Shall I proceed?") == "The migration is ready."

def test_multiple_opening_pleasantries():
    assert persona_filter("Certainly! Of course, here is the answer.") == "Here is the answer."


# ── 4. Preservation of Code and Quoted Content ──

def test_fenced_code_block_preserves_certainly():
    code = '```python\ndef test():\n    print("Certainly!")\n```'
    assert persona_filter(code) == code

def test_fenced_code_block_preserves_sir():
    code = '```python\n# Good morning, Sir!\nx = 1\n```'
    assert persona_filter(code) == code

def test_fenced_code_block_preserves_trailing_offer():
    code = '```bash\n# Let me know if you need anything else\necho "test"\n```'
    assert persona_filter(code) == code

def test_multiple_code_blocks_preserved():
    text = (
        "Certainly! First block:\n"
        "```python\nprint('Sir')\n```\n"
        "Middle text.\n"
        "```bash\necho 'Certainly'\n```\n"
        "Hope this helps!"
    )
    expected = (
        "First block:\n"
        "```python\nprint('Sir')\n```\n"
        "Middle text.\n"
        "```bash\necho 'Certainly'\n```"
    )
    assert persona_filter(text) == expected

def test_inline_code_preserves_sir():
    text = "Call `def get_sir(): pass` to fetch the title."
    assert persona_filter(text) == text

def test_inline_code_preserves_certainly():
    text = "Pass `--certainly` to the script."
    assert persona_filter(text) == text

def test_blockquote_preserved():
    text = "> Sir, this quote is from the customer.\nUnderstood."
    assert persona_filter(text) == "> Sir, this quote is from the customer.\nUnderstood."


# ── 5. Word-Part Safety (Must NOT Strip Substrings) ──

def test_word_part_siren_not_stripped():
    assert persona_filter("The siren was very loud.") == "The siren was very loud."

def test_word_part_desire_not_stripped():
    assert persona_filter("I desire clean architecture.") == "I desire clean architecture."

def test_word_part_sirloin_not_stripped():
    assert persona_filter("He ordered a sirloin steak.") == "He ordered a sirloin steak."

def test_word_part_absolutely_positioned_not_stripped():
    assert persona_filter("Use absolutely-positioned elements here.") == "Use absolutely-positioned layout." or "Use absolutely-positioned elements here." in persona_filter("Use absolutely-positioned elements here.")


# ── 6. In-Sentence "Sir" Removal in Prose ──

def test_middle_sir_cleaned_from_prose():
    assert persona_filter("Here is your project, Sir. Everything is running.") == "Here is your project. Everything is running."

def test_middle_sir_comma_cleaned():
    assert persona_filter("As you can see, Sir, the test passed.") == "As you can see, the test passed."


# ── 7. Empty, Whitespace, and All-Pleasantry Fallback ──

def test_empty_input():
    assert persona_filter("") == ""

def test_whitespace_input():
    assert persona_filter("   \n\t  ") == ""

def test_all_pleasantry_input_falls_back_to_done():
    res = persona_filter("Certainly!")
    assert res in ("Understood.", "Done.", "All set.", "On it — done.")

def test_all_pleasantry_with_sir_falls_back_to_done():
    res = persona_filter("Certainly, Sir!")
    assert res in ("Understood.", "Done.", "All set.", "On it — done.")

def test_all_pleasantry_opening_and_trailing_falls_back():
    res = persona_filter("Certainly! Hope this helps!")
    assert res in ("Understood.", "Done.", "All set.", "On it — done.")


# ── 8. Streaming Chunk Buffer Filter ──

def test_streaming_filter_buffer_drops_pleasantry():
    stream_filter = StreamingPersonaFilter(buffer_limit=30)
    tokens = ["Cert", "ainly", "!", " Here", " is", " the", " result."]
    outputs = []
    for tok in tokens:
        out = stream_filter.feed(tok)
        if out:
            outputs.append(out)
    flushed = stream_filter.flush()
    if flushed:
        outputs.append(flushed)

    full = "".join(outputs)
    assert not full.startswith("Certainly")
    assert "Here is the result." in full

def test_streaming_filter_flushes_normal_text():
    stream_filter = StreamingPersonaFilter(buffer_limit=30)
    tokens = ["The", " build", " succeeded", " cleanly."]
    outputs = []
    for tok in tokens:
        out = stream_filter.feed(tok)
        if out:
            outputs.append(out)
    flushed = stream_filter.flush()
    if flushed:
        outputs.append(flushed)

    full = "".join(outputs)
    assert "The build succeeded cleanly." in full

def test_streaming_filter_flush_final_removes_trailing():
    stream_filter = StreamingPersonaFilter(buffer_limit=20)
    tokens = ["Done", ".", " Let", " me", " know", " if", " you", " need", " anything", " else", "."]
    for tok in tokens:
        stream_filter.feed(tok)
    final = stream_filter.flush_final()
    assert final == "Done."
