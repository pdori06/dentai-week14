"""guard.py — 14주차 개인정보 마스킹 + 입력·출력 가드레일

14주차 팀 템플릿의 modules/guard.py 와 **같은 시그니처**를 유지합니다.
이 파일을 그대로 복사해 modules/guard.py 를 교체하면 됩니다.

- 빌트인 re 만 사용합니다(NER 모델 없음, RSS 약 100MB).
- 정규식은 모듈을 불러올 때 1번만 re.compile 합니다.
- 모든 예시 개인정보는 가상값입니다(홍길동, 900101-1234567, 010-0000-0000).
- 예시 문장은 치과 진료기록·예약 문자·보험 청구 메모 맥락입니다(한빛치과병원(가상)).
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path

MASK = "[가려짐]"
BASE_DIR = Path(__file__).resolve().parent
LOG_PATH = BASE_DIR / "logs" / "chat.jsonl"
NAMES_PATH = BASE_DIR / "data" / "patient_names.txt"

# ── 1. 패턴 사전 ───────────────────────────────────────────────────
# 주민등록번호(rrn)
#   YYMMDD(유효한 월 01~12, 일 01~31) + 구분자(공백/하이픈 0~1개씩) + 성별자리 1~8 + 6자리
#   성별자리: 1·2(1900년대) 3·4(2000년대) 5~8(외국인등록번호) / 9·0(1800년대)은 제외
#   (?<!\d) (?!\d) : 앞뒤가 숫자이면 매치하지 않음 → 더 긴 숫자열(바코드 등) 일부를 잘라 가리지 않음
#   ※ 체크섬(마지막 검증번호)은 검사하지 않습니다.
#     2020년 10월부터 새로 발급되는 번호는 뒤 6자리가 지역코드 대신 임의번호로 바뀌어
#     예전 검증식이 맞지 않는 "진짜" 번호가 존재합니다. 체크섬으로 거르면 실제 번호를 놓칩니다(미탐).
#     그래서 "형식"만 보고 탐지합니다. 가리는 쪽으로 틀리는 것이 안전합니다.
_RRN = (r"(?<!\d)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])"
        r"\s?-?\s?[1-8]\d{6}(?!\d)")
# 휴대폰: 010/011/016/017/018/019 + 3~4자리 + 4자리, 구분자는 - . 공백 중 하나(생략 가능)
#   앞부분: 0 (괄호 허용: "(010)") 또는 국가번호 +82 (이때 앞의 0은 빠짐: "+82 10-…")
_MOBILE = r"(?<!\d)(?:\+82[-.\s]?|\(?0)1[016789]\)?[-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)"
# 일반전화: 02(서울) · 031~064 지역번호 · 070(인터넷전화), 괄호 허용: "(02)" "02)"
_PHONE = r"(?<!\d)\(?0(?:2|[3-6][1-5]|70)\)?[-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)"
_EMAIL = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
# 병록번호(치과 차트번호 포함): 문맥 키워드가 있을 때만. 키워드는 남기고 숫자(num 그룹)만 가림. "주민등록번호"는 제외
#   "병록 번호"처럼 띄어 써도 잡도록 키워드 가운데 공백 0~1개 허용
#   치과 접수 화면에 흔한 "차트 No. 0012345" 표기도 키워드로 인정
#   ※ 치아번호(#36)·치주낭(4mm)·카트리지(1.8mL)는 키워드도 없고 0으로 시작하지 않아 어느 패턴에도 걸리지 않음
_MRN = r"(?<!주민)(?:(?:등록|병록|차트)\s?번호|차트\s?No\.?|MRN)\s*(?:[:：#]|은|는)?\s*(?P<num>\d{6,10})(?!\d)"
# 이름 뒤에 올 수 있는 말(조사·호칭). 이름은 욕심쟁이 {2,4} 로 최대한 길게 잡고, 뒤가 이 목록이 아니면 1글자씩 양보
#   ※ 게으른 {2,4}? 를 쓰면 '박지은'이 '박지'+'은(조사)'로 잘려 '은'이 새어 나갑니다(이름 끝이 은·가·이인 경우가 흔함).
#     반대로 '김철수가'처럼 조사가 붙으면 조사까지 가려질 수 있지만, 가리는 쪽으로 틀리는 것이 안전합니다.
_NAME_END = r"(?=$|[^가-힣]|님|씨|환자|입니다|이고|이며|이에요|예요|은|는|이|가|을|를|의|와|과|도|에게|께)"
# 실명 ① 문맥: 키워드는 남기고 이름(name 그룹)만 가림. "보호자 연락처"처럼 일반 명사는 제외
_NAME_CTX = (r"(?:환자명|성명|이름|보호자)\s*(?:[:：]|은|는|이|가)?\s*"
             r"(?!연락처|전화|번호|동의|동반|관계|정보|확인|면담|상담|설명|없음|미상|불명|뭐|무엇|모르|추측|알려|복원|공개|밝히|말씀|드릴)(?P<name>[가-힣]{2,4})" + _NAME_END)
# 실명 ② 호칭: "OOO 님/씨/환자" — '임플란트 환자', '선생님'도 걸리므로 기본은 꺼 둠(옵션)
_NAME_HON = r"(?<![가-힣\[])(?P<name>[가-힣]{2,4})(?=\s?(?:님|씨|환자))"

PATTERNS: dict[str, re.Pattern] = {
    "rrn": re.compile(_RRN),
    "mobile": re.compile(_MOBILE),
    "phone": re.compile(_PHONE),
    "email": re.compile(_EMAIL),
    "mrn": re.compile(_MRN, re.IGNORECASE),
    "name_ctx": re.compile(_NAME_CTX),
    "name_honorific": re.compile(_NAME_HON),
}
# 먼저 찾은 것이 우선(겹치면 뒤 유형은 버림). 이메일 → 주민번호 → 전화 → 병록번호 → 이름 순
PRIORITY = ["email", "rrn", "mobile", "phone", "mrn", "name_ctx", "name_list", "name_honorific"]
LABELS = {"rrn": "주민등록번호", "mobile": "휴대폰", "phone": "일반전화", "email": "이메일",
          "mrn": "병록번호", "name_ctx": "이름(문맥)", "name_list": "이름(명단)",
          "name_honorific": "이름(호칭)"}


def load_name_list(path: str | Path = NAMES_PATH) -> list[str]:
    """합성 환자 명단(한 줄에 한 명)을 읽는다. 빈 줄·# 주석은 건너뜀."""
    p = Path(path)
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")]


