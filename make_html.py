# -*- coding: utf-8 -*-
"""진행 중 공고 전체 -> docs/index.html (GitHub Pages 공개용, 휴대폰 우선)

g2b_scan.py가 부른다. 핵심 공고를 위에, 참고 공고는 아래 접힌 칸에 두고 각각 최신 공고순(게시일별 구분선)으로 보여준다.
공고 한 건은 두 줄(왼쪽 D-day, 공고명 / 입찰 방식·기관·예산)이고, 누르면 세부(마감 시각·공고번호·매칭 근거)와
[나라장터에서 공고 열기] 버튼이 펼쳐진다. 데이터는 페이지에 JSON으로 박아 넣고, D-day·NEW는 여는 시각 기준으로 계산한다.
"""
import hashlib, json, os, re

DIR = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(DIR, "docs", "index.html")


def _won(v):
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


def _iso(s):
    m = re.match(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})", s or "")
    return "%sT%s" % m.groups() if m else ""


def _aw(n):
    """(이름, 세부, 색 구분, 짧은 표시) — 예: ('제안입찰', '기술 80 : 가격 20', 'prop', '제안 80:20')."""
    from g2b_scan import award_of
    aw = award_of(n)
    if not aw:
        return "", "", "", ""
    icon, lab, det = aw
    cls = "prop" if icon == "📝" else ("price" if icon == "💲" else "etc")
    short = lab
    if lab == "제안입찰" and n.get("tech"):
        short = "제안 %s:%s" % (n["tech"], n.get("pr") or "-")
    elif lab in ("적격심사", "최저가") and n.get("lw"):
        short = "%s %s%%" % (lab, n["lw"])
    return lab, det, cls, short


def _rows(active):
    from g2b_scan import due_of, tier_of
    rows = []
    for n in sorted(active, key=lambda n: n.get("posted") or n["found"], reverse=True):
        tr, why = tier_of(n)
        lab, det, cls, short = _aw(n)
        rows.append({"t": n["title"], "o": n["org"], "d": n["dem"] if n["dem"] != n["org"] else "",
                     "b": n["biz"], "p": _iso(n.get("posted")) or _iso(n["found"]),
                     "due": due_of(n).strftime("%Y-%m-%dT%H:%M"),
                     "dk": "마감" if n.get("close") else ("개찰" if n.get("open") else "기한"),
                     "m": n["method"], "w": _won(n["budget"]),
                     "k": n["kw"], "l": [x.split("/")[0] for x in n["lic"]],
                     "u": n["url"], "f": _iso(n["found"]), "c": _iso(n.get("changed", "")),
                     "no": n["no"], "tr": tr, "y": why,
                     "a": lab, "ad": det, "ac": cls, "as": short})
    return rows


