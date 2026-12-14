# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from time import sleep

import random
from datetime import time, datetime, timedelta

from module.logger import logger
from module.exception import TaskEnd, GameStuckError, GamePageUnknownError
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
    current_score = 0
    pre_battle_win_cnt = battle_win_count
    pre_battle_lose_cnt = battle_lose_count
    is_celeb: bool = False  # 是否是名仕
    conf: Duel = None
    score_reached: bool = False  # 本次运行是否因达到目标分数而退出

    def run(self):
        current_time = datetime.now().time()
        if not (time(12, 00) <= current_time < time(23, 00)):
            self.set_next_run(task='Duel', success=True, finish=False)
            raise TaskEnd('Duel')
        self.conf = self.config.duel
        self.score_reached = False
        limit_time = self.conf.duel_config.limit_time
        self.limit_time: timedelta = timedelta(hours=limit_time.hour, minutes=limit_time.minute,
                                               seconds=limit_time.second)
        self.prepare_duel()
        while True:
            self.screenshot()
            self.check_and_get_reward()
            if not self.duel_main():
                self.goto_page(page_duel)
                continue
            if not self.can_start_duel():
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
        self.switch_all_soul()
        self.current_score = self.conf.duel_celeb_config.initial_score

    def can_start_duel(self) -> bool:
        """是否可以运行斗技"""
        # 任务执行时间超过限制时间，退出
        if datetime.now() - self.start_time >= self.limit_time:
            logger.info('[斗技] 斗技已超过限定时间')
            return False
        # 当前分数跟目标分数比较, 判断分数是否已经满足条件
        if self.get_and_update_cur_score() >= self.conf.duel_config.target_score:
            logger.info('[斗技] 斗技已达到目标分数')
            self.score_reached = True
            return False
        # 若不开启名仕战斗, 则到达名士直接退出
        if not self.conf.duel_celeb_config.celeb_battle and self.is_celeb:
            logger.info('当前已是名仕')
            return False
        # 练习
        if self.appear(self.I_BATTLE_WITH_TRAIN) or self.appear(self.I_BATTLE_WITH_TRAIN2):
            return False
        # 荣誉满了，退出
        if self.conf.duel_config.honor_full_exit and self.check_honor():
            logger.info('[斗技] 荣誉已满')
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
        start_time = datetime.now()
        armed = False
        while not self.is_in_battle_prepare():
            self.screenshot()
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

    def battle_prepare(self):
        """选式神准备斗技阶段"""
        logger.hr('斗技准备阶段')
        not_in_prepare_cnt, max_retry = 0, 3
        while True:
            if not_in_prepare_cnt >= max_retry:  # max_retry次识别不到任何阶段元素(准备,战斗,结算), 退出
                break
            self.screenshot()
            if self.is_battle_end() or self.is_in_real_battle():  # 战斗已经结束或已经开始战斗
                break
            if not self.is_in_battle_prepare():  # 一般不会出现这种情况(不在准备,战斗,结束界面), 但是处理一下
                not_in_prepare_cnt += 1
                sleep(random.uniform(1.2, 2.4))
                continue
            not_in_prepare_cnt = 0
            # 再次检查是否是名仕(若斗技主界面识别名仕失效的话)
            if self.appear_then_click(self.I_BAN, interval=1.2):
                self.is_celeb = True
                continue
            # 名仕不开启自动上阵, 根据最后一个式神的名字是否改变来检查自己式神是否被ban
            if not self.appear(self.I_D_CHECK_BAN, interval=0.8) and self.is_celeb:
                ocr_name = self.O_D_BAN_NAME.ocr(self.device.image)
                shikigami_banned = ocr_name != '' and not any(
                    char in ocr_name for char in self.conf.duel_celeb_config.ban_name)
                logger.info(f'检查己方式神是否被禁用:{shikigami_banned}')
                if shikigami_banned:
                    self.duel_exit_battle()
                    continue
                self.click(self.C_DUEL_CLICK_5, interval=random.uniform(0.7, 1.4))
                sleep(random.uniform(1.5, 3))  # 降低点击频率和ocr识别频率
                continue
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

    def check_honor(self) -> bool:
        """检查荣誉是否满了"""
        if not self.appear(self.I_DUEL_HONOR):
            return False
        roi_x = self.I_DUEL_HONOR.roi_front[0] + self.I_DUEL_HONOR.roi_front[2]
        roi_y = self.I_DUEL_HONOR.roi_front[1]
        roi_w = 110
        roi_h = self.I_DUEL_HONOR.roi_front[3]
        self.O_D_HONOR.roi = [roi_x, roi_y, roi_w, roi_h]
        current, remain, total = self.O_D_HONOR.ocr(self.device.image)
        return current == total and remain == 0

    def get_and_update_cur_score(self, skip_screenshot: bool = True) -> int:
        """
        获取并更新当前斗技分数, 要求处于斗技主界面, 同时更新名仕状态
        :param skip_screenshot: 是否跳过截图
        :return: 当前斗技分数
        """
        self.maybe_screenshot(skip_screenshot)
        score = self.current_score
        self.is_celeb = False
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

    def switch_all_soul(self):
        """在斗技式神备选界面一键切换所有御魂"""
        if not self.conf.duel_config.switch_all_soul:
            return
        click_count = 0  # 计数
        while 1:
            self.screenshot()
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

