"""
pytest 全体の共通設定。

persona_engine.py などは import した瞬間に OpenAI クライアントを作るため、
API キーの環境変数が無いと、テストを集める段階で失敗してしまう。
そこで、テスト用のダミー値を「最初に」入れておく。

- 実際の API は呼ばない（各テストは呼び出し部分をモックしている）。
- setdefault を使うので、CI で明示的に設定された値があればそちらを優先する。
- load_dotenv() は設定済みの環境変数を上書きしないため、開発者の PC に本物の
  .env があっても、テスト中はダミー値が使われる（本物の API を誤って呼ばない）。

※ T7（#27）で、persona_engine・interviewer_engine のクライアントは「初めて使うとき」に
  作る形に変わり、import だけでは失敗しなくなった。ダミー値は、テスト中に誤って本物の
  キーで API を呼ばないための安全策として残している。
"""
import os

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-ci")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-dummy-not-a-real-key")
os.environ.setdefault("ZAI_API_KEY", "test-dummy-not-a-real-key")
