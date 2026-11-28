import pytest
import uuid
from unittest.mock import AsyncMock, patch
from app.main import chat
from app.pipeline import ChatRequest
from app.memory.memory import get_history

@pytest.mark.asyncio
async def test_remember_command_saves_and_broadcasts_user_message():
    session_id = f"test-user-cmd-{uuid.uuid4()}"
    req = ChatRequest(message="remember that my favourite color is cyan", session_id=session_id)
    
    with patch("app.main.manager.broadcast", new_callable=AsyncMock) as mock_broadcast:
        resp = await chat(req)
        assert "cyan" in resp.response.lower()
        
        # Verify user message was saved in history
        history = get_history(session_id, limit=10)
        user_msgs = [m for m in history if m.get("role") == "user"]
        assert len(user_msgs) >= 1
        assert "favourite color is cyan" in user_msgs[0]["content"]

        # Verify broadcast sent user role message
        broadcast_roles = [call.args[0].get("role") for call in mock_broadcast.call_args_list if "role" in call.args[0]]
        assert "user" in broadcast_roles
        assert "assistant" in broadcast_roles

@pytest.mark.asyncio
async def test_switch_command_saves_and_broadcasts_user_message():
    session_id = f"test-user-cmd-{uuid.uuid4()}"
    req = ChatRequest(message="we switched to Rust for this project", session_id=session_id)
    
    with patch("app.main.manager.broadcast", new_callable=AsyncMock) as mock_broadcast:
        resp = await chat(req)
        assert "rust" in resp.response.lower()
        
        # Verify user message was saved in history
        history = get_history(session_id, limit=10)
        user_msgs = [m for m in history if m.get("role") == "user"]
        assert len(user_msgs) >= 1
        assert "switched to Rust" in user_msgs[0]["content"]

        broadcast_roles = [call.args[0].get("role") for call in mock_broadcast.call_args_list if "role" in call.args[0]]
        assert "user" in broadcast_roles
        assert "assistant" in broadcast_roles

@pytest.mark.asyncio
async def test_status_command_saves_and_broadcasts_user_message():
    session_id = f"test-user-cmd-{uuid.uuid4()}"
    req = ChatRequest(message="this project is completed", session_id=session_id)
    
    with patch("app.main.manager.broadcast", new_callable=AsyncMock) as mock_broadcast:
        resp = await chat(req)
        assert "completed" in resp.response.lower()
        
        # Verify user message was saved in history
        history = get_history(session_id, limit=10)
        user_msgs = [m for m in history if m.get("role") == "user"]
        assert len(user_msgs) >= 1
        assert "completed" in user_msgs[0]["content"]

        broadcast_roles = [call.args[0].get("role") for call in mock_broadcast.call_args_list if "role" in call.args[0]]
        assert "user" in broadcast_roles
        assert "assistant" in broadcast_roles
