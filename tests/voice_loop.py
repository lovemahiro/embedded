"""Run on board with PYTHONPATH=orange-hall. Synthetic speech only."""
import json
import sys
import subprocess
import urllib.request as http

import speech

ports = sys.argv[1:] or ['8088']
voice = speech.Voice()
for q in ['校园卡丢了怎么办','怎么打印成绩单','我要申请助学金','学生证丢了怎么办','怎么连接校园网',
          '我想申请退宿','学费怎么交','如何预约心理咨询','图书馆怎么借书','怎么查询课程表']:
    pcm = subprocess.check_output(['ffmpeg','-loglevel','error','-i','pipe:0','-ar','16000','-ac','1',
                                   '-f','s16le','pipe:1'],input=voice.encode(q))
    row = {'q':q}
    for port in ports:
        url = 'http://127.0.0.1:'+str(int(port))
        req = http.Request(url+'/listen',pcm,{'Origin':url,'Content-Type':'audio/pcm'})
        with http.urlopen(req,timeout=30) as r:
            row[port] = json.load(r)['text']
    print(json.dumps(row,ensure_ascii=False),flush=True)
