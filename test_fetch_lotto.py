import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import fetch_lotto as f

KST = f.KST
RND = 1254  # 2026-12-12 (토)
SAT_2050 = datetime(2026, 12, 12, 20, 50, tzinfo=KST)


def smok(rnd, nums, bonus):
    return json.dumps({"draw_no": rnd, "numbers": nums, "bonus_no": bonus})


def page(rnd, nums, bonus):
    return f"<div>{rnd}회 당첨결과</div><ul>" + "".join(f"<li>{n}</li>" for n in nums) + f"</ul><b>보너스 {bonus}</b>"


GOOD = ([24, 33, 36, 39, 41, 43], 23)
BAD = ([1, 2, 3, 4, 5, 6], 7)


def make_fetch(answers):
    """answers: 이름 일부 -> 응답 글자 또는 Exception"""
    def fetch(url):
        for key, val in answers.items():
            if key in url:
                if isinstance(val, Exception):
                    raise val
                return val
        raise OSError("없는 주소")
    return fetch


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()) / "lotto.json"
        self.tmp.write_text(json.dumps({"draws": [{"round": 1253, "numbers": [1, 2, 3, 4, 5, 6], "bonus": 7}]}))
        self.logs = []

    def run_it(self, answers, now=SAT_2050):
        code = f.run(now, self.tmp, make_fetch(answers), log=self.logs.append)
        return code, json.loads(self.tmp.read_text())

    def test_expected_round(self):
        self.assertEqual(f.expected_round(SAT_2050)[0], 1254)
        self.assertEqual(f.expected_round(datetime(2026, 12, 12, 20, 0, tzinfo=KST))[0], 1253)  # 추첨 전
        self.assertEqual(f.expected_round(datetime(2026, 12, 14, 9, 0, tzinfo=KST))[0], 1254)   # 월요일

    def test_two_groups_agree(self):
        n, b = GOOD
        code, data = self.run_it({"1254.json": smok(RND, n, b), "pyony": page(RND, n, b)})
        self.assertEqual(code, 0)
        self.assertEqual(data["draws"][-1]["round"], 1254)
        self.assertEqual(data["draws"][-1]["numbers"], n)
        self.assertEqual(data["draws"][-1]["status"], "확인 중")

    def test_same_group_twice_is_not_enough(self):
        n, b = GOOD
        code, data = self.run_it({"1254.json": smok(RND, n, b), "latest.json": smok(RND, n, b)})
        self.assertEqual(code, 0)
        self.assertEqual(len(data["draws"]), 1)  # 저장 안 됨

    def test_one_wrong_source_is_ignored(self):  # 12/12 네이버 사례
        n, b = GOOD
        wrong, wb = BAD
        code, data = self.run_it({
            "1254.json": smok(RND, n, b), "pyony": page(RND, n, b),
            "search.naver": page(RND, wrong, wb), "search.daum": page(RND, n, b)})
        self.assertEqual(code, 0)
        self.assertEqual(data["draws"][-1]["numbers"], n)

    def test_invalid_numbers_rejected(self):
        dup = ([5, 5, 6, 7, 8, 9], 10)
        n, b = dup
        code, data = self.run_it({"1254.json": smok(RND, n, b), "pyony": page(RND, n, b)})
        self.assertEqual(len(data["draws"]), 1)

    def test_conflict_fails(self):
        n, b = GOOD
        w, wb = BAD
        code, _ = self.run_it({
            "1254.json": smok(RND, n, b), "pyony": page(RND, n, b),
            "search.daum": page(RND, w, wb), "search.naver": page(RND, w, wb)})
        self.assertEqual(code, 1)

    def test_wait_then_give_up(self):
        code, _ = self.run_it({})
        self.assertEqual(code, 0)  # 20:50엔 기다림
        late = datetime(2026, 12, 12, 23, 5, tzinfo=KST)
        code, _ = self.run_it({}, now=late)
        self.assertEqual(code, 1)  # 23시 넘으면 실패 알림

    def test_source_failure_skipped(self):
        n, b = GOOD
        code, data = self.run_it({
            "1254.json": smok(RND, n, b), "pyony": TimeoutError(), "search.daum": page(RND, n, b)})
        self.assertEqual(code, 0)
        self.assertEqual(data["draws"][-1]["round"], 1254)

    def test_not_saturday_and_already_have(self):
        mon = datetime(2026, 12, 14, 10, 0, tzinfo=KST)
        code, data = self.run_it({}, now=mon)
        self.assertEqual((code, len(data["draws"])), (0, 1))

    def test_gap_in_rounds_fails(self):
        self.tmp.write_text(json.dumps({"draws": [{"round": 1250, "numbers": [1, 2, 3, 4, 5, 6], "bonus": 7}]}))
        code, _ = self.run_it({})
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
