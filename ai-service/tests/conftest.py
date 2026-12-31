import os
import sys
from pathlib import Path
import pytest
from jose import jwt

# Ensure ai-service/ is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-pytest")
os.environ.setdefault("JWT_ALGORITHM", "HS256")
os.environ.setdefault("GEMINI_API_KEY", "test-gemini-key")


@pytest.fixture
def make_token():
    def _make(user_id: int = 1, role: str = "user") -> str:
        return jwt.encode(
            {"sub": str(user_id), "role": role},
            os.environ["JWT_SECRET_KEY"],
            algorithm=os.environ["JWT_ALGORITHM"],
        )

    return _make
