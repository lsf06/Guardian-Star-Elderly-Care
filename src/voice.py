#!/usr/bin/env python3
"""语音层。安全播报永远不依赖网络。

三级降级：
  1. audio/*.wav   —— 手机录的真人语音，aplay 直接播。延迟最低，断网也能用。
  2. edge-tts      —— 需要联网，音质好，仅用于「陪聊」这类非安全场景。
  3. print         —— 什么都没有时，至少让日志里有记录。

铁律：问候、消解、升级这三句必须走第 1 级。
用云 TTS 播报安全提示，等于把「老人有没有被问到」交给网络。
"""
import os
import subprocess
import threading
import time

AUDIO_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "audio")

# 键 -> 音频文件名。录制时对着手机念，存成 16kHz 单声道 WAV。
PHRASES = {
    "ask":        "ask.wav",         # 奶奶，有一阵子没看到您了，您还好吗？
    "ask_again":  "ask_again.wav",   # 您还好吗？拍拍这个按钮就行。
    "resolved":   "resolved.wav",    # 好的，您没事就好。
    "fault":      "fault.wav",       # 我这边的雷达好像没连上，请看一下线。
    "away":       "away.wav",        # 您要出门呀？路上慢点。
    "sos":        "sos.wav",         # 紧急求助！请帮忙拨打幺二零，或者联系家属。
    "checkin":    "checkin.wav",     # 奶奶，我来看看您。您拍一下手边的键，我就放心了。
    "sos_offline": "sos_offline.wav",  # 已收到求助，但当前通知未成功发送。
    "unclaimed": "unclaimed.wav",  # 家人尚未确认求助，请再次按红键或请邻居帮忙。
}

# 某一句还没录时的退路。点名用 ask.wav 顶上：内容不完全贴合，
# 但「有人在问」这件事必须发生 —— 不能因为少录一句就让点名变成哑巴。
FALLBACK = {"checkin": "ask", "sos_offline": "sos", "unclaimed": "sos"}


def phrase_seconds(key):
    """这句本地语音实际会播多久（秒）。缺失或不是 WAV 时返回 0。

    为什么需要它：喇叭的振动会被同一颗雷达当成微动。播报期间的「看到人」
    必须整段作废，否则设备会把自己说的话当成「人回来了」，把刚发起的事件取消掉。
    而冻结时长不能用一个拍出来的常数——六句录音 5~10 秒不等，差一倍。
    """
    if not key:
        return 0.0
    fn = PHRASES.get(key)
    alt = FALLBACK.get(key)
    for cand in (fn, PHRASES.get(alt) if alt else None):
        if not cand:
            continue
        path = os.path.join(AUDIO_DIR, cand)
        if not os.path.exists(path):
            continue
        try:
            import wave
            with wave.open(path, "rb") as w:
                return w.getnframes() / float(w.getframerate())
        except Exception:
            continue
    return 0.0


_PLAY_LOCK = threading.Lock()
_PLAY_STATE_LOCK = threading.Lock()
_CURRENT = {"state": None}


def _interrupt_current():
    """打断当前正在播放的音频（供 SOS 等高优先级播报使用）。"""
    with _PLAY_STATE_LOCK:
        state = _CURRENT.get("state")
    if state is None:
        return
    state["interrupted"] = True
    proc = state["proc"]
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass


def stop_speaking():
    """停止当前正在播放的音频（陪聊结束/安全事件抢占时使用）。"""
    _interrupt_current()


def _player_env(base=None):
    """播放器子进程环境：HOME 固定为当前用户家目录。

    systemd 服务若未设置 HOME，aplay 找不到 ~/.asoundrc，会退回默认声卡
    （Pi 上默认是 HDMI）并“静默成功”——音箱不响也没有报错。
    """
    env = dict(os.environ if base is None else base)
    try:
        import pwd
        home = pwd.getpwuid(os.getuid()).pw_dir
    except Exception:
        home = os.path.expanduser("~")
    if home:
        env["HOME"] = home
    return env


