"""Shared pytest fixtures for isolated video tests."""

import json
import shutil
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from django.test import override_settings


@pytest.fixture
def tmp_media_root(tmp_path):
    """Isolate Django MEDIA_ROOT to a per-test temporary directory."""
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    with override_settings(MEDIA_ROOT=str(media_dir)):
        yield media_dir


@pytest.fixture
def mock_background_executor(monkeypatch):
    """Opt-in mock preventing background ThreadPoolExecutor tasks from outliving a test."""
    submitted = []

    def fake_submit(fn, *args, **kwargs):
        submitted.append((fn, args, kwargs))
        future = MagicMock()
        future.done.return_value = True
        return future

    monkeypatch.setattr(
        "src.video.services.background_executor.executor.submit",
        fake_submit,
    )
    return submitted


@pytest.fixture
def mock_media_subprocess(monkeypatch):
    """Opt-in mock for ffprobe/ffmpeg subprocess calls during project upload tests."""

    def fake_run(cmd, *args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stderr = ""

        exe = Path(cmd[0]).name if cmd else ""
        if exe == "ffprobe":
            result.stdout = json.dumps(
                {
                    "streams": [
                        {
                            "codec_name": "h264",
                            "pix_fmt": "yuv420p",
                            "width": 640,
                            "height": 480,
                            "r_frame_rate": "30/1",
                            "avg_frame_rate": "30/1",
                            "nb_frames": "150",
                            "duration": "5.0",
                        }
                    ],
                    "format": {"duration": "5.0"},
                }
            )
        elif exe == "ffmpeg":
            # Last arg in ffmpeg command is destination file path; create/copy a stub file.
            dest = Path(cmd[-1])
            dest.parent.mkdir(parents=True, exist_ok=True)
            src_idx = cmd.index("-i") + 1 if "-i" in cmd else None
            if src_idx is not None and Path(cmd[src_idx]).exists():
                shutil.copyfile(cmd[src_idx], dest)
            else:
                dest.write_bytes(b"fake-mp4")
            result.stdout = ""
        else:
            result.stdout = ""
        return result

    monkeypatch.setattr("src.video.services.project_file_storage_service.subprocess.run", fake_run)
    return fake_run
