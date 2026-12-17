"""Anonymous course-demo requests. Only the receipt holder and staff see details."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
import sqlite3

import admin
import dialogue

FIELDS = {
    "证件申办": ("办理业务", "学号", "姓名", "所属学院", "办理原因"),
    "宿舍报修": ("宿舍位置", "故障类型", "故障描述"),
    "失物招领": ("登记类型", "物品", "地点", "特征说明"),
    "窗口预约": ("办理窗口", "预约时间", "办理事项"),
}
CHOICES = {
    "办理业务": ("校园卡补办", "校园卡挂失", "学生证补办", "学生证乘车区间变更", "在读证明开具"),
    "故障类型": ("水电", "空调", "门窗", "家具", "网络", "其他"),
    "登记类型": ("寻物", "招领", "认领"),
}
NEXT = {"证件申办": "制证中", "宿舍报修": "维修中", "失物招领": "核验中", "窗口预约": "已预约"}
END = {"证件申办": "可领取", "宿舍报修": "已修复", "失物招领": "已归还", "窗口预约": "已办结"}


def now():
    return datetime.now(timezone(timedelta(hours=8)))


def schedule():
    current = now()
    return [stamp.strftime("%Y-%m-%d %H:%M") for i in range(7)
            for hour in (9, 10, 11, 14, 15, 16)
            if (stamp := (current + timedelta(days=i)).replace(
                hour=hour, minute=0, second=0, microsecond=0)) > current and stamp.weekday() < 5]


def actions(row):
    if row["state"] == "待受理":
        return [NEXT[row["kind"]], "已驳回"]
    if row["state"] == NEXT[row["kind"]]:
        return [END[row["kind"]], "已驳回"]
    return []


def view(row):
    return dict(id=row["id"], kind=row["kind"], fields=json.loads(row["fields"]),
                state=row["state"], history=json.loads(row["history"]), actions=actions(row),
                cancel=row["state"] in ("待受理", "已预约", "核验中"))


def string(obj, key, limit=120):
    value = obj.get(key)
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise ValueError("请检查" + key)
    return value.strip()


def perform(db, op, body, places, verified_student=None):
    stamp = now().strftime("%Y-%m-%d %H:%M")
    if op == "options":
        busy = [r[0] for r in db.execute(
            "SELECT slot FROM tickets WHERE slot IS NOT NULL AND state NOT IN ('已取消','已驳回')") if r[0].split('|')[-1] > stamp]
        return dict(prompts=dialogue.PROMPTS, fields=FIELDS, choices=CHOICES, windows=places, slots=schedule(),
                    today=stamp[:10], busy=busy)
    if op == "lost":
        rows = db.execute("SELECT id,fields FROM tickets WHERE state='核验中' ORDER BY id DESC")
        items = []
        for row in rows:
            fields = json.loads(row["fields"])
            if fields["登记类型"] == "招领":
                items.append(dict(id=row["id"], item=fields["物品"], location=fields["地点"]))
        return {"items": items}
    if op == "list":
        return {"items": [view(r) for r in db.execute("SELECT * FROM tickets ORDER BY id DESC")]}
    db.execute("BEGIN IMMEDIATE")
    if op == "update":
        if type(body.get("id")) is not int:
            raise ValueError("编号无效")
        row = db.execute("SELECT * FROM tickets WHERE id=?", (body["id"],)).fetchone()
    else:
        code = string(body, "code", 20)
        if not re.fullmatch("[A-F0-9]{20}", code):
            raise ValueError("请核对查询码")
        digest = hashlib.sha256(code.encode()).hexdigest()
        row = db.execute("SELECT * FROM tickets WHERE digest=?", (digest,)).fetchone()
    if op == "create":
        kind = string(body, "kind", 10)
        data = body.get("fields")
        if kind not in FIELDS or not isinstance(data, dict):
            raise ValueError("业务类型或表单无效")
        limits = {"物品": 32, "地点": 32, "宿舍位置": 32, "办理业务": 32, "学号": 32, "姓名": 40, "所属学院": 60}
        fields = {key: string(data, key, limits.get(key, 120)) for key in FIELDS[kind]}
        for key, options in CHOICES.items():
            if key in fields and fields[key] not in options:
                raise ValueError("请重新选择" + key)
        if fields.get("登记类型") == "认领":
            fields["关联招领单"] = string(data, "关联招领单", 12)
        student_no = ""
        if isinstance(verified_student, dict) and verified_student.get("student_no"):
            student_no = str(verified_student["student_no"]).strip()[:32]
            college = str(verified_student.get("college") or "").strip()
            fields["刷脸核验"] = f"{verified_student.get('name', '')}（{student_no}{' · ' + college if college else ''}）"
        else:
            face_tag = str(data.get("刷脸核验") or "").strip()[:80]
            if face_tag:
                fields["刷脸核验"] = face_tag
        if row:
            if row["kind"] == kind and json.loads(row["fields"]) == fields:
                return view(row)
            raise ValueError("查询码已使用，请先查询原申请")
        slot = None
        if kind == "窗口预约":
            if fields["办理窗口"] not in places or fields["预约时间"] not in schedule():
                raise ValueError("请重新选择有效的服务和时间")
            slot = fields["办理窗口"].split()[0] + "|" + fields["预约时间"]
        if "关联招领单" in fields:
            target = db.execute("SELECT * FROM tickets WHERE id=? AND state='核验中'",
                                (fields["关联招领单"],)).fetchone()
            if not target or json.loads(target["fields"])["登记类型"] != "招领":
                raise ValueError("招领单已失效，请刷新招领列表")
            original = json.loads(target["fields"])
            if any(original[k] != fields[k] for k in ("物品", "地点")):
                raise ValueError("物品或地点与招领单不符")
        history = [[stamp, "待受理", "刷脸核验后提交申请" if student_no else "申请已提交"]]
        db.execute("INSERT INTO tickets(digest,kind,fields,slot,state,history,student_no) VALUES(?,?,?,?,?,?,?)",
                   (digest, kind, json.dumps(fields), slot, "待受理", json.dumps(history), student_no))
        row = db.execute("SELECT * FROM tickets WHERE digest=?", (digest,)).fetchone()
    if not row:
        raise ValueError("未找到申请，请核对查询码")
    item = view(row)
    if op in ("cancel", "update"):
        if op == "cancel":
            if not item["cancel"]:
                raise ValueError("当前状态无法取消")
            state, note = "已取消", "申请人取消"
        else:
            state, note = string(body, "state", 10), string(body, "处理意见", 200)
            if body.get("previous") != item["state"] or state not in item["actions"]:
                raise ValueError("状态已变更，请刷新")
        item["history"].append([stamp, state, note])
        if state == "已归还" and "关联招领单" in item["fields"]:
            target = db.execute("SELECT * FROM tickets WHERE id=? AND state='核验中'",
                                (item["fields"]["关联招领单"],)).fetchone()
            if not target:
                raise ValueError("招领单已关闭，请核对后驳回重复申请")
            history = json.loads(target["history"]) + [[stamp, state, "工作人员已核验并归还"]]
            db.execute("UPDATE tickets SET state=?,history=? WHERE id=?",
                       (state, json.dumps(history), target["id"]))
        db.execute("UPDATE tickets SET state=?,history=? WHERE id=?",
                   (state, json.dumps(item["history"]), row["id"]))
        return view(db.execute("SELECT * FROM tickets WHERE id=?", (row["id"],)).fetchone())
    return item


def list_by_student(db, student_no):
    """Return all tickets verified and submitted by this student_no (newest first)."""
    clean = str(student_no or "").strip()[:32]
    if not clean:
        return []
    rows = db.execute("SELECT * FROM tickets WHERE student_no=? ORDER BY id DESC", (clean,)).fetchall()
    return [view(r) for r in rows]


def cancel_by_student(db, ticket_id, student_no):
    """Allow a face-verified student to cancel one of their own open tickets."""
    clean = str(student_no or "").strip()[:32]
    if type(ticket_id) is not int or not clean:
        raise ValueError("编号无效")
    stamp = now().strftime("%Y-%m-%d %H:%M")
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT * FROM tickets WHERE id=? AND student_no=?", (ticket_id, clean)).fetchone()
    if not row:
        raise ValueError("未找到该工单或无权操作")
    item = view(row)
    if not item["cancel"]:
        raise ValueError("当前状态无法取消")
    item["history"].append([stamp, "已取消", "申请人刷脸核验取消"])
    db.execute("UPDATE tickets SET state=?,history=? WHERE id=?",
               ("已取消", json.dumps(item["history"]), row["id"]))
    return view(db.execute("SELECT * FROM tickets WHERE id=?", (row["id"],)).fetchone())


def handle(handler, path, catalog, resolve_face_session=None):
    staff = path.startswith("/admin/")
    op = path.split("/")[-1]
    if op not in (("list", "update") if staff else ("options", "create", "lookup", "cancel", "lost")):
        return handler.reply(404)
    if not os.environ.get("ADMIN_TOKEN"):
        return handler.reply(503, data="请先配置后台口令".encode())
    if staff and not handler.authorized():
        return handler.reply(403)
    if handler.headers.get_content_type() != "application/json":
        return handler.reply(415)
    body = handler.read_json()
    if body is None:
        return handler.reply(400)
    verified = None
    if not staff and op == "create" and callable(resolve_face_session):
        verified = resolve_face_session(body.get("face_token"))
    try:
        places = [p["id"] + " " + p["name"] for p in catalog["places"]]
        with closing(admin._connect()) as db, db:
            result = perform(db, op, body, places, verified_student=verified)
        return handler.send_json(result)
    except ValueError as error:
        return handler.reply(400, data=str(error).encode())
    except sqlite3.IntegrityError:
        return handler.reply(409, data="该时段已被预约，请重新选择".encode())
    except sqlite3.Error:
        return handler.reply(503, data="数据库繁忙，请稍后重试".encode())
