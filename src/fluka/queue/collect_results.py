#!/usr/bin/env python3
"""Collect ROOT files from job subdirectories into root_files/."""

import os
import shutil
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

from rich import box
from rich.console import Console
from rich.table import Table


@dataclass
class FileMove:
    parent_dir: Path
    job_dir: Path
    source: Path
    dest: Path
    job_stat: os.stat_result
    source_stat: os.stat_result

    @property
    def size(self) -> int:
        return self.source_stat.st_size


@dataclass
class EmptyJob:
    parent_dir: Path
    job_dir: Path


@dataclass
class CollectionCollision:
    parent_dir: Path
    dest: Path
    sources: list[Path]
    destination_exists: bool = False


@dataclass
class MovePlan:
    moves: list[FileMove] = field(default_factory=list)
    empty_jobs: list[EmptyJob] = field(default_factory=list)
    collisions: list[CollectionCollision] = field(default_factory=list)
    unsafe_paths: list[Path] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return bool(self.collisions or self.unsafe_paths)


def scan_all(cwd: Path) -> MovePlan:
    plan = MovePlan()
    if cwd.is_symlink():
        plan.unsafe_paths.append(cwd)
        return plan
    parents = [cwd, *sorted(p for p in cwd.iterdir() if not p.is_symlink() and p.is_dir())]
    for parent_dir in parents:
        root_files_dir = parent_dir / "root_files"
        if root_files_dir.is_symlink():
            plan.unsafe_paths.append(root_files_dir)
            continue
        job_dirs = sorted(p for p in parent_dir.iterdir() if p.name.startswith(("job_", "run_")))
        parent_moves: list[FileMove] = []
        unsafe: list[Path] = []
        for job_dir in job_dirs:
            job_info = job_dir.lstat()
            if stat.S_ISLNK(job_info.st_mode):
                unsafe.append(job_dir)
                continue
            if not stat.S_ISDIR(job_info.st_mode):
                continue
            root_files = sorted(job_dir.glob("*.root"))
            if not root_files:
                plan.empty_jobs.append(EmptyJob(parent_dir=parent_dir, job_dir=job_dir))
                continue
            for f in root_files:
                info = f.lstat()
                if not stat.S_ISREG(info.st_mode):
                    unsafe.append(f)
                    continue
                parent_moves.append(
                    FileMove(
                        parent_dir=parent_dir,
                        job_dir=job_dir,
                        source=f,
                        dest=root_files_dir / f.name,
                        job_stat=job_info,
                        source_stat=info,
                    )
                )

        by_dest: dict[Path, list[FileMove]] = {}
        for move in parent_moves:
            by_dest.setdefault(move.dest, []).append(move)

        parent_collisions = [
            CollectionCollision(
                parent_dir=parent_dir,
                dest=dest,
                sources=[move.source for move in moves],
                destination_exists=os.path.lexists(dest),
            )
            for dest, moves in sorted(by_dest.items())
            if len(moves) > 1 or os.path.lexists(dest)
        ]
        plan.unsafe_paths.extend(unsafe)
        plan.collisions.extend(parent_collisions)
        if not unsafe and not parent_collisions:
            plan.moves.extend(parent_moves)
    return plan


def _format_size(size: int) -> str:
    s = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if s < 1024 or unit == "TB":
            return f"{s:.0f} {unit}"
        s /= 1024
    return f"{s:.0f} B"  # unreachable


def display_plan(plan: MovePlan, console: Console | None = None) -> None:
    if console is None:
        console = Console()

    for path in plan.unsafe_paths:
        console.print(f"[red]ERROR[/red] refusing symlink or non-regular result: {path}")

    for collision in plan.collisions:
        sources = ", ".join(str(source) for source in collision.sources)
        reason = "destination exists" if collision.destination_exists else "duplicate filename"
        console.print(f"[red]COLLISION[/red] {collision.dest} ({reason}); sources: {sources}")

    if not plan.moves and not plan.empty_jobs:
        return

    table = Table(box=box.SIMPLE_HEAVY, show_header=True, header_style="bold cyan")
    table.add_column("Parent Dir", style="dim")
    table.add_column("Job")
    table.add_column("File")
    table.add_column("Size", justify="right")
    table.add_column("Destination", style="dim")

    parent_names = sorted(
        {m.parent_dir.name for m in plan.moves} | {e.parent_dir.name for e in plan.empty_jobs}
    )
    colors = ["white", "bright_white"]
    color_map = {name: colors[i % 2] for i, name in enumerate(parent_names)}

    rows: list[FileMove | EmptyJob] = [*plan.moves, *plan.empty_jobs]
    rows.sort(
        key=lambda r: (
            r.parent_dir.name,
            r.job_dir.name,
            r.source.name if isinstance(r, FileMove) else "",
        )
    )

    for item in rows:
        if isinstance(item, FileMove):
            table.add_row(
                item.parent_dir.name,
                item.job_dir.name,
                item.source.name,
                _format_size(item.size),
                f"root_files/{item.source.name}",
                style=color_map[item.parent_dir.name],
            )
        else:
            table.add_row(
                item.parent_dir.name,
                item.job_dir.name,
                "[red]no .root files[/red]",
                "—",
                "—",
                style="red",
            )

    console.print(table)
    n_parents = len({m.parent_dir for m in plan.moves} | {e.parent_dir for e in plan.empty_jobs})
    n_jobs = len({m.job_dir for m in plan.moves} | {e.job_dir for e in plan.empty_jobs})
    console.print(
        f"[bold]{len(plan.moves)} files[/bold] across {n_jobs} job dirs in {n_parents} parent dirs"
    )


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    # Anchor filesystem operations to the opened directory even if its path
    # is replaced by a symlink between a check and the operation.
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def _check_move(move: FileMove, *, linked: bool) -> None:
    # Confirmation can take time. Neither endpoint may have been redirected
    # or replaced since the plan was shown.
    if move.parent_dir.is_symlink() or move.dest.parent.is_symlink():
        raise OSError(f"refusing symlink in output path: {move.dest.parent}")
    if not os.path.samestat(move.job_stat, move.job_dir.lstat()):
        raise OSError(f"job directory changed: {move.job_dir}")
    if not os.path.samestat(move.source_stat, move.source.lstat()):
        raise OSError(f"source changed: {move.source}")
    if linked and not os.path.samestat(move.source_stat, move.dest.lstat()):
        raise OSError(f"destination changed: {move.dest}")


