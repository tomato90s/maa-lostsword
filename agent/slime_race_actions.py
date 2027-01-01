"""Finn's weekly ticket race: balanced tickets, a betting window, one verified result."""
import json
import os
import re
import time
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from uuid import uuid4

from maa.pipeline import JTemplateMatch
from agent.seasonal_actions import game_week
from agent.village_actions import VillageHunt


ROW_Y = (238, 318, 398, 478, 556)
RANK_REWARDS = (500, 400, 350, 300, 250)
RACE_REWARDS = {"slime": RANK_REWARDS, "golden": (1000, 450, 300, 200, 100)}
MAX_TICKETS = 999
MIN_BET_SECONDS = 20


def race_seconds(text):
    match = re.fullmatch(r"\s*(\d{1,2})\s*[:：]\s*([0-5]\d)\s*", text)
    return int(match[1])*60+int(match[2]) if match else None


def balanced_allocation(tickets):
    if type(tickets) is not int or not 1 <= tickets <= MAX_TICKETS:
        raise RuntimeError("史莱姆应援券数量无效")
    each, extra = divmod(tickets, 5)
    return tuple(each + (index >= 5-extra) for index in range(5))


def pending_race(records, username, week):
    terminal = {r.get("attempt") for r in records
                if r.get("status") in ("settled", "not_submitted")}
    rows = [r for r in records if r.get("status") == "submitted"
            and r.get("username") == username and r.get("attempt") not in terminal]
    if len(rows) > 1:
        raise RuntimeError("有多笔史莱姆应援未核对，停止新增投注")
    # An old unresolved submission must also block a fresh week.
    return rows[0] if rows else None


def expected_reward(tickets, rank, rewards=RANK_REWARDS):
    if type(tickets) is not int or not 1 <= tickets <= MAX_TICKETS or type(rank) is not int or not 1 <= rank <= 5:
        raise RuntimeError("史莱姆票数或名次无效")
    return tickets*rewards[rank-1]


def receipt_rewards(record):
    # Released single-runner receipts predate the golden event and have no
    # currency/table fields. New receipts commit the observed reward policy.
    if "currency" not in record and "rank_rewards" not in record:
        return RANK_REWARDS
    currency = record.get("currency")
    if currency not in RACE_REWARDS or tuple(record.get("rank_rewards", ())) != RACE_REWARDS[currency]:
        raise RuntimeError("史莱姆历史奖励币种或奖励表无法核对")
    return RACE_REWARDS[currency]


def settled_result(text, pending):
    clean = re.sub(r"\s", "", text)
    rank = re.search(r"排名([1-5])", clean)
    tickets = re.search(r"[xX×](\d+)(?:\D|$)", clean)
    reward = re.search(r"已领奖励([\d,，]+)(?:\D|$)", clean)
    if not (rank and tickets and reward and pending["name"] in clean):
        raise RuntimeError("结算选手、票数、名次或已领奖励无法核对")
    rank, tickets, reward = int(rank[1]), int(tickets[1]), int(reward[1].replace(",", "").replace("，", ""))
    if tickets != pending["tickets"] or reward != expected_reward(tickets, rank):
        raise RuntimeError("史莱姆结算奖励与票数、名次不一致")
    return {"rank": rank, "tickets": tickets, "coins": reward, "name": pending["name"]}


def settled_allocations(results, pending):
    rewards = receipt_rewards(pending)
    if (len(pending["names"]) != 5 or len(set(pending["names"])) != 5
            or len(pending["allocation"]) != 5 or sum(pending["allocation"]) != pending["tickets"]):
        raise RuntimeError("史莱姆历史选手名单与分配票数无法核对")
    expected = {name: count for name, count in zip(pending["names"], pending["allocation"]) if count}
    if (len(results) != len(expected) or {row["name"] for row in results} != set(expected)
            or len({row["rank"] for row in results}) != len(results)):
        raise RuntimeError("史莱姆结算选手名单或名次不完整")
    for row in results:
        if (row["tickets"] != expected[row["name"]]
                or row["coins"] != expected_reward(row["tickets"], row["rank"], rewards)):
            raise RuntimeError("史莱姆结算奖励与分配票数、名次不一致")
    tickets = sum(row["tickets"] for row in results)
    if tickets != pending["tickets"]:
        raise RuntimeError("史莱姆结算总票数与提交记录不一致")
    return {"tickets": tickets, "coins": sum(row["coins"] for row in results), "results": results}


