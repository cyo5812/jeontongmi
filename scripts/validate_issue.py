#!/usr/bin/env python3
"""Validate every data/issues/*.json and rebuild data/index.json.

Run before every commit:  python3 scripts/validate_issue.py
Exits non-zero (and leaves index.json untouched) if any issue is malformed.
"""
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ISSUES = ROOT / "data" / "issues"
AXES = {"전자", "통신", "미디어"}
TERM = re.compile(r"\[\[([a-z0-9_-]+)\|[^\]]+\]\]")
QREF = re.compile(r"^(\d{4}-\d{2}-\d{2})#(lead|k\d+|g\d+)$")
QTYPES = {"인과", "연결", "감각"}


COMPANIES = set()


def ref_exists(ref):
    """기사 ref(YYYY-MM-DD#lead|k0|g0)가 실제 발행된 기사를 가리키는지."""
    m = QREF.match(str(ref))
    if not m:
        return False
    p = ROOT / "data" / "issues" / f"{m.group(1)}.json"
    if not p.exists():
        return False
    d = json.loads(p.read_text(encoding="utf-8"))
    a = m.group(2)
    if a == "lead":
        return bool(d.get("lead"))
    items = d.get("kr" if a[0] == "k" else "global") or []
    return int(a[1:]) < len(items)


def check_companies(errors):
    """data/companies.json: 관계 대상이 실제 회사인지, 근거가 실제 기사(YYYY-MM-DD#..) 또는 URL인지."""
    p = ROOT / "data" / "companies.json"
    if not p.exists():
        return
    data = json.loads(p.read_text(encoding="utf-8"))
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(data.get("asof", ""))):
        errors.append("companies.json: asof(지도 기준일)는 YYYY-MM-DD")
    layers = {l["id"] for l in data.get("layers", [])}
    ids = [c["id"] for c in data.get("companies", [])]
    COMPANIES.update(ids)
    if len(ids) != len(set(ids)):
        errors.append("companies.json: 회사 id 중복")
    for c in data.get("companies", []):
        w = f"companies.json {c.get('id')}"
        for k in ("name", "region", "layer", "axis", "line", "money", "aliases"):
            if not c.get(k):
                errors.append(f"{w}: '{k}' 없음")
        if c.get("layer") not in layers:
            errors.append(f"{w}: layer '{c.get('layer')}' 없음")
        for a in c.get("also", []):
            if len(a) != 3 or a[0] not in layers or a[0] == c.get("layer") or not a[1]:
                errors.append(f"{w}: also 형식 오류 {a} (다른 층 id, 표시 이름, 근거)")
            elif not (QREF.match(a[2]) or str(a[2]).startswith("https://")):
                errors.append(f"{w}: also 근거는 기사 ref 또는 https URL ({a[2]})")
            elif QREF.match(a[2]) and not ref_exists(a[2]):
                errors.append(f"{w}: also 근거 기사가 없음 ({a[2]})")
        for u in c.get("src", []):
            if not str(u).startswith("https://"):
                errors.append(f"{w}: src는 https URL ({u})")
        for r in c.get("rel", []):
            if len(r) != 4 or r[0] not in data.get("relTypes", {}) or r[1] not in ids:
                errors.append(f"{w}: 관계 형식 오류 {r}")
            elif not (QREF.match(r[3]) or str(r[3]).startswith("https://")):
                errors.append(f"{w}: 관계 근거는 기사 ref 또는 https URL ({r[3]})")
            elif QREF.match(r[3]) and not ref_exists(r[3]):
                errors.append(f"{w}: 관계 근거 기사가 없음 ({r[3]})")


def check_story(s, where, errors, need_kr=True):
    for k in ("title", "body" if "body" in s or where != "lead" else "dek", "src"):
        if not s.get(k):
            errors.append(f"{where}: '{k}' 없음")
    ax = s.get("axis") or []
    if not ax or not set(ax) <= AXES:
        errors.append(f"{where}: axis는 {sorted(AXES)} 중 하나 이상이어야 함 (현재 {ax})")
    for name, url in s.get("src") or []:
        if not str(url).startswith(("http://", "https://")):
            errors.append(f"{where}: 출처 URL이 이상함 ({name}: {url})")
    for cid in s.get("companies") or []:
        if COMPANIES and cid not in COMPANIES:
            errors.append(f"{where}: companies의 '{cid}'가 data/companies.json에 없음")
    if need_kr and not s.get("krline"):
        errors.append(f"{where}: 'krline'(시사점) 없음")


