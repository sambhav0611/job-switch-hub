from worker.jobhub.gemini import Gemini


class Resp:
    def __init__(self, code, body=None):
        self.status_code, self._b, self.ok, self.text = code, body or {}, code < 400, "err"

    def json(self):
        return self._b


class Sess:
    def __init__(self, codes):
        self.codes, self.calls = codes, []

    def post(self, url, headers=None, json=None, timeout=0):
        self.calls.append((url, headers))
        c = self.codes.pop(0)
        return Resp(c, {"candidates": [{"content": {"parts": [{"text": '[{"jobid":"1","score":77}]'}]}}]} if c == 200 else None)


def test_404_falls_through_to_next_model_and_key_stays_out_of_url():
    s = Sess([404, 200])
    g = Gemini("SECRETKEY", session=s, sleep=lambda *_: None)
    assert g._call("p") == {"1": 77}
    assert "gemini-2.5-flash:" in s.calls[0][0] and "gemini-flash-latest:" in s.calls[1][0]
    assert all("SECRETKEY" not in u and h["x-goog-api-key"] == "SECRETKEY" for u, h in s.calls)
    assert g.model == "gemini-flash-latest"


def test_all_models_404_gives_clear_error():
    g = Gemini("k", session=Sess([404] * 9), sleep=lambda *_: None)
    try:
        g._call("p")
        raise AssertionError
    except RuntimeError as e:
        assert "GEMINI_MODEL" in str(e)
