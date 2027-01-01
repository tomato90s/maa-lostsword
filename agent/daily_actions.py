"""Bounded daily flows for the current Chinese Lost Sword UI."""
import json
import re
import time
from datetime import datetime
from pathlib import Path

from maa.custom_action import CustomAction
from maa.define import Rect
from maa.pipeline import JOCR

from agent import speed_mode
from agent.local_actions import action_param


class ScreenAction(CustomAction):
    label = "日常"
    timeout = 120
    connection_wait_used = 0.
    reward_roi = (350, 65, 650, 335)

    def run(self, context, argv):
        try:
            self.context = context
            self.argv = argv
            self.param = json.loads(argv.custom_action_param or "{}")
            if self.param is None:
                self.param = {}
            if not isinstance(self.param, dict):
                raise RuntimeError("任务参数必须为对象")
            self.deadline = time.monotonic() + self.timeout
            self.connection_wait_used = 0.
            if speed_mode.is_fast():
                speed_mode.apply_fast_pipeline(context)
            self.capture()
            return self.execute()
        except Exception as exc:
            self.log(str(exc))
            return False

    def check(self):
        if self.context.tasker.stopping:
            raise RuntimeError("任务已停止")
        if time.monotonic() >= self.deadline:
            raise RuntimeError("达到等待上限，停止当前任务")

    def pause(self, seconds=.4):
        seconds = speed_mode.scale_delay(seconds)
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.check()
            time.sleep(min(.1, max(0, until - time.monotonic())))

    def capture(self):
        self.check()
        controller = self.context.tasker.controller
        started = time.monotonic()
        budget = max(0., 180. - self.connection_wait_used)
        recovering = False
        try:
            while True:
                if self.context.tasker.stopping:
                    raise RuntimeError("任务已停止")
                try:
                    if not controller.post_screencap().wait().succeeded:
                        raise RuntimeError("截图操作返回失败")
                    image = controller.cached_image
                except RuntimeError as exc:
                    # Only retry observation. A failed input may already have
                    # reached the game and must never be replayed here.
                    self.image = None
                    if not recovering:
                        self.log(f"截图连接异常，暂停输入，最多等待{budget:.0f}秒，每5秒重新截图：{exc}")
                        recovering = True
                    remaining = budget - (time.monotonic() - started)
                    if remaining <= 0:
                        raise RuntimeError(f"连接恢复等待累计达到180秒，仍无法截图：{exc}") from exc
                    until = time.monotonic() + min(5., remaining)
                    while time.monotonic() < until:
                        if self.context.tasker.stopping:
                            raise RuntimeError("任务已停止")
                        time.sleep(min(.1, max(0., until - time.monotonic())))
                    continue
                if image.shape[:2] != (720, 1280):
                    raise RuntimeError("游戏截图须为1280x720")
                break
        finally:
            if recovering:
                waited = time.monotonic() - started
                self.connection_wait_used += waited
                self.deadline += waited
        self.check()
        self.image = image
        if recovering:
            self.log("已重新取得游戏截图，继续核对当前页面；未重发断线前的点击")
        return self.image

    def ocr(self, pattern=r".+", roi=(0, 0, 1280, 720), only_rec=False):
        self.check()
        result = self.context.run_recognition_direct(
            "OCR", JOCR(expected=[pattern], roi=list(roi), only_rec=only_rec), self.image)
        rows = result.filtered_results if result and result.hit else []
        for row in rows:
            if not isinstance(row.box, Rect):
                row.box = Rect(*row.box)
        return rows

    def find(self, pattern, roi=(0, 0, 1280, 720)):
        rows = self.ocr(pattern, roi)
        return max(rows, key=lambda row: row.score) if rows else None

    def node(self, name):
        self.check()
        result = self.context.run_recognition(name, self.image)
        return result if result and result.hit else None

    def click(self, x, y, delay=.5):
        self.check()
        if not (0 <= x < 1280 and 0 <= y < 720):
            raise RuntimeError("点击坐标超出游戏画面")
        if not self.context.tasker.controller.post_click(int(x), int(y)).wait().succeeded:
            raise RuntimeError("点击失败")
        self.pause(delay)
        self.capture()

    def click_row(self, row, delay=.5):
        box = row.box
        if not isinstance(box, Rect):
            box = Rect(*box)
        self.click(box.x + box.w // 2, box.y + box.h // 2, delay)

    def wait_for(self, predicate, attempts=12, stable=1):
        """Wait for observed UI state without repeating any input."""
        hits = 0
        for _ in range(attempts):
            self.capture()
            hits = hits + 1 if predicate() else 0
            if hits >= stable:
                return True
            self.pause(.4)
        return False

    def swipe(self, x1, y1, x2, y2):
        self.check()
        if not self.context.tasker.controller.post_swipe(x1, y1, x2, y2, 400).wait().succeeded:
            raise RuntimeError("滑动失败")
        self.pause()
        self.capture()

    def policy(self, name):
        return action_param(self.context.get_node_data(name))

    def log(self, message):
        print(f"[{self.label}] {message}", flush=True)

    def close_reward(self):
        pattern = r"已获得道具|扫荡奖励|合成结果|制作结果|领取成功"
        hit = self.find(pattern, self.reward_roi)
        if not hit:
            return False
        # The raid's practice switch is directly behind the old (640, 680)
        # dismissal point. Recheck the opening animation and tap above all
        # bottom controls, then observe the fade-out without clicking again.
        # Reward modals ignore taps during their ~1s opening animation even
        # in fast mode, so preserve a full 1s pre-tap settle and fade window.
        fast = speed_mode.is_fast()
        self.pause(2.5 if fast else 1)
        self.capture()
        hit = self.find(pattern, self.reward_roi)
        if hit:
            # Multi-item 制作结果 reveals each crafted item and only dismisses
            # when tapping the bottom "点击关闭画面。" caption once it appears.
            dismiss = None
            if "制作结果" in getattr(hit, "text", ""):
                self.wait_for(lambda: self.find(r"点击关闭画面", (450, 590, 380, 90)),
                              attempts=12, stable=1)
                dismiss = self.find(r"点击关闭画面", (450, 590, 380, 90))
            if dismiss:
                self.click_row(dismiss, 1)
            else:
                self.click(640, 550, 1)
            if not self.wait_for(lambda: not self.find(pattern, self.reward_roi),
                                 attempts=20 if fast else 12, stable=2):
                raise RuntimeError("奖励关闭后仍未消失，停止重复点击并保留当前画面")
        return True

    def close_retry_notice(self):
        pattern, roi = r"^请稍后再试[。.!！]?$", (450, 300, 380, 110)
        if not self.find(pattern, roi):
            return False
        # This is a notice's centered button, not a purchase confirmation.
        confirm = self.find(r"^确认$|^确定$", (470, 435, 340, 75))
        if not confirm:
            raise RuntimeError("游戏提示请稍后再试，但未找到提示框的确认按钮")
        self.click_row(confirm, .8)
        if not self.wait_for(lambda: not self.find(pattern, roi), attempts=12, stable=2):
            raise RuntimeError("游戏提示请稍后再试，关闭提示后仍未消失")
        return True


class VillageReturnLobby(ScreenAction):
    label = "村庄返回大厅"
    timeout = 40

    def destination(self):
        return self.find(r"^前往大厅$", (820, 650, 350, 60))

    def execute(self):
        # Probe a fresh controller frame. The pipeline's first village frame
        # can miss the HUD even while direct recognition sees it clearly.
        if not (self.destination() or self.node("LocalVillageOpenMenu")):
            return True  # Other pages continue through the ordinary ReturnMain.
        for _ in range(2):
            if self.destination():
                break
            if not self.node("LocalVillageOpenMenu"):
                raise RuntimeError("村庄退出时画面变化，停止导航")
            self.click(1236, 36, .8)
            if self.wait_for(self.destination, attempts=12):
                break
        destination = self.destination()
        if not destination:
            raise RuntimeError("未确认村庄菜单的前往大厅按钮")
        for attempt in range(2):
            self.click_row(destination, 1)
            if self.wait_for(lambda: self.node("HomeFlagCloseReturnMain"),
                             attempts=20 if attempt == 0 else 45, stable=2):
                self.log("已识别前往大厅并确认返回")
                return True
            if attempt == 0:
                destination = self.destination()
                if destination:
                    self.log("点击前往大厅后菜单仍未关闭，重试一次")
                    continue
                # Menu already closed: the game is transitioning back to the lobby.
                if self.wait_for(lambda: self.node("HomeFlagCloseReturnMain"),
                                 attempts=45, stable=2):
                    self.log("已识别前往大厅并确认返回")
                    return True
            break
        raise RuntimeError("已点击前往大厅，尚未确认到达")


class OpenTopRightMenu(ScreenAction):
    label = "大厅菜单"
    timeout = 30

    def menu_open(self):
        return bool(self.find(r"游戏专属编号", (850, 55, 350, 50)))

    def execute(self):
        if self.menu_open():
            return True
        from agent import crash_recovery
        for attempt in range(3):
            if crash_recovery.has_disconnect_dialog(self.context, self.image):
                if not crash_recovery.ACTIONS["LocalCrashRecovery"].recover_disconnect(
                        self.context, require_home=True):
                    raise RuntimeError("打开大厅菜单前断线恢复失败")
                self.capture()
                if self.menu_open():
                    return True
            if attempt > 0:
                self.log(f"右上角大厅菜单未展开，第{attempt}次重试")
            self.click(1236, 36, .8)
            if self.wait_for(self.menu_open, attempts=10, stable=1):
                return True
            if not self.node("HomeFlagCloseReturnMain"):
                break
        raise RuntimeError("点击右上角菜单后未能确认菜单展开")


class GuildClaimReward(ScreenAction):
    label = "公会领奖"
    timeout = 25
    # November 29: a wide reward scan read the guild activity feed and took
    # 11.5 seconds. Only the actual centered reward heading is relevant here.
    reward_roi = (480, 260, 320, 75)

    def claim(self):
        for row in self.ocr(r".+", (960, 530, 300, 95)):
            if re.fullmatch(r"领取(?:奖励|报酬)", re.sub(r"\s", "", row.text)):
                return row
        return None

    def stage(self):
        text = "".join(row.text for row in self.ocr(r".+", (1000, 185, 235, 60)))
        match = re.search(r"(\d+)\s*阶段", text)
        return int(match[1]) if match else None

    def execute(self):
        button, before = self.claim(), self.stage()
        if not button:
            raise RuntimeError("未确认公会领奖按钮")
        self.click_row(button, .8)
        seen_reward = False
        settled = 0
        for _ in range(22):
            if self.close_reward():
                seen_reward = True
                settled = 0
                continue
            main = self.find(r"简介", (330, 220, 90, 65))
            claim, after = self.claim(), self.stage()
            advanced = before is not None and after is not None and after > before
            settled = settled + 1 if main and (not claim or advanced) else 0
            if settled >= 2:
                # Keep this branch enabled: another reward can become ready
                # after claiming an earlier stage or after an investment.
                self.log("公会阶段奖励已" + ("领取" if seen_reward else "核对") + "，继续检查后续奖励和捐献")
                return True
            self.pause(.4)
            self.capture()
        raise RuntimeError("领奖结果尚未确认，停止重复点击")


class GuildDonationLimit(ScreenAction):
    label = "公会捐献"
    timeout = 15

    def execute(self):
        if not self.find(r"今日捐献已达上限", (470, 326, 360, 68)):
            raise RuntimeError("未确认公会捐献已满")
        confirm = self.find(r"^确认$", (450, 430, 400, 90))
        if not confirm:
            raise RuntimeError("未确认捐献上限提示的关闭按钮")
        self.click_row(confirm, .8)
        for _ in range(10):
            if (self.find(r"^公会$", (60, 8, 110, 55))
                    and not self.find(r"今日捐献已达上限", (470, 326, 360, 68))):
                self.context.override_pipeline({"公会-捐献": {"enabled": False}})
                self.log("今日捐献已满，关闭提示并正常跳过")
                return True
            self.pause(.4)
            self.capture()
        raise RuntimeError("捐献上限提示尚未关闭")


class GuildInvest(ScreenAction):
    label = "公会投资"
    timeout = 90

    def state(self, scope):
        # Left guild emblem edge can be glued to the title as "J公会".
        if not self.find(r"^.{0,1}公会$", (60, 8, 110, 55)):
            return None
        y = 472 if scope == "coin" else 566
        rows = self.ocr(r"^[01]\s*[/／]\s*1$", (1195, y, 57, 42))
        if len(rows) != 1:
            return None
        return int(re.sub(r"\s", "", rows[0].text)[0])

    def offer(self, scope):
        y = 470 if scope == "coin" else 564
        label, price = ("金币", 50000) if scope == "coin" else ("精灵王的信物", 10)
        if not self.find("^" + label + "$", (960, y, 220, 45)):
            return None
        values = [r.text.strip() for r in self.ocr(r"^\d+$", (1040, y + 48, 90, 45))]
        if values != [str(price)]:
            return None
        return self.find(r"^投资$", (1125, y + 42, 85, 55))

    def finish(self, scope):
        node = "公会-投资金币" if scope == "coin" else "公会-投资信物"
        self.context.override_pipeline({node: {"enabled": False}})
        self.log(("金币" if scope == "coin" else "信物") + "投资次数已确认1/1")
        return True

    def execute(self):
        scope = self.param.get("scope")
        if scope not in ("coin", "token"):
            raise RuntimeError("未知公会投资种类")
        if self.state(scope) == 1:
            return self.finish(scope)
        # Daily game quota is one. Retry only if the same zero counter and
        # the exact priced offer remain visible on multiple fresh captures.
        for attempt in range(2):
            if not self.wait_for(lambda: self.state(scope) == 0 and bool(self.offer(scope)), attempts=8, stable=2):
                raise RuntimeError("公会投资次数或价格无法确认，不投资")
            button = self.offer(scope)
            if self.state(scope) != 0 or not button:
                raise RuntimeError("投资前页面发生变化，不投资")
            self.click_row(button, .8)
            unchanged = 0
            for _ in range(20):
                self.capture()
                if self.close_reward():
                    unchanged = 0
                    continue
                state = self.state(scope)
                if state == 1:
                    return self.finish(scope)
                if self.find(r"领取奖励|领取报酬", (960, 530, 300, 95)):
                    # An investment can finish a stage and replace its quota
                    # counters with a claim button. Clear that reward before
                    # verifying the investment, without submitting it again.
                    for _ in range(8):
                        if not self.find(r"领取奖励|领取报酬", (960, 530, 300, 95)):
                            break
                        claim = GuildClaimReward()
                        claim.context, claim.image = self.context, self.image
                        claim.deadline = min(self.deadline, time.monotonic() + claim.timeout)
                        claim.execute()
                        self.capture()
                    if self.state(scope) == 1:
                        return self.finish(scope)
                    raise RuntimeError("投资触发的阶段奖励已检查，投资次数尚未确认，不重复投资")
                if self.find(r"今日已进行过投资|资源不足|材料不足|货币不足", (340, 230, 650, 280)):
                    raise RuntimeError("投资出现提示，保留页面停止核对")
                unchanged = unchanged + 1 if state == 0 else 0
                self.pause(.4)
            if unchanged < 3 or not self.offer(scope):
                raise RuntimeError("投资结果不明，不重复点击")
            if attempt == 0:
                self.log("投资次数连续保持0/1且价格未变，重试一次")
        raise RuntimeError("投资点击后仍为0/1，停止该项")


class TreasureQuickFree(ScreenAction):
    label = "免费快速探查"
    timeout = 45

    def treasure_page(self):
        # The title OCR can include its decorative icon. Two page controls
        # distinguish this from the quick-search dialog and its reward popup.
        return (self.find(r"宝藏探索", (500, 90, 350, 75))
                and self.find(r"^快速探查$", (650, 545, 200, 75))
                and self.find(r"^获取宝藏$", (875, 545, 225, 75)))

    def remaining(self):
        if not self.find(r"^快速探查$", (540, 85, 220, 55)):
            return None
        rows = self.ocr(r".+", (490, 495, 350, 55))
        text = re.sub(r"\s", "", " ".join(row.text for row in rows))
        match = re.search(r"今日剩余免费次数([01])$", text)
        return int(match[1]) if match else None

    def execute(self):
        if self.remaining() == 0:
            self.log("今日免费次数已用完，跳过")
            return True
        for attempt in range(2):
            if not self.wait_for(lambda: self.remaining() == 1, attempts=8, stable=2):
                raise RuntimeError("未确认剩余1次免费探查，不点击")
            button = self.find(r"^开始探查$", (490, 568, 310, 70))
            if not button or self.remaining() != 1:
                raise RuntimeError("未确认免费探查按钮")
            self.click_row(button, .8)
            unchanged, reward = 0, False
            for _ in range(20):
                self.capture()
                if self.close_reward():
                    reward = True
                    unchanged = 0
                    self.log("已确认并关闭免费探查奖励")
                    continue
                if reward and self.treasure_page():
                    self.log("免费探查奖励已确认并返回宝藏页面")
                    return True
                state = self.remaining()
                if state == 0:
                    self.log("免费探查次数1->0" + ("，奖励已确认" if reward else "，不再点击"))
                    return True
                unchanged = unchanged + 1 if state == 1 else 0
                self.pause(.4)
            if reward or unchanged < 3:
                raise RuntimeError("探查结果不明，不重复点击")
            if attempt == 0:
                self.log("免费次数连续保持1，重试一次免费探查")
        raise RuntimeError("免费探查点击后次数未变化，停止该项")


class DungeonOpenMenu(ScreenAction):
    label = "副本导航"
    timeout = 45

    def execute(self):
        until = time.monotonic() + 35
        clicks = 0
        home_since = None
        retry_after = 0
        while time.monotonic() < until:
            self.capture()
            if self.find(r"^战斗$", (985, 409, 60, 29)):
                self.log(f"已确认战斗菜单展开（打开{clicks}次）")
                return True
            now = time.monotonic()
            if self.node("HomeFlagCloseReturnMain"):
                if home_since is None:
                    home_since = now
                # A click receipt or frozen pixels do not confirm navigation.
                # Retry only after fresh captures still show the known home.
                if now - home_since >= 1 and now >= retry_after:
                    if self.find(r"载入|加载|连接中|更新中|重试|网络|维护|断开连接|是否|确认|确定|取消",
                                 (400, 270, 480, 200)) or self.node("Global_ItemObtained"):
                        raise RuntimeError("检测到加载、网络提示或弹窗，停止打开菜单")
                    # Popup OCR can be slow. Refresh again before deciding
                    # whether this is still the closed lobby menu.
                    self.capture()
                    if self.find(r"^战斗$", (985, 409, 60, 29)):
                        return True
                    if not self.node("HomeFlagCloseReturnMain"):
                        home_since = None
                        continue
                    if clicks >= 2:
                        raise RuntimeError("两次打开后仍在大厅，停止导航")
                    clicks += 1
                    self.log(f"确认仍在大厅，打开右上菜单（{clicks}/2）")
                    self.click(1236, 36)
                    retry_after = time.monotonic() + 2
                    home_since = None
            else:
                home_since = None
            self.pause(.4)
        raise RuntimeError("未能确认战斗菜单，停止导航")


def character_key(text):
    return re.sub(r"[\s♡♥❤⭐☆▶>]", "", text)


def daily_talk_count(text):
    # The bundled OCR reads the live counter as e.g. "7./7".
    clean = re.sub(r"[\s.。·,，]", "", text).replace("／", "/")
    match = re.fullmatch(r"([0-7])/7", clean)
    return int(match[1]) if match else None


class TalkCountUnavailable(RuntimeError):
    """A missing counter is retryable; controller and stop errors are not."""


class FavorTalk(ScreenAction):
    label = "好感"
    timeout = 420
    talk_button_re = r"^对话\s*[>›)）》»❯]?$"
    story_fallback_points = ((264, 273), (640, 326), (640, 226), (640, 426))

    def run(self, context, argv):
        self.trace_path = (Path(__file__).resolve().parents[1] / "debug"
                           / f"local-favor-{datetime.now():%Y-%m-%d}.jsonl")
        return super().run(context, argv)

    def log(self, message):
        super().log(message)
        path = getattr(self, "trace_path", None)
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                record = {"time": datetime.now().astimezone().isoformat(),
                          "node": getattr(self.argv, "node_name", ""), "message": message}
                with path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError as exc:
                print(f"[好感] 无法保存过程记录：{exc}", flush=True)

    def remaining(self, detail=False):
        roi = (1020, 12, 110, 45) if detail else (24, 73, 210, 45)
        if detail:
            # At 1/7 the detector can split the counter into "1" and "17".
            # The tighter crop excludes the border on the global detail card.
            for crop in ((1045, 20, 65, 32), (1049, 22, 51, 28)):
                rows = self.ocr(r".+", crop, only_rec=True)
                value = daily_talk_count(rows[0].text) if len(rows) == 1 else None
                if value is not None:
                    return value
        rows = self.ocr(r".+", roi)
        values = {daily_talk_count(row.text) for row in rows} - {None}
        if len(values) == 1:
            return values.pop()
        if detail and not values and len(rows) > 1:
            # Only reconstruct split "2", "/7" if the slash itself was read.
            value = daily_talk_count("".join(row.text for row in sorted(rows, key=lambda r: r.box.x)))
            if value is not None:
                return value
        raise TalkCountUnavailable("无法确认今日剩余对话次数")

    def detail_name(self):
        def read_name(roi):
            rows = [r for r in self.ocr(r".+", roi)
                    if r.score >= .7 and re.search(r"[\u4e00-\u9fffA-Za-z]", r.text)
                    and not re.search(r"\d|对话|角色|羁绊", r.text)]
            if not rows:
                return None
            # The help icon after the top title can have a higher OCR score
            # than the name. It is not a character identity.
            title = min(rows, key=lambda r: (r.box.x, -r.score)).text
            return character_key(re.sub(r"[?？]\s*$", "", title))

        # The top title is white on a light background for some characters
        # (e.g. 雪泉). Prefer the duplicate name on the dark detail card, but
        # only after recognizing the talk controls on that same fresh frame.
        if self.find(r"^对话\s*[>›)）》»❯]?$|对话完成|^[01]\s*[/／]\s*1$", (735, 575, 235, 90)):
            name = read_name((866, 140, 335, 36))
            if name:
                return name
        return read_name((174, 10, 245, 45))

    def list_candidates(self):
        rows = self.ocr(r".+", (218, 151, 285, 510))
        # Each card has a name followed by a relationship description. Group
        # nearby lines and use only the first, instead of guessing every label.
        titles = []
        last_y = None
        for row in sorted(rows, key=lambda r: r.box.y):
            if row.score < .7 or not re.search(r"[\u4e00-\u9fffA-Za-z]", row.text):
                continue
            if last_y is None or row.box.y - last_y > 48:
                titles.append(row)
            last_y = row.box.y
        return titles

    def list_levels(self):
        levels = []
        for row in self.ocr(r".+", (155, 151, 60, 560)):
            clean = re.sub(r"\s", "", row.text)
            if re.fullmatch(r"\d{1,3}", clean):
                levels.append((row.box.y + row.box.h // 2, int(clean)))
        return levels

    def match_list_level(self, candidate, levels):
        box = getattr(candidate, "box", None)
        if box is None or not levels:
            return None
        target_y = box.y + 20
        best = min(levels, key=lambda item: abs(item[0] - target_y))
        return best[1] if abs(best[0] - target_y) <= 32 else None

    def is_max_favor(self):
        return bool(self.find(r"[Mm][Aa][Xx]", (1120, 175, 115, 45)))

    def detail_level(self):
        for row in self.ocr(r".+", (725, 145, 95, 75)):
            clean = re.sub(r"\s", "", row.text)
            if re.fullmatch(r"\d{1,3}", clean):
                return int(clean)
        return None

    def sort_order(self):
        order = self.param.get("order")
        if order is None:
            ctx = getattr(self, "context", None)
            if callable(getattr(ctx, "get_node_data", None)):
                order = self.policy("Local_FavorOrderPolicy").get("order")
        return order if order in ("desc", "asc", "default") else "default"

    def ensure_sort_order(self, order):
        if order not in ("desc", "asc"):
            return
        label = "好感度从高到低" if order == "desc" else "好感度由低到高"
        for _ in range(2):
            self.click(440, 90, .6)
            options = []
            for _ in range(8):
                rows = [r for r in self.ocr(r"^好感度$", (660, 60, 140, 110))
                        if getattr(r, "box", None) is not None]
                if len(rows) >= 2:
                    options = sorted(rows, key=lambda r: r.box.y)
                    break
                self.pause(.3)
                self.capture()
            if len(options) < 2:
                continue
            target = options[0] if order == "desc" else options[1]
            self.click_row(target, .8)
            closed = self.wait_for(
                lambda: len(self.ocr(r"^好感度$", (660, 60, 140, 110))) < 2
                and bool(self.find(r"^好感度$", (430, 68, 120, 44))),
                attempts=10, stable=1)
            if closed:
                self.log(f"已切换排序：{label}")
                return
        self.log(f"未能确认切换排序（{label}），按当前列表顺序继续")

    def wait_detail_controls(self, name):
        """An affection-level animation can temporarily cover the talk card."""
        until = time.monotonic() + 12
        dismissed = False
        while time.monotonic() < until:
            self.capture()
            current = self.detail_name()
            if current and current != name:
                raise RuntimeError("等待对话按钮时角色发生变化，停止")
            if self.find(r"对话完成|已完成|1\s*/\s*1", (735, 575, 235, 90)):
                return None
            button = self.find(self.talk_button_re, (738, 625, 220, 42))
            if button:
                return button
            if not dismissed and self.find(r"好感度上升", (450, 285, 400, 75)):
                self.log(f"{name}页面正在播放好感度上升，关闭提示后等待对话按钮")
                self.click(640, 680, .8)
                dismissed = True
            else:
                self.pause(.4)
        raise RuntimeError(f"{name}的对话状态无法确认，停止")

    def close_detail(self):
        self.click(1235, 37)
        # Wait for the character detail sheet to close before looping;
        # otherwise a fast follow-up X tap closes the talk list itself.
        self.wait_for(
            lambda: not self.detail_name() and bool(self.find(r"对话次数", (22, 73, 245, 45))),
            attempts=10)

    def execute(self):
        limit = max(0, min(7, int(self.param.get("limit", 7))))
        if not limit:
            self.log("本轮上限为0，跳过")
            return True
        self.seen = set()
        self.seen_aliases = set()
        self.confirmed_max_level = None
        pending_candidate = None
        pending_list_level = None
        completed = 0
        attempted = 0
        unconfirmed = []
        last_bottom = None
        scrolls = 0
        sort_applied = False
        order = self.sort_order()
        talk_list_opened = False
        for _ in range(24):
            if self.detail_name() or self.find(r"对话次数", (22, 73, 245, 45)):
                break
            # The legacy navigation can hand off on the ordinary character
            # grid. Open its heart-shaped talk button before reading counters.
            talk = self.find(r"^对话$", (850, 15, 215, 55))
            if (not talk_list_opened and talk
                    and self.find(r"^角色$", (160, 10, 110, 55))):
                self.click_row(talk, .8)
                talk_list_opened = True
                continue
            self.pause(.4)
            self.capture()
        else:
            raise RuntimeError("等待好感列表超时")
        max_attempts = min(21, limit * 3)
        while completed < limit and attempted < max_attempts:
            self.capture()
            name = self.detail_name()
            if name:
                if pending_candidate:
                    self.seen_aliases.add(pending_candidate)
                    pending_candidate = None
                if not self.remaining(detail=True):
                    return self.finish_run(completed, attempted, unconfirmed, "今日次数已用完")
                if self.is_max_favor():
                    lvl = pending_list_level or self.detail_level()
                    pending_list_level = None
                    if lvl and lvl >= 10:
                        self.confirmed_max_level = lvl
                    self.log(f"{name}好感度已满（MAX{f'，Lv.{lvl}' if lvl else ''}），跳过")
                    self.seen.add(name)
                    self.close_detail()
                    continue
                pending_list_level = None
                already_done = self.find(r"对话完成|已完成|1\s*/\s*1", (735, 575, 235, 90))
                if name in self.seen or already_done:
                    self.seen.add(name)
                    self.close_detail()
                    continue
                button = self.find(self.talk_button_re, (738, 625, 220, 42))
                if not button:
                    button = self.wait_detail_controls(name)
                    if button is None:
                        continue
                before = self.remaining(detail=True)
                # Remember before pressing: never retry the same person on an
                # ambiguous result, even when their affection level stays low.
                self.seen.add(name)
                attempted += 1
                self.log(f"检查第{attempted}位：{name}，已完成{completed}/{limit}，剩余{before}/7")
                self.click_row(button)
                if self.finish_conversation(name, before):
                    completed += 1
                    self.log(f"已确认完成{completed}人：{name}")
                else:
                    unconfirmed.append(name)
                    self.log(f"{name}剧情返回后次数未变化，跳过该角色，继续寻找可完成每日对话的角色")
                self.close_detail()
                continue
            if not self.find(r"对话次数", (22, 73, 245, 45)):
                raise RuntimeError("没有进入好感对话列表")
            if not sort_applied:
                sort_applied = True
                if order in ("desc", "asc"):
                    self.ensure_sort_order(order)
                    continue
            # The list's counter can stay stale after returning. The detail
            # page and each person's 1/1 state are the authoritative checks.
            candidates = self.list_candidates()
            levels = self.list_levels() if (candidates and self.confirmed_max_level is not None) else []
            available = []
            for row in candidates:
                key = character_key(row.text)
                if key in self.seen or key in self.seen_aliases:
                    continue
                lvl = self.match_list_level(row, levels)
                if self.confirmed_max_level is not None and lvl is not None and lvl >= self.confirmed_max_level:
                    self.log(f"{key}列表好感已满（Lv.{lvl}），直接跳过")
                    self.seen.add(key)
                    continue
                available.append((row, lvl))
            if available:
                chosen, chosen_lvl = available[0]
                pending_candidate = character_key(chosen.text)
                pending_list_level = chosen_lvl
                self.click_row(chosen)
                self.wait_for(lambda: bool(self.detail_name()), attempts=6)
                continue
            signature = tuple(character_key(r.text) for r in candidates)
            if signature == last_bottom or scrolls >= 30:
                return self.finish_run(completed, attempted, unconfirmed, "没有其他可对话角色")
            last_bottom = signature
            self.swipe(405, 618, 405, 195)
            scrolls += 1
        reason = f"已完成本轮{limit}次对话" if completed >= limit else "达到角色检查上限"
        return self.finish_run(completed, attempted, unconfirmed, reason)

    def finish_run(self, completed, attempted, unconfirmed, reason):
        self.log(f"{reason}；处理{attempted}人，确认完成{completed}人")
        if unconfirmed and reason != "今日次数已用完" and not reason.startswith("已完成本轮"):
            self.log("以下角色仍待确认，本项未全部完成：" + "、".join(unconfirmed))
            return False
        return True

    def story_choice(self):
        ctx = getattr(self, "context", None)
        if (not callable(getattr(ctx, "run_recognition_direct", None))
                and "ocr" not in getattr(self, "__dict__", {})
                and type(self).ocr is ScreenAction.ocr):
            return None
        rows = [r for r in self.ocr(r".+", (220, 190, 840, 275))
                if r.score >= .7 and re.search(r"[\u4e00-\u9fffA-Za-z]", r.text)
                and getattr(r, "box", None) is not None]
        if not rows:
            return None
        rows.sort(key=lambda r: r.box.y)
        return rows[len(rows) // 2]

    def finish_conversation(self, name, before):
        until = time.monotonic() + 55
        counter_misses = 0
        unchanged_since = None
        unchanged_frames = 0
        last_state = None
        saw_story = False
        story_taps = 0
        other_name = None
        other_frames = 0
        while time.monotonic() < until:
            self.capture()
            current_name = self.detail_name()
            if current_name:
                if current_name != name:
                    other_frames = other_frames + 1 if current_name == other_name else 1
                    other_name = current_name
                    unchanged_since = None
                    unchanged_frames = 0
                    if other_frames >= 3:
                        raise RuntimeError(f"对话角色从{name}变为{current_name}，停止核对")
                    self.pause(.4)
                    continue
                other_name = None
                other_frames = 0
                try:
                    after = self.remaining(detail=True)
                except TalkCountUnavailable:
                    # The name and completion badge can reappear before the
                    # counter. Recheck the same character, never start a talk.
                    counter_misses += 1
                    if counter_misses >= 4:
                        raise
                    unchanged_since = None
                    unchanged_frames = 0
                    self.pause(.4)
                    continue
                counter_misses = 0
                done = self.find(r"对话完成|已完成|1\s*/\s*1", (735, 575, 235, 90))
                state = ("detail", after, bool(done))
                if state != last_state:
                    self.log(f"{name}返回角色页：剩余{after}/7，完成标记={bool(done)}，已进入剧情={saw_story}")
                    last_state = state
                if done and after == before - 1:
                    return True
                if after > before or after < before - 1:
                    raise RuntimeError(f"{name}对话次数异常：{before}/7 -> {after}/7，停止")
                not_done = self.find(r"^0\s*[/／]\s*1$", (735, 575, 235, 90))
                available = self.find(self.talk_button_re, (738, 625, 220, 42))
                # This is an explicit unchanged result, not a successful talk.
                # Leave this person pending and inspect another distinct person;
                # never replay their story or spend another attempt on them.
                if not done and not_done and available and after == before:
                    if unchanged_since is None:
                        unchanged_since = time.monotonic()
                    unchanged_frames += 1
                    if unchanged_frames >= 3 and time.monotonic() - unchanged_since >= 6:
                        return False
                else:
                    unchanged_since = None
                    unchanged_frames = 0
                self.pause(.4)
                continue
            unchanged_since = None
            unchanged_frames = 0
            other_name = None
            other_frames = 0
            if self.find(r"Log|LOG", (24, 4, 115, 65)):
                if not saw_story:
                    self.log(f"{name}已进入剧情")
                saw_story = True
                choice = self.story_choice()
                if choice is not None:
                    box = choice.box if isinstance(choice.box, Rect) else Rect(*choice.box)
                    self.click(box.x + box.w // 2, box.y + box.h // 2, .7)
                else:
                    x, y = self.story_fallback_points[story_taps % len(self.story_fallback_points)]
                    self.click(x, y, .7)
                story_taps += 1
                continue
            if self.close_reward():
                continue
            self.pause(.4)
        raise RuntimeError(f"{name}的对话结果未确认，不重复对话")


class StoryAdvance(ScreenAction):
    label = "剧情退出"
    timeout = 15
    _tap_index = 0

    def execute(self):
        rows = [r for r in self.ocr(r".+", (220, 190, 840, 275))
                if r.score >= .7 and re.search(r"[\u4e00-\u9fffA-Za-z]", r.text)
                and getattr(r, "box", None) is not None]
        if rows:
            rows.sort(key=lambda r: r.box.y)
            choice = rows[len(rows) // 2]
            box = choice.box if isinstance(choice.box, Rect) else Rect(*choice.box)
            self.click(box.x + box.w // 2, box.y + box.h // 2, .7)
            return True
        points = FavorTalk.story_fallback_points
        x, y = points[self._tap_index % len(points)]
        self._tap_index += 1
        self.click(x, y, .7)
        return True


def arena_cost(text):
    compact = re.sub(r"\s", "", text)
    match = re.search(r"(?:消耗|耗费|花费|需要|耗)(\d+)(?:个|颗|枚|钻石)", compact)
    return int(match[1]) if match else None


class ArenaDaily(ScreenAction):
    label = "竞技场"
    timeout = 900

    def _read_uint(self, roi):
        rows = self.ocr(r".+", roi)
        clean = re.sub(r"[\s,，]", "", "".join(row.text for row in rows))
        return int(clean) if re.fullmatch(r"\d+", clean) else None

    def _opponent_snapshot(self):
        wins = len(self.ocr(r"^WIN$", (1120, 140, 160, 550)))
        tickets = self._read_uint((980, 12, 70, 26))
        score = self._read_uint((180, 420, 120, 35))
        return wins, tickets, score

    def execute(self):
        limit = max(0, min(999, int(self.policy("Local_ArenaPolicy").get("attempts", 99))))
        quick_battle = bool(self.policy("Local_ArenaQuickPolicy").get("quick_battle", False))
        if not limit:
            self.log("本轮上限为0，跳过")
            return True
        started = 0
        free_used = 0
        pending_battle = False
        entered = False
        entered_at = None
        enter_retries = 0
        free_submitted = False
        free_submitted_at = None
        free_confirm_retries = 0
        quick_active = False
        quick_clicked_at = None
        quick_before = None
        quick_no_effect = 0
        refresh_at = None
        refresh_errors = 0
        refresh_after = 0.
        last_state = None
        progress_at = time.monotonic()
        while True:
            self.capture()
            if self.close_retry_notice():
                if refresh_at is None:
                    raise RuntimeError("竞技场提示请稍后再试，已关闭提示；挑战结果未确认，不重复提交")
                refresh_errors += 1
                if refresh_errors >= 3:
                    raise RuntimeError("竞技场刷新列表连续3次提示请稍后再试，已关闭提示，停止本项")
                refresh_at = None
                refresh_after = time.monotonic() + 5 * refresh_errors
                last_state = None
                self.log(f"刷新列表提示请稍后再试，等待{5 * refresh_errors}秒后重新核对对手；未重发挑战")
                continue
            quote_rows = self.ocr(r".+", (380, 285, 530, 145))
            quote = arena_cost(" ".join(row.text for row in quote_rows))
            cancel = self.find(r"取消", (380, 450, 260, 100))
            if quote is not None and cancel:
                state = "cost-dialog"
                entered_at = None
                enter_retries = 0
                if quote > 0 or (free_used >= 3 and not free_submitted):
                    self.click_row(cancel)
                    self.log(f"票券及可用免费机会已用完，本轮已挑战{started}次，正常结束")
                    return True
                if not free_submitted:
                    if last_state != "cost-dialog":
                        self.pause(.4)
                    confirm = self.find(r"确认|确定", (680, 450, 245, 100))
                    if not confirm:
                        raise RuntimeError("费用为0，但未识别到免费确认按钮")
                    self.click_row(confirm, .8)
                    free_submitted = True
                    free_submitted_at = time.monotonic()
                    if quick_active:
                        quick_clicked_at = free_submitted_at
                    free_confirm_retries = 0
                    free_used += 1
                    self.log(f"确认0钻石免费机会（本轮第{free_used}次）")
                elif (quote == 0 and free_confirm_retries < 1
                      and free_submitted_at is not None
                      and time.monotonic() - free_submitted_at >= 4):
                    confirm = self.find(r"确认|确定", (680, 450, 245, 100))
                    if confirm:
                        self.log("0钻石确认框仍未关闭，补点一次确认")
                        self.click_row(confirm, .8)
                        free_submitted_at = time.monotonic()
                        if quick_active:
                            quick_clicked_at = free_submitted_at
                        free_confirm_retries += 1
                else:
                    self.pause(.4)
            elif (not free_submitted
                  and self.find(r"门票不足|票券不足|次数不足|今日.*已用完|免费.*已用完|挑战次数.*上限",
                                (330, 240, 640, 330))):
                if cancel:
                    self.click_row(cancel)
                self.log(f"没有剩余票券或免费机会，本轮已挑战{started}次，正常结束")
                return True
            elif cancel and self.find(r"确认|确定", (680, 450, 245, 100)):
                raise RuntimeError("挑战确认框的费用无法读取，不确认也不购买")
            elif self.find(r"请点击屏幕", (950, 490, 320, 100)):
                state = "result"
                if not pending_battle:
                    started += 1
                    pending_battle = True
                self.click(1120, 540, .8)
                entered = False
                entered_at = None
                enter_retries = 0
                free_submitted = False
                free_submitted_at = None
                free_confirm_retries = 0
                quick_active = False
                quick_clicked_at = None
                quick_before = None
                quick_no_effect = 0
                if last_state != "result":
                    self.log(f"已结算{started}次挑战")
            elif (skip := self.find(r"Skip|SKIP", (1080, 0, 150, 75))):
                state = "battle"
                entered_at = None
                enter_retries = 0
                if not pending_battle:
                    started += 1
                    pending_battle = True
                self.click_row(skip, .8)
            elif self.find(r"对战对手", (310, 70, 200, 65)):
                state = "opponents"
                if quick_active and not pending_battle:
                    # Quick battle normally reveals the 胜利/失败.请点击屏幕 result
                    # screen ~1.5-3s after clicking; wait up to 6s so we never
                    # double-count or overlap a second tap before the modal opens.
                    if quick_clicked_at is not None and time.monotonic() - quick_clicked_at < 6.0:
                        self.pause(.3)
                        continue
                    b_wins, b_tickets, b_score = quick_before or (0, None, None)
                    a_wins, a_tickets, a_score = self._opponent_snapshot()
                    changed = (free_submitted
                               or a_wins > b_wins
                               or (b_tickets is not None and a_tickets is not None and a_tickets < b_tickets)
                               or (b_score is not None and a_score is not None and a_score != b_score))
                    if changed:
                        started += 1
                        quick_no_effect = 0
                        progress_at = time.monotonic()
                        self.log(f"快速战斗已结算{started}次挑战")
                    else:
                        quick_no_effect += 1
                        if quick_no_effect >= 3:
                            raise RuntimeError("快速战斗点击后页面未变化，停止继续挑战")
                pending_battle = False
                entered = False
                entered_at = None
                enter_retries = 0
                free_submitted = False
                free_submitted_at = None
                free_confirm_retries = 0
                quick_active = False
                quick_clicked_at = None
                quick_before = None
                if started >= limit:
                    self.log(f"达到本轮最多{limit}次，正常结束")
                    return True
                quick_btn = self.find(r"^快速战斗$", (1110, 140, 170, 550)) if quick_battle else None
                challenge = quick_btn or self.find(r"^挑战$", (1110, 140, 170, 550))
                if challenge:
                    refresh_at = None
                    refresh_errors = 0
                    refresh_after = 0.
                    if quick_btn is not None:
                        quick_before = self._opponent_snapshot()
                        quick_active = True
                        quick_clicked_at = time.monotonic()
                        progress_at = quick_clicked_at
                        self.click_row(quick_btn, .8)
                    else:
                        self.click_row(challenge)
                elif self.find(r"赛季.*结束|无法挑战|暂无对手", (300, 170, 930, 450)):
                    self.log("当前没有可挑战对手，正常结束")
                    return True
                elif (len(self.ocr(r"^WIN$", (1120, 140, 160, 550)))
                      + len(self.ocr(r"^LOSE$", (1120, 140, 160, 550)))) >= 3:
                    refresh = self.find(r"刷新列表", (1050, 80, 225, 50))
                    if refresh and refresh_at is None and time.monotonic() >= refresh_after:
                        refresh_at = time.monotonic()
                        self.click_row(refresh, 1.2)
                        self.log("本批三名对手已完成，刷新下一批对手")
                    elif refresh_at is not None and time.monotonic() - refresh_at > 15:
                        self.log("刷新后没有新的可挑战对手，本轮正常结束")
                        return True
                    else:
                        self.pause(.5)
            elif (ready := self.find(r"^(?:[-—–_·•.~|]?\d+\s*)?进入$", (1030, 620, 220, 85))):
                state = "ready"
                if started >= limit:
                    self.log(f"达到本轮最多{limit}次，正常结束")
                    return True
                if not entered:
                    if last_state != "ready":
                        self.pause(.3)
                    self.click_row(ready)
                    entered = True
                    entered_at = time.monotonic()
                elif (enter_retries < 1 and entered_at is not None
                      and time.monotonic() - entered_at >= 4):
                    self.log("竞技场点击进入后仍停留在备战页，补点一次进入")
                    self.click_row(ready)
                    entered_at = time.monotonic()
                    enter_retries += 1
                else:
                    self.pause(.3)
            else:
                state = "loading"
                self.pause(.4)
            if state != last_state:
                progress_at = time.monotonic()
                last_state = state
            elif time.monotonic() - progress_at > 55:
                raise RuntimeError(f"等待竞技场{state}状态超时；不会额外购买挑战")


def gem_grade(text):
    """Read the selected-material grade, never the inventory tab or gem hue."""
    grades = [name for name in ("普通", "高级", "稀有", "英雄", "传说") if name in text]
    return grades[0] if len(grades) == 1 else None


class StonehengeGate(ScreenAction):
    label = "巨石阵"
    timeout = 45

    def execute(self):
        node = self.context.get_node_data("副本_点击巨石阵")
        enabled = node.get("enabled") if isinstance(node, dict) else None
        if not isinstance(enabled, bool):
            raise RuntimeError("无法确认独立开关，停止")
        if not enabled:
            self.log("独立开关关闭，跳过")
            return bool(self.context.override_next(self.argv.node_name, []))
        for _ in range(10):
            self.capture()
            if self.close_reward():
                continue
            if self.find(r"^巨石阵$", (125, 535, 130, 70)):
                self.log("已返回副本列表，继续已开启的巨石阵")
                return bool(self.context.override_next(self.argv.node_name, ["副本_点击巨石阵"]))
            if self.find(r"副本.*一键扫荡", (460, 40, 360, 65)):
                self.click(1151, 71, .9)
                continue
            # Keep the neighboring paid Sweep button out of OCR. The wider
            # crop split 一键扫荡 into '-' and 键扫荡 on the peer's saved frames.
            if (self.find(r"一键扫荡", (690, 635, 145, 55))
                    or self.find(r"冒险区域", (170, 18, 180, 70))):
                self.click(1235, 35, .9)
                continue
            if (self.find(r"^战斗$", (70, 8, 110, 60))
                    and (tab := self.find(r"^副本$", (345, 70, 150, 60)))):
                self.click_row(tab, .9)
                continue
            self.pause(.5)
        raise RuntimeError("无法从扫荡页面返回巨石阵入口，停止")


class GemOpenMenu(ScreenAction):
    label = "宝石入口"
    timeout = 40

    def execute(self):
        clicks, menu_frames, ready_frames = 0, 0, 0
        retry_after = 0
        for _ in range(24):
            self.capture()
            if self.find(r"宝石合成", (340, 73, 170, 50)):
                ready_frames += 1
                if ready_frames >= 2:
                    return True
            else:
                ready_frames = 0
            menu = self.find(r"游戏专属编号", (850, 55, 350, 50))
            button = self.find(r"^宝石$", (865, 597, 95, 36)) if menu else None
            menu_frames = menu_frames + 1 if button else 0
            if menu_frames >= 2 and time.monotonic() >= retry_after:
                if clicks >= 2:
                    raise RuntimeError("两次点击宝石图标后仍在菜单，未开始合成")
                # The caption is below the actual icon's hit area.
                self.click(button.box.x + button.box.w // 2, button.box.y - 25, 1)
                clicks += 1
                retry_after = time.monotonic() + 2
                menu_frames = 0
            self.pause(.4)
        raise RuntimeError("未确认打开宝石合成页面，未开始合成")


class GemCombine(ScreenAction):
    label = "宝石合成"
    timeout = 180

    def execute(self):
        limit = max(0, min(99, int(self.param.get("limit", 1))))
        if not limit:
            self.log("本轮上限为0，跳过合成")
            return True
        if not self.find(r"宝石", (55, 10, 100, 55)):
            raise RuntimeError("没有进入宝石页面")
        self.click(450, 110)
        for index in range(12):
            if self.find(r"自动登录", (955, 640, 300, 65)):
                break
            if index == 4:
                tab = self.find(r"^宝石合成$", (300, 65, 235, 65))
                if tab and self.find(r"宝石", (55, 10, 100, 55)):
                    self.log("仍在宝石页，重新打开合成分类一次")
                    self.click_row(tab, .8)
            self.pause(.4)
            self.capture()
        else:
            raise RuntimeError("未确认宝石合成页面")
        for completed in range(limit):
            self.click(1100, 667)
            grade = None
            for _ in range(12):
                rows = self.ocr(r".+", (355, 528, 200, 45))
                grade = gem_grade(" ".join(r.text for r in rows))
                if grade:
                    break
                self.pause(.4)
                self.capture()
            if grade in ("英雄", "传说"):
                self.log(f"自动登录选中{grade}品质（紫色或更高），停止，不合成")
                return True
            if grade not in ("普通", "高级", "稀有"):
                if (not self.find(r"重置", (205, 642, 240, 55))
                        and self.find(r"合成", (335, 642, 235, 55))):
                    self.log("自动登录没有选到可合成材料，正常结束")
                    return True
                raise RuntimeError("选中材料品质无法确认，不执行合成")
            if not (self.find(r"重置", (205, 642, 240, 55))
                    and self.find(r"^合成$", (465, 642, 235, 55))):
                raise RuntimeError("材料已选中，但合成按钮状态不匹配")
            self.log(f"执行第{completed + 1}/{limit}轮{grade}品质合成（游戏将处理本次自动选中的整批材料）")
            self.click(580, 667)
            # The game commits immediately; no second click on an unknown result.
            for _ in range(45):
                if self.close_reward():
                    break
                if self.find(r"金币不足|材料不足|资源不足", (350, 250, 600, 200)):
                    self.log("合成资源不足，结束本轮")
                    return True
                self.pause(.5)
                self.capture()
            else:
                raise RuntimeError("已点击一次合成，结果未确认；不会再次点击")
        self.log(f"完成{limit}轮合成，正常结束")
        return True


def squad_free_status(text):
    compact = re.sub(r"[\s.。·]", "", text).replace("／", "/")
    if re.fullmatch(r"(?:开始匹配)?1/1|1/1开始匹配", compact):
        return True
    if re.search(r"0/1", compact) or re.fullmatch(r"[-—–_·•.~|]?\d+开始匹配|开始匹配\d+", compact):
        return False
    return None


class SquadDaily(ScreenAction):
    label = "小队副本"
    timeout = 240

    def result(self):
        return self.find(r"CLEAR|FAIL|DEFEAT|胜利|失败", (360, 75, 580, 180))

    def free_status(self):
        rows = self.ocr(r".+", (950, 640, 250, 50))
        text = "".join(r.text for r in rows)
        status = squad_free_status(text)
        if self.node("LocalSquad_TicketMode"):
            return False
        if status is None and re.sub(r"\s", "", text) == "开始匹配":
            # Sometimes only the caption is detected. Do not infer a free
            # attempt from the caption, nor override a contradictory amount.
            suffix = self.ocr(r".+", (1089, 644, 62, 40), only_rec=True)
            if len(suffix) == 1:
                status = squad_free_status(suffix[0].text)
        return status

    def ticket_balance(self):
        if not self.node("LocalSquad_TicketBalance"):
            return None
        rows = self.ocr(r".+", (1140, 18, 65, 35))
        if not rows:
            # Single digits such as 3 may be skipped by text detection. Keep
            # space for leading digits and read the entire line beside the flag.
            rows = self.ocr(r".+", (1140, 21, 63, 28), only_rec=True)
        text = re.sub(r"\s", "", rows[0].text) if len(rows) == 1 else ""
        return int(text) if re.fullmatch(r"\d+", text) else None

    def leave_result(self, result):
        # The retained CLEAR frame starts a five-second automatic next run.
        # Stop it before OCR of the loot-covered return area can use that time.
        checked = self.node("LocalSquad_AutoRepeatChecked")
        repeat_closed = True
        if checked:
            self.click_row(checked.best_result, .1)
            repeat_closed = self.wait_for(
                lambda: (not self.node("LocalSquad_AutoRepeatChecked")
                         and self.find(r"5秒后将自动前往", (575, 235, 250, 50))),
                attempts=4, stable=2)
            if repeat_closed:
                self.log("已关闭结算页5秒自动前往，继续退出本次免费战斗")
        back = self.find(r"^返回$", (640, 500, 640, 220))
        if not back:
            if not repeat_closed:
                raise RuntimeError("小队自动前往未确认关闭，且未找到返回按钮，保留失败现场")
            return False
        self.log(f"小队副本已结算：{result.text}")
        self.click_row(back, .2)

        def returned():
            return (not self.result()
                    and (self.find(r"开始匹配", (940, 638, 270, 58))
                         or self.node("HomeFlagCloseReturnMain")))

        if not self.wait_for(returned, attempts=24, stable=2):
            raise RuntimeError("已点击小队返回，但仍在结算页面或未确认退场；不会重复匹配")
        if not repeat_closed:
            raise RuntimeError("已退出小队，但未确认自动前往开关关闭，停止后续匹配")
        return True

    def confirm_free_result(self, before):
        stable, after = 0, None
        for _ in range(12):
            self.capture()
            after = self.ticket_balance()
            if after is not None and after < before:
                raise RuntimeError(f"小队门票发生消耗：{before}->{after}，本轮不能记为免费成功")
            stable = stable + 1 if after == before and self.free_status() is False else 0
            if stable >= 2:
                self.log(f"免费小队已完成并退出，门票{before}->{after}，免费次数已用完")
                return True
            self.pause(.4)
        raise RuntimeError(f"小队已退出，但免费次数或门票未确认：{before}->{after}，不重复匹配")

    def reopen_match_page(self):
        ctx = self.context.clone() if hasattr(self.context, "clone") else self.context
        result = ctx.run_task("LocalSquad_Entry", {
            "LocalSquad_Ready": {"next": []},
            "LocalCrashRecovery": {"enabled": False},
        })
        if not result or not result.status.succeeded:
            return False
        self.pause(.6)
        self.capture()
        return bool(self.find(r"开始匹配", (940, 638, 270, 58)))

    def execute(self):
        if int(self.param.get("limit", 1)) <= 0:
            self.log("本轮上限为0，跳过")
            return True
        for attempt in range(2):
            # A free entry has an explicit 1/1 suffix. After it is used, this
            # becomes a ticket icon and amount; do not treat that as another free run.
            button = self.find(r"开始匹配", (940, 638, 270, 58))
            if not button:
                # A previous run may have stopped on CLEAR. Finish that result
                # before considering any new free match.
                for _ in range(12):
                    result = self.result()
                    if not result:
                        break
                    if self.leave_result(result):
                        return True
                    self.pause(.5)
                    self.capture()
                raise RuntimeError("未确认小队副本匹配页面")
            status = self.free_status()
            if status is False:
                self.log("每日免费匹配已用完；不消耗额外小队门票，正常结束")
                return True
            if status is None:
                raise RuntimeError("无法确认小队副本的免费次数，不开始匹配")
            stable, before = 0, None
            for _ in range(8):
                self.capture()
                button = self.find(r"开始匹配", (940, 638, 270, 58))
                current = self.free_status() if button else None
                if current is False:
                    raise RuntimeError("匹配前免费次数已变化，本次未点击匹配")
                tickets = self.ticket_balance() if button and current is True else None
                if tickets is not None and current is True:
                    stable = stable + 1 if tickets == before else 1
                    before = tickets
                else:
                    stable, before = 0, None
                if stable >= 3:
                    break
                self.pause(.5)
            else:
                raise RuntimeError("匹配页面、免费1/1及门票数量尚未稳定，本次未点击匹配")
            self.log(f"确认每日免费1/1，当前小队门票{before}；仅提交一次匹配")
            self.click(button.box.x + button.box.w // 2,
                       button.box.y + button.box.h // 2, 1)
            for _ in range(24):
                if self.find(r"是否(?:前往|进入).*小队(?:副本|突袭).*房间", (420, 285, 460, 150)):
                    confirm = self.find(r"确认", (500, 445, 280, 55))
                    if not confirm:
                        raise RuntimeError("未找到进入小队房间的确认按钮")
                    self.click_row(confirm)
                    break
                # Some matching responses enter the room directly. Do not wait
                # for a dialog that has already disappeared or resend the match.
                if (not self.find(r"开始匹配", (940, 638, 270, 58))
                        and (self.node("LocalSquad_RoomExit") or self.result())):
                    break
                self.pause(.4)
                self.capture()
            else:
                raise RuntimeError("未确认免费匹配结果，不重复开始匹配")
            battle_until = time.monotonic() + 160
            lobby_hits = 0
            returned_lobby = False
            while time.monotonic() < battle_until:
                self.capture()
                result = self.result()
                if result and self.leave_result(result):
                    return self.confirm_free_result(before)
                if self.find(r"门票不足|次数不足|今日.*已用完", (350, 250, 600, 200)):
                    self.log("当前没有可用的免费次数，正常结束")
                    return True
                if not result and self.node("HomeFlagCloseReturnMain"):
                    lobby_hits += 1
                    if lobby_hits >= 3:
                        returned_lobby = True
                        break
                else:
                    lobby_hits = 0
                self.pause(.6)
            if returned_lobby:
                self.log("小队匹配或战斗中途被退回大厅，重新进入小队页面核对免费次数和门票")
                if not self.reopen_match_page():
                    raise RuntimeError("小队匹配中被退回大厅，未能重新打开小队页面核对结果；不会重复匹配")
                free_stable, used_stable = 0, 0
                for _ in range(8):
                    self.capture()
                    after_tickets = self.ticket_balance()
                    if after_tickets is not None and after_tickets < before:
                        raise RuntimeError(f"小队被退回大厅后门票发生消耗：{before}->{after_tickets}，停止后续匹配")
                    after_free = self.free_status()
                    if after_tickets == before and after_free is False:
                        used_stable += 1
                        free_stable = 0
                        if used_stable >= 2:
                            self.log(f"小队退回大厅后已确认免费次数用完且门票保持{after_tickets}，正常结束")
                            return True
                    elif after_tickets == before and after_free is True:
                        free_stable += 1
                        used_stable = 0
                        if free_stable >= 2:
                            if attempt == 0:
                                self.log(f"小队房间解散退回大厅，确认免费1/1仍在且门票保持{after_tickets}，补匹配一次")
                                break
                            raise RuntimeError("连续两次小队匹配均被退回大厅，停止继续匹配")
                    else:
                        free_stable = used_stable = 0
                    self.pause(.4)
                else:
                    raise RuntimeError(f"小队退回大厅后无法确认免费次数和门票状态（原门票{before}），不重复匹配")
                continue
            if self.node("LocalSquad_RoomExit"):
                self.click(1235, 35)
                for _ in range(8):
                    if self.find(r"(?:退出|离开|放弃).*(?:房间|小队|副本|突袭)|是否.*(?:退出|离开)",
                                 (350, 275, 600, 150)):
                        confirm = self.find(r"^(?:确认|确定|退出)$", (380, 430, 550, 100))
                        if confirm:
                            self.click_row(confirm)
                            self.log("等待过久，已点击退出当前小队房间")
                        break
                    if self.find(r"开始匹配", (940, 638, 270, 58)):
                        break
                    self.pause(.4)
                    self.capture()
            raise RuntimeError("等待小队匹配或战斗结算超时；不会重复匹配或购买门票")


SHOP_EXCHANGE_CATEGORIES = (
    "商品-交易所-消耗品", "商品-交易所-突袭", "商品-交易所-公会",
    "商品-交易所-竞技场", "商品-交易所-夏日币", "商品-交易所-南瓜币",
    "商品-交易所-驯鹿币",
)


class ShopCategoryClick(CustomAction):
    def run(self, context, argv):
        try:
            if argv.node_name not in SHOP_EXCHANGE_CATEGORIES or context.tasker.stopping:
                return False
            node = context.get_node_data(argv.node_name)
            if not isinstance(node, dict) or node.get("enabled") is not True:
                return False
            x, y, w, h = argv.box
            job = context.tasker.controller.post_click(x + w // 2, y + h // 2).wait()
            if not job.succeeded:
                return False
            # Each selected category runs once. Completing one never consumes
            # another category's purchase allowance or changes its switch.
            return bool(context.override_pipeline({argv.node_name: {"enabled": False}}))
        except Exception as exc:
            print(f"[交易所] 分类入口失败: {exc}", flush=True)
            return False


class ShopExchangeFinish(CustomAction):
    def run(self, context, argv):
        try:
            if context.tasker.stopping:
                return False
            pending = []
            for name in SHOP_EXCHANGE_CATEGORIES:
                node = context.get_node_data(name)
                enabled = node.get("enabled") if isinstance(node, dict) else None
                if not isinstance(enabled, bool):
                    raise RuntimeError("无法确认交易所分类开关")
                if enabled:
                    pending.append(name)
            # Optional event tabs can disappear; the sidebar search runs first.
            missing = [name for name in pending if name not in ("商品-交易所-夏日币", "商品-交易所-南瓜币", "商品-交易所-驯鹿币")]
            if missing:
                raise RuntimeError("已开启分类尚未处理: " + "、".join(missing))
            if pending:
                print("[交易所] 当前没有已选的活动货币分类，跳过：" + "、".join(pending), flush=True)
            if not context.override_pipeline({"商店-交易所": {"enabled": False}}):
                return False
            print("[交易所] 各分类已分别处理，返回大厅", flush=True)
            return True
        except Exception as exc:
            print(f"[交易所] {exc}", flush=True)
            return False


class ShopFreeGift(ScreenAction):
    label = "每日及每周免费礼包"
    timeout = 150

    def finish(self, message):
        # Return to the parent JumpBack chain so enabled exchange tasks can run.
        self.context.override_pipeline({"商店-商品": {"enabled": False}})
        self.log(message)
        return True

    def execute(self):
        periods = getattr(self, "param", {}).get("periods", ["每日", "每周"])
        if (not isinstance(periods, list) or not periods or len(set(periods)) != len(periods)
                or any(period not in ("每日", "每周") for period in periods)):
            raise RuntimeError("免费礼包周期须为每日、每周")
        for period in periods:
            self.claim(period)
        return self.finish("每日及每周免费礼包已检查，继续后续任务")

    def claim(self, period):
        title = period + "免费礼包"
        submitted = False
        reward_seen = False
        popup_opened = False
        products_clicked = False
        period_attempts = 0
        catalogue_steps = 0
        next_navigation = 0
        open_attempts = 0
        next_open = 0
        for _ in range(65):
            self.capture()
            if (submitted or popup_opened) and self.close_reward():
                reward_seen = True
                continue
            popup = self.find(r"购买商品", (540, 75, 210, 60))
            if popup:
                if not self.find(title, (270, 480, 260, 65)):
                    raise RuntimeError(f"当前弹窗不是{title}，不购买")
                popup_opened = True
                bought = self.find(r"已购买|已领取|售罄|购买完成|售完", (250, 150, 730, 480))
                ratios = self.ocr(r".+", (305, 155, 240, 40))
                bought = bought or any(re.search(r"1\s*[/／]\s*1", r.text) for r in ratios)
                if bought or reward_seen:
                    self.click(1018, 103)
                    self.log(f"{title}已领取")
                    return
                free = self.find(r"^免费$", (500, 580, 280, 65))
                if free and not submitted:
                    submitted = True
                    self.click_row(free, .8)
                    continue
                if not free and not submitted:
                    raise RuntimeError("没有确认礼包为免费，不购买")
            elif (submitted or popup_opened) and self.find(
                    r"已购买过该商品|今日已购买|购买次数.*上限", (340, 240, 600, 200)):
                # Close only this known message; never send it back to the buy loop.
                confirm = self.find(r"确认|确定", (450, 420, 400, 105))
                self.click_row(confirm) if confirm else self.click(921, 243)
                reward_seen = True
            elif self.find(r"商店", (65, 12, 100, 55)):
                if reward_seen:
                    self.log(f"{title}领取完成")
                    return
                gift = self.find("^" + title + "$", (305, 140, 970, 565))
                if gift and not popup_opened and not submitted:
                    # Weekly free gifts can be the last card on the second row.
                    # Bind the status and price crops to this exact title.
                    center = gift.box.x + gift.box.w // 2
                    left = max(305, min(1010, center - 135))
                    top = gift.box.y
                    # The card can already be marked sold out without a popup.
                    card_rows = self.ocr(r".+", (left, top + 23, 270, 40))
                    if (self.find(r"已购买|已领取|售罄|售完", (left, top + 45, 270, 180))
                            or any(re.search(r"1\s*[/／]\s*1", r.text) for r in card_rows)):
                        self.log(f"{title}已领取，跳过购买")
                        return
                    free_card = self.find(r"^免费$", (left, top + 200, 270, 65))
                    if free_card and time.monotonic() >= next_open:
                        if open_attempts >= 2:
                            raise RuntimeError("免费礼包弹窗未打开，停止当前任务")
                        # Only the actual popup confirms that opening worked.
                        # Clicking the card title can leave the product page unchanged.
                        self.click_row(free_card, .8)
                        open_attempts += 1
                        next_open = time.monotonic() + 2
                        continue
                if (not gift and not products_clicked and not popup_opened
                        and time.monotonic() >= next_navigation):
                    product = self.find(r"^商品$", (350, 75, 135, 55))
                    if product:
                        self.click_row(product)
                        products_clicked = True
                        next_navigation = time.monotonic() + 2
                        continue
                if (not gift and products_clicked and not popup_opened
                        and time.monotonic() >= next_navigation):
                    period_page = self.find(r"^" + period + r".*礼包", (305, 140, 970, 565))
                    if period_page:
                        if catalogue_steps >= 6:
                            raise RuntimeError(f"翻页后仍未找到{title}，停止当前任务")
                        self.swipe(1115, 420, 390, 420)
                        catalogue_steps += 1
                        next_navigation = time.monotonic() + 1
                        continue
                    tab = self.find(r"^" + period + r"$", (75, 155, 180, 230))
                    if tab and period_attempts < 2:
                        self.click_row(tab, .8)
                        period_attempts += 1
                        next_navigation = time.monotonic() + 3
                        continue
                    if period_attempts >= 2:
                        raise RuntimeError(f"未确认{period}免费礼包页面，停止当前任务")
            self.pause(.4)
        raise RuntimeError("免费礼包结果未确认，不重复购买")


ACTIONS = {"LocalGuildClaimReward": GuildClaimReward(), "LocalFavorTalk": FavorTalk(),
           "LocalStoryAdvance": StoryAdvance(),
           "LocalVillageReturnLobby": VillageReturnLobby(),
           "LocalOpenTopRightMenu": OpenTopRightMenu(),
           "LocalGuildDonationLimit": GuildDonationLimit(),
           "LocalGuildInvest": GuildInvest(), "LocalTreasureQuickFree": TreasureQuickFree(),
           "LocalDungeonOpenMenu": DungeonOpenMenu(),
           "LocalArenaDaily": ArenaDaily(), "LocalGemOpenMenu": GemOpenMenu(),
           "LocalGemCombine": GemCombine(),
           "LocalSquadDaily": SquadDaily(), "LocalShopFreeGift": ShopFreeGift(),
           "LocalStonehengeGate": StonehengeGate(),
           "LocalShopCategoryClick": ShopCategoryClick(),
           "LocalShopExchangeFinish": ShopExchangeFinish()}
