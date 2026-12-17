"""Local integration tests. No board, model, real visitor data or external network."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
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

    def test_building_offices_rag_and_fallback(self):
        # 1. Offline fallback still answers building-level office queries & returns building_key
        with patch.object(server, "llm_chat", side_effect=ConnectionRefusedError()):
            res = self.ask("立德楼有哪些办事处？")
            self.assertEqual(res["mode"], "catalog")
            self.assertEqual(res["building_key"], "lide")
            self.assertGreaterEqual(len(res["sources"]), 4)
            self.assertIn("学生事务大厅", res["answer"])

            huzheng = self.ask("保卫处户政室怎么办户口迁移")
            self.assertEqual(huzheng["mode"], "catalog")
            self.assertEqual(huzheng["building_key"], "guard")
            self.assertIn("027-87398030", huzheng["answer"])

        # 2. Online LLM (e.g. Qwen3-8B) synthesizes multi-office RAG + forwards multi-turn history
        captured = {}
        def fake_chat(messages, num_predict=280, *, structured=False):
            captured["messages"] = messages
            return {"message": {"content": "立德楼1楼是学生事务大厅，2楼是心理健康教育中心，301室是本科生招生办公室。"}}
        with patch.object(server, "llm_chat", side_effect=fake_chat):
            req = Request(
                self.url + "/ask",
                json.dumps({
                    "q": "立德楼有哪些办事处？",
                    "history": [{"q": "我在鉴主教学楼", "a": "收到"}]
                }).encode(),
                {"Content-Type": "application/json"},
            )
            with urlopen(req, timeout=5) as response:
                body = json.load(response)
            self.assertEqual(body["mode"], "rag")
            self.assertEqual(body["building_key"], "lide")
            self.assertIn("301", body["answer"])
            self.assertTrue(any("我在鉴主教学楼" in m["content"] for m in captured["messages"]))

    def test_hybrid_vector_and_soft_guide(self):
        # 1. Semantic vector hit resolves paraphrased query with zero literal overlap
        with patch.object(server.embed.INDEX, "ready", return_value=True), \
             patch.object(server.embed.INDEX, "search", return_value=[("OF18", 0.82)]), \
             patch.object(server, "llm_chat", side_effect=ConnectionRefusedError()):
            res = self.ask("头晕嗓子疼想量体温")
            self.assertEqual(res["building_key"], "hospital")
            self.assertIn("027-87860274", res["answer"])

        # 2. Soft campus guidance works for uncatalogued campus topics & blocks fabricated phones
        with patch.object(server, "llm_chat", return_value={"message": {
            "content": "本地资料暂未收录具体细则。实验室门禁权限一般由所在学院实验中心或导师审批开通，建议先联系导师或学院实验办确认。"
        }}):
            res = self.ask("实验室门禁权限怎么开通")
            self.assertEqual(res["mode"], "guide")
            self.assertIn("暂未收录", res["answer"])

        with patch.object(server, "llm_chat", return_value={"message": {
            "content": "本地资料暂未收录具体细则，请拨打 027-99999999 咨询。"
        }}):
            res = self.ask("实验室门禁权限怎么开通")
            self.assertEqual(res["mode"], "no-match")

        # 3. False BM25 collisions on uncatalogued campus topics are dropped cleanly
        for q in ("怎么申请加入学生社团？", "本科生怎么联系导师做科研？"):
            with patch.object(server, "llm_chat", side_effect=ConnectionRefusedError()):
                self.assertEqual(self.ask(q)["mode"], "no-match", q)

        # 4. Paraphrased medical query returns Q31 instead of bare route
        med = self.ask("我发烧了想打针看病去哪？")
        self.assertEqual(med["mode"], "catalog")
        self.assertEqual(med["sources"][0]["id"], "Q31")

        # 5. Pronoun follow-up carries over previous turn's office subject
        with patch.object(server, "llm_chat", side_effect=ConnectionRefusedError()):
            req = Request(
                self.url + "/ask",
                json.dumps({
                    "q": "那它电话是多少，几点上班？",
                    "history": [{"q": "保卫处户政室在哪？", "a": "在保卫处办公楼。"}]
                }).encode(),
                {"Content-Type": "application/json"},
            )
            with urlopen(req, timeout=5) as res:
                follow = json.load(res)
            self.assertEqual(follow["building_key"], "guard")
            self.assertIn("027-87398030", follow["answer"])

    def test_sse_stream_and_admin_offices_and_stats(self):
        # 1. SSE streaming on POST /ask with Accept: text/event-stream
        def fake_stream(messages, num_predict=280):
            yield "立德楼1楼"
            yield "是学生事务大厅，"
            yield "2楼是心理健康教育中心。"
        with patch.object(server, "llm_chat_stream", side_effect=fake_stream):
            req = Request(
                self.url + "/ask",
                json.dumps({"q": "立德楼有哪些办事处？", "stream": True}).encode(),
                {"Content-Type": "application/json", "Accept": "text/event-stream"},
            )
            with urlopen(req, timeout=5) as res:
                self.assertIn("text/event-stream", res.headers.get("Content-Type", ""))
                raw = res.read().decode("utf-8")
        self.assertIn("event: meta", raw)
        self.assertIn("event: delta", raw)
        self.assertIn("event: done", raw)
        done_line = [l for l in raw.splitlines() if l.startswith("data:")][-1][5:].strip()
        done = json.loads(done_line)
        self.assertEqual(done["mode"], "rag")
        self.assertEqual(done["building_key"], "lide")
        self.assertIn("心理健康教育中心", done["answer"])
        self.assertTrue(done["voice"].startswith("reply-"))

        # 2. Admin office batch import, live search, delete, and system/unanswered stats
        item = {
            "id": "OF99", "area": "jh", "building_key": "jh2", "building": "鉴二教学楼",
            "floor_room": "1楼108室", "office": "测试创新实验室服务处",
            "duties": "提供创客设备借用与测试指导", "hours": "工作日 9:00-17:00",
            "phone": "027-87009999", "aliases": ["创客设备借用"]
        }
        req = Request(
            self.url + "/admin/api/offices",
            json.dumps({"items": [item]}).encode(),
            {"Content-Type": "application/json"},
        )
        with urlopen(req, timeout=5) as res:
            self.assertEqual(json.load(res)["saved"], 1)
        with urlopen(self.url + "/offices", timeout=5) as res:
            ids = [o["id"] for o in json.load(res)["offices"]]
            self.assertIn("OF99", ids)
        with patch.object(server, "llm_chat", side_effect=ConnectionRefusedError()):
            found = self.ask("创客设备借用在哪里办")
            self.assertEqual(found["building_key"], "jh2")
            self.assertIn("108室", found["answer"])
        with urlopen(Request(self.url + "/admin/api/offices/OF99", method="DELETE"), timeout=5) as res:
            self.assertTrue(json.load(res)["ok"])
        with urlopen(self.url + "/admin/api/stats", timeout=5) as res:
            stats = json.load(res)
            self.assertIn("unanswered", stats)
            self.assertIn("system", stats)
            self.assertEqual(stats["system"]["offices"], 20)

    def test_visits_and_face_student_autofill(self):
        # 1. Anonymous footfall visit recording
        req = Request(
            self.url + "/presence/visit",
            json.dumps({"peak_count": 2, "duration_sec": 35}).encode(),
            {"Content-Type": "application/json"},
        )
        with urlopen(req, timeout=5) as res:
            self.assertTrue(json.load(res)["ok"])
        with urlopen(self.url + "/admin/api/stats", timeout=5) as res:
            visits = json.load(res)["visits"]
            self.assertGreaterEqual(visits["today"], 1)
            self.assertGreaterEqual(visits["avg_duration"], 1)

        # 2. Preview forwards ?since= and enroll forwards zero-upload frame_token
        with patch.object(server, "vision_request", return_value=(200, {"unchanged": True, "frame_ts": 12.5})) as mock_v:
            with urlopen(self.url + "/admin/api/students/preview?since=12.5", timeout=5) as res:
                prev = json.load(res)
            self.assertTrue(prev["unchanged"])
            self.assertEqual(mock_v.call_args.args[0], "/face/preview?since=12.5")

        vec_a = [1.0 if i == 0 else 0.0 for i in range(128)]
        vec_b = [1.0 if i == 1 else 0.0 for i in range(128)]
        enroll_resp = (200, {"found": True, "embedding": vec_a, "backend": "npu+sface-onnx", "npu_ms": 44.5, "face_ms": 18.2})
        with patch.object(server, "vision_request", return_value=enroll_resp) as mock_v:
            req = Request(
                self.url + "/admin/api/students",
                json.dumps({
                    "student_no": "20230001", "name": "测试同学A",
                    "dorm": "智园3号楼502室", "college": "计算机与人工智能学院",
                    "frame_token": "deadbeef12345678",
                }).encode(),
                {"Content-Type": "application/json"},
            )
            with urlopen(req, timeout=5) as res:
                created = json.load(res)
            self.assertTrue(created["ok"])
            self.assertEqual(mock_v.call_args.args[1], {"frame_token": "deadbeef12345678"})
            sid = created["student"]["id"]

        # List hides raw embedding
        with urlopen(self.url + "/admin/api/students", timeout=5) as res:
            items = json.load(res)["items"]
            self.assertEqual(len(items), 1)
            self.assertNotIn("embedding", items[0])

        # 3. Live /face/identify matches enrolled student & returns face_token for form auto-fill
        with patch.object(server, "vision_request", return_value=enroll_resp):
            req = Request(self.url + "/face/identify", b"{}", {"Content-Type": "application/json"})
            with urlopen(req, timeout=5) as res:
                ident = json.load(res)
            self.assertTrue(ident["matched"])
            self.assertEqual(ident["student"]["name"], "测试同学A")
            self.assertEqual(ident["student"]["dorm"], "智园3号楼502室")
            self.assertGreaterEqual(ident["similarity"], 0.99)
            face_tok = ident["face_token"]
            self.assertTrue(face_tok)

        # 3b. Self-service 证件申办 ticket (校园卡补办 & 学生证补办) bound to face_token + face ticket lookup/cancel
        with patch.dict(os.environ, ADMIN_TOKEN="test"):
            card_req = Request(
                self.url + "/tickets/create",
                json.dumps({
                    "kind": "证件申办",
                    "code": "A" * 20,
                    "face_token": face_tok,
                    "fields": {
                        "办理业务": "校园卡补办",
                        "学号": "20230001",
                        "姓名": "测试同学A",
                        "所属学院": "计算机与人工智能学院",
                        "办理原因": "校园卡不慎遗失，申请补办",
                    },
                }).encode(),
                {"Content-Type": "application/json"},
            )
            with urlopen(card_req, timeout=5) as res:
                card_ticket = json.load(res)
            self.assertEqual(card_ticket["kind"], "证件申办")
            self.assertEqual(card_ticket["state"], "待受理")
            self.assertIn("20230001", card_ticket["fields"]["刷脸核验"])

            # Staff transitions 证件申办: 待受理 -> 制证中 -> 可领取
            for prev_state, next_state, note in (
                ("待受理", "制证中", "已核验身份，开始制卡"),
                ("制证中", "可领取", "新卡已制好，请到立德楼1楼领取"),
            ):
                upd_req = Request(
                    self.url + "/admin/api/tickets/update",
                    json.dumps({
                        "id": card_ticket["id"], "previous": prev_state,
                        "state": next_state, "处理意见": note,
                    }).encode(),
                    {"Content-Type": "application/json", "X-Admin-Token": "test"},
                )
                with urlopen(upd_req, timeout=5) as res:
                    self.assertEqual(json.load(res)["state"], next_state)

            # Submit second ticket (学生证补办) and verify /face/tickets returns both + cancel works
            id_req = Request(
                self.url + "/tickets/create",
                json.dumps({
                    "kind": "证件申办",
                    "code": "B" * 20,
                    "face_token": face_tok,
                    "fields": {
                        "办理业务": "学生证补办",
                        "学号": "20230001",
                        "姓名": "测试同学A",
                        "所属学院": "计算机与人工智能学院",
                        "办理原因": "学生证遗失申请补办",
                    },
                }).encode(),
                {"Content-Type": "application/json"},
            )
            with urlopen(id_req, timeout=5) as res:
                id_ticket = json.load(res)

            mine_req = Request(
                self.url + "/face/tickets",
                json.dumps({"face_token": face_tok}).encode(),
                {"Content-Type": "application/json"},
            )
            with urlopen(mine_req, timeout=5) as res:
                mine = json.load(res)
            self.assertTrue(mine["matched"])
            self.assertEqual(len(mine["items"]), 2)
            self.assertEqual(mine["items"][0]["fields"]["办理业务"], "学生证补办")
            self.assertEqual(mine["items"][1]["state"], "可领取")

            cancel_req = Request(
                self.url + "/face/tickets/cancel",
                json.dumps({"face_token": face_tok, "id": id_ticket["id"]}).encode(),
                {"Content-Type": "application/json"},
            )
            with urlopen(cancel_req, timeout=5) as res:
                self.assertEqual(json.load(res)["item"]["state"], "已取消")

            # Logout invalidates face_token
            logout_req = Request(
                self.url + "/face/logout",
                json.dumps({"face_token": face_tok}).encode(),
                {"Content-Type": "application/json"},
            )
            with urlopen(logout_req, timeout=5) as res:
                self.assertTrue(json.load(res)["ok"])
            self.assertIsNone(server.resolve_face_session(face_tok))

            # Walk-up /face/greet detects student & surfaces 可领取 pickup ticket
            with patch.object(server, "vision_request", return_value=enroll_resp):
                greet_req = Request(self.url + "/face/greet", b"{}", {"Content-Type": "application/json"})
                with urlopen(greet_req, timeout=5) as res:
                    greet = json.load(res)
                self.assertTrue(greet["matched"])
                self.assertEqual(len(greet["ready_tickets"]), 1)
                self.assertEqual(greet["ready_tickets"][0]["biz"], "校园卡补办")

            # Public /face/preview forwards since only; admin preview forwards overlay=1
            with patch.object(server, "vision_request", return_value=(200, {"unchanged": True, "frame_ts": 9.5})) as mock_v:
                with urlopen(self.url + "/face/preview?since=9.5&overlay=1", timeout=5) as res:
                    self.assertTrue(json.load(res)["unchanged"])
                self.assertEqual(mock_v.call_args.args[0], "/face/preview?since=9.5")
            with patch.object(server, "vision_request", return_value=(200, {"unchanged": True, "frame_ts": 9.5, "count": 2})) as mock_v:
                req_ov = Request(self.url + "/admin/api/students/preview?overlay=1&since=9.5",
                                 headers={"X-Admin-Token": "test"})
                with urlopen(req_ov, timeout=5) as res:
                    self.assertEqual(json.load(res)["count"], 2)
                self.assertEqual(mock_v.call_args.args[0], "/face/preview?overlay=1&since=9.5")

            # Edit student info without re-enrolling face photo; embedding stays intact
            edit_req = Request(
                self.url + f"/admin/api/students/{sid}",
                json.dumps({
                    "student_no": "20230001", "name": "测试同学A",
                    "dorm": "智园5号楼308室", "college": "信息工程学院",
                }).encode(),
                {"Content-Type": "application/json", "X-Admin-Token": "test"},
            )
            with urlopen(edit_req, timeout=5) as res:
                upd_stu = json.load(res)["student"]
            self.assertEqual(upd_stu["dorm"], "智园5号楼308室")
            with patch.object(server, "vision_request", return_value=enroll_resp):
                with urlopen(Request(self.url + "/face/identify", b"{}", {"Content-Type": "application/json"}), timeout=5) as res:
                    reident = json.load(res)
                self.assertTrue(reident["matched"])
                self.assertEqual(reident["student"]["dorm"], "智园5号楼308室")

            # Admin account/password login endpoint (hidden ops gesture)
            ok_login = Request(
                self.url + "/admin/api/login",
                json.dumps({"username": "admin", "password": "test"}).encode(),
                {"Content-Type": "application/json"},
            )
            with urlopen(ok_login, timeout=5) as res:
                logged = json.load(res)
            self.assertTrue(logged["ok"])
            self.assertEqual(logged["token"], "test")
            bad_login = Request(
                self.url + "/admin/api/login",
                json.dumps({"username": "admin", "password": "wrong"}).encode(),
                {"Content-Type": "application/json"},
            )
            with self.assertRaises(HTTPError) as err_ctx:
                urlopen(bad_login, timeout=5)
            self.assertEqual(err_ctx.exception.code, 403)
            err_ctx.exception.close()

            # Export tickets CSV (UTF-8 BOM)
            csv_req = Request(self.url + "/admin/api/tickets/export", headers={"X-Admin-Token": "test"})
            with urlopen(csv_req, timeout=5) as res:
                raw_csv = res.read().decode("utf-8-sig")
            self.assertIn("工单编号,业务类型,当前状态", raw_csv)
            self.assertIn("校园卡补办", raw_csv)

        # Unmatched orthogonal face returns matched=False cleanly
        miss_resp = (200, {"found": True, "embedding": vec_b, "backend": "npu+sface-onnx", "npu_ms": 43.0, "face_ms": 17.0})
        with patch.object(server, "vision_request", return_value=miss_resp):
            req = Request(self.url + "/face/identify", b"{}", {"Content-Type": "application/json"})
            with urlopen(req, timeout=5) as res:
                ident = json.load(res)
            self.assertFalse(ident["matched"])
            self.assertTrue(ident["found"])

        # 4. Cleanup test student
        with urlopen(Request(self.url + f"/admin/api/students/{sid}", method="DELETE"), timeout=5) as res:
            self.assertTrue(json.load(res)["ok"])


if __name__=="__main__":
    unittest.main()
