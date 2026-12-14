from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data"


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "mesh data"
    folder.mkdir()
    monkeypatch.setenv("EVANI_MESH_HOME", str(folder))
    monkeypatch.setenv("EVANI_MESH_PORT", "0")
    monkeypatch.setenv("EVANI_MESH_BLENDER", str(folder / "absent"))
    return folder


@pytest.fixture
def client(home):
    from fastapi.testclient import TestClient
    from emesh.server import create_app
    with TestClient(create_app(), base_url="http://127.0.0.1:8933", headers={"X-Evani-Mesh": "1"}) as c:
        yield c
