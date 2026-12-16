# 守护星 Guardian — 判定状态机
#
# 这一层不碰硬件、不碰时间：所有输入都是 (now, seen, door_open, pressed)，
# 所有输出都是事件列表。所以它能在没有树莓派的情况下被完整测试。
#
# 设计要点（每一条都对应一个真实的翻车方式）：
#   1. 锁存：一次静默只问一次、只推一次。人重新出现或门开才解锁。
#      —— 没有它，else 分支里一句 last_seen = now 就会变成每 T 秒轮询骚扰。
#   2. 心跳：超过 heartbeat 秒没收到任何帧 -> 设备异常，而不是「人消失」。
#      —— 没有它，USB 松一下就把「家里有人」报成「老人失踪」。
#   3. 武装：必须在本次在家期间真的看到过人，才允许触发。
#      —— 没有它，家里根本没人时会一直问候空气。
#   4. 出门：门开 >= away_confirm 判离家；短时开关门压制 suppress_short 秒。
#      —— 没有它，一次拿快递就让系统误判一整天。
#   5. 启动自检：上电后迟迟看不到人 -> 提示摆放位置，而不是安静地什么都不做。
#   6. 占比判定：用「窗口内无人的帧占比」而不是「连续多少秒没看到」。
#      —— 没有它，一次偶发误检就把计时器清零，真正的屏息永远触发不了。
#         这个坑是真跑数据才会发现的：8% 的杂散帧足以让连续判定彻底失效。
#   7. 每日点名：静默判定只抓得到「人从雷达里消失」，抓不到「人还在、但动不了」。
#      —— 没有它，倒地不起仍在呼吸的人，设备到死都不会说一句话。
#         点名把承诺从「无界」变成「有界」：最长到下一次点名，一定有人知道。
#         它同时让「设备被拔掉」变成可观测事件：家属收不到「今日已完成主动确认」。

from collections import deque
from dataclasses import dataclass


def parse_checkin_times(value):
    """把主动确认计划解析成小时数元组。支持 "9:00,20:00" 或 (9, 20) 等写法。"""
    if value is None:
        return ()
    if isinstance(value, str):
        items = [x.strip() for x in value.split(",") if x.strip()]
    else:
        items = list(value)
    hours = []
    for it in items:
        if isinstance(it, str) and ":" in it:
            h, m = it.split(":", 1)
            hours.append(int(h) + int(m) / 60.0)
        else:
            hours.append(float(it))
    return tuple(hours)


@dataclass
class Config:
    silence: float = 90.0            # 观察窗口长度（产品 90s，演示 20s）
    absent_ratio: float = 0.2        # 窗口内「看得到」的帧占比低于此值，判为消失
    answer_window: float = 30.0      # 问候后等多久算无应答（不要用 15s，老人找眼镜都不够）
    second_ask_after: float = 15.0   # 第一次问候后多久补问一句（ask_again）。
    #   必须 < answer_window，否则第二句永远来不及说。
    #   这一句不是重复：第一句是「您还好吗」，第二句是「您按一下手边的键好吗」——
    #   从询问变成指令，对听力不好、反应慢的老人是完全不同的两句话。
    away_confirm: float = 10.0       # 门开超过多久判为离家。必须 < silence，否则问候会抢在门磁前面
    suppress_short: float = 120.0    # 短时开关门后压制多久
    after_resolve_quiet: float = 600.0
    #   按键消解后的安静期。按键是老人明确说「我没事」，不能 20 秒后又问一遍。
    #   但它不是永久免疫：安静期一过，若仍持续看不到人，还是要再问一次，
    #   否则就成了「老人拍完键、随后真的倒下，系统从此沉默」。
    #   这两个数（quiet 与 max_asks_per_visit）一起兜住这个两难。
    heartbeat: float = 5.0           # 多久收不到帧判设备异常
    speech_freeze: float = 3.0       # 播报后冻结判定多久（防自激）
    startup_check: float = 60.0      # 上电多久未检测到人给出提示
    # ---- 每日点名（补的是整个项目最大的洞）----------------------------
    # 静默判定只认一件事：人从雷达里消失了。
    # 但「倒地不起、仍在呼吸」的人，雷达一直看得见，占比判定永远不触发，
    # 于是设备对最危险的场景一言不发 —— 客户会当场问：那我买它干什么。
    # 点名把「无界盲区」变成「有界上限」：人在但不应答，最长到下一次点名必被发现。
    # 它同时解决第二个问题：设备被拔掉/坏了，家属端收不到「今日已完成主动确认」，
    # 也就成了可观测事件 —— 而这恰恰是市面设备最常见的真实死法。
    # 主动确认计划：原型的默认值，家庭可配置（如 "7:30,21:00"）。9/20 只是默认。
    checkin_times: tuple = (9, 20)
    checkin_text: str = "奶奶，我来看看您。您拍一下手边的键，我就放心了。"
    checkin_grace: float = 1800.0    # 到点后若正忙/离家/故障，最多保留多久仍补问
    checkin_paused: bool = False     # 暂停定时主动确认（不中断已在进行的一次）
    escalate_hold: float = 1800.0    # 点名升级后锁存多久，之后允许重新判定
    max_asks_per_visit: int = 2      # 同一次在家最多问候几次。
    #   设成 2：第一次问，没回应就升级；之后再问也不会有新信息，
    #   只会变成骚扰。它同时兜住「按键消解 -> 冷却到 -> 再问」这个环路，
    #   否则老人每按一次键，20 秒后又被问一句「您还好吗」。
    ask_text: str = "奶奶，有一阵子没看到您了，您还好吗？"
    ask_text_again: str = "我有点担心，您按一下手边的键好吗？"
    resolved_text: str = "好的，您没事就好。"
    push_text: str = "老人较长时间未活动且未回应问候，建议致电确认。"
    checkin_push_text: str = "今日尚未完成主动确认：老人未按键回应，请尽快联系确认。"

    def __post_init__(self):
        self.checkin_times = parse_checkin_times(self.checkin_times)


