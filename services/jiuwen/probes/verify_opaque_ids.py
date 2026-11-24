import asyncio
import importlib.util
import json
import os
import unittest
from types import SimpleNamespace

from openjiuwen_codesearch.algorithm.search_tools import memory_tools as patched


class Memory:
    def __init__(self):
        self.saved = {
            802857070954419454: [(1, 3)],
            9007199254740993: [(1, 1)],
            9007199254740992: [(1, 1)],
        }
        self.cache = {key: key for key in self.saved}

    def add_ranges(self, snippet, ranges):
        self.saved[snippet] = ranges

    def delete(self, ids):
        for item in ids:
            del self.saved[item]
        return len(ids)


def env():
    return SimpleNamespace(
        working_memory=Memory(),
        memory=Memory(),
        search_topk=5,
        turn=1,
        config=SimpleNamespace(agent=SimpleNamespace(max_turns=3)),
    )


class IdTests(unittest.TestCase):
    def test_original_false_submit(self):
        spec = importlib.util.spec_from_file_location(
            "original", os.environ["PP_ORIGINAL_MEMORY_TOOLS"]
        )
        old = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old)
        e = env()
        out = asyncio.run(old.execute_submit(e, {"snippet_ids": [802857070954419500]}))
        self.assertEqual(out.submitted_ids, [802857070954419500])
        self.assertNotIn(out.submitted_ids[0], e.working_memory.saved)

    def test_exact_and_invalid(self):
        for fn in (patched.execute_submit, patched.execute_delete):
            for value in (
                [802857070954419454],
                ["802857070954419500"],
                ["9007199254740994"],
                [],
            ):
                e = env()
                before = dict(e.working_memory.saved)
                outcome = asyncio.run(
                    fn(e, {"snippet_ids": value, "reasoning": "test"})
                )
                self.assertIsNone(outcome.submitted_ids)
                self.assertEqual(
                    json.loads(outcome.message)["error"], "invalid_snippet_ids"
                )
                self.assertEqual(before, e.working_memory.saved)
        for value in ("802857070954419454", "9007199254740992", "9007199254740993"):
            e = env()
            out = asyncio.run(patched.execute_submit(e, {"snippet_ids": [value]}))
            self.assertEqual(out.submitted_ids, [int(value)])
            e = env()
            asyncio.run(
                patched.execute_delete(e, {"snippet_ids": [value], "reasoning": "test"})
            )
            self.assertNotIn(int(value), e.working_memory.saved)


if __name__ == "__main__":
    unittest.main()
