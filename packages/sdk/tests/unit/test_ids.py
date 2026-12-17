import time
from uuid import UUID

import pytest
from dbsay.ids import new_id

pytestmark = pytest.mark.unit


def test_ids_are_version_7_and_sort_by_time():
    first = new_id()
    time.sleep(0.002)
    second = new_id()
    assert first < second
    assert UUID(first).version == 7
    assert UUID(first).variant == "specified in RFC 4122"
    assert abs((UUID(first).int >> 80) / 1000 - time.time()) < 5
