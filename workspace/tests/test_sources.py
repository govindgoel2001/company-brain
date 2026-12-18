import os

import pytest

import sources as SRC


def test_only_allowlisted_files(env):
    s = SRC.Sources(env.work)
    items = s.list()
    assert sorted(i["title"] for i in items) == ["Alpha note", "Now", "Shared memory", "l1"]
    assert all(SRC.SOURCE_ID_RE.fullmatch(i["id"]) for i in items)
    assert all("/" not in i["id"] and "secret" not in i["id"] for i in items)
    texts = [s.get(i["id"])["text"] for i in items]
    assert not any("TOP SECRET" in t or "not allowed" in t for t in texts)


def test_memory_jsonl_rendered(env):
    s = SRC.Sources(env.work)
    mem = next(i for i in s.list() if i["kind"] == "memory")
    assert s.get(mem["id"])["text"] == "- remember the owl"


def test_bad_ids_and_missing_root(env):
    s = SRC.Sources(env.work)
    for bad in ["../secret.md", "secret.md", "", "0" * 16, "A" * 16, None, 5]:
        assert s.get(bad) is None
    assert SRC.Sources(None).list() == [] and SRC.Sources(env.tmp / "nope").list() == []


def test_oversized_file_skipped(env):
    (env.work / "lanes/big.md").write_bytes(b"x" * (SRC.MAX_BYTES + 1))
    assert "big" not in [i["title"] for i in SRC.Sources(env.work).list()]


def _symlink(target, link, is_dir=False):
    try:
        os.symlink(target, link, target_is_directory=is_dir)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted on this system")


def test_symlink_escape_blocked(env):
    outside = env.tmp / "outside"
    outside.mkdir()
    (outside / "leak.md").write_bytes(b"# Leak\nprivate")
    _symlink(outside / "leak.md", env.work / "context/notes/leak.md")
    s = SRC.Sources(env.work)
    titles = [i["title"] for i in s.list()]
    assert "Leak" not in titles
    assert all("private" not in (s.get(i["id"]) or {}).get("text", "") for i in s.list())


def test_symlinked_dir_escape_blocked(env):
    outside = env.tmp / "outside2"
    (outside / "reports").mkdir(parents=True)
    (outside / "reports/r.md").write_bytes(b"# Radar leak\nprivate")
    _symlink(outside, env.work / "radar", is_dir=True)
    assert "Radar leak" not in [i["title"] for i in SRC.Sources(env.work).list()]
