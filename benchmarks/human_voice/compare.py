"""Paired real-model calls. Inference reads frozen inputs only, and records every failure."""

import argparse
import asyncio
import hashlib
import importlib.util
import json
import random
from pathlib import Path

import httpx


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


async def run(args):
    file = args.engine_repo / "benchmarks/turn_policy/replay.py"
    spec = importlib.util.spec_from_file_location("turn_replay", file)
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    jobs = []
    for case in rows(args.inputs):
        for stage, packet in case["stages"].items():
            for arm in args.arms:
                jobs.append((case["id"], stage, packet, arm))
    if args.retry_transient:
        pending = {
            (r["id"], r["stage"], r["arm"])
            for r in rows(args.retry_transient)
            if r.get("status") in {429, 502, 503, 504}
            or r.get("failure") in {"ConnectError", "ReadTimeout"}
        }
        jobs = [j for j in jobs if (j[0], j[1], j[3]) in pending]
    random.Random(391).shuffle(jobs)
    limit = asyncio.Semaphore(args.concurrency)
    native = asyncio.Semaphore(2)
    async with httpx.AsyncClient(timeout=155, trust_env=False) as client:

        async def one(uid, stage, packet, arm):
            async with limit:
                t = asyncio.get_running_loop().time()
                record = {
                    "id": uid,
                    "stage": stage,
                    "arm": arm,
                    "input_sha": hashlib.sha256(
                        json.dumps(packet, ensure_ascii=False, sort_keys=True).encode()
                    ).hexdigest(),
                }
                try:
                    if arm == "workflow":
                        async with native:
                            res = await engine.infer(
                                client, arm, stage, {"id": uid}, packet, args.endpoint
                            )
                    else:
                        res = await engine.infer(
                            client, arm, stage, {"id": uid}, packet, args.endpoint
                        )
                    record["result"] = res
                except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
                    record["failure"] = type(e).__name__
                    if isinstance(e, httpx.HTTPStatusError):
                        record["status"] = e.response.status_code
                    if hasattr(e, "provider_usage"):
                        record["error_usage"] = e.provider_usage
                record["ms"] = round(1000 * (asyncio.get_running_loop().time() - t))
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
                out.flush()

        with args.output.open("x", encoding="utf8") as out:
            await asyncio.gather(*(one(*job) for job in jobs))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("inputs", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument(
        "--engine-repo", type=Path, default=Path(__file__).resolve().parents[2]
    )
    p.add_argument(
        "--arms",
        nargs="+",
        required=True,
        choices=["workflow", "factored", "direct", "short"],
    )
    p.add_argument("--endpoint", default="http://127.0.0.1:18761")
    p.add_argument("--concurrency", type=int, default=3)
    p.add_argument(
        "--retry-transient",
        type=Path,
        help="Replay only transport failures; preserve first attempts",
    )
    asyncio.run(run(p.parse_args()))