def _remove_link(move: FileMove, path: Path) -> None:
    with _directory(path.parent) as fd:
        _check_move(move, linked=True)
        if not os.path.samestat(move.source_stat, os.lstat(path.name, dir_fd=fd)):
            raise OSError(f"file changed: {path}")
        os.unlink(path.name, dir_fd=fd)


def _rollback(created: list[FileMove]) -> None:
    for move in reversed(created):
        try:
            # Keep the destination if it may be the only remaining copy.
            _remove_link(move, move.dest)
        except OSError as error:
            print(f"ERROR: cannot roll back {move.dest}: {error}", file=sys.stderr)


def _check_job(job: Path, moves: list[FileMove]) -> None:
    for move in moves:
        _check_move(move, linked=True)
    # A combination directory can itself start with "run_" or "job_".
    # Legacy cleanup must never delete results belonging to its nested runs.
    if {m.source for m in moves} != set(job.rglob("*.root")):
        raise OSError(f"ROOT files changed in {job}")


def execute_plan(plan: MovePlan, *, preserve_jobs: bool = False) -> int:
    parents: dict[Path, list[FileMove]] = {}
    for move in plan.moves:
        parents.setdefault(move.parent_dir, []).append(move)

    exit_code = int(plan.failed)
    for parent_dir, moves in sorted(parents.items()):
        created: list[FileMove] = []
        jobs: dict[Path, list[FileMove]] = {}
        try:
            with _directory(parent_dir) as parent_fd, suppress(FileExistsError):
                os.mkdir("root_files", dir_fd=parent_fd)
            for move in moves:
                with _directory(move.job_dir) as src_fd, _directory(move.dest.parent) as dst_fd:
                    _check_move(move, linked=False)
                    os.link(
                        move.source.name,
                        move.dest.name,
                        src_dir_fd=src_fd,
                        dst_dir_fd=dst_fd,
                        follow_symlinks=False,
                    )
                created.append(move)
                jobs.setdefault(move.job_dir, []).append(move)

            # Validate the whole parent before deleting anything in any of its jobs.
            for job, job_moves in jobs.items():
                _check_job(job, job_moves)
        except OSError as error:
            print(f"ERROR: {parent_dir.name}: {error}", file=sys.stderr)
            _rollback(created)
            exit_code = 1
            continue

        deleted = 0
        for job, job_moves in jobs.items():
            try:
                if preserve_jobs:
                    for move in job_moves:
                        _remove_link(move, move.source)
                else:
                    with _directory(parent_dir) as parent_fd:
                        _check_job(job, job_moves)
                        if sys.version_info >= (3, 11):
                            shutil.rmtree(job.name, dir_fd=parent_fd)
                        else:
                            shutil.rmtree(job)
                    deleted += 1
            except OSError as error:
                print(f"ERROR: {job}: {error}", file=sys.stderr)
                exit_code = 1
        print(f"{parent_dir.name}: collected {len(created)} files, deleted {deleted} job dirs")
    return exit_code


def main(cwd: Path | None = None, *, preserve_jobs: bool = False) -> int:
    cwd = Path.cwd() if cwd is None else Path(cwd)
    plan = scan_all(cwd)

    if not plan.moves and not plan.empty_jobs and not plan.failed:
        print("ERROR: no job_* or run_* directories found", file=sys.stderr)
        return 1

    display_plan(plan)

    if not plan.moves:
        return int(plan.failed)

    answer = input("Proceed? [y/N]: ").strip().lower()
    if answer != "y":
        print("Aborted.")
        return int(plan.failed)

    return execute_plan(plan, preserve_jobs=preserve_jobs)


if __name__ == "__main__":
    sys.exit(main())
