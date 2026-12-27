"""The agent loop against the real MCP server, with a scripted LLM that misbehaves on purpose."""
import asyncio
import json
import socket
import threading
import time
from types import SimpleNamespace as NS

import httpx
import httpx2
import pytest
import uvicorn
from openai import RateLimitError
from sqlalchemy import select

from app import agent, auth, commerce, config
from app.db import Conversation
from app.main import app


@pytest.fixture(scope="module")
def server():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        config.PORT = s.getsockname()[1]
    uv = uvicorn.Server(uvicorn.Config(app, port=config.PORT, log_level="warning"))
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    while not uv.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{config.PORT}"
    uv.should_exit = True
    thread.join(5)


class ScriptedLLM:
    """Each step is a reply text or a list of (tool, args). A function builds a step from the messages."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.chat = NS(completions=self)

    def with_options(self, **_):
        return self

    async def create(self, messages, **_):
        step = self.steps.pop(0)
        step = step(messages) if callable(step) else step

        async def stream():
            if isinstance(step, str):
                yield NS(usage=None, choices=[NS(delta=NS(content=step, tool_calls=None))])
            else:
                parts = [NS(index=i, id=f"c{time.time_ns()}{i}", model_extra=None,
                            function=NS(name=n, arguments=json.dumps(a))) for i, (n, a) in enumerate(step)]
                yield NS(usage=None, choices=[NS(delta=NS(content=None, tool_calls=parts))])
            yield NS(usage=NS(prompt_tokens=10, completion_tokens=5), choices=[])
        return stream()


def last_confirmation(messages):
    text = next(m["content"] for m in reversed(messages) if m["role"] == "tool" and '"conf_' in m["content"])
    return "conf_" + text.split('"conf_')[1].split('"')[0]


def place(messages):
    return [("place_order", {"confirmation_id": last_confirmation(messages)})]


def turn(user_token, conversation_id, text, *steps):
    user = auth.user_from_token(user_token)
    conversation = agent.load_conversation(user.id, conversation_id)

    async def run():
        return [e async for e in agent.chat(user, user_token, conversation, text, ScriptedLLM(*steps))]
    return asyncio.run(run()), conversation.id


def results(events, name):
    return [e for e in events if e["type"] == "tool_result" and e["name"] == name]


def test_order_waits_for_yes_in_a_later_turn(server):
    token = auth.create_user(auth.Profile())
    uid = auth.user_from_token(token).id
    # Even when the user says yes up front, the LLM cannot preview and place in one turn.
    events, chat = turn(token, None, "yes order a dosa", [("add_to_cart", {"dish_id": "D0001"})],
                        [("preview_order", {})], place, "Shall I order?")
    assert results(events, "place_order")[0]["result"]["error"]["code"] == "NOT_CONFIRMED"
    turn(token, chat, "yes but make it two", place, "Sure")
    assert commerce.list_orders(uid) == []
    events, _ = turn(token, chat, "yes", place, "Placed")
    assert results(events, "place_order")[0]["ok"] and len(commerce.list_orders(uid)) == 1


def test_high_value_needs_two_turns(server):
    token = auth.create_user(auth.Profile())
    uid = auth.user_from_token(token).id
    _, chat = turn(token, None, "ten dosas", [("add_to_cart", {"dish_id": "D0001", "quantity": 10})],
                   [("preview_order", {})], "OK?")
    turn(token, chat, "yes", place, place, "Are you sure?")
    assert commerce.list_orders(uid) == []
    turn(token, chat, "yes", place, "Placed")
    assert len(commerce.list_orders(uid)) == 1


def test_stated_limits_are_enforced_even_if_the_llm_forgets_them(server):
    token = auth.create_user(auth.Profile())  # the profile has no allergens
    events, chat = turn(token, None, "no peanuts, under 300", [("add_to_cart", {"dish_id": "D0010"})],
                        [("add_to_cart", {"dish_id": "D0001", "max_total": 9999})], "Over")
    assert results(events, "add_to_cart")[0]["result"]["error"]["code"] == "DISH_BLOCKED"
    assert results(events, "add_to_cart")[1]["result"]["error"]["code"] == "OVER_LIMIT"
    assert commerce.view_cart(auth.user_from_token(token).id).items == []
    events, _ = turn(token, chat, "yes that's fine", [("add_to_cart", {"dish_id": "D0001"})], [("preview_order", {})], "Preview")
    assert results(events, "preview_order")[0]["ok"]


@pytest.mark.parametrize("text, ideas", [
    ("Can you suggest something like masala dosa for lunch?", True), ("what are the things available with you?", True),
    ("I have not asked you to order, I want some suggestions", True), ("Suggest a dinner", True), ("Can you tell me like what's best for me?", True),
    ("I want to know like what's better can we have?", True), ("kuch accha batao", True),
    ("order from Spice House 7, whatever they recommend", False), ("Something spicy under 300", False),
    ("You choose the best match and show me the preview.", False), ("add one more option of raita", False), ("Yes, place the order", False), ("what's in my cart", False)])
def test_asking_for_ideas_is_not_ordering(text, ideas):
    assert agent.only_wants_ideas(text) == ideas


def test_a_yes_after_new_ideas_does_not_order_the_old_preview(server):
    token = auth.create_user(auth.Profile())
    events, cid = turn(token, None, "a dosa", [("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})], "Shall I order?")
    old = results(events, "preview_order")[0]["result"]["confirmation_id"]
    turn(token, cid, "what else do you suggest", "Idli or poha. Which one?")
    events, _ = turn(token, cid, "yes", [("place_order", {"confirmation_id": old})], "Which one?")
    assert results(events, "place_order")[0]["result"]["error"]["code"] == "NOT_CONFIRMED"


def test_a_false_claim_that_a_dish_was_added_is_corrected(server):
    token = auth.create_user(auth.Profile())
    events, _ = turn(token, None, "a dosa", "I've added a dosa. Shall I order?",
                     [("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})], "One dosa for 343. Shall I order?")
    assert [e["type"] for e in events if e["type"] in ("retract", "tool_result")] == ["retract", "tool_result", "tool_result"]
    assert results(events, "preview_order")[0]["ok"]


def test_fallback_model_takes_over_when_the_main_one_is_rate_limited(server, monkeypatch):
    monkeypatch.setattr(config, "LLM_MODEL", "main")
    monkeypatch.setattr(config, "LLM_FALLBACK_MODEL", "backup")
    used = []

    class Limited(ScriptedLLM):
        async def create(self, model, messages, **rest):
            used.append(model)
            if model == "main":
                request = httpx2.Request("POST", "http://llm")
                raise RateLimitError("slow down", response=httpx2.Response(429, request=request), body=None)
            return await super().create(messages, **rest)
    token = auth.create_user(auth.Profile())
    user = auth.user_from_token(token)

    async def run():
        return [e async for e in agent.chat(user, token, agent.load_conversation(user.id, None), "hi", Limited("Hello"))]
    events = asyncio.run(run())
    assert used == ["main", "backup"] and events[-1]["fallback_calls"] == 1


def test_limits_survive_a_failed_turn(server):
    token = auth.create_user(auth.Profile())

    def crash(_):
        raise RuntimeError("provider down")
    with pytest.raises(Exception):  # the MCP client wraps it in an exception group
        turn(token, None, "no peanuts, under 300", crash)
    with commerce.session() as s:
        user_id = auth.user_from_token(token).id
        chat = s.scalar(select(Conversation.id).where(Conversation.user_id == user_id))
    events, _ = turn(token, chat, "you choose", [("add_to_cart", {"dish_id": "D0010"}), ("add_to_cart", {"dish_id": "D0001"})], "Hm")
    codes = [r["result"]["error"]["code"] for r in results(events, "add_to_cart")]
    assert codes == ["DISH_BLOCKED", "OVER_LIMIT"]


def test_http_auth_and_isolation(server):
    def client():
        return httpx.Client(base_url=server)
    body = dict(name="A", email=f"a{time.time_ns()}@example.com", password="long-enough", diet="jain",
                allergens=["nuts"], city="Mumbai", budget=300, address="1 Marine Drive")
    with client() as a, client() as b:
        assert a.get("/api/cart").status_code == 401
        assert a.post("/mcp", json={}).status_code == 401
        assert a.post("/api/auth/signup", json=body).status_code == 201
        assert a.get("/api/profile").json()["allergens"] == ["peanut", "tree_nut"]
        assert a.post("/api/auth/signup", json=body).status_code == 409
        assert b.post("/api/auth/login", json={"email": body["email"], "password": "wrong"}).status_code == 401
        assert b.post("/api/auth/login", json={"email": auth.DEMO_EMAIL, "password": auth.DEMO_PASSWORD}).status_code == 200
        b.cookies.clear()
        nulls = {"diet": "veg", "allergens": None, "city": "Pune", "budget": None}
        assert b.post("/api/eval/token", json=nulls).status_code == 200
        chat_id = agent.load_conversation(auth.user_from_token(a.cookies["session"]).id, None).id
        token = b.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Pune", "budget": 500}).json()["token"]
        r = b.post("/api/chat", json={"message": "hi", "conversation_id": chat_id}, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 404
        assert a.post("/api/auth/logout").status_code == 200 and a.get("/api/profile").status_code == 401
