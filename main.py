import asyncio
import aiohttp
from datetime import datetime
from astrbot.api.event import MessageChain
from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star, register
from astrbot.api import logger
from astrbot.api import AstrBotConfig
import os

@register(
    "astrbot_plugin_bilibili_livemonitor", 
    "Dayanshifu", 
    "B站开播监控 v4.20 深度兼容版", 
    "1.2.0",
)
class BilibiliLiveMonitor(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config

        self.room_ids = []
        ids_list = config.get('ids', [])
        names_list = config.get('names', [])
        for i in range(min(len(ids_list), len(names_list))):
            self.room_ids.append((str(ids_list[i]), str(names_list[i])))
        
        self.target_groups = [str(g).strip() for g in config.get('groups', [])]
        self.groups = []  
        self.check_interval = config.get("time", 60)
        
        self.room_status = {
            room_id: {
                "last_status": None,
                "last_check_time": None,
                "live_start_time": None,
                "anchor_name": anchor_name,
                "has_sent_live_notice": False
            } for room_id, anchor_name in self.room_ids
        }
        
        self.session: aiohttp.ClientSession = None
        self.running = True

        logger.info(f"✅ [B站监控] 启动成功。目标名单: {self.target_groups}")
        asyncio.create_task(self.init_and_monitor())

    # --- 核心修复：高优先级捕获路径 ---
    @filter.event_message_type(filter.EventMessageType.ALL)
    async def handle_capture(self, event: AstrMessageEvent):
        """
        利用 EventMessageType.ALL 抢在 LLM 响应插件拦截前捕获路径。
        只要是白名单内的 ID 发消息，立即激活推送路径。
        """
        # 如果是指令则跳过，防止激活指令路径（也可根据需要保留）
        if event.get_message_str().startswith("/"):
            return

        sender_id = str(event.get_sender_id()).strip()
        group_id = str(event.get_group_id()).strip() if event.get_group_id() else None
        origin = event.unified_msg_origin

        if any(g in [sender_id, group_id] for g in self.target_groups):
            if origin not in self.groups:
                self.groups.append(origin)
                logger.info(f"✨ [B站监控] 捕获到新路径: {group_id or sender_id}")

    # --- 原有功能：测试推送 ---
    @filter.command("testnotify")
    async def test_notify(self, event: AstrMessageEvent):
        if not event.is_admin():
            yield event.plain_result("只有管理员能测试推送喵~")
            return
            
        # 强制将当前对话路径加入激活列表，防止因没发“1”导致的失败
        curr_origin = event.unified_msg_origin
        if curr_origin not in self.groups:
            self.groups.append(curr_origin)
            
        targets = list(set(self.groups)) 
        if not targets:
            yield event.plain_result(f"❌ 失败：未激活路径。请确认你的 ID ({event.get_sender_id()}) 在 groups 配置中。")
            return
            
        message = MessageChain().message(f"📢 监控推送测试！\n已找到 {len(targets)} 条有效推送路径。")
        success_count = 0
        for target_origin in targets:
            try:
                await self.context.send_message(target_origin, message)
                success_count += 1
            except Exception as e:
                logger.error(f"测试推送失败: {e}")
        yield event.plain_result(f"📢 测试完成，成功发送至 {success_count} 个目标。")

    # --- 原有功能：获取信息 ---
    @filter.command("liveinfo")
    async def liveinfo_command(self, event: AstrMessageEvent, room_id: str = None):
        info = await self.get_live_info(room_id)
        yield event.plain_result(info)

    # --- B站 API 逻辑（已优化防风控拦截与报错恢复） ---
    async def create_session(self):
        if self.session and not self.session.closed:
            await self.session.close()
        # 优化点 1：伪装成真实的桌面端浏览器请求，避免直接被 B站 WAF 墙掉
        self.session = aiohttp.ClientSession(headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            "Referer": "https://live.bilibili.com/",
            "Origin": "https://live.bilibili.com",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate"
        })

    async def get_room_init(self, room_id):
        try:
            if not self.session or self.session.closed:
                await self.create_session()
            url = f"https://api.live.bilibili.com/room/v1/Room/room_init?id={room_id}"
            async with self.session.get(url, timeout=10) as resp:
                # 优化点 2：增加 HTTP 状态码和 Content-Type 检查，防止强制解析 HTML 报错
                if resp.status != 200:
                    logger.debug(f"[B站监控] 获取直播间 {room_id} 基础信息遭遇非200状态码: {resp.status}")
                    return None
                
                content_type = resp.headers.get('Content-Type', '')
                if 'application/json' not in content_type:
                    logger.debug(f"[B站监控] 获取直播间 {room_id} 基础信息返回非JSON格式，可能触发风控拦截。")
                    return None

                data = await resp.json()
                if data.get('code') == 0:
                    return data['data']
        except Exception as e:
            logger.error(f"获取直播间{room_id}基础信息失败: {str(e)}")
        return None

    async def get_room_info(self, room_id):
        try:
            if not self.session or self.session.closed:
                await self.create_session()
            url = f"https://api.live.bilibili.com/room/v1/Room/get_info?room_id={room_id}"
            async with self.session.get(url, timeout=10) as resp:
                # 优化点 3：同样对详细信息接口进行安全检查
                if resp.status != 200:
                    logger.debug(f"[B站监控] 获取直播间 {room_id} 详细信息遭遇非200状态码: {resp.status}")
                    return None
                
                content_type = resp.headers.get('Content-Type', '')
                if 'application/json' not in content_type:
                    logger.debug(f"[B站监控] 获取直播间 {room_id} 详细信息返回非JSON格式，可能触发风控拦截。")
                    return None

                data = await resp.json()
                if data.get('code') == 0:
                    return data['data']
        except Exception as e:
            logger.error(f"获取直播间{room_id}详细信息失败: {str(e)}")
        return None

    async def check_live_status(self, room_id):
        try:
            init_data = await self.get_room_init(room_id)
            if not init_data: return None
            
            self.room_status[room_id]["last_check_time"] = datetime.now()
            room_data = await self.get_room_info(room_id)
            
            return {
                "live_status": init_data.get('live_status', 0),
                "room_id": room_id,
                "live_time": init_data.get('live_time'),
                "room_info": room_data,
                "anchor_name": self.room_status[room_id]["anchor_name"]
            }
        except Exception as e:
            logger.error(f"检查直播间{room_id}状态失败: {str(e)}")
        return None

    async def download_cover_async(self, cover_url, room_id):
        if not cover_url: return None
        save_dir = "covers"
        save_path = os.path.join(save_dir, f"{room_id}.jpg")
        os.makedirs(save_dir, exist_ok=True)
        try:
            if not self.session or self.session.closed: await self.create_session()
            async with self.session.get(cover_url, timeout=15) as resp:
                resp.raise_for_status()
                with open(save_path, 'wb') as f:
                    f.write(await resp.read())
            return save_path
        except Exception as e:
            logger.error(f"封面下载失败: {str(e)}")
            return None

    async def get_live_info(self, room_id=None):
        res = "📋 Bilibili 直播监控状态：\n"
        rooms_to_check = []
        if room_id:
            anchor_name = self.room_status.get(room_id, {}).get("anchor_name", "未知主播")
            rooms_to_check.append((room_id, anchor_name))
        else:
            rooms_to_check = self.room_ids

        if not rooms_to_check: return "监控列表为空喵。"

        for rid, name in rooms_to_check:
            status_data = await self.check_live_status(rid)
            if not status_data:
                res += f"· {name}: 获取失败或请求被拦截\n"
                continue
            
            state = "🔴 休息中"
            if status_data['live_status'] == 1:
                start_time = self.room_status[rid]["live_start_time"]
                duration = ""
                if start_time:
                    delta = datetime.now() - start_time
                    hours, remainder = divmod(int(delta.total_seconds()), 3600)
                    minutes, _ = divmod(remainder, 60)
                    duration = f" (已播{hours}小时{minutes}分)"
                state = f"🔵 直播中{duration}"
            res += f"· {name}: {state}\n"
        return res.strip()

    def _parse_live_time(self, live_time_val):
        try:
            if isinstance(live_time_val, (int, float)) and live_time_val > 0:
                return datetime.fromtimestamp(live_time_val)
            elif isinstance(live_time_val, str) and live_time_val.strip():
                return datetime.strptime(live_time_val, "%Y-%m-%d %H:%M:%S")
        except: pass
        return datetime.now()

    async def monitor_task(self):
        while self.running:
            try:
                for room_id, _ in self.room_ids:
                    status_data = await self.check_live_status(room_id)
                    if not status_data: continue
                    
                    current_status = status_data['live_status']
                    last_status = self.room_status[room_id]["last_status"]
                    
                    if last_status is None:
                        self.room_status[room_id]["last_status"] = current_status
                        if current_status == 1:
                            self.room_status[room_id]["live_start_time"] = self._parse_live_time(status_data['live_time'])
                            self.room_status[room_id]["has_sent_live_notice"] = True
                        continue
                    
                    if current_status != last_status:
                        self.room_status[room_id]["last_status"] = current_status
                        if current_status == 1: # 开播
                            if not self.room_status[room_id]["has_sent_live_notice"]:
                                self.room_status[room_id]["live_start_time"] = self._parse_live_time(status_data['live_time'])
                                room_info = status_data['room_info'] or {}
                                message = MessageChain().message(f"{status_data['anchor_name']} 开播了喵！\n{room_info.get('title', '无标题')}\n传送门: https://live.bilibili.com/{room_id}")
                                
                                save_path = await self.download_cover_async(room_info.get('user_cover', ''), room_id)
                                if save_path and os.path.exists(save_path): message.file_image(save_path)
                                
                                targets = list(set(self.groups)) 
                                for target in targets:
                                    try: await self.context.send_message(target, message)
                                    except: pass
                                self.room_status[room_id]["has_sent_live_notice"] = True
                        else: # 下播
                            self.room_status[room_id]["has_sent_live_notice"] = False
                            self.room_status[room_id]["live_start_time"] = None
                            for target in list(set(self.groups)):
                                try: await self.context.send_message(target, MessageChain().message(f"{self.room_status[room_id]['anchor_name']}的直播已结束喵。"))
                                except: pass
            except Exception as e:
                logger.error(f"监控任务出错: {e}")
            await asyncio.sleep(self.check_interval)

    @filter.command("addlive")
    async def add_live(self, event: AstrMessageEvent, room_id: str, anchor_name: str):
        if not event.is_admin():
            yield event.plain_result("权限不足喵！")
            return
        if any(rid == room_id for rid, _ in self.room_ids):
            yield event.plain_result(f"直播间 {room_id} 已经在列表中了。")
            return
        self.room_ids.append((room_id, anchor_name))
        self.room_status[room_id] = {
            "last_status": None, "last_check_time": None, "live_start_time": None,
            "anchor_name": anchor_name, "has_sent_live_notice": False
        }
        self.config.set("ids", [rid for rid, _ in self.room_ids])
        self.config.set("names", [name for _, name in self.room_ids])
        self.config.save()
        yield event.plain_result(f"✅ 已成功添加：{anchor_name} ({room_id})")

    @filter.command("dellive")
    async def del_live(self, event: AstrMessageEvent, target: str):
        if not event.is_admin():
            yield event.plain_result("权限不足喵！")
            return
        
        found_rid = None
        # 同时匹配 ID 或 主播名
        for rid, name in self.room_ids:
            if rid == target or name == target:
                found_rid = rid
                break
        
        if found_rid:
            # 从 room_ids 列表中移除
            self.room_ids = [r for r in self.room_ids if r[0] != found_rid]
            self.room_status.pop(found_rid, None)
            
            # 同步更新并保存配置
            self.config.set("ids", [rid for rid, _ in self.room_ids])
            self.config.set("names", [name for _, name in self.room_ids])
            self.config.save()
            yield event.plain_result(f"🗑️ 已成功移除监控：{target}")
        else:
            yield event.plain_result(f"❌ 列表中没找到名为或 ID 为 '{target}' 的监控。")
            
    @filter.command("livelist")
    async def livelist_command(self, event: AstrMessageEvent):
        if not self.room_ids:
            yield event.plain_result("目前监控列表空空如也喵~")
            return
        
        res = "📋 当前 B 站监控名单：\n"
        for rid, name in self.room_ids:
            res += f"· {name} ({rid})\n"
        yield event.plain_result(res.strip())

    async def init_and_monitor(self):
        await self.create_session()
        await self.monitor_task()

    async def terminate(self):
        self.running = False
        if self.session: await self.session.close()