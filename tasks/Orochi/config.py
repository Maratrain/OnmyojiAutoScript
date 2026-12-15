# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import re

from pydantic import BaseModel, Field, field_validator
from enum import Enum
from datetime import datetime, time

from module.config.multi_select import normalize_multi_select

from tasks.Component.SwitchSoul.switch_soul_config import SwitchSoulConfig as BaseSwitchSoulConfig
from tasks.Component.config_scheduler import Scheduler
from tasks.Component.config_base import ConfigBase, Time, TimeDelta
from tasks.Component.GeneralInvite.config_invite import InviteConfig
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig


class UserStatus(str, Enum):
    LEADER = 'leader'
    MEMBER = 'member'
    ALONE = 'alone'
    WILD = 'wild'  # 还不打算实现

class Layer(str, Enum):
    ONE = '壹层'
    TWO = '贰层'
    THREE = '叁层'
    FOUR = '肆层'
    FIVE = '伍层'
    SIX = '陆层'
    SEVEN = '柒层'
    EIGHT = '捌层'
    NINE = '玖层'
    TEN = '拾层'
    ELEVEN = '悲鸣'
    TWELVE = '神罚'
    THIRTEEN = '虚无'


class OrochiConfig(ConfigBase):
    # 身份
    user_status: UserStatus = Field(default=UserStatus.LEADER, description='user_status_help')
    # 层数
    layer: Layer = Field(default=Layer.ELEVEN, description='layer_help')
    # 限制时间
    limit_time: Time = Field(default=Time(minute=30), description='limit_time_help')
    # 限制次数
    limit_count: int = Field(default=30, description='limit_count_help')
    # 是否开启御魂加成
    soul_buff_enable: bool = Field(default=False, description='soul_buff_enable_help')
    # 是否御魂结束检测是否出现真蛇
    check_true_orochi_enable: bool = Field(default=False, description='check_true_orochi_enable_help')
    # 是否启用自定义执行天数
    custom_days_enable: bool = Field(default=False, description='custom_days_enable_help')
    # 执行星期, 1=周一 到 7=周日, 逗号分隔多选
    custom_days: str = Field(default='1,2,3,4,5,6,7', description='custom_days_help')

    @field_validator('custom_days', mode='before')
    @classmethod
    def parse_custom_days(cls, value):
        if value is None:
            return '1,2,3,4,5,6,7'
        weekdays = {'星期一': 1, '星期二': 2, '星期三': 3, '星期四': 4, '星期五': 5,
                    '星期六': 6, '星期日': 7, '周一': 1, '周二': 2, '周三': 3,
                    '周四': 4, '周五': 5, '周六': 6, '周日': 7}
        days = set()
        tokens = []
        for token in normalize_multi_select(value):
            tokens.extend(re.split(r'\s+', str(token).strip()))
        for token in [t for t in tokens if t]:
            if token in weekdays:
                days.add(weekdays[token])
            else:
                try:
                    day = int(str(token).strip())
                except ValueError:
                    raise ValueError(f'执行星期无法识别: {token}')
                if not 1 <= day <= 7:
                    raise ValueError('执行星期仅支持 1-7, 1=周一, 7=周日')
                days.add(day)
        return ','.join(str(day) for day in sorted(days))

    @property
    def custom_days_v(self) -> list[int]:
        """已选星期编号列表, 1=周一 到 7=周日"""
        return [int(token) for token in str(self.custom_days).split(',') if token]

class SwitchSoulConfig(BaseSwitchSoulConfig):
    enable: bool = Field(default=False)
    switch_group_team: str = Field(default='-1,-1', description='switch_group_team_help')
    enable_switch_by_name: bool = Field(default=False, description='enable_switch_by_name_help')
    group_name: str = Field(default='')
    team_name: str = Field(default='')
    auto_switch_soul: bool = Field(default=False, description='auto_switch_soul_orochi_help')
    # 十层 config
    ten_switch: str = Field(default='-1,-1', description='ten_switch_help')
    # 悲鸣 config
    eleven_switch: str = Field(default='-1,-1', description='eleven_switch_help')
    # 神罚 config
    twelve_switch: str = Field(default='-1,-1', description='twelve_switch_help')
    # 虚无 config
    thirteen_switch: str = Field(default='-1,-1', description='thirteen_switch_help')


class Scrolls(BaseModel):
    # 绘卷模式
    scrolls_enable: bool = Field(title='绘卷模式', default=False, description='orochi_scrolls_enable_help')
    scrolls_cd: TimeDelta = Field(title='间隔时间', default=TimeDelta(hours=0, minutes=30, seconds=0), description='orochi_scrolls_cd_help')
    scrolls_threshold: int = Field(title='突破票数量', default=25, description='orochi_scrolls_threshold_help')


class Orochi(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    orochi_config: OrochiConfig = Field(default_factory=OrochiConfig)
    scrolls: Scrolls = Field(default_factory=Scrolls)
    invite_config: InviteConfig = Field(default_factory=InviteConfig)
    general_battle_config: GeneralBattleConfig = Field(default_factory=GeneralBattleConfig)
    switch_soul: SwitchSoulConfig = Field(default_factory=SwitchSoulConfig)

