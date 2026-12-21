#!/usr/bin/env python3
"""새 로또 회차를 여러 곳에서 읽어, 서로 다른 두 곳 이상이 같을 때만 lotto.json에 넣는다.

종료 코드
  0 : 할 일 없음 / 아직 일치 안 함(다음 실행에서 다시 시도) / 새 회차 저장 성공
  1 : 실패 (GitHub가 실패 이메일을 보냄)

규칙
  토요일 밤  : 서로 다른 두 곳 이상이 같을 때만 넣는다. 아니면 기다린다.
  일요일 이후: 두 곳이 안 맞아도 믿는 곳(smok95) 값을 올린다. 못 읽으면 실패.
"""
import argparse
import html
import json
import re
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, date
from pathlib import Path
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
FIRST_DRAW_DATE = date(2002, 12, 7)  # 1회 추첨일
START_AFTER = (20, 37)               # 토요일 20:37 이후부터 확인
GIVE_UP_AFTER = (23, 0)              # 이 시각이 지나도 못 얻으면 실패 처리
MIN_GROUPS = 2                       # 서로 다른 출처 묶음 최소 개수
DATA_FILE = Path(__file__).with_name("lotto.json")


# ---------- 시간 / 회차 ----------
def expected_round(now):
    """now(KST) 기준, 이미 추첨이 끝났어야 하는 가장 최근 회차."""
    d = now.date()
    # 가장 최근 토요일(오늘 포함) 찾기
    days_back = (d.weekday() - 5) % 7
    sat = d - timedelta(days=days_back)
    if days_back == 0 and (now.hour, now.minute) < START_AFTER:
        sat -= timedelta(days=7)
    return 1 + (sat - FIRST_DRAW_DATE).days // 7, sat


# ---------- 검증 ----------
def valid(numbers, bonus):
    if len(numbers) != 6 or len(set(numbers)) != 6:
        return False
    if not all(isinstance(n, int) and 1 <= n <= 45 for n in numbers):
        return False
    return isinstance(bonus, int) and 1 <= bonus <= 45 and bonus not in numbers


# ---------- 출처 ----------
def http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 lotto-updater"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read().decode("utf-8", "replace")


def parse_smok95(text, rnd):
    d = json.loads(text)
    if int(d.get("draw_no", d.get("drawNo", -1))) != rnd:
        return None
    nums = sorted(int(x) for x in d["numbers"])
    return nums, int(d.get("bonus_no", d.get("bonusNo")))


def clean_text(text):
    """HTML을 읽기 쉬운 글자로: 스크립트·스타일 제거, 태그 제거, 공백 하나로."""
    t = re.sub(r"(?is)<(script|style|noscript)\b[^>]*>.*?</\1>", " ", text or "")
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t))


_NUM = r"(?<![\w.])\d{1,2}(?![\w.])"                       # 1~2자리 숫자 (12월, 12명, 2026 은 제외)
_SEP = r"(?:\s|[,+|·]|보너스|[Bb]onus)+"                      # 숫자 사이에 올 수 있는 글자
_SEVEN = re.compile(rf"{_NUM}(?:{_SEP}{_NUM}){{6}}")
_DATE = re.compile(r"\d{4}\s*[년.\-/]\s*\d{1,2}\s*[월.\-/]\s*\d{1,2}\s*일?\.?")


_ROUND_LIST = re.compile(r"[\d,]+\s*회차")   # 다음의 '다른회차보기' 목록(1,255회차 ...)


def parse_text_page(text, rnd):
    """HTML에서 '{rnd}회' 뒤에 이어지는 숫자 7개(6개 + 보너스)를 찾는다.
    1) 바로 뒤 300자 안에서 찾고, 2) 없으면 1500자 안에서 날짜와 회차 목록을 지운 뒤 다시 찾는다.
    날짜(2026년 12월 19일)는 지우고, 숫자 7개가 연달아 나올 때만 인정한다."""
    plain = clean_text(text)
    for m in re.finditer(rf"{rnd}\s*회", plain):
        for size, drop_rounds in ((300, False), (1500, True)):
            tail = _DATE.sub(" ", plain[m.end(): m.end() + size])
            if drop_rounds:
                tail = _ROUND_LIST.sub(" ", tail)
            for seq in _SEVEN.finditer(tail):
                nums = [int(x) for x in re.findall(_NUM, seq.group())]
                if all(1 <= n <= 45 for n in nums):
                    return sorted(nums[:6]), nums[6]
    return parse_labeled(text, rnd)  # 못 찾으면 '당첨번호' 글자표 기준으로 한 번 더


# 다음 화면: '로또 1255회 당첨번호 (2026.12.19 추첨) 다른회차보기 [1,255회차 ... 1회차 목록] 4 14 16 23 31 45 보너스 27'
# 번호가 긴 회차 목록 뒤에 나오므로, 목록을 지운 뒤 '당첨번호' 글자 바로 뒤의 숫자 7개를 읽는다.
_ITEM = re.compile(r"[\d,]+\s*회차\s*(?:\(\s*(?:\d{4}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2})?\s*\.?\s*\)\s*)?")


