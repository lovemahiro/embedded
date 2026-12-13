# 小橙 · 校园服务大厅

第 14 组课堂演示版本。大厅、时间、窗口、手续和材料皆为示例，请按实际情况核对替换。仅在受信任的演示局域网使用，无公网鉴权。

## 在香橙派上演示

登录 HwHiAiUser 桌面，双击「校园服务大厅」，或在 Firefox 打开 http://127.0.0.1:8088/ 。系统服务随用户登录启动。若文件管理器首次提示启动器信任确认，请先核对目标是本机上述地址。

- 点「校园卡丢了怎么办？」查看补卡步骤、所需证件，以及从南入口到 B01 的动态路线。继续问「怎么走」或「需要什么材料」。
- 点右侧 A02 窗口，查看方向，再点相关问题了解打印成绩单的流程。地图支持放大和滚动，点右上角可以单独查看。
- 在「办事指南」搜索「在读」或在「查找地点」输入 C05。用「重新开始」清除记录。连续无操作约 105 秒提示确认，约 120 秒恢复首页。
- 点麦克风并允许本机浏览器使用，清楚说一句普通话。停顿后自动结束，也可再点一次结束，最长 8 秒。核对识别文字后手动发送。点「朗读」播放回答，点「停止」中止。顶栏喇叭控制后续回答的自动朗读。默认关闭。
- 同一局域网的电脑可将香橙派当前 IP 加上端口 8088 打开页面。可在香橙派运行 `hostname -I` 查询 IP。朗读声音在访问页面的设备上播放。
- 获准的局域网电脑点击麦克风后，向香橙派上的麦克风说话。再点一次结束，最长 8 秒。香橙派通过 parec 采集并在内存中识别，浏览器只接收文字。香橙派本机通过回环地址打开时仍使用浏览器录音。

## 配置电脑远程提问

默认关闭，限可信局域网。用 `systemctl --user edit orange-hall.service` 添加下列设置，替换示例地址和设备名。电脑地址可用 Windows 的 `ipconfig` 查看，设备名在香橙派执行 `pactl list short sources` 获取。使用摄像头或 USB 麦克风输入源。

```ini
[Service]
Environment=HALL_MIC_CLIENT=192.168.1.20
Environment=HALL_MIC_SOURCE=替换为麦克风输入源名称
```

保存后运行 `systemctl --user restart orange-hall`。远程端通过香橙派 IPv4 地址访问。服务根据客户端 IP 限制使用，电脑 IP 变化时及时调整或移除此配置，防止原 IP 被其他设备使用。需要安装 parec 和 notify-send。HTTP 传输的识别文字未加密。
- 咨询历史在本页内存中，未保存访客录音和文字日志。演示时不要输入个人敏感资料。没有持续监听、摄像头识别、灯带控制、管理端或云端大模型。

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

- public/hall.json 包含三个区域、20 个点位、30 条事项。仅由可信开发者维护，纯文本字段不填 HTML。修改后重启服务并刷新网页。
- public/guide.js 负责本地词组匹配和基于固定过道的路线，public/map.js 绘制俯视图。服务为预设起点，无实时定位。窗口编号、条目顺序与首页推荐、追问规则及朗读对应，调整编号或增加点位时一同更新 public/app.js、public/guide.js、public/map.js 和 speech.py。
- public/voice.js 负责按需录音、转换采样率及回放。server.py 提供静态文件与限定范围的语音接口，speech.py 管理推理。无匹配时引导人工咨询。可识别部分追问，无法自由回答任意问题。
- 实测覆盖五种浏览器尺寸、全部窗口点选、检索、追问、未知问题、模拟录音及朗读请求。真人普通话准确率、现场播放品质、性能指标和长时间稳定性仍需单独验收。
