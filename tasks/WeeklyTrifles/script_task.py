# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import random
import re
import time
from time import sleep

from module.exception import TaskEnd
from module.logger import logger
from module.base.timer import Timer

from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.assets import GameUiAssets
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.GameUi.page import page_main, page_area_boss, page_secret_zones, page_shikigami_records, page_summon, page_guild, random_click
from tasks.Component.ShareSecret.secret_share import SecretShare
from tasks.WeeklyTrifles.page import page_shikigami_share, page_touch_fish


class ScriptTask(GameUi, SecretShare):

    def run(self):
        con = self.config.weekly_trifles.trifles
        if con.share_collect:
            self._share_collect()
        if con.share_area_boss:
            self._share_area_boss()
        if con.share_secret:
            self.share_secret()
        if con.save_touch_fish:
            self._save_touch_fish()
        if con.charm_gift:
            self._charm_gift()
        if con.broken_amulet:
            self._broken_amulet(con.broken_amulet)

        self.set_next_run(task='WeeklyTrifles', success=True, finish=True)
        raise TaskEnd('WeeklyTrifles')

    def _share_collect(self):
        """
        图鉴分享
        :return:
        """
        logger.hr('图鉴分享')
        self.goto_page(page_shikigami_share)
        # 点击分享
        appeared = self.ui_click_until_appear_or_timeout(self.I_WT_COLLECT_WECHAT, self.I_WT_QR_CODE, 1.2, 5)
        if not appeared:
            logger.info('[每周琐事] 未出现二维码，可能已分享过，跳过')
            self.goto_page(page_main)
            return
        logger.info('[每周琐事] 点击分享')
        get_timer = Timer(3)
        get_timer.start()
        while 1:
            self.screenshot()

            if self.ui_reward_appear_click():
                logger.info('[每周琐事] 获得奖励')
                break

            if self.appear_then_click(self.I_WT_QR_CODE, self.C_WT_WECHAT, interval=0.8):
                continue
            if get_timer.reached():
                logger.warning('[每周琐事] 分享等待超时，奖励可能已获得')
                break
        self.goto_page(page_main)

    def _share_area_boss(self):
        """
        地鬼分享
        :return:
        """
        logger.hr('地鬼分享')
        self.goto_page(page_area_boss)

        # 一路进去
        obtained = False
        while 1:
            self.screenshot()
            if self.appear(self.I_WT_AB_WECHAT):
                break
            if self.appear(self.I_WT_NO_DAY):
                obtained = True
                break
            if self.click(self.C_WT_AB_CLICK, interval=1):
                continue
            if self.appear_then_click(self.I_WT_DAY_BATTLE, interval=2):
                continue
            if self.appear_then_click(self.I_WT_SHARE_AB, interval=1):
                continue
        # 再次检查一次这周有没有领取
        time.sleep(1)
        self.screenshot()
        if not self.appear(self.I_WT_AB_JADE):
            logger.warning('[每周琐事] 本周奖励已领取')
            obtained = True
        if not obtained:
            # 点击分享
            self.click_share(self.I_WT_AB_WECHAT)
        self.goto_page(page_main)

    def _save_touch_fish(self):
        """
        惠比寿的摸鱼行动
        :return:
        """
        logger.hr('摸鱼行动')
        self.goto_page(page_guild)
        # 防止入口被折叠
        fold_timer = Timer(15).start()
        while 1:
            if fold_timer.reached():
                logger.warning('[每周琐事] 摸鱼入口折叠窗口等待超时，跳过摸鱼')
                self.goto_page(page_main)
                return
            # 等待折叠窗口展开动画
            sleep(1)
            self.screenshot()
            if self.appear_then_click(self.I_WT_OPEN_FOLD_WINDOW):
                continue
            if self.appear(self.I_WT_FOLD_WINDOW):
                break
        # 保存次数，后续做了也会邮件返还福运御守
        self.goto_page(page_touch_fish)
        self.screenshot()
        if self.appear(self.I_WT_SAVE_ALL):
            cu_tickts, _, _ = self.O_WT_LUCKY_TICKETS.ocr(self.device.image)
            logger.info(f'[每周琐事] 当前福运御守数量: {cu_tickts}')
            cost_tickts = self.O_WT_SAVE_COST.ocr(self.device.image)
            logger.info(f'[每周琐事] 全部存储需花费福运御守数量: {cost_tickts}')
            if cost_tickts <= 0:
                logger.warning('[每周琐事] 全部存储花费 OCR 识别失败，跳过摸鱼存储')
                self.goto_page(page_main)
                return
            not_save_flag = True
            get_timer = Timer(7)
            get_timer.start()
            while 1:
                if get_timer.reached():
                    logger.warning('[每周琐事] 摸鱼存储等待超时，退出')
                    break
                sleep(0.5)
                self.screenshot()
                if self.appear(self.I_WT_LAST_SAVE):
                    self.click(random_click(ltrb=(True, False, False, False)), interval=1.5)
                    continue
                if self.appear_then_click(self.I_WT_HAPPY_GET):
                    continue
                if cu_tickts >= cost_tickts and not_save_flag:
                    self.appear_then_click(self.I_WT_SAVE_ALL)
                    not_save_flag = False
                    continue
                if self.appear_then_click(self.I_WT_TF_CONFIRM):
                    continue
                if self.appear(self.I_WT_TF_SAVE_SUCCESS) and not self.appear(self.I_WT_SAVE_ALL):
                    logger.info('[每周琐事] 摸鱼存储完成')
                    break
                if cu_tickts < cost_tickts and not_save_flag:
                    logger.warning('[每周琐事] 福运御守数量不足，退出')
                    break
        logger.hr('摸鱼行动完成')
        self.goto_page(page_main)

    def _charm_gift(self):
        """
        魅力值获取: 在阵容助手的社区里赠送攻略作者金币礼物
        路径: 式神录 -> 阵容助手 -> 社区 -> 随机一个阵容的礼物图标 -> 晴明扇 -> 双箭头拉满 -> 赠送 -> 领取奖励
        本周获得一行变成 +0 即达每周上限
        """
        logger.hr('魅力值获取')
        self.goto_page(page_shikigami_records)
        if not self._charm_enter_community():
            self.goto_page(page_main)
            return
        if not self._charm_open_gift_panel():
            logger.warning('[每周琐事] 未能打开赠送礼物面板，跳过魅力值获取')
            self._charm_exit()
            self.goto_page(page_main)
            return
        self._charm_gift_loop()
        self._charm_exit()
        self.goto_page(page_main)
        logger.hr('魅力值获取完成')

    def _charm_enter_community(self) -> bool:
        """
        式神录 -> 阵容助手 -> 社区页
        :return: 是否成功进入社区页
        """
        timer = Timer(20).start()
        while 1:
            if timer.reached():
                logger.warning('[每周琐事] 进入阵容助手社区超时，跳过魅力值获取')
                return False
            self.screenshot()
            if self.appear(self.I_WT_CHARM_CHECK):
                break
            # 社区页签存在说明已在阵容助手页; 若社区已选中则下拉框(页标志)先行命中
            if self.appear(self.I_WT_CHARM_COMMUNITY):
                self.appear_then_click(self.I_WT_CHARM_COMMUNITY, interval=1.5)
                continue
            self.appear_then_click(self.I_WT_CHARM_LA, interval=1.5)
        logger.info('[每周琐事] 已进入阵容助手社区')
        return True

    def _charm_open_gift_panel(self) -> bool:
        """
        随机选择示出的三个阵容之一, 点击其赠送礼物图标打开赠送面板
        :return: 赠送面板是否打开(以晴明扇卡片出现为准)
        """
        icons = [self.I_WT_CHARM_GIFT_ICON_1, self.I_WT_CHARM_GIFT_ICON_2, self.I_WT_CHARM_GIFT_ICON_3]
        random.shuffle(icons)
        timer = Timer(15).start()
        while 1:
            if timer.reached():
                return False
            self.screenshot()
            if self.appear(self.I_WT_CHARM_FAN):
                logger.info('[每周琐事] 赠送面板已打开')
                return True
            if self.appear(self.I_WT_CHARM_TUTORIAL):
                logger.info('[每周琐事] 点击关闭首次进入教程气泡')
                self.click(self.C_WT_CHARM_TUTORIAL_CLICK, interval=1)
                continue
            for icon in icons:
                if self.appear_then_click(icon, interval=1.2):
                    logger.info(f'[每周琐事] 点击赠送礼物图标: {icon}')
                    break

    def _charm_gift_loop(self):
        """循环赠送晴明扇, 直到本周获得一行预览变成 +0(达每周上限)"""
        last_obtained = -1
        ocr_fail = 0
        for loop in range(1, 9):
            week = self._charm_parse_week()
            if week is None:
                ocr_fail += 1
                if ocr_fail >= 3:
                    logger.warning('[每周琐事] 本周魅力值 OCR 连续解析失败，退出')
                    return
            else:
                ocr_fail = 0
                obtained, preview, cap = week
                if preview == 0:
                    logger.info(f'[每周琐事] 本周魅力值已达上限: {obtained}/{cap}')
                    return
                if loop > 1 and obtained == last_obtained:
                    logger.warning(f'[每周琐事] 赠送后本周魅力值无增长({obtained}/{cap})，停止赠送')
                    return
                last_obtained = obtained
            # 未选中礼物时先点晴明扇(预览出现(+N)即为已选中, 重复点击可能取消选择)
            if week is None or week[1] is None:
                if not self._charm_click_fan():
                    return
            self._charm_max_count()
            self.ui_get_reward(self.C_WT_CHARM_SEND, click_interval=1.5)
        logger.warning('[每周琐事] 赠送循环达到次数上限，退出')

    def _charm_click_fan(self) -> bool:
        """
        点击晴明扇选中礼物
        :return: 是否点击成功
        """
        timer = Timer(6).start()
        while 1:
            if timer.reached():
                logger.warning('[每周琐事] 未找到晴明扇，赠送面板可能已关闭')
                return False
            self.screenshot()
            if self.appear_then_click(self.I_WT_CHARM_FAN, interval=1.2):
                logger.info('[每周琐事] 已选中晴明扇')
                return True

    def _charm_max_count(self):
        """点击双箭头把礼物数量拉到最大(最多重试一次)"""
        for _ in range(2):
            self.screenshot()
            count = self.O_WT_CHARM_COUNT.ocr(self.device.image)
            if count > 1:
                logger.info(f'[每周琐事] 礼物数量已拉满: {count}')
                return
            self.appear_then_click(self.I_WT_CHARM_MAX, interval=1.2)
        logger.warning('[每周琐事] 点击双箭头后礼物数量仍为1，按当前数量继续')

    def _charm_parse_week(self):
        """
        解析赠送面板右下角「本周获得」一行
        :return: (已获得, 本次预览, 上限); 未选中礼物时预览为 None; 解析失败返回 None
        """
        results = self.O_WT_CHARM_WEEK.detect_and_ocr(self.device.image)
        # 实测 OCR 会把 0 认成 O、丢右括号, 统一大写并归一后解析
        text = ''.join(r.ocr_text for r in results).replace(' ', '').upper().replace('O', '0')
        m = re.search(r'(\d+)\(\+(\d+)\)/(\d+)', text)
        if not m:
            # 括号丢失兜底: 形如 20(+20/1460
            m = re.search(r'(\d+)\(\+(\d+)/(\d+)', text)
        if m:
            return int(m.group(1)), int(m.group(2)), int(m.group(3))
        m = re.search(r'(\d+)/(\d+)', text)
        if m:
            return int(m.group(1)), None, int(m.group(2))
        logger.warning(f'[每周琐事] 本周魅力值 OCR 解析失败: {text!r}')
        return None

    def _charm_exit(self):
        """关闭赠送面板并返回式神录"""
        timer = Timer(8).start()
        while 1:
            if timer.reached():
                break
            self.screenshot()
            if not self.appear(self.I_WT_CHARM_CLOSE):
                break
            if self.appear_then_click(self.I_WT_CHARM_CLOSE, interval=1.2):
                continue
        # 阵容助手页左上角返回箭头回到式神录
        timer = Timer(12).start()
        while 1:
            if timer.reached():
                logger.warning('[每周琐事] 返回式神录超时')
                return
            self.screenshot()
            if self.appear(self.I_WT_CHARM_LA) or self.appear(GameUiAssets.I_CHECK_RECORDS):
                logger.info('[每周琐事] 已返回式神录')
                return
            self.appear_then_click(GlobalGameAssets.I_UI_BACK_YELLOW, interval=1.5)

    def _broken_amulet(self, dest_num: int):
        """

        :param dest_num:
        :return:
        """
        def exit_amulet():
            while True:
                self.screenshot()
                if self.appear(self.I_BM_ENTER, interval=0.6):
                    break
                if self.appear_then_click(self.I_BM_CONFIRM, interval=1):
                    continue
                self.click(random_click(ltrb=(False, False, True, False)), interval=1.5)
            logger.info('[每周琐事] 退出破碎符咒')

        logger.hr('破碎符咒')
        self.goto_page(page_summon)
        self.screenshot()
        real_num = self.O_BA_AMOUNT_1.ocr(self.device.image)
        if real_num <= 0:
            logger.warning('[每周琐事] 没有破碎符咒')
            return
        logger.info(f'[每周琐事] 破碎符咒数量: {real_num}')
        count = 0
        self.wait_until_appear(self.I_BM_ENTER)
        logger.info('[每周琐事] 进入破碎符咒')
        while count < dest_num:
            self.screenshot()
            real_num = self.O_BA_AMOUNT_1.ocr(self.device.image)
            if real_num <= 0:
                exit_amulet()
                return
            if self.appear_then_click(self.I_BM_ENTER, interval=1) or self.appear_then_click(self.I_BM_AGAIN, interval=1):
                sleep(0.4)  # 等待动画开始
                timeout_timer = Timer(5).start()
                # 随机点击直到再次召唤出现或者超时
                while not timeout_timer.reached():
                    if not self.click(random_click(), interval=0.8):
                        self.device.click_record_clear()
                        continue
                    self.screenshot()
                    if self.appear(self.I_BM_AGAIN, interval=0.8):
                        break
                else:
                    logger.warning(f'[每周琐事] 等待再次召唤超时: 次数[{count}]，剩余[{real_num}]')
                    exit_amulet()
                    return
            else:
                # 既没有出现召唤破碎符咒也没有出现再次召唤, 则退出(一般不会出现这种情况, 只是为了异常处理)
                exit_amulet()
                return
            x_10, _, _, _ = self.O_BA_TIMES.ocr(self.device.image, '10次')
            x_50, _, _, _ = self.O_BA_TIMES.ocr(self.device.image, '50次')
            self.I_BMT_CHECK.match(self.device.image, frame_id=self.device.image_frame_id)
            x_check, y_check, width_check, height_check = self.I_BMT_CHECK.roi_front
            selected_10 = min(abs(x_10 - x_check), abs(x_50 - x_check)) == abs(x_10 - x_check)
            logger.info(f'[每周琐事] 当前选择 {"10" if selected_10 else "50"} 次召唤')
            count += 10 if selected_10 else 50
            logger.info(f'[每周琐事] 破碎符咒: 次数[{count}]，剩余[{real_num}]')
            # 一次50票不超过限制且当前选择的是10票则切换50票
            if count + 50 < dest_num and selected_10:
                logger.hr('切换为 50 次召唤')
                self.device.click(x=x_50 - width_check // 2, y=y_check + height_check // 2, control_name='Click_50')
                self.device.click_record_clear()
            # 一次50票会超过限制且当前选择的是50票则切换10票
            if count + 50 >= dest_num and not selected_10:
                logger.hr('切换为 10 次召唤')
                self.device.click(x=x_10 - width_check // 2, y=y_check + height_check // 2, control_name='Click_10')
                self.device.click_record_clear()
        # 正常结束且还有票, 则执行一次退出
        exit_amulet()


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device
    c = Config('oas1')
    d = Device(c)
    t = ScriptTask(c, d)
    t.screenshot()
    t.run()