def _crossed(prev, cur, target):
    """prev -> cur 这段里有没有跨过 target（秒）。要处理跨零点。"""
    if prev <= cur:
        return prev <= target < cur
    return target >= prev or target < cur


class Guardian:
    """状态：mode ∈ {HOME, AWAY, FAULT}；episode ∈ {None, asking, escalated, resolved}"""

    def __init__(self, cfg=None, t0=0.0):
        self.cfg = cfg or Config()
        self.mode = "HOME"
        self.episode = None
        self.boot = t0
        self.last_seen = t0
        self.last_frame = t0
        self.ask_at = 0.0
        self.ep_start = 0.0     # 本次事件第一句的时间：升级与补问都从它算起
        self.door_since = None
        self.armed = False          # 本次在家期间见过人
        self.ever_seen = False
        self.visit_asks = 0         # 本次在场已问候次数（每次重新武装清零）
        self.suppress_until = 0.0   # 冷却截止
        self.startup_warned = False
        self.hist = deque()         # (t, seen) 滑动窗口，用来算「看不到人」的占比
        self.tod_prev = None        # 上一次的「当天秒数」，用来判断有没有跨过点名时刻
        self.checkin_due = False    # 已跨过点名时刻，等一个「人在场」的时机
        self.checkin_due_at = 0.0   # 到点时刻，用于 checkin_grace 过期判断
        self.checkin_paused = bool(getattr(self.cfg, "checkin_paused", False))
        self.ask_kind = None        # "silence" 或 "checkin"：决定这次事件靠什么结束
        self.asked_again = False    # 本次事件里第二句补问说过了没有
        self.speech_end = 0.0       # 正在播报，播到这个时刻为止。期间的「看到人」不可信
        self.counts = {"ask": 0, "escalate": 0, "chat": 0, "fault": 0,
                       "checkin": 0, "checkin_ok": 0}

    def speaking_for(self, now, seconds):
        """宣告「我刚开口，这句话还要播 seconds 秒」。

        必须在真正播放的同一时刻调用，且 seconds 要用**音频真实长度**，
        不能用常数。原因有两层，第二层是漏报：

        1) 播报的振动会被同一颗雷达读成微动 → 窗口里的「看到人」变多；
        2) 更糟的是，「看到人」会取消正在进行的静默事件。如果冻结时长比
           音频短（原来固定 3 s，而录的句子有 8 s），那么第 3 秒之后
           雷达就会把我们自己的声音当成「人回来了」，事件被取消，
           真的没回应也不会推送 —— 这是一次静默的漏报。
        """
        if seconds and seconds > 0:
            self.speech_end = max(self.speech_end, now + seconds)
            self.suppress_until = max(self.suppress_until, now + seconds)

    def occupancy(self, now):
        """返回 (窗口内看得到的帧占比, 窗口实际跨度秒数)。"""
        cfg = self.cfg
        while self.hist and now - self.hist[0][0] > cfg.silence:
            self.hist.popleft()
        if not self.hist:
            return 0.0, 0.0
        span = now - self.hist[0][0]
        seen = sum(1 for _, s in self.hist if s)
        return seen / len(self.hist), span

    # ------------------------------------------------------------------
    def update(self, now, seen=None, door_open=False, pressed=False, frame_ok=True,
               now_tod=None):
        """喂一帧状态，返回事件列表 [(kind, text), ...]。

        now_tod 是「当天已过秒数」(0..86400)。传 None 就关闭点名，
        这样已有的测试与演示可以完全不变。
        """
        cfg = self.cfg
        ev = []

        if frame_ok:
            self.last_frame = now

        # 0) 有没有跨过点名时刻 -------------------------------------------
        # 与雷达无关：雷达坏了/断流时，定时主动确认仍然必须发生。
        if now_tod is not None:
            if self.tod_prev is not None:
                for hh in cfg.checkin_times:
                    if _crossed(self.tod_prev, float(now_tod), float(hh) * 3600.0):
                        if not (self.checkin_paused or cfg.checkin_paused) \
                                and not self.checkin_due:
                            self.checkin_due = True
                            self.checkin_due_at = now
            self.tod_prev = float(now_tod)

        if (self.checkin_paused or cfg.checkin_paused) and self.checkin_due:
            self.checkin_due = False
        if self.checkin_due and now - self.checkin_due_at > cfg.checkin_grace:
            self.checkin_due = False

        # 1.5) resolved 冷却到期必须回到 None ------------------------------
        if self.episode == "resolved" and now >= self.suppress_until:
            self.episode = None
            self.ask_kind = None

        # 1) 心跳 --------------------------------------------------------
        if now - self.last_frame > cfg.heartbeat:
            if self.mode != "FAULT":
                self.mode = "FAULT"
                # 静默询问依赖雷达，进 FAULT 就结束；主动确认不依赖雷达，保留。
                if self.episode is not None and self.ask_kind != "checkin":
                    self.episode = None
                    self.ask_kind = None
                self.counts["fault"] += 1
                ev.append(("fault", "雷达超过 %d 秒没有输出，设备异常，请检查接线"
                           % int(cfg.heartbeat)))
            self._fault_checkin(now, pressed, ev)
            return ev
        if self.mode == "FAULT":
            self.mode = "HOME"
            self.armed = False
            ev.append(("recovered", "设备已恢复"))

        if seen is not None:
            seen = bool(seen)
        else:
            seen = False
        # 播报期间的「看到人」一律作废：那是喇叭的振动，不是人。
        # 只看这一行会以为它只是个降噪，实际上它挡的是「设备把自己的声音
        # 当成老人回来了，于是取消事件、不推送」——一次彻底的漏报。
        if seen and now < self.speech_end:
            seen = False
        self.hist.append((now, seen))

        # 2) 门磁 --------------------------------------------------------
        if door_open:
            if self.door_since is None:
                self.door_since = now
            if seen:
                # 门开着但雷达看得见人（通风/拿快递）：重新计时，不累计离家
                self.door_since = now
            if (now - self.door_since >= cfg.away_confirm) and self.mode != "AWAY" \
                    and not seen:
                self.mode = "AWAY"
                self.episode = None
                self.ask_kind = None
                self.checkin_due = False   # 人已经出门了，别在他回来时补问一句
                self.armed = False
                self.suppress_until = 0.0
                ev.append(("away", "门已开启超过 %d 秒，判定为离家" % int(cfg.away_confirm)))
        else:
            if self.door_since is not None:
                dur = now - self.door_since
                self.door_since = None
                if self.mode == "AWAY":
                    self.mode = "HOME"
                    self.armed = False          # 回家后必须重新看到人，才允许再次武装
                    ev.append(("home", "门已关闭，退出离家模式"))
                elif dur < cfg.away_confirm:
                    self.suppress_until = now + cfg.suppress_short
                    ev.append(("short_door", "短时开关门 %.0f 秒，压制判定 %.0f 秒"
                               % (dur, cfg.suppress_short)))

        # 3) 看到人 ------------------------------------------------------
        if seen:
            if not self.armed:
                # 刚上电，或刚从离家模式回来：窗口里的历史不算数。
                # 不清空的话，上电前那 60 秒「无人」会被算成静默，一看到人就立刻问候。
                self.hist.clear()
                self.hist.append((now, True))
                self.visit_asks = 0          # 新的在场周期，问候配额重置
            self.last_seen = now
            self.armed = True
            self.ever_seen = True
            self.suppress_until = 0.0
            # 「人回来了」只对静默事件成立。点名事件里人本来一直在场，
            # 凭什么因为雷达还看得见他，就判定他没事？—— 那正是这个洞本身。
            if self.episode is not None and self.ask_kind != "checkin":
                self.episode = None              # 人回来了，本次事件结束
                self.ask_kind = None
            if self.mode == "AWAY" and not door_open:
                self.mode = "HOME"
                ev.append(("home", "雷达看到人，判定已回家"))

        # 4) 按键 --------------------------------------------------------
        if pressed:
            # 按键是「人在」最强的证据——比雷达确定得多：能读到电平，就是有人在按。
            # 不把它计入窗口，就会出现「老人刚拍完键，20 秒后又被问您还好吗」。
            self.hist.append((now, True))
            self.last_seen = now
            self.armed = True
            self.ever_seen = True
            did_checkin = False
            # 人刚按过键：他不但能动，而且刚刚表达过。
            # 今天这次点名就此免掉，否则就是「刚聊完天又被问您还好吗」。
            if self.checkin_due:
                self.checkin_due = False
                self._checkin_ok(ev)
                did_checkin = True
            if self.episode in ("asking", "escalated"):
                if self.ask_kind == "checkin":
                    # 家属端每天要看到的就是这一条「人按了、人没事」。
                    # 收不到它，说明设备本身出了问题 —— 这比报警更有用。
                    # 注意：必须真的发出去（guardian_main 里会 push），只在计数里
                    # 加一是不够的；否则「家属当天收不到平安就知道被拔了」是句空话。
                    self._checkin_ok(ev)
                    did_checkin = True
                self.episode = "resolved"
                self.ask_kind = None
                self.suppress_until = now + cfg.after_resolve_quiet
                self.counts_inc("ask_ok")
                ev.append(("resolved", cfg.resolved_text))
            elif (not did_checkin and self.mode == "HOME" and
                  (self.episode is None or self.episode == "resolved")):
                # 已消解状态下按键，是老人主动想说话，不该被安全冷却挡住。
                # 绿键用于主动确认时只算确认，不再额外触发对话。
                self.counts["chat"] += 1
                # 聊完补一段安静期，但不缩短已有的安全冷却。
                self.suppress_until = max(self.suppress_until,
                                          now + cfg.suppress_short)
                ev.append(("chat", ""))          # 唤醒对话，不属于安全路径

        # 5) 触发 --------------------------------------------------------
        occ, span = self.occupancy(now)
        if (self.mode == "HOME"
                and self.armed
                and self.episode is None
                and self.visit_asks < cfg.max_asks_per_visit
                and now >= self.suppress_until
                and span >= cfg.silence * 0.9        # 窗口必须基本填满
                and occ <= cfg.absent_ratio):        # 而不是「连续 N 秒没看到」
            self.episode = "asking"
            self.ask_kind = "silence"
            self.asked_again = False
            self.ask_at = now
            self.ep_start = now
            self.visit_asks += 1
            self.suppress_until = now + cfg.speech_freeze
            self.counts["ask"] += 1
            ev.append(("ask", cfg.ask_text))

        # 6) 补问一句（从「您还好吗」变成「您按一下键好吗」）----------------
        elif (self.episode == "asking"
                and not self.asked_again
                and now - self.ep_start >= cfg.second_ask_after):
            self.asked_again = True
            self.suppress_until = now + cfg.speech_freeze
            self.counts["ask"] += 1
            ev.append(("ask_again", cfg.ask_text_again))

        # 6.2) 无应答升级（只升一次，之后锁存到人出现或门开）-----------------
        # 从**第一句**开始计时，所以补问不会把 30 秒拖成 45 秒。
        elif self.episode == "asking" and now - self.ep_start >= cfg.answer_window:
            self.episode = "escalated"
            self.counts["escalate"] += 1
            ev.append(("escalate",
                       cfg.checkin_push_text if self.ask_kind == "checkin"
                       else cfg.push_text))

        # 6.5) 到点点名 --------------------------------------------------
        # 这一条补的就是「人在、但一动不动也不应答」——静默判定永远抓不到它，
        # 因为雷达一直看得见人，占比永远不达标。
        # 放在 elif 链里，是为了避免点名和静默在同一帧各问一次。
        elif self.checkin_due:
            if (self.mode == "HOME"
                    and self.armed
                    and self.episode is None
                    and now >= self.suppress_until
                    and self.occupancy(now)[0] > cfg.absent_ratio):  # 人在场才点名
                self.checkin_due = False
                self.episode = "asking"
                self.ask_kind = "checkin"
                self.asked_again = False
                self.ask_at = now
                self.ep_start = now
                self.suppress_until = now + cfg.speech_freeze
                self.counts["checkin"] += 1
                ev.append(("checkin", cfg.checkin_text))
            # 人不在场/正忙就先保留到 checkin_grace 到期，别冲空房间说话。

        # 6.6) 点名升级后的锁存释放 ----------------------------------------
        # 静默事件的锁存靠「人重新出现」解锁；点名事件里人一直在场，
        # 没有这个出口就会永久免疫 —— 又是一个「拍完键从此沉默」的同款漏洞。
        if (self.episode == "escalated" and self.ask_kind == "checkin"
                and now - self.ep_start >= cfg.escalate_hold):
            self.episode = None
            self.ask_kind = None

        # 7) 启动自检 ----------------------------------------------------
        if (not self.ever_seen) and (not self.startup_warned) \
                and now - self.boot >= cfg.startup_check and self.mode != "FAULT":
            self.startup_warned = True
            ev.append(("startup", "启动 %d 秒仍未检测到人，请检查摆放位置与雷达朝向"
                       % int(cfg.startup_check)))

        return ev

    def _fault_checkin(self, now, pressed, ev):
        """雷达 FAULT 期间的主动确认与绿键确认：不依赖雷达观测。"""
        cfg = self.cfg
        if (self.checkin_paused or cfg.checkin_paused) and self.checkin_due:
            self.checkin_due = False

        did_checkin = False
        if pressed:
            self.last_seen = now
            if self.checkin_due:
                self.checkin_due = False
                self._checkin_ok(ev)
                did_checkin = True
            if self.episode in ("asking", "escalated") and self.ask_kind == "checkin":
                self._checkin_ok(ev)
                did_checkin = True
                self.episode = "resolved"
                self.ask_kind = None
                self.suppress_until = now + cfg.after_resolve_quiet
                self.counts_inc("ask_ok")
                ev.append(("resolved", cfg.resolved_text))
            elif self.episode is None and not did_checkin:
                # 雷达坏时按绿键仍记为一次主动确认
                self._checkin_ok(ev)

        if (self.checkin_due and self.episode is None
                and now >= self.suppress_until):
            self.checkin_due = False
            self.episode = "asking"
            self.ask_kind = "checkin"
            self.asked_again = False
            self.ask_at = now
            self.ep_start = now
            self.suppress_until = now + cfg.speech_freeze
            self.counts["checkin"] += 1
            ev.append(("checkin", cfg.checkin_text))

        if self.episode == "asking" and self.ask_kind == "checkin":
            if not self.asked_again and now - self.ep_start >= cfg.second_ask_after:
                self.asked_again = True
                self.suppress_until = now + cfg.speech_freeze
                self.counts["ask"] += 1
                ev.append(("ask_again", cfg.ask_text_again))
            elif now - self.ep_start >= cfg.answer_window:
                self.episode = "escalated"
                self.counts["escalate"] += 1
                ev.append(("escalate", cfg.checkin_push_text))

        if (self.episode == "escalated" and self.ask_kind == "checkin"
                and now - self.ep_start >= cfg.escalate_hold):
            self.episode = None
            self.ask_kind = None

    # ------------------------------------------------------------------
    def _checkin_ok(self, ev):
        """记一次「今日已完成主动确认」，并保证每次调用只产生一个事件。

        两条路径会走到这里：点名那一分钟正好按了键（checkin_due 分支），
        以及点名已经在进行中、老人隔了一分钟才按（episode 分支）。
        两条都必须发——家属端要的是「今天完成了主动确认」，不是「哪条路径完成了」。
        绿键只证明老人按得动、听到了提醒，不证明安全。
        """
        self.counts["checkin_ok"] += 1
        if not any(k == "checkin_ok" for k, _ in ev):
            ev.append(("checkin_ok", "今日已完成主动确认：老人已按键回应。"))

    def counts_inc(self, k):
        self.counts[k] = self.counts.get(k, 0) + 1

    def snapshot(self):
        return {
            "mode": self.mode,
            "episode": self.episode,
            "armed": self.armed,
            "last_seen": round(self.last_seen, 1),
            "suppress_until": round(self.suppress_until, 1),
            "ask_kind": self.ask_kind,
            "checkin_due": self.checkin_due,
        }
