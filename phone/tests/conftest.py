import pytest

import data


@pytest.fixture(autouse=True)
def clear_source_status():
    data.STATUS.clear()
    yield
    data.STATUS.clear()
