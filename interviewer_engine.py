"""
Phase 4b インタビュアーエンジン（INV_17）
レポート生成中のみ動作し、最大2問の追加質問を行う
質問テーマ優先順位：アレルギー → 調理時間 or 冷蔵庫食材
"""

import os
import threading

from openai import OpenAI

# OpenAI のクライアントは初めて使うときに作る（T7）。
# 以前は import した瞬間に作っていたため、APIキーが無い環境（テストなど）では import だけで失敗していた。
_client = None
_client_lock = threading.Lock()


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                _client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"), timeout=30)
    return _client


# 質問の順番には意味がある：アレルギーを必ず1問目にする（INV_17）。
# レポート生成はアレルギーの回答を締切まで待つので、最初に聞かないと待ち時間が無駄になる（design.md §3）。
INTERVIEW_QUESTIONS = [
    {
        "id": "allergy",
        "question": "アレルギーや苦手な食材はありますか？（例：卵・ナッツ・なし）",
        "condition_key": "allergy",
    },
    {
        "id": "cooking_time",
        "question": "調理時間はどのくらいかけられますか？（例：15分・30分・1時間）",
        "condition_key": "cooking_time",
    },
]


def get_next_interview_question(interview_conditions: dict) -> dict | None:
    """
    未収集のインタビュー条件のうち最初の1つを返す。
    全条件収集済みまたは2問完了の場合はNoneを返す（INV_17）。
    """
    asked_count = len(interview_conditions)
    if asked_count >= 2:
        return None

    for q in INTERVIEW_QUESTIONS:
        if q["condition_key"] not in interview_conditions:
            return q
    return None


# 「アレルギーは無い」という意味の答え。これらは食材の制約にしない
NO_ALLERGY_ANSWERS = {"なし", "無し", "ない", "無い", "特になし", "特に無し", "ありません", "大丈夫", "none", "no"}


def parse_allergy(answer: str | None) -> str | None:
    """アレルギーの答えを、レポートの制約（使わない食材）に変える。「なし」や空欄なら None"""
    if not answer:
        return None
    text = answer.strip().rstrip("。！!")
    if not text or text.lower() in NO_ALLERGY_ANSWERS:
        return None
    return text


def build_enhanced_conditions(
    base_conditions: dict,
    interview_conditions: dict
) -> dict:
    """
    基本条件とインタビュー条件をマージして
    レポート生成に渡す強化版条件を構築する
    """
    enhanced = base_conditions.copy()
    enhanced.update(interview_conditions)
    # アレルギーは「なし」なら消し、それ以外は使わない食材として残す
    allergy = parse_allergy(interview_conditions.get("allergy"))
    if allergy:
        enhanced["allergy"] = allergy
    else:
        enhanced.pop("allergy", None)
    return enhanced


def generate_interviewer_response(
    question: str,
    user_answer: str,
    interview_conditions: dict
) -> str:
    """
    ユーザーの回答に対して自然な橋渡しコメントを生成する
    次の質問への導線として使用する
    """
    asked_count = len(interview_conditions)
    if asked_count >= 2:
        return "ありがとうございます🌿レポートの準備ができたらお知らせします！"

    response = _get_client().chat.completions.create(
        model="gpt-4o-mini",
        messages=[{
            "role": "system",
            "content": """あなたはクレソン料理AIのインタビュアーです。
ユーザーの回答に対して、1〜2文の自然なコメントをしてください。
明るく親しみやすいトーンで、次の質問への橋渡しをしてください。
絵文字を1つ使ってください。"""
        }, {
            "role": "user",
            "content": f"質問：{question}\nユーザーの回答：{user_answer}"
        }],
        max_tokens=100,
        temperature=0.7,
    )
    return response.choices[0].message.content or "なるほど！ありがとうございます🌿"
