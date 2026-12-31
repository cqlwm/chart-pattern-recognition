"""L4.8 产物指纹：冻结一条研究结论的代码、数据与产物。

本模块只做“冻结与比对”，不执行研究命令、不计算收益、不判定 Tier：

- `CaseSpec` 描述审计对象（来自 `evidence/cases.json`）；
- `build_manifest` 生成稳定指纹，`manifest_hash` 排除 `created_at`；
- 数据指纹只覆盖冻结窗口，窗口外新增 K 线不改变指纹；
- JSON / JSONL 产物使用语义哈希（忽略 `generated_at` / `recorded_at`），
  append-only 产物冻结 `rows + prefix_hash`；
- `verify_manifest` 只重算与比对，不写文件。
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from ..core.instruments import Market
from .evidence import spec_hash_of

_VOLATILE_JSON_KEYS = frozenset({"generated_at", "recorded_at", "as_of"})
_OHLCV = ("open", "high", "low", "close", "volume")
_REQUIRED_COLUMNS = ("time", *_OHLCV)


class ManifestError(RuntimeError):
    """冻结或读取 manifest 失败。"""


class BlockedCaseError(ManifestError):
    """案件没有可冻结的数据源；不得伪造可复现指纹。"""


class OutputKind(StrEnum):
    """产物类型。"""

    JSON = "json"
    JSONL = "jsonl"
    PARQUET = "parquet"


class VerifyStatus(StrEnum):
    """一次 hash-only 校验的结论。"""

    OK = "OK"
    CODE_CHANGED = "CODE_CHANGED"
    DIRTY_WORKTREE = "DIRTY_WORKTREE"
    SPEC_CHANGED = "SPEC_CHANGED"
    DATA_CHANGED = "DATA_CHANGED"
    OUTPUT_CHANGED = "OUTPUT_CHANGED"


@dataclass(frozen=True, slots=True)
class GitState:
    """生成 manifest 时的代码状态。"""

    commit: str
    dirty: bool
    dirty_files: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EnvironmentState:
    """运行时状态；用于区分“同代码不同环境”。"""

    python_version: str
    uv_lock_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class DataSeriesSpec:
    """一组同周期数据集。"""

    symbols: tuple[str, ...]
    interval: str
    step_seconds: int


@dataclass(frozen=True, slots=True)
class DataSpec:
    """冻结数据源；窗口外的 K 线不参与指纹。"""

    market: Market
    path_template: str
    window_start: str
    window_end: str
    series: tuple[DataSeriesSpec, ...]


@dataclass(frozen=True, slots=True)
class OutputSpec:
    """一个需要绑定指纹的产物。"""

    path: str
    kind: OutputKind
    append_only: bool = False


@dataclass(frozen=True, slots=True)
class CaseSpec:
    """一条可审计的研究案件。"""

    case_id: str
    hypothesis_id: str
    version: str
    spec_path: str
    command: tuple[str, ...]
    data: DataSpec | None
    outputs: tuple[OutputSpec, ...]
    spec_hashes: tuple[str, ...] = ()
    blocked_reason: str | None = None


@dataclass(frozen=True, slots=True)
class DataFileFingerprint:
    """单个数据文件在冻结窗口内的指纹。"""

    path: str
    symbol: str
    interval: str
    step_seconds: int
    rows: int
    first_time: int | None
    last_time: int | None
    missing_bars: int
    gap_ratio: float
    digest: str


@dataclass(frozen=True, slots=True)
class DataFingerprint:
    """一组数据文件的聚合指纹。"""

    market: Market
    window_start: str
    window_end: str
    files: tuple[DataFileFingerprint, ...]
    digest: str


@dataclass(frozen=True, slots=True)
class SpecRef:
    """规则实现文件的指纹与声明的 spec_hash。"""

    path: str
    sha256: str
    spec_hashes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OutputRef:
    """产物的语义指纹。"""

    path: str
    kind: OutputKind
    rows: int | None
    append_only: bool
    semantic_hash: str


@dataclass(frozen=True, slots=True)
class ArtifactManifest:
    """一次冻结的审计对象。"""

    case_id: str
    hypothesis_id: str
    version: str
    manifest_hash: str
    created_at: str
    git: GitState
    environment: EnvironmentState
    spec: SpecRef
    data: DataFingerprint | None
    command: tuple[str, ...]
    outputs: tuple[OutputRef, ...]


@dataclass(frozen=True, slots=True)
class VerifyCheck:
    """一项校验的结果；`name` 前缀决定失败状态。"""

    name: str
    ok: bool
    detail: str


@dataclass(frozen=True, slots=True)
class VerifyReport:
    """一次校验的完整结果。"""

    status: VerifyStatus
    checks: tuple[VerifyCheck, ...]


def load_cases(path: Path) -> tuple[CaseSpec, ...]:
    """读取案件注册表；坏数据直接报错，不静默跳过。"""
    if not path.exists():
        return ()
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    root = _as_mapping(payload)
    raw_cases = root.get("cases")
    if not isinstance(raw_cases, list):
        raise TypeError(f"{path} 的 cases 必须是数组")
    return tuple(
        _case_from_dict(_as_mapping(item)) for item in cast(list[object], raw_cases)
    )


def build_manifest(
    case: CaseSpec,
    *,
    root: Path,
    git: GitState,
    environment: EnvironmentState,
    created_at: str,
) -> ArtifactManifest:
    """冻结当前产物；任何输入缺失都直接失败，不生成“半份”指纹。"""
    if case.blocked_reason is not None:
        raise BlockedCaseError(case.blocked_reason)
    if case.data is None:
        raise BlockedCaseError(f"案件 {case.case_id} 没有可冻结的数据源")

    spec_path = root / case.spec_path
    if not spec_path.exists():
        raise FileNotFoundError(f"规则文件不存在：{case.spec_path}")
    spec_hashes = case.spec_hashes or _spec_hashes_from_outputs(case, root)
    data = _fingerprint_data(case.data, root)
    outputs = tuple(_output_ref(spec, root) for spec in case.outputs)
    manifest = ArtifactManifest(
        case_id=case.case_id,
        hypothesis_id=case.hypothesis_id,
        version=case.version,
        manifest_hash="",
        created_at=created_at,
        git=git,
        environment=environment,
        spec=SpecRef(
            path=case.spec_path,
            sha256=_file_sha256(spec_path),
            spec_hashes=spec_hashes,
        ),
        data=data,
        command=case.command,
        outputs=outputs,
    )
    return replace(manifest, manifest_hash=spec_hash_of(_stable_payload(manifest)))


def verify_manifest(
    manifest: ArtifactManifest,
    *,
    root: Path,
    git: GitState,
) -> VerifyReport:
    """重算当前产物并与 manifest 比对；不执行命令、不写文件。"""
    checks: list[VerifyCheck] = [
        VerifyCheck(
            "commit",
            git.commit == manifest.git.commit,
            f"manifest={manifest.git.commit} current={git.commit}",
        ),
        VerifyCheck(
            "worktree",
            not manifest.git.dirty and not git.dirty,
            _worktree_detail(manifest, git),
        ),
    ]

    spec_path = root / manifest.spec.path
    actual_spec = _file_sha256(spec_path) if spec_path.exists() else None
    checks.append(
        VerifyCheck(
            "spec",
            actual_spec == manifest.spec.sha256,
            f"manifest={manifest.spec.sha256} current={actual_spec}",
        )
    )

    if manifest.data is None:
        checks.append(VerifyCheck("data", False, "manifest 没有数据指纹"))
    else:
        start = _parse_utc_epoch(manifest.data.window_start)
        end = _parse_utc_epoch(manifest.data.window_end)
        for stored in manifest.data.files:
            checks.append(_verify_data_file(stored, root, start, end))

    for stored in manifest.outputs:
        checks.append(_verify_output(stored, root))

    return VerifyReport(status=_status_for(checks), checks=tuple(checks))


def semantic_json_hash(payload: Mapping[str, object]) -> str:
    """忽略易变时间字段后的规范化 JSON 哈希。"""
    stripped = _drop_volatile(payload)
    if not isinstance(stripped, dict):
        raise TypeError("payload 必须是 JSON 对象")
    return spec_hash_of(cast(dict[str, object], stripped))


def jsonl_prefix_hash(path: Path, rows: int | None = None) -> tuple[int, str]:
    """对 JSONL 的前 `rows` 行取语义哈希；`rows=None` 表示整文件。"""
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    frozen = len(lines) if rows is None else rows
    if frozen > len(lines):
        raise ValueError(f"{path} 只有 {len(lines)} 行，无法校验冻结的 {frozen} 行")
    canonical = "\n".join(_canonical_json_line(line) for line in lines[:frozen])
    return frozen, hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def manifest_to_dict(manifest: ArtifactManifest) -> dict[str, object]:
    """转为可写 JSON 的字典；包含 `created_at` 与 `manifest_hash`。"""
    payload = _full_payload(manifest)
    payload["created_at"] = manifest.created_at
    payload["manifest_hash"] = manifest.manifest_hash
    return payload


def manifest_from_dict(payload: Mapping[str, object]) -> ArtifactManifest:
    """读取并校验 manifest；`manifest_hash` 不匹配直接报错。"""
    raw = _as_mapping(payload)
    git_raw = _as_mapping(raw.get("git"))
    env_raw = _as_mapping(raw.get("environment"))
    spec_raw = _as_mapping(raw.get("spec"))
    data_raw = raw.get("data")
    data = None if data_raw is None else _data_from_dict(_as_mapping(data_raw))
    outputs_raw = raw.get("outputs")
    if not isinstance(outputs_raw, list):
        raise TypeError("outputs 必须是数组")
    manifest = ArtifactManifest(
        case_id=_required_str(raw, "case_id"),
        hypothesis_id=_required_str(raw, "hypothesis_id"),
        version=_required_str(raw, "version"),
        manifest_hash=_required_str(raw, "manifest_hash"),
        created_at=_required_str(raw, "created_at"),
        git=GitState(
            commit=_required_str(git_raw, "commit"),
            dirty=_required_bool(git_raw, "dirty"),
            dirty_files=_str_tuple(git_raw.get("dirty_files")),
        ),
        environment=EnvironmentState(
            python_version=_required_str(env_raw, "python_version"),
            uv_lock_sha256=_optional_str(env_raw, "uv_lock_sha256"),
        ),
        spec=SpecRef(
            path=_required_str(spec_raw, "path"),
            sha256=_required_str(spec_raw, "sha256"),
            spec_hashes=_str_tuple(spec_raw.get("spec_hashes")),
        ),
        data=data,
        command=_str_tuple(raw.get("command")),
        outputs=tuple(_output_from_dict(_as_mapping(item)) for item in cast(list[object], outputs_raw)),
    )
    expected = spec_hash_of(_stable_payload(manifest))
    if manifest.manifest_hash != expected:
        raise ValueError(
            f"manifest_hash 不一致：文件={manifest.manifest_hash} 重算={expected}"
        )
    return manifest


def save_manifest(path: Path, manifest: ArtifactManifest) -> bool:
    """追加写入；与当前最新 manifest 相同哈希时跳过，返回是否写入。"""
    current = latest_manifest(path)
    if current is not None and current.manifest_hash == manifest.manifest_hash:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(manifest_to_dict(manifest), ensure_ascii=False, sort_keys=True)
            + "\n"
        )
    return True


def load_manifests(path: Path) -> tuple[ArtifactManifest, ...]:
    """读取 append-only manifest 文件。"""
    if not path.exists():
        return ()
    manifests: list[ArtifactManifest] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        manifests.append(manifest_from_dict(_as_mapping(json.loads(line))))
    return tuple(manifests)


def latest_manifest(path: Path) -> ArtifactManifest | None:
    """最新一行；没有文件或空文件时返回 None。"""
    manifests = load_manifests(path)
    return manifests[-1] if manifests else None


def read_git_state(root: Path) -> GitState:
    """读取当前 commit 与工作区状态；失败时抛 `ManifestError`。"""
    commit = _run_git(root, "rev-parse", "HEAD").strip()
    status = _run_git(root, "status", "--porcelain")
    files = tuple(line[3:] for line in status.splitlines() if line.strip())
    return GitState(commit=commit, dirty=bool(files), dirty_files=files)


def read_environment(root: Path) -> EnvironmentState:
    """读取 Python 版本与 `uv.lock` 指纹。"""
    lock = root / "uv.lock"
    return EnvironmentState(
        python_version=platform.python_version(),
        uv_lock_sha256=_file_sha256(lock) if lock.exists() else None,
    )


def _run_git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ManifestError(f"git {' '.join(args)} 失败：{result.stderr.strip()}")
    return result.stdout


def _stable_payload(manifest: ArtifactManifest) -> dict[str, object]:
    """参与 `manifest_hash` 的字段；不含 created_at 与 dirty 文件列表。"""
    return {
        "case_id": manifest.case_id,
        "hypothesis_id": manifest.hypothesis_id,
        "version": manifest.version,
        "git": {
            "commit": manifest.git.commit,
            "dirty": manifest.git.dirty,
        },
        "environment": {
            "python_version": manifest.environment.python_version,
            "uv_lock_sha256": manifest.environment.uv_lock_sha256,
        },
        "spec": {
            "path": manifest.spec.path,
            "sha256": manifest.spec.sha256,
            "spec_hashes": list(manifest.spec.spec_hashes),
        },
        "data": None
        if manifest.data is None
        else {
            "market": manifest.data.market,
            "window_start": manifest.data.window_start,
            "window_end": manifest.data.window_end,
            "files": [
                {
                    "path": item.path,
                    "symbol": item.symbol,
                    "interval": item.interval,
                    "step_seconds": item.step_seconds,
                    "rows": item.rows,
                    "first_time": item.first_time,
                    "last_time": item.last_time,
                    "missing_bars": item.missing_bars,
                    "gap_ratio": item.gap_ratio,
                    "digest": item.digest,
                }
                for item in manifest.data.files
            ],
            "digest": manifest.data.digest,
        },
        "command": list(manifest.command),
        "outputs": [
            {
                "path": item.path,
                "kind": item.kind.value,
                "rows": item.rows,
                "append_only": item.append_only,
                "semantic_hash": item.semantic_hash,
            }
            for item in manifest.outputs
        ],
    }


def _full_payload(manifest: ArtifactManifest) -> dict[str, object]:
    """序列化用：在稳定字段上补回 dirty 文件列表（不参与哈希）。"""
    payload = _stable_payload(manifest)
    git = cast(dict[str, object], payload["git"])
    git["dirty_files"] = list(manifest.git.dirty_files)
    return payload


def _fingerprint_data(spec: DataSpec, root: Path) -> DataFingerprint:
    loaded: list[tuple[str, str, str, int, pd.DataFrame, NDArray[np.int64]]] = []
    for series in spec.series:
        for symbol in series.symbols:
            relative = spec.path_template.format(
                market=spec.market.value,
                symbol=symbol,
                interval=series.interval,
            )
            path = root / relative
            if not path.exists():
                raise FileNotFoundError(f"数据文件不存在：{relative}")
            frame = pd.read_parquet(path)
            _require_columns(frame, relative)
            times = frame["time"].to_numpy(dtype=np.int64)
            if times.size == 0:
                raise ValueError(f"{relative} 没有 K 线")
            loaded.append((relative, symbol, series.interval, series.step_seconds, frame, times))

    start = _parse_utc_epoch(spec.window_start)
    if spec.window_end == "latest":
        end = max(int(times.max()) for *_, times in loaded)
    else:
        end = _parse_utc_epoch(spec.window_end)
    if end < start:
        raise ValueError("数据窗口 end 早于 start")

    files = tuple(
        _data_file_fingerprint(relative, symbol, interval, step, frame, start, end)
        for relative, symbol, interval, step, frame, _ in loaded
    )
    digest = spec_hash_of(
        {
            "market": spec.market,
            "window_start": _epoch_to_iso(start),
            "window_end": _epoch_to_iso(end),
            "files": [
                {
                    "path": item.path,
                    "rows": item.rows,
                    "first_time": item.first_time,
                    "last_time": item.last_time,
                    "digest": item.digest,
                }
                for item in files
            ],
        }
    )
    return DataFingerprint(
        market=spec.market,
        window_start=_epoch_to_iso(start),
        window_end=_epoch_to_iso(end),
        files=files,
        digest=digest,
    )


def _data_file_fingerprint(
    relative: str,
    symbol: str,
    interval: str,
    step_seconds: int,
    frame: pd.DataFrame,
    start: int,
    end: int,
) -> DataFileFingerprint:
    times = frame["time"].to_numpy(dtype=np.int64)
    index = np.flatnonzero((times >= start) & (times <= end))
    index = index[np.argsort(times[index], kind="stable")]
    if index.size == 0:
        raise ValueError(f"{relative} 在冻结窗口内没有 K 线")
    selected = times[index]
    rows = int(selected.size)
    missing, gap_ratio = _gap(selected, step_seconds)
    return DataFileFingerprint(
        path=relative,
        symbol=symbol,
        interval=interval,
        step_seconds=step_seconds,
        rows=rows,
        first_time=int(selected[0]),
        last_time=int(selected[-1]),
        missing_bars=missing,
        gap_ratio=gap_ratio,
        digest=_digest_slice(frame, index),
    )


def _gap(times: NDArray[np.int64], step_seconds: int) -> tuple[int, float]:
    if times.size < 2 or step_seconds <= 0:
        return 0, 0.0
    expected = (int(times[-1]) - int(times[0])) // step_seconds + 1
    missing = max(0, expected - int(times.size))
    return missing, missing / expected if expected > 0 else 0.0


def _digest_slice(frame: pd.DataFrame, index: NDArray[np.int64]) -> str:
    digest = hashlib.sha256()
    times = frame["time"].to_numpy(dtype=np.int64)[index]
    digest.update(np.ascontiguousarray(times, dtype="<i8").tobytes())
    for column in _OHLCV:
        values = frame[column].to_numpy(dtype=np.float64)[index]
        digest.update(np.ascontiguousarray(values, dtype="<f8").tobytes())
    return digest.hexdigest()[:16]


def _require_columns(frame: pd.DataFrame, relative: str) -> None:
    missing = [name for name in _REQUIRED_COLUMNS if name not in frame.columns]
    if missing:
        raise ValueError(f"{relative} 缺少列：{', '.join(missing)}")


def _output_ref(
    spec: OutputSpec,
    root: Path,
    *,
    frozen_rows: int | None = None,
) -> OutputRef:
    path = root / spec.path
    if not path.exists():
        raise FileNotFoundError(f"产物不存在：{spec.path}")
    if spec.kind is OutputKind.JSON:
        payload: object = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise TypeError(f"{spec.path} 必须是 JSON 对象")
        return OutputRef(
            path=spec.path,
            kind=spec.kind,
            rows=None,
            append_only=False,
            semantic_hash=semantic_json_hash(cast(dict[str, object], payload)),
        )
    if spec.kind is OutputKind.JSONL:
        rows, digest = jsonl_prefix_hash(
            path,
            frozen_rows if spec.append_only else None,
        )
        return OutputRef(
            path=spec.path,
            kind=spec.kind,
            rows=rows,
            append_only=spec.append_only,
            semantic_hash=digest,
        )
    frame = pd.read_parquet(path)
    _require_columns(frame, spec.path)
    times = frame["time"].to_numpy(dtype=np.int64)
    index = np.argsort(times, kind="stable")
    return OutputRef(
        path=spec.path,
        kind=spec.kind,
        rows=int(times.size),
        append_only=False,
        semantic_hash=_digest_slice(frame, index),
    )


def _verify_data_file(
    stored: DataFileFingerprint,
    root: Path,
    start: int,
    end: int,
) -> VerifyCheck:
    path = root / stored.path
    try:
        frame = pd.read_parquet(path)
        _require_columns(frame, stored.path)
        actual = _data_file_fingerprint(
            stored.path,
            stored.symbol,
            stored.interval,
            stored.step_seconds,
            frame,
            start,
            end,
        )
    except (FileNotFoundError, ValueError, TypeError) as exc:
        return VerifyCheck(f"data:{stored.path}", False, str(exc))
    ok = (
        actual.digest == stored.digest
        and actual.rows == stored.rows
        and actual.first_time == stored.first_time
        and actual.last_time == stored.last_time
    )
    detail = (
        f"manifest digest={stored.digest} rows={stored.rows}; "
        f"current digest={actual.digest} rows={actual.rows}"
    )
    return VerifyCheck(f"data:{stored.path}", ok, detail)


def _verify_output(stored: OutputRef, root: Path) -> VerifyCheck:
    spec = OutputSpec(path=stored.path, kind=stored.kind, append_only=stored.append_only)
    try:
        actual = _output_ref(
            spec,
            root,
            frozen_rows=stored.rows if stored.append_only else None,
        )
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
        return VerifyCheck(f"output:{stored.path}", False, str(exc))
    ok = actual.semantic_hash == stored.semantic_hash and actual.rows == stored.rows
    detail = (
        f"manifest hash={stored.semantic_hash} rows={stored.rows}; "
        f"current hash={actual.semantic_hash} rows={actual.rows}"
    )
    return VerifyCheck(f"output:{stored.path}", ok, detail)


def _worktree_detail(manifest: ArtifactManifest, git: GitState) -> str:
    """工作区检查的说明；manifest 冻结时是脏的也永远不可审计。"""
    parts: list[str] = []
    if manifest.git.dirty:
        parts.append("manifest 冻结时工作区是脏的")
    if git.dirty:
        parts.append(f"当前未提交改动：{', '.join(git.dirty_files)}")
    return "工作区干净" if not parts else "；".join(parts)


def _status_for(checks: Sequence[VerifyCheck]) -> VerifyStatus:
    for check in checks:
        if check.ok:
            continue
        if check.name == "commit":
            return VerifyStatus.CODE_CHANGED
        if check.name == "worktree":
            return VerifyStatus.DIRTY_WORKTREE
        if check.name == "spec":
            return VerifyStatus.SPEC_CHANGED
        if check.name.startswith("data"):
            return VerifyStatus.DATA_CHANGED
        if check.name.startswith("output"):
            return VerifyStatus.OUTPUT_CHANGED
    return VerifyStatus.OK


def _spec_hashes_from_outputs(case: CaseSpec, root: Path) -> tuple[str, ...]:
    found: list[str] = []
    for spec in case.outputs:
        if spec.kind is not OutputKind.JSON:
            continue
        path = root / spec.path
        if not path.exists():
            continue
        payload: object = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            continue
        records = cast(dict[str, object], payload).get("records")
        if not isinstance(records, list):
            continue
        for item in cast(list[object], records):
            if not isinstance(item, dict):
                continue
            value = cast(dict[str, object], item).get("spec_hash")
            if isinstance(value, str):
                found.append(value)
    return tuple(dict.fromkeys(found))


def _canonical_json_line(line: str) -> str:
    payload: object = json.loads(line)
    return json.dumps(
        _drop_volatile(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _drop_volatile(value: object) -> object:
    if isinstance(value, dict):
        raw = cast(dict[object, object], value)
        return {
            str(key): _drop_volatile(item)
            for key, item in raw.items()
            if str(key) not in _VOLATILE_JSON_KEYS
        }
    if isinstance(value, list):
        return [_drop_volatile(item) for item in cast(list[object], value)]
    return value


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_utc_epoch(value: str) -> int:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp())


def _epoch_to_iso(value: int) -> str:
    return datetime.fromtimestamp(value, tz=UTC).isoformat()


def _case_from_dict(payload: Mapping[str, object]) -> CaseSpec:
    raw = _as_mapping(payload)
    data_raw = raw.get("data")
    outputs_raw = raw.get("outputs")
    if not isinstance(outputs_raw, list):
        raise TypeError("outputs 必须是数组")
    return CaseSpec(
        case_id=_required_str(raw, "case_id"),
        hypothesis_id=_required_str(raw, "hypothesis_id"),
        version=_required_str(raw, "version"),
        spec_path=_required_str(raw, "spec_path"),
        command=_str_tuple(raw.get("command")),
        data=None if data_raw is None else _data_spec_from_dict(_as_mapping(data_raw)),
        outputs=tuple(
            _output_spec_from_dict(_as_mapping(item))
            for item in cast(list[object], outputs_raw)
        ),
        spec_hashes=_str_tuple(raw.get("spec_hashes")),
        blocked_reason=_optional_str(raw, "blocked_reason"),
    )


def _data_spec_from_dict(payload: Mapping[str, object]) -> DataSpec:
    raw = _as_mapping(payload)
    window = _as_mapping(raw.get("window"))
    series_raw = raw.get("series")
    if not isinstance(series_raw, list):
        raise TypeError("data.series 必须是数组")
    return DataSpec(
        market=Market(_required_str(raw, "market")),
        path_template=_required_str(raw, "path_template"),
        window_start=_required_str(window, "start"),
        window_end=_required_str(window, "end"),
        series=tuple(
            _series_from_dict(_as_mapping(item))
            for item in cast(list[object], series_raw)
        ),
    )


def _series_from_dict(payload: Mapping[str, object]) -> DataSeriesSpec:
    raw = _as_mapping(payload)
    return DataSeriesSpec(
        symbols=_str_tuple(raw.get("symbols")),
        interval=_required_str(raw, "interval"),
        step_seconds=_required_int(raw, "step_seconds"),
    )


def _output_spec_from_dict(payload: Mapping[str, object]) -> OutputSpec:
    raw = _as_mapping(payload)
    append_only = raw.get("append_only", False)
    if not isinstance(append_only, bool):
        raise TypeError("outputs.append_only 必须是布尔值")
    return OutputSpec(
        path=_required_str(raw, "path"),
        kind=OutputKind(_required_str(raw, "kind")),
        append_only=append_only,
    )


def _data_from_dict(payload: Mapping[str, object]) -> DataFingerprint:
    raw = _as_mapping(payload)
    files_raw = raw.get("files")
    if not isinstance(files_raw, list):
        raise TypeError("data.files 必须是数组")
    return DataFingerprint(
        market=Market(_required_str(raw, "market")),
        window_start=_required_str(raw, "window_start"),
        window_end=_required_str(raw, "window_end"),
        files=tuple(
            _data_file_from_dict(_as_mapping(item))
            for item in cast(list[object], files_raw)
        ),
        digest=_required_str(raw, "digest"),
    )


def _data_file_from_dict(payload: Mapping[str, object]) -> DataFileFingerprint:
    raw = _as_mapping(payload)
    return DataFileFingerprint(
        path=_required_str(raw, "path"),
        symbol=_required_str(raw, "symbol"),
        interval=_required_str(raw, "interval"),
        step_seconds=_required_int(raw, "step_seconds"),
        rows=_required_int(raw, "rows"),
        first_time=_optional_int(raw, "first_time"),
        last_time=_optional_int(raw, "last_time"),
        missing_bars=_required_int(raw, "missing_bars"),
        gap_ratio=_required_float(raw, "gap_ratio"),
        digest=_required_str(raw, "digest"),
    )


def _output_from_dict(payload: Mapping[str, object]) -> OutputRef:
    raw = _as_mapping(payload)
    return OutputRef(
        path=_required_str(raw, "path"),
        kind=OutputKind(_required_str(raw, "kind")),
        rows=_optional_int(raw, "rows"),
        append_only=_required_bool(raw, "append_only"),
        semantic_hash=_required_str(raw, "semantic_hash"),
    )


def _as_mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError("期望 JSON 对象")
    raw = cast(dict[object, object], value)
    return {str(key): item for key, item in raw.items()}


def _str_tuple(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise TypeError("期望字符串数组")
    items = cast(Sequence[object], value)
    return tuple(_require_str_item(item) for item in items)


def _require_str_item(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("数组元素必须是字符串")
    return value


def _required_str(mapping: Mapping[str, object], key: str) -> str:
    value = mapping[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串")
    return value


def _optional_str(mapping: Mapping[str, object], key: str) -> str | None:
    value = mapping.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{key} 必须是字符串或 null")
    return value


def _required_int(mapping: Mapping[str, object], key: str) -> int:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key} 必须是整数")
    return value


def _optional_int(mapping: Mapping[str, object], key: str) -> int | None:
    value = mapping.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key} 必须是整数或 null")
    return value


def _required_float(mapping: Mapping[str, object], key: str) -> float:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{key} 必须是数字")
    return float(value)


def _required_bool(mapping: Mapping[str, object], key: str) -> bool:
    value = mapping[key]
    if not isinstance(value, bool):
        raise TypeError(f"{key} 必须是布尔值")
    return value
