from datetime import datetime, timedelta
from pathlib import Path
from time import sleep

from cached_property import cached_property
import cv2
import numpy as np
from module.exception import TaskEnd
from module.logger import logger
from module.base.random_delay import (
    CONTINUOUS_CONFIRM_DELAY,
    FIRST_OPERATION_DELAY,
    lognormal_delay,
)
from tasks.ActivityShikigami.assets import ActivityShikigamiAssets
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main
from tasks.NewbieStory.assets import NewbieStoryAssets


class ScriptTask(GameUi, GeneralBattle, NewbieStoryAssets, ActivityShikigamiAssets):
    """识别剧情交互图标、跳过对白，并接管新手战斗。"""

    minimum_click_interval = CONTINUOUS_CONFIRM_DELAY
    recognition_click_delay = FIRST_OPERATION_DELAY

    def _wait_before_recognition_click(self):
        """识别点击前按对数正态采样拟人等待，等待后需重新截图复验。"""
        sleep(lognormal_delay(**self.recognition_click_delay))

    DANMAKU_FORBIDDEN_AREA = (300, 45, 1100, 140)
    QUESTION_SCALES = tuple(round(value / 100, 2) for value in range(65, 136, 5))
    # 问号兜底匹配的及格线。实测 0.54~0.67 分区间命中全部是场景高光、
    # 公告文字一类误报（真问号核心匹配得分均在 0.96+），阈值上调到 0.68。
    QUESTION_FALLBACK_SCORE = 0.68
    # 圆盘多场景匹配（掩码 + 多尺度）的搜索窗：与既有圆盘规则一致，
    # 覆盖整个顶部公告带（圆盘随角色位置在 x 300~1100 间移动）。
    DISK_SEARCH_BOTTOM = 260
    # 步长 0.1：实测圆盘缩放 ±8% 内得分仍有 0.99，步长 0.1 时最差距
    # 真实缩放 5%，在容忍范围内；相比 0.05 步长识别耗时减半。
    DISK_SCALES = tuple(round(0.80 + 0.10 * i, 2) for i in range(8))  # 0.80~1.50
    # 掩码多尺度匹配的及格线。实测真阳性：下午场景 1.000（干净帧）/0.961
    # （公告遮挡帧）、夜景场景 1.000；花瓣飘动 ±25 行、圆盘漂移 ±8px、
    # 缩放 ±8% 时仍 0.95+。负样本回归（粉色波浪/探索地图/式神录等 8 帧）
    # 上限 0.618，阈值 0.80 两侧各留约 0.18 余量。
    DISK_MATCH_SCORE = 0.80
    # 低于该分数的候选也记录日志，便于排查"差一点命中"的场景变体。
    DISK_NEAR_MISS_SCORE = 0.70

    # 主页退出判定复核参数：点击剧情入口后过场动画要 1~2s 才盖住庭院，
    # 期间庭院底栏仍可见，须连续多帧确认稳定在庭院才允许结束任务。
    MAIN_CONFIRM_ATTEMPTS = 4
    MAIN_CONFIRM_INTERVAL = 0.8

    @cached_property
    def _config(self):
        return self.config.model.newbie_story

    @staticmethod
    def find_ellipsis_center(image):
        """按三个水平排列的亮色点识别气泡，避免受气泡后方场景影响。"""
        def clickable(point):
            x, y = point
            # 屏幕中上方为滚动弹幕/系统公告区域，禁止剧情识别点击。
            left, top, right, bottom = ScriptTask.DANMAKU_FORBIDDEN_AREA
            return not (left <= x <= right and top <= y <= bottom)

        red, green, blue = [image[:, :, i] for i in range(3)]
        mask = ((red > 180) & (green > 150) & (blue > 110)
                & ((red.astype(np.int16) - blue.astype(np.int16)) < 120)).astype(np.uint8)
        count, _, stats, centers = cv2.connectedComponentsWithStats(mask)
        dots = []
        for index in range(1, count):
            x, y, width, height, area = stats[index]
            if (20 <= area <= 60 and 4 <= width <= 9 and 4 <= height <= 9
                    and 60 < y < 520):
                dots.append(centers[index])
        dots.sort(key=lambda point: (point[1], point[0]))
        for first in dots:
            row = sorted((point for point in dots if abs(point[1] - first[1]) <= 3),
                         key=lambda point: point[0])
            for offset in range(len(row) - 2):
                one, two, three = row[offset:offset + 3]
                gap_one, gap_two = two[0] - one[0], three[0] - two[0]
                if 8 <= gap_one <= 18 and 8 <= gap_two <= 18:
                    center = (int(round(two[0])),
                              int(round((one[1] + two[1] + three[1]) / 3)))
                    if clickable(center):
                        return center

            # 气泡贴着屏幕左右边缘时，第三个点可能完全落在画面外。
            # 只在 30px 边缘区接受双点，避免把场景内普通亮点当作气泡。
            for offset in range(len(row) - 1):
                one, two = row[offset:offset + 2]
                gap = two[0] - one[0]
                at_edge = one[0] <= 30 or two[0] >= image.shape[1] - 30
                if at_edge and 8 <= gap <= 18:
                    x = int(round((one[0] + two[0]) / 2))
                    y = int(round((one[1] + two[1]) / 2))
                    center = (max(8, min(image.shape[1] - 9, x)), y)
                    if clickable(center):
                        return center
        return None

    @cached_property
    def _question_template_gray(self):
        file = Path(__file__).with_name('res') / 'story_question_icon.png'
        # cv2.imread 在 Windows 下无法稳定读取含中文的绝对路径。
        template = cv2.imdecode(np.fromfile(file, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if template is None:
            logger.warning(f'[新手剧情] 无法加载问号图标模板: {file}')
        return template

    @cached_property
    def _question_templates_gray(self):
        """Load all question styles for the background-independent fallback."""
        templates = []
        folder = Path(__file__).with_name('res')
        for name in (
            'story_question_icon.png',
            'story_question_icon_alt.png',
            'story_question_icon_gold.png',
        ):
            file = folder / name
            template = cv2.imdecode(
                np.fromfile(file, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            if template is None:
                logger.warning(f'[新手剧情] 无法加载问号图标模板: {file}')
                continue
            templates.append((name, template))
        return templates

    @cached_property
    def _disk_templates(self):
        """多场景圆盘战斗图标模板（灰度图 + 同目录派生掩码）。

        掩码排除三类内容：圆盘外背景、公告文字带（屏幕 y 66~101，横穿圆盘
        中上部且文字持续滚动）、粉色花瓣（漂浮粒子，下午场景在盘顶、夜景
        场景在盘底）。排除带在模板坐标里是一条"不在乎"区域，匹配时可供
        滑动覆盖公告带，因此圆盘在公告带里上下漂移 ±8px 仍稳定命中。
        模板按运行库约定读入（BGR -> RGB -> 灰度），与生产帧颜色序一致。
        """
        folder = Path(__file__).with_name('res')
        templates = []
        for name in (
            'story_battle_icon_disk.png',
            'story_battle_icon_disk_night.png',
        ):
            image = cv2.imdecode(
                np.fromfile(folder / name, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                logger.warning(f'[新手剧情] 无法加载圆盘模板: {name}')
                continue
            image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
            mask_path = folder / f'{Path(name).stem}_mask.png'
            mask = cv2.imdecode(
                np.fromfile(mask_path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            if mask is None or mask.shape[:2] != image.shape[:2]:
                logger.warning(f'[新手剧情] 无法加载圆盘掩码: {mask_path}')
                continue
            templates.append((name, cv2.cvtColor(image, cv2.COLOR_RGB2GRAY), mask))
        return templates

    def _match_disk_template(self, search_gray, template_gray, mask):
        """单模板多尺度掩码匹配，返回 (得分, 中心x, 中心y, 缩放)。"""
        best = (0.0, None, None, None)
        for scale in self.DISK_SCALES:
            resized = cv2.resize(
                template_gray, None, fx=scale, fy=scale,
                interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
            height, width = resized.shape
            if height > search_gray.shape[0] or width > search_gray.shape[1]:
                continue
            scaled_mask = cv2.resize(
                mask, (width, height), interpolation=cv2.INTER_NEAREST)
            if scaled_mask.max() == 0:
                continue
            result = cv2.matchTemplate(
                search_gray, resized, cv2.TM_CCOEFF_NORMED, mask=scaled_mask)
            _, score, _, location = cv2.minMaxLoc(result)
            if score > best[0]:
                best = (float(score), location[0] + width // 2,
                        location[1] + height // 2, scale)
                if score >= 0.99:
                    # 已接近满分，其余缩放最多再提升 0.01，提前收工。
                    break
        return best

    def find_story_disk(self, image):
        """多场景圆盘战斗图标识别。

        返回 (得分, 中心x, 中心y, 半径, 模板名)；无及格命中返回 None。
        半径按模板半径 × 命中缩放换算，供点击安全点计算使用。
        """
        if not self._disk_templates:
            return None
        search_gray = cv2.cvtColor(
            image[:self.DISK_SEARCH_BOTTOM], cv2.COLOR_RGB2GRAY)
        best = None
        for name, template_gray, mask in self._disk_templates:
            score, center_x, center_y, scale = self._match_disk_template(
                search_gray, template_gray, mask)
            # 黑屏/加载帧匹配不出有效缩放时返回 (0.0, None, None, None),
            # 不能拿 None 缩放算半径, 也不能把 0 分当成命中
            if scale is None or center_x is None or not np.isfinite(score):
                continue
            if best is None or score > best[0]:
                radius = int(round(template_gray.shape[0] / 2 * scale))
                best = (score, center_x, center_y, radius, name)
            if best[0] >= 0.99:
                # 已接近满分，其余场景模板最多再提升 0.01，无需再跑。
                break
        if best is None:
            return None
        if best[0] >= self.DISK_NEAR_MISS_SCORE:
            reached = best[0] >= self.DISK_MATCH_SCORE
            logger.info(
                f'[新手剧情] 圆盘候选: {best[4]} 得分 {best[0]:.3f}, '
                f'中心 ({best[1]},{best[2]}), 半径 {best[3]}'
                + ('' if reached else '（未达阈值，跳过）')
            )
        if best[0] < self.DISK_MATCH_SCORE:
            return None
        return best

    @staticmethod
    def _in_danmaku_forbidden_area(point):
        x, y = point
        left, top, right, bottom = ScriptTask.DANMAKU_FORBIDDEN_AREA
        return left <= x <= right and top <= y <= bottom

    def find_question_candidate(self, image):
        """多尺寸识别头顶问号，返回 (中心坐标, 是否高分可信)。"""
        templates = self._question_templates_gray
        if not templates:
            return None, False

        top, bottom = 60, 500
        search = cv2.cvtColor(image[top:bottom], cv2.COLOR_RGB2GRAY)

        # Match only the central question-mark stroke first. The upper half of
        # the round bubble is often covered by the scrolling announcement, but
        # this small core remains visible. Coordinates below convert the core
        # match back to the center of the original 70x75 alternate template.
        alternate = next((item for name, item in templates
                          if name == 'story_question_icon_alt.png'), None)
        if alternate is not None:
            core = alternate[16:55, 24:46]
            core_best_score, core_best_center, core_best_scale = 0.0, None, None
            for scale in self.QUESTION_SCALES:
                resized = cv2.resize(
                    core, None, fx=scale, fy=scale,
                    interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
                result = cv2.matchTemplate(search, resized, cv2.TM_CCOEFF_NORMED)
                _, score, _, location = cv2.minMaxLoc(result)
                if score > core_best_score:
                    core_best_score = score
                    core_best_center = (
                        int(round(location[0] + 11 * scale)),
                        int(round(top + location[1] + 21 * scale)),
                    )
                    core_best_scale = scale
            if core_best_score >= 0.72:
                logger.info(
                    f'[新手剧情] 问号核心匹配得分: {core_best_score:.3f}, '
                    f'位置: {core_best_center}, 缩放: {core_best_scale:.2f}'
                )
                return core_best_center, True

        best_score, best_center, best_name, best_scale = 0.0, None, None, None
        for name, template in templates:
            for scale in self.QUESTION_SCALES:
                resized = cv2.resize(
                    template, None, fx=scale, fy=scale,
                    interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
                height, width = resized.shape
                result = cv2.matchTemplate(search, resized, cv2.TM_CCOEFF_NORMED)
                _, score, _, location = cv2.minMaxLoc(result)
                if score > best_score:
                    best_score = score
                    best_center = (
                        location[0] + width // 2,
                        top + location[1] + height // 2,
                    )
                    best_name, best_scale = name, scale

        # 低于及格线的命中（实测 0.54~0.67 分全是场景高光/公告文字误报，
        # 如曾反复点击的 (1058, 128)）直接丢弃。
        if best_score < self.QUESTION_FALLBACK_SCORE:
            return None, False
        # 滚动公告/弹幕区域的兜底命中无论得分都按禁点区丢弃，
        # 与三点气泡识别保持一致。
        if self._in_danmaku_forbidden_area(best_center):
            return None, False

        # Dynamic characters can cover most of the bubble background. The
        # fallback never reports "confident": it still needs the fresh-frame
        # stability check before any click.
        logger.info(
            f'[新手剧情] 问号图标兜底匹配得分: {best_score:.3f}, 位置: {best_center}, '
            f'模板: {best_name}, 缩放: {best_scale:.2f}'
        )
        return best_center, False

    def find_question_center(self, image):
        """兼容旧接口：只返回问号中心坐标。"""
        return self.find_question_candidate(image)[0]

    def _click_story_control(self, target, message, action=None):
        """等待后重新识别动态控件，并点击最新坐标。"""
        if not self.appear(target, interval=0.8):
            return False
        self._wait_before_recognition_click()
        self.screenshot()
        if not self.appear(target, interval=None):
            logger.info(f'[新手剧情] 等待后 {target.name} 已移动或消失，跳过失效点击')
            return False
        self.click(action or target)
        self.device.click_record_clear()
        logger.info(message)
        return True

    def _click_danmaku_eye(self):
        """识别被弹幕遮挡的眼睛，并点击弹幕下方的动态安全坐标。"""
        target = self.I_STORY_EYE_ICON_DANMAKU
        if not self.appear(target, interval=0.8):
            return False
        self._wait_before_recognition_click()
        self.screenshot()
        if not self.appear(target, interval=None):
            logger.info('[新手剧情] 等待后弹幕遮挡的眼睛已移动或消失，跳过失效点击')
            return False
        x, y = target.coord()
        _, _, _, forbidden_bottom = self.DANMAKU_FORBIDDEN_AREA
        safe_y = max(forbidden_bottom + 8, y + 12)
        self.device.click(x, safe_y, control_name=target.name)
        self.device.click_record_clear()
        logger.info(f'[新手剧情] 点击弹幕下方露出的眼睛图标: ({x}, {safe_y})')
        return True

    def _story_disk_safe_point(self, rect):
        """圆盘与公告禁点区重叠时，点击禁点区上方露出的部分，避免点到公告。"""
        x, y, w, h = rect
        forbidden_top = self.DANMAKU_FORBIDDEN_AREA[1]
        forbidden_bottom = self.DANMAKU_FORBIDDEN_AREA[3]
        center_x = x + w // 2
        if y + h <= forbidden_top or y >= forbidden_bottom:
            # 圆盘整体在禁点区之外，直接点中心
            return center_x, y + h // 2
        if y < forbidden_top:
            # 顶部露出在禁点区上方：尽量靠近禁点区上沿（与弹幕安全点的 8px 余量一致），
            # 同时不超出圆盘本体
            click_y = min(forbidden_top - 8, y + h - 6)
        else:
            # 整体落在禁点区内：没有完全安全的位置，尽量点顶边
            click_y = y + 6
        return center_x, max(y + 6, click_y)

    def _click_story_disk(self):
        """识别异想剧情段的圆盘战斗图标，点击避开公告禁点区的位置。

        两条识别路径：下午场景的既有单模板多尺度规则（生产验证过），
        以及掩码多场景匹配（下午 + 夜景两个模板，排除公告带/花瓣/盘外背景）。
        """
        if self._click_story_disk_rule():
            return True
        return self._click_story_disk_multiscene()

    def _click_story_disk_rule(self):
        """下午场景圆盘的既有规则路径（单模板多尺度，无掩码）。"""
        target = self.I_STORY_BATTLE_ICON_DISK
        if not self.appear(target, interval=0.8):
            return False
        self._wait_before_recognition_click()
        self.screenshot()
        if not self.appear(target, interval=None):
            logger.info(f'[新手剧情] 等待后 {target.name} 已移动或消失，跳过失效点击')
            return False
        x, y = self._story_disk_safe_point(target.roi_front)
        self.device.click(x, y, control_name=target.name)
        self.device.click_record_clear()
        logger.info(f'[新手剧情] 点击战斗图标（圆盘）: ({x}, {y})')
        return True

    def _click_story_disk_multiscene(self):
        """掩码多场景匹配路径：下午/夜景模板并行，覆盖各场景圆盘变体。"""
        found = self.find_story_disk(self.device.image)
        if found is None:
            return False
        score, center_x, center_y, radius, name = found
        logger.info(
            f'[新手剧情] 圆盘战斗图标命中: {name} 得分 {score:.3f}, '
            f'中心 ({center_x},{center_y})'
        )
        self._wait_before_recognition_click()
        # 圆盘随角色动画轻微漂移，等待后重新匹配，只接受仍然存在的目标。
        refreshed = None
        for attempt in range(3):
            self.screenshot()
            candidate = self.find_story_disk(self.device.image)
            if candidate is not None:
                if attempt:
                    logger.info(
                        f'[新手剧情] 等待后圆盘位置刷新: '
                        f'({center_x},{center_y}) -> ({candidate[1]},{candidate[2]})'
                    )
                refreshed = candidate
                break
            if attempt < 2:
                sleep(0.15)
        if refreshed is None:
            logger.info('[新手剧情] 等待后圆盘战斗图标已移动或消失，跳过失效点击')
            return False
        _, center_x, center_y, radius, name = refreshed
        x, y = self._story_disk_safe_point(
            (center_x - radius, center_y - radius, radius * 2, radius * 2))
        self.device.click(x, y, control_name='newbie_story_disk_multiscene')
        self.device.click_record_clear()
        logger.info(f'[新手剧情] 点击战斗图标（圆盘·多场景）: ({x}, {y})')
        return True

    def _appear_in_full_screen(self, target):
        """临时把搜索窗扩到全屏后识别，返回是否命中（用后恢复原窗口）。"""
        original_roi = target.roi_back
        target.roi_back = (0, 0, 1280, 720)
        try:
            return self.appear(target, interval=None)
        finally:
            target.roi_back = original_roi

    def _click_full_screen_skip(self):
        """空白兜底前的全屏复扫：跳过按钮换位置后固定窗匹配不到时仍能点住，
        避免剧情被空白点击一句一句磨过去。"""
        if (self._appear_in_full_screen(self.I_STORY_PLAYBACK_PAUSE)
                and self._appear_in_full_screen(self.I_STORY_SKIP_ROUND)):
            self.click(self.I_STORY_SKIP_ROUND)
            self.device.click_record_clear()
            logger.info('[新手剧情] 全屏复扫点击圆形跳过')
            return True
        for target, message in (
            (self.I_CONFIRM_SKIP, '[新手剧情] 全屏复扫点击确认跳过'),
            (self.I_STORY_SKIP_DIALOG, '[新手剧情] 全屏复扫点击对白跳过'),
            (self.I_STORY_SKIP_DIALOG_PINK,
             '[新手剧情] 全屏复扫点击对白跳过（粉色场景）'),
            (self.I_STORY_SKIP_DIALOG_TEXT,
             '[新手剧情] 全屏复扫点击对白跳过（文字）'),
        ):
            if not self._appear_in_full_screen(target):
                continue
            self.click(target)
            self.device.click_record_clear()
            logger.info(message)
            return True
        return False

    def _click_visible_skip_now(self):
        """在当前截图中优先处理跳过，供动态目标等待后再次仲裁。"""
        if self._click_round_story_skip():
            return True
        skip_controls = (
            (self.I_SKIP_BUTTON, '[新手剧情] 优先复查点击剧情跳过'),
            (self.I_CONFIRM_SKIP, '[新手剧情] 优先复查确认跳过'),
            (self.I_STORY_SKIP_DIALOG_TEXT,
             '[新手剧情] 优先复查点击对白跳过（文字）'),
            (self.I_STORY_SKIP_DIALOG, '[新手剧情] 优先复查点击对白跳过'),
            (self.I_STORY_SKIP_DIALOG_PINK,
             '[新手剧情] 优先复查点击对白跳过（粉色场景）'),
        )
        for target, message in skip_controls:
            if not self.appear(target, interval=None):
                continue
            self.click(target)
            self.device.click_record_clear()
            logger.info(message)
            return True
        return False

    def _click_round_story_skip(self):
        """仅在剧情播放控件同时存在时点击圆形跳过，避免误点主页频道。"""
        if not self.appear(self.I_STORY_PLAYBACK_PAUSE, interval=None):
            return False
        if not self.appear(self.I_STORY_SKIP_ROUND, interval=None):
            return False
        self._wait_before_recognition_click()
        self.screenshot()
        if not self.appear(self.I_STORY_PLAYBACK_PAUSE, interval=None):
            return False
        if not self.appear(self.I_STORY_SKIP_ROUND, interval=None):
            return False
        self.click(self.I_STORY_SKIP_ROUND)
        self.device.click_record_clear()
        logger.info('[新手剧情] 播放控件在场，点击圆形跳过')
        return True

    def _find_exploration_battle(self):
        """Use exploration's compact sword templates on the story map."""
        for target in (self.I_STORY_EXPLORATION_BOSS,
                       self.I_STORY_EXPLORATION_BATTLE):
            if not self.appear(target, interval=None):
                continue
            x, y = target.front_center()
            left, top, right, bottom = self.DANMAKU_FORBIDDEN_AREA
            if left <= x <= right and top <= y <= bottom:
                continue
            return target
        return None

    def _click_exploration_battle(self):
        target = self._find_exploration_battle()
        if target is None:
            return False
        old_center = target.front_center()
        self._wait_before_recognition_click()
        # Like exploration's filtered target handling, re-detect in fresh
        # frames instead of clicking coordinates captured before the delay.
        for attempt in range(4):
            self.screenshot()
            if self.is_in_prepare(False) or self.is_in_real_battle(False):
                self.run_general_battle(self._config.general_battle_config)
                return True
            if self._click_visible_skip_now():
                return True
            refreshed = self._find_exploration_battle()
            if refreshed is not None:
                x, y = refreshed.front_center()
                if np.hypot(x - old_center[0], y - old_center[1]) <= 160:
                    # A precise center click cannot randomly land in the
                    # announcement strip when the icon is near its edge.
                    self.device.click(int(x), int(y),
                                      control_name='newbie_story_exploration_sword')
                    logger.info(f'[新手剧情] 复验后点击剧情关卡剑图标: {old_center} -> {(x, y)}')
                    sleep(0.4)
                    return True
            if attempt < 3:
                sleep(0.15)
        logger.info('[新手剧情] 剧情关卡剑图标已移动或消失，跳过失效点击')
        # A target was handled even if it disappeared. Do not fall through to
        # a less-specific icon or a blank-area click in this same frame.
        return True

    def _confirm_back_on_main(self):
        """主页特征命中后延迟复核，防止把剧情过场误判成剧情结束。

        点击剧情入口（气泡/问号/战斗图标）后，过场动画要 1~2s 才盖住
        庭院，期间庭院底栏仍可见；若立刻判定"已回到主页"会提前结束
        任务，调度器随后确保主界面时识别不出剧情页面，会按返回键把
        刚点进去的剧情退出去（2026-12-05 实机复现：点气泡 0.27s 后即
        判结束，剧情随即被 GotoMain 的返回圆圈点击退出）。
        复核期间出现跳过控件或庭院特征消失（过场/加载盖住庭院）视为
        剧情继续，交回主循环处理；连续多帧稳定在庭院才确认结束。
        """
        for _ in range(self.MAIN_CONFIRM_ATTEMPTS):
            sleep(self.MAIN_CONFIRM_INTERVAL)
            self.screenshot()
            if self._click_visible_skip_now():
                logger.info('[新手剧情] 复核期间出现跳过控件，视为剧情继续')
                return False
            on_main = (self.appear(self.I_CHECK_MAIN, interval=None)
                       or self.appear(self.I_STORY_CHECK_MAIN_NEWBIE, interval=None))
            if not on_main:
                logger.info('[新手剧情] 复核期间主页特征消失，视为剧情过场继续')
                return False
        return True

    def handle_once(self):
        """处理一帧；返回 True 表示识别并执行了动作。"""
        self.screenshot()

        # 探索章节面板中的问号和眼睛属于关卡单位，不是剧情控件。
        # 自动接力时先返回主页，再由下一帧判断是否出现真正的剧情交互。
        if self.appear(self.I_CHECK_EXPLORATION):
            logger.info('[新手剧情] 检测到探索页面，先返回主页再运行新手剧情')
            self.goto_page(page_main)
            sleep(2.0)
            return True

        # 战斗状态优先于剧情图标。战斗画面中的特效、文字可能与问号模板相似，
        # 若先处理剧情图标，会持续误点而无法交给通用战斗流程。
        if self.is_in_prepare(False) or self.is_in_real_battle(False):
            logger.info('[新手剧情] 检测到新手战斗，接管通用战斗')
            self.run_general_battle(self._config.general_battle_config)
            return True

        controls = (
            (self.I_SKIP_BUTTON, '[新手剧情] 点击剧情跳过', None),
            (self.I_CONFIRM_SKIP, '[新手剧情] 点击确认跳过', None),
            (self.I_STORY_SKIP_DIALOG_TEXT,
             '[新手剧情] 点击对白跳过（文字）', None),
            (self.I_STORY_SKIP_DIALOG, '[新手剧情] 点击对白跳过', None),
            (self.I_STORY_SKIP_DIALOG_PINK,
             '[新手剧情] 点击对白跳过（粉色场景）', None),
            (self.I_STORY_NEXT_TRACK, '[新手剧情] 点击剧情下一曲', None),
            (self.I_STORY_BATTLE_ICON, '[新手剧情] 点击新手剧情战斗图标', None),
            (self.I_STORY_BATTLE_ICON_ALT,
             '[新手剧情] 点击新手剧情战斗图标（备选样式）', None),
            (self.I_STORY_BATTLE_ICON_PURPLE,
             '[新手剧情] 点击新手剧情战斗图标（紫色场景）', None),
            (self.I_STORY_BATTLE_ICON_DISK,
             '[新手剧情] 点击战斗图标（圆盘）', None),
            (self.I_STORY_BATTLE_ICON_DANMAKU,
             '[新手剧情] 点击弹幕遮挡的战斗图标',
             self.C_STORY_BATTLE_DANMAKU_SAFE),
            (self.I_STORY_EYE_ICON_DANMAKU,
             '[新手剧情] 点击弹幕遮挡的眼睛图标', None),
            (self.I_STORY_EYE_ICON, '[新手剧情] 点击眼睛剧情图标', None),
            (self.I_STORY_EYE_ICON_CORE,
             '[新手剧情] 点击眼睛剧情图标（背景无关）', None),
            (self.I_STORY_QUESTION_ICON, '[新手剧情] 点击问号剧情图标', None),
            (self.I_STORY_QUESTION_ICON_ALT,
             '[新手剧情] 点击问号剧情图标（备选样式）', None),
            (self.I_STORY_QUESTION_ICON_GOLD,
             '[新手剧情] 点击问号剧情图标（金环样式）', None),
        )

        if self._click_story_control(*controls[0]):
            return True

        if self._click_round_story_skip():
            return True

        if self.ocr_appear_click(self.O_STORY_SKIP, interval=0.8):
            self.device.click_record_clear()
            logger.info('[新手剧情] OCR 识别点击剧情跳过')
            return True

        # 确认跳过与对白跳过同样优先于主页结束判断。
        for control in controls[1:5]:
            if self._click_story_control(*control):
                return True

        ellipsis = self.find_ellipsis_center(self.device.image)
        if ellipsis is not None:
            self._wait_before_recognition_click()
            self.screenshot()
            # 跳过按钮可能在等待三点期间出现。最新帧中只要同时存在，
            # 必须先点跳过，不能继续使用三点分支。
            if self._click_visible_skip_now():
                return True
            if self.ocr_appear_click(self.O_STORY_SKIP, interval=0.8):
                self.device.click_record_clear()
                logger.info('[新手剧情] 优先复查 OCR 点击剧情跳过')
                return True
            if self.ocr_appear_click(self.O_STORY_SKIP_DIALOG, interval=0.8):
                self.device.click_record_clear()
                logger.info('[新手剧情] 优先复查 OCR 点击对白区跳过')
                return True
            refreshed_ellipsis = self.find_ellipsis_center(self.device.image)
            if refreshed_ellipsis is None:
                logger.info('[新手剧情] 等待后剧情三点气泡已移动或消失，跳过失效点击')
                return False
            self.device.click(*refreshed_ellipsis, control_name='newbie_story_ellipsis_dots')
            self.device.click_record_clear()
            logger.info(
                f'[新手剧情] 点击剧情三点气泡，刷新后位置: {refreshed_ellipsis}'
                f'（原 {ellipsis}）'
            )
            return True

        if self._click_story_control(self.I_STORY_ELLIPSIS,
                                     '[新手剧情] 点击剧情三点气泡'):
            return True

        if self._click_exploration_battle():
            return True

        # 沿用探索任务的 page_main 页面标志。剧情气泡和跳过均不存在时，
        # 返回主页代表本轮新手剧情已经结束，不再执行空白区域点击。
        # 缘初新手庭院与默认庭院模板差异大，补充专用识别并联判断。
        # 主页判定命中后须延迟复核：剧情入口点击后的过场动画期间庭院
        # 底栏仍可见，立刻结束会让调度器把刚进入的剧情退出去。
        if self.appear(self.I_CHECK_MAIN) or self.appear(self.I_STORY_CHECK_MAIN_NEWBIE):
            if not self._confirm_back_on_main():
                return True
            logger.info('[新手剧情] 已回到主页且无剧情控件，新手剧情结束')
            self.set_next_run(task='NewbieStory', success=True, finish=True)
            raise TaskEnd('NewbieStory returned to main page')

        for control in controls[4:]:
            if control[0] is self.I_STORY_EYE_ICON_DANMAKU:
                if self._click_danmaku_eye():
                    return True
                continue
            if control[0] is self.I_STORY_BATTLE_ICON_DISK:
                if self._click_story_disk():
                    return True
                continue
            if self._click_story_control(*control):
                return True

        question, _ = self.find_question_candidate(self.device.image)
        if question is not None:
            self._wait_before_recognition_click()
            refreshed_question = None
            # The icon and characters are continuously animated. A single
            # post-delay frame can temporarily score below the threshold, so
            # sample a short burst and accept only a nearby stable candidate.
            # 首帧候选可能是低分误报：新帧命中本身高分可信时直接接受，
            # 不再因锚点偏移把 0.9+ 的真问号连续拒绝。
            for attempt in range(5):
                self.screenshot()
                candidate, confident = self.find_question_candidate(self.device.image)
                if candidate is not None:
                    movement = float(np.hypot(
                        candidate[0] - question[0],
                        candidate[1] - question[1],
                    ))
                    if movement <= 160:
                        refreshed_question = candidate
                        break
                    if confident:
                        refreshed_question = candidate
                        logger.info(
                            f'[新手剧情] 问号高分命中直接接受: {candidate}'
                            f'（原候选 {question}，偏移 {movement:.1f}px）'
                        )
                        break
                    logger.warning(
                        f'[新手剧情] 问号候选位置偏移 {movement:.1f}px: '
                        f'{question} -> {candidate}，换新帧重试'
                    )
                if attempt < 4:
                    sleep(0.15)
            if refreshed_question is None:
                logger.info('[新手剧情] 五帧复验期间问号已移动或消失，跳过失效点击')
                return False
            self.device.click(*refreshed_question, control_name='newbie_story_question_multiscale')
            self.device.click_record_clear()
            logger.info(
                f'[新手剧情] 点击问号图标，刷新后位置: {refreshed_question}'
                f'（原 {question}）'
            )
            return True

        # 空白兜底前全屏复扫各跳过控件：按钮随对白框布局换位置后，
        # 固定搜索窗匹配不到时剧情会被空白点击一句一句磨过去。
        if self._click_full_screen_skip():
            return True

        # 空白兜底前的 OCR 兜底：以上模板层（含全屏复扫）全部落空时，按
        # 文字找“跳过”。OCR 只认文字、与场景背景无关，是模板之外的通用
        # 识别层；确认弹窗的文字同在该窗口内，可顺带兜底。走到这里说明
        # 本帧没有任何可识别剧情控件，即便误匹配到对白文字，点击也等效
        # 于推进对白，与随后的空白点击同效。
        if self.ocr_appear_click(self.O_STORY_SKIP_DIALOG, interval=0.8):
            self.device.click_record_clear()
            logger.info('[新手剧情] OCR 识别点击对白区跳过')
            return True

        if self.click(self.C_STORY_BLANK, interval=1.2):
            self.device.click_record_clear()
            logger.info('[新手剧情] 未识别到剧情控件，点击空白区域并检查下一帧')
            return True

        return False

    def run(self):
        logger.hr('新手剧情')
        limit = self._config.newbie_story_config.run_time
        deadline = datetime.now() + timedelta(
            hours=limit.hour, minutes=limit.minute, seconds=limit.second
        )

        while datetime.now() < deadline:
            if not self.handle_once():
                sleep(0.5)

        self.set_next_run(task='NewbieStory', success=True, finish=True)
        raise TaskEnd('NewbieStory run time reached')
