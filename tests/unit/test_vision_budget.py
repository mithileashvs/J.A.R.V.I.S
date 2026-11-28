"""
tests/unit/test_vision_budget.py - Unit test for image upload downscaling rule.
Verifies:
1. PNG format is strictly preserved (never converted to JPEG).
2. Large images (> 1600 px long side) are downscaled to 1600 px max dimension.
3. Images within budget (<= 1600 px) are untouched.
4. Ollama boundary is mocked.
"""

import io
import os
import base64
from unittest.mock import patch, MagicMock
from PIL import Image
import pytest
from app.main import _handle_image_upload


@pytest.mark.asyncio
async def test_large_image_downscale_preserves_png():
    """Verify 1920x1080 PNG is downscaled to 1600x900 as PNG without changing format."""
    # Create 1920x1080 test image in memory
    orig = Image.new("RGB", (1920, 1080), color=(100, 150, 200))
    buf = io.BytesIO()
    orig.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    captured_b64 = []

    def mock_ask_vision(prompt, images, history, extra_ctx):
        captured_b64.extend(images)
        return "I see a blue test image."

    with patch("app.main.ask_ollama_vision", side_effect=mock_ask_vision):
        reply = await _handle_image_upload(
            session_id="test_vision_scale_sess",
            filename="large_test.png",
            contents=png_bytes,
            message="Inspect image",
        )

    assert "I see a blue test image" in reply
    assert len(captured_b64) == 1

    # Decode and check dimensions of the base64 sent to Ollama
    sent_bytes = base64.b64decode(captured_b64[0])
    sent_img = Image.open(io.BytesIO(sent_bytes))
    assert sent_img.format == "PNG", f"Expected PNG format, got {sent_img.format}"
    assert sent_img.size == (1600, 900), f"Expected (1600, 900), got {sent_img.size}"


@pytest.mark.asyncio
async def test_in_budget_image_untouched():
    """Verify 1280x720 image is not modified."""
    orig = Image.new("RGB", (1280, 720), color=(50, 100, 150))
    buf = io.BytesIO()
    orig.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    captured_b64 = []

    def mock_ask_vision(prompt, images, history, extra_ctx):
        captured_b64.extend(images)
        return "720p image received."

    with patch("app.main.ask_ollama_vision", side_effect=mock_ask_vision):
        reply = await _handle_image_upload(
            session_id="test_vision_budget_sess",
            filename="standard_720p.png",
            contents=png_bytes,
            message="Inspect image",
        )

    assert len(captured_b64) == 1
    sent_bytes = base64.b64decode(captured_b64[0])
    sent_img = Image.open(io.BytesIO(sent_bytes))
    assert sent_img.size == (1280, 720)
