"""How tests authenticate. `tests/conftest.py` gives every test an API with this token."""

TOKEN = "a-token-that-only-the-tests-know"  # noqa: S105
AUTHORIZED = {"Authorization": f"Bearer {TOKEN}"}