def week_spent(records, username, week):
    receipts = {}
    for row in records:
        if row.get("status") == "settled" and row.get("username") == username and row.get("week") == week:
            # Published builds stored a single rank; balanced bets store all
            # runners. Both histories must remain verifiable without replay.
            coins = (settled_allocations(row["results"], row)["coins"] if "results" in row
                     else expected_reward(row.get("tickets"), row.get("rank"), receipt_rewards(row)))
            if not row.get("attempt") or row.get("coins") != coins:
                raise RuntimeError("已有史莱姆结算记录无法核对")
            receipts[row["attempt"]] = row["tickets"]
    return sum(receipts.values())


def match_result_rows(expected_names, rows):
    """Match expected runner names to result-panel OCR rows with safe 1-char typo tolerance."""
    candidates = [
        row for row in rows
        if (text := row.text.strip())
        and not re.fullmatch(r"\d+|[xX×]\d+|选手|排名|已领奖励", text)
    ]
    matched = {}
    remaining_rows = list(candidates)
    unmatched_names = []
    for name in expected_names:
        exact = [row for row in remaining_rows if row.text.strip() == name]
        if len(exact) == 1:
            matched[name] = exact[0]
            remaining_rows.remove(exact[0])
        elif len(exact) > 1:
            raise RuntimeError("未完整读到史莱姆结算选手：" + name)
        else:
            unmatched_names.append(name)
    if not unmatched_names:
        return matched
    proposals = {}
    for name in unmatched_names:
        scored = sorted(
            ((SequenceMatcher(None, name, row.text.strip()).ratio(), idx, row)
             for idx, row in enumerate(remaining_rows)),
            key=lambda item: item[0],
            reverse=True,
        )
        if not scored or scored[0][0] < 0.6:
            raise RuntimeError("未完整读到史莱姆结算选手：" + name)
        if len(scored) > 1 and scored[1][0] >= scored[0][0] - 1e-9:
            raise RuntimeError("未完整读到史莱姆结算选手：" + name)
        proposals[name] = scored[0][1]
    if len(set(proposals.values())) != len(proposals):
        raise RuntimeError("未完整读到史莱姆结算选手：" + unmatched_names[0])
    for name, idx in proposals.items():
        matched[name] = remaining_rows[idx]
    return matched


