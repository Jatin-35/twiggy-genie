import os
import tempfile

# Set before the app is imported, so tests never touch a real database or LLM.
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tempfile.mkdtemp()}/test.db"
os.environ["SIM_STEP_SECONDS"] = "20"

import pytest

from app import auth, db


@pytest.fixture(scope="session", autouse=True)
def database():
    db.init_db()


@pytest.fixture
def make_user():
    def make(diet="veg", allergens=(), city="Bengaluru", budget=500):
        token = auth.create_user(auth.Profile(diet=diet, allergens=list(allergens), city=city, budget=budget))
        return auth.user_from_token(token)
    return make
