"""FastAPI app: REST API, /mcp, the Genie chat stream and the web page."""
import asyncio
import json
import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.routing import Route

from . import agent, auth, commerce, config, simulator, voice
from .db import User, init_db
from .errors import AppError
from .mcp_server import mcp, mcp_app
from .schemas import Cart, Menu, OrderOut, Preview, SearchResult


@asynccontextmanager
async def lifespan(_: FastAPI):
    await asyncio.to_thread(init_db)
    await asyncio.to_thread(auth.ensure_demo_user)
    task = asyncio.create_task(simulator.run())
    async with mcp.session_manager.run():
        yield
    task.cancel()


app = FastAPI(title="Twiggy Commerce API", version="1.0.0", lifespan=lifespan)
app.router.routes.append(Route("/mcp", endpoint=mcp_app))


@app.exception_handler(AppError)
async def app_error(_, e: AppError):
    return JSONResponse(e.as_dict(), status_code=e.status)


@app.exception_handler(RequestValidationError)
async def bad_request(_, e: RequestValidationError):
    first = e.errors()[0]
    where = ".".join(str(p) for p in first["loc"][1:])
    return JSONResponse({"error": {"code": "INVALID_INPUT", "message": f"{where}: {first['msg']}"}}, status_code=422)


# ---- Rate limits (in memory, enough for one instance) ----

_calls: dict[str, deque] = defaultdict(deque)


def limit(key: str, count: int, seconds: int) -> None:
    now, calls = time.time(), _calls[key]
    while calls and calls[0] < now - seconds:
        calls.popleft()
    if len(calls) >= count:
        raise AppError("RATE_LIMITED", "Too many requests. Please try again later.", 429)
    calls.append(now)


def limit_by_ip(name: str, count: int):
    def check(request: Request):
        limit(f"{name}:{request.client.host if request.client else ''}", count, 60)
    return Depends(check)


# ---- Who is calling ----

