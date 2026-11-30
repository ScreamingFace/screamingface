#!/usr/bin/env python3
"""F13 acceptance for the Candidate result v2 streaming raw-rule pass."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import platform
import resource
import shutil
import statistics
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import time
import tracemalloc
from pathlib import Path

BASE_REF = "27b8d9b425f2df2b77e2ca0f0d2d230af41bc8a7"
V1 = "screamingface.candidate-result.v1"
V2 = "screamingface.candidate-result.v2"
CELLS = (("wide", 4_182), ("wide", 20_000), ("dense", 20_000), ("dense", 60_000))
SAMPLES, MEMORY_SAMPLES = 7, 3
EXPECTED = {
    ("wide", 4_182): (
        (48_303_230, "7fe7773ab705bb5e36710abbe4abfb02fed1ab3196a0e3f9ef6b2980151e30fd"),
        (48_304_008, "968bfefe04aa9a4bf6ac75dfd8ecf36918794db62bdc3445ad9a8536f899568f"),
    ),
    ("wide", 20_000): (
        (231_033_089, "ab752000d0c2ba5eb0a10d34376636861a7296127943efeef063eaa40e3c7a07"),
        (231_033_867, "2d0c37d930e47ab001f114b964fa79a427ef86b51d098ce33b2729551b3484f2"),
    ),
    ("dense", 20_000): (
        (274_189_079, "3969e2ea54f5b6163ea6a51298e03b36fe2848fd81944a25f2c6b55f34114dc4"),
        (274_189_857, "77c1b58ddf2a98982973cc8b58735e3000dc78884af38b8827e5d25335eeeb4c"),
    ),
    ("dense", 60_000): (
        (822_589_079, "93ef38b589136d3fe4cd34bd7fbbdf5c4dc284109e93aed1495d378b329519b2"),
        (822_589_857, "897b190cd010f602de05a4953c1fc4719856e8f323a02892ffef6fa0e3a3ac15"),
    ),
}


def _rss_bytes() -> int:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value if sys.platform == "darwin" else value * 1024


def _archive(root: Path, destination: Path) -> None:
    process = subprocess.Popen(
        ["git", "archive", "--format=tar", BASE_REF], cwd=root, stdout=subprocess.PIPE
    )
    assert process.stdout is not None
    with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
        archive.extractall(destination, filter="data")
    if process.wait() != 0:
        raise RuntimeError(f"git archive failed for {BASE_REF}")


def _base_paths(archive: Path) -> None:
    sys.path[:0] = [
        str(archive / "packages/screamingface/src"),
        str(archive / "packages/screamingface/tests"),
    ]


def _cases(archive: Path, shape: str, count: int) -> list[dict]:
    _base_paths(archive)
    large_report = importlib.import_module("recovery_fixtures").large_report

    if shape == "wide":
        return [case.to_dict() for case in large_report(count).candidates[0].cases]
    template = large_report(1).candidates[0].cases[0].to_dict()
    template["output"] = "short answer"
    template["metadata"] = {
        f"k{index}": {"n": index, "x": index / 7, "s": "v" * 8, "l": [1, 2, 3]}
        for index in range(30)
    }
    return [dict(template, case_id=index) for index in range(count)]


def _bodies(archive: Path, shape: str, count: int) -> tuple[bytes, bytes]:
    rows = _cases(archive, shape, count)
    head = {
        "benchmark_id": "b",
        "benchmark_revision": "r",
        "case_count": count,
        "score": 1.0,
        "coverage": 1.0,
        "metrics": {},
        "failures": [],
    }
    v1 = json.dumps({"schema": V1, **head, "cases": rows}).encode()
    fixture = archive / (
        "apps/screamingface-engine/tests/unit/data/combine_contract/router_record_cases.json"
    )
    definition = json.loads(fixture.read_text())["definitions"]["v1"]
    row = {
        "binding": "router_7",
        "revision": definition["revision"],
        "definition": definition["definition"],
    }
    v2 = json.dumps({"schema": V2, **head, "cases": rows, "router_definitions": [row]}).encode()
    return v1, v2


def _generate(archive: Path, output: Path) -> None:
    output.mkdir(parents=True)
    for cell in CELLS:
        v1, v2 = _bodies(archive, *cell)
        expected = EXPECTED[cell]
        for name, body, pin in (("v1", v1, expected[0]), ("v2", v2, expected[1])):
            measured = (len(body), hashlib.sha256(body).hexdigest())
            if measured != pin:
                raise RuntimeError(f"F13 corpus drift for {cell} {name}: {measured!r}")
            (output / f"{cell[0]}-{cell[1]}-{name}.json").write_bytes(body)
            print(
                json.dumps(
                    {"cell": cell, "body": name, "bytes": measured[0], "sha256": measured[1]}
                )
            )
        del v1, v2


def _verify_corpus(corpus: Path) -> None:
    for cell in CELLS:
        for name, pin in zip(("v1", "v2"), EXPECTED[cell], strict=True):
            source = corpus / f"{cell[0]}-{cell[1]}-{name}.json"
            with source.open("rb") as stream:
                measured = (
                    source.stat().st_size,
                    hashlib.file_digest(stream, "sha256").hexdigest(),
                )
            if measured != pin:
                raise RuntimeError(f"F13 corpus drift for {cell} {name}: {measured!r}")


def _child(mode: str, work: Path, archive: Path) -> None:
    source = work / "result.json"
    if mode == "base":
        _base_paths(archive)
        from screamingface._results.cases import index_result

        def call() -> None:
            index_result(source)

    else:
        from screamingface._results.result_contract import profile_stream

        def call() -> None:
            with source.open("rb") as stream:
                profile_stream(stream)

    before = _rss_bytes()
    if mode == "memory":
        tracemalloc.start()
        call()
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        print(json.dumps({"peak": peak}))
        return
    started = time.perf_counter()
    call()
    print(json.dumps({"seconds": time.perf_counter() - started, "rss": _rss_bytes() - before}))


def _refusal_reasons() -> list[str]:
    import ijson

    reasons = _python_refusals()
    if ijson.backend != "yajl2_c":
        reasons.append(f"ijson backend is {ijson.backend}")
    if os.environ.get("CI"):
        reasons.append("shared CI runner")
    reasons.extend(_host_refusals())
    return reasons


def _python_refusals() -> list[str]:
    checks = (
        (sys.implementation.name != "cpython", "not CPython"),
        (sys.version_info[:2] not in {(3, 12), (3, 13)}, "Python minor is not 3.12 or 3.13"),
        (bool(sysconfig.get_config_var("Py_GIL_DISABLED")), "free-threaded build"),
        (hasattr(sys, "gettotalrefcount"), "debug build"),
    )
    return [message for refused, message in checks if refused]


def _host_refusals() -> list[str]:
    reasons: list[str] = []
    if sys.platform == "darwin":
        translated = subprocess.run(
            ["sysctl", "-n", "sysctl.proc_translated"], capture_output=True, text=True
        )
        if translated.stdout.strip() == "1":
            reasons.append("emulated architecture")
    if _available_memory() < 8 * 1024**3:
        reasons.append("less than 8 GiB memory available")
    return reasons


def _available_memory() -> int:
    if sys.platform != "darwin":
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    output = subprocess.check_output(["vm_stat"], text=True)
    page_size = int(output.split("page size of ", 1)[1].split(" bytes", 1)[0])
    available = 0
    for line in output.splitlines():
        if line.startswith(("Pages free:", "Pages inactive:", "Pages speculative:")):
            available += int(line.rsplit(maxsplit=1)[1].rstrip("."))
    return available * page_size


def _sample(mode: str, body: Path, scratch: Path, archive: Path, label: str) -> dict:
    work = scratch / label
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    shutil.copyfile(body, work / "result.json")
    environment = os.environ.copy()
    environment["F13_ARCHIVE"] = str(archive)
    done = subprocess.run(
        [sys.executable, "-I", __file__, mode, str(work)],
        capture_output=True,
        text=True,
        env=environment,
    )
    shutil.rmtree(work, ignore_errors=True)
    if done.returncode:
        raise RuntimeError(f"{label} failed: {done.stderr[-2000:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def _spread(values: list[float]) -> float:
    middle = statistics.median(values)
    return (max(values) - min(values)) / middle


def _cell(corpus: Path, scratch: Path, archive: Path, shape: str, count: int) -> dict:
    label = f"{shape}-{count}"
    v1, v2 = corpus / f"{label}-v1.json", corpus / f"{label}-v2.json"
    with v1.open("rb") as stream:
        while stream.read(1024 * 1024):
            pass
    with v2.open("rb") as stream:
        while stream.read(1024 * 1024):
            pass
    _sample("base", v1, scratch, archive, "warm-base")
    _sample("candidate", v2, scratch, archive, "warm-candidate")
    base, candidate = [], []
    for index in range(SAMPLES):
        base.append(_sample("base", v1, scratch, archive, f"base-{index}"))
        candidate.append(_sample("candidate", v2, scratch, archive, f"candidate-{index}"))
    _sample("memory", v2, scratch, archive, "warm-memory")
    peaks = [
        _sample("memory", v2, scratch, archive, f"memory-{index}")["peak"]
        for index in range(MEMORY_SAMPLES)
    ]
    base_times = [value["seconds"] for value in base]
    candidate_times = [value["seconds"] for value in candidate]
    base_median = statistics.median(base_times)
    candidate_median = statistics.median(candidate_times)
    return {
        "cell": label,
        "base": base_times,
        "candidate": candidate_times,
        "base_median": base_median,
        "candidate_median": candidate_median,
        "ratio": candidate_median / base_median,
        "base_spread": _spread(base_times),
        "candidate_spread": _spread(candidate_times),
        "peak": max(peaks),
        "rss_growth": max(value["rss"] for value in candidate),
    }


def _check(root: Path, reusable_corpus: Path | None) -> None:
    reasons = _refusal_reasons()
    print(
        json.dumps(
            {"python": platform.python_version(), "host": platform.platform(), "refused": reasons}
        )
    )
    if reasons:
        raise SystemExit(1)
    with tempfile.TemporaryDirectory(prefix="sf-f13-") as directory:
        temporary = Path(directory)
        archive, scratch = temporary / "base", temporary / "scratch"
        _archive(root, archive)
        if reusable_corpus is None:
            corpus = temporary / "corpus"
            subprocess.run(
                [sys.executable, "-I", __file__, "generate", str(corpus)],
                env={**os.environ, "F13_ARCHIVE": str(archive)},
                check=True,
            )
        else:
            corpus = reusable_corpus
            _verify_corpus(corpus)
        results = [_cell(corpus, scratch, archive, *cell) for cell in CELLS]
        for result in results:
            print(json.dumps(result), flush=True)
            _require_cell(result)
        for shape in ("wide", "dense"):
            _require_growth(shape, [value for value in results if value["cell"].startswith(shape)])


def _require_cell(result: dict) -> None:
    if max(result["base_spread"], result["candidate_spread"]) > 0.20:
        raise RuntimeError(f"F13 host variance refused: {result['cell']}")
    if result["ratio"] > 0.25:
        raise RuntimeError(f"F13 ratio failed: {result['cell']}")
    if result["peak"] > 4 * 1024**2:
        raise RuntimeError(f"F13 allocation failed: {result['cell']}")


def _require_growth(shape: str, values: list[dict]) -> None:
    small, large = values
    if large["peak"] > 1.25 * small["peak"]:
        raise RuntimeError(f"F13 peak growth failed: {shape}")
    if large["rss_growth"] > small["rss_growth"] + 4 * 1024**2:
        raise RuntimeError(f"F13 RSS growth failed: {shape}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("mode", nargs="?")
    parser.add_argument("path", nargs="?", type=Path)
    args = parser.parse_args()
    archive = Path(os.environ.get("F13_ARCHIVE", "."))
    if args.check:
        _check(Path(__file__).resolve().parents[3], args.corpus)
    elif args.mode == "generate" and args.path is not None:
        _generate(archive, args.path)
    elif args.mode in {"base", "candidate", "memory"} and args.path is not None:
        _child(args.mode, args.path, archive)
    else:
        parser.error("use --check or an internal mode and path")


if __name__ == "__main__":
    main()
