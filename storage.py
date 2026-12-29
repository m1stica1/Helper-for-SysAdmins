"""JSON persistence for the local, single-process HTTP server."""

import json
import math
import os
import tempfile
from contextlib import suppress
from copy import deepcopy
from functools import wraps
from pathlib import Path
from threading import RLock


class StorageError(RuntimeError):
    """A message safe to display without exposing paths or file contents."""


_lock = RLock()


def locked(function):
    """Wrap the entire read-modify-write operation, including nested helpers."""

    @wraps(function)
    def wrapper(*args, **kwargs):
        with _lock:
            return function(*args, **kwargs)

    return wrapper


def _unique_keys(pairs: list[tuple]) -> dict:
    # json.load normally discards earlier entries when an object repeats a key.
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _reject_constant(_token: str) -> None:
    # Python's decoder also accepts NaN and Infinity, which browsers reject.
    raise ValueError


def _finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError
    return value


def parse_json(raw: str | bytes):
    return json.loads(raw, object_pairs_hook=_unique_keys,
                      parse_float=_finite_float, parse_constant=_reject_constant)


def _validate(data: dict, default: dict) -> None:
    if not isinstance(data, dict):
        raise ValueError
    # Older name files may have just one index. Keep unknown fields intact.
    if {"by_ip", "by_mac"}.issubset(default) and ("by_ip" in data or "by_mac" in data):
        data.setdefault("by_ip", {})
        data.setdefault("by_mac", {})
    for key, expected in default.items():
        value = data.get(key)
        if not isinstance(value, type(expected)):
            raise ValueError
        if key in ("by_ip", "by_mac"):
            if not all(isinstance(name, str) for name in value.values()):
                raise ValueError
        elif key in ("devices", "profiles", "scans"):
            records = value.values() if key == "devices" else value
            profile_ids = set()
            for record in records:
                if not isinstance(record, dict):
                    raise ValueError
                if key == "profiles":
                    profile_id = record.get("id")
                    if not isinstance(profile_id, str) or not profile_id or profile_id in profile_ids:
                        raise ValueError
                    profile_ids.add(profile_id)
                    if not isinstance(record.get("name"), str) or not isinstance(record.get("ports"), list):
                        raise ValueError
                if key == "scans" and "devices" in record:
                    devices = record["devices"]
                    if not isinstance(devices, list) or not all(isinstance(d, dict) for d in devices):
                        raise ValueError


@locked
def read_store(path: Path, default: dict) -> dict:
    """Only a missing file denotes a new store. Never mask unreadable data."""
    try:
        with path.open(encoding="utf-8-sig") as file:
            data = parse_json(file.read())
        _validate(data, default)
        return data
    except FileNotFoundError:
        return deepcopy(default)
    except (ValueError, RecursionError) as error:
        raise StorageError(f"Некорректные данные в файле {path.name}. Проверьте формат JSON.") from error
    except OSError as error:
        raise StorageError(f"Не удалось прочитать файл {path.name}.") from error


@locked
def write_store(path: Path, data: dict) -> None:
    """Publish a complete file in one rename, leaving the old version on failure."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as file:
            temporary = Path(file.name)
            json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.flush()
            os.fsync(file.fileno())
        # On Windows the temporary file must be closed before replacement.
        os.replace(temporary, path)
    except (OSError, ValueError, TypeError, RecursionError) as error:
        if temporary is not None:
            # Cleanup errors must not leak the temporary path to the API.
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
        raise StorageError(f"Не удалось сохранить файл {path.name}.") from error
