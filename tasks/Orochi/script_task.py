# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import random
from time import sleep
from datetime import time, datetime, timedelta
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig

from tasks.Component.GeneralBattle.general_battle import BattleAction, GeneralBattle, ExitMatcher, BattleContext
from tasks.Component.GeneralInvite.general_invite import GeneralInvite
from tasks.Component.GeneralBuff.general_buff import GeneralBuff
from tasks.Component.GeneralRoom.general_room import GeneralRoom
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import any_of, page_exploration, page_main, page_reward, page_shikigami_records, page_soul_zones
from tasks.Exploration.assets import ExplorationAssets
from tasks.Orochi.assets import OrochiAssets
from tasks.Orochi.config import Orochi, UserStatus, Layer
from tasks.TrueOrochi.assets import TrueOrochiAssets
from module.logger import logger
from module.exception import TaskEnd, GameStuckError
from module.base.timer import Timer
from tasks.Orochi.page import page_orochi


class ScriptTask(GeneralBattle, GeneralInvite, GeneralBuff, GeneralRoom, GameUi, SwitchSoul, OrochiAssets, TrueOrochiAssets):

    def _orochi_battle_key(self) -> str:
        return f"orochi_{self.config.orochi.orochi_config.layer}"

    def _register_custom_pages(self) -> None:
        reward_page = self.navigator.resolve_page(page_reward)
        if reward_page is None:
            return
        reward_page.recognizer = any_of(self.I_UI_CONFIRM, self.I_GREED_GHOST, self.I_PET_PRESENT,
                                        reward_page.recognizer)

    def _exit_matcher(self) -> ExitMatcher | None:
        return any_of(self.I_GI_EMOJI_1, self.I_GI_EMOJI_2, self.I_CHECK_EXPLORATION)

    def _handle_reward(self, context: BattleContext, config: GeneralBattleConfig) -> BattleAction:
        # 无论胜利与否, 都会出现是否邀请一次队友, 区别在于, 失败的话不会出现那个勾选默认邀请的框
        if self.config.orochi.orochi_config.user_status == UserStatus.LEADER and \
            self.check_and_invite(self.config.orochi.invite_config.default_invite):
            return BattleAction.CONTINUE
        return super()._handle_reward(context, config)

    def run(self) -> bool:
        self.switch_orochi_souls()

        limit_count = self.config.orochi.orochi_config.limit_count
        limit_time = self.config.orochi.orochi_config.limit_time
        self.current_count = 0
        self.limit_count: int = limit_count
        self.limit_time: timedelta = timedelta(hours=limit_time.hour, minutes=limit_time.minute, seconds=limit_time.second)

        config: Orochi = self.config.orochi
        if not self.is_in_battle(True):
            self.goto_page(page_main)
            if config.orochi_config.soul_buff_enable:
                self.open_buff()
                self.soul(is_open=True)
                self.close_buff()

        success = True
        match config.orochi_config.user_status:
            case UserStatus.LEADER: success = self.run_leader()
            case UserStatus.MEMBER: success = self.run_member()
            case UserStatus.ALONE: self.run_alone()
            case UserStatus.WILD: success = self.run_wild()
            case _: logger.error('[御魂] 未知的用户身份')

        # 御魂结束后检测是否出现真蛇
        if config.orochi_config.check_true_orochi_enable:
            self.goto_page(page_orochi)
            self.screenshot()
            if self.appear(self.I_FIND_TS):
                logger.info('[御魂] 御魂战斗后检测到真蛇，立即调度真蛇任务')
                self.set_next_run(task='TrueOrochi', success=False, finish=False, server=False, target=datetime.now())
        self.goto_page(page_main)
        # 记得关掉
        if config.orochi_config.soul_buff_enable:
            self.open_buff()
            self.soul(is_open=False)
            self.close_buff()
        # 绘卷模式：御魂跑完后检测突破票，达到阈值时立即安排结界突破、绘卷
        self.check_scrolls()
        # 下一次运行时间
        if success:
            if config.orochi_config.custom_days_enable:
                self.set_next_run_custom_days()
            else:
                self.set_next_run('Orochi', finish=True, success=True)
        else:
            self.set_next_run('Orochi', finish=False, success=False)

        raise TaskEnd

    def set_next_run_custom_days(self) -> None:
        """启用自定义执行天数后, 把下次运行安排到最近的已选星期(精确时间, 不叠加服务器刷新)"""
        cfg = self.config.orochi.orochi_config
        # 编号 1=周一 到 7=周日, 转 weekday 索引 0-6
        selected = {day - 1 for day in cfg.custom_days_v}
        finished_at = datetime.now().replace(microsecond=0)
        offset = next((d for d in range(1, 8) if (finished_at.weekday() + d) % 7 in selected), None)
        if offset is None:
            logger.warning('[御魂] 自定义执行天数未选择任何星期, 回退默认调度')
            self.set_next_run('Orochi', finish=True, success=True)
            return
        configured_time = self.config.orochi.scheduler.server_update
        # 与 Chess 一致: 未显式配置服务器刷新时, 保留本次结束时刻的运行节奏
        run_time = (finished_at.time()
                    if configured_time == time(hour=9, minute=0, second=0)
                    else configured_time)
        target = datetime.combine(finished_at.date() + timedelta(days=offset), run_time)
        self.set_next_run(task='Orochi', server=False, target=target)
        logger.info(f'[御魂] 自定义执行天数: 下次运行安排到 {target}')

    def switch_orochi_souls(self):
        # 御魂切换方式一
        if self.config.orochi.switch_soul.enable:
            self.goto_page(page_shikigami_records)
            self.run_switch_soul(self.config.orochi.switch_soul.switch_group_team)

        # 御魂切换方式二
        if self.config.orochi.switch_soul.enable_switch_by_name:
            self.goto_page(page_shikigami_records)
            self.run_switch_soul_by_name(self.config.orochi.switch_soul.group_name,
                                         self.config.orochi.switch_soul.team_name)
        # 根据选层切换御魂
        self.orochi_switch_soul()

    def check_scrolls(self) -> None:
        """绘卷模式：御魂跑完后检测结界突破票数量，达到阈值时立即安排结界突破、绘卷任务

        检测点放在御魂跑完之后：组队时双方都能先完整跑完御魂会话，避免跑前检测导致
        一边先去打结界突破、另一边还在等邀请，两个账号的调度时间对不上。
        """
        con_scrolls = self.config.orochi.scrolls
        if not con_scrolls.scrolls_enable:
            return
        # 突破票数量显示在探索地图右上角，先导航过去识别
        self.goto_page(page_exploration)
        self.screenshot()
        cu, res, total = ExplorationAssets.O_REALM_RAID_NUMBER.ocr(self.device.image)
        logger.attr('RealmRaidTicket', cu)
        if cu < con_scrolls.scrolls_threshold:
            logger.info('[御魂] 突破票未达绘卷模式阈值，按原计划调度御魂')
            return
        logger.info('[御魂] 突破票达到绘卷模式阈值，立即安排结界突破、绘卷任务')
        next_run = datetime.now() + con_scrolls.scrolls_cd
        self.set_next_run(task='Orochi', success=False, finish=False, target=next_run)
        self.set_next_run(task='RealmRaid', success=False, finish=False, server=False, target=datetime.now())
        self.set_next_run(task='MemoryScrolls', success=False, finish=False, target=datetime.now())
        raise TaskEnd

    def check_layer(self, layer: str) -> bool:
        """
        检查挑战的层数, 并选中挑战的层
        :return:
        """
        pos = self.list_find(self.L_LAYER_LIST, layer)
        if pos:
            self.device.click(x=pos[0], y=pos[1], control_name=f'LAYER_{layer}')
            return True
        return False

    def run_leader(self):
        logger.info('[御魂] 开始队长流程')
        self.goto_page(page_orochi)
        layer = self.config.orochi.orochi_config.layer
        self.check_layer(layer)
        # https://github.com/runhey/OnmyojiAutoScript/issues/592
        self.config.orochi.general_battle_config.lock_team_enable = True
        self.check_lock(self.config.orochi.general_battle_config.lock_team_enable, self.I_OROCHI_LOCK, self.I_OROCHI_UNLOCK)
        # 创建队伍
        logger.info('[御魂] 创建队伍')
        while 1:
            self.screenshot()
            if self.appear(self.I_CHECK_TEAM):
                break
            if self.appear_then_click(self.I_FORM_TEAM, interval=1):
                continue
        # 创建房间
        self.create_room()
        self.ensure_private()
        self.create_ensure()
        # 邀请队友
        success = True
        is_first = True
        # 这个时候我已经进入房间了哦
        while 1:
            self.screenshot()
            if self.current_count >= self.limit_count:
                if self.is_in_room():
                    logger.info('[御魂] 已达挑战次数上限')
                    break
            if datetime.now() - self.start_time >= self.limit_time:
                if self.is_in_room():
                    logger.info('[御魂] 已达运行时间上限')
                    break
            # 如果没有进入房间那就不需要后面的邀请
            if not self.is_in_room():
                if self.is_room_dead():
                    logger.warning('[御魂] 御魂任务失败')
                    success = False
                    break
                continue
            # 点击挑战
            if not is_first:
                if self.run_invite(config=self.config.orochi.invite_config):
                    self.run_general_battle(
                        config=self.config.orochi.general_battle_config,
                        battle_key=self._orochi_battle_key()
                    )
                else:
                    # 邀请失败，退出任务
                    logger.warning('[御魂] 邀请失败，退出本次御魂任务')
                    success = False
                    break
            # 第一次会邀请队友
            if is_first:
                if not self.run_invite(config=self.config.orochi.invite_config, is_first=True):
                    logger.warning('[御魂] 邀请失败，退出本次御魂任务')
                    success = False
                    break
                else:
                    is_first = False
                    self.run_general_battle(
                        config=self.config.orochi.general_battle_config,
                        battle_key=self._orochi_battle_key()
                    )

        # 当结束或者是失败退出循环的时候只有两个UI的可能，在房间或者是在组队界面
        # 如果在房间就退出
        if self.exit_room():
            pass
        # 如果在组队界面就退出
        if self.exit_team():
            pass
        if not success:
            return False
        return True

    def run_member(self):
        logger.info('[御魂] 开始队员流程')
        # 进入战斗流程
        self.device.stuck_record_add('BATTLE_STATUS_S')
        while 1:
            self.screenshot()

            # 检查猫咪奖励
            if self.appear_then_click(self.I_PET_PRESENT, action=self.C_RANDOM_RIGHT, interval=1):
                continue
            if self.current_count >= self.limit_count:
                logger.info('[御魂] 已达挑战次数上限')
                break
            if datetime.now() - self.start_time >= self.limit_time:
                logger.info('[御魂] 已达运行时间上限')
                break

            if self.check_then_accept():
                continue

            if self.is_in_room(False):
                self.device.stuck_record_clear()
                if self.wait_battle(wait_time=self.config.orochi.invite_config.wait_time):
                    self.run_general_battle(
                        config=self.config.orochi.general_battle_config,
                        battle_key=self._orochi_battle_key()
                    )
                else:
                    break
            # 队长秒开的时候，检测是否进入到战斗中
            if self.is_in_battle(False):
                self.run_general_battle(
                    config=self.config.orochi.general_battle_config,
                    battle_key=self._orochi_battle_key()
                )

        while 1:
            # 有一种情况是本来要退出的，但是队长邀请了进入的战斗的加载界面
            if self.appear(self.I_CHECK_MAIN) or self.appear(self.I_CHECK_EXPLORATION):
                break
            # 如果可能在房间就退出
            if self.exit_room():
                pass
            # 如果还在战斗中，就退出战斗
            if self.exit_battle():
                pass

        return True

    def run_alone(self):
        logger.info('[御魂] 开始单人流程')
        self.goto_page(page_orochi)
        layer = self.config.orochi.orochi_config.layer
        self.check_layer(layer)
        self.check_lock(self.config.orochi.general_battle_config.lock_team_enable, self.I_OROCHI_LOCK, self.I_OROCHI_UNLOCK)

        def is_in_orochi(screenshot=False) -> bool:
            if screenshot:
                self.screenshot()
            return self.appear(self.I_OROCHI_FIRE)

        while 1:
            self.screenshot()
            # 检查猫咪奖励
            if self.appear_then_click(self.I_PET_PRESENT, action=self.C_RANDOM_RIGHT, interval=1):
                continue
            # 战斗处理器可能在结算动画/公告过场中提前返回, 这里恢复滞留的结算页
            if self.appear(self.I_REWARD) or self.appear(self.I_REWARD_GOLD):
                self._finish_solo_settlement()
                continue
            if not is_in_orochi():
                continue
            if self.current_count >= self.limit_count:
                logger.info('[御魂] 已达挑战次数上限')
                break
            if datetime.now() - self.start_time >= self.limit_time:
                logger.info('[御魂] 已达运行时间上限')
                break
            # 点击挑战
            while True:
                self.screenshot()
                if self.appear_then_click(self.I_OROCHI_FIRE, interval=1):
                    pass
                if not self.appear(self.I_OROCHI_FIRE):
                    self.run_general_battle(
                        config=self.config.orochi.general_battle_config,
                        battle_key=self._orochi_battle_key(),
                        exit_matcher=self.I_OROCHI_FIRE)
                    self._finish_solo_settlement()
                    break

    def _finish_solo_settlement(self) -> bool:
        """单人御魂仅在连续确认回到挑战页后完成结算。"""
        timeout = Timer(30).start()
        challenge_frames = 0
        while not timeout.reached():
            self.screenshot()
            if self.appear(self.I_OROCHI_FIRE):
                challenge_frames += 1
                if challenge_frames >= 2:
                    logger.info('[御魂] 单人结算完成, 已确认回到挑战页')
                    return True
                sleep(0.3)
                continue
            challenge_frames = 0

            if self.appear_then_click(self.I_PET_PRESENT, action=self.C_RANDOM_RIGHT, interval=1):
                continue
            if self.appear_then_click(self.I_WIN, action=self.C_RANDOM_RIGHT, interval=0.8):
                continue
            if self.appear_then_click(self.I_FALSE, interval=0.8):
                continue
            if (self.appear(self.I_REWARD) or self.appear(self.I_REWARD_GOLD)
                    or self.appear(self.I_GREED_GHOST)):
                action = random.choice([self.C_REWARD_1, self.C_REWARD_2, self.C_REWARD_3])
                self.click(action, interval=1.5)
            # 缺少结算标记可能只是过场, 不当作完成, 也不点击未知页面
            sleep(0.3)

        raise GameStuckError('[御魂] 单人结算超时: 未确认回到挑战页')

    def run_wild(self):
        logger.info('[御魂] 开始野队流程')

        # 已经在战斗中不必初始化，保证已经组队开始战斗的情况下可以自动执行后续任务
        if not self.is_in_battle(True):
            self.goto_page(page_orochi)
            layer = self.config.orochi.orochi_config.layer
            self.check_layer(layer)
            self.check_lock(self.config.orochi.general_battle_config.lock_team_enable, self.I_OROCHI_LOCK, self.I_OROCHI_UNLOCK)
            # 创建队伍
            logger.info('[御魂] 创建队伍')
            while 1:
                self.screenshot()
                if self.appear(self.I_CHECK_TEAM):
                    break
                if self.appear_then_click(self.I_FORM_TEAM, interval=1):
                    continue
            # 创建房间
            self.create_room()
            self.ensure_public()
            self.create_ensure()

        success = True
        while 1:
            self.screenshot()
            # 无论胜利与否, 都会出现是否邀请一次队友
            # 区别在于，失败的话不会出现那个勾选默认邀请的框
            if self.check_and_invite(self.config.orochi.invite_config.default_invite):
                continue

            # 检查猫咪奖励
            if self.appear_then_click(self.I_PET_PRESENT, action=self.C_RANDOM_RIGHT, interval=1):
                continue

            if self.current_count >= self.limit_count:
                if self.is_in_room():
                    logger.info('[御魂] 已达挑战次数上限')
                    break

            if datetime.now() - self.start_time >= self.limit_time:
                if self.is_in_room():
                    logger.info('[御魂] 已达运行时间上限')
                    break

            if not self.is_in_room():
                if self.is_room_dead():
                    logger.warning('[御魂] 御魂任务失败')
                    success = False
                    break
                continue

            # 点击挑战
            logger.info('[御魂] 等待开始挑战')
            while 1:
                self.screenshot()
                # 在进入战斗前必然会出现挑战界面，因此点击失败必须重复点击，防止卡在挑战界面，
                # 点击成功后如果网络卡顿，导致没有进入战斗，则无法进入 run_general_battle 流程，
                # 所以如果判断是在战斗中，则执行通用战斗流程
                if not self.is_in_battle(False):
                    if not self.is_in_room() and self.is_room_dead():
                        break
                    if not self.appear_then_click(self.I_OROCHI_WILD_FIRE, interval=1, threshold=0.8):
                        continue

                self.screenshot()
                if not self.appear(self.I_OROCHI_WILD_FIRE, threshold=0.8):
                    self.run_general_battle(
                        config=self.config.orochi.general_battle_config,
                        battle_key=self._orochi_battle_key(),
                        exit_matcher=any_of(self.I_OROCHI_WILD_FIRE, self.I_CHECK_TEAM),
                    )
                    break

        # 当结束或者是失败退出循环的时候只有两个UI的可能，在房间或者是在组队界面
        # 如果在房间就退出
        if self.exit_room():
            pass
        # 如果在组队界面就退出
        if self.exit_team():
            pass

        if not success:
            return False
        return True

    def is_room_dead(self) -> bool:
        # 如果在探索界面或者是出现在组队界面，那就是可能房间死了
        sleep(0.5)
        if self.appear(self.I_MATCHING) or self.appear(self.I_CHECK_EXPLORATION):
            sleep(0.5)
            if self.appear(self.I_MATCHING) or self.appear(self.I_CHECK_EXPLORATION):
                return True
        return False

    def orochi_switch_soul(self) -> None:
        # 判断是否开启根据选层切换御魂
        orochi_switch_soul = self.config.orochi.switch_soul
        if not orochi_switch_soul.auto_switch_soul:
            return
        group_team: str = ''
        layer = self.config.orochi.orochi_config.layer
        match layer:
            case Layer.TEN:
                group_team = orochi_switch_soul.ten_switch
            case Layer.ELEVEN:
                group_team = orochi_switch_soul.eleven_switch
            case Layer.TWELVE:
                group_team = orochi_switch_soul.twelve_switch
            case Layer.THIRTEEN:
                group_team = orochi_switch_soul.thirteen_switch
        self.goto_page(page_shikigami_records)
        self.run_switch_soul(group_team)


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device
    c = Config('日常2')
    d = Device(c)
    t = ScriptTask(c, d)

    t._open_invite_panel_if_needed(True)
