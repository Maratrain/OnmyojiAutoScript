from tasks.GameUi.assets import GameUiAssets
"""式神活动三种玩法共用运行能力。"""

from collections.abc import Callable
from datetime import datetime
import time

from cached_property import cached_property

from module.atom.image import RuleImage
from module.base.protect import random_sleep
from module.exception import GameStuckError, TaskEnd
from module.logger import logger
from tasks.ActivityShikigami.assets import ActivityShikigamiAssets
from tasks.ActivityShikigami.config import ActivityShikigami, BATTLE_TYPES
from tasks.ActivityShikigami.settlement import settlement_random_click
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.GeneralBattle.general_battle import BattleAction, BattleContext, GeneralBattle
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.game_ui import GameUi
from tasks.GlobalGame.assets import GlobalGameAssets
import tasks.ActivityShikigami.page as pages


class ActivityResourceNotEnough(Exception):
    """当前子玩法资源不足，可以切换到下一项。"""


class ActivitySharedMixin:
    """活动任务共享行为（对应 kongdr BaseActivity，本地 BaseActivity 继承
    GeneralBattle 会与活动基类列表产生 MRO 冲突，故改为本任务的轻量 mixin）。"""

    @staticmethod
    def verify_zero_ticket(
        ticket_name: str,
        fallback_action: Callable[[], bool],
    ) -> bool:
        """门票 OCR 为零时执行一次真实入口操作确认门票是否耗尽。"""
        logger.warning(f'{ticket_name} OCR 为零，执行一次兜底进入确认门票是否耗尽')
        if fallback_action():
            logger.info(f'{ticket_name} 兜底进入成功')
            return True
        logger.info(f'{ticket_name} 确认门票已耗尽')
        return False


