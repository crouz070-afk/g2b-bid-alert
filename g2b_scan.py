# -*- coding: utf-8 -*-
"""나라장터 공고 알림 (조달청 공공데이터포털 입찰공고정보서비스)

목표는 "남보다 먼저 입찰" — 평일 업무시간엔 5분마다 돌아 새 공고를 공고별 카톡으로 바로 보낸다.
매칭 공고는 notices.json에 누적하고, docs/index.html(전체 현황, 최신 공고순)을 만든다.
  - 신규 공고: 1건당 카톡 1통 + [공고 바로가기] 버튼(나라장터 공고로 직결)
  - 매일 아침(digest_hour) 첫 실행: 지난 아침 이후 신규 목록 1통

호출 절약(개발계정 하루 1,000회): 공고목록은 키워드 대상인 용역·기타만 받고,
물품·공사는 면허제한 목록에서 걸린 공고만 공고번호로 조회한다(실행당 약 3회).

GitHub Actions / 로컬 공용. 시각은 항상 KST 기준으로 계산한다.

사용법:
  python g2b_scan.py                  # 직전 실행 이후 스캔, 상태·페이지 갱신(발송 없음)
  python g2b_scan.py --notify         # 위 + 카카오톡 발송
  python g2b_scan.py --hours 24 --dry # 상태·발송 없이 테스트(결과만 출력)
  python g2b_scan.py --digest         # 아침 현황을 지금 만든다(--notify와 함께면 발송)
  python g2b_scan.py --preview        # 상태·페이지 변경 없이 새 카톡 양식 미리보기 발송(--no-send면 출력만)
                                      # Actions에선 preview.flag를 커밋하면 다음 실행 1회가 미리보기를 보낸다

알림 등급(config.json):
  핵심 = core_keywords(회계감사·결산·세무진단·원가계산 등) 또는 회계법인·세무법인·원가계산 면허제한
         → 공고별 카톡 즉시
  참고 = 일반 키워드만 걸린 공고 → 아침 현황·전체 목록에만

환경변수:
  G2B_SERVICE_KEY       공공데이터포털 서비스키(필수, config.json 값보다 우선)
  KAKAO_*               kakao_notify.py 참고 (--notify 시 필수)
  GITHUB_OUTPUT         Actions가 주입. 페이지를 다시 배포할지(deploy=true) 기록
"""
import urllib.request, urllib.parse, json, os, sys, csv, re, time, hashlib
from datetime import datetime, timedelta, timezone

BASE = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService/"
DIR  = os.path.dirname(os.path.abspath(__file__))
CFG  = json.load(open(os.path.join(DIR, "config.json"), encoding="utf-8"))
STATE_F   = os.path.join(DIR, "state.json")
NOTICES_F = os.path.join(DIR, "notices.json")
HIST_F    = os.path.join(DIR, "history.csv")

OPS  = {"Servc": "용역", "Thng": "물품", "Cnstwk": "공사", "Etc": "기타"}
SUF  = {v: k for k, v in OPS.items()}
KST  = timezone(timedelta(hours=9))
WD   = "월화수목금토일"
MAX_EACH = 5          # 한 번에 공고별로 보내는 최대 건수(넘치면 요약 1통)

SERVICE_KEY = os.environ.get("G2B_SERVICE_KEY") or CFG.get("serviceKey") or ""


def now_kst():
    """러너는 UTC이므로 항상 KST로 환산한다. 이후 비교를 위해 naive로 돌려준다."""
    return datetime.now(KST).replace(tzinfo=None)


def _pat(s):
    """2글자 키워드는 공백 불허(‘제16회 계룡’→‘회계’ 오매칭 방지),
    3글자 이상 복합어는 내부 공백 허용(‘가치 평가’→‘가치평가’)."""
    s = re.sub(r"\s+", "", s or "")
    body = r"\s*".join(map(re.escape, s)) if len(s) >= 3 else re.escape(s)
    return re.compile(body)