def check_figure(f, where, errors):
    t = f.get("type")
    if t not in ("hbar", "stack", "dots"):
        errors.append(f"{where}: 알 수 없는 차트 type {t}")
        return
    items = f.get("items") or []
    if not items or not all(isinstance(i, list) and len(i) == 2 and isinstance(i[1], (int, float)) for i in items):
        errors.append(f"{where}: items는 [[라벨, 숫자], ...] 형식이어야 함")
    if not f.get("title"):
        errors.append(f"{where}: title 없음")
    if not f.get("note"):
        errors.append(f"{where}: note(출처) 없음")


def check_quiz(d, path, errors):
    """오늘의 퀴즈: 3문항, 오늘 기사 1 + 지난 7일 기사 2(지난 호가 없으면 오늘 기사로 대체)."""
    quiz = d.get("quiz")
    if quiz is None:
        return
    if len(quiz) != 3:
        errors.append("quiz는 3문항")
    today = date.fromisoformat(d["date"])
    past_available = any(today - timedelta(days=7) <= date.fromisoformat(p.stem) < today
                         for p in ISSUES.glob("????-??-??.json"))
    n_today = n_past = 0
    answers = []
    for i, q in enumerate(quiz):
        where = f"quiz[{i}]"
        for k in ("q", "options", "explain", "ref"):
            if not q.get(k):
                errors.append(f"{where}: '{k}' 없음")
        if q.get("type") not in QTYPES:
            errors.append(f"{where}: type은 {sorted(QTYPES)} 중 하나")
        opts = q.get("options") or []
        if any(TERM.search(str(o)) for o in opts):
            errors.append(f"{where}: 보기에는 용어 표시([[..]])를 쓰지 않음(정답 힌트가 됨)")
        if not 3 <= len(opts) <= 4 or len(set(opts)) != len(opts):
            errors.append(f"{where}: 보기는 서로 다른 3~4개")
        a = q.get("answer")
        if not isinstance(a, int) or not 0 <= a < len(opts):
            errors.append(f"{where}: answer는 보기 번호(0부터)")
        answers.append(a)
        m = QREF.match(str(q.get("ref") or ""))
        if not m:
            errors.append(f"{where}: ref 형식은 'YYYY-MM-DD#lead|k0|g0'")
            continue
        rd, anchor = m.groups()
        rday = date.fromisoformat(rd)
        if rday == today:
            n_today += 1
            src = d
        elif today - timedelta(days=7) <= rday < today:
            n_past += 1
            p = ISSUES / f"{rd}.json"
            src = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
            if src is None:
                errors.append(f"{where}: ref {rd} 호가 없음")
                continue
        else:
            errors.append(f"{where}: ref는 오늘 또는 지난 7일 안의 호여야 함 ({rd})")
            continue
        if anchor != "lead":
            sec, n = ("kr" if anchor[0] == "k" else "global"), int(anchor[1:])
            if n >= len(src.get(sec) or []):
                errors.append(f"{where}: ref {q['ref']}가 가리키는 기사가 없음")
    if past_available and (n_today != 1 or n_past != 2):
        errors.append(f"quiz는 오늘 기사 1문항 + 지난 7일 기사 2문항 (현재 오늘 {n_today}, 지난 {n_past})")
    if sum(q.get("type") in ("인과", "연결") for q in quiz) < 2:
        errors.append("quiz는 '인과'나 '연결' 문항이 2개 이상이어야 함")
    if len(answers) == 3 and len(set(answers)) == 1:
        errors.append("quiz 정답 위치가 모두 같음: 정답 보기 위치를 섞을 것")


NO_REASON = "뚜렷한 개별 재료 없음"


def check_movers(d, errors):
    """오늘 움직인 숫자: 2~5개, 이유와 근거 필수. 종목 숫자는 수집된 시장 데이터와 같아야 한다."""
    mv = d.get("movers")
    if mv is None:
        return
    if not 2 <= len(mv) <= 5:
        errors.append("movers는 2~5개")
    market = {}
    mpath = ROOT / "data" / "market.json"
    if mpath.exists():
        for g in json.loads(mpath.read_text(encoding="utf-8")).get("groups", []):
            for r in g.get("rows", []):
                market[r.get("ticker")] = r
    for i, m in enumerate(mv):
        where = f"movers[{i}]"
        if not m.get("name") or not m.get("reason"):
            errors.append(f"{where}: name·reason 필수")
            continue
        if len(m["reason"]) > 40:
            errors.append(f"{where}: reason은 40자 이내 (현재 {len(m['reason'])}자)")
        if not m["reason"].startswith(NO_REASON) and not m.get("src"):
            errors.append(f"{where}: 이유의 근거 기사(src)가 없음. 확인이 안 되면 reason을 '{NO_REASON}'로")
        for name, url in m.get("src") or []:
            if not str(url).startswith(("http://", "https://")):
                errors.append(f"{where}: 근거 URL이 이상함 ({name}: {url})")
        if m.get("chg") is None and not m.get("value"):
            errors.append(f"{where}: chg(등락률 숫자)나 value(표시할 값) 중 하나는 필요")
        if m.get("ticker"):
            if not m.get("basis"):
                errors.append(f"{where}: 종목이면 basis(예: '10.27(화) 종가')를 market.json에서 그대로 옮길 것")
            row = market.get(m["ticker"])
            # 지금 market.json이 같은 기준일 때만 대조한다(지난 호는 데이터가 이미 바뀌었으므로 건너뜀)
            if row and row.get("basis") == m.get("basis") and abs(float(row["chg"]) - float(m.get("chg", 0))) > 0.005:
                errors.append(f"{where}: {m['name']} 등락률 {m.get('chg')}%가 market.json({row['chg']}%)과 다름")


