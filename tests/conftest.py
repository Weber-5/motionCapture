from pathlib import Path
from tempfile import TemporaryDirectory

import pytest


@pytest.fixture
def scratch():
    with TemporaryDirectory(prefix="mocap-") as folder:
        yield Path(folder)
