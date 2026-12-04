import pytest

from envmonitor import local_runtime


def test_single_instance_lock_is_released_and_log_rotation_is_bounded(tmp_path, monkeypatch):
    path = tmp_path / "events.log"
    backup = tmp_path / "events.log.1"
    monkeypatch.setattr(local_runtime, "RUN_DIR", tmp_path)
    monkeypatch.setattr(local_runtime, "LOG_FILE", path)
    monkeypatch.setattr(local_runtime, "PREVIOUS_LOG", backup)
    monkeypatch.setattr(local_runtime, "MAX_LOG_BYTES", 96)

    with local_runtime.instance_lock("console"):
        with pytest.raises(local_runtime.InstanceBusy), local_runtime.instance_lock("console"):
            pytest.fail("The second console unexpectedly acquired the lock")
    with local_runtime.instance_lock("console"):
        pass

    for index in range(10):
        local_runtime.record_event(f"运行事件 {index}")
    assert local_runtime.recent_log(1).endswith("运行事件 9")
    assert path.stat().st_size <= 96
    assert backup.stat().st_size <= 96
