import os
import tempfile
from collections.abc import Callable, Iterator
from io import BytesIO

os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://gem:gem@localhost:5432/gem_test"
)
os.environ["LOCAL_STORAGE_PATH"] = tempfile.mkdtemp(prefix="gem-test-files-")
os.environ["ENVIRONMENT"] = "test"
os.environ["LLM_PROVIDER"] = "mock"  # tests never call or pay for the real reader

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas
from sqlalchemy.orm import Session, sessionmaker

from app import ai_reader, jobs
from app.bids import BidRecord, apply_record
from app.db import engine, get_db
from app.main import app
from app.models import Bid, Company, User
from app.security import hash_password
from app.worker import HANDLERS, read_own

PASSWORD = "a-long-test-password"
PASSWORD_HASH = hash_password(PASSWORD)


@pytest.fixture(scope="session", autouse=True)
def schema() -> None:
    command.upgrade(Config("alembic.ini"), "head")


@pytest.fixture
def factory() -> Iterator[sessionmaker[Session]]:
    """Sessions that can commit freely; everything is rolled back after the test."""
    with engine.connect() as connection:
        outer = connection.begin()
        yield sessionmaker(connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
        outer.rollback()


@pytest.fixture
def db(factory) -> Iterator[Session]:
    with factory() as session:
        yield session


@pytest.fixture
def company(db) -> Company:
    company = Company(name="Test Co")
    db.add(company)
    db.commit()
    return company


@pytest.fixture
def make_user(db, company) -> Callable[..., User]:
    def make(*roles: str, email: str | None = None, company_id: int | None = None) -> User:
        name = "-".join(roles)
        user = User(
            company_id=company_id or company.id,
            name=name,
            email=email or f"{name}@example.com",
            roles=list(roles),
            password_hash=PASSWORD_HASH,
        )
        db.add(user)
        db.commit()
        return user

    return make


@pytest.fixture
def executive(make_user) -> User:
    return make_user("executive")


@pytest.fixture
def manager(make_user) -> User:
    return make_user("manager")


@pytest.fixture
def admin(make_user) -> User:
    return make_user("admin")


@pytest.fixture
def login(factory) -> Iterator[Callable[[User], TestClient]]:
    def override() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override

    def make(user: User | None = None) -> TestClient:
        client = TestClient(app, headers={"X-Requested-With": "gem-bids"})
        if user:
            response = client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
            assert response.status_code == 200, response.text
        return client

    yield make
    app.dependency_overrides.clear()


@pytest.fixture
def make_bid(db, company) -> Callable[..., Bid]:
    counter = iter(range(1, 10_000))

    def make(status: str = "NEW", company_id: int | None = None, **fields) -> Bid:
        record = BidRecord(
            bid_number=fields.pop("bid_number", f"GEM/2026/B/{next(counter):07d}"),
            **{f: fields.pop(f) for f in list(fields) if f in BidRecord.model_fields},
        )
        bid, _ = apply_record(db, company_id=company_id or company.id, record=record, source="test")
        bid.status = status
        for name, value in fields.items():
            setattr(bid, name, value)
        db.commit()
        return bid

    return make


@pytest.fixture
def run_jobs(factory) -> Callable[[], int]:
    def run() -> int:
        count = 0
        while read_own(factory) or jobs.run_next(HANDLERS, factory) or ai_reader.read_next(factory):
            count += 1
        return count

    return run


def make_pdf(*pages: str) -> bytes:
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    for page in pages:
        for index, line in enumerate(page.split("\n")):
            pdf.drawString(72, 780 - 16 * index, line)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()
