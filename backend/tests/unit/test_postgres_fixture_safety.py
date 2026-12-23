"""Test-only guards must reject drift before seed/reset, without touching Docker/DB."""
from copy import deepcopy

import pytest

from backend.tests.fixtures.postgres import assert_container_identity, compare_rows


def container():
    return {
        "Id": "task-container", "Image": "sha256:task-image", "Name": "/egate-pg-test",
        "State": {"Running": True},
        "Config": {"Labels": {"com.docker.compose.project": "egate-int01a",
                              "com.docker.compose.service": "postgres-test"}},
        "HostConfig": {"PortBindings": {
            "5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "5433"}]}},
        "NetworkSettings": {"Networks": {"egate-int01a_egate-test-net": {}}},
        "Mounts": [{"Type": "volume", "Name": "egate-int01a_egate-pgdata-test",
                    "Destination": "/var/lib/postgresql/data", "RW": True}],
    }


@pytest.mark.parametrize("change", ["id", "image", "project", "port", "network", "volume"])
def test_container_drift_rejected(change):
    value = deepcopy(container())
    if change == "id":
        value["Id"] = "other-container"
    elif change == "image":
        value["Image"] = "other-image"
    elif change == "project":
        value["Config"]["Labels"]["com.docker.compose.project"] = "demo"
    elif change == "port":
        value["HostConfig"]["PortBindings"]["5432/tcp"][0]["HostPort"] = "5432"
    elif change == "network":
        value["NetworkSettings"]["Networks"]["egate_default"] = {}
    else:
        value["Mounts"][0]["Name"] = "egate-pgdata"
    with pytest.raises(RuntimeError, match="isolation"):
        assert_container_identity(value, "task-container", "sha256:task-image")


def test_task_container_accepted():
    assert_container_identity(container(), "task-container", "sha256:task-image")


def test_stale_rows_rejected_without_exposing_values():
    with pytest.raises(RuntimeError, match="stale") as error:
        compare_rows("tickets", {"TK1": ("SECRET_HASH",)}, {"TK1": ("other",)}, False)
    assert "SECRET_HASH" not in str(error.value)


def test_unknown_rows_rejected():
    with pytest.raises(RuntimeError, match="unexpected"):
        compare_rows("tickets", {"unknown": ()}, {"TK1": ()}, False)


def test_missing_rows_only_allowed_before_seed():
    compare_rows("tickets", {}, {"TK1": ()}, False)
    with pytest.raises(RuntimeError, match="missing"):
        compare_rows("tickets", {}, {"TK1": ()}, True)