class BaseAct(GameUi, GeneralBattle, SwitchSoul, ActivitySharedMixin, ActivityShikigamiAssets):
    """统一保存计数、软时间边界、随机休息、御魂和战斗配置。"""

    def __init__(self, config, device):
        super().__init__(config, device)
        self.action_count = {name: 0 for name in BATTLE_TYPES}
        climb_consumables = (
            'pass', 'ap_pass', 'boss', 'ap100', 'penta_pass'
        )
        self.climb_consumable_count = {
            name: -1 for name in climb_consumables
        }
        self.climb_pending_consumption = {
            name: 0 for name in climb_consumables
        }
        self.climb_ocr_correction_rounds = {
            name: 0 for name in climb_consumables
        }
        self.penta_pass_active = False
        self.pass_action_count = {'easy': 0, 'hard': 0}
        self.current_pass_mode = None
        self.switched_soul = {name: False for name in BATTLE_TYPES}
        self.current_action_type = ''
        self.activity_time_reached = False

    @cached_property
    def conf(self) -> ActivityShikigami:
        return self.config.model.activity_shikigami

    @property
    def scheduled_task_name(self) -> str:
        return 'ActivityShikigami'

    def before_run(self):
        self.C_SAFE_RANDOM_CLICK_AREA_ACT.reset_click_focuses()
        pages.page_battle_result = self.navigator.resolve_page(pages.page_battle_result)
        pages.page_battle_result.recognizer = pages.any_of(
            pages.all_of(
                lambda task: not task.current_action_type.startswith('exp_')
                or not task.appear(task.I_EVENT_FIGHT),
                self.I_UI_BACK_RED,
            ),
            pages.page_battle_result.recognizer,
        )

    def _exit_matcher(self):
        if self.current_action_type == 'fakegod':
            return self.I_FG_ACT_FIRE
        if self.current_action_type == 'pass':
            # 新版门票页主按钮在战斗/绘制/答题间切换, 任一出现即视为已回到门票页。
            return lambda: (
                self.appear(self.I_AS_PASS_FIRE)
                or self.appear(self.I_PASS_DRAW)
                or self.appear(self.I_PASS_QUIZ)
            )
        if self.current_action_type in ('ap', 'pass', 'ap100', 'boss'):
            return self._climb_fire_rule(self.current_action_type)
        return None

    # 页面识别失败超过该秒数开始点空白关闭浮层
    UNKNOWN_PAGE_BLANK_AFTER = 5
    # 页面识别失败总上限, 超过则主动抛卡死走保存现场+重启
    UNKNOWN_PAGE_GIVE_UP_AFTER = 45

    def close_chat_window(self) -> bool:
        """聊天频道面板展开时点击右上空白区关闭。

        面板只占屏幕左侧约一半, blank_close 落点 (950,130) 在面板外;
        通用战斗等待期 hook 与任务主循环共用本方法。
        """
        if not self.appear(self.I_CHAT_CHANNEL_TAG):
            return False
        logger.info('[活动] 检测到聊天频道面板展开, 点击空白区关闭')
        self.click(GlobalGameAssets.C_BLANK_CLOSE, interval=1)
        self.device.click_record_clear()
        time.sleep(0.5)
        return True

    def handle_unknown_page_fallback(self) -> bool:
        """页面识别失败时的兜底: 先收聊天面板, 超时点空白, 总超时抛卡死重启。

        Returns:
            bool: True 表示本轮已执行处理动作, 调用方应跳过本轮剩余检测重新识别。
        """
        now = time.monotonic()
        if getattr(self, '_unknown_page_since', None) is None:
            self._unknown_page_since = now
            return False
        elapsed = now - self._unknown_page_since
        if elapsed >= self.UNKNOWN_PAGE_GIVE_UP_AFTER:
            raise GameStuckError(
                f'Page not recognized for {elapsed:.0f}s, blank fallback ineffective'
            )
        if self.close_chat_window():
            return True
        if elapsed >= self.UNKNOWN_PAGE_BLANK_AFTER:
            logger.info(
                f'[活动] 页面识别失败已 {elapsed:.0f} 秒, 点击空白区尝试关闭浮层'
            )
            self.click(GlobalGameAssets.C_BLANK_CLOSE, interval=3)
            return True
        return False

    def clear_unknown_page_state(self):
        """页面识别恢复后清空失败计时。"""
        self._unknown_page_since = None

    def _handle_result(self, context: BattleContext, config: GeneralBattleConfig) -> BattleAction:
        if self.current_action_type == 'boss':
            pages.handle_activity_close(self)
        return super()._handle_result(context, config)

    def battle_config(self, action_type: str) -> GeneralBattleConfig:
        if action_type == 'pass' and getattr(self, 'current_pass_mode', None) == 'hard':
            action_type = 'pass_hard'
        return getattr(self.conf, f'{action_type}_battle_conf')

    def _sync_activity_team_lock(self, action_type: str, unlock_rule: RuleImage, page_check: RuleImage):
        self.ui_click_until_appear(
            unlock_rule,
            page_check=page_check,
            expected_present=not self.battle_config(action_type).lock_team_enable,
            interval=1.5,
        )

    def _battle_settlement_click(self):
        return settlement_random_click(self.C_SAFE_RANDOM_CLICK_AREA_ACT)

    def action_limit(self, action_type: str) -> int:
        return self.conf.general_config.limit_for(action_type)

    def time_limit_reached(self) -> bool:
        reached = datetime.now() - self.start_time >= self.conf.general_config.limit_time_v
        if reached and not self.activity_time_reached:
            logger.info('[活动] 任务时间已达上限, 下一行动开始前停止')
        self.activity_time_reached = self.activity_time_reached or reached
        return self.activity_time_reached

    def prepare_next_action(self, action_type: str) -> bool:
        """下一次骰子/战斗/行动的唯一软停止与随机休眠节点。"""
        limit = self.action_limit(action_type)
        if limit <= 0 or self.action_count[action_type] >= limit:
            logger.info(
                f'[活动] {action_type} 行动次数已达上限: '
                f'{self.action_count[action_type]}/{limit}'
            )
            return False
        if self.time_limit_reached():
            return False

        if self.conf.general_config.random_sleep:
            random_sleep(probability=0.2)
            if self.time_limit_reached():
                return False

        self.current_action_type = action_type
        return True

    def record_action(self, action_type: str):
        self.action_count[action_type] += 1
        logger.info(
            f'[活动] {action_type} 行动次数: '
            f'{self.action_count[action_type]}/{self.action_limit(action_type)}'
        )

    def _switch_soul(self, action_type: str):
        target = str(getattr(self.conf.switch_soul_config, f'{action_type}_group_team')).strip()
        if target.startswith('name:'):
            group, team = target[5:].split(',', 1)
            self.run_switch_soul_by_name(group.strip(), team.strip())
        else:
            self.run_switch_soul(target)

    def switch_soul_for(
        self,
        action_type: str,
        enter_button: RuleImage,
        *,
        return_page=None,
        exit_records: bool = False,
    ):
        """按六种战斗字段切换一次御魂。"""
        if self.switched_soul[action_type]:
            return
        conf = self.conf.switch_soul_config
        self.switched_soul[action_type] = True
        if not getattr(conf, f'enable_switch_{action_type}'):
            return

        conf.validate_switch_soul()
        logger.hr(f'开始切换御魂: {action_type}', 2)
        self.ui_click(enter_button, stop=self.I_CHECK_RECORDS, interval=1)
        self._switch_soul(action_type)

        if exit_records:
            self.exit_shikigami_records()
        if return_page is not None:
            self.goto_page(return_page)

    def switch_soul_for_from_courtyard(self, action_type: str):
        """导航进入式神录，按原配置切换指定玩法的御魂预设。"""
        if self.switched_soul[action_type]:
            return
        conf = self.conf.switch_soul_config
        self.switched_soul[action_type] = True
        if not getattr(conf, f'enable_switch_{action_type}'):
            return

        conf.validate_switch_soul()
        logger.hr(f'经导航开始切换御魂: {action_type}', 2)
        self.goto_page(pages.page_shikigami_records)
        self._switch_soul(action_type)

        self.exit_shikigami_records()

    def finish_activity_task(self):
        self.goto_page(pages.page_main)
        if self.conf.general_config.active_souls_clean:
            self.set_next_run(task='SoulsTidy', success=False, finish=False, target=datetime.now())
        self.set_next_run(task=self.scheduled_task_name, success=True)
        raise TaskEnd