KWP = [(k, _pat(k)) for k in CFG["keywords"]]
EXC = [_pat(x) for x in CFG["exclude_patterns"]]
CORE_P   = [(k, _pat(k)) for k in CFG.get("core_keywords", [])]
CORE_EXC = [_pat(x) for x in CFG.get("core_exclude", [])]
CORE_LIC = CFG.get("core_license_keywords", [])


def kw_of(title):
    """공고명 키워드 매칭. 제외어는 공백으로 치환(붙여쓰기 재생성 방지)."""
    t = title or ""
    for ex in EXC:
        t = ex.sub(" ", t)
    return [k for k, pt in KWP if pt.search(t)]


def tier_of(n):
    """('core', 사유) = 회계법인이 실제로 입찰할 업무 → 즉시 카톡
       ('ref',  사유) = 키워드만 걸린 참고 공고 → 아침 현황·페이지에만.
    핵심어는 원래 공고명에서 찾는다(일반 제외어 '감사용'이 '회계감사 용역'을 지우는 문제 회피)."""
    t = n.get("title", "")
    for ex in CORE_EXC:
        t = ex.sub(" ", t)
    for k, pt in CORE_P:
        if pt.search(t):
            return "core", k
    for nm in n.get("lic", []):
        if any(k in nm for k in CORE_LIC):
            return "core", nm.split("/")[0] + " 면허"
    kw = kw_of(n.get("title", "")) or n.get("kw") or [""]
    return "ref", kw[0]


def relevant(n):
    """지금 기준(제외어 추가 반영)으로도 매칭되는 공고인가. 예전에 잡힌 오매칭을 목록에서 뺀다."""
    return bool(n.get("lic")) or (SUF.get(n.get("biz", "")) in CFG["keyword_scope"] and bool(kw_of(n.get("title", ""))))


# ---------------------------------------------------------------- API
def fetch(op, page=1, **params):
    q = {"serviceKey": SERVICE_KEY, "type": "json", "pageNo": page, "numOfRows": 999}
    q.update(params)
    url = BASE + op + "?" + urllib.parse.urlencode(q)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=25) as r:   # 5분 간격이라 오래 붙잡지 않는다
                body = json.loads(r.read().decode("utf-8"))["response"]["body"]
            return body.get("items") or [], int(body.get("totalCount") or 0)
        except Exception as e:
            if attempt == 2:
                raise RuntimeError("API 실패 %s p%d: %s" % (op, page, e))
            time.sleep(5)


def fetch_window(op, bgn, end):
    out, page = [], 1
    while True:
        items, total = fetch(op, page, inqryDiv=1, inqryBgnDt=bgn, inqryEndDt=end)
        out += items
        if not items or len(out) >= total or page >= 40:
            return out
        page += 1


def fetch_by_no(suf, no):
    """공고번호로 전 차수를 받아 최신 차수 1건을 돌려준다."""
    items, _ = fetch("getBidPblancListInfo" + suf, inqryDiv=2, bidNtceNo=no)
    return max(items, key=lambda x: x.get("bidNtceOrd") or "") if items else None


# ---------------------------------------------------------------- 날짜·표시
def pdt(s):
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})", s or "")
    return datetime(*map(int, m.groups())) if m else None


def due_of(n):
    """만료 판단용 기한. 입찰마감 → 없으면 개찰일시 → 없으면 게시 후 14일."""
    d = pdt(n.get("close")) or pdt(n.get("open"))
    if d:
        return d
    p = pdt(n.get("posted")) or pdt(n.get("found"))
    return p + timedelta(days=14) if p else None


def is_active(n, now):
    if n.get("status") == "cancelled":
        return False
    d = due_of(n)
    return bool(d and d >= now)


def md(d):
    return "%d/%d(%s)" % (d.month, d.day, WD[d.weekday()])