def _run_player(cmd, interrupt=False, timeout=20):
    if interrupt:
        _interrupt_current()
    with _PLAY_LOCK:
        if interrupt:
            _interrupt_current()
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                env=_player_env())
        state = {"proc": proc, "interrupted": False}
        with _PLAY_STATE_LOCK:
            _CURRENT["state"] = state
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = -1
        finally:
            with _PLAY_STATE_LOCK:
                if _CURRENT.get("state") is state:
                    _CURRENT["state"] = None
        if state["interrupted"]:
            return "interrupted"
        return "ok" if rc == 0 else "failed"


def play_file(path, interrupt=False):
    """播放本地音频。返回 "ok" / "interrupted" / False。

    interrupt=True 会先终止当前正在播放的音频再接管，用于 SOS 打断普通播报。
    """
    if not os.path.exists(path):
        return False
    # aplay 只吃 WAV；MP3 交给 ffplay。顺序反了会白跑一次失败。
    if path.lower().endswith(".mp3"):
        cmds = (["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path],
                ["mpg123", "-q", path])
    else:
        cmds = (["aplay", "-q", path],
                ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path])
    for cmd in cmds:
        res = _run_player(cmd, interrupt=interrupt)
        if res == "ok":
            return "ok"
        if res == "interrupted":
            return "interrupted"
    return False


def speak(text, key=None, strict=False, interrupt=False):
    """优先本地音频，其次在线合成，最后打印。返回实际使用的方式。

    strict=True 用于安全路径（问候 / 消解 / 故障 / SOS）：
    此时**绝不回退到联网 TTS**。理由是断网正好是你写在边界里的失效条件，
    而用云 TTS 播报安全提示，等于把「老人有没有被问到」交给网络。
    本地文件缺失时，用最响的方式报错并打印，让问题在调试期暴露，
    而不是在老人家里安静地不发生。

    interrupt=True 用于 SOS：打断正在播放的普通音频并优先接管。
    返回 "interrupted" 表示本次普通播报被打断，调用方不应再设置冻结窗。
    """
    if key and key in PHRASES:
        res = play_file(os.path.join(AUDIO_DIR, PHRASES[key]), interrupt=interrupt)
        if res == "ok":
            return "local"
        if res == "interrupted":
            return "interrupted"
        alt = FALLBACK.get(key)
        if alt:
            res = play_file(os.path.join(AUDIO_DIR, PHRASES[alt]), interrupt=interrupt)
            if res == "ok":
                print("[提示] audio/%s 缺失，本次用 %s 代替。" % (PHRASES[key], PHRASES[alt]))
                return "local"
            if res == "interrupted":
                return "interrupted"
        if strict:
            print("[!!] 安全语音缺失：audio/%s —— 这一句没有播出去。"
                  % PHRASES[key])
            print("     请录一段 16kHz 单声道 WAV 放进去。当前只打印，不出声：%s" % text)
            return "missing"
    try:
        import asyncio
        import edge_tts

        os.makedirs(AUDIO_DIR, exist_ok=True)
        out = os.path.join(AUDIO_DIR, "_cache.mp3")
        asyncio.run(edge_tts.Communicate(text, "zh-CN-XiaoxiaoNeural").save(out))
        res = play_file(out, interrupt=interrupt)
        if res == "ok":
            return "edge-tts"
        if res == "interrupted":
            return "interrupted"
    except Exception:
        pass
    print("[SPEAK] %s" % text)
    return "print"


