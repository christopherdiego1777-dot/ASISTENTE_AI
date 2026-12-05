"""Tests for the awareness subsystem: snapshots, store, activity and briefing."""

from __future__ import annotations

import time
from pathlib import Path
from tempfile import TemporaryDirectory

from core.awareness import (
    ActivitySample,
    ActivityTracker,
    AwarenessStore,
    ChangeSet,
    RecentFile,
    Snapshot,
    SoftwareEntry,
    build_briefing,
    collect_recent_files,
    collect_snapshot,
    diff_snapshots,
    sample_foreground,
)


class TestSnapshot:
    """Snapshot collection and diffing."""

    def test_collect_snapshot_structure(self) -> None:
        snapshot = collect_snapshot(include_files=False, include_software=False, include_processes=False)

        assert isinstance(snapshot, Snapshot)
        assert snapshot.captured_at
        assert snapshot.hostname
        assert snapshot.username
        assert snapshot.os_name
        assert snapshot.os_version
        assert snapshot.python_version
        assert snapshot.cpu_count >= 1
        assert snapshot.memory_total >= 0
        assert snapshot.disk_total >= 0
        assert snapshot.disk_free >= 0
        assert snapshot.software == ()
        assert snapshot.recent_files == ()
        assert snapshot.top_processes == ()

    def test_collect_snapshot_round_trip(self) -> None:
        snap = collect_snapshot(include_files=False, include_software=False, include_processes=False)
        data = snap.to_dict()
        restored = Snapshot.from_dict(data)

        assert restored.captured_at == snap.captured_at
        assert restored.hostname == snap.hostname
        assert restored.username == snap.username
        assert restored.os_name == snap.os_name
        assert restored.os_version == snap.os_version
        assert restored.python_version == snap.python_version
        assert restored.cpu_count == snap.cpu_count
        assert restored.memory_total == snap.memory_total
        assert restored.disk_total == snap.disk_total
        assert restored.disk_free == snap.disk_free
        assert restored.software == snap.software
        assert restored.recent_files == snap.recent_files
        assert restored.top_processes == snap.top_processes


class TestDiffSnapshots:
    """Differences between two snapshots."""

    def test_first_run(self) -> None:
        current = Snapshot(
            captured_at="2025-01-01T12:00:00+00:00",
            hostname="test-pc",
            username="user",
            os_name="Windows",
            os_version="10.0.19045",
            python_version="3.12.0",
            cpu_count=8,
            memory_total=16_000_000_000,
            disk_total=500_000_000_000,
            disk_free=200_000_000_000,
            software=(),
            recent_files=(),
            top_processes=(),
        )

        changes = diff_snapshots(None, current)

        assert changes.is_first_run is True
        assert changes.has_changes is True
        assert changes.new_software == ()
        assert changes.removed_software == ()
        assert changes.new_files == ()

    def test_new_and_removed_software(self) -> None:
        old = Snapshot(
            captured_at="2025-01-01T12:00:00+00:00",
            hostname="test-pc",
            username="user",
            os_name="Windows",
            os_version="10.0.19045",
            python_version="3.12.0",
            cpu_count=8,
            memory_total=16_000_000_000,
            disk_total=500_000_000_000,
            disk_free=200_000_000_000,
            software=(
                SoftwareEntry(name="Notepad++", version="8.5"),
                SoftwareEntry(name="Git", version="2.40"),
            ),
            recent_files=(),
            top_processes=(),
        )

        new = Snapshot(
            captured_at="2025-01-02T12:00:00+00:00",
            hostname="test-pc",
            username="user",
            os_name="Windows",
            os_version="10.0.19045",
            python_version="3.12.0",
            cpu_count=8,
            memory_total=16_000_000_000,
            disk_total=500_000_000_000,
            disk_free=190_000_000_000,
            software=(
                SoftwareEntry(name="Notepad++", version="8.5"),
                SoftwareEntry(name="Git", version="2.41"),
                SoftwareEntry(name="VS Code", version="1.85"),
            ),
            recent_files=(),
            top_processes=(),
        )

        changes = diff_snapshots(old, new)

        assert changes.is_first_run is False
        assert "VS Code" in changes.new_software
        assert "Git" not in changes.new_software  # version bump only
        assert changes.removed_software == ()
        assert changes.disk_free_delta == -10_000_000_000
        assert changes.has_changes is True

    def test_new_files(self) -> None:
        old = Snapshot(
            captured_at="2025-01-01T12:00:00+00:00",
            hostname="test-pc",
            username="user",
            os_name="Windows",
            os_version="10.0.19045",
            python_version="3.12.0",
            cpu_count=8,
            memory_total=16_000_000_000,
            disk_total=500_000_000_000,
            disk_free=200_000_000_000,
            software=(),
            recent_files=(
                RecentFile(path="/home/user/file1.txt", modified=1704000000, size=100),
            ),
            top_processes=(),
        )

        new = Snapshot(
            captured_at="2025-01-02T12:00:00+00:00",
            hostname="test-pc",
            username="user",
            os_name="Windows",
            os_version="10.0.19045",
            python_version="3.12.0",
            cpu_count=8,
            memory_total=16_000_000_000,
            disk_total=500_000_000_000,
            disk_free=199_000_000_000,
            software=(),
            recent_files=(
                RecentFile(path="/home/user/file1.txt", modified=1704000000, size=100),
                RecentFile(path="/home/user/file2.txt", modified=1704086400, size=200),
                RecentFile(path="/home/user/file3.txt", modified=1704086500, size=300),
            ),
            top_processes=(),
        )

        changes = diff_snapshots(old, new)

        assert len(changes.new_files) == 2
        assert "/home/user/file2.txt" in changes.new_files
        assert "/home/user/file3.txt" in changes.new_files
        assert "/home/user/file1.txt" not in changes.new_files


