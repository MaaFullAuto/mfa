"""Execution evidence stays under runs/<attempt_id> so callback log paths stay valid."""

import re
import shutil
import stat

from ..config import name_of

DAY = 86400
ATTEMPT_ID = re.compile(r"[a-f0-9]{32}")


def _stat(path):
    info = path.lstat()
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("执行现场路径不能包含链接")
    return info


def _folder(root, attempt_id):
    if not isinstance(attempt_id, str) or not ATTEMPT_ID.fullmatch(attempt_id):
        raise ValueError("无效的执行标识")
    runs = root / "runs"
    folder = runs / attempt_id
    if not all(stat.S_ISDIR(_stat(p).st_mode) for p in (root, runs, folder)):
        raise ValueError("无效的执行现场目录")
    return folder


def remove_attempt(root, attempt_id):
    """The scheduler supplies a completed attempt ID for expiry or account removal."""
    try:
        shutil.rmtree(_folder(root, attempt_id))
    except FileNotFoundError:
        pass


def _size(directory):
    size = 0
    for path in directory.iterdir():
        info = _stat(path)
        if stat.S_ISREG(info.st_mode):
            size += info.st_size
        elif stat.S_ISDIR(info.st_mode):
            size += _size(path)
    return size


def _kind(attempt):
    return "runs" if attempt["status"] == "succeeded" else "diagnostics"


def detail(root, result):
    for occurrence in result["occurrences"]:
        for attempt in occurrence["attempts"]:
            attempt["artifact"] = {"available": False}
            if attempt.get("finished_at") is None:
                continue
            try:
                folder = _folder(root, attempt["id"])
                attempt["artifact"] = {
                    "available": True,
                    "kind": _kind(attempt),
                    "total_bytes": _size(folder),
                }
            except (OSError, ValueError):
                pass
    return result


def resolve(daemon, attempt_id, file=None):
    root = daemon.workspace.root
    try:
        folder = _folder(root, attempt_id)
        target = folder
        if file is not None:
            if not isinstance(file, str) or not file:
                raise ValueError("需要现场文件的相对路径")
            for part in file.replace("\\", "/").split("/"):
                target /= name_of(part)
                info = _stat(target)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("无效的执行现场文件")
        if not target.resolve(strict=True).is_relative_to(folder):
            raise ValueError("执行现场路径超出允许范围")
    except OSError as exc:
        raise ValueError("执行现场不存在或已过期") from exc
    for attempt in daemon.scheduler.finished_attempts():
        if attempt["id"] == attempt_id:
            return {
                "path": str(target),
                "kind": _kind(attempt),
                "relative_path": folder.relative_to(root).as_posix(),
            }
    raise ValueError("执行现场不存在或尚未归档")


def cleanup(daemon, now, retention):
    daemon.state.prune_logs(now - retention.get("log_days", 7) * DAY)
    days = {
        "runs": retention.get("success_days", 3),
        "diagnostics": retention.get("diagnostics_days", 7),
    }
    root = daemon.workspace.root
    runs = root / "runs"
    try:
        _stat(root)
        _stat(runs)
        remaining = {p.name for p in runs.iterdir() if ATTEMPT_ID.fullmatch(p.name)}
    except FileNotFoundError:
        return
    except (ValueError, OSError) as exc:
        daemon.state.log(f"无法读取执行现场，{type(exc).__name__}", level="warning")
        return
    if not remaining:
        return
    for attempt in daemon.scheduler.finished_attempts():
        if not remaining or daemon.shutdown.is_set():
            return
        if attempt["id"] not in remaining:
            continue
        remaining.remove(attempt["id"])
        if attempt["finished_at"] > now - days[_kind(attempt)] * DAY:
            continue
        try:
            remove_attempt(root, attempt["id"])
        except (ValueError, OSError) as exc:
            daemon.state.log(f"执行现场清理失败，{type(exc).__name__}", level="warning")