def date_variants(rnd):
    d = FIRST_DRAW_DATE + timedelta(days=(rnd - 1) * 7)
    return [f"{d:%Y.%m.%d}", f"{d:%Y-%m-%d}", f"{d:%Y/%m/%d}", f"{d.year}. {d.month}. {d.day}",
            f"{d.year}.{d.month}.{d.day}", f"{d.year}년 {d.month}월 {d.day}일"]


def strip_round_list(plain):
    return re.sub(r"\s+", " ", _ITEM.sub(" ", plain))


# 네이버 화면: '[1255회차 (날짜) 1254회차 ... 1회차 목록] 당첨번호 당첨금액 당첨판매점 4 14 16 23 31 45 27'
# 회차 목록의 맨 앞(가장 새 회차)이 요청한 회차일 때만 그 뒤의 번호를 읽는다.
_LIST_THEN_LABEL = re.compile(r"((?:[\d,]+\s*회차\s*(?:\([^)]*\)\s*)?){3,})당첨번호")


def parse_after_round_list(text, rnd):
    plain = clean_text(text)
    for m in _LIST_THEN_LABEL.finditer(plain):
        first = re.match(r"[\d,]+", m.group(1).strip())
        if not first or first.group().replace(",", "") != str(rnd):
            continue
        seg = _DATE.sub(" ", plain[m.end(): m.end() + 200])
        for seq in _SEVEN.finditer(seg):
            nums = [int(x) for x in re.findall(_NUM, seq.group())]
            if all(1 <= n <= 45 for n in nums):
                return sorted(nums[:6]), nums[6]
    return None


def parse_labeled(text, rnd):
    """'당첨번호' 글자 뒤 200자 안의 숫자 7개. 요청한 회차가 맞는지 확인하기 위해
    '{rnd}회 당첨번호' 모양이거나, 그 회차 추첨일이 글자 바로 뒤(80자)에 있어야 인정한다."""
    got = parse_after_round_list(text, rnd)
    if got:
        return got
    flat = strip_round_list(clean_text(text))
    dates = date_variants(rnd)
    for m in re.finditer("당첨번호", flat):
        before = flat[max(0, m.start() - 12): m.start()]
        near = flat[m.end(): m.end() + 80]
        bound = re.search(rf"{rnd}\s*회\s*$", before) is not None or any(v in near for v in dates)
        if not bound:
            continue
        seg = _DATE.sub(" ", flat[m.end(): m.end() + 200])
        for seq in _SEVEN.finditer(seg):
            nums = [int(x) for x in re.findall(_NUM, seq.group())]
            if all(1 <= n <= 45 for n in nums):
                return sorted(nums[:6]), nums[6]
    return None


# (이름, 묶음, 주소 만들기, 해석 함수)
# 같은 묶음끼리는 같은 곳의 자료라서 한 곳으로 센다.
SOURCES = [
    ("smok95-회차", "smok95", lambda r: f"https://smok95.github.io/lotto/results/{r}.json", parse_smok95),
    ("smok95-최신", "smok95", lambda r: "https://smok95.github.io/lotto/results/latest.json", parse_smok95),
    ("pyony", "pyony", lambda r: "https://pyony.com/lotto/", parse_text_page),
    ("다음", "daum", lambda r: f"https://search.daum.net/search?q=%EB%A1%9C%EB%98%90+{r}%ED%9A%8C", parse_text_page),
    ("네이버", "naver", lambda r: f"https://search.naver.com/search.naver?query=%EB%A1%9C%EB%98%90+{r}%ED%9A%8C", parse_text_page),
]


def peek(text, rnd):
    """읽기에 실패했을 때 원인을 찾기 위해, 받은 글 일부를 로그에 남긴다."""
    plain = clean_text(text)
    spots = [m.start() for m in re.finditer(str(rnd), plain)][:2]
    out = [f"받은 글자 {len(text)}자(스크립트 뺀 글자 {len(plain)}자), '{rnd}' 가 {len(re.findall(str(rnd), plain))}곳"]
    for i in spots:
        out.append(f"[주변] {plain[max(0, i - 30): i + 120]}")
    i = plain.find("당첨번호")
    if i >= 0:
        out.append(f"[당첨번호 뒤 700자] {plain[i: i + 700]}")
    flat = strip_round_list(plain)
    seqs = [(m.start(), m.group()) for m in _SEVEN.finditer(_DATE.sub(" ", flat))][:3]
    flat2 = _DATE.sub(" ", flat)
    for pos, g in seqs:
        out.append(f"[숫자 7개 후보(회차 목록 뺌)] 앞 300자='{flat2[max(0, pos - 300): pos]}' 숫자='{g}'")
    if not seqs:
        out.append("[숫자 7개 후보] 없음")
    return "\n   ".join(out)


