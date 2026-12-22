from app.auth import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_password_hashing_and_verification():
    plain = "SecurePass123!"
    hashed = hash_password(plain)

    assert hashed != plain
    assert verify_password(plain, hashed) is True
    assert verify_password("WrongPassword", hashed) is False


def test_jwt_create_and_decode_valid_token():
    token = create_access_token({"sub": "42", "email": "test@example.com"})
    payload = decode_access_token(token)

    assert payload is not None
    assert payload["sub"] == "42"
    assert payload["email"] == "test@example.com"
    assert "exp" in payload


def test_jwt_decode_invalid_token_returns_none():
    assert decode_access_token("not.a.valid.token") is None
