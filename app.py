"""app.py — 14주차 개인정보 마스킹 가드레일 챗봇 (완성본)

실행:  streamlit run app.py
- 탭 1 가드레일 챗봇 / 탭 2 원문 vs 마스킹 비교 / 탭 3 로그 뷰어
- 세션 상태(st.session_state)에는 원문을 저장하지 않고 마스킹본만 저장합니다.
"""
import streamlit as st

import guard
import llm

st.set_page_config(page_title="14주차 PII 가드레일", page_icon="🛡️", layout="wide")
DISCLAIMER = "교육용 — 진료 판단에 사용 금지 · 모든 예시 개인정보는 가상값입니다."


def sidebar() -> tuple[bool, list[str] | None]:
    """사이드바: 탐지 옵션 토글 + PROVIDER 배지."""
    with st.sidebar:
        st.header("가드레일 설정")
        hon = st.toggle("호칭 기반 이름 탐지(OOO 님/씨/환자)", value=False,
                        help="'임플란트 환자'의 '임플란트'처럼 오탐이 생길 수 있습니다.")
        use_list = st.toggle("등록 환자 명단(합성) 사용", value=True)
        names = guard.load_name_list() if use_list else None
        st.caption(f"명단 {len(names or [])}명 · data/patient_names.txt")
        st.markdown(f"**PROVIDER** `{llm.get_provider()}`")
        st.caption("mock 모드는 받은 문장을 그대로 인용합니다 → LLM에 마스킹본만 가는지 확인")
    return hon, names


def show_guard_result(found: dict, warnings: list[str], blocked: bool) -> None:
    """응답 아래 '가드레일 결과' 펼침 상자."""
    with st.expander("가드레일 결과"):
        hits = {guard.LABELS[k]: v for k, v in found.items() if v}
        st.write("가린 개인정보:", hits or "없음")
        if blocked:
            st.error("프롬프트 인젝션 의심으로 LLM 호출을 막았습니다.")
        for w in warnings:
            st.warning(w)


def tab_chat(hon: bool, names) -> None:
    """탭 1: 가드레일 챗봇. 기록에는 마스킹본만 남긴다."""
    st.session_state.setdefault("messages", [])
    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m["role"] == "assistant":
                show_guard_result(m["found"], m["warnings"], m["blocked"])
    user_text = st.chat_input("예) 환자명: 홍길동, 주민번호 900101-1234567, #36 근관치료 후 계속 아파요")
    if not user_text:
        return
    history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages]
    try:
        res = guard.guarded_chat(user_text, history, use_honorific=hon, name_list=names)
    except Exception as e:  # Ollama 미실행·키 오류·시간 초과 등 — 원문은 화면·로그에 남기지 않음
        st.error(llm.error_message(e))
        return
    guard.safe_log(res)  # 로그에는 마스킹본·개수만
    st.session_state.messages.append({"role": "user", "content": res["masked_input"]})
    st.session_state.messages.append({"role": "assistant", "content": res["reply"],
                                      "found": res["found"], "warnings": res["warnings"],
                                      "blocked": res["blocked"]})
    st.rerun()


SAMPLE = ("[한빛치과병원(가상) 진료 메모]\n환자명: 홍길동 (차트번호: 12345678)\n"
          "주민번호 900101-1234567, 연락처 010-0000-0000\n보호자 김철수 님 hong@example.com\n"
          "진료일 2024-01-15, #36 근관치료 예정, 치주낭 4mm, 2% 리도카인 1.8mL 카트리지 1개")


def tab_compare(hon: bool, names) -> None:
    """탭 2: 원문(하이라이트) vs 마스킹본 비교 + 유형별 개수."""
    text = st.text_area("테스트 문장(가상값만 입력하세요)", SAMPLE, height=130)
    masked, found = guard.mask_pii(text, use_honorific=hon, name_list=names)
    left, right = st.columns(2)
    left.markdown("**원문 (매치 하이라이트 · 화면에만 표시)**")
    left.markdown(guard.highlight(text, use_honorific=hon, name_list=names), unsafe_allow_html=True)
    right.markdown("**마스킹본 (LLM·로그로 가는 문장)**")
    right.code(masked, language=None)
    cols = st.columns(4)
    for i, key in enumerate(guard.PRIORITY):
        cols[i % 4].metric(guard.LABELS[key], found[key])


def tab_logs() -> None:
    """탭 3: logs/chat.jsonl 마지막 20건."""
    rows = guard.read_logs(20)
    st.caption(f"{guard.LOG_PATH.name} · 최근 {len(rows)}건 — 원문이 없고 마스킹본·개수만 있는지 확인하세요")
    if not rows:
        st.info("아직 로그가 없습니다. 탭 1에서 대화를 해 보세요.")
    for r in reversed(rows):
        st.json(r, expanded=False)


def main() -> None:
    st.title("🛡️ 개인정보 마스킹 가드레일")
    hon, names = sidebar()
    t1, t2, t3 = st.tabs(["가드레일 챗봇", "원문 vs 마스킹 비교", "로그 뷰어"])
    with t1:
        tab_chat(hon, names)
    with t2:
        tab_compare(hon, names)
    with t3:
        tab_logs()
    st.divider()
    st.caption(DISCLAIMER)


main()