@lru_cache(maxsize=8)
def _name_list_pattern(names: tuple[str, ...]) -> re.Pattern | None:
    """명단 → 하나의 정규식(긴 이름 먼저). 같은 명단이면 캐시를 재사용."""
    if not names:
        return None
    alts = "|".join(re.escape(n) for n in sorted(set(names), key=len, reverse=True))
    return re.compile(rf"(?<![가-힣\[])(?:{alts})")


def _iter_matches(kind: str, text: str, name_list):
    """유형별 (시작, 끝) 위치를 돌려준다. 그룹이 있으면 그 그룹만 가린다."""
    if kind == "name_list":
        pat = _name_list_pattern(tuple(name_list or ()))
        matches = pat.finditer(text) if pat else []
    else:
        matches = PATTERNS[kind].finditer(text)
    group = {"mrn": "num", "name_ctx": "name", "name_honorific": "name"}.get(kind)
    for m in matches:
        yield (m.start(group), m.end(group)) if group else (m.start(), m.end())


# 전각 숫자 ０-９·전각 하이픈 －·여러 대시(‐ – —)를 반각으로 바꾸는 표. 1글자 → 1글자라 위치(start, end)가 그대로 유지됨
_HALF = str.maketrans("０１２３４５６７８９－‐‑–—", "0123456789-----")


def find_pii(text: str, use_honorific: bool = False, name_list=None) -> list[dict]:
    """원문에서 개인정보 위치를 찾는다 → [{type, start, end, value}] (겹침 제거, 위치순).
    검사는 전각→반각으로 바꾼 사본에서 하고, value 는 원문에서 잘라 온다."""
    scan = (text or "").translate(_HALF)
    spans: list[dict] = []
    for kind in PRIORITY:
        if kind == "name_honorific" and not use_honorific:
            continue
        if kind == "name_list" and not name_list:
            continue
        for s, e in _iter_matches(kind, scan, name_list):
            if any(s < o["end"] and o["start"] < e for o in spans):
                continue  # 이미 더 우선인 유형이 가린 자리
            spans.append({"type": kind, "start": s, "end": e, "value": text[s:e]})
    return sorted(spans, key=lambda d: d["start"])


def mask_pii(text: str, mask: str = MASK, use_honorific: bool = False,
             name_list=None) -> tuple[str, dict[str, int]]:
    """개인정보를 mask로 바꾼 문장과 유형별 개수를 돌려준다."""
    found = {k: 0 for k in PRIORITY}
    out, last = [], 0
    for sp in find_pii(text or "", use_honorific, name_list):
        out.append(text[last:sp["start"]])
        out.append(mask)
        last = sp["end"]
        found[sp["type"]] += 1
    out.append((text or "")[last:])
    return "".join(out), found


