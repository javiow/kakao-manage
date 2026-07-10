import os
import re

from dotenv import load_dotenv
from flask import Flask, render_template, request
from google import genai

load_dotenv()

MODEL_ID = "gemini-3.1-flash-lite"  # 무료 등급 한도가 여유로운 경량 모델. 품질이 더 필요하면 "gemini-3.5-flash" 등으로 교체

SYSTEM_PROMPT = (
    "당신은 이 채팅방의 방장을 돕는 어시스턴트입니다. "
    "아래 채팅 로그를 분석해서 한국어로 다음 세 가지를 정리해주세요:\n"
    "1. 전체 요약\n"
    "2. 주요 논의 사항\n"
    "3. 액션 아이템 (담당자와 기한이 언급되었다면 함께 표기)\n"
    "마크다운 형식으로 보기 좋게 정리해주세요."
)

MESSAGE_RE = re.compile(r"^\[(.+?)\]\s*\[(오전|오후)\s*(\d{1,2}):(\d{2})\]\s*(.*)$")
DATE_SEP_RE = re.compile(r"^-+\s*(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일\s*\S*요일\s*-+$")
SYSTEM_EVENT_RE = re.compile(r".*(나갔습니다|들어왔습니다|초대했습니다|삭제되었습니다)\.?\s*$")

app = Flask(__name__)


def decode_with_fallback(raw_bytes):
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw_bytes.decode("cp949")


def parse_kakao_txt(text):
    """카카오톡 PC 내보내기 .txt를 [{date, time, sender, message}, ...] 리스트로 변환."""
    messages = []
    current_date = None
    pending = None  # {"sender", "ampm", "hour", "minute", "lines": [...]}

    def flush():
        nonlocal pending
        if pending:
            message = "\n".join(pending["lines"]).strip()
            if message:
                messages.append(
                    {
                        "date": current_date,
                        "time": f"{pending['ampm']} {pending['hour']}:{pending['minute']:02d}",
                        "sender": pending["sender"],
                        "message": message,
                    }
                )
        pending = None

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()

        date_match = DATE_SEP_RE.match(stripped)
        if date_match:
            flush()
            y, m, d = date_match.groups()
            current_date = f"{y}-{int(m):02d}-{int(d):02d}"
            continue

        msg_match = MESSAGE_RE.match(line)
        if msg_match:
            flush()
            sender, ampm, hour, minute, first_text = msg_match.groups()
            pending = {
                "sender": sender,
                "ampm": ampm,
                "hour": int(hour),
                "minute": int(minute),
                "lines": [first_text],
            }
            continue

        if stripped and SYSTEM_EVENT_RE.match(stripped):
            flush()
            messages.append(
                {"date": current_date, "time": "", "sender": "[시스템]", "message": stripped}
            )
            continue

        if pending is not None:
            pending["lines"].append(line)
        # 그 외(대화 시작 전 헤더 줄 등)는 무시

    flush()
    return messages


@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "GET":
        return render_template("index.html")

    uploaded_file = request.files.get("chat_file")
    if not uploaded_file or uploaded_file.filename == "":
        return render_template("index.html", error="파일을 선택해주세요.")

    text = decode_with_fallback(uploaded_file.read())
    messages = parse_kakao_txt(text)

    if not messages:
        return render_template(
            "index.html",
            error="메시지를 하나도 인식하지 못했습니다. 카카오톡 PC 내보내기 형식의 .txt 파일이 맞는지 확인해주세요.",
        )

    exclude_system = request.form.get("exclude_system") == "on"
    analysis_messages = [
        m for m in messages if not (exclude_system and m["sender"] == "[시스템]")
    ]

    if not os.environ.get("GEMINI_API_KEY"):
        return render_template(
            "index.html",
            error="GEMINI_API_KEY 환경 변수가 설정되어 있지 않습니다. 서버 실행 전에 환경 변수를 설정해주세요.",
        )

    transcript = "\n".join(
        f"[{m['date']} {m['time']}] {m['sender']}: {m['message']}"
        for m in analysis_messages
    )

    try:
        client = genai.Client()
        interaction = client.interactions.create(
            model=MODEL_ID,
            system_instruction=SYSTEM_PROMPT,
            input=transcript,
        )
        result_text = interaction.output_text
    except Exception as e:
        return render_template("index.html", error=f"분석 중 오류가 발생했습니다: {e}")

    return render_template(
        "index.html",
        result=result_text,
        message_count=len(messages),
        analyzed_count=len(analysis_messages),
        preview=messages[:15],
    )


if __name__ == "__main__":
    app.run(debug=True)