def won(v):
    try:
        n = int(float(v))
    except Exception:
        return ""
    if n <= 0:
        return ""
    if n >= 100000000:
        return "%.1f억" % (n / 100000000)
    if n >= 10000:
        return "{:,}만".format(n // 10000)
    return "{:,}원".format(n)


def short(s, k):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= k else s[:k - 1] + "…"


# ---------------------------------------------------------------- 상태
def load_json(path, default):
    if os.path.exists(path):
        return json.load(open(path, encoding="utf-8"))
    return default


def award_fields(it):
    """낙찰방법(제안·적격심사·최저가·수의 구분)과 기술:가격 배점, 낙찰하한율."""
    return {"award": it.get("sucsfbidMthdNm", "") or "", "tech": it.get("techAbltEvlRt", "") or "",
            "pr": it.get("bidPrceEvlRt", "") or "", "lw": it.get("sucsfbidLwltRate", "") or ""}


def award_of(n):
    """(아이콘, 짧은 이름, 세부) — 낙찰방법을 아직 모르면 None.
    협상에의한계약 = 제안서 평가(기술:가격 배점), 적격심사 = 가격 투찰 후 적격심사(낙찰하한율),
    제한적최저가 = 하한율 이상 최저가, 규격가격동시·2단계 = 제안서(규격) 적격자 중 가격."""
    if "award" not in n:
        return None
    a = re.sub(r"\s+", "", (n.get("award") or "").split("-")[0])
    lw = ("낙찰하한 %s%%" % n["lw"]) if n.get("lw") else ""
    if "협상" in a:
        return "📝", "제안입찰", ("기술 %s : 가격 %s" % (n["tech"], n["pr"])) if n.get("tech") else "협상에 의한 계약"
    if "규격가격" in a:
        return "📝", "제안+최저가", "제안서 적격자 중 최저가"
    if "제안" in a:                    # '제안서평가' 등(기타 공고에서 보임)
        return "📝", "제안입찰", ("기술 %s : 가격 %s" % (n["tech"], n["pr"])) if n.get("tech") else "제안서 평가"
    if "2단계" in a:
        return "📝", "2단계 경쟁", "규격 평가 후 가격 입찰"
    if "적격심사" in a:
        return "💲", "적격심사", lw
    if "최저가" in a:
        return "💲", "최저가", lw
    if "수의" in a:
        return "🤝", "수의계약", ""
    return "•", (a or "낙찰방법 미기재"), ""


def to_notice(it, suf, kw, lic, found):
    return dict({"no": it.get("bidNtceNo", ""), "ord": it.get("bidNtceOrd", "") or "000",
            "kind": it.get("ntceKindNm", ""), "biz": OPS[suf],
            "title": re.sub(r"\s+", " ", it.get("bidNtceNm", "") or "").strip(),
            "org": it.get("ntceInsttNm", ""), "dem": it.get("dminsttNm", ""),
            "posted": it.get("bidNtceDt", ""), "close": it.get("bidClseDt", ""),
            "open": it.get("opengDt", ""), "method": it.get("cntrctCnclsMthdNm", ""),
            "budget": it.get("asignBdgtAmt", "") or it.get("presmptPrce", ""),
            "kw": kw, "lic": lic, "url": it.get("bidNtceDtlUrl", ""),
            "found": found, "changed": "", "status": "open"}, **award_fields(it))


def backfill_award(db, now, limit):
    """낙찰방법 기능 이전에 저장된 진행 중 공고를 공고번호로 다시 받아 채운다(호출 수 반환)."""
    calls = 0
    for n in [n for n in db.values() if "award" not in n and is_active(n, now) and relevant(n)][:limit]:
        try:
            it = fetch_by_no(SUF[n["biz"]], n["no"])
        except (RuntimeError, KeyError) as e:
            print("[warn] 낙찰방법 보강 실패 %s: %s" % (n["no"], e), file=sys.stderr)
            break
        calls += 1
        n.update(award_fields(it) if it else {"award": "", "tech": "", "pr": "", "lw": ""})
    return calls


# ---------------------------------------------------------------- 카톡 문안
# 휴대폰 알림 미리보기에 첫 줄(업무 종류)이 먼저 보이게 하고, 한 통은 200자 안쪽으로 맞춘다.
def dday(n, now):
    """'D-7' / '오늘 마감' / '' (마감일 없음)."""
    c = pdt(n.get("close"))
    if not c:
        return ""
    d = (c.date() - now.date()).days
    return "오늘 마감" if d == 0 else ("D-%d" % d if d > 0 else "마감 지남")


def due_line(n, now):
    c = pdt(n.get("close"))
    if c:
        return "⏰ 마감 %s %s (%s)" % (md(c), c.strftime("%H:%M"), dday(n, now))
    o = pdt(n.get("open"))
    if o:
        return "⏰ 개찰 %s %s" % (md(o), o.strftime("%H:%M"))
    return "⏰ 마감일은 공고문 확인"


def org_of(n):
    return n["org"] + (" → " + n["dem"] if n.get("dem") and n["dem"] != n["org"] else "")


def msg_one(n, now, head="🔔"):
    """공고 1건 = 카톡 1통. 첫 줄 = 업무 종류 · 입찰 방식(제안/적격심사/최저가/수의).
    버튼: [공고 열기](나라장터 직결) [전체 목록]."""
    _, why = tier_of(n)
    aw = award_of(n)
    first = "%s %s · %s" % (head, why, ("%s %s" % aw[:2]) if aw else "새 공고")
    meta = " · ".join(x for x in (won(n.get("budget")), n.get("method")) if x)
    lines = [first, "", short(n["title"], 80), "", "🏛 " + short(org_of(n), 40)]
    if meta:
        lines.append("💰 " + meta)
    if aw and aw[2]:
        lines.append("📊 " + aw[2])
    lines.append(due_line(n, now))
    return "\n".join(lines)


def item_of(n, now):
    """목록형 카톡 한 줄: 제목 / '기관 · 제안입찰 · 마감 D-n'."""
    aw = award_of(n)
    tail = " · ".join(x for x in (short(n["org"], 12), aw[1] if aw else "",
                                  dday(n, now) or "마감일 공고문") if x)
    return {"title": short(n["title"], 40), "description": tail,
            "link": {"web_url": n["url"], "mobile_web_url": n["url"]}}


def msg_many(new, now):
    out = ["🔔 새 공고 %d건 · %s %s" % (len(new), md(now), now.strftime("%H:%M"))]
    for k, n in enumerate(new[:8], 1):
        aw = award_of(n)
        out.append("%d. %s%s (%s)" % (k, (aw[0] + " ") if aw else "", short(n["title"], 26), dday(n, now) or "-"))
    if len(new) > 8:
        out.append("…외 %d건은 전체 목록에서" % (len(new) - 8))
    return "\n".join(out)


def msg_cancel(cancelled):
    return "\n".join(["[나라장터] 공고 취소 %d건" % len(cancelled)] +
                     ["✕ %s (%s)" % (short(n["title"], 40), n["no"]) for n in cancelled])


def msg_digest(active, fresh, now, head="📋"):
    """아침 현황. (목록형 템플릿, 글자형 대체문안)을 돌려준다.
    목록형: 머리글 = 날짜·새 공고 수, 항목 = 새 핵심 → 마감 임박 핵심 → 새 참고 순으로 최대 3개(누르면 나라장터)."""
    core_new = [n for n in fresh if tier_of(n)[0] == "core"]
    ref_new  = [n for n in fresh if tier_of(n)[0] != "core"]
    act_core = [n for n in active if tier_of(n)[0] == "core"]
    soon = sorted((n for n in act_core if n not in core_new and dday(n, now) in ("오늘 마감", "D-1", "D-2", "D-3")),
                  key=lambda n: n["close"])
    title = "%s %s %s" % (head, md(now), "아침 현황" if now.hour < 12 else "%d시 현황" % now.hour)
    summary = "새 공고 핵심 %d · 참고 %d / 진행 중 핵심 %d" % (len(core_new), len(ref_new), len(act_core))
    picks = (core_new + soon + ref_new)[:3]

    text = [title, summary]                    # 목록형이 거절될 때 쓰는 글자형(200자 안쪽)
    for n in core_new[:3]:
        aw = award_of(n)
        text.append("%s %s (%s)" % (aw[0] if aw else "🔔", short(n["title"], 24), dday(n, now) or "-"))
    for n in soon[:1]:
        text.append("⏰ %s (%s)" % (short(n["title"], 24), dday(n, now)))
    more = len(core_new) - 3 + max(len(soon) - 1, 0) + len(ref_new)
    if more > 0:
        text.append("외 %d건은 전체 목록에서" % more)
    text = "\n".join(text)

    obj = None
    if len(picks) >= 2:       # 목록형은 항목이 2개 이상일 때만
        hdr = "%s · 새 핵심 %d건" % (title, len(core_new)) if core_new else "%s · 마감 임박" % title
        obj = {"object_type": "list", "header_title": hdr,
               "header_link": {"web_url": CFG.get("pages_url", ""), "mobile_web_url": CFG.get("pages_url", "")},
               "contents": [item_of(n, now) for n in picks],
               "buttons": [{"title": "전체 목록", "link": {"web_url": CFG.get("pages_url", ""),
                                                        "mobile_web_url": CFG.get("pages_url", "")}}]}
    return obj, text


# ---------------------------------------------------------------- 발송
def deliver(msgs):
    """msgs: (글자형 문안, 링크, 대상 공고번호들, 목록형 템플릿 또는 None).
    목록형이 거절되면 글자형으로 보낸다. 반환: (보낸 통수, 실패한 공고번호들, 실패 통수)."""
    import kakao_notify
    pages = CFG.get("pages_url", "")
    sent, failed, errs = 0, [], 0
    for text, link, nos, obj in msgs:
        try:
            if obj:
                try:
                    kakao_notify.send_obj(obj)
                except Exception as e:
                    print("[warn] 목록형 카톡 실패 → 글자형으로 보냄: %s" % e, file=sys.stderr)
                    kakao_notify.send(text, buttons=[("전체 목록", pages)])
            elif link and link != pages:
                kakao_notify.send(text, buttons=[("공고 열기", link), ("전체 목록", pages)])
            else:
                kakao_notify.send(text, buttons=[("전체 목록", pages)] if pages else None)
            sent += 1
        except Exception as e:
            failed += nos
            errs += 1
            print("[error] kakao: %s" % e, file=sys.stderr)
    return sent, failed, errs


def preview(send=True):
    """상태·페이지를 건드리지 않고, 지금 진행 중 공고로 새 카톡 양식을 미리 보낸다(첫 글자 🧪).
    핵심 공고 2건(제안입찰 1·가격입찰 1을 우선, 공고별 알림) + 아침 현황(최근 72시간 신규 기준) 1통.
    낙찰방법이 비어 있는 공고는 메모리에서만 보강한다(저장 안 함)."""
    db  = load_json(NOTICES_F, {})
    now = now_kst()
    calls = backfill_award(db, now, 40) if SERVICE_KEY else 0
    active = sorted((n for n in db.values() if is_active(n, now) and relevant(n)),
                    key=lambda n: n["posted"], reverse=True)
    core  = [n for n in active if tier_of(n)[0] == "core"]
    since = (now - timedelta(hours=72)).strftime("%Y-%m-%d %H:%M")
    fresh = [n for n in active if n["found"] >= since]
    pick  = [next((n for n in core if (award_of(n) or "  ")[1].startswith(k)), None) for k in ("제안", "적격", "최저")]
    pick  = [n for n in pick if n][:2] or core[:2]
    msgs  = [(msg_one(n, now, head="🧪"), n["url"], [n["no"]], None) for n in pick]
    obj, text = msg_digest(active, fresh, now, head="🧪")
    msgs.append((text, CFG.get("pages_url", ""), [], obj))

    sent, errs = 0, 0
    if send and os.environ.get("KAKAO_REST_KEY"):
        sent, _, errs = deliver(msgs)
    if os.environ.get("GITHUB_OUTPUT"):
        open(os.environ["GITHUB_OUTPUT"], "a").write("deploy=false\n")
    print(json.dumps({"preview": len(msgs), "kakao": "%d/%d" % (sent, len(msgs)), "award_lookups": calls,
                      "active": len(active), "core": len(core), "fresh72h": len(fresh)}, ensure_ascii=False))
    for n in core:
        aw = award_of(n)
        print("   %s %-8s | %s" % (aw[0] if aw else "?", (aw[1] if aw else "미확인"), short(n["title"], 40)))
    for text, _, _, obj in msgs:
        print("\n" + text + " [%d자]" % len(text))
        if obj:
            print(json.dumps(obj, ensure_ascii=False))
    if errs:
        sys.exit(2)


# ---------------------------------------------------------------- main
def main():
    args   = sys.argv[1:]
    dry    = "--dry" in args
    notify = "--notify" in args and not dry
    if notify and not os.environ.get("KAKAO_REST_KEY"):
        print("[warn] 카카오 시크릿 미설정 — 발송 없이 스캔·페이지만 갱신", file=sys.stderr)
        notify = False
    force_digest = "--digest" in args
    hours  = float(args[args.index("--hours") + 1]) if "--hours" in args else None

    # 카톡 미리보기: --preview, 또는 리포지토리에 preview.flag를 올리면 다음 실행 1회가 스캔 대신 미리보기를
    # 보내고 플래그를 지운다(워크플로 파일을 고치지 않고 시험하기 위함. 결과 커밋 단계가 삭제를 커밋한다).
    flag = os.path.join(DIR, "preview.flag")
    if "--preview" in args or ("--notify" in args and os.path.exists(flag)):
        if os.path.exists(flag):
            os.remove(flag)
        return preview(send="--no-send" not in args)

    if not SERVICE_KEY:
        print(json.dumps({"error": "G2B_SERVICE_KEY 미설정"}, ensure_ascii=False))
        sys.exit(1)

    st   = load_json(STATE_F, {})
    db   = load_json(NOTICES_F, {})
    st0, db0 = json.dumps(st, sort_keys=True), json.dumps(db, sort_keys=True)
    seen = set(st.get("seen", []))
    now  = now_kst()
    stamp = now.strftime("%Y-%m-%d %H:%M")

    if hours is not None:
        bgn_dt = now - timedelta(hours=hours)
    elif st.get("last_run"):
        bgn_dt = datetime.fromisoformat(st["last_run"]) - timedelta(minutes=CFG["lookback_overlap_minutes"])
        bgn_dt = max(bgn_dt, now - timedelta(hours=CFG["max_lookback_hours"]))
    else:
        bgn_dt = now - timedelta(hours=12)
    bgn, end = bgn_dt.strftime("%Y%m%d%H%M"), now.strftime("%Y%m%d%H%M")

    # 1) 면허(업종)제한 -> 공고번호별 면허명·업무구분·차수
    #    이 조회가 조달청 쪽에서 가끔 멈춘다. 실패해도 키워드 알림은 내보내고,
    #    마지막 실행시각을 그대로 둬서 다음 실행이 이 구간의 면허제한을 다시 본다.
    lic, lic_biz, lic_ord, partial = {}, {}, {}, False
    try:
        for it in fetch_window("getBidPblancListInfoLicenseLimit", bgn, end):
            no = it.get("bidNtceNo", "")
            lic.setdefault(no, set()).add(it.get("lcnsLmtNm", ""))
            lic_biz[no] = it.get("bsnsDivNm", "")
            lic_ord[no] = max(lic_ord.get(no, ""), it.get("bidNtceOrd") or "")
    except RuntimeError as e:
        partial = True
        print("[warn] 면허제한 조회 실패 — 키워드만 확인: %s" % e, file=sys.stderr)

    # 2) 공고목록 — 키워드 대상(용역·기타)만 받는다. 같은 공고번호는 최신 차수만 남긴다
    latest, scanned = {}, {}
    for suf in CFG["keyword_scope"]:
        items = fetch_window("getBidPblancListInfo" + suf, bgn, end)
        scanned[OPS[suf]] = len(items)
        for it in items:
            it["_biz"] = suf
            no = it.get("bidNtceNo", "")
            if no not in latest or (it.get("bidNtceOrd") or "") >= (latest[no].get("bidNtceOrd") or ""):
                latest[no] = it

    # 2b) 그 밖의 업무(물품·공사)는 면허가 걸렸거나 추적 중 공고의 새 차수가 보일 때만 번호로 조회
    lookups = 0
    for no, names in lic.items():
        if no in latest:
            continue
        suf = SUF.get(lic_biz.get(no, ""))
        if not suf or suf not in CFG["license_scope"]:
            continue
        hit = any(k in nm for nm in names for k in CFG["license_keywords"])
        newer = no in db and lic_ord.get(no, "") > db[no].get("ord", "")
        if (hit and no not in db) or newer:
            it = fetch_by_no(suf, no)
            lookups += 1
            if it:
                it["_biz"] = suf
                latest[no] = it

    # 3) 매칭 + DB 반영
    new, cancelled, changed = [], [], []
    for no, it in latest.items():
        suf  = it["_biz"]
        kind = it.get("ntceKindNm", "")
        old  = db.get(no)

        if old:   # 이미 추적 중인 공고: 정정·취소만 반영
            if (it.get("bidNtceOrd") or "") > old.get("ord", ""):
                was_active = is_active(old, now)
                upd = to_notice(it, suf, old["kw"], old["lic"], old["found"])
                if kind == "취소공고":
                    upd["status"] = "cancelled"
                    if was_active:
                        cancelled.append(upd)
                elif upd["close"] != old.get("close") or upd["open"] != old.get("open"):
                    upd["changed"] = stamp
                    changed.append(upd)
                else:
                    upd["changed"] = old.get("changed", "")
                db[no] = upd
            continue

        title = re.sub(r"\s+", " ", it.get("bidNtceNm", "") or "")
        kw_hit, lic_hit = [], []
        if suf in CFG["keyword_scope"]:
            kw_hit = kw_of(title)
        if suf in CFG["license_scope"]:
            lic_hit = sorted({nm for nm in lic.get(no, ()) if any(k in nm for k in CFG["license_keywords"])})
        if not (kw_hit or lic_hit) or kind == "취소공고":
            continue

        n = to_notice(it, suf, kw_hit, lic_hit, stamp)
        db[no] = n
        if no not in seen:
            new.append(n)

    new.sort(key=lambda n: n["posted"])          # 카톡은 게시 순서대로 쌓이게

    # 4) 오래된 공고 정리(기한 30일 경과) — seen에는 남아 재알림되지 않는다
    for no in [k for k, n in db.items() if (due_of(n) or now) < now - timedelta(days=30)]:
        del db[no]

    # 4b) 낙찰방법(제안·적격심사·최저가) 없이 저장된 진행 중 공고 보강 — 처음 한 번만 몰리고(약 25건),
    #     이후 신규 공고는 목록 응답에 이미 들어 있어 호출이 생기지 않는다
    lookups += backfill_award(db, now, 25)

    active = [n for n in db.values() if is_active(n, now) and relevant(n)]

    # 5) 카톡 — 핵심 신규는 공고별 즉시, 참고 공고는 아침 현황·페이지에만. 아침 첫 실행엔 현황 1통 추가
    pend_nos = st.get("pending", [])
    pending  = [db[no] for no in pend_nos if no in db and is_active(db[no], now)]
    to_send  = pending + [n for n in new if n["no"] not in pend_nos and tier_of(n)[0] == "core"]
    today    = now.strftime("%Y-%m-%d")
    want_digest = force_digest or (CFG.get("digest_hour") is not None and now.hour >= CFG["digest_hour"]
                                   and st.get("last_digest") != today)

    msgs = []     # (문안, 링크, 대상 공고번호들, 목록형 템플릿 또는 None)
    if len(to_send) > MAX_EACH:
        msgs.append((msg_many(to_send, now), CFG.get("pages_url", ""), [n["no"] for n in to_send], None))
    else:
        msgs += [(msg_one(n, now), n["url"], [n["no"]], None) for n in to_send]
    if cancelled:
        msgs.append((msg_cancel(cancelled), CFG.get("pages_url", ""), [], None))
    if want_digest:
        since = st.get("last_digest_at") or (now - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M")
        fresh = sorted((n for n in active if n["found"] >= since), key=lambda n: n["posted"], reverse=True)
        obj, text = msg_digest(active, fresh, now)
        msgs.append((text, CFG.get("pages_url", ""), ["__digest__"], obj))

    sent, failed = 0, []
    if notify and msgs:
        sent, failed, _ = deliver(msgs)

    # 6) 기록 — 바뀐 게 없으면 파일을 건드리지 않아 커밋도 생기지 않는다(마지막 실행시각은 2시간마다만 갱신)
    if not dry:
        if new:
            fresh_file = not os.path.exists(HIST_F)
            with open(HIST_F, "a", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                if fresh_file:
                    w.writerow(["탐지일시", "업무", "공고번호", "공고명", "공고기관", "수요기관",
                                "게시일시", "입찰마감", "개찰일시", "계약방법", "배정예산",
                                "매칭키워드", "매칭면허", "공고URL"])
                for n in new:
                    w.writerow([n["found"], n["biz"], n["no"], n["title"], n["org"], n["dem"],
                                n["posted"], n["close"], n["open"], n["method"], n["budget"],
                                ",".join(n["kw"]), " / ".join(n["lic"]), n["url"]])

        st["seen"] = (st.get("seen", []) + [n["no"] for n in new])[-20000:]
        if notify:
            st["pending"] = [no for no in failed if no != "__digest__"]
            if want_digest and "__digest__" not in failed:
                st["last_digest"], st["last_digest_at"] = today, stamp

    # 7) 전체 현황 페이지 — 내용이 바뀌었거나 1시간 지났을 때만 다시 배포
    import make_html
    page_hash = make_html.digest(active)
    deploy = (page_hash != st.get("page_hash")
              or not st.get("page_at") or now - datetime.fromisoformat(st["page_at"]) >= timedelta(minutes=60))
    if deploy:
        make_html.render(active, now)
        if not dry:
            st["page_hash"], st["page_at"] = page_hash, now.isoformat(timespec="seconds")
    if os.environ.get("GITHUB_OUTPUT"):
        open(os.environ["GITHUB_OUTPUT"], "a").write("deploy=%s\n" % str(deploy).lower())

    if not dry:
        stale = not st.get("last_run") or now - datetime.fromisoformat(st["last_run"]) >= timedelta(hours=2)
        dirty = json.dumps(db, sort_keys=True) != db0 or \
            json.dumps({k: v for k, v in st.items() if k != "last_run"}, sort_keys=True) != \
            json.dumps({k: v for k, v in json.loads(st0).items() if k != "last_run"}, sort_keys=True)
        if dirty or stale:
            if not partial:
                st["last_run"] = now.isoformat(timespec="seconds")
            json.dump(st, open(STATE_F, "w", encoding="utf-8"), ensure_ascii=False)
            json.dump(db, open(NOTICES_F, "w", encoding="utf-8"), ensure_ascii=False, indent=0)

    print(json.dumps({"new": len(new), "pending": len(pending), "cancelled": len(cancelled),
                      "changed": len(changed), "active": len(active), "scanned": scanned,
                      "lookups": lookups, "partial": partial, "window": [bgn, end], "digest": want_digest,
                      "kakao": "%d/%d" % (sent, len(msgs)) if notify else None, "deploy": deploy},
                     ensure_ascii=False))
    for text, _, _, _ in msgs:
        print("\n" + text)
    if failed:
        sys.exit(2)     # 워크플로를 실패로 표시해 GitHub 메일 알림을 받는다(상태는 위에서 이미 저장)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        # 조달청 API 일시 장애: 상태를 건드리지 않았으므로 다음 실행이 같은 구간부터 다시 본다.
        # 6시간 넘게 이어질 때만 실패로 표시해 GitHub 메일이 오게 한다.
        print("[error] %s" % e, file=sys.stderr)
        last = load_json(STATE_F, {}).get("last_run")
        if not last or now_kst() - datetime.fromisoformat(last) > timedelta(hours=6):
            sys.exit(1)