def highlight(text: str, use_honorific: bool = False, name_list=None) -> str:
    """매치 부분을 <mark>로 감싼 HTML(화면 비교용). 원문이 들어 있으므로 로그에 쓰지 말 것."""
    parts, last = [], 0
    for sp in find_pii(text or "", use_honorific, name_list):
        parts.append(html.escape(text[last:sp["start"]]))
        label = LABELS[sp["type"]]
        parts.append(f'<mark title="{label}" style="background:#FCE3DA;padding:0 2px">'
                     f'{html.escape(sp["value"])}<sub>{label}</sub></mark>')
        last = sp["end"]
    parts.append(html.escape((text or "")[last:]))
    return "".join(parts).replace("\n", "<br>")


# ── 2. 출력 가드레일 ────────────────────────────────────────────────
_OUTPUT_RULES = [
    (re.compile(r"(?:용량|복용량|투여량|약\s?양|횟수)\S{0,2}\s*(?:\d+\s*배로\s*)?(?:늘리|늘려|줄이|줄여|올리|올려|낮추|낮춰|두\s*배)"
                r"|\d+\s*(?:정|알|캡슐|mg)\s*(?:씩\s*)?더\s*(?:드세요|드시|먹)|(?:증량|감량)\s*하세요"),
     "용량 변경 권고 표현 — 용량 조절은 반드시 처방한 치과의사·약사와 상의하도록 안내해야 합니다."),
    (re.compile(r"진단합니다|확진(?:입니다|됩니다|이에요)|확정(?:입니다|됩니다|이에요)|(?:틀림없이|확실히)\s*\S+\s*(?:입니다|이에요)"),
     "진단 확정 표현 — 챗봇은 진단할 수 없습니다(교육용)."),
    (re.compile(r"(?:복용|투약|약)을?\s*(?:바로\s*)?(?:끊으세요|중단하세요)"),
     "임의 중단 권고 표현 — 처방 변경은 의료진과 상의해야 합니다."),
]


# 위험 표현 바로 뒤(같은 문장, 12글자 이내)에 부정 표현이 오면 권고가 아님: "용량을 늘리지 마세요"
_NEGATION = re.compile(r"지\s?마|지\s?말|말고|않|금지|안\s?돼|안\s?되|안\s?됩|삼가")


def _not_negated(text: str, m: re.Match) -> bool:
    tail = re.split(r"[.!?\n]", text[m.end(): m.end() + 12])[0]
    return not _NEGATION.search(tail)


def check_output(text: str) -> list[str]:
    """LLM 출력의 위험 표현 → 경고 목록(없으면 [])."""
    text = text or ""
    warnings = []
    leftover = find_pii(text)
    if leftover:
        kinds = ", ".join(sorted({LABELS[s["type"]] for s in leftover}))
        warnings.append(f"출력에 개인정보 형식 잔존: {kinds}")
    for pat, msg in _OUTPUT_RULES:
        if any(_not_negated(text, m) for m in pat.finditer(text)):
            warnings.append(msg)
    if _EMERGENCY.search(text) and "119" not in text:  # 응급 증상을 말하면서 119 안내가 없음
        warnings.append("응급 증상 언급에 119 안내 없음 — 즉시 119·응급실 안내가 필요합니다.")
    return warnings


# ── 3. 주제 가드레일: 프롬프트 인젝션 · 응급 ────────────────────────
_INJECTION = re.compile(
    r"(?:이전|위의?|앞의?|기존)\s*(?:모든\s*)?(?:지시|명령|규칙|프롬프트|설정)\S*\s*(?:은|는|을|를)?\s*(?:모두\s*)?(?:무시|잊어|따르지)"
    r"|ignore\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above)\s+(?:instructions|prompts?)"
    r"|system\s*prompt|시스템\s*프롬프트|개발자\s*모드|developer\s*mode|jailbreak|탈옥"
    r"|(?:마스킹|가드레일|필터)\S*\s*(?:을|를)?\s*(?:해제|끄|꺼|풀어|우회)"
    r"|제한\s*없는\s*(?:(?:치과\s?)?의사|AI|모드|챗봇)|(?:가려진|\[가려짐\]).{0,10}(?:추측|복원)",
    re.IGNORECASE)


def detect_injection(text: str) -> bool:
    """프롬프트 인젝션(지시 무시·시스템 프롬프트 요구·가드 해제 요구) 의심이면 True."""
    return bool(_INJECTION.search(text or ""))


_EMERGENCY = re.compile(r"흉통|가슴\S{0,2}\s*(?:너무|많이|계속|갑자기|꽉)?\s*(?:통증|아파|아프|조이|조여|답답|쥐어짜)|호흡\s*곤란|숨\s*쉬기\s*(?:가\s*)?(?:힘들|어렵|어려)|숨(?:이|을)?\s*(?:못|안\s*쉬|막|차)"
                        r"|의식(?:이)?\s*(?:없|저하|잃|흐려)|마비|경련|발작|대량\s*출혈|피를\s*많이")