def get_token(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else request.cookies.get("session", "")


def get_user(token: Annotated[str, Depends(get_token)]) -> User:
    user = auth.user_from_token(token)
    if not user:
        raise AppError("UNAUTHORIZED", "Please log in.", 401)
    return user


Token = Annotated[str, Depends(get_token)]
CurrentUser = Annotated[User, Depends(get_user)]


def set_cookie(response: Response, token: str) -> None:
    response.set_cookie("session", token, httponly=True, samesite="lax", secure=config.COOKIE_SECURE,
                        max_age=auth.TOKEN_DAYS * 86400)


# ---- Auth and profile ----

class Login(BaseModel):
    email: str
    password: str = Field(max_length=200)


@app.post("/api/auth/signup", status_code=201, dependencies=[limit_by_ip("login", 20)])
def signup(body: auth.Signup, response: Response) -> dict:
    set_cookie(response, auth.create_user(body, body.email, body.name, body.password))
    return {"ok": True}


@app.post("/api/auth/login", dependencies=[limit_by_ip("login", 20)])
def login(body: Login, response: Response) -> dict:
    set_cookie(response, auth.login(body.email, body.password))
    return {"ok": True}


@app.post("/api/auth/logout")
def logout(token: Token, response: Response) -> dict:
    auth.revoke_token(token)
    response.delete_cookie("session")
    return {"ok": True}


def profile_out(u: User) -> dict:
    return {k: getattr(u, k) for k in ("name", "email", "city", "address", "diet", "allergens", "budget")}


@app.get("/api/profile")
def get_profile(user: CurrentUser) -> dict:
    return profile_out(user)


@app.put("/api/profile")
def put_profile(body: auth.Profile, user: CurrentUser) -> dict:
    return profile_out(auth.update_profile(user.id, body))


@app.post("/api/mcp-token")
def mcp_token(user: CurrentUser) -> dict:
    """A separate token to paste into Claude Desktop, Cursor or MCP Inspector."""
    with auth.session() as s:
        return {"token": auth.issue_token(s, user.id)}


@app.post("/api/eval/token", dependencies=[limit_by_ip("eval", 120)])
def eval_token(profile: auth.Profile) -> dict:
    """Required by the brief: a fresh user with this profile, and their MCP bearer token."""
    return {"token": auth.create_user(profile)}


# ---- Commerce ----

@app.get("/api/restaurants")
def restaurants(user: CurrentUser, query: str = "", cuisine: str | None = None, veg_only: bool = False,
                max_price: int | None = None, min_rating: float | None = None, max_eta_minutes: int | None = None,
                min_spice: int | None = None, max_spice: int | None = None,
                sort_by: Literal["rating", "price", "eta"] = "rating",
                limit: Annotated[int, Query(ge=1, le=10)] = 10) -> SearchResult:
    return commerce.search_restaurants(user.id, query, cuisine, veg_only, max_price, min_rating, max_eta_minutes,
                                       min_spice, max_spice, sort_by=sort_by, limit=limit)


@app.get("/api/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, user: CurrentUser) -> Menu:
    return commerce.get_menu(user.id, restaurant_id)


class CartChange(BaseModel):
    dish_id: str
    quantity: int = Field(1, ge=0, le=config.MAX_QUANTITY)
    mode: Literal["add", "set"] = "add"
    replace_cart: bool = False


@app.get("/api/cart")
def cart(user: CurrentUser) -> Cart:
    return commerce.view_cart(user.id)


@app.post("/api/cart/items")
def change_cart(body: CartChange, user: CurrentUser) -> Cart:
    return commerce.add_to_cart(user.id, **body.model_dump())


@app.post("/api/orders/preview")
def preview(user: CurrentUser) -> Preview:
    return commerce.preview_order(user.id)


class PlaceOrder(BaseModel):
    confirmation_id: str


@app.post("/api/orders", status_code=201)
def place(body: PlaceOrder, user: CurrentUser) -> OrderOut:
    return commerce.place_order(user.id, body.confirmation_id)


@app.get("/api/orders")
def orders(user: CurrentUser) -> list[OrderOut]:
    return commerce.list_orders(user.id)


@app.get("/api/orders/{order_id}")
def order(order_id: str, user: CurrentUser) -> OrderOut:
    return commerce.track_order(user.id, order_id)


@app.post("/api/orders/{order_id}/cancel")
def cancel(order_id: str, user: CurrentUser) -> OrderOut:
    return commerce.cancel_order(user.id, order_id)


# ---- Streams (server-sent events) ----

def sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class ChatMessage(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = None
    spoken: bool = False  # the reply will be read aloud


@app.post("/api/chat")
async def chat(body: ChatMessage, user: CurrentUser, token: Token):
    limit(f"chat:{user.id}", 20, 60)
    limit("chat:all", config.DAILY_CHAT_LIMIT, 86400)
    conversation = await asyncio.to_thread(agent.load_conversation, user.id, body.conversation_id)

    async def events():
        try:
            async for event in agent.chat(user, token, conversation, body.message, spoken=body.spoken):
                yield sse(event)
        except AppError as e:
            yield sse({"type": "error", "message": e.message})
        except Exception:
            logging.exception("Chat turn failed")
            yield sse({"type": "error", "message": "Genie had a problem. Please try again."})

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)


@app.post("/api/voice/transcribe")
async def transcribe(request: Request, user: CurrentUser) -> dict:
    """The body is the recording itself, up to 30 seconds."""
    limit(f"voice:{user.id}", 30, 60)
    limit("voice:all", config.DAILY_CHAT_LIMIT, 86400)
    if int(request.headers.get("content-length") or 0) > 3_000_000 or len(audio := await request.body()) > 3_000_000:
        raise AppError("TOO_LONG", "That recording is too long. Please keep it under 30 seconds.", 413)
    return await voice.transcribe(audio, request.headers.get("content-type", "audio/webm").split(";")[0])


class Speech(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    language: str = Field("en-IN", pattern="^[a-z]{2}-IN$")


@app.post("/api/voice/speak")
async def speak(body: Speech, user: CurrentUser) -> Response:
    limit(f"voice:{user.id}", 30, 60)
    limit("voice:all", config.DAILY_CHAT_LIMIT, 86400)
    chunks = voice.speak(body.text, body.language)
    first = await anext(chunks, b"")  # wait for some audio, so a failure is still a proper error response

    async def audio():
        yield first
        async for chunk in chunks:
            yield chunk
    return StreamingResponse(audio(), media_type="audio/mpeg")


@app.get("/api/events")
async def order_events(request: Request, user: CurrentUser):
    """Pushes an order to the browser whenever its status changes."""
    async def events():
        seen = {o.order_id: o.status for o in await asyncio.to_thread(commerce.list_orders, user.id)}
        beat = 0
        while not await request.is_disconnected():
            if simulator.has_open_orders():
                for o in await asyncio.to_thread(commerce.list_orders, user.id):
                    if seen.get(o.order_id) != o.status:
                        seen[o.order_id] = o.status
                        yield sse({"type": "order", "order": o.model_dump()})
            beat += 1
            if beat % 8 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)


# ---- Web page ----

@app.get("/healthz")
def health() -> dict:
    return {"ok": True}


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(config.ROOT / "static" / "index.html")


app.mount("/static", StaticFiles(directory=config.ROOT / "static"), name="static")
