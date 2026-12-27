# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from time import monotonic, sleep

import random
from datetime import time, datetime, timedelta

from module.logger import logger
from module.exception import TaskEnd, GameStuckError, GamePageUnknownError
from module.base.protect import random_sleep
from module.base.timer import Timer

from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.SwitchOnmyoji.switch_onmyoji import SwitchOnmyoji
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_duel, page_onmyodo, random_click
from tasks.Duel.config import Duel
from tasks.Duel.assets import DuelAssets
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.page import page_main, page_shikigami_records

""" 斗技 """


class ScriptTask(GameUi, GeneralBattle, SwitchSoul, DuelAssets, SwitchOnmyoji):
    # TODO: 斗技适配页面模块

    battle_win_count = 0
    battle_lose_count = 0
    # 名士分段视为普通斗技分数 > 3000；3001 仅作比较下界，不代表实测分数
    CELEB_SCORE_LOWER_BOUND = 3001
    current_score = 0
    current_celeb_star = 0
    current_normal_honor = 0
    current_normal_honor_total = 0
    current_celeb_honor = 0
    current_celeb_honor_total = 0
    pre_battle_win_cnt = battle_win_count
    pre_battle_lose_cnt = battle_lose_count
    is_celeb: bool = False  # 是否是名仕
    practice_mode: bool = False  # 当前一局是否使用练习模式测试
    conf: Duel = None
    score_reached: bool = False  # 本次运行是否因达到目标分数而退出

    def run(self):
        self.conf = self.config.duel
        current_time = datetime.now().time()
        if not self.conf.duel_celeb_config.practice_test and not (
                time(12, 00) <= current_time < time(23, 00)):
            self.set_next_run(task='Duel', success=True, finish=False)
            raise TaskEnd('Duel')
        self.score_reached = False
        limit_time = self.conf.duel_config.limit_time
        self.limit_time: timedelta = timedelta(hours=limit_time.hour, minutes=limit_time.minute,
                                               seconds=limit_time.second)
        self.prepare_duel()
        while True:
            self.screenshot()
            if self.dismiss_duel_main_useless_message():
                continue
            self.check_and_get_reward()
            if not self.duel_main():
                self.goto_page(page_duel)
                continue
            if not self.can_start_duel():
                break
            if self.conf.duel_config.random_sleep:
                random_sleep(probability=0.2)
                if datetime.now() - self.start_time >= self.limit_time:
                    logger.info('[斗技] 随机休息后已超过限定时间')
                    break
            self.start_duel()
        logger.info('[斗技] 斗技结束')
        self.goto_page(page_main)
        if self.score_reached and self.conf.duel_config.score_next_week:
            self.set_next_run_score_next_week()
        else:
            self.set_next_run(task='Duel', success=True, finish=True)
        raise TaskEnd('Duel')

    def set_next_run_score_next_week(self):
        """达到目标分数后，把下次运行安排到下周配置的星期与时刻（精确时间，不叠加浮动/服务器刷新）"""
        cfg = self.conf.duel_config
        finished_at = datetime.now().replace(microsecond=0)
        # 以「下周的星期一」为锚点，保证无论今天星期几，结果都落在下个自然周
        next_monday = finished_at.date() + timedelta(days=7 - finished_at.weekday())
        target_date = next_monday + timedelta(days=cfg.score_next_week_day.to_index())
        target = datetime.combine(target_date, cfg.score_next_week_time)
        self.set_next_run(task='Duel', server=False, target=target)
        logger.info(f'[斗技] 已达到目标分数, 下次运行安排到 {target}')

    def prepare_duel(self):
        """斗技准备工作(切换御魂or阴阳师...), 最后回到斗技主界面"""
        self.goto_page(page_main)
        self.switch_soul()
        if self.conf.duel_config.switch_enabled:
            self.goto_page(page_onmyodo)
            self.switch_onmyoji(self.conf.duel_config.switch_onmyoji)
        self.goto_page(page_duel)
        self.screenshot()
        self.dismiss_duel_main_useless_message()
        self.switch_all_soul()
        self.current_score = self.conf.duel_celeb_config.initial_score
        self.current_celeb_star = 0
        self.current_normal_honor = 0
        self.current_normal_honor_total = 0
        self.current_celeb_honor = 0
        self.current_celeb_honor_total = 0

    def can_start_duel(self) -> bool:
        """是否可以运行斗技"""
        # 任务执行时间超过限制时间，退出
        if datetime.now() - self.start_time >= self.limit_time:
            logger.info('[斗技] 斗技已超过限定时间')
            return False
        # 更新当前分数与名士状态（名士段位由 O_D_CELEB 文本判定，并提取星数）
        self.get_and_update_cur_score()
        # 练习入口：practice_test 开启时进入练习 Ban 模式，否则退出
        practice_available = self.appear(self.I_BATTLE_WITH_TRAIN) or \
            self.appear(self.I_BATTLE_WITH_TRAIN2)
        if self.conf.duel_celeb_config.practice_test:
            if not practice_available:
                self.practice_mode = False
                logger.info('[斗技] 练习模式测试已开启，但未检测到练习入口')
                return False
            self.practice_mode = True
            logger.info('[斗技] 检测到练习入口，进入 Ban 模式测试')
        else:
            self.practice_mode = False
            if practice_available:
                return False

        if self.is_celeb:
            if not self.conf.duel_celeb_config.celeb_battle:
                logger.info('[斗技] 当前已是名士，且未开启名士战斗')
                self.score_reached = True
                return False
            if self.conf.duel_config.honor_full_exit:
                self.update_celeb_honors()
                if self.is_celeb_honor_full():
                    logger.info('[斗技] 普通荣誉与名士荣誉均已满')
                    self.score_reached = True
                    return False
            target_star = self.conf.duel_celeb_config.celeb_star
            if target_star > 0 and self.current_celeb_star >= target_star:
                logger.info(f'[斗技] 名士星数达到目标: {self.current_celeb_star}/{target_star}')
                self.score_reached = True
                return False
            return True

        if self.conf.duel_config.honor_full_exit and self.check_honor():
            logger.info('[斗技] 荣誉已满')
            self.score_reached = True
            return False
        # 普通斗技目标分数最大按 3000 计算
        configured_target = self.conf.duel_config.target_score
        target_score = min(configured_target, 3000)
        if configured_target > 3000:
            logger.info(f'[斗技] 目标分数 {configured_target} 按 3000 计算')
        if self.current_score >= target_score:
            logger.info('[斗技] 斗技已达到目标分数')
            self.score_reached = True
            return False
        return True

    def start_duel(self):
        """进行一次斗技"""
        logger.hr('[斗技] 斗技战斗', 2)
        self.current_count += 1
        self.enter_battle()
        self.battle_prepare()
        battle_ret = self.wait_battle()
        if battle_ret:
            self.pre_battle_win_cnt = self.battle_win_count
            self.battle_win_count += 1
        else:
            self.pre_battle_lose_cnt = self.battle_lose_count
            self.battle_lose_count += 1
        task_run_time_seconds = timedelta(seconds=int((datetime.now() - self.start_time).total_seconds()))
        logger.info(f'战斗结果: {battle_ret}')
        logger.info(f'战斗次数:{self.current_count} | 胜利:{self.battle_win_count} 失败:{self.battle_lose_count}')
        logger.info(f'战斗时间: {task_run_time_seconds} / {self.limit_time}')
        self.goto_page(page_duel)

    def enter_battle(self):
        """点击开始战斗(一直到出现战斗准备界面)"""
        logger.hr('斗技匹配中')
        if self.practice_mode:
            self.enter_practice_ban_mode()
        start_time = datetime.now()
        armed = False
        waiting_started_at = None
        matchmaking_timeout = float(self.conf.duel_config.matchmaking_timeout_seconds)
        while not self.is_in_battle_prepare():
            # 排队和匹配成功后的加载都可能超过全局 60 秒卡死限制
            self.device.stuck_record_clear()
            self.screenshot()
            # 匹配超时取消：仅按超时窗口有界检查，避免匹配等待期间卡死
            if self.appear(self.I_EXIT_WAITING):
                now = monotonic()
                if waiting_started_at is None:
                    waiting_started_at = now
                    logger.info(f'[斗技] 等待对手匹配，超时限制 {matchmaking_timeout:.0f}s')
                if now - waiting_started_at < matchmaking_timeout:
                    sleep(0.5)
                    continue
                # 超时点重新截图，避免刚好匹配成功时仍按旧帧点击取消
                self.device.stuck_record_clear()
                self.screenshot()
                if not self.appear(self.I_EXIT_WAITING):
                    logger.info('[斗技] 匹配在取消前已完成，中止取消')
                    waiting_started_at = None
                    continue
                if not self.appear_then_click(self.I_EXIT_WAITING, interval=0):
                    self.device.stuck_record_clear()
                    self.screenshot()
                    if self.is_in_battle_prepare(skip_screenshot=True) or \
                            not self.appear(self.I_EXIT_WAITING):
                        waiting_started_at = None
                    continue
                sleep(0.5)
                self.device.stuck_record_clear()
                self.screenshot()
                if self.is_in_battle_prepare(skip_screenshot=True):
                    return
                if self.appear(self.I_EXIT_WAITING):
                    logger.warning('[斗技] 取消匹配未完成，重试')
                    continue
                if not (self.appear(self.I_D_BATTLE) or self.appear(self.I_D_BATTLE2)
                        or self.appear(self.I_D_BATTLE_PROTECT)):
                    waiting_started_at = None
                    continue
                logger.warning(f'[斗技] 匹配超时（>{matchmaking_timeout:.0f}s），已取消并重试')
                waiting_started_at = None
                sleep(0.5)
                continue
            if waiting_started_at is not None:
                logger.info('[斗技] 匹配等待标志自然消失，匹配成功')
                waiting_started_at = None
            # 匹配秒进、战斗秒结算时页面会直接停在胜利页：本循环不认识这些页面，
            # 继续空转只会拖到卡住检测，交还 battle_prepare/wait_battle 处理
            # （wait_battle 会点屏幕继续并结算胜负）
            if self.is_battle_end() or self.is_in_real_battle(is_screenshot=False):
                break
            if datetime.now() - start_time > timedelta(seconds=300):
                logger.error('斗技匹配超过 5 分钟，自动退出')
                raise GameStuckError('斗技匹配超时（>300 s）')
            # 战斗按钮
            clicked_battle = self.ui_click_until_disappear(self.I_D_BATTLE, interval=1.2)
            clicked_battle2 = self.ui_click_until_disappear(self.I_D_BATTLE2, interval=1.2)
            # 战斗带保护的按钮
            clicked_protect = self.ui_click_until_disappear(self.I_D_BATTLE_PROTECT, interval=1.2)
            if (clicked_battle or clicked_battle2 or clicked_protect) and not armed:
                # 点过战斗按钮后进入匹配动画，期间可能长时间无点击，
                # 挂上准备页的 300 秒长窗口，避免 60 秒默认窗口误报卡死
                self.reset_device('PREPARE_BEFORE_BATTLE')
                armed = True

    def enter_practice_ban_mode(self):
        """从练习入口选择 Ban 模式，随后复用正式斗技准备流程"""
        self.screenshot()
        entered = self.appear_then_click(self.I_BATTLE_WITH_TRAIN, interval=1.2) or \
            self.appear_then_click(self.I_BATTLE_WITH_TRAIN2, interval=1.2)
        if not entered:
            logger.warning('[斗技] 练习入口在点击前消失')
            return
        logger.info('[斗技] 进入练习模式，等待模式选择')
        sleep(2)
        self.screenshot()
        self.click(self.C_SELECT_BAN, interval=1.2)
        self.is_celeb = True
        logger.info('[斗技] 已选择练习 Ban 模式')
        sleep(2)

    def duel_position_rules(self, position: int):
        """返回 1～5 号位置对应的点击和 OCR 规则"""
        click_rules = (
            self.C_DUEL_CLICK_1,
            self.C_DUEL_CLICK_2,
            self.C_DUEL_CLICK_3,
            self.C_DUEL_CLICK_4,
            self.C_DUEL_CLICK_5,
        )
        ocr_rules = (
            self.O_D_NAME_1,
            self.O_D_NAME_2,
            self.O_D_NAME_3,
            self.O_D_NAME_4,
            self.O_D_NAME_5,
        )
        return click_rules[position - 1], ocr_rules[position - 1]

    @staticmethod
    def _normalize_ocr_text(value) -> str:
        """统一 OCR 比较文本，忽略空白字符"""
        if value is None:
            return ''
        return ''.join(str(value).split())

    @classmethod
    def _fuzzy_text_match(cls, expected, current) -> tuple[bool, float, float]:
        """Duel 内部 OCR 编辑距离兜底，不依赖公共 RuleOcr 接口"""
        expected = cls._normalize_ocr_text(expected)
        current = cls._normalize_ocr_text(current)
        threshold = 0.75 if len(expected) <= 2 else 0.65
        if not expected or not current:
            return False, 0.0, threshold
        if expected == current:
            return True, 1.0, threshold
        # 仅保留较短字符串长度的一行动态规划状态
        if len(expected) < len(current):
            expected, current = current, expected
        previous = list(range(len(current) + 1))
        for expected_index, expected_char in enumerate(expected, start=1):
            row = [expected_index]
            for current_index, current_char in enumerate(current, start=1):
                row.append(min(
                    row[current_index - 1] + 1,
                    previous[current_index] + 1,
                    previous[current_index - 1] + (expected_char != current_char),
                ))
            previous = row
        similarity = 1.0 - previous[-1] / max(len(expected), len(current))
        return similarity >= threshold, similarity, threshold

    def check_duel_position_banned(self, position: int, expected_name: str) -> bool:
        """检查指定位置；空 OCR 只重试，非空结果再进行编辑距离比较"""
        click_rule, ocr_rule = self.duel_position_rules(position)
        attempt = 0
        while True:
            attempt += 1
            self.click(click_rule, interval=0.8)
            sleep(0.8)
            self.screenshot()
            current_name = self._normalize_ocr_text(ocr_rule.ocr(self.device.image))
            if not current_name:
                logger.info(f'[斗技] {position} 号位第 {attempt} 次 OCR 为空，点击后重试')
                continue
            name_matched, similarity, threshold = self._fuzzy_text_match(
                expected_name, current_name
            )
            logger.info(
                f'[斗技] {position} 号位 OCR:{current_name}，预期:{expected_name}，'
                f'相似度:{similarity:.2f}，阈值:{threshold:.2f}'
            )
            if name_matched:
                return False
            logger.warning(f'[斗技] {position} 号位为 {current_name}，与 {expected_name} 不符，判定被 Ban')
            return True

    def check_celeb_shikigami_banned(self) -> bool:
        """按配置选择单位置检查或完整阵容顺序检查"""
        celeb_cfg = self.conf.duel_celeb_config
        if celeb_cfg.full_lineup_check:
            lineup_names = [
                name.strip()
                for name in celeb_cfg.full_lineup_names.split(',')
                if name.strip()
            ]
            if len(lineup_names) != 5:
                logger.warning(f'[斗技] 完整阵容需填写 5 个式神名（英文逗号分隔），当前: {lineup_names}')
                return False
            logger.info(f'[斗技] 按上阵顺序核对完整阵容: {lineup_names}')
            for position, expected_name in enumerate(lineup_names, start=1):
                if self.check_duel_position_banned(position, expected_name):
                    return True
            logger.info('[斗技] 五个位置均与配置阵容一致')
            return False

        check_value = celeb_cfg.ban_check.strip()
        if not check_value:
            # 兼容本地旧配置 ban_name（第五手式神名）
            if celeb_cfg.ban_name.strip():
                logger.info('[斗技] 按旧配置检查第五手式神: %s', celeb_cfg.ban_name.strip())
                return self.check_duel_position_banned(5, celeb_cfg.ban_name.strip())
            logger.warning('[斗技] Ban 检查配置为空，跳过式神核对')
            return False
        parts = [part.strip() for part in check_value.split(',', maxsplit=1)]
        if len(parts) != 2 or not parts[1]:
            logger.warning(f'[斗技] Ban 检查格式错误: {check_value}，应为「序号,式神名」')
            return False
        try:
            position = int(parts[0])
        except ValueError:
            logger.warning(f'[斗技] Ban 检查位置非整数: {parts[0]}')
            return False
        if position not in range(1, 6):
            logger.warning(f'[斗技] Ban 检查位置越界: {position}，应为 1-5')
            return False
        return self.check_duel_position_banned(position, parts[1])

    def battle_prepare(self):
        """选式神准备斗技阶段"""
        logger.hr('斗技准备阶段')
        not_in_prepare_cnt, max_retry = 0, 3
        celeb_ban_checked = False
        celeb_ban_confirmed = False
        celeb_selection_ready = False
        celeb_selection_timer = Timer(30)
        while True:
            if not_in_prepare_cnt >= max_retry:  # max_retry次识别不到任何阶段元素(准备,战斗,结算), 退出
                break
            self.screenshot()
            if self.is_battle_end() or self.is_in_real_battle():  # 战斗已经结束或已经开始战斗
                break
            # 点击禁选后等待 0.1 秒并刷新截图；只有 I_BAN_ENSURE 出现才确认禁选成功
            if not celeb_ban_confirmed and self.appear_then_click(self.I_BAN, interval=1.2):
                self.is_celeb = True
                sleep(0.1)
                self.screenshot()
                if self.appear(self.I_BAN_ENSURE):
                    celeb_ban_confirmed = True
                    celeb_selection_timer.start()
                    logger.info('[斗技] 禁选已确认，等待顶部「战」字出现')
                    sleep(2)
                else:
                    logger.info('[斗技] 禁选后未出现确认标志，重试禁选')
                continue
            # 禁选确认后不再点击 I_BAN；每 2 秒刷新一次，等待顶部「战」字出现
            if celeb_ban_confirmed and not celeb_selection_ready:
                if self.appear(self.I_D_WORD_BATTLE):
                    logger.info('[斗技] 顶部「战」字出现，开始式神核对')
                    celeb_selection_ready = True
                else:
                    if celeb_selection_timer.reached():
                        logger.warning('[斗技] 禁选后 30s 未出现「战」字，退出本局')
                        self.duel_exit_battle()
                        return
                    sleep(2)
                    continue
            # 已知是名士但尚未确认禁选时，不允许提前执行式神核对
            if self.is_celeb and not celeb_ban_confirmed and not celeb_selection_ready:
                if not celeb_selection_timer.started():
                    celeb_selection_timer.start()
                if celeb_selection_timer.reached():
                    logger.warning('[斗技] 30s 内未能确认禁选，退出本局')
                    self.duel_exit_battle()
                    return
                sleep(0.5)
                continue
            if not celeb_selection_ready and not self.is_in_battle_prepare():
                not_in_prepare_cnt += 1
                sleep(random.uniform(1.2, 2.4))
                continue
            not_in_prepare_cnt = 0
            # 名士阵容核对：每场只执行一次
            if self.is_celeb and celeb_selection_ready and not celeb_ban_checked:
                celeb_ban_checked = True
                if self.check_celeb_shikigami_banned():
                    self.duel_exit_battle()
                    return
            # 点击自动上阵或准备
            if self.appear_then_click(self.I_D_AUTO_ENTRY, interval=1.2) or \
                    self.appear_then_click(self.I_D_PREPARE, interval=1.2):
                self.reset_device('PREPARE_BEFORE_BATTLE')

    def wait_battle(self) -> bool:
        """等待战斗结束, 返回战斗结果, 最后会退出到斗技主界面"""
        logger.hr('斗技等待战斗结束')
        battle_operated = False
        battle_timeout_timer = Timer(270).start()
        ret_timer = Timer(5)
        battle_timeout_cnt, max_timeout_cnt = 0, 3
        ret = None
        while True:
            self.screenshot()
            self.check_and_get_reward()
            if self.appear(self.I_CHECK_DUEL) and self.appear(self.I_D_HELP):  # 斗技主界面
                break
            if self.appear(self.I_D_WIN_SHARE,interval= 1.2): #拔得头筹
                self.click(random_click(ltrb=(True, True, False, True)), interval=1.2)
                continue
            if self.appear_then_click(self.I_UI_BACK_RED, interval=1.2):  # 关闭段位上升页面
                ret_timer.reset()
                continue
            if ret_timer.started() and ret_timer.reached():  # 兜底逻辑, 已经结算了但是还没有到斗技主界面
                self.goto_page(page_duel)
                break
            if self.is_battle_win():
                ret = True
                ret_timer.start()
                self.click(random_click(ltrb=(True, True, False, True)), interval=1.2)
                continue
            if self.is_battle_lose():
                ret = False
                ret_timer.start()
                self.click(random_click(ltrb=(True, True, False, True)), interval=1.2)
                continue
            if not ret_timer.started() and battle_timeout_cnt >= max_timeout_cnt:
                logger.warning('[斗技] 战斗超时（超过15分钟），退出')
                self.duel_exit_battle()
                continue
            if ret is None and not battle_operated:  # 进行战斗前的操作
                # 开战瞬间对手秒退时页面会直接跳到拔得头筹展示页，"自动/手动"字样同时消失；
                # 不能阻塞等待"自动"出现（会在这里零点击空转到卡住检测），改为循环内限频切换，
                # 每轮照常执行上方的展示页/胜负/超时检查
                if self.appear(self.O_BATTLE_AUTO, interval=0.8):
                    self.green_mark(self.conf.duel_config.green_enable, self.conf.duel_config.green_mark)
                    battle_operated = True
                    self.reset_device('BATTLE_STATUS_S')
                else:
                    self.ocr_appear_click(self.O_BATTLE_HAND, interval=0.8)
                continue
            if not ret_timer.started() and battle_timeout_timer.reached_and_reset():
                battle_timeout_cnt += 1
                self.reset_device('BATTLE_STATUS_S')
                logger.warning("战斗时间过长，增加等待时间")
        return ret

    def duel_exit_battle(self):
        """退出战斗(选式神界面或战斗内)，有界循环 + 兜底返回斗技主界面"""
        start_time = datetime.now()
        while 1:
            if datetime.now() - start_time > timedelta(seconds=60):
                # 兜底：长时间退不出战斗（如息屏后截图全黑、退出按钮始终不出现），
                # 零点击空转会拖到卡住检测重启游戏；导航回斗技主界面，
                # goto_page 的点击动作同时起到唤醒屏幕的作用
                logger.warning('[斗技] 退出战斗超时（>60 s），尝试返回斗技主界面')
                try:
                    self.goto_page(page_duel)
                except GamePageUnknownError:
                    logger.error('[斗技] 无法返回斗技主界面')
                    raise GameStuckError('退出战斗超时且无法返回斗技主界面')
                return
            self.screenshot()
            if self.appear(self.I_D_FAIL) or self.appear(self.I_FALSE):
                return
            if self.click_exit_ensure():
                continue
            # 选式神界面退出或战斗内退出
            if self.appear_then_click(self.I_DUEL_EXIT, interval=1) or self.appear_then_click(self.I_EXIT, interval=1):
                continue

    def read_celeb_honors(self) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
        """分别读取名士界面的普通荣誉和名士荣誉比例数"""
        default_counter = (0, 0, 0)
        normal_icon_found = self.appear(self.I_DUEL_HONOR)
        celeb_icon_found = self.appear(self.I_DUEL_CELEB_HONOR)
        if not normal_icon_found or not celeb_icon_found:
            logger.warning(f'[斗技] 荣誉图标未找到: 普通={normal_icon_found}, 名士={celeb_icon_found}')
            return default_counter, default_counter

        original_roi = list(self.O_D_CELEB_HONOR.roi)
        roi_left, roi_top, roi_width, roi_height = original_roi
        roi_right = roi_left + roi_width

        def read_after_icon(icon, right: int) -> tuple[int, int, int]:
            icon_x, _, icon_width, _ = icon.roi_front
            left = max(roi_left, icon_x + icon_width)
            right = min(roi_right, right)
            if right <= left:
                logger.warning(f'[斗技] 荣誉 OCR 范围无效: {left}-{right}')
                return default_counter
            self.O_D_CELEB_HONOR.roi = [left, roi_top, right - left, roi_height]
            return self.O_D_CELEB_HONOR.ocr(self.device.image)

        try:
            celeb_icon_x = self.I_DUEL_CELEB_HONOR.roi_front[0]
            normal_counter = read_after_icon(self.I_DUEL_HONOR, celeb_icon_x)
            celeb_counter = read_after_icon(self.I_DUEL_CELEB_HONOR, roi_right)
        finally:
            self.O_D_CELEB_HONOR.roi = original_roi

        return normal_counter, celeb_counter

    def update_celeb_honors(self) -> None:
        """刷新两组荣誉计数，并保留各自的当前值和上限"""
        normal_counter, celeb_counter = self.read_celeb_honors()
        self.current_normal_honor, _, self.current_normal_honor_total = normal_counter
        self.current_celeb_honor, _, self.current_celeb_honor_total = celeb_counter
        logger.info(
            f'[斗技] 荣誉: 普通 {self.current_normal_honor}/{self.current_normal_honor_total}，'
            f'名士 {self.current_celeb_honor}/{self.current_celeb_honor_total}'
        )

    def is_celeb_honor_full(self) -> bool:
        """普通荣誉和名士荣誉两组比例数都满时才返回 True"""
        return (
            self.current_normal_honor_total > 0
            and self.current_normal_honor >= self.current_normal_honor_total
            and self.current_celeb_honor_total > 0
            and self.current_celeb_honor >= self.current_celeb_honor_total
        )

    def check_honor(self) -> bool:
        """检查荣誉是否满了"""
        if self.is_celeb:
            self.update_celeb_honors()
            return (
                self.current_normal_honor_total > 0
                and self.current_normal_honor >= self.current_normal_honor_total
            )
        if not self.appear(self.I_DUEL_HONOR):
            return False
        roi_x = self.I_DUEL_HONOR.roi_front[0] + self.I_DUEL_HONOR.roi_front[2]
        roi_y = self.I_DUEL_HONOR.roi_front[1]
        roi_w = 110
        roi_h = self.I_DUEL_HONOR.roi_front[3]
        self.O_D_HONOR.roi = [roi_x, roi_y, roi_w, roi_h]
        current, remain, total = self.O_D_HONOR.ocr(self.device.image)
        return total > 0 and current >= total and remain == 0

    def get_and_update_cur_score(self, skip_screenshot: bool = True) -> int:
        """
        获取并更新当前斗技分数, 要求处于斗技主界面, 同时更新名仕状态
        :param skip_screenshot: 是否跳过截图
        :return: 当前斗技分数
        """
        self.maybe_screenshot(skip_screenshot)
        score = self.current_score
        self.is_celeb = False
        # 名士段位优先由 O_D_CELEB 文本判定，并提取星数
        celeb_text = self.O_D_CELEB.ocr(self.device.image).strip()
        if '名士' in celeb_text:
            self.is_celeb = True
            star_text = ''.join(char for char in celeb_text if char.isdigit())
            self.current_celeb_star = int(star_text) if star_text else 0
            logger.info(f'[斗技] 名士段位 OCR: {celeb_text}，星数: {self.current_celeb_star}')
            self.current_score = self.CELEB_SCORE_LOWER_BOUND
            return self.current_score
        if self.appear(self.I_D_CELEB_STAR) or self.appear(self.I_D_CELEB_HONOR):
            self.is_celeb = True
            if self.battle_win_count - self.pre_battle_win_cnt == 1:
                self.pre_battle_win_cnt = self.battle_win_count
                score += 100
            elif self.battle_lose_count - self.pre_battle_lose_cnt == 1:
                self.pre_battle_lose_cnt = self.battle_lose_count
                score -= 100
        else:
            score, remain, total = self.O_D_SCORE.ocr(self.device.image)
            if score > 10000:
                # 识别错误分数超过一万, 去掉最高位
                logger.warning('识别错误，分数过高')
                score = int(str(score)[1:])
        logger.info(f'当前分数: {score}')
        self.current_score = score
        return self.current_score

    def switch_soul(self):
        """从式神录界面切换御魂"""
        if self.conf.switch_soul.enable:
            self.goto_page(page_shikigami_records)
            self.run_switch_soul(self.conf.switch_soul.switch_group_team)
        if self.conf.switch_soul.enable_switch_by_name:
            self.goto_page(page_shikigami_records)
            self.run_switch_soul_by_name(self.conf.switch_soul.group_name, self.conf.switch_soul.team_name)

    def duel_main(self, screenshot=False) -> bool:
        """判断是否在斗技主界面"""
        if screenshot:
            self.screenshot()
        return self.appear(self.I_D_HELP) or self.appear(self.I_CHECK_DUEL) or \
            self.appear(self.I_D_CELEB_STAR) or self.appear(self.I_D_CELEB_HONOR)

    def dismiss_duel_main_useless_message(self) -> bool:
        """随机安全点击一次，关闭进入斗技时出现的附属消息页"""
        if not self.appear(self.I_DUEL_MAIN_UESLESS_MESSAGE):
            return False
        logger.info('[斗技] 检测到斗技入口附属消息页，关闭')
        self.click(random_click(ltrb=(True, True, False, True)))
        return True

    def switch_all_soul(self):
        """在斗技式神备选界面一键切换所有御魂"""
        if not self.conf.duel_config.switch_all_soul:
            return
        click_count = 0  # 计数
        while 1:
            self.screenshot()
            if self.dismiss_duel_main_useless_message():
                continue
            if click_count >= 3:
                break
            if self.appear(self.I_WHITE_DOG):
                self.click(random_click(ltrb=(True, False, False, False)), interval=1.5)
                continue
            if self.appear_then_click(self.I_D_TEAM, interval=1):
                continue
            if self.click_ui_confirm(interval=0.6):
                continue
            if self.appear_then_click(self.I_D_TEAM_SWTICH, interval=1):
                click_count += 1
                continue
        logger.info('御魂切换完成')
        self.ui_click(self.I_UI_BACK_YELLOW, self.I_D_TEAM)

    def check_and_get_reward(self):
        """检查并收获奖励"""
        if self.appear(self.I_REWARD) or self.appear(self.I_UI_REWARD):
            if self.click(random_click(ltrb=(True, True, False, True)), interval=0.6):
                logger.info('获得奖励')

    def is_in_battle_prepare(self, skip_screenshot=True) -> bool:
        """是否在战斗准备界面"""
        self.maybe_screenshot(skip_screenshot)
        return self.appear(self.I_D_PREPARE) or \
            self.appear(self.I_D_AUTO_ENTRY) or \
            self.appear(self.I_BAN) or \
            self.appear(self.I_D_WORD_BATTLE) or \
            self.appear(self.I_D_CHECK_BAN)

    def is_battle_win(self) -> bool:
        return self.appear(self.I_WIN) or self.appear(self.I_D_VICTORY)

    def is_battle_lose(self) -> bool:
        return self.appear(self.I_FALSE) or self.appear(self.I_D_FAIL)

    def is_battle_end(self) -> bool:
        return self.is_battle_win() or self.is_battle_lose() or \
            self.appear(self.I_REWARD) or self.appear(self.I_UI_REWARD)

    def reset_device(self, status: str):
        self.device.click_record_clear()
        self.device.stuck_record_clear()
        self.device.stuck_record_add(status)


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas3')
    d = Device(c)
    t = ScriptTask(c, d)

    t.run()

