"""
Phase 4 マルチペルソナエンジン（INV_13）
発言順序: シェフ(Chef) → 栄養士(Nutritionist)
各ペルソナ指定字数以内・チャット画面内にストリーミング出力
"""

import os
import threading
import time

from openai import OpenAI

PERSONA_MODEL = "gpt-4o-mini"

# OpenAI のクライアントは初めて使うときに作る（T7。import しただけでは作らない）
_client = None
_client_lock = threading.Lock()


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                _client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"), timeout=120)
    return _client

PERSONAS = [
    {
        "id": "chef",
        "name": "👨‍🍳 シェフからのアドバイス",
        "system": """あなたはプロのシェフです。
ユーザーの条件に合ったクレソン料理を1品選び、
料理名・材料・作り方・調理のポイントを
200字以内で具体的に説明してください。
家庭で作れるレベルで、明るく親しみやすいトーンで。""",
    },
    {
        "id": "nutritionist",
        "name": "🥗 栄養士からのひとこと",
        "system": """あなたは管理栄養士です。
シェフが紹介した料理について、
クレソンの栄養価（ビタミンC・K・鉄分）と
健康メリットを100字以内で一言添えてください。
簡潔に、ポジティブなトーンで。""",
    },
]


def generate_persona_stream(persona: dict, context: str):
    """1つのペルソナのストリーミング発言を生成するジェネレータ"""
    max_retries = 3
    for attempt in range(max_retries):
        try:
            stream = _get_client().chat.completions.create(
                model=PERSONA_MODEL,
                messages=[
                    {"role": "system", "content": persona["system"]},
                    {"role": "user", "content": context},
                ],
                stream=True,
                temperature=0.7,
                max_tokens=400,
            )
            for event in stream:
                if not event or not getattr(event, "choices", None):
                    continue
                delta = getattr(event.choices[0], "delta", None)
                token = getattr(delta, "content", None) if delta else None
                if token:
                    yield token
            return
        except Exception as e:
            if attempt < max_retries - 1:
                wait = 2 ** attempt * 3
                print(f"ペルソナ生成リトライ {attempt+1}/{max_retries}: {e}")
                time.sleep(wait)
            else:
                yield "（コメントの取得に失敗しました。もう一度お試しください）"
                print(f"ペルソナ生成失敗: {persona['id']} - 最大リトライ到達")


def build_persona_context(rag_context: str, conditions: dict) -> str:
    """
    ペルソナ（シェフ・栄養士）に渡す文脈を作る。両方に同じ文脈が渡る。

    T7 で追加した項目：
    - お客さんの質問（T6 の original_question）：「すき焼きで余った」などの一番の手がかり
    - 使わない食材（アレルギー）：締切までに答えがあったときだけ入る（バグ③）
    - 調理時間（インタビューの2問目）
    """
    lines = []
    if conditions.get("original_question"):
        lines.append(f"お客さんの質問：{conditions['original_question']}")

    condition_text = ""
    if conditions.get("person_count"):
        # 答えは「2人」の形が多いので、そのまま「人分」を付けると「2人人分」になっていた（T7で修正）
        count = str(conditions["person_count"]).strip().removesuffix("人分").removesuffix("人")
        condition_text += f"人数：{count}人分。"
    if conditions.get("genre"):
        condition_text += f"ジャンル：{conditions['genre']}。"
    if conditions.get("usage"):
        condition_text += f"用途：{conditions['usage']}。"
    if conditions.get("cooking_time"):
        condition_text += f"調理時間：{conditions['cooking_time']}。"
    lines.append(f"ユーザーの条件：{condition_text}")

    if conditions.get("allergy"):
        lines.append(f"【必ず守ること】次の食材は使わないこと：{conditions['allergy']}")

    return "\n".join(lines) + f"""

クレソン料理データベースの参考情報：
{rag_context}
"""


def generate_multi_persona_report(rag_context: str, conditions: dict):
    """
    INV_13: Chef→Nutritionistの順でストリーミング出力する
    各ペルソナの発言をSSE形式で逐次yieldする
    """
    context = build_persona_context(rag_context, conditions)

    # レポート作成中メッセージを最初に送信
    yield "data: 🌿 **レポートを作成中です...少々お待ちください**\n\n"
    yield "data: \n\n"

    for persona in PERSONAS:
        header = f"\n\n**{persona['name']}**\n"
        yield f"data: {header}\n\n"

        # 以前はペルソナの間に time.sleep(1)・time.sleep(5) を入れていたが、
        # レポートは裏のスレッドでまとめて作るので待つ意味が無く、INV_16（90秒）を圧迫するだけだった（T7で削除）
        for token in generate_persona_stream(persona, context):
            yield f"data: {token}\n\n"