def digest(active):
    """페이지 내용 지문 — 바뀌었을 때만 다시 배포하려고 쓴다."""
    return hashlib.sha1(json.dumps(_rows(active), ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def render(active, now):
    data = {"gen": now.strftime("%Y-%m-%dT%H:%M"), "rows": _rows(active)}
    page = TEMPLATE.replace("{{DATA}}", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT, "w", encoding="utf-8").write(page)
    return OUT


TEMPLATE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex">
<meta name="theme-color" content="#f4f5f7">
<title>나라장터 공고</title>
<style>
:root{--bg:#f4f5f7;--card:#fff;--ink:#16191d;--sub:#6b7480;--faint:#9aa1aa;--line:#e5e8ec;--accent:#2457c5;
--red:#e03131;--redbg:#fff0f0;--org:#d9480f;--orgbg:#fff4e6;--grybg:#f1f3f5;
--prop:#1864ab;--propbg:#e7f5ff;--price:#2b8a3e;--pricebg:#ebfbee;--etc:#5c636b;--etcbg:#f1f3f5;--new:#d9480f}
@media (prefers-color-scheme:dark){:root{--bg:#111418;--card:#1a1e24;--ink:#e9ecef;--sub:#a0a8b1;--faint:#6d757e;--line:#2a3037;
--accent:#7aa2ff;--red:#ff8787;--redbg:#3a1d1d;--org:#ffa94d;--orgbg:#3a2a18;--grybg:#22272e;
--prop:#74c0fc;--propbg:#1b2b3b;--price:#8ce99a;--pricebg:#1c2e21;--etc:#adb5bd;--etcbg:#262b31;--new:#ffa94d}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Malgun Gothic",sans-serif;word-break:keep-all;overflow-wrap:anywhere}
.wrap{max-width:720px;margin:0 auto;padding:0 0 32px}
.top{position:sticky;top:0;z-index:5;background:var(--bg);padding:14px 14px 10px;border-bottom:1px solid var(--line)}
h1{font-size:19px;margin:0;letter-spacing:-.2px}
.meta{color:var(--sub);font-size:12.5px;margin-top:2px}
.chips{display:flex;gap:6px;overflow-x:auto;margin:10px -14px 8px;padding:0 14px;scrollbar-width:none}
.chips::-webkit-scrollbar{display:none}
.chip{flex:none;border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:999px;padding:7px 13px;font:inherit;font-size:14px;cursor:pointer}
.chip b{font-weight:700;margin-left:3px;color:var(--sub)}
.chip.on{background:var(--ink);border-color:var(--ink);color:var(--bg)}
.chip.on b{color:var(--bg);opacity:.8}
input[type=search]{width:100%;padding:9px 12px;border:1px solid var(--line);border-radius:10px;background:var(--card);color:var(--ink);font:inherit;font-size:15px}
.sec{margin:16px 0 6px;padding:0 16px;font-size:13px;font-weight:700;color:var(--sub);display:flex;justify-content:space-between}
.list{background:var(--card);border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
@media (min-width:600px){.list{margin:0 12px;border:1px solid var(--line);border-radius:14px;overflow:hidden}}
details.it{border-top:1px solid var(--line)}
details.it:first-child{border-top:0}
details.it>summary{list-style:none;display:grid;grid-template-columns:54px 1fr;gap:0 12px;padding:12px 14px;cursor:pointer}
details.it>summary::-webkit-details-marker{display:none}
details.it[open]>summary{background:var(--grybg)}
.dd{grid-row:1/3;align-self:start;text-align:center;border-radius:10px;padding:6px 0 5px;background:var(--grybg);color:var(--sub);font-weight:800;font-size:15px;line-height:1.15}
.dd small{display:block;font-size:11px;font-weight:600;margin-top:2px;opacity:.85}
.dd.d3{background:var(--redbg);color:var(--red)}
.dd.d7{background:var(--orgbg);color:var(--org)}
.t{font-weight:650;font-size:15.5px;line-height:1.38;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.l2{display:flex;flex-wrap:wrap;align-items:center;gap:3px 7px;margin-top:4px;font-size:13px;color:var(--sub)}
.aw{font-size:12px;font-weight:700;padding:2px 8px;border-radius:999px;background:var(--etcbg);color:var(--etc)}
.aw.prop{background:var(--propbg);color:var(--prop)}
.aw.price{background:var(--pricebg);color:var(--price)}
.nw{font-size:11px;font-weight:800;color:var(--new)}
.cg{font-size:11px;font-weight:800;color:#7048e8}
.dot:before{content:"·";margin-right:7px;color:var(--faint)}
.more{padding:2px 14px 14px 80px;background:var(--grybg);font-size:13.5px}
.more dl{display:grid;grid-template-columns:auto 1fr;gap:5px 12px;margin:0}
.more dt{color:var(--sub)}
.more dd{margin:0}
.tag{display:inline-block;font-size:12px;padding:1px 7px;border-radius:999px;background:var(--card);border:1px solid var(--line);margin:0 4px 3px 0}
.open{display:block;margin-top:12px;padding:11px;border-radius:10px;background:var(--accent);color:#fff;text-align:center;font-weight:700;text-decoration:none}
@media (max-width:420px){.more{padding-left:14px}}
details.refs>summary{list-style:none;cursor:pointer}
details.refs>summary::-webkit-details-marker{display:none}
details.refs>summary .sec:after{content:"펼치기 ▾";font-weight:600}
details.refs[open]>summary .sec:after{content:"접기 ▴"}
.reflist .t{font-weight:600;color:var(--sub)}
.grp{padding:9px 14px 5px;font-size:12.5px;font-weight:700;color:var(--sub);background:var(--bg);border-top:1px solid var(--line)}
.grp:first-child{border-top:0}
.grp.today{color:var(--accent)}
.grp+details.it{border-top:0}
.empty{color:var(--sub);text-align:center;padding:28px 0;font-size:14px}
footer{color:var(--faint);font-size:12px;margin:22px 16px 0;line-height:1.6}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <h1>나라장터 공고</h1>
    <div class="meta" id="meta"></div>
    <div class="chips" id="chips"></div>
    <input type="search" id="q" placeholder="공고명·기관·공고번호 검색">
  </div>
  <div class="sec"><span id="h-core"></span><span>최신 공고순</span></div>
  <div class="list" id="core"></div>
  <details class="refs" id="refs">
    <summary><div class="sec"><span id="h-ref"></span></div></summary>
    <div class="list reflist" id="ref"></div>
  </details>
  <footer>핵심 = 회계감사·결산·세무진단·원가계산·재무자문 등 회계법인 업무이거나 회계법인·세무법인 면허제한 공고(카톡 즉시 알림).
  참고 = 키워드만 걸린 공고(아침 현황에만). 공고를 누르면 세부와 나라장터 바로가기가 나옵니다. 마감이 지나거나 취소된 공고는 자동으로 빠집니다.</footer>
</div>
<script>
const D = {{DATA}};
const WD = "일월화수목금토";
const now = new Date();
const P = s => s ? new Date(s + ":00+09:00") : null;
const kst = d => new Date(d.getTime() + 9 * 3600e3);
const dayKey = d => kst(d).toISOString().slice(0, 10);
const md = d => { const k = kst(d); return (k.getUTCMonth()+1) + "/" + k.getUTCDate() + "(" + WD[k.getUTCDay()] + ")"; };
const hm = d => kst(d).toISOString().slice(11, 16);
const dd = d => Math.round((Date.parse(dayKey(d)) - Date.parse(dayKey(now))) / 864e5);
const esc = s => String(s || "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const gen = P(D.gen);

const rows = D.rows.map(r => Object.assign(r, {p_: P(r.p), due_: P(r.due), f_: P(r.f), c_: P(r.c)}))
  .filter(r => r.due_ >= now)
  .sort((a, b) => b.p_ - a.p_ || a.due_ - b.due_);
rows.forEach(r => {
  r.isNew = r.f_ && (now - r.f_) < 24 * 3600e3;
  r.isChg = r.c_ && (now - r.c_) < 3 * 24 * 3600e3;
  r.dn = dd(r.due_);
});

const FILTERS = [
  ["all", "전체", r => true],
  ["prop", "📝 제안입찰", r => r.ac === "prop"],
  ["price", "💲 가격입찰", r => r.ac === "price"],
  ["new", "새 공고", r => r.isNew],
  ["soon", "마감 3일 이내", r => r.dk !== "기한" && r.dn <= 3],
];
let filt = "all";

document.getElementById("meta").textContent = "갱신 " + md(gen) + " " + hm(gen) + " · 평일 5분마다 확인";

function item(r) {
  const est = r.dk === "기한";            // 마감·개찰일이 없어 게시+14일로 잡은 공고
  const cls = est ? "" : r.dn <= 3 ? " d3" : r.dn <= 7 ? " d7" : "";
  const dlab = est ? "?" : r.dn <= 0 ? "오늘" : "D-" + r.dn;
  const dsub = est ? "공고문" : md(r.due_).replace(/\(.\)/, "");
  const l2 = [];
  if (r.isNew) l2.push('<span class="nw">NEW</span>');
  if (r.isChg) l2.push('<span class="cg">정정</span>');
  if (r.as) l2.push('<span class="aw ' + esc(r.ac) + '">' + esc(r.as) + "</span>");
  l2.push("<span>" + esc(r.o) + "</span>");
  if (r.w) l2.push('<span class="dot">' + esc(r.w) + "</span>");
  const match = r.l.map(x => x + " 면허").concat(r.k).map(x => '<span class="tag">' + esc(x) + "</span>").join("");
  return '<details class="it"><summary>'
    + '<div class="dd' + cls + '">' + dlab + "<small>" + dsub + "</small></div>"
    + '<div class="t">' + esc(r.t) + "</div>"
    + '<div class="l2">' + l2.join("") + "</div></summary>"
    + '<div class="more"><dl>'
    + (r.a ? "<dt>입찰 방식</dt><dd>" + esc(r.a) + (r.ad ? " · " + esc(r.ad) : "") + "</dd>" : "")
    + (est ? "<dt>마감</dt><dd>공고문 확인 (데이터에 마감일 없음)</dd>"
           : "<dt>" + r.dk + "</dt><dd>" + md(r.due_) + " " + hm(r.due_) + "</dd>")
    + "<dt>기관</dt><dd>" + esc(r.o) + (r.d ? " → " + esc(r.d) : "") + "</dd>"
    + "<dt>예산·계약</dt><dd>" + [r.w, r.m, r.b].filter(Boolean).map(esc).join(" · ") + "</dd>"
    + "<dt>게시</dt><dd>" + md(r.p_) + " " + hm(r.p_) + "</dd>"
    + "<dt>공고번호</dt><dd>" + esc(r.no) + "</dd>"
    + "<dt>매칭</dt><dd>" + (match || "-") + "</dd>"
    + '</dl><a class="open" href="' + esc(r.u) + '" target="_blank" rel="noopener">나라장터에서 공고 열기</a></div></details>';
}

// 게시일이 바뀔 때마다 "12/21(월) 게시 · 오늘" 구분선을 넣는다
function grouped(list) {
  let last = "";
  return list.map(r => {
    const k = dayKey(r.p_), g = dd(r.p_);
    const head = k === last ? "" : '<div class="grp' + (g === 0 ? " today" : "") + '">' + md(r.p_) + " 게시"
      + (g === 0 ? " · 오늘" : g === -1 ? " · 어제" : "") + "</div>";
    last = k;
    return head + item(r);
  }).join("");
}

function draw() {
  const q = document.getElementById("q").value.trim().toLowerCase();
  const f = FILTERS.find(x => x[0] === filt)[2];
  const hit = r => f(r) && (!q || (r.t + " " + r.o + " " + r.d + " " + r.no).toLowerCase().includes(q));
  const core = rows.filter(r => r.tr === "core" && hit(r)), ref = rows.filter(r => r.tr !== "core" && hit(r));
  document.getElementById("core").innerHTML = grouped(core) || '<div class="empty">해당하는 핵심 공고가 없습니다.</div>';
  document.getElementById("ref").innerHTML = grouped(ref) || '<div class="empty">해당하는 참고 공고가 없습니다.</div>';
  document.getElementById("h-core").textContent = "핵심 공고 " + core.length + "건";
  document.getElementById("h-ref").textContent = "참고 공고 " + ref.length + "건 · 키워드만 걸린 공고";
  document.querySelectorAll(".chip").forEach(b => b.classList.toggle("on", b.dataset.f === filt));
  if (q) document.getElementById("refs").open = true;
}
// 필터 칩은 한 번만 그린다(다시 그리면 가로 스크롤 위치가 흔들림)
document.getElementById("chips").innerHTML = FILTERS.map(x =>
  '<button class="chip" data-f="' + x[0] + '">' + x[1] + "<b>" + rows.filter(x[2]).length + "</b></button>").join("");
document.querySelectorAll(".chip").forEach(b => b.onclick = () => { filt = b.dataset.f; draw(); });
document.getElementById("q").oninput = draw;
draw();
</script>
</body>
</html>
"""
