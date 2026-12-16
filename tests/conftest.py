from __future__ import annotations

import pytest

from pcg.meko import MekoClient
from pcg.meko.mock import MockTransport


@pytest.fixture()
def meko(tmp_path) -> MekoClient:
    return MekoClient(MockTransport(tmp_path / "mock.json"), "pcg-test")
