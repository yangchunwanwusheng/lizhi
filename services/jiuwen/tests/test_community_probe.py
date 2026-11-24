import asyncio
import multiprocessing
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from community_probe import (
    cancel_in_flight,
    run_bounded,
    verify_citation,
    verify_forced_failure,
    verify_search,
)


def blocked_probe(ready):
    """模拟取消后仍在运行的 SDK 工作线程。"""

    def block():
        ready.set()
        time.sleep(60)

    async def work():
        await asyncio.to_thread(block)

    asyncio.run(work())


class ProbeTests(unittest.TestCase):
    def test_deadline_terminates_blocked_child(self):
        context = multiprocessing.get_context("spawn")
        ready = context.Event()
        process = context.Process(target=blocked_probe, args=(ready,))
        code = run_bounded(process, 2)
        self.assertTrue(ready.is_set())
        self.assertNotEqual(code, 0)
        self.assertIsNotNone(code)
        self.assertFalse(process.is_alive())
        self.assertNotIn(process, multiprocessing.active_children())

    def test_citation_rejects_missing_wrong_path_and_lines(self):
        hit = SimpleNamespace(file_path="invoice.py", start_line=1, end_line=3)
        for value in (
            None,
            {},
            {"path": "other.py", "start": 1, "end": 3},
            {"path": "invoice.py", "start": 2, "end": 3},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                verify_citation(value, hit)
        verify_citation({"path": "invoice.py", "start": 1, "end": 3}, hit)

    def test_search_failure_and_partial(self):
        for args in [
            ("llm_error", "failed", [1], 1),
            ("submitted", "", [1], 0),
            ("submitted", "", [], 1),
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                verify_search(*args)
        self.assertEqual(verify_search("max_turns", "", [1], 1), "partial")
        self.assertEqual(verify_search("submitted", "", [1], 1), "success")

    def test_timeout_requires_sdk_error_and_timeout_status(self):
        class SDKError(Exception):
            def __init__(self, status):
                self.status = status

        timeout = object()
        self.assertEqual(
            verify_forced_failure(SDKError(timeout), SDKError, timeout),
            "failed_as_expected",
        )
        for exc in (
            PermissionError("401"),
            ConnectionError("network"),
            SDKError("llm_error"),
        ):
            with self.subTest(exc=exc), self.assertRaises(ValueError):
                verify_forced_failure(exc, SDKError, timeout)


class NegativeEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_requires_in_flight_and_propagation(self):
        for mode in ("early", "swallow", "error"):
            started = asyncio.Event()

            async def search(mode=mode, started=started):
                if mode == "early":
                    return "finished"
                started.set()
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    if mode == "swallow":
                        return "swallowed"
                    raise ConnectionError("network")

            with (
                self.subTest(mode=mode),
                self.assertRaises((ValueError, TimeoutError, ConnectionError)),
            ):
                await cancel_in_flight(search(), started, started.is_set, 0.05)

    async def test_cancel_observed_in_flight(self):
        started = asyncio.Event()

        async def search():
            started.set()
            await asyncio.sleep(60)

        self.assertEqual(
            await cancel_in_flight(search(), started, lambda: True, 0.1),
            "failed_as_expected",
        )


if __name__ == "__main__":
    unittest.main()