class TestAwarenessStore:
    """Persistent awareness state across sessions."""

    def test_store_round_trip(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            store = AwarenessStore(path)

            assert store.is_first_run is True
            assert store.latest is None
            assert store.previous is None

            snap = collect_snapshot(include_files=False, include_software=False, include_processes=False)
            changes = store.record_snapshot(snap)

            assert changes.is_first_run is True
            assert store.is_first_run is False

            latest = store.latest
            assert latest is not None
            assert latest.hostname == snap.hostname
            assert latest.captured_at == snap.captured_at

            # Second snapshot becomes "previous"
            snap2 = collect_snapshot(include_files=False, include_software=False, include_processes=False)
            time.sleep(0.01)
            changes2 = store.record_snapshot(snap2)

            assert changes2.is_first_run is False
            assert store.previous is not None
            assert store.previous.captured_at == snap.captured_at

    def test_sessions_and_tasks(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            store = AwarenessStore(path)

            store.begin_session("sess-1")
            store.record_task("¿Cómo estás?", "Muy bien, gracias.", session_id="sess-1")
            store.end_session("sess-1", "saludo")

            last = store.last_session()
            assert last is not None
            assert last["id"] == "sess-1"
            assert last["summary"] == "saludo"

            tasks = store.recent_tasks(5)
            assert len(tasks) == 1
            assert tasks[0]["query"] == "¿Cómo estás?"
            assert tasks[0]["response"] == "Muy bien, gracias."

    def test_notes(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            store = AwarenessStore(path)

            store.remember("Mi contraseña es secreta123")
            store.remember("Prefiero temas oscuros")

            notes = store.notes(10)
            assert len(notes) == 2
            assert any("secreta123" in n["text"] for n in notes)
            assert any("temas oscuros" in n["text"] for n in notes)

    def test_context_summary_first_run(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            store = AwarenessStore(path)
            snap = collect_snapshot(include_files=False, include_software=False, include_processes=False)
            store.record_snapshot(snap)

            summary = store.context_summary()
            assert "Equipo:" in summary
            assert "Disco:" in summary
            assert "primera sesi" in summary.lower()

    def test_context_summary_with_history(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            store = AwarenessStore(path)
            snap = collect_snapshot(include_files=False, include_software=False, include_processes=False)
            store.record_snapshot(snap)
            store.record_task("abrir calculadora", "Abierta.", session_id="sess-1")
            store.remember("Prefiero temas claros")

            summary = store.context_summary()
            assert "abrir calculadora" in summary
            assert "temas claros" in summary


class TestActivityTracker:
    """Low-cost foreground activity sampling."""

    def test_sample_returns_activity(self) -> None:
        sample = sample_foreground()
        assert isinstance(sample, ActivitySample)
        assert sample.at
        # app and title may be empty on non-Windows

    def test_tracker_ring_buffer(self) -> None:
        tracker = ActivityTracker(sampler=lambda: ActivitySample(at="t", app="a", title="b"), interval=999, max_entries=5)
        tracker.start()

        for _i in range(7):
            tracker.sample_now()

        recent = tracker.recent(10)
        assert len(recent) == 5  # max_entries limits the ring
        tracker.stop()


class TestBriefing:
    """Startup greeting assembly."""

    def test_first_run_briefing(self) -> None:
        snap = Snapshot(
            captured_at="2025-01-01T12:00:00+00:00",
            hostname="test-pc",
            username="diego",
            os_name="Windows",
            os_version="10.0.19045",
            python_version="3.12.0",
            cpu_count=8,
            memory_total=16_000_000_000,
            disk_total=500_000_000_000,
            disk_free=200_000_000_000,
        )
        changes = ChangeSet(is_first_run=True, new_software=("VS Code", "Git"))

        brief = build_briefing(
            assistant_name="Jarvis",
            first_run=True,
            changes=changes,
            latest=snap,
            last_session=None,
            recent_tasks=None,
            activity_summary="",
        )

        lines = brief.lines()
        assert any("Primera vez" in line for line in lines)
        assert any("diego" in line for line in lines)
        assert any("Jarvis" in line for line in lines)

    def test_changes_briefing(self) -> None:
        snap = Snapshot(
            captured_at="2025-01-01T12:00:00+00:00",
            hostname="test-pc",
            username="diego",
            os_name="Windows",
            os_version="10.0.19045",
            python_version="3.12.0",
            cpu_count=8,
            memory_total=16_000_000_000,
            disk_total=500_000_000_000,
            disk_free=200_000_000_000,
        )
        changes = ChangeSet(new_software=("VS Code",), new_files=("/home/diego/notes.txt",))

        brief = build_briefing(
            assistant_name="Jarvis",
            first_run=False,
            changes=changes,
            latest=snap,
            last_session=None,
            recent_tasks=None,
            activity_summary="",
        )

        lines = brief.lines()
        assert any("Nuevo software: VS Code" in line for line in lines)
        assert any("Archivos nuevos: notes.txt" in line for line in lines)

    def test_disk_space_suggestion(self) -> None:
        snap = Snapshot(
            captured_at="2025-01-01T12:00:00+00:00",
            hostname="test-pc",
            username="diego",
            os_name="Windows",
            os_version="10.0.19045",
            python_version="3.12.0",
            cpu_count=8,
            memory_total=16_000_000_000,
            disk_total=500_000_000_000,
            disk_free=20_000_000_000,  # 96% used
        )
        changes = ChangeSet()

        brief = build_briefing(
            assistant_name="Jarvis",
            first_run=False,
            changes=changes,
            latest=snap,
            last_session=None,
            recent_tasks=None,
            activity_summary="",
        )

        lines = brief.lines()
        assert any("disco" in line.lower() and "liberar" in line.lower() for line in lines)


class TestCollectRecentFiles:
    """User file scanning."""

    def test_finds_files_under_known_roots(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "Documents"
            docs.mkdir()
            note_path = docs / "note.txt"
            note_path.write_text("hola")
            (docs / "deep").mkdir(parents=True, exist_ok=True)
            sub_path = docs / "deep" / "sub.txt"
            sub_path.write_text("adios")

            found = collect_recent_files(days=1, limit=10, roots=(docs,), max_depth=3)
            paths = {item.path for item in found}
            assert str(note_path) in paths
            assert str(sub_path) in paths

    def test_respects_depth_limit(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            deep = root / "a" / "b" / "c" / "d"
            deep.mkdir(parents=True)
            (deep / "target.txt").write_text("x")

            found = collect_recent_files(days=1, limit=10, roots=(root,), max_depth=3)
            paths = {item.path for item in found}
            assert (deep / "target.txt") not in paths  # depth 4 > max_depth 3