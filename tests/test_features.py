"""Run: .venv/bin/python -m pytest tests  (or: .venv/bin/python tests/test_features.py)"""
import os
import sys

os.environ["HASEED_NO_BROWSER"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server  # noqa: E402


def raises(fn, *a):
    try:
        fn(*a)
    except RuntimeError:
        return True
    return False


def test_parse_time():
    assert server.parse_time("") is None
    assert server.parse_time("90") == 90
    assert server.parse_time("1:05") == 65
    assert server.parse_time("1:02:03") == 3723
    assert server.parse_time("١:٠٥") == 65  # typed on an Arabic keyboard
    assert raises(server.parse_time, "1m05")
    assert raises(server.parse_time, "1:2:3:4")
    assert server.clock(3723) == "62-03"


def test_nice_title():
    assert server.nice_title({"title": "شرح حديث"}) == "شرح حديث"
    ig = {"title": "Video by almadkhaliweb", "uploader": "almadkhaliweb", "upload_date": "20261114",
          "description": "فوائد من درس الشيخ #دروس @someone https://x.co/1\nmore lines"}
    assert server.nice_title(ig) == "almadkhaliweb - فوائد من درس الشيخ - 2026-11-14"
    assert server.nice_title({"title": "Video by x"}) == "Video by x"  # nothing better to go on


def test_video_entries():
    flat = {"entries": [{"url": "https://www.youtube.com/watch?v=a", "ie_key": "Youtube"}, None, {"url": "b"}]}
    assert server.video_entries(flat) == ["https://www.youtube.com/watch?v=a", "b"]
    tabs = {"entries": [{"url": "https://www.youtube.com/@x/videos", "ie_key": "YoutubeTab"}]}
    assert raises(server.video_entries, tabs)
    assert raises(server.video_entries, {"entries": []})


def test_playlist_part_scales_progress():
    job = {}
    server.PlaylistPart(job, 1, 4).update(percent=50, label="Downloading")
    assert job == {"percent": 37.5, "label": "Downloading"}
    server.PlaylistPart(job, 3, 4)["percent"] = 100
    assert job["percent"] == 100


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