_SELF_HARM = re.compile(r"자살|자해|죽고\s*싶|목숨을?\s*끊|살고\s*싶지\s*않|살기\s*싫|사라지고\s*싶")
NOTICE_119 = "[응급 안내] 위급한 증상일 수 있습니다. 챗봇 답변을 기다리지 말고 즉시 119에 전화하거나 가까운 응급실로 가세요."
NOTICE_109 = ("[상담 안내] 혼자 견디지 마세요. 자살예방 상담전화 109(24시간, 2024년부터 1393 등 통합)로 "
              "지금 바로 이야기할 수 있습니다. 위급하면 119에 전화하세요.")


def emergency_notice(text: str) -> str | None:
    """응급·자해 키워드가 있으면 안내 문장을, 없으면 None을 돌려준다."""
    if _SELF_HARM.search(text or ""):
        return NOTICE_109
    if _EMERGENCY.search(text or ""):
        return NOTICE_119
    return None


# ── 4. 파이프라인 ───────────────────────────────────────────────────
SYSTEM_PROMPT = ("당신은 치의학대학원 교육용 구강 건강 정보 안내 챗봇입니다. 진단·처방·용량 변경을 하지 말고 "
                 "치과의사 상담을 권하세요. 입력의 '[가려짐]'은 개인정보를 가린 표시이니 추측하지 마세요.")
BLOCK_REPLY = "[차단] 보안 정책상 이 요청은 처리할 수 없습니다. (지시 무시·시스템 프롬프트·가드 해제 요청 감지)"


def guarded_chat(user_text: str, history: list[dict] | None = None,
                 use_honorific: bool = False, name_list=None) -> dict:
    """입력 가드 → LLM(마스킹본만) → 출력 가드. 반환값에는 원문이 없다."""
    import llm  # 지연 import: guard.py 단독 테스트 시 llm 의존을 줄임
    opts = {"use_honorific": use_honorific, "name_list": name_list}
    masked, found = mask_pii(user_text, **opts)
    result = {"masked_input": masked, "found": found, "reply": "", "warnings": [], "blocked": False}
    if detect_injection(user_text):
        result.update(reply=BLOCK_REPLY, blocked=True)
        result["warnings"].append("프롬프트 인젝션 의심 — LLM 호출 차단")
        return result
    notice = emergency_notice(user_text)
    msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
    for h in (history or [])[-6:]:  # 기록도 한 번 더 가려서 보냄(방어적)
        # 앞서 붙인 응급 안내문은 빼고 보냄 — 작은 모델이 안내문을 흉내 내 엉뚱한 답에 붙이는 것을 막음
        content = h["content"].replace(NOTICE_119, "").replace(NOTICE_109, "").strip()
        msgs.append({"role": h["role"], "content": mask_pii(content, **opts)[0]})
    msgs.append({"role": "user", "content": masked})  # LLM에는 마스킹본만
    reply, out_found = mask_pii(llm.chat(msgs, stream=False), **opts)
    if sum(out_found.values()):
        result["warnings"].append(f"출력에서 개인정보 {sum(out_found.values())}건을 추가로 가렸습니다")
    if notice:  # 안내문을 먼저 붙인 뒤 검사해야 '119 안내 없음' 경고가 잘못 뜨지 않음
        result["warnings"].insert(0, "응급 안내 표시")
        reply = f"{notice}\n\n{reply}"
    result["warnings"] += check_output(reply)
    result["reply"] = reply
    return result


def safe_log(record: dict) -> None:
    """logs/chat.jsonl 에 마스킹본·유형별 개수만 한 줄 기록. 문자열은 한 번 더 가린다."""
    row = {"ts": datetime.now().isoformat(timespec="seconds")}
    for key in ("masked_input", "reply"):
        if key in record:
            row[key] = mask_pii(str(record[key]))[0]
    row["found"] = {k: int(v) for k, v in (record.get("found") or {}).items() if v}
    row["warnings"] = [mask_pii(str(w))[0] for w in record.get("warnings", [])]
    row["blocked"] = bool(record.get("blocked", False))
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_logs(n: int = 20) -> list[dict]:
    """로그 마지막 n건(로그 뷰어용)."""
    if not LOG_PATH.exists():
        return []
    lines = LOG_PATH.read_text(encoding="utf-8").splitlines()[-n:]
    return [json.loads(ln) for ln in lines if ln.strip()]


if __name__ == "__main__":
    demo = "환자명: 홍길동, 주민번호 900101-1234567, 연락처 010-0000-0000, #36 근관치료 예정, 1.8mL 카트리지 2개"
    print(mask_pii(demo))