class SlimeRace(VillageHunt):
    label = "芬恩史莱姆竞速"
    timeout = 1200

    def journal(self, record=None):
        path = Path(__file__).resolve().parents[1] / "debug" / "slime-race-weekly.jsonl"
        if record is None:
            return [json.loads(line) for line in path.read_text("utf-8").splitlines()] if path.exists() else []
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"time": datetime.now().astimezone().isoformat(),
                                     "week": game_week(), "username": self.username, **record},
                                    ensure_ascii=False)+"\n")
            stream.flush()
            os.fsync(stream.fileno())

    def match(self, name, roi, threshold=.88):
        result = self.context.run_recognition_direct("TemplateMatch", JTemplateMatch(
            template=[name], roi=list(roi), threshold=[threshold]), self.image)
        return bool(result and result.hit)

    def selection(self):
        return bool(self.find(r"^选择应援选手$", (460, 28, 360, 62)))

    def confirmation(self):
        return bool(self.find(r"是否使用应援票券为所选选手应援", (340, 310, 600, 95)))

    def result(self):
        return bool(self.find(r"^我的应援结果$", (640, 86, 400, 65)))

    def phase(self):
        rows = self.ocr(r".+", (495, 12, 290, 50))
        text = "".join(r.text for r in rows)
        if "投注中" in text:
            return "betting"
        if "结果公布" in text:
            return "result"
        if re.search(r"竞速|比赛|进行|出发", text):
            return "racing"
        return None

    def betting_seconds(self):
        # The selection/confirmation overlays hide the arena phase caption.
        # Only this observed deadline label establishes an open betting panel.
        text = "".join(row.text for row in sorted(
            self.ocr(r".+", (475, 105, 335, 52)), key=lambda row: row.box.x))
        match = re.search(r"距离截止\s*(\d{1,2}\s*[:：]\s*[0-5]\d)", text)
        return race_seconds(match[1]) if match else None

    def dialogue(self):
        return bool(self.find(r"^芬恩$", (25, 515, 180, 65)))

    def weekly_exhausted_dialogue(self):
        return self.dialogue() and bool(
            self.find(r"这周的额度已经用光|本周.*额度.*用光|下周再来", (25, 585, 860, 105))
        )

    def other_dialogue(self):
        if not self.find(r"Log", (25,10,150,60)):
            return None
        speaker = self.find(r".+", (25,515,280,65))
        return speaker if speaker and speaker.text.strip() != "芬恩" else None

    def finn_anchor(self):
        name = self.find(r"^芬\s*恩$", (0,180,1260,220))
        if name:
            return name,255
        # When the player is in front of Finn the two name tags overlap.
        # His yellow race-guide title stays visible above both names.
        guide = self.find(r"竞速向导", (0,180,1260,220))
        if guide:
            return guide,275
        # At the left screen edge the first characters of the title can be
        # clipped. A fragment alone must never identify a different villager.
        title = self.find(r"^(?:速)?向导(?:\]|】)?$", (0,180,150,220))
        if title and title.score >= .75 and title.box.x <= 10:
            name = self.find(r"芬|恩", (0,title.box.y+12,125,55))
            if (name and name.score >= .75 and re.fullmatch(r"芬[一-龥]|[一-龥]恩", name.text.strip())
                    and 14 <= name.box.y-title.box.y <= 40
                    and abs(name.box.x+name.box.w/2-title.box.x-title.box.w/2) <= 30):
                return name,255
        return None,255

    def player(self, anchor=None):
        position = super().player()
        if position:
            return position
        if anchor is None:
            anchor,_ = self.finn_anchor()
        username = re.sub(r"\s", "", self.username).casefold()
        if not anchor:
            return None
        # A single OCR substitution in a three-character tag scores only 2/3
        # in VillageHunt. Retry in the player area, excluding the account HUD.
        if re.fullmatch(r"[一-龥]{3}", username):
            candidates = []
            for row in self.ocr(r".+", (400,180,480,300)):
                text = re.sub(r"\s", "", row.text)
                if (row.score >= .75 and re.fullmatch(r"[一-龥]{3}", text)
                        and sum(a == b for a, b in zip(username, text)) >= 2):
                    candidates.append(row)
            if len(candidates) == 1:
                box = candidates[0].box
                return box.x+box.w/2,box.y+255
        if len(username) < 6:
            return None
        # At Finn, the middle of the player tag can be overwritten by 芬恩
        # (observed: Ronot256 -> Ro萜恩56). Require both ends of the player's
        # own name, and only accept a tag immediately beside Finn's anchor.
        x = anchor.box.x+anchor.box.w/2
        for row in self.ocr(r".+", (0,0,1280,720)):
            text = re.sub(r"\s", "", row.text).casefold()
            if (row.score >= .6 and text.startswith(username[:2]) and text.endswith(username[-2:])
                    and abs(row.box.x+row.box.w/2-x) < 95 and abs(row.box.y-anchor.box.y) < 85):
                return row.box.x+row.box.w/2,row.box.y+255
        return None

    def approach_finn(self, finn, player, feet_offset=255):
        # The general chat button chooses the nearest NPC. Joan can stand
        # between the player and Finn, so horizontal proximity alone is wrong.
        dx = finn.box.x+finn.box.w/2-player[0]
        dy = finn.box.y+feet_offset-player[1]
        if abs(dx) <= 30 and abs(dy) <= 20:
            self.log("已走近村庄最左侧芬恩，打开竞速对话")
            self.click(790,610,.8)
            return
        distance = max(abs(dx),abs(dy))
        self.move(dx,dy,min(220,max(70,int(distance*1.6))))

    def home(self):
        for _ in range(10):
            self.capture()
            if self.dialogue() or self.other_dialogue():
                self.click(640,626,1)
            elif self.selection():
                self.click(1177, 58, .5)
            elif self.result():
                self.click(1161, 119, .5)
            elif self.find(r"是否返回村庄", (470, 320, 340, 85)):
                self.click(640, 470, 2)
            elif self.phase():
                self.click(1219, 42, .8)
            else:
                break
        super().home()

    def tick(self):
        """Keep sparse retained frames for debugging, without overwriting earlier evidence."""
        if self.param.get("trace_dir"):
            self.trace(self.frame_index, None, [])
            self.frame_index += 1

    def open_race(self):
        self.enter()
        self.ensure_street()
        self.leave_spawn()
        other_lines = 0
        for _ in range(70):
            self.capture()
            self.trace_navigation()
            if self.phase() or self.selection() or self.result():
                return
            if self.dialogue():
                # The dialogue body advances reliably. The corner arrow can
                # dismiss this line without opening its follow-up panel.
                self.click(640, 626, 1.5)
                continue
            other = self.other_dialogue()
            if other:
                other_lines += 1
                if other_lines > 6:
                    raise RuntimeError("误触的其他村民对话尚未结束，停止继续交互")
                self.log("当前对话是"+other.text+"，结束对白后继续找最左侧芬恩")
                self.click(640,626,1)
                continue
            other_lines = 0
            choice = self.find(r"^史莱姆竞速$", (630, 235, 590, 260))
            if choice:
                self.click_row(choice, .9)
                continue
            finn, feet_offset = self.finn_anchor()
            player = self.player(finn) if finn else None
            if finn and player:
                self.approach_finn(finn,player,feet_offset)
            elif finn:
                self.pause(.4)
            elif self.village():
                self.move(-1, 0, 400)
            else:
                self.pause(.5)
        raise RuntimeError("未确认芬恩的史莱姆竞速入口")

    def open_selection(self):
        for _ in range(8):
            self.capture()
            if self.selection() or self.result():
                return "open"
            if self.dialogue():
                if self.weekly_exhausted_dialogue():
                    self.click(640, 626, .8)
                    return "exhausted"
                self.click(640, 626, 1.1)
            elif self.phase() == "betting":
                self.click(860, 610, .8)
            else:
                return None
        raise RuntimeError("与芬恩对话后未确认应援选手面板")

    def tickets(self):
        if not self.selection() or not any(self.match(image, (1000, 35, 65, 55)) for image in
                ("local_slime_ticket.png", "local_slime_golden_ticket.png")):
            raise RuntimeError("未确认史莱姆应援券，不投注")
        value = self.number((1068, 45, 64, 30))
        if not 0 <= value <= MAX_TICKETS:
            raise RuntimeError("史莱姆应援券数量超出可核对范围")
        return value

    def row_allocation(self, index):
        value = self.number((555, ROW_Y[index]-22, 100, 44))
        if not 0 <= value <= MAX_TICKETS:
            raise RuntimeError("选手票数无法确认，不投注")
        return value

    def allocations(self):
        values = tuple(self.row_allocation(index) for index in range(len(ROW_Y)))
        if any(value < 0 or value > MAX_TICKETS for value in values) or sum(values) > MAX_TICKETS:
            raise RuntimeError("选手票数无法确认，不投注")
        return values

    def runner_names(self):
        names = []
        for y in ROW_Y:
            row = self.find(r"\S+", (210, y-23, 180, 46))
            if not row:
                raise RuntimeError("无法确认史莱姆选手名称")
            names.append(row.text.strip())
        if len(set(names)) != 5:
            raise RuntimeError("选手名单识别冲突")
        return names

    def verify_rewards(self):
        currencies = [currency for currency, image in
                      (("slime", "local_slime_coin.png"), ("golden", "local_slime_golden_coin.png"))
                      if self.match(image, (849, 204, 70, 76))]
        if len(currencies) != 1:
            raise RuntimeError("未确认奖励币种为史莱姆币")
        values = tuple(self.number((1128, y-21, 70, 42)) for y in ROW_Y)
        currency = currencies[0]
        if values != RACE_REWARDS[currency]:
            raise RuntimeError("史莱姆排名奖励表发生变化，不投注")
        return currency, values

    def submit(self, before):
        seconds = self.betting_seconds()
        if seconds is None or seconds < MIN_BET_SECONDS:
            self.log("当前不在可投注倒计时或临近截止，等待下一轮投注中")
            self.click(1177, 58, .5)
            return None
        currency, rewards = self.verify_rewards()
        names = self.runner_names()
        allocations = self.allocations()
        if any(allocations):
            raise RuntimeError("已有选手票数，保留当前选择，不覆盖或重复投注")
        wanted = balanced_allocation(before)
        progress = [0]*5
        single_row_check = type(self).allocations is SlimeRace.allocations
        for index, count in enumerate(wanted):
            for _ in range(count):
                seconds = self.betting_seconds()
                if seconds is None or seconds < 3:
                    if self.selection():
                        self.click(1177, 58, .5)
                    self.log("分配期间投注已截止，未提交；等待下一轮")
                    return None
                before_step = progress[index] if single_row_check else tuple(progress)
                progress[index] += 1
                expected = progress[index] if single_row_check else tuple(progress)
                self.click(735, ROW_Y[index], .3)
                actual = self.row_allocation(index) if single_row_check else self.allocations()
                if actual == before_step:
                    self.pause(.3)
                    self.capture()
                    actual = self.row_allocation(index) if single_row_check else self.allocations()
                if actual == before_step:
                    # A dropped '+' tap before submission changes nothing;
                    # retry once and still require an exact +1 counter match.
                    self.click(735, ROW_Y[index], .35)
                    actual = self.row_allocation(index) if single_row_check else self.allocations()
                if actual != expected:
                    raise RuntimeError("史莱姆逐项加票结果不一致，不提交应援")
        chosen = self.allocations()
        if chosen != wanted or self.tickets() not in (before, 0):
            raise RuntimeError("平均分配票数与持有票数不一致，不提交应援")
        seconds = self.betting_seconds()
        if seconds is None or seconds < 3:
            if self.selection():
                self.click(1177, 58, .5)
            self.log("核对分配后投注已截止，未提交；等待下一轮")
            return None
        self.tick()
        attempt = {"status": "submitted", "attempt": uuid4().hex,
                   "strategy": "balanced", "names": names,
                   "currency": currency, "rank_rewards": list(rewards),
                   "tickets": before, "before": before, "allocation": list(chosen)}
        self.journal(attempt)
        # Persist the selection before opening the final confirmation, and
        # persist that final click separately before any tickets can be spent.
        self.click(770, 652, 1.5)
        self.tick()
        if self.confirmation():
            seconds = self.betting_seconds()
            if seconds is None or seconds == 0:
                self.click(509, 484, .5)
                self.journal({"status": "not_submitted", "attempt": attempt["attempt"],
                              "reason": "betting deadline ended before final confirmation"})
                if self.selection():
                    self.click(1177, 58, .5)
                return None
            self.journal({"status": "confirmation_submitted", "attempt": attempt["attempt"]})
            self.click(770, 484, 1)
            self.tick()
            self.log(f"已确认使用{before}张现有应援券，分配{','.join(map(str,chosen))}；等待本场结算")
        else:
            raise RuntimeError("未确认史莱姆应援二次确认框，不重复提交")
        return attempt

    def result_allocations(self, pending):
        if not self.find(r"^已领奖励$", (1030, 165, 165, 55)):
            raise RuntimeError("史莱姆结果页尚未确认奖励已经领取")
        expected_names = [name for name, count in zip(pending["names"], pending["allocation"]) if count]
        matched = match_result_rows(expected_names, self.ocr(r".+", (705, 210, 330, 400)))
        results = []
        for name, count in zip(pending["names"], pending["allocation"]):
            if not count:
                continue
            row = matched[name]
            y = row.box.y + row.box.h//2
            # Crop digits separately: the top-three rank crests, the ticket's
            # multiplication sign and the coin border otherwise become OCR text.
            rank = self.number((549, y-3, 28, 31))
            tickets = self.number((742, y+13, 46, 24))
            coins = self.number((1078, y+30, 58, 19))
            coin_image = ("local_slime_golden_result_coin.png" if pending.get("currency") == "golden"
                          else "local_slime_result_coin.png")
            if not self.match(coin_image, (1050, y-28, 100, 90), .85):
                raise RuntimeError("结算奖励币种无法核对："+name)
            results.append({"name":name, "rank":rank, "tickets":tickets, "coins":coins})
        return settled_allocations(results, pending)

    def read_result(self, pending, close_result=True):
        """Return a verified receipt only after the exact result layout is understood."""
        text = " ".join(r.text for r in self.ocr(r".+", (480, 165, 710, 440)))
        if re.search(r"未给任何人应援|未能获得奖励", text):
            if pending and any(r.get("status") == "confirmation_submitted" and r.get("attempt") == pending.get("attempt") for r in self.journal()):
                raise RuntimeError("存在已提交记录，但本场显示未应援；保留记录，停止新增投注")
            return None
        self.journal({"status": "result_observed", "attempt": pending.get("attempt") if pending else None,
                      "text": text})
        self.tick()
        if not pending:
            return None
        if "allocation" in pending:
            receipt = self.result_allocations(pending)
            allocation = {"names":pending["names"], "allocation":pending["allocation"]}
            if "currency" in pending:
                allocation.update(currency=pending["currency"], rank_rewards=pending["rank_rewards"])
        else:
            receipt = settled_result(text, pending)
            if not self.match("local_slime_result_coin.png", (1050, 210, 100, 90), .85):
                raise RuntimeError("结算奖励币种无法核对")
            allocation = {}
        self.journal({"status": "settled", "attempt": pending["attempt"], **allocation, **receipt})
        if close_result and self.result():
            self.click(1161, 119, .6)
        self.log(f"本场{receipt['tickets']}张票的名次及奖励均已核对，已领取{receipt['coins']}史莱姆币")
        return receipt

    def wait_and_play(self, pending):
        def confirmed_intent(row):
            return bool(row and row.get("attempt") and any(r.get("attempt") == row["attempt"] and r.get("status") == "confirmation_submitted"
                                    for r in self.journal()))
        last_log, submitted, next_window = 0, confirmed_intent(pending), False
        while True:
            self.capture()
            if self.result():
                receipt = self.read_result(pending)
                if receipt:
                    return True
                self.click(1161, 119, .7)
            elif self.selection():
                count = self.tickets()
                if pending:
                    if (pending.get("names") and not confirmed_intent(pending) and count == pending["before"]
                            and not any(self.allocations()) and self.runner_names() != pending["names"]):
                        self.journal({"status": "not_submitted", "attempt": pending["attempt"],
                                      "reason": "new race, unchanged tickets, final confirmation never sent"})
                        self.log("上次只选择了票数，未最终确认；票券保留，改在本场应援")
                        pending = self.submit(count)
                        submitted, next_window = bool(pending), not pending
                        continue
                    if count == pending["before"]-pending["tickets"]:
                        self.log("应援券已扣除，继续等待本次结算，不重复提交")
                    else:
                        raise RuntimeError("上次应援结果尚未确认，停止新增投注")
                    self.click(1177, 58, .5)
                elif count == 0:
                    self.log("现有史莱姆应援券为0，正常跳过")
                    self.click(1177, 58, .5)
                    return True
                elif self.param.get("inspect_only"):
                    self.verify_rewards()
                    self.tick()
                    self.log("已打开应援面板，仅检查，不提交")
                    return True
                else:
                    pending = self.submit(count)
                    submitted, next_window = bool(pending), not pending
            elif self.dialogue():
                if not pending and self.weekly_exhausted_dialogue():
                    self.log("芬恩提示本周应援额度已用光，正常跳过")
                    self.click(640, 626, .8)
                    return True
                self.click(640, 626, 1)
            else:
                phase = self.phase()
                if phase in ("racing", "result"):
                    next_window = False
                elif phase == "betting" and not submitted and not next_window:
                    if self.open_selection() == "exhausted":
                        if not pending:
                            self.log("芬恩提示本周应援额度已用光，正常跳过")
                            return True
                        raise RuntimeError("上次应援结果尚未确认，停止新增投注")
                    continue
            if time.monotonic()-last_log > 60:
                self.log("等待史莱姆比赛阶段切换" + ("；本次已提交，不再下注" if submitted else ""))
                self.tick()
                last_log = time.monotonic()
            self.pause(5)

    def execute(self):
        self.frame_index = 0
        records = self.journal()
        saved_result = self.image.copy() if self.result() else None
        if self.confirmation():
            submitted = [r for r in records if r.get("status") == "submitted"]
            if not submitted:
                raise RuntimeError("未找到当前应援确认框的原始记录")
            old = submitted[-1]
            self.username = old["username"]
            if any(r.get("attempt") == old["attempt"] and r.get("status") == "confirmation_submitted" for r in records):
                raise RuntimeError("上次已经确认过应援，不再次确认")
            # Earlier builds stopped before this final confirmation. Cancel that
            # uncommitted selection, verify all tickets remain, then wait for a
            # fresh betting window instead of submitting an expired race.
            self.click(509, 484, .6)
            if self.tickets() != old["before"]:
                raise RuntimeError("取消未确认的应援后票数变化，停止核对")
            self.journal({"status": "not_submitted", "attempt": old["attempt"],
                          "reason": "final confirmation was never sent", "tickets": old["before"]})
        if self.selection() or self.result():
            self.click(1177 if self.selection() else 1161, 58 if self.selection() else 119, .5)
        in_arena = bool(self.phase())
        if not in_arena:
            self.home()
        name = self.find(r"\S+", (500, 130, 250, 45) if in_arena else (120, 45, 180, 50))
        if not name:
            raise RuntimeError("未确认当前角色名称")
        self.username = name.text.strip()
        records = self.journal()
        pending = pending_race(records, self.username, game_week())
        if saved_result is not None:
            # The result overlay hides the account name. Keep its exact frame,
            # verify the current account after closing, then reconcile that
            # result without sending input against a page that is now closed.
            current_image = self.image
            try:
                self.image = saved_result
                receipt = self.read_result(pending, close_result=False)
            finally:
                self.image = current_image
            if receipt:
                self.home()
                return True
        spent = week_spent(records, self.username, game_week())
        if not pending and spent >= 7:
            self.log(f"本周应援券（已结算{spent}张）已经完成，正常跳过")
            if in_arena:
                self.home()
            return True
        if not in_arena:
            self.open_race()
        if self.param.get("navigate_only"):
            self.tick()
            self.log("已确认芬恩的竞速页面，仅核对村庄入口，不提交应援")
            return True
        finished = self.wait_and_play(pending)
        if not self.param.get("inspect_only"):
            self.home()
        return finished


ACTIONS = {"LocalSlimeRace": SlimeRace()}
