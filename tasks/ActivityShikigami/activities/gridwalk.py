"""走格子地图及其事件。"""

from time import monotonic, sleep

from module.atom.click import RuleClick
from module.exception import GameStuckError
from module.logger import logger
from tasks.Component.GeneralBattle.general_battle import BattleAction
from tasks.GameUi.activity_handlers import dismiss_reward_window
from tasks.ActivityShikigami.assets import ActivityShikigamiAssets as GameUiAssets
import tasks.ActivityShikigami.page as pages


GRIDWALK_CONFIRM_TIMEOUT_SECONDS = 20.0
GRIDWALK_CONFIRM_REWARD_WAIT_SECONDS = 6.0
GRIDWALK_LOOT_ROUNDS = 8
GRIDWALK_LOOT_WAIT_SECONDS = 12.0
GRIDWALK_LOOT_SETTLE_SECONDS = 1.0


class GridWalkAct:
    def run_gridwalk(self):
        self.goto_page(pages.page_gridwalk)
        self.current_action_type = 'gridwalk'
        battle_config = self.battle_config('gridwalk')
        battle_exit = pages.any_of(
            GameUiAssets.I_PAGE_CHECK_GRIDWALK,
            self.I_GW_BATTLE_FIRE,
            self.I_GW_CONFIRM,
            self.I_UI_CONFIRM,
            self.I_UI_CONFIRM_SAMLL,
        )
        main_lock_synced = False
        self._gridwalk_loot_done = False
        self._gridwalk_map_blacklist = []
        self._gridwalk_loot_blocked = False
        while True:
            self.screenshot()
            if self._gridwalk_confirm_appear():
                self._handle_gridwalk_confirm()
                continue
            if self.appear(self.I_UI_REWARD):
                self._dismiss_gridwalk_reward()
                continue
            if self.time_limit_reached() or self.action_count['gridwalk'] >= self.action_limit('gridwalk'):
                return
            page, tickets = self._read_gridwalk_tickets()
            if tickets == 0:
                return
            if page is self.I_GW_BATTLE_FIRE:
                self.switch_soul_for(
                    'gridwalk', self.I_GW_BATTLE_TO_RECORDS, exit_records=True,
                )
                if not self._enter_gridwalk_battle():
                    return
                self._gridwalk_battle_settled = False
                self.run_general_battle(
                    battle_config, battle_key='activity_gridwalk', exit_matcher=battle_exit,
                )
                if self._gridwalk_battle_settled:
                    self.record_action('gridwalk')
                continue
            if page is GameUiAssets.I_PAGE_CHECK_GRIDWALK:
                if not main_lock_synced:
                    self._sync_activity_team_lock('gridwalk', self.I_GW_UNLOCK, GameUiAssets.I_PAGE_CHECK_GRIDWALK)
                    main_lock_synced = True
                if (not self._gridwalk_confirm_appear()
                        and not self.appear(self.I_UI_REWARD)
                        and not self.appear(self.I_GW_BATTLE_FIRE)):
                    # 地图上可见领取物时先逐个点击领取；无领取物再点横幅
                    # 自动寻路进下一层，弹窗兜底见 _handle_gridwalk_confirm
                    if self._gridwalk_loot_step(self._gridwalk_map_blacklist) != 'none':
                        continue
                    self.click(self.C_CLICK_EXPLORATION_GRID, interval=1)
            sleep(0.2)

    def _gridwalk_confirm_appear(self) -> bool:
        return (
            self.appear(self.I_GW_CONFIRM)
            or self.appear(self.I_UI_CONFIRM)
            or self.appear(self.I_UI_CONFIRM_SAMLL)
        )

    def _click_gridwalk_confirm(self) -> bool:
        return (
            self.appear_then_click(self.I_GW_CONFIRM, interval=1)
            or self.appear_then_click(self.I_UI_CONFIRM, interval=1)
            or self.appear_then_click(self.I_UI_CONFIRM_SAMLL, interval=1)
        )

    def _dismiss_gridwalk_reward(self):
        if not dismiss_reward_window(self):
            raise GameStuckError('走格子：奖励弹窗未关闭')

    def _cancel_gridwalk_confirm(self):
        """点击弹窗取消按钮并等待弹窗关闭，关闭失败返回 False。"""
        deadline = monotonic() + GRIDWALK_CONFIRM_TIMEOUT_SECONDS
        while monotonic() < deadline:
            self.screenshot()
            if not self._gridwalk_confirm_appear():
                return True
            if not self.appear_then_click(self.I_GW_CANCEL, interval=1):
                sleep(0.2)
        logger.warning('走格子：取消按钮未能关闭弹窗，剩余领取物将随确认放弃')
        return False

    def _gridwalk_loot_positions(self):
        """当前画面上可见的宝箱/渡鸦位置（匹配框中心点，NMS 去重）。"""
        positions = []
        for rule in (self.I_GW_CHEST, self.I_GW_RAVEN):
            for score, mx, my, mw, mh in rule.match_all_any(self.device.image):
                positions.append((mx + mw // 2, my + mh // 2, rule.name, float(score)))
        return positions

    @staticmethod
    def _gridwalk_in_blacklist(target, blacklist):
        tx, ty, _, _ = target
        return any(abs(tx - bx) < 15 and abs(ty - by) < 15 for bx, by in blacklist)

    def _gridwalk_loot_step(self, blacklist) -> str:
        """扫描并点击一个可见领取物（点中即弹奖励窗即收）。返回 'none'
        （无可见领取物或全部拉黑）、'collected'（点击后领取物消失或弹窗
        已收）、'failed'（点击无反应，已拉黑改试下一个）。"""
        self.screenshot()
        # 奖励弹窗未清完时不扫描：弹窗遮挡地图，且其内的宝箱图案会被误认
        if self.appear(self.I_UI_REWARD):
            self._dismiss_gridwalk_reward()
            self.device.click_record_clear()
            sleep(GRIDWALK_LOOT_SETTLE_SECONDS)
            return 'none'
        if self.appear(GameUiAssets.I_ACTIVITY_GENERAL_CLOSE_RED):
            self.click(GameUiAssets.I_ACTIVITY_GENERAL_CLOSE_RED, interval=0.8)
            self.device.click_record_clear()
            sleep(GRIDWALK_LOOT_SETTLE_SECONDS)
            return 'none'
        all_targets = self._gridwalk_loot_positions()
        targets = [t for t in all_targets if not self._gridwalk_in_blacklist(t, blacklist)]
        if not all_targets:
            self._gridwalk_loot_blocked = False
            return 'none'
        if not targets:
            self._gridwalk_loot_blocked = True
            logger.info('走格子：剩余领取物此前点击均无反应，跳过')
            return 'none'
        tx, ty, name, score = targets[0]
        logger.info(f'走格子：尝试领取 {name} @ ({tx},{ty}) score={score:.2f}')
        self.click(RuleClick((tx - 1, ty - 1, 2, 2), (tx - 1, ty - 1, 2, 2), name='gw_loot_point'), interval=0.5)
        if self._wait_gridwalk_loot_collected(tx, ty):
            return 'collected'
        blacklist.append((tx, ty))
        logger.warning(f'走格子：{name} @ ({tx},{ty}) 点击无反应，跳过改试下一个')
        return 'failed'

    def _collect_gridwalk_loot(self):
        """兜底领取：确认弹窗取消后清理本层剩余宝箱与渡鸦，按轮数上限收敛。"""
        sleep(GRIDWALK_LOOT_SETTLE_SECONDS)
        logger.info('走格子：开始领取本层地图上的宝箱与渡鸦')
        collected = 0
        blacklist = []
        for _ in range(GRIDWALK_LOOT_ROUNDS):
            step = self._gridwalk_loot_step(blacklist)
            if step == 'none':
                logger.info(f'走格子：地图上已无可领取物，本层共领取 {collected} 个')
                return
            if step == 'collected':
                collected += 1
        logger.warning('走格子：达到单层领取轮数上限，剩余领取物将随确认弹窗放弃')

    def _wait_gridwalk_loot_collected(self, tx, ty) -> bool:
        """等待领取物从地图消失。奖励弹窗逐个关完并等画面回到地图后重新
        判定，避免把上次领取的延迟弹窗误判成本次已领取。"""
        deadline = monotonic() + GRIDWALK_LOOT_WAIT_SECONDS
        while monotonic() < deadline:
            self.screenshot()
            if self.appear(self.I_UI_REWARD):
                self._dismiss_gridwalk_reward()
                self.device.click_record_clear()
                sleep(GRIDWALK_LOOT_SETTLE_SECONDS)
                continue
            if self.appear(GameUiAssets.I_ACTIVITY_GENERAL_CLOSE_RED):
                self.click(GameUiAssets.I_ACTIVITY_GENERAL_CLOSE_RED, interval=0.8)
                self.device.click_record_clear()
                sleep(GRIDWALK_LOOT_SETTLE_SECONDS)
                continue
            if self._gridwalk_confirm_appear() or self.appear(self.I_GW_BATTLE_FIRE):
                # 领取途中触发确认弹窗或战斗事件，交回主循环处理
                return True
            if not any(abs(sx - tx) < 15 and abs(sy - ty) < 15
                       for sx, sy, _, _ in self._gridwalk_loot_positions()):
                return True
            sleep(0.2)
        return False

    def _handle_gridwalk_confirm(self):
        """处理走格子确认弹窗，并在确认后衔接处理可能出现的附属奖励页面。"""
        deadline = monotonic() + GRIDWALK_CONFIRM_TIMEOUT_SECONDS
        reward_deadline = None
        confirmed = False
        first_frame = True
        while monotonic() < deadline:
            if not first_frame:
                self.screenshot()
            first_frame = False

            if self.appear(self.I_UI_REWARD):
                self._dismiss_gridwalk_reward()
                self.device.click_record_clear()
                return
            if self._gridwalk_confirm_appear():
                if (not confirmed
                        and not self._gridwalk_loot_done
                        and self._gridwalk_loot_blocked
                        and self.appear(self.I_GW_CANCEL)):
                    # 仅当地图上还有点不动的领取物时才取消兜底；弹窗本层无
                    # 剩余领取物时也会弹出，直接确认进下一层
                    self._gridwalk_loot_done = True
                    self._cancel_gridwalk_confirm()
                    self._collect_gridwalk_loot()
                    self.device.click_record_clear()
                    return
                if self._click_gridwalk_confirm():
                    confirmed = True
                    self._gridwalk_loot_done = False
                    self._gridwalk_map_blacklist = []
                    self._gridwalk_loot_blocked = False
                    reward_deadline = None
                sleep(0.2)
                continue
            if not confirmed:
                return
            if self.appear(self.I_GW_BATTLE_FIRE) or self.is_in_battle(False):
                self.device.click_record_clear()
                return
            if reward_deadline is None:
                reward_deadline = monotonic() + GRIDWALK_CONFIRM_REWARD_WAIT_SECONDS
            elif monotonic() >= reward_deadline:
                logger.info('走格子：确认弹窗已处理，未检测到附属奖励页，继续循环')
                self.device.click_record_clear()
                return
            sleep(0.2)
        raise GameStuckError('走格子：确认弹窗未关闭')

    def _resolve_action(self, action, context):
        if (self.current_action_type == 'gridwalk'
                and action in (BattleAction.EXIT_WIN, BattleAction.EXIT_LOSE)
                and context.last_page in (pages.page_battle_result, pages.page_reward)):
            self._gridwalk_battle_settled = True
            # 战斗后本层可能仍有领取物，允许再次取消弹窗清理一轮
            self._gridwalk_loot_done = False
            self._gridwalk_map_blacklist = []
            self._gridwalk_loot_blocked = False
        return super()._resolve_action(action, context)

    def _read_gridwalk_tickets(self):
        """首帧失败后在有效页面补读两帧，页面变化时交回主循环等待。"""
        for frame in range(3):
            if frame:
                self.screenshot()
            if self._gridwalk_confirm_appear() or self.appear(self.I_UI_REWARD):
                return None, None
            if self.appear(self.I_GW_BATTLE_FIRE):
                page = self.I_GW_BATTLE_FIRE
            elif self.appear(GameUiAssets.I_PAGE_CHECK_GRIDWALK):
                page = GameUiAssets.I_PAGE_CHECK_GRIDWALK
            else:
                return None, None
            tickets = self.O_PASS_TICKET.ocr_digit(self.device.image)
            if tickets > 0:
                return page, tickets
        logger.warning('走格子：首帧及追加两帧均未读到正数门票，门票检测失败，停止下一次行动')
        return page, 0

    def _enter_gridwalk_battle(self) -> bool:
        self._sync_activity_team_lock('gridwalk', self.I_UNLOCK_BATTLE, self.I_GW_BATTLE_FIRE)
        deadline = monotonic() + 20
        while monotonic() < deadline:
            self.screenshot()
            if self.is_in_battle(False):
                return True
            # 战斗事件浮窗自身带红叉，不能用通用红叉判断门票不足。
            if self._click_gridwalk_confirm():
                continue
            if self.appear(self.I_GW_BATTLE_FIRE):
                page, tickets = self._read_gridwalk_tickets()
                if page is not self.I_GW_BATTLE_FIRE:
                    continue
                if tickets == 0:
                    return False
                self.appear_then_click(self.I_GW_BATTLE_FIRE, interval=1)
            sleep(0.2)
        raise GameStuckError('走格子：未能确认进入战斗')