def chat(text, timeout=20):
    """调用大模型。没有配 API Key 时返回一句兜底话，绝不抛异常。

    注意：这条路径属于「陪伴」，不属于「安全」。
    它挂了、断网了、限流了，设备的守护功能必须完全不受影响。
    """
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        return "（未配置 DEEPSEEK_API_KEY）我在呢，您慢慢说。"

    import json
    import urllib.request

    body = json.dumps({
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content":
             "你是一位耐心、语速慢、用词简单的陪伴助手，面对的是七八十岁的老人。"
             "每次回答不超过两句话，不超过 40 个字。不要用专业术语，不要用英文。"
             "如果对方提到身体不适、摔倒、疼痛、胸闷，立刻提醒他按红色求助键或让家人打 120。"
             "如果对方说不想活、想死、要伤害自己等，要温柔关心，明确劝他马上联系家人、"
             "按红色求助键，或拨打 120/110 和心理援助热线，不要说教或敷衍（这种情况可放宽到 3 句）。"},
            {"role": "user", "content": text},
        ],
        "temperature": 0.7,
        "max_tokens": 120,
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://api.deepseek.com/chat/completions",
        data=body,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        print("[CHAT] 调用失败：%s" % e)
        return "我这边有点听不清，您再说一遍好不好？"


def _push_channels(role="primary"):
    """按优先级列出已配置的通道。配几个发几个——报警场景宁可重复一条。

    ① WECOM_WEBHOOK —— 企业微信群机器人（官方叫「消息推送」）。
       20 条/分钟，官方未公布日上限。限制：只能加内部群，家属必须先成为
       企业成员（再用个人微信关注「微信插件」接收）。适合自家/课程试点。
    ② PUSHPLUS_TOKEN —— PushPlus 转微信服务号。200 条/天、同内容 1 小时
       最多 3 条，且**必须实名**否则返回 code=905。任何微信都能收，
       是「卖给陌生家庭」唯一现成可行的路。
    ③ WXPUSHER_SPT / WXPUSHER_APPTOKEN —— WxPusher。免费、无需实名，
       扫码即得 SPT（极简模式，POST /api/send/message/simple-push）。同样任何微信都能收。
       成功码是 code==1000（不是 200，容易写错）。
    ④ SERVERCHAN_SENDKEY —— Server酱。免费只有 5 条/天，够测试不够日常，
       仅作最后兜底。

    role="backup" 读取 GUARDIAN_BACKUP_ 前缀的同一组变量（例如
    GUARDIAN_BACKUP_WECOM_WEBHOOK / GUARDIAN_BACKUP_PUSHPLUS_TOKEN），
    让备用联系人可以是另一个群/另一个人。未配置时由 push_family 回退主通道。

    一个都没配时只打印。不假装送到。
    """
    prefix = "GUARDIAN_BACKUP_" if role == "backup" else ""

    def env(name):
        return os.environ.get(prefix + name, "").strip()

    chans = []
    hook = env("WECOM_WEBHOOK")
    if hook:
        chans.append(("wecom", hook))
    token = env("PUSHPLUS_TOKEN")
    if token:
        chans.append(("pushplus", token))
    spt = env("WXPUSHER_SPT")
    if spt:
        chans.append(("wxpusher_spt", spt))
    else:
        app = env("WXPUSHER_APPTOKEN")
        uids = env("WXPUSHER_UID")
        if app and uids:
            chans.append(("wxpusher", "%s|%s" % (app, uids)))
    key = env("SERVERCHAN_SENDKEY")
    if key:
        chans.append(("serverchan", key))
    return chans


def channel_summary():
    """通道配置摘要（只列通道类型，不泄露 token/webhook）。"""
    primary = [kind for kind, _ in _push_channels("primary")]
    backup = [kind for kind, _ in _push_channels("backup")]
    return {
        "primary": primary,
        "backup": backup,
        "primary_configured": bool(primary),
        "backup_configured": bool(backup),
    }


