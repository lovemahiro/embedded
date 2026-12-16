"""Local integration tests. No board, model, real visitor data or external network."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import urlopen, Request

import desk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"orange-hall"))
tmp = tempfile.TemporaryDirectory()
with patch.dict(os.environ, ORANGE_HALL_DB=str(Path(tmp.name)/"test.db")):
    import server


class Desk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.url = "http://127.0.0.1:%d" % cls.service.server_port
        threading.Thread(target=cls.service.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.service.shutdown()
        cls.service.server_close()
        tmp.cleanup()

    def ask(self, q):
        with urlopen(self.url+"/ask?"+urlencode({"q":q}), timeout=5) as response:
            return json.load(response)

    def test_sources_and_outages(self):
        with patch.object(server,"llm_chat",side_effect=ConnectionRefusedError()) as chat:
            calls = 0
            for group,q,expected,_ in desk.cases():
                with self.subTest(q=q):
                    result = self.ask(q)
                    mode = "route" if group=="导航" else "fallback" if expected else "no-match"
                    if mode=="fallback" and (expected in server.VERBATIM or server.ASKS_MATERIALS.search(q)):
                        mode = "catalog"
                        self.assertIn(desk.DATA["faq"][int(expected[1:])-1]["answer"],result["answer"])
                    self.assertEqual(result["mode"],mode)
                    self.assertEqual([r["id"] for r in result["sources"]], [expected] if expected else [])
                    if mode=="fallback":
                        calls += 1
                        self.assertIsNone(result["answer"])
                        self.assertEqual(result["error"],"unreachable")
            self.assertEqual(chat.call_count,calls)
            self.assertGreater(calls,30)
            self.assertEqual(self.ask(" ")["mode"],"empty")

    def test_record_once_and_read_generated_answer(self):
        before = server.admin.stats_overview()["total"]
        question = {"q":"学生证弄丢了","preview":True}
        def post(path,payload):
            with urlopen(Request(self.url+path,json.dumps(payload).encode(),
                                 {"Content-Type":"application/json"}),timeout=5) as response:
                return json.load(response)
        post("/search",question)
        answer = "请先向辅导员登记。"
        with patch.object(server,"llm_chat",return_value={"message":{"content":answer}}):
            body=post("/ask",{"q":question["q"]})
        self.assertEqual(server.admin.stats_overview()["total"],before+1)
        self.assertEqual(body["sources"][0]["id"],"Q10")
        with patch.dict(server.engines,tts=unittest.mock.Mock()):
            tts=server.engines["tts"]
            tts.encode.return_value=b"audio"
            with urlopen(self.url+"/voice/"+body["voice"]) as response:
                self.assertEqual(response.read(),b"audio")
            tts.encode.assert_called_once_with(answer)

    def test_speech_context(self):
        correct=server.speech.correct_transcript
        for text in ("推送通知","申请推送通知","他很有建树","今天怎么叫车"):
            self.assertEqual(correct(text),text)
        self.assertEqual(correct("图书馆怎么建树"),"图书馆怎么借书")
        self.assertEqual(correct("怎么打应成绩单"),"怎么打印成绩单")

    def test_reordered_words(self):
        for q,want in (("丢了学生证","Q10"),("学生证弄丢了","Q10"),("校园卡怎么补办","Q07"),
                       ("捡回校园卡如何解挂","Q22"),("退宿需要学生证吗","Q26"),("q7","Q07")):
            self.assertEqual(server.kb.search(q)[0]["id"],want,q)

    def test_campus_hotlines_and_hours(self):
        for q,want,snippet in (
            ("学校医院电话是多少", "Q31", "027-87860274"),
            ("校医院就诊时间", "Q31", "24 小时急诊"),
            ("图书馆几点开门", "Q32", "8:00—22:00"),
            ("食堂几点营业", "Q33", "6:30—9:00"),
            ("保卫处电话是多少", "Q34", "027-87651110"),
            ("网络信息中心电话", "Q35", "027-87297533"),
        ):
            res = self.ask(q)
            self.assertEqual(res["mode"], "catalog", q)
            self.assertEqual(res["sources"][0]["id"], want, q)
            self.assertIn(snippet, res["answer"], q)
        for q in ("附近酒店电话是多少", "今天食堂菜单", "校园卡补办多少钱"):
            self.assertEqual(self.ask(q)["mode"], "no-match", q)


if __name__=="__main__":
    unittest.main()
