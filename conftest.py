"""
Test isolation for both test trees (server/tests and tests).

Track data under data/tracks is user state: imagery alignment saved from the iPad, locked
corner maps and reference lines. Tests must neither read it (results would depend on what
the user last saved) nor write to it. Every test gets a private track storage directory that
only contains a copy of the surveyed track geometry shipped with the project.
"""
import os
import shutil
import sys

import pytest

SERVER_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server")
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

from app.core import track_db  # noqa: E402

REAL_TRACK_DIR = track_db.get_track_storage_dir()


@pytest.fixture(autouse=True)
def isolated_track_storage(tmp_path, monkeypatch):
    tracks = tmp_path / "_tracks"
    tracks.mkdir()
    geometry = os.path.join(REAL_TRACK_DIR, "geometry")
    if os.path.isdir(geometry):
        shutil.copytree(geometry, tracks / "geometry")
    monkeypatch.setattr(track_db, "get_track_storage_dir", lambda: str(tracks))
    yield tracks