def _send_raw(text, attempts=3, timeout=10, role="primary"):
    """真正发送层（不含落库/队列）。返回 (ok, errors)。"""
    chans = _push_channels(role)
    if not chans and role == "backup":
        # 未配置独立备用通道：回退主通道，但文案已明确标注，不冒充独立联系人
        chans = _push_channels("primary")
        if chans:
            print("[PUSH] 未配置独立备用通道，改用主通道重发（消息内已标注）")
    if not chans:
        print("[PUSH] %s" % text)
        return False, ["no channel configured"]

    errors = []
    for kind, key in chans:
        last = None
        for i in range(max(1, attempts)):
            try:
                if kind == "wecom":
                    _push_wecom(key, text, timeout)
                elif kind == "wxpusher_spt":
                    _push_wxpusher_spt(key, text, timeout)
                elif kind == "wxpusher":
                    app, uids = key.split("|", 1)
                    _push_wxpusher(app, uids, text, timeout)
                elif kind == "serverchan":
                    _push_serverchan(key, text, timeout)
                else:
                    _push_once(key, text, timeout)
                return True, []             # 任一通道成功就算送达
            except Exception as e:
                last = e
                if i + 1 < max(1, attempts):
                    time.sleep(2 ** i)      # 1s, 2s
        errors.append("%s: %s" % (kind, last))

    print("[PUSH] 全部通道失败（各重试 %d 次）：%s"
          % (max(1, attempts), "; ".join(errors)))
    return False, errors


def push_family(text, attempts=3, timeout=10, event_id=None, to_backup=False):
    """推送给家属。按已配置的通道逐个发，任一成功即算送达。

    为什么不能只看 HTTP 200：PushPlus 在 token 过期、当日限额、内容被拦截时
    仍然回 200，业务码放在响应体的 `code` 里；企业微信同理，errcode 才是结论。
    只判状态码会把「没送到」记成「已送达」——而这条路径上的下一次调用，
    可能是老人按了红键。

    没配置任何通道就打印，并在文档里写明：此时本设备只有本地语音提醒。
    不要像某些方案那样，明明没有通知动作，却播报「已通知家属」。

    to_backup=True 时优先走 GUARDIAN_BACKUP_* 独立备用通道；未配置则回退
    主通道重发（调用方会在文案里明确标注「未配置独立备用通道」）。

    投递语义：
      - 同一 event_id 复用同一条待发记录；已 delivered 的直接返回 True，不重复发送；
      - 每次发送尝试写入 delivery_attempts（开始/结束时间、成功与否、错误）；
      - 不再在这里隐式 flush 旧 pending 行；事件层按同一 event_id 显式重试即可；
      - 失败保留 pending 供补发，>20s 才送达标 recovered（原始时间保留，不冒充实时）。
    """
    role = "backup" if to_backup else "primary"
    chans = _push_channels(role)
    if not chans and role == "backup":
        chans = _push_channels("primary")
    if not chans:
        print("[PUSH] %s" % text)
        return False

    from delivery import get_queue
    q = get_queue()

    if event_id:
        existing = q.find_by_event(event_id)
        if existing and existing["status"] == "delivered":
            return True

    row_id = q.enqueue("push", text, event_id=event_id)
    attempt_id = q.begin_attempt(row_id, event_id or "")
    ok, errors = _send_raw(text, attempts=attempts, timeout=timeout, role=role)
    err_text = "; ".join(str(e) for e in errors) or "all channels failed"
    q.finish_attempt(attempt_id, ok, "" if ok else err_text)
    if ok:
        st = q.mark_sent(row_id)
        if st == "recovered":
            print("[PUSH] 补发送达：原始时间已保留，不当作实时")
        return True

    q.mark_failed(row_id, err_text)
    _push_record_failure(text, err_text)
    return False


