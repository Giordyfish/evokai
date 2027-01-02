"""The company CA's private key stays out of every message."""

from __future__ import annotations

import pytest

from evokai.gateway.proxy import ca


def test_a_key_written_badly_is_not_repeated() -> None:
    for value in ("MIIEvQIBADANBgkqhkiG9w0B\nAQEFAASC", "x" * 5000, "a\0b"):
        with pytest.raises(ca.CaError) as e:
            ca.material(value, "EVOKAI_PROXY_CA_KEY")
        assert value[:10] not in str(e.value) and "EVOKAI_PROXY_CA_KEY" in str(e.value)
        assert e.value.__cause__ is None and e.value.__suppress_context__
