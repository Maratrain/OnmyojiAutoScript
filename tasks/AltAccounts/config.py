# This Python file uses the following encoding: utf-8
from datetime import datetime
from typing import Any, Dict

from pydantic import Field, model_validator, model_serializer, ValidationError

from deploy.logger import logger
from tasks.Component.SwitchAccount.switch_account_config import AccountInfo
from tasks.Component.config_base import ConfigBase, DateTime, MultiLine, Time, TimeDelta, dynamic_hide
from tasks.Component.config_scheduler import Scheduler as BaseScheduler


class Scheduler(BaseScheduler):
    # 轮换中个别小号失败时，半小时后重跑（已完成的小号会按记录跳过）
    failure_interval: TimeDelta = Field(
        default=TimeDelta(minutes=30), title='失败间隔',
        description='任务失败后到下次运行的间隔',
    )
    # 每日定时模式：按固定时间点调度（例如悬赏协作 5 点/18 点刷新后各跑一轮），忽略成功间隔
    fixed_time_enable: bool = Field(default=False, title='每日定时模式', description='alt_fixed_time_enable_help')
    # 定时一
    fixed_time_1: Time = Field(default=Time(hour=17, minute=0), title='定时一', description='alt_fixed_time_1_help')
    # 定时二
    fixed_time_2: Time = Field(default=Time(hour=0, minute=0), title='定时二', description='alt_fixed_time_2_help')


class AltAccountInfo(AccountInfo):
    # 本小号上次完成每周琐事的时间，由脚本自动记录用于判断是否需要再次执行
    weekly_complete_time: DateTime = Field(
        default=DateTime.fromisoformat("2023-01-01 00:00:00"),
        description='alt_weekly_complete_time_help',
    )
    # 本小号上次完成地域鬼王的时间，由脚本自动记录
    area_boss_complete_time: DateTime = Field(
        default=DateTime.fromisoformat("2023-01-01 00:00:00"),
        description='alt_area_boss_complete_time_help',
    )
    # 本小号上次完成寄售屋的时间，由脚本自动记录
    consignment_complete_time: DateTime = Field(
        default=DateTime.fromisoformat("2023-01-01 00:00:00"),
        description='alt_consignment_complete_time_help',
    )
    # 本小号上次完成悬赏协作扫描的时间，由脚本自动记录
    cooperation_scan_time: DateTime = Field(
        default=DateTime.fromisoformat("2023-01-01 00:00:00"),
        description='alt_cooperation_scan_time_help',
    )
    # 本小号上次协作扫描识别到的协作类型（逗号分隔，空表示无协作），由脚本自动记录
    cooperation_scan_result: str = Field(
        default='',
        description='alt_cooperation_scan_result_help',
    )
    # 本小号上次完成现世逢魔一键完成（庭院事务晚间补点）的时间，由脚本自动记录
    courtyard_evening_time: DateTime = Field(
        default=DateTime.fromisoformat("2023-01-01 00:00:00"),
        description='alt_courtyard_evening_time_help',
    )


