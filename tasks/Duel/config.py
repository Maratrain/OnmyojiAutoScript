# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from pydantic import BaseModel, Field
from datetime import time
from tasks.Component.SwitchOnmyoji.config import Onmyoji

from tasks.Component.config_scheduler import Scheduler
from tasks.Component.config_base import ConfigBase, Time
from tasks.Component.GeneralBattle.config_general_battle import GreenMarkType
from enum import Enum
from tasks.Component.SwitchSoul.switch_soul_config import SwitchSoulConfig


class DuelWeekday(str, Enum):
    Monday = "星期一"
    Tuesday = "星期二"
    Wednesday = "星期三"
    Thursday = "星期四"
    Friday = "星期五"
    Saturday = "星期六"
    Sunday = "星期日"

    def to_index(self) -> int:
        return list(DuelWeekday).index(self)


class DuelConfig(ConfigBase):
    # 是否切换阴阳师
    switch_enabled: bool = Field(default=True, description='是否切换阴阳师')
    # 切换阴阳师
    switch_onmyoji: Onmyoji = Field(default=Onmyoji.YORIMITSU, description='切换阴阳师')
    # 一键切换斗技御魂
    switch_all_soul: bool = Field(default=False, description='switch_all_soul_help')
    # 限制时间
    limit_time: Time = Field(default=Time(minute=30), description='limit_time_help')
    # 目标分数
    target_score: int = Field(default=2000, description='target_score_help')
    # 达到目标分数后，下次运行安排到下周指定时刻
    score_next_week: bool = Field(default=False, description='score_next_week_help')
    # 下周运行的星期
    score_next_week_day: DuelWeekday = Field(default=DuelWeekday.Monday, description='score_next_week_day_help')
    # 下周运行的时刻
    score_next_week_time: Time = Field(default=Time(hour=9, minute=0), description='score_next_week_time_help')
    # 刷满荣誉就退出
    honor_full_exit: bool = Field(default=False, description='honor_full_exit_help')
    # 是否开启绿标
    green_enable: bool = Field(default=False, description='green_enable_help')
    # 选哪一个绿标
    green_mark: GreenMarkType = Field(default=GreenMarkType.GREEN_LEFT1, description='green_mark_help')
    # 每局匹配前沿用式神活动的随机休息
    random_sleep: bool = Field(default=False, description='每局匹配前随机休息，降低操作频率')
    # 匹配等待超时（秒），超时后取消匹配并重试
    matchmaking_timeout_seconds: int = Field(default=60, ge=10, description='匹配等待超过该秒数后取消匹配并重试')


class DuelCelebConfig(ConfigBase):
    # 是否开启名仕战斗
    celeb_battle: bool = Field(default=False, description='是否开启名仕战斗')
    # 填写第五手式神名称，如果阵容式神被办，第五手就会换式神，退出斗技
    ban_name: str = Field(default='', description='填写第五手式神名称')
    initial_score: int = Field(default=3800, description='设置初始斗技分值默认为8颗星之后每赢一场加100输一场减100')
    # 练习模式测试：自动选择 Ban 模式测试名士流程
    practice_test: bool = Field(
        title='练习模式测试', default=False,
        description='开启后必须检测到练习入口才会开始战斗；允许在活动时间外运行，并自动选择 Ban 模式测试名士流程',
    )
    # 单位置 Ban 检查，格式「序号,式神名字」，序号 1-5
    ban_check: str = Field(
        title='Ban检查位置及式神', default='',
        description='填写“序号,式神名字”，序号范围1-5，例如“5,平将门”；OCR为空时重新点击，识别到非空名称且编辑距离不匹配时退出本局',
    )
    # 使用完整阵容顺序核对 1-5 号位置
    full_lineup_check: bool = Field(
        title='使用完整阵容对比', default=False,
        description='勾选后不使用单位置检查，改为按照完整阵容名单的顺序核对1-5号位置',
    )
    # 五个式神名，英文逗号分隔
    full_lineup_names: str = Field(
        title='完整斗技阵容名单', default='',
        description='按实际上阵从左到右顺序填写五个式神名字，以英文逗号分隔；仅在勾选完整阵容对比时生效',
    )
    # 名士星星数目标，0 表示不限制
    celeb_star: int = Field(
        title='名士星星数目标', default=8,
        description='当前名士星星数达到该目标后停止战斗；设置为0时不限制',
    )


class Duel(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    duel_config: DuelConfig = Field(default_factory=DuelConfig)
    duel_celeb_config: DuelCelebConfig = Field(default_factory=DuelCelebConfig)
    switch_soul: SwitchSoulConfig = Field(default_factory=SwitchSoulConfig)
