# 小橙 · 武理校园助手

第 14 组课堂演示版本。校园导览是根据公开资料绘制的方位示意图。工单仅在本系统内流转，不会提交给学校。办事说明与材料按武汉理工大学官方公开渠道整理（来源见「数据与范围」），具体以学校最新通知为准。仅在受信任的演示局域网使用，无公网鉴权。

## 校园导览资料

校区选项沿用常用名。[学校命名征集通知](https://alumni.whut.edu.cn/article/10177)将鉴湖列为南湖校区北院，南湖图展示南院，马房山图展示东院与西院。参考[校园地图服务系统](https://gis.whut.edu.cn/index.shtml)、[迎新交通引导图](https://welcome.whut.edu.cn/info/1511/2481.htm)和[网络信息中心常见问题](https://nic.whut.edu.cn/jszc/202312/P020231227586313784356.pdf)。迎新交通安排仅适用于通知所列日期。

- 图中北向朝上。蓝色为教学、行政和图书馆，棕色为生活与服务，绿色为文体及景观，深灰色为校门。点选地标查看方位说明，联网后可跳转高德地图检索。校内通行以实际标牌为准。
- 本地道路、建筑和水体数据来自 [© OpenStreetMap 贡献者](https://www.openstreetmap.org/copyright)，派生数据按 ODbL 1.0 提供。更新时请下载 [OSM 区域数据](https://api.openstreetmap.org/api/0.6/map?bbox=114.319,30.503,114.353,30.529)，在此目录执行 `python build_campus.py whut.osm`，核对 `public/campus.js` 中的地标和 `public/atlas.js` 中的路名位置，重启服务。日常运行直接加载 `public/campus-data.js`，不需要联网获取瓦片。

## 在香橙派上演示

登录 HwHiAiUser 桌面，双击「校园服务大厅」，或在 Firefox 打开 http://127.0.0.1:8088/ 。系统服务随用户登录启动。若文件管理器首次提示启动器信任确认，请先核对目标是本机上述地址。

- 点「校园卡丢了怎么办？」查看补卡步骤、所需证件，以及南湖立德楼的位置。继续问「怎么走」或「需要什么材料」。
- 在右侧切换鉴湖、马房山和南湖，或从「查找地点」搜索立德楼等地标。地图支持放大和滚动，点右上角可以单独查看。
- 在「服务目录」中选择教务服务、学生事务或综合服务，搜索「在读」查看指南，或在「查找地点」输入「失物招领」。用「重新开始」清除记录。连续无操作约 105 秒提示确认，约 120 秒恢复首页。
- 点麦克风并允许本机浏览器使用，清楚说一句普通话。停顿后自动结束，也可再点一次结束，最长 15 秒。核对识别文字后手动发送。点「朗读」播放回答，点「停止」中止。顶栏喇叭控制后续回答的自动朗读。默认关闭。
- 同一局域网的电脑可将香橙派当前 IP 加上端口 8088 打开页面。可在香橙派运行 `hostname -I` 查询 IP。朗读声音在访问页面的设备上播放。
- 获准的局域网电脑点击麦克风后，向香橙派上的麦克风说话。再点一次结束，最长 8 秒。香橙派通过 parec 采集并在内存中识别，浏览器只接收文字。香橙派本机通过回环地址打开时仍使用浏览器录音。

## 配置电脑远程提问

默认关闭，限可信局域网。这几项写进 drop-in `~/.config/systemd/user/orange-hall.service.d/board-mic.conf`（`systemctl --user edit orange-hall.service` 生成的就是这类文件，板子上已有一份），**不要写进 `~/orange-hall/orange-hall.service` 主体**：那份是仓库里的模板，drop-in 会覆盖它的同名设置，模板更新时本地改动也不会丢。替换示例地址和设备名。电脑地址可用 Windows 的 `ipconfig` 查看，设备名在香橙派执行 `pactl list short sources` 获取。使用摄像头或 USB 麦克风输入源。

```ini
[Service]
Environment=HALL_MIC_CLIENT=192.168.1.20
Environment=HALL_MIC_SOURCE=替换为麦克风输入源名称
```

保存后运行 `systemctl --user restart orange-hall`。远程端通过香橙派 IPv4 地址访问。服务根据客户端 IP 限制使用，电脑 IP 变化时及时调整或移除此配置，防止原 IP 被其他设备使用。需要安装 parec 和 notify-send。HTTP 传输的识别文字未加密。
- 咨询历史在本页内存中，未保存访客录音。演示时不要输入个人敏感资料。管理端只记录问题文本与命中结果，不记录 IP、音频或设备标识。没有持续监听访客对话、没有灯带控制、没有云端大模型：语言模型跑在本机局域网内的演示电脑上（见「本地大模型问答」），访客提问的**文字**会发送到该本地服务用于生成回答，**音频和图像都不发送**；迎宾只按摄像头画面估计在场人数，不保存图像、不做身份识别。模型不可用时自动回退到本地知识库检索，功能不中断。

## 迎宾与在场感知

无人时页面进入待机画面，有人靠近时直接恢复正常界面，不弹出问候。

- `presence.py` 是独立进程，每 0.5 秒取一帧，只数人数。摄像头打不开或读帧失败时写入 `available:false`，每 10 秒重试，不退出、不打印堆栈。收到 SIGTERM 时干净退出。
- 状态文件固定在 `~/.local/share/orange-hall/presence.json`，用临时文件加 `os.replace` 原子替换，因此读端不会拿到半截 JSON。可用 `ORANGE_HALL_PRESENCE` 覆盖位置。内容只有 `available`、`count`、`state`、`first_seen`、`last_seen`、`updated`、`source`、`backend` 八个字段：不存图像、不存人脸特征、不做身份识别、不写设备标识。
- `server.py` 新增 `GET /presence`，原样读出该文件；文件不存在或解析失败时返回 `available:false` 的空状态。/health 只增不改，追加 `presence` 表示传感器与摄像头是否正常。
- `public/greet.js` 每 2 秒轮询 `/presence`：无人满 45 秒且屏幕 45 秒没人碰时显示吸引屏，有人到访后需连续无人 90 秒才回吸引屏。传感器不可用或状态过期时保持普通界面。原有 105 秒提示和 120 秒回首页不变，两者共用同一批交互事件。
- 自测：`python3 presence.py --source 某个含人脸的图片 --once` 打印并写入检测结果，`--source` 找不到摄像头时写入 `available:false`。演示前在板子上确认 `curl http://127.0.0.1:8088/presence` 有 `count` 变化。

### 在场检测后端

检测有两条路径，状态文件里的 `backend` 字段说明这次是谁在数人。

- `npu`：YOLOv5s 跑在昇腾 NPU 上（`npu_det.py`），模型为 `~/samples/notebooks/01-yolov5/yolo.om`（COCO 80 类，只取 person）。单帧 640x640 端到端约 45 毫秒（含预处理），背对摄像头的人也能检出。启动时初始化 ACL 并加载模型约需 1.2 秒；进程退出时 ACL 释放设备约需 3 秒，因此 `--once` 一次约 5 秒，常驻服务只在启动和重启时付这一次。可用 `ORANGE_HALL_YOLO=/某个路径/yolo.om` 换模型。
- `haar`：原来的人脸正脸加侧脸级联，人脸都没有时每隔 4 帧补一次 HOG 人形检测。不需要 CANN，也不需要模型文件。
- `--backend auto`（默认，服务里用的就是它）：先试 NPU，遇到任何问题（`acl` 模块导入失败、模型文件缺失、ACL 调用报错）就打印一行 `presence npu unavailable: ... -> haar` 并自动降级 Haar，**进程不退出**，`backend` 变成 `haar`。`--backend npu` 不降级：初始化失败时写 `available:false` 并在日志里说明原因，避免 NPU 坏了却看着像"没人"。`--backend haar` 完全走旧路径，不加载 ACL。
- 服务单元里 `ExecStart` 用 `/bin/bash -lc` 先 `source /usr/local/Ascend/ascend-toolkit/set_env.sh` 再 `exec` python：ACL 依赖 `libascendcl.so` 在 `LD_LIBRARY_PATH` 中，直接起 python 会 `ImportError`。手工验证 NPU 前也要先 source 该脚本。
- **输入预处理不做归一化**：该 om 期望 0-255 的 float32 原始像素，流程是 `letterbox 640 → BGR2RGB → transpose(2,0,1) → float32`。把像素除以 255 后目标置信度会从约 0.93 掉到 0.0004，一个人也检不出来。这是模型自身的特性，不是漏写，请勿"顺手优化"。同理，本环境只能用同步的 `acl.mdl.execute`，`execute_async` 不写回输出。
- 自测 NPU 链路：`source /usr/local/Ascend/ascend-toolkit/set_env.sh` 后运行 `python3 npu_det.py /tmp/messi5.jpg` 看 `persons` 与 `obj_max`；再运行 `python3 presence.py --source /tmp/messi5.jpg --once --backend npu`，应得到 `available:true`、`count` 大于 0、`backend:"npu"`。


## 后台看板与知识库

浏览器打开 http://127.0.0.1:8088/admin.html 。页面自上而下是四张概览卡片（总提问、今日提问、独立问题数、命中率）、两张手绘 canvas 图表（热门问题 Top10、24 小时时段分布）、可就地编辑的知识库表格，以及最近 20 条交互。全部资源来自本机，无外部 CDN、无内联脚本。

- 问答检索：前台输入的问题先交给服务端 BM25 检索（`kb.py`，对 hall.json 的 20 个点位与 30 条事项建索引，中文按单字加相邻两字切分，零第三方依赖）。前台优先使用 `guide.js` 的本地词组规则，**本地没有结论时**才采用 `/search` 的检索结果作兜底，因此服务未重启、模型未加载时前台体验不变。检索之后还可以交给本地模型生成一句口语化回答，见「本地大模型问答」。
- 统计与改写：每次前台提问写入 `~/.local/share/orange-hall/interactions.db`，只存问题文本、命中条目和是否命中。后台修改知识库写入同一数据库的 `kb_overrides` 表，保存后立即重建检索索引，无需重启服务；点「还原」删除改动，条目回落为 hall.json 的原始内容。
- 配置：数据库位置用 `ORANGE_HALL_DB=/某个路径/interactions.db` 环境变量覆盖；账号与会话也存在这个数据库的 `users`、`sessions` 表中。后台使用账号注册登录，未登录访问 `/admin.html` 会跳转到 `/login.html`；首次使用注册的第一个账号自动成为管理员。旧的 `ADMIN_TOKEN` 口令通道作为可选兼容方式保留，详见「后台账号与登录」。
- 图表是 canvas 手绘的，没有引入图表库；CSP 为 `default-src 'self'`，因此页面不引用外部脚本、也不写内联脚本。
- 新增或替换 public 下的静态文件后必须重启服务：`systemctl --user restart orange-hall.service`。服务在启动时一次性读取 public 目录。


## 本地大模型问答

演示板运行 Qwen3 1.7B，llama.cpp 在板上用 CPU 推理，只监听 127.0.0.1:18086。hall-llm.service 由用户级 systemd 启动并在故障后重启。orange-hall.service 通过 hall-llm.conf 选择这个后端。原有笔记本 Ollama 模式仍可单独选用。两者无需同时运行。

### 在相同的 ARM64 演示板上配置本地推理

将 llama.cpp 的 b6500 源码放到 `~/.local/share/hall-llm/llama.cpp-b6500`。在这个源码目录执行以下命令，目标 CPU 需支持 dotprod 和 FP16。

```sh
cmake -B build -DGGML_NATIVE=OFF -DGGML_CPU_ARM_ARCH=armv8.2-a+dotprod+fp16 -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DCMAKE_CXX_FLAGS_RELEASE="-O1 -DNDEBUG"
cmake --build build --target llama-server -j3
```

模型文件来自 Ollama 的 library/qwen3:1.7b 模型层，权重不入库。将该 GGUF 文件放在 `~/.local/share/hall-llm/qwen.gguf`。在项目 orange-hall 目录核对权重并安装服务。

```sh
echo "3d0b790534fe4b79525fc3692950408dca41171676ed7e21db57af5c65ef6ab6  $HOME/.local/share/hall-llm/qwen.gguf" | sha256sum -c - || exit 1
mkdir -p ~/.config/systemd/user/orange-hall.service.d
install -m 644 hall-llm.service ~/.config/systemd/user/
install -m 644 hall-llm.conf ~/.config/systemd/user/orange-hall.service.d/
systemctl --user daemon-reload
systemctl --user enable --now hall-llm
systemctl --user restart orange-hall
curl -fsS http://127.0.0.1:18086/health
curl -fsS http://127.0.0.1:8088/health
```

模型加载需要几秒。应用健康接口的 llm 表示探测结果，llm_model 表示配置的模型名称。板端模式缓存健康状态 5 秒。若要恢复原有笔记本问答，可移出 hall-llm.conf 后重新加载 systemd 并重启 orange-hall。此时表单只使用前端规则。

### 问答接口与可选的 Ollama 隧道

- 接口：`POST /ask`，请求体 `{"q":"校园卡丢了怎么办","source":"web"}`；`GET /ask?q=...` 用于手工自测，不写统计。返回 `answer`、`sources`、`mode`；成功时另有 `model` 与 `ms`。
- 检索最多取三个候选。地点查询返回 `route`，前端按服务关联校内地标。材料问题及标有 `verbatim` 的事项返回 `catalog`，保留原文中的限制条件和证件清单。其余业务只将最相关的一条同窗口事项交给模型。没有命中时不调用模型。
- 模式：`llm` 表示模型回答成功；`fallback` 表示模型不可用（隧道断、超时、返回空、状态码异常），此时 `answer` 为 `null`、`sources` 照旧返回、HTTP 仍是 **200**，前台继续用检索与本地规则回答；`no-match` 表示检索无命中；`busy` 表示上一条还在生成；`empty` 表示问题为空。
- 并发：模型并发推理会互相拖慢，因此用一把锁串行化，等 0.4 秒仍拿不到锁就返回 `busy`，不排队堆积。超时是连接 3 秒、问答读取上限 25 秒、表单提取读取上限 14 秒——`urlopen` 只能给一个限制，所以这里用 `http.client` 手动 `connect()` 后调 `sock.settimeout()`。
- 笔记本模式的配置（写进 `systemctl --user edit orange-hall.service` 生成的 drop-in，不进 unit 模板）：`ORANGE_HALL_LLM`（默认 `http://127.0.0.1:11434`）、`ORANGE_HALL_LLM_MODEL`（默认 `qwen3:8b`）、`ORANGE_HALL_LLM_TIMEOUT`（默认 60 秒）。`/health` 只增不改，追加 `llm` 字段：2 秒超时探测一次 `GET /api/tags`，结果缓存 30 秒，避免看板轮询把 Ollama 打满。
- 笔记本模式的启动预热：服务启动 3 秒后发一次 `num_predict:1` 的极短请求，把模型载入显存，第一位访客不必等实测 12.28 秒的冷加载（第二次起约 1.04 秒）。隧道没通时这一步静默失败。
- 笔记本模式的 `think` 必须为 false：qwen3 打开思考通道时 120 个 token 全进 `message.thinking`，`message.content` 为空，前台就没话可说。生成速度实测约 20 tok/s。
- 前台对输入的业务问题先用 `/search` 的 preview 模式预览，不计入统计，再通过 `/ask` 记一次。只有模型来源与页面事项一致才更新正文。地图、追问、按钮和不支持的问题保留本地结果。页面等待上限为 30 秒。
- 点击服务目录中的事项，默认显示指南原文。允许精简的条目提供「千问提炼要点」，通过只读 GET /ask 根据原题提炼，切换摘要和原文时同步切换朗读内容。指定保留原文的条目和材料清单不改写。模型超时、忙碌或来源不符时保留原文。
- 自动朗读会等回答就绪。模型回答使用服务端返回的临时 `voice` 键请求 `/voice/<key>`，服务端仅在内存中缓存最多 64 条回答，键在 5 分钟后失效。普通事项使用预设语音。
- 笔记本模式的隧道在 Windows 侧维护，不在板子上：`C:\Users\77506\orangepi-llm\tunnel.cmd` 由计划任务 `OrangePi-LLM-Tunnel` 启动，维持 `-R 11434:127.0.0.1:11434`。笔记本休眠或 SSH 掉线后隧道会断，此时 `/health` 的 `llm` 变为 false、`/ask` 返回 `fallback`，前台照常可用；隧道恢复后无需重启服务。
- 自测：`curl -s -X POST 127.0.0.1:8088/ask -d '{"q":"校园卡丢了怎么办"}' -H 'Content-Type: application/json'` 应得到 `mode:"llm"`；把 `ORANGE_HALL_LLM` 指到 `http://127.0.0.1:9` 重启后应得到 `mode:"fallback"` 且 HTTP 200。


## 后台账号与登录

后台使用站内账号。未登录访问 `/admin.html` 会自动跳转到 `/login.html`，该页有「登录 / 注册」两个标签。

- **首次使用**：数据库里还没有账号时，注册页默认打开并提示首次设置；第一个注册的账号自动成为管理员（`active`）并立即登录。
- **后续注册**：新账号是「运营成员」（`staff`），状态为「待审核」（`pending`），此时登录会被拒绝并提示等待审核。管理员在看板顶部「成员」区点击「通过审核」后才能登录。
- **成员管理**：管理员可停用或重新启用账号；停用会立即撤销该账号的全部登录会话。管理员不能停用自己，系统至少保留一个可用管理员。非管理员访问 `/admin/api/users` 返回 403，页面也不显示「成员」区。
- **登录态**：登录成功后下发 `hall_session` Cookie（`HttpOnly; SameSite=Lax; Path=/`，有效期 7 天）；服务端 `sessions` 表仅保存会话令牌的 SHA-256。点击右上角「退出登录」或调用 `/auth/logout` 即删除会话。
- **密码与会话存储**：`users` 表保存用户名、角色、状态与密码摘要；密码使用 PBKDF2-HMAC-SHA256、240000 次迭代与 16 字节随机盐，不保存明文，也不写日志。同一用户名连续 5 次密码错误后锁定 60 秒（429）。
- **接口**：`GET /auth/me`、`POST /auth/register`、`POST /auth/login`、`POST /auth/logout`；管理员专用 `GET /admin/api/users` 与 `POST /admin/api/users/<id>`（请求体 `{"action":"approve"|"disable"|"enable"}`）。账号与统计共用 `ORANGE_HALL_DB` 指向的 SQLite 数据库。页面写接口与 `/auth/*` 还会校验 `Origin`，拒绝跨站写入。
- **工单启用**：数据库中已有账号（或设置了 `ADMIN_TOKEN`）即启用工单；两者都没有时 `/tickets/*` 返回 503。

### 兼容口令（可选）

原有 `ADMIN_TOKEN` 通道继续保留，适合不便注册账号的旧部署或应急使用：设置后页面仍可输入口令，也可以带 `X-Admin-Token` 请求头访问；它与账号会话并行有效。此时未登录访问 `/admin.html` 不会跳转，而是显示口令弹窗（弹窗内也提供「使用账号登录」链接）。取值仍放在**仓库之外**的独立文件里。

| 位置 | 作用 | 权限 |
| --- | --- | --- |
| `~/.config/orange-hall/admin.env` | 唯一的真实取值，内容是一行 `ADMIN_TOKEN=<随机串>` | 目录 700、文件 600 |
| `~/.config/systemd/user/orange-hall.service.d/admin-auth.conf` | 只有一行 `EnvironmentFile=%h/.config/orange-hall/admin.env` | 664，不含秘密 |
| `~/orange-hall/orange-hall.service` | 服务模板本身，**没有** `ADMIN_TOKEN=` 行 | — |

`EnvironmentFile` 注入的变量会覆盖 unit 里的 `Environment=`，所以把口令写回 unit 不只是多余，还会让人搞不清哪个值在生效。

设置之后，`/admin/api/*` 与工单管理接口可带 `X-Admin-Token` 请求头，也可使用已登录账号的会话 Cookie；`/search`、`/ask`、`/voice/*` 和首页都不需要登录或口令。管理员角色说明与账号接口不依赖口令。

轮换口令：改文件后重启服务即可，不必动 unit。

```sh
umask 077
mkdir -p ~/.config/orange-hall
printf 'ADMIN_TOKEN=%s\n' "$(openssl rand -hex 16)" > ~/.config/orange-hall/admin.env
systemctl --user restart orange-hall.service
```

换过口令后要在 `admin.html` 重新输入一次，`sessionStorage` 里存的还是旧值。

**仓库与 unit 内均不含口令，`git log` 里也不应出现**；口令只存在于上面那个 600 的 env 文件里。服务不得暴露到公网。


## 补办校园卡流程

前台首页「常见问题」上方多了一个橘色入口「补办校园卡」，点进去是六步引导。入口只在拿到流程数据时才出现：`/flow` 与 `flows.json` 都取不到就完全不显示，前台与原来一模一样。

- 六步：先挂失、暂停消费（校园网／武理微校园／圈存机，24 小时语音 027-87651807）→ 备齐本人有效身份证件 → 到卡务点或立德楼 1 楼学生事务大厅自助机核验身份、申请补卡 → 缴纳工本费（学校公开指南为 15 元，以卡务点现场公示为准）→ 领取新卡 → 领卡后修改初始密码并激活充值。内容由 `hall.json` 的 Q07 与 Q21 展开，并按网络信息中心等公开指南更新。
- 进度只存步号：`localStorage` 的 `hall-flow-card-replace` 里只有一个数字，重新进入会回到上次那一步并给出「从头开始」；**不存任何个人信息**。退出或点「完成」时删除该键。
- 进入流程时会停止正在进行的语音听写与朗读（`voice.js` 的 `cancelMic()` 与 `stopSpeech()`），避免麦克风与播报在流程视图里继续占用；语音层异常不影响流程入口。
- 第 3 步有「查看办理地点」。它调用 `app.js` 末尾暴露的 `window.hallMap.setRoute('B01')` 定位南湖立德楼，窄屏再 `openMap(true)` 放大；不走点窗口那条路，因此不会改变对话状态。脚本顺序异常导致 `window.hallMap` 不存在时，按钮静默降级，不抛异常。
- 接口：`GET /flow` 返回 `{flows:[{id,title,summary,step_count}]}`；`GET /flow/<id>` 返回完整流程（含 `steps`，不存在则 404）；`POST /flow/<id>/event` 请求体 `{"step":3,"action":"enter|advance|back|finish|exit"}`，合法返回 `{"ok":true}`，步号或动作非法返回 400。服务启动时校验 `public/flows.json`：缺 `flows`、`id` 重复、`steps` 为空都视为「无流程」，只打印一行诊断，其余功能照常。`/health` 追加 `flows` 字段。
- 看板：「统计图表」之下新增「办事流程」区块，显示每个流程的进入、完成、完成率与逐步骤到达条形图（canvas 手绘，无外部依赖、无内联脚本）。新表 `flow_events` 只存 `flow_id`、`step`、`action` 与时间戳，不含 IP、UA 或设备标识。逐步骤到达数为到达第 n 步的次数：`enter@n + advance@n + back@n`（`advance`/`back` 都是移动后上报，所以事件步号就是到达的步号）；`exit`/`finish` 是离开该步，不计入。没有会话 ID，同一个人走两遍、或来回翻步都会重复计数，仍是近似口径。
- 办事流程和材料按 `hall.json` 与官方公开信息整理，学校政策调整时以最新通知为准。


## 运行及维护

项目位于 `~/orange-hall`，当前语音资源位于 `~/.local/share/orange-speech`，两者独立。以下命令以桌面用户执行。

```sh
cd ~/orange-hall
systemctl --user status orange-hall.service
curl http://127.0.0.1:8088/health
systemctl --user restart orange-hall.service
```

服务启动时先提供文字和地图，再加载模型。health 中 asr、tts 表示两个模型的加载状态，无法反映麦克风或外放是否正常。若端口被占用，先检查原校园服务程序是否仍在运行。

在普通电脑上解压后进入 orange-hall 目录，用 Python 3.10 或更新版本运行 `python server.py` 并打开 http://127.0.0.1:8088/ 。仅基础功能需要 Python 标准库。无需构建前端。未配置离线语音时请使用文字和地图。

在新的同型号 Ubuntu 22.04 ARM64、Python 3.10 设备上复现时，把项目放到 `~/orange-hall`。可选运行 `python3 setup_speech.py` 下载并核对语音依赖，目标目录已存在时脚本直接退出。当前设备已配置，压缩包不包含二进制包和模型。语音识别使用 [Vosk 小型中文模型](https://alphacephei.com/vosk/models)，朗读使用 [Piper 中文语音](https://huggingface.co/rhasspy/piper-voices/tree/main/zh/zh_CN/huayan/medium)。下载需要网络，运行时本地处理。重新分发前请查看各组件和模型的许可及适用条件。

```sh
cd ~/orange-hall
mkdir -p ~/.config/systemd/user
install -m 644 orange-hall.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now orange-hall.service
```

## 数据与范围

- public/hall.json 包含三个分类、20 项服务、30 条办事指南。仅由可信开发者维护，纯文本字段不填 HTML。修改后重启服务并刷新网页。
- 20 项服务均带 `office`（承办单位）、`location`（办公地点与窗口）、`phone`（联系电话）、`hours`（办公时间）、`note`（办理提示）、`source`（官方信息来源链接），前台回答下方以「办事地点」卡片展示，后台知识库「服务」条目可直接修改；`campus.js` 的 `destinations` 同步把服务关联到地图地标（求实楼、立德楼、爱特楼、就业大楼、保卫处等）。
- 办事地点信息（2026-12-16 依武汉理工大学官方公开网页核对）：学工部内设机构一览表（stuplaza.whut.edu.cn，立德楼各办公室与学生资助、心理、就业、社区事务）、网络信息中心联系方式（nic.whut.edu.cn，爱特楼19—20楼及各校园卡服务点）、保卫处内设机构（bwc.whut.edu.cn，鉴一教学楼办事服务大厅与校园110）、档案馆与图书馆开放时间（lib.whut.edu.cn）、财务处及本科生院办公地点（东院求实楼／原东院综合楼，见迎新网及学院公开通知）。办公时间、窗口房间号和电话可能随学校调整变化，现场以学校最新公示为准。
- 办事口径来源（2026-12-15 依武汉理工大学官方公开网站整理）：本科生院 jwc.whut.edu.cn（休复学、成绩单、在读证明、缓考、选课与课表）；网络信息中心 nic.whut.edu.cn（校园卡挂失／解挂／补办、校园网接入、统一身份认证密码重置）；校园缴费平台 cwsf.whut.edu.cn 与财务处（学费缴纳、电子票据）；就业信息网 scc.whut.edu.cn（网上签约、职业发展咨询室）；图书馆 lib.whut.edu.cn（图书借阅管理办法）；心理健康教育中心 stuplaza.whut.edu.cn（心理咨询预约指南）；迎新网 welcome.whut.edu.cn（新生报到、绿色通道）；保卫处 bwc.whut.edu.cn（入校与来访邀约）；学生工作部（学生证补办、宿舍调整、资助与助学贷款）。以上为公开网页口径，可能与最新通知有差异，以学校官方发布为准。
- `public/guide.js` 负责本地词组匹配，`public/directory.js` 负责分类搜索与校方链接。`public/campus.js` 将部分服务关联到校园地标。服务编号仅供后台关联知识库、工单和语音使用。维护服务时请保留已有编号和事项顺序。
- kb.py 是零依赖的 BM25 检索（k1=1.5、b=0.75），admin.py 负责 SQLite 统计与知识库改写，accounts.py 负责账号、会话与成员审核，都只用 Python 标准库。检索在查询侧先剔除「什么／哪里／怎么办」这类疑问词，整句原样命中与窗口编号命中另有加权，避免小语料把疑问句当成主题。server.py 新增 `/catalog`、`/search`、`/ask`、`/admin/api/stats`、`/admin/api/kb`、`DELETE /admin/api/kb/<id>`、`/auth/me`、`/auth/register`、`/auth/login`、`/auth/logout` 与 `/admin/api/users`；/health 追加 kb 索引条数、db 状态、presence 与 llm。
- public/llm.js 增强咨询回答，public/dialogue.js 负责表单追问、播报和模型字段建议。
- public/admin.html、admin.css、admin.js 是运营看板，复用 public/style.css 的配色变量；public/login.html、login.js、auth.css 是登录注册页。后台账号体系见「后台账号与登录」：首个账号为管理员，后续注册需管理员审核；可选的口令弹窗仅用于兼容 `ADMIN_TOKEN`。
- public/voice.js 负责按需录音、转换采样率及回放。server.py 提供静态文件与限定范围的语音接口，speech.py 管理推理。无匹配时引导人工咨询。可识别部分追问，无法自由回答任意问题。
- 实测覆盖五种浏览器尺寸、服务目录点选、检索、追问、未知问题、模拟录音及朗读请求。真人普通话准确率、现场播放品质、性能指标和长时间稳定性仍需单独验收。

- public/flows.json 是「补办校园卡」的流程定义（纯数据，六步，字段见上文小节）。server.py 启动时校验它并据此提供 `/flow` 接口；public/flow.js 是引导视图，只依赖标准 Fetch 与 localStorage，取不到数据就不显示入口。

## 平板触控与语音

横屏可同时查看问答和地图，竖屏可上下浏览。点右上角喇叭启用自动朗读，或点回答旁的「朗读」。播放设备取决于打开页面的浏览器。若系统限制自动播放，请手动点击朗读。

私有 HTTPS 页面在用户点麦克风并授权后采集当前设备的语音，最多 15 秒，识别为文本后需要确认发送。使用 Tailscale Serve 时，服务端在用户级 systemd drop-in 中设置 `Environment=ORANGE_HALL_TABLET_ORIGIN=https://设备域名:8443`，替换成实际私有入口，末尾不加斜杠。只接受本地代理转发且 Origin 匹配的请求。没有配置时默认拒绝远端上传。局域网 HTTP 页仍按原有白名单控制板端拾音。公网访客页不启用此功能。

## 平板实时语音

在已经装好基础语音包的 ARM64 板上运行 `python3 setup_asr_plus.py`，随后重启 orange-hall。安装器校验依赖和模型的 SHA-256，模型放在用户数据目录，仓库不包含权重。使用 [sherpa-onnx 发布的模型](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models)。

- 浏览器获得授权后按约 550 毫秒的间隔把新增 PCM 发送到私有接口。Zipformer 中文流式模型显示临时字幕，停止时用完整录音交给本机 SenseVoice Small INT8 中文模式重新识别。分片和完整录音只在内存处理。取消或断开的预览在 22 秒内释放。
- 词表使用窗口名、别名和校园术语。可编辑识别结果，核对后手动发送。默认不保存录音，提交后的问题仍按现有规则计入统计。
- 未装增强包、复核模型加载失败或返回空文本时，最终识别尝试原有 Vosk。字幕失败不会阻止最终识别。通过 /health 的 asr_engine、captions 和 campus_terms 查看状态。
- 局域网 HTTP 远程调用板载麦克风保留 8 秒限制，只有整句复核。平板通过私有 HTTPS 入口使用本机麦克风。

## 线上办理（课程演示）

使用私有 HTTPS 入口或本机首页。注册了账号或设置了 ADMIN_TOKEN 即启用工单。数据库沿用 ORANGE_HALL_DB，应用启动时自动建表。只使用虚构资料，无校方业务接口。不要把后台或工单接口加入公网访客服务。

1. 点麦克风说「三号楼五零二室空调不制冷，帮我报修」「我在图书馆捡到一把蓝色雨伞」「预约明天上午十点去校园卡窗口补办」。也可以先点业务入口，再分次说。语音识别沿用现有模型，浏览器优先解析常用表达，疑难字段通过板端模型提取。核对缺失或有误的内容，点确认提交。
2. 保存查询码。系统只存其摘要和申请资料、办理记录。持码可查详情及在可取消状态撤销申请，勿分享。点结束办理清屏。演示数据会持续保存在板上。
3. 工作人员用已审核通过的账号登录 `admin.html`（或沿用 `ADMIN_TOKEN` 口令）进入“业务办理”，刷新工单，展开详情并填写处理意见。受理后可办结或驳回。结束后点右上角「退出登录」并关闭后台标签页。
4. 招领单受理后展示物品和地点。访客在“失物招领”展开招领公告，搜索后提交特征申请认领。工作人员核实后在认领单上办结，同时关闭原招领单。寻物单由工作人员核对后单独办结。
5. 预约暂用北京时间今天起七天内的工作日，每窗口每天 9、10、11、14、15、16 点各一个名额，提交即占位，取消或驳回释放。此规则不代表学校实际开放时间。

### 多轮语音和文字填表

- 在平板专用 HTTPS 入口或本机浏览器点击麦克风发起业务，默认开启连续对话。小橙追问播完、界面出现“正在收音”后直接回答。朗读时禁用麦克风音轨并断开录音处理。点“停止对话”、说“结束对话”、切换后台、手动编辑、15 秒未检测到回答或填完表单都会关闭收音。表单填好后想再用语音修改，请重新点麦克风。关闭自动朗读时保留单次录音，普通咨询、文字输入和局域网 HTTP 板载麦克风不会启动连续对话。点“本次对话”可看最近 16 条消息。结束办理、退出表单或空闲重置后丢弃草稿和本页对话。
- 可以先说“三号楼”再说“五零二室”，或先说“明天上午”再说“十点”。可用“改成五零三室”“改到下午三点”“办理事项改成余额转移”纠错。预约以服务端下发的可用时段为准。
- 下一问由表单状态和预设问题决定。语音只读问题和核对提醒。需要理解自由表达时，浏览器将当前一句、待补字段和有限的业务上下文发送给板上 POST /tickets/interpret。此接口不写咨询或工单表。模型只建议缺失项，文本必须能在本轮输入中找到，故障类型须在选项范围内。时间、窗口、房号、认领关联和提交均由业务逻辑控制。
- 模型繁忙、未就绪、超时或返回不可用时，保留已填信息并继续本地追问。可直接手动填表。说“确认提交”不会提交，只有点按钮才提交。
