from src.main import parse_cors_origins


def test_parse_cors_origins_splits_and_trims_values():
    assert parse_cors_origins(" https://shop.example, http://localhost:3000 ") == [
        "https://shop.example",
        "http://localhost:3000",
    ]


def test_parse_cors_origins_uses_localhost_when_unset_or_empty():
    assert parse_cors_origins(None) == ["http://localhost:3000"]
    assert parse_cors_origins(" , ") == ["http://localhost:3000"]