SHORT_MAX = 22


def company_names():
    """index.json에 넣을 기업 이름. 짧은 이름(short)이 있으면 그것을 쓴다."""
    p = ROOT / "data" / "companies.json"
    if not p.exists():
        return {}
    return {c["id"]: c.get("short") or c["name"] for c in json.loads(p.read_text(encoding="utf-8")).get("companies", [])}


GLOBAL_MIN_FROM = "2026-12-31"


def validate(path, glossary):
    errors = []
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        return None, [f"JSON 문법 오류: {e}"]
    if d.get("date") != path.stem:
        errors.append(f"date({d.get('date')})가 파일명({path.stem})과 다름")
    for k in ("weekday", "headline", "short", "brief60", "lead"):
        if not d.get(k):
            errors.append(f"'{k}' 없음")
    if d.get("short") and len(d["short"]) > SHORT_MAX:
        errors.append(f"short(지난 호 카드 제목)는 {SHORT_MAX}자 이내 (현재 {len(d['short'])}자)")
    if not 2 <= len(d.get("brief60") or []) <= 4:
        errors.append("brief60은 2~4줄이어야 함")
    lead = d.get("lead") or {}
    check_story(lead, "lead", errors, need_kr=False)
    for k in ("what", "why", "watch"):
        if not lead.get(k):
            errors.append(f"lead: '{k}' 없음")
    if lead.get("figure"):
        check_figure(lead["figure"], "lead.figure", errors)
    for i, s in enumerate(d.get("kr") or []):
        check_story(s, f"kr[{i}]", errors)
    for i, s in enumerate(d.get("global") or []):
        check_story(s, f"global[{i}]", errors)
    for i, f in enumerate(d.get("figures") or []):
        check_figure(f, f"figures[{i}]", errors)
    check_quiz(d, path, errors)
    check_movers(d, errors)
    if len(d.get("kr") or []) < 2:
        errors.append("국내 브리핑은 최소 2건")
    # 2026-12-31 호부터: 글로벌 브리핑 최소 1건(그 전 호는 기록 그대로 둔다)
    if str(d.get("date", "")) >= GLOBAL_MIN_FROM and len(d.get("global") or []) < 1:
        errors.append("글로벌 브리핑은 최소 1건(시간이 부족해도 0건으로 내지 않는다)")
    for key in TERM.findall(path.read_text(encoding="utf-8")):
        if key not in glossary:
            errors.append(f"용어 [[{key}|..]]가 data/glossary.json에 없음")
    return d, errors


def main():
    glossary = json.loads((ROOT / "data" / "glossary.json").read_text(encoding="utf-8"))
    entries, failed = [], False
    names = company_names()
    cerr = []
    check_companies(cerr)
    if cerr:
        failed = True
        print("✗ companies.json")
        for e in cerr:
            print(f"   - {e}")
    for path in sorted(ISSUES.glob("*.json"), reverse=True):
        d, errors = validate(path, glossary)
        if errors:
            failed = True
            print(f"✗ {path.name}")
            for e in errors:
                print(f"   - {e}")
            continue
        stories = [d["lead"]] + (d.get("kr") or []) + (d.get("global") or [])
        axis = sorted({a for s in stories for a in s.get("axis", [])}, key=["전자", "통신", "미디어"].index)
        co = []  # 지난 호 카드의 기업 칩: 리드부터 기사 순서대로, 중복 없이
        for s in stories:
            for c in s.get("companies") or []:
                n = names.get(c, c)
                if n not in co:
                    co.append(n)
        entries.append({
            "date": d["date"], "vol": d.get("vol"), "label": d.get("label", ""),
            "headline": d["headline"], "short": d.get("short", ""), "axis": axis, "co": co[:3],
            "titles": [s["title"] for s in stories],
        })
        print(f"✓ {path.name}")
    if failed:
        print("\n검증 실패: index.json을 갱신하지 않았습니다.")
        sys.exit(1)
    out = ROOT / "data" / "index.json"
    out.write_text(json.dumps({"issues": entries}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\nindex.json 갱신: {len(entries)}개 호")


if __name__ == "__main__":
    main()