def _push_wecom(hook, text, timeout):
    """企业微信群机器人。返回体 errcode != 0 即失败。

    注意：webhook 的 key 等于群钥匙，泄露了谁都能往群里发消息。
    只从环境变量读，不写进仓库、不打印完整 URL。
    """
    import json
    import urllib.request

    body = json.dumps({
        "msgtype": "text",
        "text": {"content": "【守护星】%s" % text},
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(hook, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise RuntimeError("HTTP %s" % r.status)
        raw = r.read().decode("utf-8", "replace")
    data = json.loads(raw)
    code = int(data.get("errcode", -1))
    if code != 0:
        raise RuntimeError("errcode %s：%s" % (code, data.get("errmsg")))


def _push_once(token, text, timeout):
    import json
    import urllib.request

    body = json.dumps({"token": token, "title": "居家关怀提醒",
                       "content": text}).encode("utf-8")
    req = urllib.request.Request("https://www.pushplus.plus/send", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise RuntimeError("HTTP %s" % r.status)
        raw = r.read().decode("utf-8", "replace")
    data = json.loads(raw)
    if int(data.get("code", -1)) != 200:
        raise RuntimeError("业务码 %s：%s" % (data.get("code"), data.get("msg")))


def _push_wxpusher_spt(spt, text, timeout):
    """WxPusher 极简模式：POST simple-push（JSON），不需要建应用。

    以前用 GET /api/send/message/<spt>/<text>，正文放在 URL 路径里；
    2026-12-22 晚真机在推送文案追加外网处理页入口后触发 HTTP 400。
    官方文档也写明「含斜杠或较长的消息建议用 POST」，因此改为 POST
    /api/send/message/simple-push（body: spt/content/contentType=1），
    成功码仍是顶层 code == 1000（只表示任务已受理，不代表已送达）。

    扫码就能拿到 SPT，是最省事的接入方式；SPT 只放 ~/guardian.env，
    绝不写进日志/文档/仓库。
    """
    import json
    import urllib.request

    body = json.dumps({
        "spt": spt,
        "content": text,
        "contentType": 1,
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        "https://wxpusher.zjiecode.com/api/send/message/simple-push",
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise RuntimeError("HTTP %s" % r.status)
        raw = r.read().decode("utf-8", "replace")
    data = json.loads(raw)
    if int(data.get("code", -1)) != 1000:
        raise RuntimeError("code %s：%s" % (data.get("code"), data.get("msg")))


def _push_wxpusher(app_token, uids, text, timeout):
    """WxPusher 标准模式：appToken + UID 列表，POST 发送。"""
    import json
    import urllib.request

    body = json.dumps({
        "appToken": app_token,
        "content": "【守护星】%s" % text,
        "contentType": 1,
        "uids": [u.strip() for u in uids.split(",") if u.strip()],
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        "https://wxpusher.zjiecode.com/api/send/message", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise RuntimeError("HTTP %s" % r.status)
        raw = r.read().decode("utf-8", "replace")
    data = json.loads(raw)
    if int(data.get("code", -1)) != 1000:
        raise RuntimeError("code %s：%s" % (data.get("code"), data.get("msg")))


def _push_serverchan(sendkey, text, timeout):
    """Server酱。免费只有 5 条/天——够验证链路，不够日常用。

    成功码是 code == 0（又是另一个数字，三个平台三种约定：
    企微 errcode==0、PushPlus code==200、WxPusher code==1000、Server酱 code==0）。
    """
    import json
    import urllib.parse
    import urllib.request

    body = urllib.parse.urlencode({
        "title": "守护星提醒",
        "desp": text,
    }).encode("utf-8")
    url = "https://sctapi.ftqq.com/%s.send" % sendkey
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise RuntimeError("HTTP %s" % r.status)
        raw = r.read().decode("utf-8", "replace")
    data = json.loads(raw)
    if int(data.get("code", -1)) != 0:
        raise RuntimeError("code %s：%s" % (data.get("code"), data.get("message")))


def _push_record_failure(text, err):
    """失败落盘，供人工补发与事后取证。写失败不能再抛，否则救不了人还崩程序。"""
    import json
    import time as _t

    try:
        path = os.path.join(os.path.dirname(AUDIO_DIR), "data", "_push_failed.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": _t.strftime("%Y-%m-%d %H:%M:%S"),
                "text": text,
                "error": str(err),
            }, ensure_ascii=False) + "\n")
    except Exception:
        pass

