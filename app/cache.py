"""
レポートの状態とインタビュー回答の保存先（プロセス内のキャッシュ）。

1件の形（キー＝session_id。INV_18：お客さんごとに分ける）：
    {
        "status": "generating" | "done" | "failed",
        "report": "レポート本文",
        "interview": {"allergy": "卵", "cooking_time": "30分"},   # T7で追加
    }

【なぜ session ではなくここに置くのか（バグ③）】
Flask の session はブラウザの Cookie に入る。レポートを作る別スレッドからは見えないので、
以前はアレルギーの回答がレポートに届かなかった。サーバー側のここに置けば、生成スレッドから読める。

【update を使う理由】
生成スレッド（status・report を書く）と /interviewer（interview を書く）が同じ1件を同時に書き換える。
「読む→書き換える→保存」の間に相手の書き込みが入ると、片方の変更が消える。
そこで update はロックの中で読み書きし、渡された項目だけを上書きする（他の項目は残す）。

※ プロセス内の保存なので、gunicorn は --workers 1 が前提（INV_4）。
"""
import threading

try:
    from cachelib import SimpleCache as _SimpleCache
except ImportError:  # cachelib が無い環境でも動くように（テスト・ローカル用）
    _SimpleCache = None


class _DictBackend:
    def __init__(self, default_timeout):
        self.default_timeout = default_timeout
        self._store = {}

    def set(self, key, value, timeout=None):
        self._store[key] = value

    def get(self, key):
        return self._store.get(key)

    def delete(self, key):
        self._store.pop(key, None)


class ReportCache:
    def __init__(self, default_timeout=1800):
        if _SimpleCache is not None:
            self._cache = _SimpleCache(default_timeout=default_timeout)
        else:
            self._cache = _DictBackend(default_timeout)
        self._lock = threading.Lock()

    def set(self, key, value):
        with self._lock:
            self._cache.set(key, value, timeout=self._cache.default_timeout)

    def get(self, key, default=None):
        result = self._cache.get(key)
        return result if result is not None else default

    def delete(self, key):
        with self._lock:
            self._cache.delete(key)

    def update(self, key, **changes) -> dict:
        """1件のうち、渡された項目だけを上書きする（無ければ新しく作る）。更新後の1件を返す"""
        with self._lock:
            current = self._cache.get(key) or {}
            updated = {**current, **changes}
            self._cache.set(key, updated, timeout=self._cache.default_timeout)
            return updated

    def set_interview_answer(self, key, condition_key: str, answer: str) -> dict:
        """インタビューの回答を1つ保存する。保存後のインタビュー回答の全体を返す"""
        with self._lock:
            current = self._cache.get(key) or {}
            interview = {**current.get("interview", {}), condition_key: answer}
            self._cache.set(key, {**current, "interview": interview},
                            timeout=self._cache.default_timeout)
            return interview


report_cache = ReportCache()
