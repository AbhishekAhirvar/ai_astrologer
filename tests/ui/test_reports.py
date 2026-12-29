import os
from pathlib import Path
import time
from unittest.mock import AsyncMock

import pytest

import app


@pytest.fixture
def location(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "CHARTS_DIR", str(tmp_path))
    monkeypatch.setattr(app, "REPORT_CACHE", {})
    lookup = AsyncMock(return_value=(28.61, 77.21, "New Delhi, India"))
    monkeypatch.setattr(app, "get_location_data", lookup)
    return lookup


@pytest.mark.asyncio
async def test_reports_remain_available_after_another_chart(location):
    first = await app.generate_report("Asha Rao", "Female", "1995-07-12", "14:30", "New Delhi")
    second = await app.generate_report("Asha Rao", "Female", "1995-08-12", "14:30", "New Delhi")

    for position in (1, 2, 3, 5, 6):
        assert first[position] and Path(first[position]).is_file()
        assert second[position] and Path(second[position]).is_file()
        assert first[position] != second[position]
    assert first[4].kp_data is not None and second[4].kp_data is not None

    cached = await app.generate_report("Asha Rao", "Female", "1995-07-12", "14:30", "New Delhi")
    assert cached[3] == first[3]
    assert location.await_count == 2


@pytest.mark.asyncio
async def test_missing_cached_report_is_regenerated(location):
    args = ("Asha Rao", "Female", "1995-07-12", "14:30", "New Delhi")
    initial = await app.generate_report(*args)
    Path(initial[3]).unlink()

    regenerated = await app.generate_report(*args)

    assert regenerated[3] and Path(regenerated[3]).is_file()
    assert location.await_count == 2


def test_cleanup_keeps_recent_files(tmp_path):
    current = tmp_path / "recent.png"
    expired = tmp_path / "expired.png"
    current.touch()
    expired.touch()
    old_time = time.time() - 7200
    os.utime(expired, (old_time, old_time))

    app.cleanup_old_charts(tmp_path)

    assert current.is_file()
    assert not expired.exists()


@pytest.mark.asyncio
async def test_deleted_varga_is_regenerated_on_selection(location):
    report = await app.generate_report("Asha Rao", "Female", "1995-07-12", "14:30", "New Delhi")
    first = Path(app.update_varga_display(report[4], "D12 Dwadashamsha"))
    first.unlink()

    assert Path(app.update_varga_display(report[4], "D12 Dwadashamsha")).is_file()
