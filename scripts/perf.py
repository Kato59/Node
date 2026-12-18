"""Reproducible performance measurements of a live FinTrack (spec.md, «Продуктивність і DI»).

Usage:  python scripts/perf.py {seed|serve|load|profile|db} [options]

* ``seed``    — deterministic SQLite with a realistic volume (``.perf/seed-*.db``, git-ignored):
  the schema via ``SqliteDatabase.open``, rows via ``executemany``, then the ``indexes`` step.
* ``serve``   — internal: runs ``fintrack.main:app`` under uvicorn in this process, samples its
  own CPU time and RSS into a JSONL file, optionally under ``cProfile``; stops on a stop-file
  (cross-platform, so the profile is always dumped).
* ``load``    — N runs in a row; each run: fresh copy of the seed DB → ``serve`` → ``GET
  /version`` → warm-up → measured window of ``httpx`` + ``asyncio`` workers → stop. Writes
  ``reports/load/<label>-<ts>.{json,md}``: p50/p95/p99, RPS, errors, spread, CPU, RSS, SQLite
  lock retries from the server log.
* ``profile`` — one run of the same load under ``cProfile`` (``py-spy`` too, if installed) →
  ``reports/profile/<label>-<ts>.md``; the ``.prof`` stays in ``.perf/``.
* ``db``      — drives the domain services against a copy of the seed DB, records every SQL
  statement they execute, and reports ``EXPLAIN QUERY PLAN``, indexes, row counts, rows
  returned, SQLite VM steps and timings, with and without the ``indexes`` step →
  ``reports/db/<label>-<ts>.md``.

Every report header carries the ``sha`` read from ``GET /version`` (``GIT_SHA`` is set for the
server from ``git rev-parse HEAD``, as ``docker build`` does) and whether the tree was dirty.
"""

import argparse
import asyncio
import contextlib
import cProfile
import json
import os
import platform
import pstats
import random
import shutil
import socket
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
PERF_DIR = ROOT / ".perf"  # git-ignored: seed DBs, run DBs, server logs, .prof dumps
REPORTS = ROOT / "reports"

DEFAULT_TRANSACTIONS = 15_000
MONTHS = [f"2026-{m:02d}" for m in range(1, 13)]

# Load mix (spec.md: weights live here and are written into every report header).
DEFAULT_WEIGHTS: dict[str, int] = {
    "GET /accounts": 10,
    "GET /categories": 10,
    "GET /transactions?month": 30,
    "GET /budgets?month": 15,
    "POST /transactions": 30,
    "DELETE /transactions/{id}": 5,
}


# --- seed -----------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SeedConfig:
    actors: int = 10
    accounts_per_actor: int = 2  # the first in UAH, the second in USD
    categories_per_actor: int = 6
    transactions: int = DEFAULT_TRANSACTIONS
    rng_seed: int = 2026

    @property
    def path(self) -> Path:
        name = f"seed-a{self.actors}-c{self.categories_per_actor}-t{self.transactions}"
        return PERF_DIR / f"{name}-r{self.rng_seed}.db"


def actor_name(index: int) -> str:
    return f"load-{index + 1:02d}"


