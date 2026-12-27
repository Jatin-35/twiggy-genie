"""Passwords, tokens and profiles.

Tokens are random strings and only their SHA-256 hash is stored, so a leaked
database does not leak logins. The same token works as web cookie and MCP bearer.
"""
import hashlib
import hmac
import math
import re
import secrets
import time

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, func, select

from .db import Restaurant, Token, User, new_id, session
from .errors import AppError
from .guardrails import normalise_allergens, normalise_diet

TOKEN_DAYS = 45
DEMO_EMAIL, DEMO_PASSWORD = "demo@twiggy.example", "twiggy-demo"  # public on purpose
CITIES = {"bengaluru": "Bengaluru", "bangalore": "Bengaluru", "mumbai": "Mumbai", "delhi": "Delhi",
          "new delhi": "Delhi", "hyderabad": "Hyderabad", "chennai": "Chennai", "pune": "Pune"}


class Profile(BaseModel):
    diet: str = "veg"
    allergens: list[str] = []
    city: str = "Bengaluru"
    budget: int = Field(500, ge=1, le=100_000)
    address: str | None = Field(None, max_length=200)

    @model_validator(mode="before")
    @classmethod
    def _null_means_default(cls, data):
        return {k: v for k, v in data.items() if v is not None} if isinstance(data, dict) else data

    @field_validator("diet")
    @classmethod
    def _diet(cls, v): return normalise_diet(v)

    @field_validator("allergens")
    @classmethod
    def _allergens(cls, v): return normalise_allergens(v)

    @field_validator("city")
    @classmethod
    def _city(cls, v):
        if v.strip().lower() not in CITIES:
            raise ValueError(f"Twiggy serves {', '.join(sorted(set(CITIES.values())))}")
        return CITIES[v.strip().lower()]


class Signup(Profile):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(max_length=200)
    password: str = Field(min_length=8, max_length=200)

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        v = v.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise ValueError("Enter a valid email address")
        return v


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}:{digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, _ = stored.split(":")
    return hmac.compare_digest(hash_password(password, bytes.fromhex(salt)), stored)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(s, user_id: str) -> str:
    token = "twg_" + secrets.token_urlsafe(32)
    s.add(Token(token_hash=_hash_token(token), user_id=user_id, expires_at=time.time() + TOKEN_DAYS * 86400))
    return token


def user_from_token(token: str) -> User | None:
    with session() as s:
        row = s.get(Token, _hash_token(token))
        return s.get(User, row.user_id) if row and row.expires_at > time.time() else None


def revoke_token(token: str) -> None:
    with session() as s:
        s.execute(delete(Token).where(Token.token_hash == _hash_token(token)))


def _apply_profile(s, user: User, p: Profile) -> None:
    """Without a geocoder, an address is placed at the centre of its city's restaurants."""
    user.lat, user.lng = s.execute(select(func.avg(Restaurant.lat), func.avg(Restaurant.lng))
                                   .where(Restaurant.city == p.city)).one()
    user.city, user.diet, user.allergens, user.budget = p.city, p.diet, p.allergens, p.budget
    user.address = p.address or f"City centre, {p.city}"


def create_user(profile: Profile, email: str | None = None, name: str = "Eval user",
                password: str | None = None) -> str:
    """Create a user and return a token for them."""
    with session() as s:
        email = email or f"{new_id('eval')}@eval.twiggy.local"
        if s.scalar(select(User).where(User.email == email)):
            raise AppError("EMAIL_TAKEN", "An account with this email already exists.", 409)
        user = User(id=new_id("usr"), email=email, name=name,
                    password_hash=hash_password(password) if password else None)
        _apply_profile(s, user, profile)
        s.add(user)
        s.flush()
        return issue_token(s, user.id)


def ensure_demo_user() -> None:
    """The public test login from the README."""
    with session() as s:
        exists = s.scalar(select(User.id).where(User.email == DEMO_EMAIL))
    if not exists:
        create_user(Profile(diet="veg", allergens=["peanut"], city="Bengaluru", address="12 MG Road, Bengaluru"),
                    DEMO_EMAIL, "Demo", DEMO_PASSWORD)


def login(email: str, password: str) -> str:
    with session() as s:
        user = s.scalar(select(User).where(User.email == email.strip().lower()))
        if not user or not user.password_hash or not check_password(password, user.password_hash):
            raise AppError("BAD_LOGIN", "Wrong email or password.", 401)
        return issue_token(s, user.id)


def update_profile(user_id: str, profile: Profile) -> User:
    with session() as s:
        user = s.get(User, user_id)
        _apply_profile(s, user, profile)
        return user


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Haversine distance."""
    a1, a2 = math.radians(lat1), math.radians(lat2)
    h = (math.sin((a2 - a1) / 2) ** 2
         + math.cos(a1) * math.cos(a2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(h))
