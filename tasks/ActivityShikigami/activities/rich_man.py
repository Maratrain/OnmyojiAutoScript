"""大富翁独有棋盘流程。"""

import random
import time

from module.exception import GameStuckError
from module.logger import logger
from tasks.ActivityShikigami.base_act import ActivityResourceNotEnough
import tasks.ActivityShikigami.page as pages


RICHMAN_ENTRY_SETTLE_SECONDS = 1.0


class RichManAct:
    def setup_rich_man_pages(self):
        page_act = self.navigator.resolve_page(pages.page_act)
        page_board = self.navigator.resolve_page(pages.page_rich_man)

        def enter_board(task) -> bool:
            logger.info(f'等待 {RICHMAN_ENTRY_SETTLE_SECONDS:.1f} 秒处理大富翁弹窗')
            time.sleep(RICHMAN_ENTRY_SETTLE_SECONDS)
            if not pages.handle_activity_overlay(task):
                return False
            task.screenshot()
            return task.appear_then_click(task.I_RM_TO_BATTLE_MAIN, interval=0)

        page_act.connect(page_board, enter_board, key='activity->rich_man')

    def run_rich_man(self):
        logger.hr('开始活动: 大富翁', 1)
        self.setup_rich_man_pages()
        self.switch_soul_for_from_courtyard('rich_man')
        self.goto_page(pages.page_rich_man)
        common_loadout_required = True
        self._boss_pending = False
        self._boss_wait_exp_reset = False
        self._boss_max_level = False
        self._last_rich_man_throw_count = None

        try:
            while True:
                self.screenshot()
                if self.ui_reward_appear_click():
                    continue
                if self.appear_then_click(self.I_UI_CONFIRM, interval=2):
                    continue

                if not self.appear(self.I_RM_THROW):
                    time.sleep(0.3)
                    continue
                if self._sync_rich_man_team_lock():
                    continue

                if self._boss_should_enter():
                    self._run_rich_man_boss_fight(switch_loadout=common_loadout_required)
                    self._wait_for_stable_throw_before_next_round()
                    common_loadout_required = False
                    self._boss_pending = False
                    self._boss_wait_exp_reset = True
                    continue

                # 全局时间与随机休眠都只在真正开始下一次掷骰子前生效。
                if not self.prepare_next_action('rich_man'):
                    return

                raw_dice_count = self.O_CINQUE_COUNT.ocr_digit(self.device.image)
                dice_count = self._normalize_rich_man_dice_count(raw_dice_count)
                logger.info(f'[大富翁] 掷骰前剩余骰子: {dice_count}')

                logger.hr('投掷门票', 3)
                self.device.stuck_record_clear()
                self.device.stuck_record_add('BATTLE_STATUS_S')
                mode = self._throw_until_dice_count_changes(dice_count)
                self.record_action('rich_man')
                if mode == 'throw':
                    self._run_throw_task()
                elif mode == 'rob':
                    self._run_rob_task()
                elif mode == 'fight':
                    self._run_rich_man_fight(switch_loadout=common_loadout_required)
                    common_loadout_required = False
                if mode is not None:
                    self._wait_for_stable_throw_before_next_round()
        except ActivityResourceNotEnough:
            logger.info('[大富翁] 骰子已耗尽')

    def _normalize_rich_man_dice_count(self, raw_count: int) -> int:
        """结合上一次成功投掷前的数量，修正本轮为零的 OCR 结果。"""
        if raw_count > 0:
            return raw_count

        previous_count = self._last_rich_man_throw_count
        if previous_count is None:
            logger.info('[大富翁] 进入时骰子为 0, 停止投掷')
            raise ActivityResourceNotEnough
        if previous_count <= 1:
            logger.info(
                f'[大富翁] 上次投掷前骰子数为 {previous_count}，当前为 0，骰子已耗尽'
            )
            raise ActivityResourceNotEnough

        corrected_count = previous_count - 1
        logger.warning(
            f'[大富翁] 上次投掷前骰子数为 {previous_count}，本次 OCR 识别为 0，'
            f'修正当前数量为 {corrected_count}'
        )
        return corrected_count

    def _read_level_experience(self) -> tuple[int, int] | None:
        current, _, total = self.O_LEVEL_EXPERIENCE.ocr_digit_counter(self.device.image)
        if total <= 0:
            logger.warning(f'[大富翁] 等级经验 OCR 异常: {current}/{total}')
            return None
        logger.info(f'[大富翁] 等级经验: {current}/{total}')
        return current, total

    def _boss_level_is_max(self) -> bool:
        if self._boss_max_level:
            return True
        current, _, total = self.O_LEVEL.ocr_digit_counter(self.device.image)
        logger.info(f'[大富翁] 等级: {current}/{total}')
        if current == 10 and total == 10:
            logger.info('[大富翁] 已达最高等级, 取消后续首领挑战')
            self._boss_max_level = True
            self._boss_pending = False
            self._boss_wait_exp_reset = False
            return True
        return False

    def _confirm_boss_experience_overflow(self) -> bool:
        first = self._read_level_experience()
        if first is None or first[0] <= first[1]:
            return False
        time.sleep(0.3)
        self.screenshot()
        second = self._read_level_experience()
        if second != first:
            logger.warning(f'[大富翁] 首领经验二次确认不一致: {first} -> {second}')
            return False
        logger.info(f'[大富翁] 首领挑战待触发, 经验 {first[0]}/{first[1]}')
        return True

    def _boss_anchor_appear(self) -> bool:
        return self.appear(self.I_RM_FITGHT_ANCHOR)

    def _boss_should_enter(self) -> bool:
        if self._boss_level_is_max():
            return False
        if self._boss_wait_exp_reset:
            experience = self._read_level_experience()
            if experience is not None and experience[0] <= experience[1]:
                logger.info('[大富翁] 首领经验已重置')
                self._boss_wait_exp_reset = False
            return False
        if not self._boss_pending:
            self._boss_pending = self._confirm_boss_experience_overflow()
        if not self._boss_pending:
            return False
        if self._boss_anchor_appear():
            logger.info(f'[大富翁] 找到首领锚点 {self.I_RM_FITGHT_ANCHOR.roi_front}')
            return True
        logger.info('[大富翁] 首领待挑战, 锚点不在搜索范围内或不可见')
        return False

    def _throw_until_dice_count_changes(
            self, previous_count: int
    ) -> str | None:
        """点击投掷直到数字变化，再限时识别投掷后的三种分支。"""
        attempt = 0
        while True:
            self.screenshot()
            if self.appear(self.I_CINQUE_NOT_ENOUGH):
                logger.warning('[大富翁] 出现骰子不足提示')
                self.click(self.C_RM_RANDOM_CLOSE_SAFE_MAIN, interval=1)
                self.device.click_record_clear()
                raise ActivityResourceNotEnough

            current_count = self.O_CINQUE_COUNT.ocr_digit(self.device.image)
            if current_count != previous_count:
                logger.info(
                    f'[大富翁] 骰子数已变化: '
                    f'{previous_count} -> {current_count}，投掷成功'
                )
                self._last_rich_man_throw_count = previous_count
                self.device.click_record_clear()
                mode_timeout = 8.0
                logger.info(
                    f'[大富翁] 等待投掷后模式，最多 {mode_timeout:.2f} 秒'
                )
                return self._wait_for_mode_after_throw(
                    timeout=mode_timeout
                )

            if self.appear_then_click(self.I_RM_THROW, interval=2):
                attempt += 1
                logger.info(
                    f'[大富翁] 骰子数仍为 {previous_count}，'
                    f'点击投掷: 第 {attempt} 次'
                )
            time.sleep(0.3)

    def _detect_richman_mode(self) -> str | None:
        if self.appear(self.I_RM_MODE_THROW):
            return 'throw'
        if self.appear(self.I_RM_MODE_ROB):
            return 'rob'
        if self.appear(self.I_RM_MODE_FIGHT):
            return 'fight'
        return None

    def _wait_for_mode_after_throw(self, timeout: float) -> str | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.screenshot()
            mode = self._detect_richman_mode()
            if mode is not None:
                logger.info(f'[大富翁] 掷骰后识别到模式: {mode}')
                return mode
            time.sleep(0.2)
        logger.info(
            f'[大富翁] {timeout:.1f} 秒内未识别到投掷后模式，'
            '可能已进入奖励格，继续下一轮投掷'
        )
        return None

    def _run_throw_task(self):
        logger.hr('大富翁掷骰任务', 3)
        deadline = time.monotonic() + 20.0
        attempt = 0
        while True:
            if time.monotonic() >= deadline:
                raise GameStuckError('[大富翁] 掷骰模式 20 秒超时')
            self.screenshot()
            if self.appear(self.I_RM_THROW):
                logger.info(f'[大富翁] 掷骰任务完成, 共 {attempt} 次尝试')
                return
            if self.appear(self.I_RM_MODE_THROW) and \
                    self.appear_then_click(self.I_RM_THROW_FIGHT, interval=1):
                attempt += 1
                continue
            if self.ui_reward_appear_click():
                continue
            if self.appear_then_click(self.I_UI_CONFIRM, interval=1) or \
                    self.appear_then_click(self.I_UI_CONFIRM_SAMLL, interval=1):
                continue
            time.sleep(0.5)

    def _run_rob_task(self):
        logger.hr('大富翁抢占任务', 3)
        choices = [
            self.C_RM_ROB_CHOICE_1,
            self.C_RM_ROB_CHOICE_2,
            self.C_RM_ROB_CHOICE_3,
            self.C_RM_ROB_CHOICE_4,
        ]
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            choice = random.choice(choices)
            logger.info(
                f'[大富翁] 抢占选择: {choice.name}, '
                f'第 {attempt}/{max_attempts} 次尝试'
            )
            self.click(choice)

            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                self.screenshot()
                if self.appear(self.I_RM_THROW):
                    logger.info(
                        f'[大富翁] 抢占任务完成: '
                        f'第 {attempt}/{max_attempts} 次尝试'
                    )
                    return
                time.sleep(0.3)

            self.screenshot()
            if self.appear(self.I_RM_MODE_ROB):
                if attempt < max_attempts:
                    logger.warning(
                        '[大富翁] 抢占选择超时，仍处于抢占模式，'
                        f'重试第 {attempt + 1}/{max_attempts} 次'
                    )
                    continue
                raise GameStuckError(
                    '[大富翁] 抢占模式在 3 次尝试后仍未结束'
                )

            raise GameStuckError(
                '[大富翁] 抢占模式超时，未返回投掷主页'
            )

    def _run_rich_man_fight(self, switch_loadout: bool):
        logger.hr('大富翁战斗任务', 3)
        source = self.battle_config('rich_man')
        battle = source.model_copy(update={
            'preset_enable': source.preset_enable and switch_loadout,
            'continuous_battle': False,
            'max_continuous': 0,
        })
        self._click_rich_man_challenge(self.I_RM_MODE_FIGHT, mode='normal')
        self.run_general_battle(
            battle,
            battle_key=f'rich_man_fight_{self.action_count["rich_man"]}',
            exit_matcher=self.I_RM_THROW,
        )

    def _run_rich_man_boss_fight(self, switch_loadout: bool):
        logger.hr('大富翁首领战斗任务', 3)
        self._enter_boss_fight_by_anchor()
        source = self.battle_config('rich_man')
        battle = source.model_copy(update={
            'preset_enable': source.preset_enable and switch_loadout,
            'continuous_battle': False,
            'max_continuous': 0,
        })
        self._click_rich_man_challenge(self.I_RM_MODE_FIGHT_BOSS, mode='boss')
        self.run_general_battle(
            battle,
            battle_key=f'rich_man_boss_{time.monotonic_ns()}',
            exit_matcher=self.I_RM_THROW,
        )
        self._close_boss_level_up()

    def _close_boss_level_up(self):
        level_up_seen = False
        while True:
            self.screenshot()
            if self.appear(self.I_LEVEL_UP):
                level_up_seen = True
                self.click(self.C_RM_RANDOM_CLOSE_SAFE, interval=1)
                continue
            if level_up_seen:
                return
            time.sleep(0.3)

    def _enter_boss_fight_by_anchor(self):
        for attempt in range(1, 3):
            self.screenshot()
            if self.appear(self.I_RM_MODE_FIGHT_BOSS):
                return
            if not self._boss_anchor_appear():
                time.sleep(0.3)
                continue
            x, y, width, height = self.I_RM_FITGHT_ANCHOR.roi_front
            click_x = max(0, min(1279, x + width // 2))
            click_y = max(0, min(719, y + height // 2 - 70))
            self.device.click(x=click_x, y=click_y, control_name='rm_boss_fight_dynamic_enter')
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                self.screenshot()
                if self.appear(self.I_RM_MODE_FIGHT_BOSS):
                    return
                time.sleep(0.3)
        raise GameStuckError('[大富翁] 首领入口两次动态点击后进入失败')

    def _click_rich_man_challenge(self, challenge_button, mode: str):
        self.screenshot()
        if self.appear_then_click(challenge_button):
            logger.info(f'[大富翁] 点击 {mode} 战斗挑战')
        else:
            logger.warning(f'[大富翁] 未找到 {mode} 战斗挑战按钮')

    def _sync_rich_man_team_lock(self) -> bool:
        conf = self.battle_config('rich_man')
        return self.ui_click_until_appear(self.I_RM_MAIN_UNLOCK,
                   page_check=self.I_RM_THROW,
                   expected_present=not conf.lock_team_enable)

    def _wait_for_stable_throw_before_next_round(self):
        """连续确认投掷键稳定出现，并随机停顿后才允许下一轮投掷。"""
        stable_count = 0
        while True:
            self.screenshot()
            if self.appear(self.I_RM_THROW):
                stable_count += 1
                if stable_count >= 2:
                    delay = random.uniform(0.5, 1.5)
                    logger.info(
                        f'[大富翁] 投掷按钮已稳定，等待 {delay:.2f} 秒后进入下一轮'
                    )
                    time.sleep(delay)
                    return
                time.sleep(0.3)
                continue
            stable_count = 0
            if self.ui_reward_appear_click():
                continue
            if self.appear_then_click(self.I_UI_CONFIRM, interval=1) or \
                    self.appear_then_click(self.I_UI_CONFIRM_SAMLL, interval=1):
                continue
            time.sleep(0.5)
