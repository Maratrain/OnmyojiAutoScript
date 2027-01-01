# This Python file uses the following encoding: utf-8
"""式神活动统一任务入口。"""

from module.logger import logger
from tasks.ActivityShikigami.activities.fake_god import FakeGodAct
from tasks.ActivityShikigami.activities.gridwalk import GridWalkAct
from tasks.ActivityShikigami.activities.normal import NormalClimbAct
from tasks.ActivityShikigami.activities.rich_man import RichManAct
from tasks.ActivityShikigami.base_act import BaseAct
from tasks.ActivityShikigami.activities.exploration import ExplorationAct


ACTIVITY_METHOD_FIELDS = {
    '大富翁': 'run_rich_man',
    '伪神': 'run_fakegod',
    '走格子': 'run_gridwalk',
    '爬塔': 'run_climb',
    '探索': 'run_exploration',
    '首领': 'run_boss',
}


class ScriptTask(ExplorationAct, RichManAct, NormalClimbAct, FakeGodAct, GridWalkAct, BaseAct):

    def run(self):
        self.before_run()
        sequence = self.conf.general_config.execution_sequence_v
        logger.info(f'[活动] 已启用任务顺序: {sequence}')
        for item in sequence:
            if self.time_limit_reached():
                break
            if item.startswith('climb:'):
                climb_type = item.split(':', 1)[1]
                if climb_type in ('pass', 'hard'):
                    # climb:pass 按简单/困难各自次数配置跑, climb:hard 只跑困难
                    self._run_climb_type(
                        'pass', pass_mode=climb_type if climb_type == 'hard' else None
                    )
                else:
                    self._run_climb_type(climb_type)
                continue
            method_name = ACTIVITY_METHOD_FIELDS[item]
            getattr(self, method_name)()
        self.finish_activity_task()
