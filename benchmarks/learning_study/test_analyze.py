"""仅合成数据，验证统计口径；不代表真人表现。"""
import unittest

from analyze import analyze


def person(n, selected="yes"):
    return {"participant_id": f"P{n:03}", "consent": "yes", "selected": selected,
            "gap_created": "2026-12-30 23:59" if selected == "yes" else ""}


def event(n, seq=1, **changes):
    row = {"participant_id": f"P{n:03}", "seq": str(seq), "at": "2026-12-31 00:01",
           "phase": "transfer", "stage": "1", "hint": "no", "exposed_item": "no", "result": "correct"}
    return {**row, **changes}


class StudyTests(unittest.TestCase):
    def test_first_only_missing_early_help_and_prior_exposure(self):
        people = [person(n) for n in range(1, 8)] + [person(8, "no")]
        rows = [event(1), event(1, 2, result="incorrect"),
                event(2, at="2026-12-30 23:59"), event(3, hint="yes"),
                event(4, result="incomplete"), event(5, phase="practice", exposed_item="yes"),
                event(5, 2), event(6, result="incorrect")]
        c = analyze(people, rows)
        self.assertEqual((c["同意且选定错位"], c["未开始首次正式迁移"]), (7, 1))
        self.assertEqual((c["独立且可判定"], c["独立正确"], c["独立错误"]), (2, 1, 1))
        self.assertEqual((c["提前正式尝试"], c["使用或不确定提示"], c["题目已暴露或不确定"], c["未完成或结果未知"]), (1, 1, 1, 1))
        self.assertEqual((c["首次阶段重复正式事件"], c["练习事件"]), (1, 1))

    def test_unknown_and_first_incomplete_not_replaced(self):
        c = analyze([person(1), person(2)], [event(1, result="incomplete"), event(1, 2), event(2, hint="unknown")])
        self.assertEqual(c["独立且可判定"], 0)
        self.assertEqual(c["首次阶段重复正式事件"], 1)

    def test_invalid_sequence_and_unconsented_events_rejected(self):
        with self.assertRaises(ValueError):
            analyze([person(1)], [event(1, 2)])
        with self.assertRaises(ValueError):
            analyze([person(1, "no")], [event(1)])
        with self.assertRaises(ValueError):
            analyze([person(1), person(1)], [])
        with self.assertRaises(ValueError):
            analyze([person(1)], [event(1, at="2026-12-30 22:00")])


if __name__ == "__main__":
    unittest.main()