class AltAccountsConfig(ConfigBase):
    # 小号数量
    alt_account_count: int = Field(default=1, ge=1, description='alt_account_count_help')
    # 每个小号登录后是否执行每日琐事（具体项目在「每日琐事」配置页设置）
    run_daily_trifles: bool = Field(default=True, description='alt_run_daily_trifles_help')
    # 每个小号登录后是否执行每周琐事（具体项目在「每周琐事」配置页设置）
    run_weekly_trifles: bool = Field(default=True, description='alt_run_weekly_trifles_help')
    # 每周琐事锚定星期：0=周一 … 6=周日；本周未完成且到达该星期后统一执行，错过则本周内补跑
    weekly_anchor_weekday: int = Field(default=0, ge=0, le=6, description='alt_weekly_anchor_weekday_help')
    # 每个小号登录后是否挑战地域鬼王（挑战设置在「地域鬼王」配置页设置）
    run_area_boss: bool = Field(default=True, description='alt_run_area_boss_help')
    # 17 点逢魔开启后，每个小号进庭院事务再点一次一键完成（完成「现世逢魔」条目）
    run_courtyard_evening: bool = Field(default=True, description='alt_run_courtyard_evening_help')
    # 每个小号登录后是否跑寄售屋（购买设置在「大富翁」配置页的寄售屋段设置）
    run_consignment: bool = Field(default=True, description='alt_run_consignment_help')
    # 每个小号登录后是否扫描悬赏封印协作任务（只识别记录，不邀请不追踪）
    run_cooperation_scan: bool = Field(default=False, description='alt_run_cooperation_scan_help')
    # 扫描汇总是否推送通知
    cooperation_notify_enable: bool = Field(default=False, description='alt_cooperation_notify_enable_help')
    # onepush 通知渠道配置，同「对弈竞猜」的推送配置格式
    cooperation_notify_config: MultiLine = Field(default='provider: null', description='alt_cooperation_notify_config_help')
    # 上次协作扫描汇总推送的时间，由脚本自动记录用于中断重启后补推时不重复推送
    # ui_hidden: 内部状态字段不进前端参数页；default_factory 字段的 schema 无 default 键，会令 /args 接口 KeyError
    cooperation_notify_time: DateTime = Field(
        default=DateTime.fromisoformat("2023-01-01 00:00:00"),
        json_schema_extra={'ui_hidden': True})
    # 全部小号跑完后是否切回主力角色，避免后续任务登录在小号上
    login_back_enable: bool = Field(default=False, description='alt_login_back_enable_help')
    # 切回的主力角色名（需与本账号下已存在的角色名完全一致）
    login_back_character: str = Field(default='', description='alt_login_back_character_help')
    # 自动皮肤运行前的全局配置备份；正常结束或下次启动时恢复，避免异常退出污染用户设置
    # ui_hidden: 内部状态字段不进前端参数页；default_factory 字段的 schema 无 default 键，会令 /args 接口 KeyError
    original_costume_config: dict[str, str] = Field(
        default_factory=dict, json_schema_extra={'ui_hidden': True})

    hide_fields = dynamic_hide('original_costume_config', 'cooperation_notify_time')


class AltAccounts(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    alt_accounts_config: AltAccountsConfig = Field(default_factory=AltAccountsConfig)
    # 小号信息：同一账号下不同区服的角色列表
    alt_account_list: list[AltAccountInfo] = None

    # kind: daily=每日琐事 weekly=每周琐事 area_boss=地域鬼王 courtyard_evening=现世逢魔一键完成 consignment=寄售屋 scan=协作扫描
    def update_account_complete_time(self, account: AccountInfo, kind: str = 'daily'):
        field = {
            'daily': 'last_complete_time',
            'weekly': 'weekly_complete_time',
            'area_boss': 'area_boss_complete_time',
            'courtyard_evening': 'courtyard_evening_time',
            'consignment': 'consignment_complete_time',
            'scan': 'cooperation_scan_time',
        }[kind]
        for info in self.alt_account_list:
            if info.character != account.character or info.svr != account.svr:
                continue
            setattr(info, field, datetime.now())
            break

    @model_validator(mode='before')
    @classmethod
    def validator_all(cls, v: dict) -> Any:
        alt_account_count = v.get('alt_accounts_config', {}).get('alt_account_count', 1)

        def validator_list(list_name, data, item_type=None, list_size=1):
            if list_name not in data:
                data[list_name] = []

            remove_keys = []
            for key, value in data.items():
                if list_name == key or list_name not in key:
                    continue
                try:
                    item = item_type(**value)
                    if item.is_valid():
                        data[list_name].append(item)
                    remove_keys.append(key)
                except ValidationError as e:
                    pass
                except TypeError as e:
                    pass

            for key in remove_keys:
                del data[key]

            if item_type is not None:
                if len(data[list_name]) < list_size:
                    for i in range(list_size - len(data[list_name])):
                        data[list_name].append(item_type())

        validator_list('alt_account_list', v, AltAccountInfo, alt_account_count)

        return v

    @model_serializer(mode='plain')
    def serializer_model(self, info) -> Dict[str, Any]:
        properties = self.__dict__
        data = {}

        def v_dump(v):
            try:
                data = v.model_dump(mode=info.mode, context=info.context)
                if isinstance(v, AltAccountsConfig) and info.context and info.context.get('hide', False):
                    # 外层自定义 serializer 不会执行嵌套模型的 field_serializer，这里显式剔除隐藏项。
                    data.pop('original_costume_config', None)
                    data.pop('cooperation_notify_time', None)
                return data
            except AttributeError as e:
                logger.error(e)
                return v

        for key, value in properties.items():
            if isinstance(value, list):
                for index, v in enumerate(value):
                    data[f'{key}_{index + 1}'] = v_dump(v)
            else:
                data[key] = v_dump(value)
        return data


if __name__ == '__main__':
    alt = AltAccounts()
    print(alt.model_dump())
