"""Isolated HTTP tests for ticket permissions, transitions and capacity."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "orange-hall"))


class Tickets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.env = patch.dict(os.environ, ORANGE_HALL_DB=cls.temp.name + "/test.db", ADMIN_TOKEN="test")
        cls.env.start()
        import server
        server.admin.init()
        cls.service = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.url = "http://127.0.0.1:%d" % cls.service.server_port
        threading.Thread(target=cls.service.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.service.shutdown()
        cls.service.server_close()
        cls.env.stop()
        cls.temp.cleanup()

    def post(self, op, data=None, token=""):
        prefix = "/admin/api/tickets/" if op in ("list", "update") else "/tickets/"
        req = Request(self.url + prefix + op, json.dumps(data or {}).encode(),
                      {"Content-Type": "application/json", "X-Admin-Token": token})
        try:
            with urlopen(req) as r:
                return r.status, json.load(r)
        except HTTPError as e:
            e.close()
            return e.code, None

    def test_capacity(self):
        options = self.post("options")[1]
        fields = {"办理窗口": options["windows"][0], "预约时间": options["slots"][0],
                  "办理事项": "测试"}
        requests = [dict(kind="窗口预约", fields=fields, code=c*20) for c in "ABCDEF"]
        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(lambda x: self.post("create", x)[0], requests))
        self.assertEqual(sorted(results), [200] + [409]*5)
        winner = requests[results.index(200)]
        self.assertEqual(self.post("create", winner)[1]["state"], "待受理")
        self.assertEqual(self.post("cancel", winner)[1]["state"], "已取消")
        self.assertEqual(self.post("create", requests[results.index(409)])[0], 200)
        fields["预约时间"] = "2020-01-01 10:00"
        self.assertEqual(self.post("create", dict(requests[0], code="1"*20))[0], 400)

    def test_permissions(self):
        self.assertEqual(self.post("list")[0], 403)
        self.assertEqual(self.post("update", {}, "bad")[0], 403)
        self.assertEqual(self.post("lookup", {"code": "2"*20})[0], 400)
        with patch.dict(os.environ, ADMIN_TOKEN=""):
            self.assertEqual(self.post("list")[0], 503)

    def test_interpret(self):
        import server
        turn = dict(kind="失物招领", text="我在音乐厅捡到帆布袋", missing=["物品", "地点"])
        before = self.post("list", {}, "test")
        with patch.object(server, "interpret_turn", return_value=json.dumps(
                {"物品": "帆布袋", "地点": "图书馆", "状态": "已归还", "登记类型": "认领"})):
            self.assertEqual(self.post("interpret", turn),
                             (200, {"mode": "llm", "fields": {"物品": "帆布袋"}}))
        for reply in ("invalid", None, "[]"):
            with patch.object(server, "interpret_turn", return_value=reply):
                self.assertEqual(self.post("interpret", turn)[1]["mode"], "fallback")
        for field in ("状态", "预约时间", "宿舍位置", "关联招领单"):
            self.assertEqual(self.post("interpret", dict(turn, missing=[field]))[0], 400)
        with patch.object(server, "LOCAL_CPP", False), patch.object(server, "llm_chat") as chat:
            self.assertEqual(self.post("interpret", turn)[1]["mode"], "fallback")
            chat.assert_not_called()
        self.assertEqual(self.post("list", {}, "test"), before)

    def test_transitions(self):
        data = dict(kind="失物招领", code="3"*20,
                    fields={"登记类型":"寻物","物品":"钱包","地点":"操场","特征说明":"测试特征"})
        row = self.post("create", data)[1]
        self.assertNotIn(data["code"], str(self.post("list", {}, "test")))
        change = dict(id=row["id"], previous="待受理", state="已归还", 处理意见="测试")
        self.assertEqual(self.post("update", change, "test")[0], 400)
        change["state"] = "已驳回"
        self.assertEqual(self.post("update", change, "test")[0], 200)
        self.assertEqual(self.post("update", change, "test")[0], 400)
        self.assertEqual(self.post("lookup", data)[1]["history"][-1][1], "已驳回")
        self.assertEqual(self.post("cancel", data)[0], 400)
        self.assertEqual(self.post("lost")[1]["items"], [])


if __name__ == "__main__":
    unittest.main()