def collect(rnd, fetch=http_get, sources=SOURCES, log=print):
    """묶음 -> (번호, 보너스) 모음. 읽기/점검에 실패한 곳은 건너뛴다."""
    votes = defaultdict(set)  # (번호튜플, 보너스) -> 묶음 이름들
    for name, group, make_url, parse in sources:
        text = ""
        try:
            text = fetch(make_url(rnd))
            got = parse(text, rnd)
        except Exception as e:  # noqa: BLE001 - 한 곳 실패가 전체를 막지 않게
            log(f"[건너뜀] {name}: {type(e).__name__} {str(e)[:120]}")
            continue
        if not got:
            log(f"[없음] {name}: {rnd}회를 못 읽음")
            log(f"   (확인용) {peek(text, rnd)}")
            continue
        nums, bonus = got
        if not valid(nums, bonus):
            log(f"[점검 실패] {name}: {nums} + {bonus}")
            continue
        log(f"[읽음] {name}: {nums} + {bonus}")
        votes[(tuple(nums), bonus)].add(group)
    return votes


TRUSTED_GROUP = "smok95"  # 일요일부터는 두 곳이 안 맞아도 이 곳 값을 먼저 올린다


def fallback(votes):
    """('번호', 보너스), 설명 / (None, None). 읽힌 곳이 없으면 None."""
    for key, groups in votes.items():
        if TRUSTED_GROUP in groups:
            return key, f"믿는 곳({TRUSTED_GROUP}) 우선"
    if len(votes) == 1:
        return next(iter(votes)), "한 곳만 읽힘"
    return None, None


def decide(votes):
    """('ok', (번호, 보너스)) / ('wait', None) / ('conflict', None)"""
    agreed = [k for k, groups in votes.items() if len(groups) >= MIN_GROUPS]
    if len(agreed) == 1:
        return "ok", agreed[0]
    if len(agreed) > 1:
        return "conflict", None
    return "wait", None


# ---------- 파일 ----------
def load_data(path):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"draws": []}


def save_data(path, data):
    data["updated"] = datetime.now(KST).isoformat(timespec="seconds")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def run(now, data_path=DATA_FILE, fetch=http_get, sources=SOURCES, force=False, log=print):
    rnd_due, sat = expected_round(now)
    data = load_data(data_path)
    have = max((d["round"] for d in data["draws"]), default=0)

    if not force and now.weekday() not in (5, 6):  # 토요일(추첨 밤), 일요일(확인)
        log("토요일·일요일이 아니라서 쉽니다.")
        return 0
    if have >= rnd_due:
        log(f"{have}회까지 이미 있어요. 할 일 없음.")
        if force:  # 손으로 실행했을 때만: 각 사이트가 지금 어떻게 읽히는지 보여 준다 (저장 안 함)
            log(f"[시험] 각 사이트가 {have}회를 어떻게 보여 주는지 확인합니다 (저장하지 않아요)")
            collect(have, fetch, sources, log)
        return 0
    # 빠진 회차가 있으면 오래된 것부터 차례로 채운다 (회차마다 두 곳 이상 일치해야 함)
    for rnd in range(have + 1, rnd_due + 1):
        rnd_date = FIRST_DRAW_DATE + timedelta(days=(rnd - 1) * 7)
        votes = collect(rnd, fetch, sources, log)
        status, picked = decide(votes)
        how = "두 곳 이상 일치"
        if status != "ok":
            # 토요일 밤에는 기다린다. 추첨 다음 날(일요일)부터는 믿는 사이트 값을 먼저 올린다.
            if now.date() > rnd_date:
                picked, how = fallback(votes)
                if picked is None:
                    log(f"{rnd}회를 못 얻었어요(읽힌 곳이 없거나 서로 달라요). 사람이 확인하세요.")
                    return 1
                log(f"{rnd}회: 두 곳 일치는 없지만 '{how}'로 올립니다.")
            else:
                log(f"{rnd}회: 아직 두 곳이 일치하지 않아요. 다음에 다시 확인합니다.")
                return 0

        nums, bonus = picked
        data["draws"].append({
            "round": rnd,
            "date": rnd_date.isoformat(),
            "numbers": list(nums),
            "bonus": bonus,
            "source": how,
            "status": "확인 중",        # 동행복권 공식 사이트에서 직접 확인하면 "확인 완료"로 바꾼다
            "first_prize": "집계 중",   # 1등 당첨자 수·금액은 밤 9시 이후 공식 사이트 기준
        })
        save_data(data_path, data)      # 회차마다 바로 저장 (중간에 멈춰도 앞부분은 남음)
        log(f"{rnd}회 저장: {list(nums)} + {bonus}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="요일·시간 제한 없이 실행(시험용)")
    ap.add_argument("--now", help="시험용 가짜 현재 시각 (예: 2026-12-19T20:50, 한국 시간)")
    args = ap.parse_args()
    now = datetime.fromisoformat(args.now).replace(tzinfo=KST) if args.now else datetime.now(KST)
    sys.exit(run(now, force=args.force))
