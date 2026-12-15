# 校园大厅联调

在仓库根目录使用 Python 3.10 或更高版本。

- `python3 tests/test_desk.py` 使用临时数据库，模拟模型断连，检查 100 题的来源、回退、语音文本及计数。无需硬件。
- `python3 tests/desk.py http://127.0.0.1:8088 > results.jsonl` 串行调用只读 GET，产生模型推理负载，不写咨询统计。每行含分组、预期来源、返回来源、答案、耗时和判定。题集为 30 条原题、30 条改写、20 条导航、10 条细节及 10 条范围外问题。命中要求来源包含预期条目且正文有关键事实或窗口编号。范围外要求 no-match 且没有答案。通过率仅代表固定回归集，不能替代人工复核。
- 在板上用 `PYTHONPATH=orange-hall python3 tests/voice_loop.py 8088` 验证普通话合成到识别。可追加另一服务端口来对比同一段音频。需要已安装的板上语音包和 ffmpeg，不使用真实麦克风。
- `node tests/browser.cjs http://127.0.0.1:18891` 仅对隔离服务执行，会写测试统计。需要 playwright-core 和 Edge。默认使用 msedge，可用 CHANNEL 指定浏览器。模拟在场状态和一次模型回退，其他步骤请求真实测试服务。检查 20 个窗口、自动朗读 WAV、追问、拒答与重置。
- 隔离服务示例为 `ORANGE_HALL_DB="$(mktemp -d)/test.db" python3 orange-hall/server.py --port 18891`。运行前确认该端口空闲。不要把测试服务绑定在公网。
- `node tests/tablet.cjs http://127.0.0.1:18891` 在隔离服务上模拟 8 种触屏尺寸和键盘压缩视口，验证点击地图、缩放、输入发送和指南搜索。依赖与 browser.cjs 相同。

- `python3 tests/test_tickets.py` 检查工单权限、并发占位、重试、取消、驳回和进度查询。
- 在空的临时数据库、临时 ADMIN_TOKEN 下启动隔离服务。使用相同环境变量运行 `node tests/tickets.cjs http://127.0.0.1:18891` 检查三项业务和关联认领。默认输入文字。设置 WAV_PREFIX 为合成音频绝对路径前缀可启用模拟麦克风，文件后缀分别为 repair.wav、lost.wav、book.wav，内容见测试用例。仅对本机测试使用，勿向生产库写测试工单。

### 多轮办理回归

在临时测试库和测试口令下运行，所有浏览器脚本需要 playwright-core 和 Edge。以下命令假设隔离服务地址已存入 URL 环境变量，测试口令已导出为 ADMIN_TOKEN。

- `node tests/dialogue.cjs "$URL"` 验证日期分轮、半点和冲突时段、改口、手动修改、模型离线、重置和禁止自动提交。
- `TURNS=1 node tests/tickets.cjs "$URL"` 跑多轮文字办理和后台闭环。
- `MODEL_TURNS=1 node tests/tickets.cjs "$URL"` 需要板端大模型，逐项检查模型确实返回了字段。
- `TURN_WAV=/tmp/hall-voices node tests/tickets.cjs "$URL"` 用合成普通话模拟麦克风，走实际识别、追问音频、登记和后台处理。依照 tests/tickets.cjs 的 turns 数组生成各轮 WAV，文件名为 repair0.wav 至 repair4.wav、lost0.wav 至 lost2.wav、book0.wav 至 book3.wav。使用 16 kHz 单声道 PCM。服务端需启用 ASR 和 TTS，浏览器用与测试服务同端口的回环地址访问。
- 连续对话测试使用同一条模拟音轨依次送入合成语音，每次提问后检查音轨暂停，等播完后自动收音。填好报修单后再单独开启一轮纠错。运行 `node tests/hands-free.cjs "$URL"` 可独立检查停止、后台、复位、切换打字、播放失败、口头结束、静默超时与普通咨询的资源释放。
