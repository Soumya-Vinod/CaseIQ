"""API-07 and API-08: a 422 names the field and the reason, survives a validator
that raises ValueError, and never repeats what was typed."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, field_validator
from pydantic_core import PydanticCustomError

from app.api.v1.auth import router as auth_router
from app.core.exceptions import register_exception_handlers
from app.db.base import get_db

TYPED = "hunter2"


class Checked(BaseModel):
    model_config = ConfigDict(extra="forbid")
    colour: str = "red"
    size: str = "small"
    shape: str = "round"

    @field_validator("colour")
    @classmethod
    def _colour(cls, v):
        if v != "red":
            raise ValueError(f"unknown colour {v}")
        return v

    @field_validator("size")
    @classmethod
    def _size(cls, v):
        if v != "small":
            raise PydanticCustomError("size_unknown", "Choose a size from the list.")
        return v

    @field_validator("shape")
    @classmethod
    def _shape(cls, v):
        if v != "round":
            raise PydanticCustomError("shape_unknown", "No shape called {typed}.", {"typed": v})
        return v


@pytest.fixture(scope="module")
def client():
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(auth_router)
    # A rejected body never reaches the route, so no database is needed.
    app.dependency_overrides[get_db] = lambda: None

    @app.post("/checked")
    def checked(payload: Checked):
        return payload

    return TestClient(app, raise_server_exceptions=False)


def _error(response) -> dict:
    assert response.status_code == 422, response.text
    assert TYPED not in response.text
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    for problem in error["details"]:
        assert set(problem) == {"loc", "type", "msg"}
    return error


@pytest.mark.parametrize(("body", "message"), [
    ({"colour": TYPED}, "Colour is not valid."),  # ValueError: used to be a 500
    ({"size": TYPED}, "Choose a size from the list."),
    ({"shape": TYPED}, "Shape is not valid."),  # its text would quote the input
    ({TYPED: 1}, "The request is not valid."),  # the input is the field name
])
def test_validator_errors(client, body, message):
    assert _error(client.post("/checked", json=body))["message"] == message


REGISTER = {"email": "a@example.com", "full_name": "A Person", "password": "long-enough-1"}


@pytest.mark.parametrize(("change", "message"), [
    ({"password": TYPED}, "Password must be at least 8 characters."),
    ({"password": TYPED * 20}, "Password must be at most 128 characters."),
    ({"password": [TYPED]}, "Password must be text."),
    ({"password": None}, "Password must be text."),
    ({"email": f"{TYPED}@"}, "Email must be a valid email address."),
    ({"email": f"{TYPED} x@example.com"}, "Email must be a valid email address."),
    ({"full_name": "A", "password": TYPED},
     "Full name must be at least 2 characters. Password must be at least 8 characters."),
])
def test_sign_up_says_what_to_change(client, change, message):
    assert _error(client.post("/auth/register", json=REGISTER | change))["message"] == message


def test_missing_field(client):
    error = _error(client.post("/auth/login", json={"email": "a@example.com"}))
    assert error["message"] == "Password is required."
    assert error["details"] == [
        {"loc": ["body", "password"], "type": "missing", "msg": "Password is required."},
    ]


@pytest.mark.parametrize("body", [f'{{"password": "{TYPED}", }}', f'"{TYPED}"'])
def test_a_malformed_body_is_not_repeated(client, body):
    _error(client.post("/auth/login", content=body, headers={"content-type": "application/json"}))