def seed(config: SeedConfig, *, force: bool = False) -> Path:
    """Create the seed DB once (deterministic for a given config); reuse it afterwards."""
    from fintrack.main import build_database
    from fintrack.storage.maintenance import create_indexes

    path = config.path
    if path.exists() and not force:
        return path
    PERF_DIR.mkdir(exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    rng = random.Random(config.rng_seed)
    db = build_database(str(path))  # DDL migrations, exactly as the app at startup
    conn = db.connect()
    try:
        conn.execute("BEGIN")
        accounts: dict[int, list[int]] = {}
        categories: dict[int, list[int]] = {}
        for actor in range(config.actors):
            owner = actor_name(actor)
            for n in range(config.accounts_per_actor):
                currency = "UAH" if n == 0 else "USD"
                cur = conn.execute(
                    "INSERT INTO account (owner_id, name, currency) VALUES (?, ?, ?)",
                    (owner, f"Account {n + 1}", currency),
                )
                accounts.setdefault(actor, []).append(int(cur.lastrowid or 0))
            for n in range(config.categories_per_actor):
                cur = conn.execute(
                    "INSERT INTO category (owner_id, name) VALUES (?, ?)",
                    (owner, f"Category {n + 1}"),
                )
                categories.setdefault(actor, []).append(int(cur.lastrowid or 0))
        conn.executemany(
            "INSERT INTO budget (category_id, month, limit_amount, currency) VALUES (?, ?, ?, ?)",
            [
                (category_id, month, f"{rng.randint(3, 20) * 1000}.00", "UAH")
                for actor in range(config.actors)
                for category_id in categories[actor]
                for month in MONTHS
            ],
        )
        rows = []
        for _ in range(config.transactions):
            actor = rng.randrange(config.actors)
            account_id = accounts[actor][0 if rng.random() < 0.8 else -1]
            day = date(2026, rng.randint(1, 12), rng.randint(1, 28))
            amount = f"{rng.randint(1000, 200_000) / 100:.2f}"
            rows.append((account_id, rng.choice(categories[actor]), amount, day.isoformat()))
        conn.executemany(
            'INSERT INTO "transaction" (account_id, category_id, amount, date, note) '
            "VALUES (?, ?, ?, ?, 'seed')",
            rows,
        )
        conn.execute("COMMIT")
    finally:
        conn.close()
    create_indexes(db)  # the production-like state: the operator has run `fintrack.ops indexes`
    checkpoint = sqlite3.connect(path)
    try:
        checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        checkpoint.close()
    return path


def fresh_copy(source: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        Path(f"{target}{suffix}").unlink(missing_ok=True)
    shutil.copyfile(source, target)
    return target


# --- serve (runs inside the server process) --------------------------------------------------
def rss_bytes() -> int:
    """Current resident set size of this process (working set on Windows)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class _ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        get_process = ctypes.windll.kernel32.GetCurrentProcess
        get_process.restype = wintypes.HANDLE
        get_info = ctypes.windll.psapi.GetProcessMemoryInfo
        get_info.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(_ProcessMemoryCounters),
            wintypes.DWORD,
        ]
        get_info(get_process(), ctypes.byref(counters), counters.cb)
        return int(counters.WorkingSetSize)
    else:
        with contextlib.suppress(OSError):
            pages = int(Path("/proc/self/statm").read_text().split()[1])
            return pages * os.sysconf("SC_PAGE_SIZE")
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024  # peak, KiB on Linux


def instrument_unit_of_work(out: list[tuple[float, str, float]]) -> None:
    """Time every SQLite unit of work from the outside (no change to the app's code).

    Wraps ``fintrack_store.SqliteConnector`` and ``fintrack_store.Transaction`` (the unit of
    work since ADR-0007; before it, ``SqliteDatabase.connect``/``SqliteUnitOfWork`` — same
    boundaries, so ``baseline`` and ``after`` measure the same thing).
    Records ``(wall_ts, kind, seconds)`` for ``connect`` (open + PRAGMA), ``begin_wait``
    (``BEGIN IMMEDIATE``: waiting for SQLite's write lock, busy-retries included) and ``held``
    (lock held: from BEGIN done to COMMIT/ROLLBACK done — the window that blocks the others).
    """
    import fintrack_store

    connect = fintrack_store.SqliteConnector.__call__
    enter = fintrack_store.Transaction.__enter__
    exit_ = fintrack_store.Transaction.__exit__
    local = threading.local()
    started: dict[int, float] = {}

    def timed_connect(self: fintrack_store.SqliteConnector) -> sqlite3.Connection:
        t0 = time.perf_counter()
        try:
            return connect(self)
        finally:
            local.connect = time.perf_counter() - t0

    def timed_enter(self: fintrack_store.Transaction) -> fintrack_store.Transaction:
        local.connect = 0.0
        t0 = time.perf_counter()
        result = enter(self)
        t1 = time.perf_counter()
        out.append((time.time(), "connect", local.connect))
        out.append((time.time(), "begin_wait", t1 - t0 - local.connect))
        mode = "read" if getattr(self, "read_only", False) else "write"
        out.append((time.time(), f"begin_wait_{mode}", t1 - t0 - local.connect))
        started[id(self)] = t1
        return result

    def timed_exit(self: fintrack_store.Transaction, *exc: Any) -> None:
        try:
            exit_(self, *exc)
        finally:
            t0 = started.pop(id(self), None)
            if t0 is not None:
                out.append((time.time(), "held", time.perf_counter() - t0))

    # Class-level wrappers of the library's public types (measurement only; Python cannot
    # inject them through the app's composition root without changing it).
    fintrack_store.SqliteConnector.__call__ = timed_connect  # type: ignore[method-assign]
    fintrack_store.Transaction.__enter__ = timed_enter  # type: ignore[method-assign,assignment]
    fintrack_store.Transaction.__exit__ = timed_exit  # type: ignore[method-assign]


def serve(args: argparse.Namespace) -> int:
    import uvicorn

    uow_timings: list[tuple[float, str, float]] = []  # list.append is atomic under the GIL
    if args.uow_timings:
        instrument_unit_of_work(uow_timings)

    os.environ["FINTRACK_DB_PATH"] = args.db
    import fintrack.main

    app = fintrack.main.app  # opens the DB and applies migrations before profiling starts
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning")
    )
    stop_file = Path(args.stop_file)
    done = threading.Event()

    def sample() -> None:
        with open(args.metrics, "a", encoding="utf-8") as out:
            while not done.is_set():
                times = os.times()
                row = {"t": time.time(), "user": times.user, "sys": times.system}
                out.write(json.dumps({**row, "rss": rss_bytes()}) + "\n")
                out.flush()
                if stop_file.exists():
                    server.should_exit = True
                done.wait(0.2)

    sampler = threading.Thread(target=sample, name="perf-sampler", daemon=True)
    sampler.start()
    profiler = cProfile.Profile() if args.profile else None
    if profiler is not None:
        profiler.enable()  # Python 3.12: sys.monitoring, so worker threads are profiled too
    try:
        server.run()
    finally:
        if profiler is not None:
            profiler.disable()
            profiler.dump_stats(args.profile)
        done.set()
        sampler.join(timeout=2)
        if args.uow_timings:
            Path(args.uow_timings).write_text(json.dumps(uow_timings), "utf-8")
    return 0


# --- live server handle ----------------------------------------------------------------------
def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def git_sha() -> str:
    done = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return done.stdout.strip() if done.returncode == 0 else "unknown"


def git_dirty() -> bool:
    done = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return bool(done.stdout.strip())


@dataclass
class LiveServer:
    """A ``serve`` subprocess on a fresh DB copy; ``stop()`` waits for a clean exit."""

    workdir: Path
    db: Path
    profile: Path | None = None
    instrument: bool = True
    port: int = field(default_factory=free_port)
    process: subprocess.Popen[bytes] | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def metrics(self) -> Path:
        return self.workdir / "server-metrics.jsonl"

    @property
    def log(self) -> Path:
        return self.workdir / "server.log"

    @property
    def stop_file(self) -> Path:
        return self.workdir / "stop"

    @property
    def uow_timings(self) -> Path:
        return self.workdir / "uow-timings.json"

    def start(self) -> None:
        for path in (self.metrics, self.log, self.stop_file, self.uow_timings):
            path.unlink(missing_ok=True)
        cmd = [sys.executable, str(Path(__file__).resolve()), "serve", "--db", str(self.db)]
        cmd += ["--port", str(self.port), "--metrics", str(self.metrics)]
        cmd += ["--stop-file", str(self.stop_file)]
        if self.instrument:
            cmd += ["--uow-timings", str(self.uow_timings)]
        if self.profile is not None:
            cmd += ["--profile", str(self.profile)]
        env = {**os.environ, "GIT_SHA": git_sha(), "PYTHONUNBUFFERED": "1"}
        with open(self.log, "wb") as log:
            self.process = subprocess.Popen(
                cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT
            )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"server exited:\n{self.log.read_text('utf-8', 'replace')}")
            with contextlib.suppress(httpx.HTTPError):
                if httpx.get(f"{self.base_url}/health", timeout=1).status_code == 200:
                    return
            time.sleep(0.1)
        raise RuntimeError("server did not become healthy in 30 s")

    def stop(self) -> None:
        if self.process is None:
            return
        self.stop_file.touch()
        try:
            self.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def read_version(base_url: str) -> dict[str, Any]:
    response = httpx.get(f"{base_url}/version", timeout=10)
    response.raise_for_status()
    body: dict[str, Any] = response.json()
    return body


# --- load ------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Sample:
    started: float
    endpoint: str
    status: int  # 0 = transport error / timeout
    latency: float


@dataclass(frozen=True, slots=True)
class ActorData:
    actor: str
    accounts: list[int]
    categories: list[int]


async def _actor_data(client: httpx.AsyncClient, actor: str) -> ActorData:
    headers = {"X-Actor-Id": actor}
    accounts = (await client.get("/accounts", headers=headers)).json()
    categories = (await client.get("/categories", headers=headers)).json()
    return ActorData(actor, [a["id"] for a in accounts], [c["id"] for c in categories])


async def _worker(
    client: httpx.AsyncClient,
    data: ActorData,
    rng: random.Random,
    weights: dict[str, int],
    deadline: float,
    key_prefix: str,
    samples: list[Sample] | None,
) -> None:
    headers = {"X-Actor-Id": data.actor}
    created: list[int] = []
    names, cumulative = list(weights), list(weights.values())
    n = 0
    while time.perf_counter() < deadline:
        endpoint = rng.choices(names, cumulative)[0]
        if endpoint == "DELETE /transactions/{id}" and not created:
            endpoint = "POST /transactions"
        month = rng.choice(MONTHS)
        request: Awaitable[httpx.Response]  # created here, sent (and timed) on ``await``
        if endpoint == "GET /accounts":
            request = client.get("/accounts", headers=headers)
        elif endpoint == "GET /categories":
            request = client.get("/categories", headers=headers)
        elif endpoint == "GET /transactions?month":
            request = client.get("/transactions", params={"month": month}, headers=headers)
        elif endpoint == "GET /budgets?month":
            request = client.get("/budgets", params={"month": month}, headers=headers)
        elif endpoint == "POST /transactions":
            n += 1
            body = {
                "account_id": data.accounts[0],
                "category_id": rng.choice(data.categories),
                "amount": f"{rng.randint(100, 50_000) / 100:.2f}",
                "date": f"{month}-{rng.randint(1, 28):02d}",
                "note": "load",
            }
            post_headers = {**headers, "Idempotency-Key": f"{key_prefix}-{n}"}
            request = client.post("/transactions", json=body, headers=post_headers)
        else:
            tx_id = created.pop(rng.randrange(len(created)))
            request = client.delete(f"/transactions/{tx_id}", headers=headers)
        started = time.perf_counter()
        try:
            response = await request
            status = response.status_code
            if endpoint == "POST /transactions" and status == 201:
                created.append(int(response.json()["transaction"]["id"]))
        except httpx.HTTPError:
            status = 0
        if samples is not None:
            samples.append(Sample(started, endpoint, status, time.perf_counter() - started))


async def drive(
    base_url: str,
    *,
    workers: int,
    seconds: float,
    warmup: float,
    weights: dict[str, int],
    run_id: str,
    seed_config: SeedConfig,
) -> tuple[list[Sample], float, float]:
    """Warm-up (not recorded), then the measured window; returns samples and its wall bounds."""
    limits = httpx.Limits(max_connections=workers, max_keepalive_connections=workers)
    async with httpx.AsyncClient(base_url=base_url, timeout=30, limits=limits) as client:
        actors = [actor_name(i) for i in range(seed_config.actors)]
        data = [await _actor_data(client, actor) for actor in actors]

        async def phase(seconds: float, samples: list[Sample] | None, tag: str) -> None:
            deadline = time.perf_counter() + seconds
            await asyncio.gather(
                *(
                    _worker(
                        client,
                        data[i % len(data)],
                        random.Random(f"{run_id}-{tag}-{i}"),
                        weights,
                        deadline,
                        f"{run_id}-{tag}-{i}",
                        samples,
                    )
                    for i in range(workers)
                )
            )

        if warmup > 0:
            await phase(warmup, None, "warmup")
        samples: list[Sample] = []
        t0 = time.time()
        await phase(seconds, samples, "measure")
        return samples, t0, time.time()


def percentiles(values: Sequence[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0, "mean": 0.0}
    if len(values) == 1:
        v = values[0]
        return {"p50": v, "p95": v, "p99": v, "max": v, "mean": v}
    cuts = statistics.quantiles(values, n=100, method="inclusive")
    return {
        "p50": cuts[49],
        "p95": cuts[94],
        "p99": cuts[98],
        "max": max(values),
        "mean": statistics.fmean(values),
    }


def _ms(stats: dict[str, float]) -> dict[str, float]:
    return {key: round(value * 1000, 2) for key, value in stats.items()}


def server_usage(metrics: Path, t0: float, t1: float) -> dict[str, float]:
    """CPU time and RSS of the server process inside the measured window [t0, t1]."""
    rows = [json.loads(line) for line in metrics.read_text("utf-8").splitlines() if line]
    inside = [r for r in rows if t0 <= r["t"] <= t1] or rows[-1:]
    before = [r for r in rows if r["t"] <= t0] or rows[:1]
    first, last = before[-1], inside[-1]
    wall = max(last["t"] - first["t"], 1e-9)
    cpu = (last["user"] - first["user"]) + (last["sys"] - first["sys"])
    rss = [r["rss"] / 2**20 for r in inside]
    return {
        "wall_s": round(wall, 2),
        "cpu_s": round(cpu, 2),
        "cpu_user_s": round(last["user"] - first["user"], 2),
        "cpu_sys_s": round(last["sys"] - first["sys"], 2),
        "cpu_pct_of_one_core": round(100 * cpu / wall, 1),
        "rss_mb_avg": round(statistics.fmean(rss), 1),
        "rss_mb_max": round(max(rss), 1),
    }


def uow_summary(path: Path, t0: float, t1: float, client_latency_s: float) -> dict[str, Any]:
    """Percentiles and totals of connect / write-lock wait / lock hold inside the window."""
    if not path.exists():
        return {}
    rows = [(ts, kind, sec) for ts, kind, sec in json.loads(path.read_text("utf-8"))]
    result: dict[str, Any] = {}
    for kind in ("connect", "begin_wait", "held", "begin_wait_read", "begin_wait_write"):
        values = [sec for ts, k, sec in rows if k == kind and t0 <= ts <= t1]
        result[kind] = {**_ms(percentiles(values)), "total_s": round(sum(values), 2)}
        result[kind]["count"] = len(values)
    wait = result["begin_wait"]["total_s"]
    result["begin_wait_share_of_latency_pct"] = round(100 * wait / max(client_latency_s, 1e-9), 1)
    return result


def server_log_events(log: Path, t0: float, t1: float) -> dict[str, int]:
    """Counts of storage events (lock retries, 503s, rollbacks) logged inside the window."""
    events: Counter[str] = Counter()
    for line in log.read_text("utf-8", "replace").splitlines():
        if not line.startswith("{"):
            continue
        with contextlib.suppress(ValueError, KeyError):
            record = json.loads(line)
            ts = datetime.fromisoformat(record["ts"]).timestamp()
            if not t0 <= ts <= t1:
                continue
            msg = record["msg"]
            if msg == "db busy, retrying":
                events[f"busy_retry_{record.get('op')}_attempt{record.get('attempt')}"] += 1
                events["busy_retries"] += 1
            elif msg in {"db unavailable", "db rollback", "unhandled error", "db error"}:
                events[msg.replace(" ", "_")] += 1
    return dict(sorted(events.items()))


def summarize(samples: list[Sample], t0: float, t1: float) -> dict[str, Any]:
    wall = t1 - t0
    errors = [s for s in samples if s.status == 0 or s.status >= 400]
    latencies = [s.latency for s in samples]
    by_endpoint: dict[str, Any] = {}
    for endpoint in DEFAULT_WEIGHTS:
        own = [s for s in samples if s.endpoint == endpoint]
        if own:
            by_endpoint[endpoint] = {
                "count": len(own),
                "errors": sum(1 for s in own if s.status == 0 or s.status >= 400),
                **_ms(percentiles([s.latency for s in own])),
            }
    return {
        "requests": len(samples),
        "errors": len(errors),
        "error_rate_pct": round(100 * len(errors) / max(len(samples), 1), 2),
        "rps": round(len(samples) / wall, 1),
        "latency_ms": _ms(percentiles(latencies)),
        "status_counts": dict(sorted(Counter(str(s.status) for s in samples).items())),
        "by_endpoint": by_endpoint,
    }


def spread(values: Sequence[float]) -> dict[str, float]:
    median = statistics.median(values)
    return {
        "min": round(min(values), 2),
        "median": round(median, 2),
        "max": round(max(values), 2),
        "spread_pct": round(100 * (max(values) - min(values)) / median, 1) if median else 0.0,
    }


def staging_probe(url: str, requests: int = 10) -> dict[str, Any]:
    """Read-only control of the live staging: /health, /version, a few GET /accounts."""
    url = url.rstrip("/")
    result: dict[str, Any] = {"url": url}
    try:
        started = time.perf_counter()
        health = httpx.get(f"{url}/health", timeout=60)
        result["health"] = health.status_code
        result["first_request_ms"] = round((time.perf_counter() - started) * 1000, 1)
        result["version"] = read_version(url)
        latencies = []
        with httpx.Client(base_url=url, timeout=30) as client:
            for _ in range(requests):
                started = time.perf_counter()
                client.get("/accounts", headers={"X-Actor-Id": "perf-probe"}).raise_for_status()
                latencies.append(time.perf_counter() - started)
        result["get_accounts_ms"] = _ms(percentiles(latencies))
        result["get_accounts_requests"] = requests
    except (httpx.HTTPError, ValueError) as exc:
        result["error"] = str(exc)
    return result


def environment() -> dict[str, Any]:
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "git_head": git_sha(),
        "git_dirty": git_dirty(),
    }


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _header(title: str, label: str, version: dict[str, Any], env: dict[str, Any]) -> list[str]:
    dirty = " (є незакомічені зміни!)" if env["git_dirty"] else ""
    return [
        f"# {title}: `{label}`",
        "",
        f"- **SHA (з `GET /version`):** `{version.get('sha')}`{dirty}"
        f" · version `{version.get('version')}`",
        f"- **Згенеровано:** {datetime.now(UTC).isoformat(timespec='seconds')}",
        f"- **Машина:** {env['platform']}, Python {env['python']}, {env['cpu_count']} CPU",
        "",
    ]


def load(args: argparse.Namespace) -> int:
    seed_config = SeedConfig(transactions=args.transactions)
    seed_db = seed(seed_config)
    env = environment()
    runs: list[dict[str, Any]] = []
    version: dict[str, Any] = {}
    for run in range(1, args.runs + 1):
        workdir = PERF_DIR / "load"
        server = LiveServer(workdir, fresh_copy(seed_db, workdir / "fintrack.db"))
        server.start()
        try:
            version = read_version(server.base_url)
            samples, t0, t1 = asyncio.run(
                drive(
                    server.base_url,
                    workers=args.workers,
                    seconds=args.seconds,
                    warmup=args.warmup,
                    weights=DEFAULT_WEIGHTS,
                    run_id=f"run{run}",
                    seed_config=seed_config,
                )
            )
        finally:
            server.stop()
        summary = summarize(samples, t0, t1)
        summary["run"] = run
        summary["server"] = server_usage(server.metrics, t0, t1)
        summary["storage_events"] = server_log_events(server.log, t0, t1)
        summary["unit_of_work"] = uow_summary(
            server.uow_timings, t0, t1, sum(sample.latency for sample in samples)
        )
        runs.append(summary)
        lat = summary["latency_ms"]
        print(
            f"run {run}: {summary['requests']} req, {summary['rps']} rps, "
            f"p50={lat['p50']} p95={lat['p95']} p99={lat['p99']} ms, "
            f"errors={summary['error_rate_pct']}%, cpu={summary['server']['cpu_pct_of_one_core']}%",
            flush=True,
        )
    report: dict[str, Any] = {
        "label": args.label,
        "version": version,
        "environment": env,
        "config": {
            "workers": args.workers,
            "seconds": args.seconds,
            "warmup_s": args.warmup,
            "runs": args.runs,
            "weights": DEFAULT_WEIGHTS,
            "seed": asdict(seed_config),
        },
        "runs": runs,
        "aggregate": {
            "rps": spread([r["rps"] for r in runs]),
            "error_rate_pct": spread([r["error_rate_pct"] for r in runs]),
            **{
                f"{p}_ms": spread([r["latency_ms"][p] for r in runs]) for p in ("p50", "p95", "p99")
            },
            "cpu_pct_of_one_core": spread([r["server"]["cpu_pct_of_one_core"] for r in runs]),
            "rss_mb_max": spread([r["server"]["rss_mb_max"] for r in runs]),
            "begin_wait_p95_ms": spread([r["unit_of_work"]["begin_wait"]["p95"] for r in runs]),
            "begin_wait_share_of_latency_pct": spread(
                [r["unit_of_work"]["begin_wait_share_of_latency_pct"] for r in runs]
            ),
            "busy_retries": spread(
                [float(r["storage_events"].get("busy_retries", 0)) for r in runs]
            ),
        },
    }
    if args.staging:
        report["staging"] = staging_probe(args.staging)
    out = REPORTS / "load"
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"{args.label}-{_stamp()}"
    Path(f"{stem}.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), "utf-8")
    Path(f"{stem}.md").write_text(load_markdown(report), "utf-8")
    print(f"report: {stem}.md")
    return 0


def _split(uow: dict[str, Any]) -> str:
    """``begin_wait`` p95 of read-only vs writing units of work (ADR-0007 tells them apart)."""
    read, write = uow.get("begin_wait_read", {}), uow.get("begin_wait_write", {})
    if not read.get("count"):
        return f"— / {write.get('p95', '—')} ({write.get('count', 0)})"
    return f"{read['p95']} ({read['count']}) / {write['p95']} ({write['count']})"


def load_markdown(report: dict[str, Any]) -> str:
    cfg, runs = report["config"], report["runs"]
    lines = _header(
        "Навантажувальний тест", report["label"], report["version"], report["environment"]
    )
    seed_cfg = cfg["seed"]
    weights = ", ".join(f"`{k}` {v}" for k, v in cfg["weights"].items())
    lines += [
        f"- **Сценарій:** {cfg['workers']} воркерів (`httpx` + `asyncio`), "
        f"{cfg['runs']} прогони × {cfg['seconds']} с (+{cfg['warmup_s']} с прогріву, не "
        "враховується); кожен прогін — свіжа копія seed-БД і новий процес сервера.",
        f"- **Мікс (ваги):** {weights}.",
        f"- **Дані:** {seed_cfg['actors']} акторів × {seed_cfg['accounts_per_actor']} рахунки × "
        f"{seed_cfg['categories_per_actor']} категорій, {seed_cfg['transactions']} транзакцій, "
        "бюджет на кожну категорію × 12 міс., індекси створені (`fintrack.ops indexes`).",
        "- **CPU** — CPU-час процесу сервера (user+sys) / wall-час вікна, % від одного ядра; "
        "**RSS** — resident set size (working set на Windows); **стеля RPS** = 1000 / CPU-мс "
        "на запит — скільки запитів/с витягне один процес Python при 100% ядра (GIL).",
        "",
        "## Прогони",
        "",
        "| # | Запитів | RPS | Помилки | p50, мс | p95, мс | p99, мс | max, мс | CPU, % ядра "
        "| CPU-мс / запит | стеля RPS (1 ядро) | RSS max, МБ | SQLite busy-ретраї |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        lat, srv = r["latency_ms"], r["server"]
        cpu_per_req = 1000 * srv["cpu_s"] / max(r["requests"], 1)
        lines.append(
            f"| {r['run']} | {r['requests']} | {r['rps']} | {r['error_rate_pct']}% | {lat['p50']} "
            f"| {lat['p95']} | {lat['p99']} | {lat['max']} | {srv['cpu_pct_of_one_core']} "
            f"| {cpu_per_req:.2f} | {1000 / max(cpu_per_req, 1e-9):.0f} | {srv['rss_mb_max']} "
            f"| {r['storage_events'].get('busy_retries', 0)} |"
        )
    lines += [
        "",
        "## Розкид між прогонами",
        "",
        "| Метрика | min | медіана | max | розкид (max−min)/медіана |",
        "|---|---|---|---|---|",
    ]
    for name, s in report["aggregate"].items():
        lines.append(f"| {name} | {s['min']} | {s['median']} | {s['max']} | {s['spread_pct']}% |")
    lines += [
        "",
        "## За ендпоінтами (прогін із медіанним p95)",
        "",
        "| Ендпоінт | Запитів | Помилки | p50, мс | p95, мс | p99, мс | max, мс |",
        "|---|---|---|---|---|---|---|",
    ]
    median_run = sorted(runs, key=lambda r: r["latency_ms"]["p95"])[len(runs) // 2]
    for endpoint, e in median_run["by_endpoint"].items():
        lines.append(
            f"| `{endpoint}` | {e['count']} | {e['errors']} | {e['p50']} | {e['p95']} "
            f"| {e['p99']} | {e['max']} |"
        )
    lines += [
        "",
        "## Unit of work SQLite: з'єднання, очікування write-lock, утримання lock",
        "",
        "Заміряно в процесі сервера обгорткою над `SqliteUnitOfWork` (код застосунку не змінено):",
        "`connect` — відкриття з'єднання + PRAGMA; `begin_wait` — `BEGIN IMMEDIATE` (очікування",
        "write-lock SQLite, включно з busy-ретраями); `held` — від BEGIN до COMMIT (вікно, яке",
        "блокує решту запитів). Частка — сума `begin_wait` / сума клієнтських латентностей.",
        "",
        "| # | UoW | connect p50/p95, мс | begin_wait p50/p95/p99/max, мс | begin_wait Σ, с "
        "| частка латентності | held p50/p95/p99, мс | begin_wait p95 читання / запис "
        "(UoW), мс |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        u = r["unit_of_work"]
        c, b, h = u["connect"], u["begin_wait"], u["held"]
        lines.append(
            f"| {r['run']} | {b['count']} | {c['p50']}/{c['p95']} "
            f"| {b['p50']}/{b['p95']}/{b['p99']}/{b['max']} | {b['total_s']} "
            f"| {u['begin_wait_share_of_latency_pct']}% | {h['p50']}/{h['p95']}/{h['p99']} "
            f"| {_split(u)} |"
        )
    lines += ["", "## Події сховища (з логу сервера, у вікні виміру)", ""]
    for r in runs:
        events = ", ".join(f"`{k}`={v}" for k, v in r["storage_events"].items()) or "немає"
        codes = ", ".join(f"`{k}`={v}" for k, v in r["status_counts"].items())
        lines.append(f"- прогін {r['run']}: {events}; HTTP-статуси: {codes}")
    staging = report.get("staging")
    if staging:
        lines += ["", "## Контроль staging (лише читання)", ""]
        if "error" in staging:
            lines.append(f"- `{staging['url']}`: помилка — {staging['error']}")
        else:
            acc = staging["get_accounts_ms"]
            lines += [
                f"- `{staging['url']}`: `/health` = {staging['health']} "
                f"(перший запит {staging['first_request_ms']} мс, може включати cold start)",
                f"- `/version`: `{json.dumps(staging['version'])}`",
                f"- {staging['get_accounts_requests']}× послідовний `GET /accounts`: "
                f"p50 {acc['p50']} мс, max {acc['max']} мс (мережа + shared CPU; не базова лінія)",
            ]
    return "\n".join(lines) + "\n"


# --- profile ---------------------------------------------------------------------------------
def _parts(path: str) -> list[str]:
    return path.replace("\\", "/").split("/")


def _is_sqlite_exec(path: str, name: str) -> bool:
    return "sqlite3.Cursor" in name or (
        "sqlite3.Connection" in name
        and any(word in name for word in ("execute", "commit", "rollback"))
    )


# Categories of the "where does the time go" table (they may overlap: fintrack/logs.py is both
# logging and fintrack code), matched on cProfile's (file, function name).
_BUCKETS: list[tuple[str, Callable[[str, str], bool]]] = [
    ("SQLite execute/fetch/commit (CPU у C-коді SQLite)", _is_sqlite_exec),
    (
        "SQLite connect/close",
        lambda f, n: "_sqlite3.connect" in n or ("close" in n and "sqlite3.Connection" in n),
    ),
    ("time.sleep (бекоф ретраїв)", lambda f, n: "time.sleep" in n),
    (
        "Логування (logging + fintrack/logs.py)",
        lambda f, n: "logging" in _parts(f) or f.replace("\\", "/").endswith("fintrack/logs.py"),
    ),
    ("JSON (json.dumps/loads)", lambda f, n: "json" in _parts(f)[-2:-1]),
    ("Pydantic (валідація/серіалізація)", lambda f, n: "pydantic" in _parts(f)),
    (
        "Фреймворк і I/O (fastapi, starlette, anyio, uvicorn, h11, asyncio, сокети)",
        lambda f, n: (
            bool({"fastapi", "starlette", "anyio", "uvicorn", "h11", "asyncio"} & set(_parts(f)))
            or "socket" in n
            or "_overlapped" in n
        ),
    ),
    ("fintrack (власний Python-код)", lambda f, n: "fintrack" in _parts(f)),
]


_IDLE = ("acquire' of '_thread", "GetQueuedCompletionStatus", "select.epoll", "select.select")


def _is_idle(name: str) -> bool:
    """Waiting for work: idle pool threads and the event loop polling sockets."""
    return any(marker in name for marker in _IDLE)


def _func_name(func: tuple[str, int, str]) -> str:
    path, line, name = func
    if path == "~":
        return name
    short = path.replace("\\", "/")
    for marker in ("/site-packages/", "/src/", "/Lib/", "/lib/python"):
        if marker in short:
            short = short.split(marker, 1)[1]
            break
    return f"{short}:{line}({name})"


def profile_markdown(
    stats: pstats.Stats,
    *,
    label: str,
    version: dict[str, Any],
    env: dict[str, Any],
    run: dict[str, Any],
    pyspy: str,
    top: int = 25,
) -> str:
    raw: dict[tuple[str, int, str], tuple[int, int, float, float, Any]] = stats.stats  # type: ignore[attr-defined]
    entries = [
        (func, cc, nc, tt, ct) for func, (cc, nc, tt, ct, _) in raw.items() if not _is_idle(func[2])
    ]
    idle = sum(tt for func, (_, _, tt, _, _) in raw.items() if _is_idle(func[2]))
    total_tt = sum(tt for _, _, _, tt, _ in entries)
    lat, srv = run["latency_ms"], run["server"]
    lines = _header("Профіль (cProfile)", label, version, env)
    lines += [
        f"- **Навантаження під профайлером:** той самий мікс, {run['requests']} запитів, "
        f"{run['rps']} RPS, p50/p95/p99 = {lat['p50']}/{lat['p95']}/{lat['p99']} мс "
        f"(cProfile уповільнює код — ці цифри не порівнюються з `make load`).",
        f"- **CPU сервера у вікні:** {srv['cpu_pct_of_one_core']}% одного ядра "
        f"({srv['cpu_s']} с CPU за {srv['wall_s']} с).",
        "- cProfile у Python 3.12 працює через `sys.monitoring` і бачить усі потоки (пул "
        "воркерів anyio), але стек профайлера один на процес, а події потоків серіалізує GIL. "
        f"Тому сума `tottime` ({total_tt:.2f} с) ≈ CPU-часу процесу ({srv['cpu_s']} с): профіль "
        "показує, **куди йде CPU (утримання GIL)**, а не очікування — потік, що спить у "
        "busy-handler SQLite, сюди не потрапляє. Очікування write-lock заміряне окремо "
        "(таймінги unit of work у звіті `make load`). `cumtime` через переплетення потоків "
        "завищений і використовується лише як орієнтир.",
        f"- Простій (потоки пулу чекають задач, event loop чекає сокети) — {idle:.1f} с, "
        "виключено з таблиць.",
        f"- **py-spy:** {pyspy}",
        "",
        "## Куди йде CPU (сума `tottime` по потоках)",
        "",
        "| Категорія | tottime, с | частка |",
        "|---|---|---|",
    ]
    for title, match in _BUCKETS:
        tt = sum(t for func, _, _, t, _ in entries if match(func[0], func[2]))
        lines.append(f"| {title} | {tt:.2f} | {100 * tt / max(total_tt, 1e-9):.1f}% |")
    lines += [f"| **Усього (без простою пулу)** | {total_tt:.2f} | 100% |", ""]
    for title, key, only_ours in (
        (f"Топ-{top} за `tottime` (власний час функції)", 3, False),
        (f"Топ-{top} функцій `fintrack` за `cumtime`", 4, True),
    ):
        lines += [
            f"## {title}",
            "",
            "| # | Функція | Викликів | tottime, с | cumtime, с | cumtime / виклик, мс |",
            "|---|---|---|---|---|---|",
        ]
        chosen = [e for e in entries if not only_ours or "fintrack" in e[0][0].replace("\\", "/")]
        chosen.sort(key=lambda e: e[key], reverse=True)
        for i, (func, _, nc, tt, ct) in enumerate(chosen[:top], start=1):
            lines.append(
                f"| {i} | `{_func_name(func)}` | {nc} | {tt:.3f} | {ct:.3f} "
                f"| {1000 * ct / max(nc, 1):.3f} |"
            )
        lines.append("")
    return "\n".join(lines)


def profile(args: argparse.Namespace) -> int:
    seed_config = SeedConfig(transactions=args.transactions)
    seed_db = seed(seed_config)
    env = environment()
    workdir = PERF_DIR / "profile"
    prof = workdir / "server.prof"
    prof.unlink(missing_ok=True)
    server = LiveServer(
        workdir, fresh_copy(seed_db, workdir / "fintrack.db"), profile=prof, instrument=False
    )
    server.start()
    pyspy_note = "не знайдено в системі (`py-spy` не встановлено) — лише cProfile."
    pyspy_proc: subprocess.Popen[bytes] | None = None
    stamp = _stamp()
    out = REPORTS / "profile"
    out.mkdir(parents=True, exist_ok=True)
    pyspy = shutil.which("py-spy")
    try:
        version = read_version(server.base_url)
        if pyspy and server.process is not None:
            svg = out / f"{args.label}-{stamp}-flame.svg"
            pyspy_proc = subprocess.Popen(
                [
                    *(pyspy, "record", "--pid", str(server.process.pid), "--threads", "--idle"),
                    *("--duration", str(int(args.seconds + args.warmup)), "-o", str(svg)),
                ]
            )
            pyspy_note = f"flamegraph `{svg.relative_to(ROOT).as_posix()}`."
        samples, t0, t1 = asyncio.run(
            drive(
                server.base_url,
                workers=args.workers,
                seconds=args.seconds,
                warmup=args.warmup,
                weights=DEFAULT_WEIGHTS,
                run_id="profile",
                seed_config=seed_config,
            )
        )
    finally:
        if pyspy_proc is not None:
            pyspy_proc.wait(timeout=120)
        server.stop()
    run = summarize(samples, t0, t1)
    run["server"] = server_usage(server.metrics, t0, t1)
    stats = pstats.Stats(str(prof))
    text = profile_markdown(
        stats, label=args.label, version=version, env=env, run=run, pyspy=pyspy_note
    )
    path = out / f"{args.label}-{stamp}.md"
    path.write_text(text, "utf-8")
    print(f"report: {path}  (raw profile: {prof})")
    return 0


# --- db --------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Statement:
    scenario: str
    op: str
    sql: str
    params: tuple[Any, ...]
    rows: int


@contextlib.contextmanager
def record_statements(scenario: list[str], into: list[Statement]) -> Iterator[None]:
    """Record every statement the storage layer runs (op label, SQL, params, rows)."""
    from fintrack.storage import sqlite as storage

    original = storage._Session.run

    def run(
        self: storage._Session, op: str, sql: str, params: Sequence[Any] = ()
    ) -> list[sqlite3.Row]:
        rows = original(self, op, sql, params)
        into.append(Statement(scenario[0], op, sql, tuple(params), len(rows)))
        return rows

    storage._Session.run = run  # type: ignore[method-assign]
    try:
        yield
    finally:
        storage._Session.run = original  # type: ignore[method-assign]


def capture(db_path: Path) -> list[Statement]:
    """Run each HTTP scenario's domain call once and capture its SQL."""
    from fintrack.domain.services import (
        AccountService,
        BudgetService,
        CategoryService,
        NewTransaction,
        TransactionService,
    )
    from fintrack.main import build_database

    db = build_database(str(db_path))
    actor = actor_name(0)
    uow = db.unit_of_work
    accounts = AccountService(uow, actor).list_all()
    categories = CategoryService(uow, actor).list_all()
    tx = TransactionService(uow, actor)
    command = NewTransaction(accounts[0].id, categories[0].id, Decimal("12.34"), date(2026, 6, 15))
    scenarios: list[tuple[str, Callable[[], object]]] = [
        ("GET /accounts", AccountService(uow, actor).list_all),
        ("GET /categories", CategoryService(uow, actor).list_all),
        ("GET /transactions?month=2026-06", lambda: tx.list_all(month="2026-06")),
        ("GET /transactions (без фільтрів)", tx.list_all),
        (
            "GET /transactions?category_id&month",
            lambda: tx.list_all(category_id=categories[0].id, month="2026-06"),
        ),
        ("GET /budgets?month=2026-06", lambda: BudgetService(uow, actor).list_all("2026-06")),
        (
            "GET /budgets/{id}/2026-06/status",
            lambda: BudgetService(uow, actor).status(categories[0].id, "2026-06"),
        ),
        ("POST /transactions", lambda: tx.create(command, "perf-db-report")),
    ]
    statements: list[Statement] = []
    current = [""]
    with record_statements(current, statements):
        for name, call in scenarios:
            current[0] = name
            call()
        current[0] = "POST /transactions (ідемпотентний повтор)"
        created = tx.create(command, "perf-db-report")  # the stored result is returned
        current[0] = "DELETE /transactions/{id}"
        tx.delete(created.transaction.id)
    return statements


def _query_cost(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> tuple[int, float]:
    """SQLite VM steps (progress-handler ticks, a row-work proxy) and median time, ms."""
    steps = [0]

    def tick() -> int:
        steps[0] += 1
        return 0

    conn.set_progress_handler(tick, 1)
    conn.execute(sql, params).fetchall()
    conn.set_progress_handler(None, 1)
    timings = []
    for _ in range(15):
        started = time.perf_counter()
        conn.execute(sql, params).fetchall()
        timings.append((time.perf_counter() - started) * 1000)
    return steps[0], statistics.median(timings)


def _plan(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> str:
    rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
    return "<br>".join(str(row[3]) for row in rows) or "—"


def db_report(args: argparse.Namespace) -> int:
    seed_config = SeedConfig(transactions=args.transactions)
    seed_db = seed(seed_config)
    workdir = PERF_DIR / "db"
    indexed = fresh_copy(seed_db, workdir / "indexed.db")
    bare = fresh_copy(seed_db, workdir / "no-indexes.db")
    conn_bare = sqlite3.connect(bare)
    for (name,) in conn_bare.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"
    ).fetchall():
        conn_bare.execute(f'DROP INDEX "{name}"')
    conn_bare.commit()

    statements = capture(indexed)
    conn = sqlite3.connect(indexed)
    tables = ["account", "category", "transaction", "budget", "idempotency_key"]
    counts = {t: conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables}
    indexes = conn.execute(
        "SELECT name, tbl_name, coalesce(sql, '(автоіндекс UNIQUE/PRIMARY KEY)') "
        "FROM sqlite_master WHERE type = 'index' ORDER BY tbl_name, name"
    ).fetchall()

    env = environment()
    lines = _header(
        "Аналіз БД", args.label, {"sha": env["git_head"], "version": "(без сервера)"}, env
    )
    lines[2] = f"- **SHA (`git rev-parse HEAD`, сервер не потрібен):** `{env['git_head']}`" + (
        " (є незакомічені зміни!)" if env["git_dirty"] else ""
    )
    lines += [
        "- Метод: доменні сервіси викликаються проти копії seed-БД; кожен SQL-оператор, "
        "який виконує шар `storage`, перехоплюється (op, SQL, параметри, кількість рядків) і "
        "аналізується `EXPLAIN QUERY PLAN` з тими самими параметрами на двох копіях: з "
        "індексами (`fintrack.ops indexes`) і без них (стан одразу після деплою).",
        "- **VM-кроки** — тики `set_progress_handler(…, 1)`, пропорційні обробленим рядкам "
        "(проксі для «rows examined», якого `sqlite3` не віддає); час — медіана 15 повторів, "
        "тепла сторінкова кеш-пам'ять, без конкуренції.",
        "",
        "## Таблиці",
        "",
        "| Таблиця | Рядків |",
        "|---|---|",
        *[f"| `{t}` | {n} |" for t, n in counts.items()],
        "",
        "## Індекси",
        "",
        "| Індекс | Таблиця | Визначення |",
        "|---|---|---|",
        *[f"| `{n}` | `{t}` | `{s}` |" for n, t, s in indexes],
        "",
        "## SQL за сценаріями",
        "",
    ]
    by_scenario: dict[str, list[Statement]] = {}
    for st in statements:
        by_scenario.setdefault(st.scenario, []).append(st)
    for scenario, items in by_scenario.items():
        lines += [
            f"### `{scenario}` — {len(items)} SQL-операторів в одній транзакції",
            "",
            "| op | Рядків | План (з індексами) | VM-кроки | мс | План (без індексів) "
            "| VM-кроки | мс |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for st in items:
            if not st.sql.lstrip().upper().startswith("SELECT"):
                lines.append(f"| `{st.op}` | {st.rows} | — | | | — | | |")
                continue
            cost_i = _query_cost(conn, st.sql, st.params)
            cost_b = _query_cost(conn_bare, st.sql, st.params)
            lines.append(
                f"| `{st.op}` | {st.rows} | {_plan(conn, st.sql, st.params)} | {cost_i[0]} "
                f"| {cost_i[1]:.3f} | {_plan(conn_bare, st.sql, st.params)} | {cost_b[0]} "
                f"| {cost_b[1]:.3f} |"
            )
        lines.append("")
    sql_texts = {st.op: st.sql for st in statements if st.sql.lstrip().upper().startswith("SELECT")}
    lines += ["## Тексти запитів", ""]
    lines += [f"- `{op}`: `{sql}`" for op, sql in sql_texts.items()]
    conn.close()
    conn_bare.close()
    out = REPORTS / "db"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{args.label}-{_stamp()}.md"
    path.write_text("\n".join(lines) + "\n", "utf-8")
    print(f"report: {path}")
    return 0


# --- CLI -------------------------------------------------------------------------------------
def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python scripts/perf.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--label", default="run", help="report name prefix (baseline, after…)")
    common.add_argument("--transactions", type=int, default=DEFAULT_TRANSACTIONS)

    driven = argparse.ArgumentParser(add_help=False, parents=[common])
    driven.add_argument("--workers", type=int, default=20)
    driven.add_argument("--warmup", type=float, default=5.0)

    p_seed = sub.add_parser("seed", parents=[common], help="(re)create the seed DB")
    p_seed.add_argument("--force", action="store_true")

    p_serve = sub.add_parser("serve", help="internal: the measured server process")
    p_serve.add_argument("--db", required=True)
    p_serve.add_argument("--port", type=int, required=True)
    p_serve.add_argument("--metrics", required=True)
    p_serve.add_argument("--stop-file", required=True)
    p_serve.add_argument("--profile")
    p_serve.add_argument("--uow-timings")

    p_load = sub.add_parser("load", parents=[driven], help="load test, N runs")
    p_load.add_argument("--runs", type=int, default=3)
    p_load.add_argument("--seconds", type=float, default=30.0)
    p_load.add_argument("--staging", help="read-only control of a live staging URL")

    p_profile = sub.add_parser("profile", parents=[driven], help="cProfile under load")
    p_profile.add_argument("--seconds", type=float, default=20.0)

    sub.add_parser("db", parents=[common], help="EXPLAIN QUERY PLAN report")

    args = parser.parse_args(argv)
    if args.command == "seed":
        print(seed(SeedConfig(transactions=args.transactions), force=args.force))
        return 0
    handlers: dict[str, Callable[[argparse.Namespace], int]] = {
        "serve": serve,
        "load": load,
        "profile": profile,
        "db": db_report,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
