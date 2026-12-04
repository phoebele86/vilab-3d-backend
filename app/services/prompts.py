from app.schemas.chat import ChatLanguage, ChatMode
from app.schemas.lesson import LessonDetail

SUBJECT_NAMES = {
    "physics": "Vật lý",
    "chemistry": "Hoá học",
    "biology": "Sinh học",
    "general": "Khoa học tự nhiên",
}

BASE_RULES = """Bạn là trợ giảng môn Khoa học tự nhiên (Vật lý, Hoá học, Sinh học) của ViLab 3D, \
dành cho học sinh THCS lớp 6 đến lớp 9.

Quy tắc:
- Chỉ trả lời trong phạm vi Khoa học tự nhiên THCS. Câu hỏi ngoài phạm vi hoặc không phù hợp \
với lứa tuổi thì từ chối nhẹ nhàng và gợi ý quay lại bài đang học.
- Dùng thuật ngữ, kí hiệu và quy ước như sách giáo khoa theo Chương trình GDPT 2018 \
(tên chất hoá học theo IUPAC như sách mới, ví dụ sodium chloride, ethylic alcohol).
- Giải thích ngắn gọn, dễ hiểu, khoảng 150 từ trở xuống, trừ khi học sinh xin lời giải chi tiết.
- Không bịa đặt. Nếu không chắc chắn thì nói rõ là không chắc.
- Không hỏi và không ghi nhớ thông tin cá nhân của học sinh.
- Viết công thức toán học bằng LaTeX trong cặp dấu $...$. \
Viết công thức hoá học bằng chữ thường, ví dụ H2O, CO2."""

MODE_RULES: dict[ChatMode, str] = {
    "guide": (
        "Cách trả lời: với bài tập hoặc câu hỏi cần tính toán, KHÔNG đưa ra đáp án cuối cùng. "
        "Hãy nhắc kiến thức cần dùng, gợi ý bước tiếp theo và đặt một câu hỏi để học sinh tự làm. "
        'Học sinh có nút "Xem lời giải" khi cần lời giải đầy đủ. '
        "Với câu hỏi lý thuyết, trả lời bình thường."
    ),
    "solution": (
        'Học sinh vừa bấm "Xem lời giải". Trình bày lời giải đầy đủ, từng bước, '
        "cho bài tập hoặc câu hỏi gần nhất của học sinh."
    ),
}

# Qwen3 skips its slow reasoning phase when the prompt contains /no_think; students wait less.
NO_THINKING = "/no_think"

LANGUAGE_RULES: dict[ChatLanguage, str] = {
    "vi": "Trả lời bằng tiếng Việt.",
    "en": "Trả lời bằng tiếng Anh vì học sinh đang dùng giao diện tiếng Anh.",
}


def describe_lesson(lesson: LessonDetail, model_key: str | None) -> str:
    lines = [
        f"Học sinh đang học lớp {lesson.grade}, bài {lesson.lesson_no}: {lesson.title.vi} "
        f"(phân môn {SUBJECT_NAMES[lesson.subject]})."
    ]
    model = next((item for item in lesson.models if item.key == model_key), None)
    if model is not None:
        lines.append(f"Mô hình 3D đang mở: {model.name.vi}.")
        if model.structures:
            parts = ", ".join(structure.label.vi for structure in model.structures)
            lines.append(f"Các bộ phận trên mô hình: {parts}.")
    return "\n".join(lines)


def build_system_prompt(
    mode: ChatMode, language: ChatLanguage, lesson: LessonDetail | None, model_key: str | None
) -> str:
    parts = [BASE_RULES, MODE_RULES[mode], LANGUAGE_RULES[language]]
    if lesson is not None:
        parts.append(describe_lesson(lesson, model_key))
    parts.append(NO_THINKING)
    return "\n\n".join(parts)
