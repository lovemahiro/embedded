"""Read-only /ask regression. Run with python3 tests/desk.py http://... > results.jsonl"""
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

DATA = json.loads((Path(__file__).resolve().parents[1]/'orange-hall/public/hall.json').read_text())
# Alternate wording and one essential fact, not a semantic quality score.
ALT = """我要办复学手续 辅导员|学院
怎么打印成绩单 教务|成绩查询
在校证明去哪开 教务|在读证明
选课漏选了能补选吗 补退选|教务
我想办缓考 任课|学院
毕业生离校流程 离校系统|图书
我的饭卡不见了 挂失
我想申请助学金 学生事务|学院
想换寝室要怎么做 宿管|学院
学生证丢了如何补办 辅导员|盖章
三方盖章找谁 就业|签约
新生报道带啥 身份证|录取通知书
心理辅导怎么预约 心理中心|预约页面
在哪交学费 门户|财务
学校wifi怎么连 认证|账号
书快到期了想续借 图书馆|个人中心
校外人员来访怎么办 接待人|预约
拾到钱包交给谁 失物招领
可以复印文件吗 自助|打印区
周末大厅上班吗 暂停|不开放|不上班|休息|不营业|关闭
一卡通怎么充钱 充值|金额
校园卡找到了怎么取消挂失 原卡|解挂|解除挂失
忘了统一身份认证的密码 忘记密码|验证
学费收据怎么下载 订单|票据
我想看这学期的课表 教务
不住宿了如何退宿 公寓|验房
我想找老师改简历 就业|预约
助学贷款申请流程 资助|回执
图书馆如何借书 借阅机|扫描
新生怎么领校园卡 领卡通知|激活|报到
学校医院电话是多少 87860274|急诊
图书馆几点开门 8:00|22:00
食堂几点营业 6:30|11:00
保卫处电话是多少 87651110|报警
网络信息中心电话 87297533|2005""".splitlines()
EXTRA = [('补办校园卡要带哪些证件',7,'身份证|学生证'),('打英文成绩单要去哪个窗口',2,'成绩证明|A02'),
         ('学生证补办材料',10,'照片|免冠照'),('办理退宿需要带什么',26,'验房记录'),
         ('办助学贷款需要什么材料',28,'回执'),('怎么重置密码',23,'忘记密码|验证'),
         ('毕业手续办理流程',6,'离校系统|图书'),('校园网认证页面打不开',15,'重连|网络服务'),
         ('课表上少了一门课',25,'选课结果|核实'),('校园卡充值没到账',21,'凭证|核查')]
UNKNOWN = ['明天会下雨吗','附近有电影院吗','推荐一家火锅店','现在几点了','校园卡补办多少钱',
           '校车几点发车','附近酒店电话是多少','今天食堂菜单','请帮我写一首诗','办理护照需要什么材料']

def cases():
    for i,(item,line) in enumerate(zip(DATA['faq'],ALT),1):
        alt,pattern = line.split()
        for group,q in [('标准',item['title']),('改写',alt)]:
            yield group,q,'Q%02d'%i,pattern
    for item in DATA['places']:
        yield '导航',item['name']+'窗口怎么走',item['id'],item['id']
    for q,i,pattern in EXTRA:
        yield '细节',q,'Q%02d'%i,pattern
    for q in UNKNOWN:
        yield '范围外',q,'',''

def evaluate(case,body):
    group,q,want,pattern = case
    ids=[x['id'] for x in body.get('sources',[])]
    answer=body.get('answer') or ''
    mode=body.get('mode')
    ok=(want in ids and bool(re.search(pattern,answer))) if want else (mode=='no-match' and not answer)
    return dict(group=group,q=q,want=want,ids=ids,mode=mode,answer=answer,ok=ok)

if __name__=='__main__':
    assert len(list(cases()))==len(DATA['faq'])*2+len(DATA['places'])+len(EXTRA)+len(UNKNOWN)
    for case in cases():
        start=time.monotonic()
        try:
            with urllib.request.urlopen(sys.argv[1]+'/ask?'+urllib.parse.urlencode({'q':case[1]}),timeout=85) as r:
                body=json.load(r)
        except OSError as e:
            body={'mode':str(e)}
        row=evaluate(case,body)
        row['ms']=round((time.monotonic()-start)*1000)
        print(json.dumps(row,ensure_ascii=False),flush=True)
