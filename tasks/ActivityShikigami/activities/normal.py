from tasks.ActivityShikigami.assets import ActivityShikigamiAssets as GameUiAssets
"""当期爬塔独有页面与执行逻辑。"""

from datetime import datetime
import random
import re
import time

import cv2
import numpy as np

from module.exception import GameStuckError
from module.logger import logger
from tasks.ActivityShikigami.base_act import ActivityResourceNotEnough
import tasks.ActivityShikigami.page as pages


class PassReviewTriggered(Exception):
    """进入门票战斗时弹出评审挑战页, 需先处理评审挑战。"""


class NormalClimbAct:
    """体力、门票、首领和百体四种爬塔战斗。"""

    CLIMB_OCR_REDIRECT_AFTER_CORRECTIONS = 5
    # 门票页剩余数 OCR 硬上限: 门票最多四位(体力门票/大额囤票), 超过四位必为误识别。
    PASS_OCR_MAX_DIGITS = 4
    # 新版门票页(绮想之夜)小游戏从进入到返回门票页的总时限。
    PASS_SIDE_GAME_TIMEOUT = 60
    # 绘制符文页画布内仅含虚线图案的安全区域(全屏坐标 x0, y0, x1, y1), 避开标题/提示/按钮。
    PASS_DRAW_CANVAS = (300, 170, 930, 545)
    # 单段虚线的最小像素面积, 低于此值视为噪点。
    PASS_DRAW_MIN_DASH_AREA = 25
    # 相邻虚线端点距离小于该值时合并为同一条描线。
    PASS_DRAW_MERGE_DIST = 26.0
    # 描线采样步长(px)与步间停留(ms); 4px/10ms 接近手绘速度。
    PASS_DRAW_STEP = 4.0
    PASS_DRAW_MOVE_WAIT = (6, 12)
    # minitouch 每次发送的指令数, 避免单包容积过大导致时序堆积。
    PASS_DRAW_CHUNK = 20
    # 当前门票页是否为无简单/困难选择器的新版界面。
    _pass_new_ui = False

    def run_boss(self):
        logger.hr('开始活动: 首领', 1)
        self._run_climb_type('boss')

    def run_climb(self):
        logger.hr('开始活动: 爬塔', 1)
        for action_type in self.conf.general_config.climb_sequence_v:
            if self.time_limit_reached():
                return
            if action_type in ('pass_easy', 'pass_hard'):
                self._run_climb_type('pass', pass_mode=action_type[5:])
            else:
                self._run_climb_type(action_type)

    def _run_climb_type(self, action_type: str, pass_mode: str = None):
        if action_type == 'pass':
            # 由通用页面 1 进入门票爬塔，统一读取两种难度共用的门票。
            if self._handle_pass_review_challenge():
                logger.info('[爬塔] 已处理评审挑战, 继续门票流程')
            self.goto_page(pages.page_climb_pass)
            remain = self._read_shared_climb_tickets()
            self._pass_new_ui = self._detect_pass_new_ui()
            if self._pass_new_ui:
                logger.info('[爬塔] 门票页为新版界面(无简单/困难选择), 单票消耗')
            # 指定难度时只执行当前分支；兼容原有内部调用。
            for pass_mode in ((pass_mode,) if pass_mode else ('hard', 'easy')):
                pass_limit = self.conf.general_config.pass_limit_for(pass_mode)
                if pass_limit <= 0:
                    logger.info(f'[爬塔] 跳过门票模式 {pass_mode}: 次数限制为 0')
                    continue
                if self.time_limit_reached():
                    return
                required = 5 if pass_mode == 'hard' and not self._pass_new_ui else 1
                if remain < required:
                    logger.info(f'[爬塔] 跳过门票模式 {pass_mode}: 剩余门票={remain}, 需要={required}')
                    continue
                self._run_climb_branch(action_type, pass_mode=pass_mode)
                # 两种难度共用门票，前一分支消耗后更新余量再筛选下一分支。
                remain = self._read_shared_climb_tickets()
            self.current_pass_mode = None
            return

        self._run_climb_branch(action_type)

    def _ocr_climb_count_strict(self, rule, name: str, counter: bool = False) -> int:
        """
        爬塔次数类资源通用严格 OCR, 按 name 取对应基准。

        全局 Digit.after_process 会把 QL/B/? 等杂字符映射或过滤成数字,
        低置信度兜底又放行含数字的脏结果, 于是 98 可能被读成 398。
        这里直接取原始识别文本中唯一一段连续数字(容忍 K97/·3 这类噪声),
        位数不超过硬上限, 有基准时还要求数值/位数不超过上一轮(只减不增)。
        counter=True 时按 DigitCounter 的 "已用/总数" 取剩余项。
        校验失败时采用上一轮减本次消耗, 交给现有修正链正常记账。
        """
        previous = self.climb_consumable_count[name]
        pending = self.climb_pending_consumption[name]
        expected = max(previous - pending, 0) if previous >= 0 else 0

        image = rule.crop(self.device.image, rule.roi)
        image = rule.pre_process(image)
        result, score = rule.model.ocr_single_line(image)

        raw = str(result).strip()
        segments = re.findall(r'[0-9]+', raw)
        # 进入时无基准可交叉验证, 用宽松阈值接住低置信度的噪声数字;
        # 有基准时用正常阈值, 避免把脏结果当作可信计数。
        threshold = rule.min_score if previous < 0 else rule.score

        if counter:
            valid = (
                score >= threshold
                and len(segments) == 2
                and len(segments[0]) <= self.PASS_OCR_MAX_DIGITS
                and len(segments[1]) <= self.PASS_OCR_MAX_DIGITS
                and 0 <= int(segments[0]) <= int(segments[1])
            )
            parsed = int(segments[1]) - int(segments[0]) if valid else 0
        else:
            valid = (
                score >= threshold
                and len(segments) == 1
                and 0 < len(segments[0]) <= self.PASS_OCR_MAX_DIGITS
            )
            parsed = int(segments[0]) if valid else 0
            if valid and len(segments[0]) > 1 and parsed == 0:
                # 全零多位数(如 "00")必为误读, 不当作合法计数
                valid = False

        if valid and previous >= 0:
            valid = parsed <= previous and len(str(parsed)) <= len(str(previous))

        if not valid:
            logger.warning(
                f'[爬塔] {name} OCR 严格校验拒绝: 原始="{result}", '
                f'置信度={score:.2f}, 之前={previous}, 采用={expected}'
            )
            return expected

        return parsed

    def _read_shared_climb_tickets(self):
        self.screenshot()
        if self.appear(self.I_ORCHI_SELECT_NONE):
            self.climb_consumable_count['pass'] = 0
            self.climb_pending_consumption['pass'] = 0
            self.climb_ocr_correction_rounds['pass'] = 0
            logger.info(
                '[爬塔] 门票式神未选择，跳过全部门票模式'
            )
            return 0
        return self._update_climb_consumable_count(
            'pass', self._ocr_climb_count_strict(self.O_REMAIN_PASS, 'pass'))

    def _run_climb_branch(self, action_type: str, pass_mode: str = None):
        logger.hr(f'开始爬塔类型: {action_type}', 2)
        self.current_action_type = action_type
        self.current_pass_mode = pass_mode
        destination = getattr(pages, f'page_climb_{action_type}')
        self.goto_page(destination)
        self._pass_new_ui = False
        if pass_mode is not None or action_type == 'pass':
            self._pass_new_ui = self._detect_pass_new_ui()
        if pass_mode is not None:
            if self._pass_new_ui:
                logger.info('[爬塔] 门票页为新版界面, 跳过难度切换与阵容锁定同步')
            else:
                self._sync_pass_difficulty(pass_mode)
        if not self._pass_new_ui:
            self._sync_climb_team_lock(action_type)

        while True:
            if pass_mode is not None:
                mode_limit = self.conf.general_config.pass_limit_for(pass_mode)
                if self.pass_action_count[pass_mode] >= mode_limit:
                    logger.info(
                        f'[爬塔] {pass_mode} 门票模式次数已达上限: '
                        f'{self.pass_action_count[pass_mode]}/{mode_limit}'
                    )
                    return
            self.screenshot()
            if pages.handle_activity_close(self):
                continue
            if action_type == 'pass' and self._handle_pass_review_challenge():
                continue
            if action_type == 'pass' and self.appear(self.I_UI_REWARD):
                # 小游戏结算奖励弹窗会延迟约 1 秒弹出, 兜底直接关闭, 避免被识别为活动主页后绕路卡 15 秒。
                self.click(self.C_UI_REWARD, interval=0)
                self.device.click_record_clear()
                logger.info('[爬塔] 奖励弹窗: 点击关闭')
                continue
            if self.appear_then_click(
                self.I_AUTOFIGHT,
                action=self.C_RANDOM_CLOSE_AUTOFIGHT,
                interval=1,
            ):
                continue
            current_page = self.get_current_page()
            if current_page is not None:
                self.clear_unknown_page_state()
            if current_page == destination:
                # 五倍卷只支持普通体力战斗，门票等分支不读取也不切换。
                if action_type == 'ap':
                    self._sync_climb_penta_pass()
                if not self.prepare_next_action(action_type):
                    return
                self._handle_climb_drink_break()
                try:
                    self._run_climb_action(action_type, destination)
                except ActivityResourceNotEnough:
                    branch = f'/{pass_mode}' if pass_mode else ''
                    logger.info(
                        f'[爬塔] 资源已耗尽: {action_type}{branch}'
                    )
                    # 困难门票不足时关闭提示，仅结束困难分支，随后可执行简单模式。
                    self.screenshot()
                    if self.appear_then_click(GameUiAssets.I_ACTIVITY_GENERAL_CLOSE_RED, interval=0):
                        self.device.click_record_clear()
                    return
                continue
            if current_page in (pages.page_battle_prepare, pages.page_battle):
                self.run_general_battle(
                    self.battle_config(action_type),
                    battle_key=f'activity_{action_type}',
                )
                continue
            if current_page == pages.page_reward:
                self.click(self._battle_settlement_click(), interval=1.5)
                continue
            if current_page is None:
                # 聊天面板等浮层盖住左上角页面标志时识别失败, 先收面板再走超时兜底
                if self.handle_unknown_page_fallback():
                    continue
                time.sleep(0.5)
                continue
            self.goto_page(destination)

    def _run_pass_side_game(self) -> bool:
        """新版门票页主按钮为绘制/答题时执行小游戏并返回门票页。

        Returns:
            bool: True 表示本次行动走的是小游戏分支, 已处理(或尝试处理)完毕。
        """
        self.screenshot()
        if self.appear(self.I_UI_REWARD):
            # 完美达成/答题结算后的获得奖励弹窗, 先点空白关闭再判断按钮。
            self.click(self.C_UI_REWARD, interval=0)
            logger.info('[爬塔] 小游戏奖励弹窗: 点击关闭')
            return True
        if self.appear(self.I_PASS_DRAW):
            button, kind, label = self.I_PASS_DRAW, 'draw', '绘制符文'
        elif self.appear(self.I_PASS_QUIZ):
            button, kind, label = self.I_PASS_QUIZ, 'quiz', '趣味问答'
        else:
            return False

        logger.hr(f'门票小游戏: {label}', 2)
        self.click(button, interval=0)
        self.device.click_record_clear()
        deadline = time.monotonic() + self.PASS_SIDE_GAME_TIMEOUT
        title_rule = self.I_DRAW_TITLE if kind == 'draw' else self.I_QUIZ_TITLE
        self.screenshot()
        if self.wait_until_appear(title_rule, wait_time=6):
            if kind == 'draw':
                self._play_pass_draw(deadline)
            else:
                self._play_pass_quiz(deadline)
        else:
            logger.warning(f'[爬塔] 点击后未进入{label}界面')
        if self._leave_pass_side_pages(deadline):
            self._record_climb_consumption('pass')
            logger.info(f'[爬塔] {label}结束, 已返回门票页')
        elif self.appear(self.I_REVIEW_TITLE):
            self._record_climb_consumption('pass')
            logger.info(f'[爬塔] {label}结束, 进入评审挑战')
        else:
            logger.warning(f'[爬塔] {label}未确认返回门票页')
        return True

    def _play_pass_draw(self, deadline: float) -> None:
        """识别画布虚线并自行描线, 随后提交完成; 转场后的动画/结算交给退出流程。"""
        strokes = self._wait_pass_draw_strokes(deadline)
        if strokes:
            logger.info(f'[爬塔] 绘制符文: 识别到 {len(strokes)} 条描线, 开始自行绘制')
            self._trace_pass_draw_strokes(strokes)
            next_finish_at = time.monotonic() + 1.5
        else:
            logger.warning('[爬塔] 绘制符文: 未识别到图案虚线, 等待自动绘制')
            next_finish_at = time.monotonic() + 12
        finish_clicks = 0
        while time.monotonic() < deadline:
            self.screenshot()
            if not self.appear(self.I_DRAW_TITLE):
                return
            if self.appear(self.I_DONE_CLOSE) or self.appear(self.I_DONE_TITLE):
                return
            if self.appear(self.I_ANIM_SKIP):
                self.appear_then_click(self.I_ANIM_SKIP, interval=1.5)
                continue
            if time.monotonic() >= next_finish_at and self.appear(self.I_DRAW_FINISH):
                self.click(self.I_DRAW_FINISH, interval=0)
                finish_clicks += 1
                next_finish_at = time.monotonic() + 5
                logger.info(f'[爬塔] 绘制符文: 点击完成 {finish_clicks}/3')
                if finish_clicks >= 3:
                    return
            time.sleep(0.3)

    def _wait_pass_draw_strokes(self, deadline: float, wait_time: float = 6.0) -> list:
        """在绘制页轮询截图直到能提取出稳定图案虚线, 返回描线路径列表。"""
        end = min(deadline, time.monotonic() + wait_time)
        previous = None
        while True:
            self.screenshot()
            if not self.appear(self.I_DRAW_TITLE):
                return []
            strokes = self._extract_pass_draw_strokes(self.device.image)
            if strokes:
                # 连续两帧笔画数一致才认为画布展开完成, 避免描到未显示完整的面板。
                if previous is not None and abs(len(strokes) - len(previous)) <= 1:
                    return strokes
                previous = strokes
            else:
                previous = None
            if time.monotonic() >= end:
                if previous:
                    logger.warning('[爬塔] 绘制符文: 画布未稳定, 使用首次识别的描线')
                else:
                    logger.warning('[爬塔] 绘制符文: 画布内未找到深色虚线图案')
                return previous or []
            time.sleep(0.4)

    def _extract_pass_draw_strokes(self, image) -> list:
        """从绘制符文页截图提取虚线图案并合并为描线路径(全屏坐标点列)。

        画布内每段虚线是一个独立连通域, 取主轴方向中心线后按最近端点合并成连续笔画。
        """
        if image is None or getattr(image, 'shape', None) is None:
            return []
        height, width = image.shape[:2]
        if height < 720 or width < 1280:
            return []
        x0, y0, x1, y1 = self.PASS_DRAW_CANVAS
        sub = image[y0:y1, x0:x1, :3].astype(np.int32)
        # 虚线为深灰低饱和, 画布浅粉底与淡粉水印均高于亮度阈值; 用通道极差避免依赖 RGB/BGR 顺序。
        gray = sub.mean(axis=2)
        spread = sub.max(axis=2) - sub.min(axis=2)
        mask = ((gray < 160) & (spread < 45)).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
        dashes = []
        for index in range(1, count):
            if stats[index, cv2.CC_STAT_AREA] < self.PASS_DRAW_MIN_DASH_AREA:
                continue
            ys, xs = np.where(labels == index)
            pts = np.column_stack([xs, ys]).astype(np.float64)
            center = pts.mean(axis=0)
            if len(pts) > 2:
                cov = np.cov((pts - center).T)
                values, vectors = np.linalg.eigh(cov)
                direction = vectors[:, int(np.argmax(values))]
            else:
                direction = np.array([1.0, 0.0])
            projection = (pts - center) @ direction
            order = np.argsort(projection)
            bins = np.array_split(order, min(4, len(pts)))
            line = [pts[group].mean(axis=0) for group in bins if len(group)]
            if (line[0] - center) @ direction > (line[-1] - center) @ direction:
                line.reverse()
            dashes.append([point + np.array([x0, y0]) for point in line])
        if len(dashes) < 2 or len(dashes) > 400:
            return []
        strokes = self._merge_pass_draw_strokes(dashes)
        result = []
        for stroke in strokes:
            points = self._resample_pass_draw_stroke(stroke)
            if len(points) >= 2:
                result.append(points)
        return result

    @classmethod
    def _merge_pass_draw_strokes(cls, dashes: list) -> list:
        """按端点最近距离贪心合并虚线中心线, 距离超过阈值的保留为独立笔画。"""
        strokes = [list(dash) for dash in dashes]
        while len(strokes) > 1:
            best = None
            for i in range(len(strokes)):
                for j in range(i + 1, len(strokes)):
                    for a in (0, -1):
                        for b in (0, -1):
                            dist = float(np.linalg.norm(strokes[i][a] - strokes[j][b]))
                            if dist < cls.PASS_DRAW_MERGE_DIST and (best is None or dist < best[0]):
                                best = (dist, i, j, a, b)
            if best is None:
                break
            _, i, j, a, b = best
            first, second = strokes[i], strokes[j]
            if a == 0:
                first = first[::-1]
            if b == -1:
                second = second[::-1]
            strokes[i] = first + second
            strokes.pop(j)
        return strokes

    @classmethod
    def _resample_pass_draw_stroke(cls, line: list) -> list:
        """按固定步长重采样折线为触摸点列, 相邻点距离不超过步长。"""
        pts = [np.asarray(p, dtype=np.float64) for p in line]
        out = [pts[0]]
        for point in pts[1:]:
            prev = out[-1]
            segment = float(np.linalg.norm(point - prev))
            if segment < 1e-6:
                continue
            steps = max(1, int(np.ceil(segment / cls.PASS_DRAW_STEP)))
            for k in range(1, steps + 1):
                q = prev + (point - prev) * (k / steps)
                if np.linalg.norm(q - out[-1]) >= 1.0:
                    out.append(q)
        return out

    def _trace_pass_draw_strokes(self, strokes: list) -> None:
        """沿描线路径在画布上执行触摸绘制。"""
        method = self.device.config.script.device.control_method
        if method == 'minitouch':
            self._trace_pass_draw_minitouch(strokes)
        else:
            self._trace_pass_draw_swipe(strokes)

    def _trace_pass_draw_minitouch(self, strokes: list) -> None:
        """minitouch 连续 move 指令描线, 手指在单条笔画内不抬起。"""
        builder = self.device.minitouch_builder
        released = False
        try:
            for index, stroke in enumerate(strokes, 1):
                points = [(int(round(x)), int(round(y))) for x, y in stroke]
                if len(points) < 2:
                    continue
                builder.clear()
                builder.down(*points[0]).commit()
                self.device.minitouch_send()
                pending = 0
                for point in points[1:]:
                    builder.move(*point).commit().wait(random.randint(*self.PASS_DRAW_MOVE_WAIT))
                    pending += 1
                    if pending >= self.PASS_DRAW_CHUNK:
                        self.device.minitouch_send()
                        pending = 0
                if pending:
                    self.device.minitouch_send()
                builder.move(*points[-1]).commit().wait(30)
                builder.up().commit()
                self.device.minitouch_send()
                builder.clear()
                logger.info(f'[爬塔] 绘制符文: 描线 {index}/{len(strokes)}, 采样点={len(points)}')
                time.sleep(0.05)
            released = True
        finally:
            if not released:
                try:
                    builder.clear()
                    builder.up().commit()
                    self.device.minitouch_send()
                except Exception as exc:
                    logger.warning(f'[爬塔] 绘制符文: 兜底抬笔失败: {exc}')

    def _trace_pass_draw_swipe(self, strokes: list) -> None:
        """非 minitouch 通道降级为分段 swipe 描线。"""
        for index, stroke in enumerate(strokes, 1):
            points = [(int(round(x)), int(round(y))) for x, y in stroke]
            coarse = points[::6]
            if coarse[-1] != points[-1]:
                coarse.append(points[-1])
            for start, end in zip(coarse[:-1], coarse[1:]):
                self.device.swipe(
                    start, end, duration=(0.02, 0.05),
                    control_name='ClimbDraw', distance_check=False,
                )
            logger.info(f'[爬塔] 绘制符文: 描线 {index}/{len(strokes)}, 采样点={len(points)}')

    def _play_pass_quiz(self, deadline: float) -> None:
        """作答趣味问答: 选项1答错时选项2必为正确答案, 确认未生效时重试而不退出答题。"""
        for index, option in enumerate((self.C_QUIZ_OPTION_1, self.C_QUIZ_OPTION_2), 1):
            if time.monotonic() >= deadline:
                return
            self.screenshot()
            if not self.appear(self.I_QUIZ_TITLE):
                return
            self.click(option, interval=0)
            time.sleep(0.4)
            attempt = 0
            while time.monotonic() < deadline:
                attempt += 1
                self.screenshot()
                if not self.appear(self.I_QUIZ_TITLE):
                    logger.info(f'[爬塔] 趣味问答: 选项{index} 已离开答题页')
                    return
                self.click(self.C_QUIZ_CONFIRM, interval=0)
                result = self._wait_pass_quiz_feedback()
                logger.info(f'[爬塔] 趣味问答: 选项{index} 第{attempt}次确认 -> {result}')
                if result == 'wrong' and index == 1:
                    break  # 选项1答错, 改选选项2
                if result in ('done', 'ticket', 'review'):
                    return
                # unknown 或选项2仍判错: 确认未点到/反馈延迟或旧红叉残留, 重选当前选项再确认
                if result == 'wrong' or attempt >= 2:
                    self.click(option, interval=0)
                    time.sleep(0.4)
                time.sleep(0.3)

    def _wait_pass_quiz_feedback(self, timeout: float = 3.5) -> str:
        """等待确认答案后的反馈: 先判成功结算再判答错, 避免旧红叉残留误判为错。"""
        deadline = time.monotonic() + timeout
        while True:
            self.screenshot()
            if self.appear(self.I_REVIEW_TITLE):
                return 'review'
            if self.appear(self.I_DONE_TITLE) or self.appear(self.I_DONE_CLOSE):
                return 'done'
            if self.appear(self.I_UI_REWARD):
                return 'done'
            if self.appear(self.I_PAGE_CHECK_BATTLE_PASS):
                return 'ticket'
            if self.appear(self.I_QUIZ_WRONG) or self.appear(self.I_QUIZ_OPTION_WRONG):
                return 'wrong'
            if time.monotonic() >= deadline:
                return 'unknown'
            time.sleep(0.3)

    def _leave_pass_side_pages(self, deadline: float) -> bool:
        """跳过动画、关闭结算/答题/绘制页与奖励弹窗, 直到回到门票页。"""
        reward_seen = False
        while time.monotonic() < deadline:
            self.screenshot()
            if self.appear(self.I_UI_REWARD):
                reward_seen = True
                # 奖励弹窗遮罩仍会命中门票页左上标志, 必须先关弹窗再判断回门票页。
                if self.click(self.C_UI_REWARD, interval=1.5):
                    logger.info('[爬塔] 小游戏奖励弹窗: 点击关闭')
                time.sleep(0.2)
                continue
            if self.appear(self.I_PAGE_CHECK_BATTLE_PASS):
                if reward_seen:
                    return True
                # 小游戏结算后奖励弹窗约 1 秒后才弹出, 首次见到门票页时停留确认一次。
                time.sleep(1.4)
                self.screenshot()
                if self.appear(self.I_UI_REWARD):
                    continue
                return True
            if self.appear(self.I_REVIEW_TITLE):
                return False
            if self.appear(self.I_DONE_TITLE) or self.appear(self.I_DONE_CLOSE):
                if self.appear_then_click(self.I_DONE_CLOSE, interval=1.5):
                    logger.info('[爬塔] 小游戏结算页: 点击关闭红叉')
                continue
            if self.appear(self.I_ANIM_SKIP):
                if self.appear_then_click(self.I_ANIM_SKIP, interval=1.5):
                    logger.info('[爬塔] 绘制动画: 点击跳过')
                continue
            if self.appear(self.I_QUIZ_TITLE):
                if self.appear_then_click(self.I_MG_CLOSE, interval=1.5):
                    logger.info('[爬塔] 趣味问答: 点击关闭红叉')
                continue
            if self.appear(self.I_DRAW_TITLE):
                if self.appear_then_click(self.I_MG_CLOSE, interval=1.5):
                    logger.info('[爬塔] 绘制符文: 点击关闭红叉')
                continue
            time.sleep(0.3)
        return False

    def _handle_pass_review_challenge(self) -> bool:
        """识别评审挑战页(童心满触发): 点击挑战开打并返回门票页。"""
        self.screenshot()
        if not self.appear(self.I_REVIEW_TITLE):
            return False
        logger.hr('门票评审挑战', 2)
        self.current_action_type = 'pass'
        if self._enter_pass_review_battle():
            self.run_general_battle(
                self.battle_config('pass'),
                battle_key='activity_pass',
            )
        else:
            logger.warning('[爬塔] 评审挑战未能进入战斗, 尝试返回门票页')
        self.screenshot()
        if not self.appear(self.I_PAGE_CHECK_BATTLE_PASS):
            if self.appear(self.I_REVIEW_TITLE):
                self._leave_pass_review_page()
        return True

    def _enter_pass_review_battle(self) -> bool:
        click_times = 0
        max_times = random.randint(3, 5)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            self.screenshot()
            if self.is_in_battle(False):
                return True
            if self.appear(self.I_PAGE_CHECK_BATTLE_PASS):
                return False
            if self.appear_then_click(self.I_UI_CONFIRM_SAMLL, interval=1) or \
                    self.appear_then_click(self.I_UI_CONFIRM, interval=1):
                continue
            if click_times >= max_times:
                return False
            if self.appear_then_click(self.I_REVIEW_FIRE, interval=2):
                self.device.click_record_clear()
                click_times += 1
                logger.info(f'[爬塔] 评审挑战点击挑战, 剩余次数[{max_times - click_times}]')
                continue
            time.sleep(0.3)
        return False

    def _leave_pass_review_page(self) -> bool:
        """点击左上返回离开评审挑战页, 等待回到门票页。"""
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.screenshot()
            if self.appear(self.I_PAGE_CHECK_BATTLE_PASS):
                return True
            if self.appear(self.I_REVIEW_TITLE):
                self.click(self.C_REVIEW_BACK, interval=1.5)
            time.sleep(0.3)
        return False

    def _start_climb_drink_timer(self, interval_range: tuple[int, int]) -> None:
        limit_minutes = random.randint(*interval_range)
        self._climb_drink_started_at = time.monotonic()
        self._climb_drink_limit_seconds = limit_minutes * 60
        self._climb_drink_interval_range = interval_range
        logger.info(
            '[爬塔] 喝水计时已启动: '
            f'上限={limit_minutes} 分钟, '
            f'间隔范围={interval_range[0]}-{interval_range[1]} 分钟'
        )

    def _handle_climb_drink_break(self) -> None:
        """爬塔内部连续运行达到间隔后，在下一场开始前暂停。"""
        config = self.conf.general_config
        if not config.climb_drink_break:
            return

        parts = config.climb_drink_interval.split(',')
        interval_range = int(parts[0]), int(parts[1])
        started_at = getattr(self, '_climb_drink_started_at', None)
        previous_range = getattr(self, '_climb_drink_interval_range', None)
        if started_at is None or previous_range != interval_range:
            self._start_climb_drink_timer(interval_range)
            return

        elapsed = time.monotonic() - started_at
        if elapsed < self._climb_drink_limit_seconds:
            return

        if random.random() < 0.9:
            rest_minutes = random.triangular(2, 8, 5)
            branch = '短休息'
        else:
            rest_minutes = random.triangular(8, 20, 8)
            branch = '长休息'
        rest_seconds = max(120, min(1200, round(rest_minutes * 60)))
        logger.info(
            '[爬塔] 喝水休息开始: '
            f'已运行={elapsed / 60:.1f} 分钟, '
            f'休息={rest_seconds / 60:.1f} 分钟, 类型={branch}'
        )
        rest_started_at = datetime.now()
        time.sleep(rest_seconds)
        # 内部喝水休息不占用式神活动的任务时限。
        self.start_time += datetime.now() - rest_started_at
        logger.info('[爬塔] 喝水休息结束, 继续当前爬塔任务')
        self._start_climb_drink_timer(interval_range)

    def _detect_pass_new_ui(self) -> bool:
        """识别无简单/困难选择器的新版门票界面(绮想之夜)。"""
        self.screenshot()
        if not (self.appear(self.I_AS_PASS_FIRE)
                or self.appear(self.I_PASS_DRAW)
                or self.appear(self.I_PASS_QUIZ)):
            return False
        return not (self.appear(self.I_CHECK_CLIMB_EASY)
                    or self.appear(self.I_CHECK_CLIMB_HARD))

    def _run_climb_action(self, action_type: str, destination):
        if action_type == 'pass' and self._handle_pass_review_challenge():
            return
        if not self._climb_resource_available(action_type):
            raise ActivityResourceNotEnough
        if action_type == 'pass' and self._run_pass_side_game():
            return

        soul_action_type = action_type
        if action_type == 'pass' and self.current_pass_mode == 'hard':
            soul_action_type = 'pass_hard'
            logger.info('[爬塔] 困难门票模式使用独立御魂预设')
        self.switch_soul_for(
            soul_action_type,
            self.I_BATTLE_MAIN_TO_RECORDS,
            return_page=destination,
            exit_records=True,
        )
        if action_type == 'pass' and self.current_pass_mode is not None \
                and not self._pass_new_ui:
            # 首次切换御魂返回后重新确认难度，避免页面往返重置选择。
            self._sync_pass_difficulty(self.current_pass_mode)
        try:
            entered = self._enter_climb_battle(action_type)
        except PassReviewTriggered:
            logger.info('[爬塔] 进入战斗时出现评审挑战, 先处理评审挑战')
            self._handle_pass_review_challenge()
            return
        if not entered:
            raise ActivityResourceNotEnough

        self._record_climb_consumption(action_type)
        self.record_action(action_type)
        if action_type == 'pass' and self.current_pass_mode is not None:
            self.pass_action_count[self.current_pass_mode] += 1
            mode_limit = self.conf.general_config.pass_limit_for(
                self.current_pass_mode
            )
            logger.info(
                f'[爬塔] {self.current_pass_mode} 门票模式行动次数: '
                f'{self.pass_action_count[self.current_pass_mode]}/{mode_limit}'
            )
        self.run_general_battle(
            self.battle_config(action_type),
            battle_key=f'activity_{action_type}',
        )

    def _climb_fire_rule(self, action_type: str):
        return {
            'ap': self.I_ACT_FIRE_AP,
            'ap100': self.I_ACT_FIRE_AP100,
            'pass': self.I_AS_PASS_FIRE,
            'boss': self.I_AS_BOSS_FIRE,
        }[action_type]

    def _climb_penta_enabled(self, action_type: str) -> bool:
        """返回当前体力分支是否实际启用了五倍挑战。"""
        return (
            action_type == 'ap'
            and self.penta_pass_active
            and self.climb_consumable_count['penta_pass'] > 0
        )

    def _climb_resource_consumption(self, action_type: str) -> int:
        """返回当前分支一场战斗应消耗的主资源数量。"""
        if action_type == 'ap':
            return 30 if self._climb_penta_enabled(action_type) else 6
        hard_pass = (
            action_type == 'pass'
            and self.current_pass_mode == 'hard'
            and not self._pass_new_ui
        )
        return 5 if hard_pass else 1

    def _climb_ap_pass_consumption(self, action_type: str) -> int:
        """返回体力挑战门票的单场消耗量。"""
        return 5 if self._climb_penta_enabled(action_type) else 1

    def _record_climb_consumption(self, action_type: str) -> None:
        """成功进入战斗时保存本场不可变的资源消耗快照。"""
        penta_enabled = self._climb_penta_enabled(action_type)
        resource_consumption = self._climb_resource_consumption(action_type)
        penta_consumption = 1 if penta_enabled else 0
        # 体力不再通过 OCR 跟踪；体力分支只记录并检查活动门票。
        if action_type != 'ap':
            self.climb_pending_consumption[action_type] = resource_consumption
        ap_pass_consumption = '-'
        if action_type == 'ap':
            ap_pass_consumption = self._climb_ap_pass_consumption(action_type)
            self.climb_pending_consumption['ap_pass'] = ap_pass_consumption
        self.climb_pending_consumption['penta_pass'] = penta_consumption
        logger.info(
            '[爬塔] 记录资源消耗快照: '
            f'主资源={action_type}:'
            f'{resource_consumption if action_type != "ap" else "不跟踪"}, '
            f'体力门票={ap_pass_consumption}, '
            f'五倍券={penta_consumption}'
        )

    def _sync_climb_penta_pass(self) -> None:
        """按通用配置及剩余数量同步五倍卷开关。"""
        configured = self.conf.general_config.use_penta_pass
        remain = None
        desired_enabled = False
        pending_consumption = self.climb_pending_consumption['penta_pass']
        if configured or pending_consumption > 0:
            raw_remain = self._ocr_climb_count_strict(
                self.O_REMAIN_PENTA_PASS, 'penta_pass'
            )
            remain = self._update_climb_consumable_count(
                'penta_pass', raw_remain
            )
            desired_enabled = configured and remain > 0
            if not desired_enabled:
                logger.info('[爬塔] 五倍券已耗尽, 关闭五倍模式')

        self.ui_click_until_appear(
            self.I_FIGHT_PENTA_DISUSE,
            page_check=self.I_ACT_FIRE_AP,
            expected_present=not desired_enabled,
            interval=0.5,
        )
        self.penta_pass_active = desired_enabled
        logger.debug(
            '[爬塔] 五倍券状态已同步: '
            f'启用={desired_enabled}, 剩余={remain}'
        )

    def _sync_pass_difficulty(self, mode: str) -> None:
        """点击并确认门票简单/困难分支，失败三次后报错。"""
        if mode == 'hard':
            target_rule = self.I_CHECK_CLIMB_HARD
            click_rule = self.C_CL_SELECT_HARD
        elif mode == 'easy':
            target_rule = self.I_CHECK_CLIMB_EASY
            click_rule = self.C_CL_SELECT_EASY
        else:
            raise ValueError(f'不支持的门票模式: {mode}')

        for attempt in range(1, 4):
            self.screenshot()
            if self.appear(target_rule):
                logger.info(f'[爬塔] 门票模式就绪: {mode}')
                return
            self.click(click_rule, interval=0)
            if self.wait_until_appear(target_rule, wait_time=3):
                self.device.click_record_clear()
                logger.info(
                    f'[爬塔] 门票模式已选择: {mode}, 第 {attempt}/3 次尝试'
                )
                return
            logger.warning(
                f'[爬塔] 门票模式选择超时: {mode}, 第 {attempt}/3 次尝试'
            )

        raise GameStuckError(
            f'[爬塔] 尝试 3 次后仍无法选择门票模式 {mode}'
        )

    @staticmethod
    def _normalize_climb_consumable_count(
            name: str,
            raw_count: int,
            previous_count: int,
            expected_consumption: int,
    ) -> int:
        """根据上一场消耗快照修正任意爬塔资源的 OCR 异常下降。"""
        if previous_count < 0:
            if raw_count <= 0:
                logger.info(
                    f'[爬塔] {name} 进入时计数为 0，资源已耗尽'
                )
            return max(raw_count, 0)

        if expected_consumption <= 0:
            return max(raw_count, 0)

        expected_count = max(previous_count - expected_consumption, 0)
        if raw_count < expected_count:
            logger.warning(
                f'[爬塔] {name} OCR 降幅超过消耗快照: '
                f'之前={previous_count}, 原始={raw_count}, '
                f'消耗={expected_consumption}, '
                f'修正={expected_count}'
            )
            return expected_count

        if raw_count < previous_count:
            logger.info(
                f'[爬塔] {name} 计数减少: '
                f'{previous_count} -> {raw_count}, '
                f'预期消耗={expected_consumption}'
            )
        return raw_count

    def _update_climb_consumable_count(
            self, name: str, raw_count: int
    ) -> int:
        """用公共修复器更新一种爬塔资源，并消费其待确认快照。"""
        previous_count = self.climb_consumable_count[name]
        expected_consumption = self.climb_pending_consumption[name]
        expected_count = max(previous_count - expected_consumption, 0)
        correction_required = (
            previous_count >= 0
            and expected_consumption > 0
            and raw_count < expected_count
        )
        if correction_required:
            correction_rounds = self.climb_ocr_correction_rounds[name] + 1
            self.climb_ocr_correction_rounds[name] = correction_rounds
        else:
            correction_rounds = 0
            self.climb_ocr_correction_rounds[name] = 0

        if (
            correction_required
            and correction_rounds
            >= self.CLIMB_OCR_REDIRECT_AFTER_CORRECTIONS
        ):
            remain = max(raw_count, 0)
            self.climb_ocr_correction_rounds[name] = 0
            logger.warning(
                f'[爬塔] {name} OCR 连续 {correction_rounds} 轮异常，改用缓存计数: '
                f'之前={previous_count}, 原始={raw_count}, '
                f'预期={expected_count}'
            )
        else:
            remain = self._normalize_climb_consumable_count(
                name=name,
                raw_count=raw_count,
                previous_count=previous_count,
                expected_consumption=expected_consumption,
            )
        self.climb_consumable_count[name] = remain
        self.climb_pending_consumption[name] = 0
        logger.info(
            f'[爬塔] {name} 剩余: 原始={raw_count}, 修正后={remain}, '
            f'之前={previous_count}, '
            f'预期消耗={expected_consumption}, '
            f'修正轮数={correction_rounds}'
        )
        return remain

    def _enter_climb_battle(self, action_type: str) -> bool:
        click_times = 0
        max_times = random.randint(3, 5)
        fire_rule = self._climb_fire_rule(action_type)
        while True:
            self.screenshot()
            if self.is_in_battle(False):
                return True
            if action_type == 'pass' and self.appear(self.I_REVIEW_TITLE):
                raise PassReviewTriggered
            if click_times >= max_times:
                logger.warning(f'[爬塔] {action_type} 无法进入战斗, 点击次数已达上限')
                raise ActivityResourceNotEnough
            if self.appear(GameUiAssets.I_ACTIVITY_GENERAL_CLOSE_RED, interval=1):
                pages.handle_activity_close(self)
                logger.warning(f'[爬塔] {action_type} 无法进入战斗, 弹出资源不足对话框')
                raise ActivityResourceNotEnough
            if self.appear_then_click(self.I_UI_CONFIRM_SAMLL, interval=1) or \
                    self.appear_then_click(self.I_UI_CONFIRM, interval=1):
                continue
            if self.appear_then_click(fire_rule, interval=1):
                self.device.click_record_clear()
                click_times += 1
                logger.info(f'[爬塔] 尝试点击挑战, 剩余次数[{max_times - click_times}]')

    def _sync_climb_team_lock(self, action_type: str):
        unlock_rule = {
            'ap': self.I_AP_UNLOCK,
            'ap100': self.I_AP100_UNLOCK,
            'pass': self.I_UNLOCK,
            'boss': self.I_UNLOCK,
        }[action_type]
        self._sync_activity_team_lock(action_type, unlock_rule, self._climb_fire_rule(action_type))

    def _climb_resource_available(self, action_type: str) -> bool:
        logger.hr(f'检查 {action_type} 资源')
        self.screenshot()
        if action_type == 'pass':
            raw_remain = self._ocr_climb_count_strict(self.O_REMAIN_PASS, 'pass')
        elif action_type == 'ap':
            raw_ap_pass = self._ocr_climb_count_strict(
                self.O_REMAIN_AP_PASS, 'ap_pass'
            )
        elif action_type == 'boss':
            raw_remain = self._ocr_climb_count_strict(
                self.O_REMAIN_BOSS, 'boss', counter=True
            )
        else:
            raw_remain = self._ocr_climb_count_strict(
                self.O_REMAIN_AP100, 'ap100'
            )

        remain = None
        if action_type != 'ap':
            remain = self._update_climb_consumable_count(
                action_type, raw_remain
            )
        ap_pass_remain = None
        if action_type == 'ap':
            ap_pass_remain = self._update_climb_consumable_count(
                'ap_pass', raw_ap_pass
            )
        required = (
            self._climb_resource_consumption(action_type)
            if action_type != 'ap'
            else None
        )
        ap_pass_required = (
            self._climb_ap_pass_consumption(action_type)
            if action_type == 'ap'
            else None
        )
        if (remain is not None and remain < required) or (
            ap_pass_remain is not None
            and ap_pass_remain < ap_pass_required
        ):
            logger.info(
                f'[爬塔] {action_type} 资源低于分支需求: '
                f'剩余={remain}, 需求={required}, '
                f'体力门票剩余={ap_pass_remain}, '
                f'体力门票需求={ap_pass_required}, '
                f'模式={self.current_pass_mode}'
            )
            return False
        return True
