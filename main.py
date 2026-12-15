import json
import math
import os
import random
import socket
import sys
import threading
from array import array

import pygame

if "SDL_AUDIODRIVER" not in os.environ and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from server import SmokeServer, WorldSim
from world_data import (
    BENCHES,
    BILLBOARDS,
    BUILDINGS,
    BUSINESSES,
    CIG_TYPES,
    CLASSES,
    CONTRACTS,
    DEAD_DROPS,
    DISTRICTS,
    FARMS,
    FOUNTAIN,
    GUN_TYPES,
    GUN_VANS,
    MISCHIEF_TASKS,
    MIX_BENCHES,
    MIXERS,
    POLICE_HQ,
    ROAD_XS,
    ROAD_YS,
    SAFEHOUSES,
    STREETLIGHTS,
    TREES,
    UPGRADE_VANS,
    WORLD_H,
    WORLD_W,
)

WIN_W, WIN_H = 1140, 700


def make_beep(freq=440, dur=0.08, vol=0.18, slide=0.0):
    try:
        sr = 22050
        n = int(sr * dur)
        buf = array("h")
        for i in range(n):
            t = i / sr
            f = max(40, freq + slide * t)
            env = max(0.0, 1.0 - i / n)
            buf.append(int(32767 * vol * env * (1 if math.sin(2 * math.pi * f * t) > 0 else -1)))
        return pygame.mixer.Sound(buffer=buf)
    except Exception:
        return None


class NetClient:
    def __init__(self, host, port, player_name, cls_idx=0):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.settimeout(4.0)
        self.sock.connect((host, port))
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock.settimeout(0.2)
        self.pid = 1
        self.state = None
        self.error = None
        self.running = True
        self.lock = threading.Lock()
        self.send({"t": "join_info", "name": player_name, "cls": cls_idx})
        threading.Thread(target=self._recv_loop, daemon=True).start()

    def send(self, obj):
        try:
            self.sock.sendall((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))
        except Exception as e:
            self.error = str(e)

    def _recv_loop(self):
        buf = b""
        while self.running:
            try:
                data = self.sock.recv(16384)
                if not data:
                    self.error = "Server disconnected"
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line:
                        continue
                    msg = json.loads(line.decode("utf-8"))
                    if msg.get("t") == "welcome":
                        self.pid = msg["pid"]
                    elif msg.get("t") == "full":
                        self.error = "Server full (4/4)"
                        self.running = False
                        break
                    elif msg.get("t") == "state":
                        with self.lock:
                            self.state = msg
            except socket.timeout:
                continue
            except Exception as e:
                self.error = str(e)
                break

    def close(self):
        self.running = False
        try:
            self.sock.close()
        except Exception:
            pass


class Game:
    def __init__(self):
        pygame.init()
        try:
            pygame.mixer.init(22050, -16, 1, 512)
        except Exception:
            pass
        self.screen = pygame.display.set_mode((WIN_W, WIN_H), pygame.RESIZABLE)
        pygame.display.set_caption("SMOKE EMPIRE: Steam Edition (Low-RAM)")
        self.clock = pygame.time.Clock()
        self.font = pygame.font.SysFont("arial", 17, bold=True)
        self.big_font = pygame.font.SysFont("arial", 32, bold=True)
        self.small_font = pygame.font.SysFont("arial", 13, bold=True)

        # Cached surfaces for 4GB RAM / No-GPU efficiency
        self._label_cache = {}
        self._night_surf = None
        self._night_size = (0, 0)
        self.low_power = False  # L toggles 30 FPS low-power mode

        self.snd_craft = make_beep(520, 0.08, 0.18, 300)
        self.snd_sell = make_beep(660, 0.11, 0.22, 420)
        self.snd_shoot = make_beep(220, 0.07, 0.18, -900)
        self.snd_puff = make_beep(150, 0.16, 0.2, -120)
        self.snd_taunt = make_beep(340, 0.12, 0.2, 520)

        self.touch_mode = hasattr(sys, "getandroidapilevel")
        self.joy_pos = None
        self.joy_vec = [0.0, 0.0]

        self.mode = "menu"
        self.server_addr = "127.0.0.1:7777"
        self.player_name = f"Hustler{random.randint(10, 99)}"
        self.selected_cls = 0
        self.editing_field = None
        self.menu_err = ""
        self.phone_open = False

        self.sim = None
        self.host_srv = None
        self.client = None
        self.local_pid = 1
        self.selected_cig = 0
        self.last_bullet_cnt = 0
        self.last_me_screen = (WIN_W / 2, WIN_H / 2)

    def lbl(self, text, color=(255, 255, 255), big=False):
        key = (text, tuple(color), big)
        surf = self._label_cache.get(key)
        if surf is None:
            if len(self._label_cache) > 250:
                self._label_cache.clear()
            f = self.font if big else self.small_font
            surf = f.render(text, True, color)
            self._label_cache[key] = surf
        return surf

    def get_night_surf(self, w, h):
        if self._night_surf is None or self._night_size != (w, h):
            self._night_surf = pygame.Surface((w, h), pygame.SRCALPHA)
            self._night_size = (w, h)
        return self._night_surf

    def start_solo(self):
        self.cleanup_net()
        self.sim = WorldSim()
        self.sim.add_player(1, self.player_name, self.selected_cls)
        self.sim.load_from_file()
        self.local_pid = 1
        self.mode = "solo"

    def start_host_and_join(self):
        self.cleanup_net()
        try:
            self.host_srv = SmokeServer("0.0.0.0", 7777, max_players=4, quiet=True)
            self.host_srv.start(blocking=False)
            self.client = NetClient("127.0.0.1", 7777, self.player_name, self.selected_cls)
            self.mode = "net"
            self.menu_err = ""
        except Exception as e:
            self.menu_err = f"Host failed: {e}"
            self.cleanup_net()

    def start_join(self):
        self.cleanup_net()
        try:
            host, _, port_s = self.server_addr.strip().partition(":")
            port = int(port_s or "7777")
            self.client = NetClient(host or "127.0.0.1", port, self.player_name, self.selected_cls)
            self.mode = "net"
            self.menu_err = ""
        except Exception as e:
            self.menu_err = f"Connect failed: {e}"
            self.cleanup_net()

    def cleanup_net(self):
        if self.mode == "solo" and self.sim:
            try:
                self.sim.save_to_file()
            except Exception:
                pass
        if self.client:
            self.client.close()
            self.client = None
        if self.host_srv:
            self.host_srv.stop()
            self.host_srv = None

    def trigger_act(self, act, ang=None):
        if act == "phone":
            self.phone_open = not self.phone_open
            return
        if self.mode == "solo" and self.sim:
            self.sim.handle_action(self.local_pid, act, ang)
        elif self.mode == "net" and self.client:
            payload = {"t": "act", "act": act}
            if ang is not None:
                payload["ang"] = ang
            self.client.send(payload)
        if act == "craft" and self.snd_craft:
            self.snd_craft.play()
        elif act == "sell" and self.snd_sell:
            self.snd_sell.play()
        elif act == "puff" and self.snd_puff:
            self.snd_puff.play()
        elif act == "shoot" and self.snd_shoot:
            self.snd_shoot.play()
        elif act == "taunt" and self.snd_taunt:
            self.snd_taunt.play()

    def touch_buttons(self, w, h):
        r = 25
        return {
            "CRAFT": (w - 390, h - 125, r, (90, 190, 255), "craft"),
            "SELL": (w - 330, h - 145, r, (100, 230, 120), "sell"),
            "MIX": (w - 270, h - 125, r, (240, 155, 255), "mix"),
            "PACK": (w - 210, h - 145, r, (240, 200, 90), "pack"),
            "PUFF": (w - 150, h - 125, r, (190, 240, 100), "puff"),
            "SHOOT": (w - 75, h - 135, r + 6, (255, 95, 95), "shoot"),
            "BOX": (w - 390, h - 55, r, (220, 175, 110), "box"),
            "BRIBE": (w - 330, h - 55, r, (255, 165, 200), "bribe"),
            "CART": (w - 270, h - 55, r, (140, 235, 255), "cart"),
            "HIDE": (w - 210, h - 55, r, (255, 220, 110), "hide"),
            "TAUNT": (w - 150, h - 55, r, (220, 145, 255), "taunt"),
            "PHONE": (w - 75, h - 55, r, (130, 210, 255), "phone"),
        }

    def draw_googly_dude(self, x, y, body_col, hat=None, wobble=0.0, scale=1.0, gun_ang=None, tier=1, glow=False, vip=False, eff=""):
        ix, iy = int(x), int(y)
        if glow:
            pygame.draw.circle(self.screen, (90, 255, 180), (ix, iy), int(24 * scale), 3)
        if eff == "spicy":
            pygame.draw.circle(self.screen, (255, 110, 40), (ix, iy), int(22 * scale), 2)
        elif eff == "sparkle":
            pygame.draw.circle(self.screen, (255, 170, 255), (ix + random.randint(-10, 10), iy + random.randint(-14, 10)), 3)
        leg_off = math.sin(wobble) * 9 * scale
        pygame.draw.line(self.screen, (25, 25, 30), (ix - 6, iy + 10), (ix - 9 - leg_off, iy + 23 * scale), 4)
        pygame.draw.line(self.screen, (25, 25, 30), (ix + 6, iy + 10), (ix + 9 + leg_off, iy + 23 * scale), 4)
        pygame.draw.ellipse(self.screen, body_col, (ix - 14 * scale, iy - 16 * scale, 28 * scale, 32 * scale))
        pygame.draw.ellipse(self.screen, (20, 20, 25), (ix - 14 * scale, iy - 16 * scale, 28 * scale, 32 * scale), 2)
        for ex in (-5, 5):
            pygame.draw.circle(self.screen, (255, 255, 255), (int(ix + ex * scale), int(iy - 5 * scale)), int(5 * scale))
            px_o = math.cos(wobble * 0.7 + ex) * 2
            py_o = math.sin(wobble * 0.7) * 2
            pygame.draw.circle(self.screen, (10, 10, 15), (int(ix + ex * scale + px_o), int(iy - 5 * scale + py_o)), int(2.5 * scale))
        if hat == "cop":
            col = (240, 60, 60) if tier >= 3 else (25, 45, 120)
            pygame.draw.rect(self.screen, col, (ix - 15, iy - 25, 30, 10))
            pygame.draw.rect(self.screen, (255, 215, 60), (ix - 4, iy - 22, 8, 5))
        elif hat == "rival":
            pygame.draw.rect(self.screen, (145, 60, 200), (ix - 14, iy - 22, 28, 9))
        elif vip:
            pygame.draw.polygon(self.screen, (255, 215, 60), [(ix - 10, iy - 16), (ix - 12, iy - 28), (ix - 4, iy - 21), (ix, iy - 30), (ix + 4, iy - 21), (ix + 12, iy - 28), (ix + 10, iy - 16)])
        if gun_ang is not None:
            length = 30 if tier >= 2 else 23
            gx, gy = ix + math.cos(gun_ang) * length, iy + math.sin(gun_ang) * length
            pygame.draw.line(self.screen, (35, 35, 40), (ix + 6, iy), (gx, gy), 7 if tier >= 2 else 5)
            pygame.draw.circle(self.screen, (255, 190, 50), (int(gx), int(gy)), 4)

    def draw_city(self, cam_x, cam_y, w, h, night=False, biz_owners=None):
        self.screen.fill((58, 104, 62) if night else (88, 154, 86))
        for dx, dy, dw, dh, col, name in DISTRICTS:
            sx, sy = int(dx - cam_x), int(dy - cam_y)
            if sx + dw < 0 or sy + dh < 0 or sx > w or sy > h:
                continue
            pygame.draw.rect(self.screen, col, (sx, sy, dw, dh), border_radius=20)
            self.screen.blit(self.lbl(name, (240, 250, 200)), (sx + 16, sy + 12))

        # Viewport-culled roads
        y0 = max(0, int(cam_y // 60) * 60)
        y1 = min(WORLD_H, int(cam_y + h) + 60)
        x0 = max(0, int(cam_x // 60) * 60)
        x1 = min(WORLD_W, int(cam_x + w) + 60)
        for gx in ROAD_XS:
            rx = int(gx - cam_x)
            if -70 < rx < w + 70:
                pygame.draw.rect(self.screen, (135, 138, 145), (rx - 62, 0, 124, h))
                pygame.draw.rect(self.screen, (66, 70, 78), (rx - 46, 0, 92, h))
                for dy in range(y0, y1, 60):
                    pygame.draw.rect(self.screen, (240, 210, 70), (rx - 3, int(dy - cam_y), 6, 30))
        for gy in ROAD_YS:
            ry = int(gy - cam_y)
            if -70 < ry < h + 70:
                pygame.draw.rect(self.screen, (135, 138, 145), (0, ry - 62, w, 124))
                pygame.draw.rect(self.screen, (66, 70, 78), (0, ry - 46, w, 92))
                for dx in range(x0, x1, 60):
                    pygame.draw.rect(self.screen, (240, 210, 70), (int(dx - cam_x), ry - 3, 30, 6))
        for gx in ROAD_XS:
            for gy in ROAD_YS:
                rx, ry = int(gx - cam_x), int(gy - cam_y)
                if -80 < rx < w + 80 and -80 < ry < h + 80:
                    for s in range(-36, 40, 16):
                        pygame.draw.rect(self.screen, (235, 235, 235), (rx + s, ry - 54, 9, 12))
                        pygame.draw.rect(self.screen, (235, 235, 235), (rx + s, ry + 42, 9, 12))

        fx, fy, fr = FOUNTAIN
        if -120 < fx - cam_x < w + 120 and -120 < fy - cam_y < h + 120:
            px, py = int(fx - cam_x), int(fy - cam_y)
            pygame.draw.circle(self.screen, (170, 175, 185), (px, py), fr)
            pygame.draw.circle(self.screen, (75, 175, 235), (px, py), fr - 10)
            pygame.draw.circle(self.screen, (190, 235, 255), (px, py), 16)

        for bx, by, bw, bh, col, rcol, label in BUILDINGS:
            sx, sy = int(bx - cam_x), int(by - cam_y)
            if sx + bw < -40 or sy + bh < -40 or sx > w + 40 or sy > h + 40:
                continue
            pygame.draw.rect(self.screen, (30, 32, 38), (sx + 8, sy + 10, bw, bh), border_radius=8)
            pygame.draw.rect(self.screen, col, (sx, sy, bw, bh), border_radius=8)
            pygame.draw.rect(self.screen, rcol, (sx + 14, sy + 14, bw - 28, bh - 28), border_radius=6)
            pygame.draw.rect(self.screen, (130, 140, 150), (sx + 24, sy + 24, 28, 22))
            pygame.draw.rect(self.screen, (130, 140, 150), (sx + bw - 54, sy + bh - 46, 26, 22))
            t = self.lbl(label, (255, 240, 170))
            self.screen.blit(t, (sx + bw // 2 - t.get_width() // 2, sy + bh // 2 - 8))

        hqx, hqy = int(POLICE_HQ[0] - cam_x), int(POLICE_HQ[1] - cam_y)
        if -80 < hqx < w + 80 and -80 < hqy < h + 80:
            pygame.draw.circle(self.screen, (45, 65, 120), (hqx, hqy), 36)
            pygame.draw.circle(self.screen, (240, 210, 70), (hqx, hqy), 36, 3)
            ht = self.lbl("H", (240, 210, 70), big=True)
            self.screen.blit(ht, (hqx - ht.get_width() // 2, hqy - ht.get_height() // 2))

        for bx, by, msg in BILLBOARDS:
            sx, sy = int(bx - cam_x), int(by - cam_y)
            if -200 < sx < w + 200 and -100 < sy < h + 100:
                t = self.lbl(msg, (255, 245, 140))
                bw = t.get_width() + 20
                pygame.draw.rect(self.screen, (45, 35, 55), (sx - bw // 2, sy - 16, bw, 28), border_radius=6)
                pygame.draw.rect(self.screen, (255, 120, 180) if not night else (110, 255, 235), (sx - bw // 2, sy - 16, bw, 28), 2, border_radius=6)
                self.screen.blit(t, (sx - t.get_width() // 2, sy - 9))

        for bx, by in BENCHES:
            sx, sy = int(bx - cam_x), int(by - cam_y)
            if -120 < sx < w + 120 and -80 < sy < h + 80:
                pygame.draw.rect(self.screen, (165, 105, 55), (sx - 46, sy - 24, 92, 48), border_radius=8)
                pygame.draw.rect(self.screen, (245, 245, 230), (sx - 18, sy - 7, 36, 14))
                pygame.draw.rect(self.screen, (235, 155, 65), (sx - 18, sy - 7, 10, 14))
                t = self.lbl("ROLL BENCH [E] / PIGEON [P]")
                self.screen.blit(t, (sx - t.get_width() // 2, sy - 42))

        for mx, my in MIX_BENCHES:
            sx, sy = int(mx - cam_x), int(my - cam_y)
            if -120 < sx < w + 120 and -80 < sy < h + 80:
                pygame.draw.rect(self.screen, (130, 75, 175), (sx - 42, sy - 22, 84, 44), border_radius=8)
                pygame.draw.circle(self.screen, (120, 255, 210), (sx - 14, sy), 9)
                pygame.draw.circle(self.screen, (255, 120, 190), (sx + 14, sy), 9)
                t = self.lbl("MIX LAB [M] / CYCLE [N]", (245, 200, 255))
                self.screen.blit(t, (sx - t.get_width() // 2, sy - 40))

        for vx, vy in UPGRADE_VANS:
            sx, sy = int(vx - cam_x), int(vy - cam_y)
            if -120 < sx < w + 120 and -80 < sy < h + 80:
                pygame.draw.rect(self.screen, (185, 95, 225), (sx - 52, sy - 28, 104, 56), border_radius=12)
                t = self.lbl("SUS VAN: SPEED/HEAL [F]", (255, 255, 160))
                self.screen.blit(t, (sx - t.get_width() // 2, sy - 46))

        for gx, gy in GUN_VANS:
            sx, sy = int(gx - cam_x), int(gy - cam_y)
            if -120 < sx < w + 120 and -80 < sy < h + 80:
                pygame.draw.rect(self.screen, (205, 65, 65), (sx - 54, sy - 28, 108, 56), border_radius=12)
                pygame.draw.rect(self.screen, (40, 40, 45), (sx - 18, sy - 6, 36, 10))
                t = self.lbl("GUN VAN: BUY WEAPONS [F]", (255, 225, 120))
                self.screen.blit(t, (sx - t.get_width() // 2, sy - 46))

        for sx_p, sy_p in SAFEHOUSES:
            sx, sy = int(sx_p - cam_x), int(sy_p - cam_y)
            if -120 < sx < w + 120 and -80 < sy < h + 80:
                pygame.draw.rect(self.screen, (60, 170, 155), (sx - 44, sy - 26, 88, 52), border_radius=10)
                pygame.draw.rect(self.screen, (220, 255, 245), (sx - 44, sy - 26, 88, 52), 2, border_radius=10)
                t = self.lbl("SAFEHOUSE STASH [F]", (235, 255, 245))
                self.screen.blit(t, (sx - t.get_width() // 2, sy - 44))

        # Front Businesses (for laundering)
        for bi, (bname, bx, by, bcost, pinc, lrate) in enumerate(BUSINESSES):
            sx, sy = int(bx - cam_x), int(by - cam_y)
            if -140 < sx < w + 140 and -80 < sy < h + 80:
                owned = biz_owners and biz_owners[bi] is not None
                pygame.draw.circle(self.screen, (90, 245, 175) if owned else (255, 210, 75), (sx, sy), 18)
                txt = f"{bname}: OWNED (+${pinc})" if owned else f"BUY {bname} ${bcost} [F]"
                t = self.lbl(txt, (160, 255, 200) if owned else (255, 235, 130))
                self.screen.blit(t, (sx - t.get_width() // 2, sy - 34))

        for tx, ty in TREES:
            sx, sy = int(tx - cam_x), int(ty - cam_y)
            if -60 < sx < w + 60 and -60 < sy < h + 60:
                pygame.draw.circle(self.screen, (40, 105, 45), (sx, sy), 28)
                pygame.draw.circle(self.screen, (62, 145, 62), (sx - 6, sy - 6), 18)

    def draw_world(self, snap):
        w, h = self.screen.get_size()
        players = snap["players"]
        me = players.get(str(self.local_pid)) or next(iter(players.values()), None)
        if not me:
            return
        night = snap.get("wt", 0.0) >= 105.0
        shake = 6 if me.get("shake", 0) > 0 else 0
        sx_o = random.randint(-shake, shake) if shake else 0
        sy_o = random.randint(-shake, shake) if shake else 0
        cam_x = max(0, min(WORLD_W - w, me["x"] - w / 2)) + sx_o
        cam_y = max(0, min(WORLD_H - h, me["y"] - h / 2)) + sy_o
        self.last_me_screen = (me["x"] - cam_x, me["y"] - cam_y)

        self.draw_city(cam_x, cam_y, w, h, night=night, biz_owners=snap.get("biz"))

        # Active Dead Drop marker
        drop = me.get("drop", {"idx": 0, "need": 2, "reward": 240})
        ddx, ddy, dname = DEAD_DROPS[drop["idx"] % len(DEAD_DROPS)]
        dsx, dsy = int(ddx - cam_x), int(ddy - cam_y)
        if -140 < dsx < w + 140 and -80 < dsy < h + 80:
            pygame.draw.rect(self.screen, (255, 200, 60), (dsx - 20, dsy - 18, 40, 36), border_radius=6)
            pygame.draw.rect(self.screen, (40, 30, 15), (dsx - 20, dsy - 18, 40, 36), 3, border_radius=6)
            dt_l = self.lbl(f"DROP {drop['need']} CIGS -> ${drop['reward']} [F]", (255, 240, 130))
            self.screen.blit(dt_l, (dsx - dt_l.get_width() // 2, dsy - 38))

        for hx, hy, sp in snap.get("hydrants", []):
            sx, sy = int(hx - cam_x), int(hy - cam_y)
            if -60 < sx < w + 60 and -60 < sy < h + 60:
                pygame.draw.circle(self.screen, (225, 55, 55), (sx, sy), 9)
                if sp > 0:
                    pygame.draw.circle(self.screen, (110, 215, 255), (sx, sy), int(35 + (pygame.time.get_ticks() % 200) / 5), 3)

        for hx, hy, ready in snap["herbs"]:
            if ready:
                sx, sy = int(hx - cam_x), int(hy - cam_y)
                if -20 < sx < w + 20 and -20 < sy < h + 20:
                    pygame.draw.circle(self.screen, (50, 235, 90), (sx, sy), 11)
                    pygame.draw.circle(self.screen, (190, 255, 130), (sx - 3, sy - 3), 4)
        for tx, ty, ready in snap["trash"]:
            sx, sy = int(tx - cam_x), int(ty - cam_y)
            if -30 < sx < w + 30 and -30 < sy < h + 30:
                pygame.draw.rect(self.screen, (110, 125, 115) if ready else (70, 75, 75), (sx - 12, sy - 14, 24, 28), border_radius=4)
                if ready:
                    pygame.draw.circle(self.screen, (255, 230, 90), (sx, sy - 18), 4)

        for vx, vy, rider, kind, siren in snap.get("vehicles", []):
            sx, sy = int(vx - cam_x), int(vy - cam_y)
            if -60 < sx < w + 60 and -60 < sy < h + 60:
                if kind == "copcar":
                    pygame.draw.rect(self.screen, (35, 55, 125), (sx - 26, sy - 16, 52, 32), border_radius=8)
                    if siren:
                        sc = (255, 60, 60) if int(pygame.time.get_ticks() / 120) % 2 == 0 else (70, 150, 255)
                        pygame.draw.circle(self.screen, sc, (sx, sy - 10), 7)
                elif kind == "moped":
                    pygame.draw.rect(self.screen, (240, 110, 70), (sx - 20, sy - 10, 40, 20), border_radius=6)
                else:
                    pygame.draw.rect(self.screen, (190, 225, 245), (sx - 18, sy - 12, 36, 24), 3, border_radius=4)
                if rider is None:
                    lbl = "COP CAR [V]" if kind == "copcar" else ("MOPED [V]" if kind == "moped" else "CART [V]")
                    t = self.lbl(lbl, (170, 240, 255))
                    self.screen.blit(t, (sx - t.get_width() // 2, sy - 30))

        for pgx, pgy in snap.get("pigeons", []):
            sx, sy = int(pgx - cam_x), int(pgy - cam_y)
            if -20 < sx < w + 20 and -20 < sy < h + 20:
                pygame.draw.circle(self.screen, (220, 230, 245), (sx, sy), 9)
                pygame.draw.rect(self.screen, (20, 20, 25), (sx - 5, sy - 3, 10, 3))

        if snap.get("tax"):
            tx, ty = snap["tax"][0] - cam_x, snap["tax"][1] - cam_y
            self.draw_googly_dude(tx, ty, (210, 180, 100), wobble=pygame.time.get_ticks() / 80.0)
            tt = self.lbl("TAX AUDIT!", (255, 95, 95))
            self.screen.blit(tt, (tx - tt.get_width() // 2, ty - 42))

        for rx, ry, rw, rang in snap.get("rivals", []):
            sx, sy = rx - cam_x, ry - cam_y
            if -50 < sx < w + 50 and -50 < sy < h + 50:
                self.draw_googly_dude(sx, sy, (175, 85, 235), hat="rival", wobble=rw, gun_ang=rang)

        for n in snap["npcs"]:
            nx, ny = n["x"] - cam_x, n["y"] - cam_y
            if -60 < nx < w + 60 and -60 < ny < h + 60:
                self.draw_googly_dude(nx, ny, n["color"], wobble=n["wobble"], glow=(n["glow"] > 0), vip=n.get("vip", False), eff=n.get("effect", ""))
                if n.get("has_hat", True) and not n.get("vip"):
                    pygame.draw.rect(self.screen, (95, 75, 60), (int(nx - 10), int(ny - 20), 20, 6))
                if n.get("call_t", 0) > 0:
                    pygame.draw.rect(self.screen, (25, 25, 35), (nx + 12, ny - 22, 10, 16), border_radius=2)
                    pygame.draw.circle(self.screen, (255, 70, 70), (int(nx + 17), int(ny - 26)), 5)
                    t = self.small_font.render(f"911! {n['call_t']:.1f}s", True, (255, 100, 100))
                    pygame.draw.rect(self.screen, (35, 15, 15), (nx - t.get_width() // 2 - 5, ny - 52, t.get_width() + 10, 20), border_radius=6)
                    self.screen.blit(t, (nx - t.get_width() // 2, ny - 50))
                elif n["wants"] and n["cd"] <= 0:
                    t = self.lbl(("VIP " if n.get("vip") else "") + f"\"{n['craving']}\"", (255, 235, 130) if n.get("vip") else (255, 255, 255))
                    pygame.draw.rect(self.screen, (28, 28, 38), (nx - t.get_width() // 2 - 5, ny - 46, t.get_width() + 10, 19), border_radius=6)
                    self.screen.blit(t, (nx - t.get_width() // 2, ny - 44))

        for c in snap["cops"]:
            cx, cy = c["x"] - cam_x, c["y"] - cam_y
            if -80 < cx < w + 80 and -80 < cy < h + 80:
                if c["tier"] >= 2:
                    pygame.draw.rect(self.screen, (30, 40, 95), (cx - 28, cy - 18, 56, 36), border_radius=8)
                    siren = (255, 50, 60) if int(pygame.time.get_ticks() / 140) % 2 == 0 else (60, 140, 255)
                    pygame.draw.circle(self.screen, siren if c["alert"] else (120, 120, 150), (int(cx), int(cy - 14)), 6)
                self.draw_googly_dude(cx, cy, (75, 120, 235), hat="cop", wobble=c["wobble"], gun_ang=c["ang"], tier=c["tier"])
                if c["donut_t"] > 0:
                    pygame.draw.circle(self.screen, (255, 180, 210), (int(cx + 12), int(cy - 8)), 7, 3)
                if c["shout_t"] > 0:
                    t = self.lbl(c["shout"], (255, 240, 110))
                    self.screen.blit(t, (cx - t.get_width() // 2, cy - 50))

        for pid, p in players.items():
            px, py = p["x"] - cam_x, p["y"] - cam_y
            if p["disguised"]:
                pygame.draw.rect(self.screen, (195, 150, 90), (px - 22, py - 24, 44, 44), border_radius=4)
                pygame.draw.rect(self.screen, (70, 45, 20), (px - 22, py - 24, 44, 44), 3)
                t = self.lbl("NOT CIGS", (60, 35, 15))
                self.screen.blit(t, (px - t.get_width() // 2, py - 8))
            else:
                self.draw_googly_dude(px, py, p["color"], wobble=p["walk_anim"], scale=1.1)
                if WorldSim.shows_contraband(p):
                    cx2, cy2 = px + math.cos(p["facing"]) * 26, py + math.sin(p["facing"]) * 26
                    if p.get("gun", 0) > 0:
                        g_col = GUN_TYPES[p["gun"]][2]
                        pygame.draw.line(self.screen, (40, 42, 48), (px + 4, py), (cx2, cy2), 7)
                        pygame.draw.circle(self.screen, g_col, (int(cx2), int(cy2)), 4)
                    elif sum(p["cigs"]) > 0 or p.get("packs", 0) > 0 or len(p.get("mixed", [])) > 0:
                        pygame.draw.line(self.screen, (250, 250, 240), (px + 4, py), (cx2, cy2), 7)
                        pygame.draw.circle(self.screen, (255, 90, 20), (int(cx2), int(cy2)), 4)
                    else:
                        pygame.draw.circle(self.screen, (55, 235, 95), (int(cx2), int(cy2)), 8)
            tag = self.small_font.render(f"{p['name']} ${p['cash']+p.get('bank',0)}" + (" [CUFFED]" if p["busted_t"] > 0 else ""), True, (255, 255, 255))
            self.screen.blit(tag, (px - tag.get_width() // 2, py - 42))
            if p.get("emote_t", 0) > 0:
                et = self.lbl(p["emote"], (255, 240, 120))
                pygame.draw.rect(self.screen, (35, 35, 50), (px - et.get_width() // 2 - 5, py - 66, et.get_width() + 10, 20), border_radius=6)
                self.screen.blit(et, (px - et.get_width() // 2, py - 64))

        if len(snap["bullets"]) > self.last_bullet_cnt and self.snd_shoot:
            self.snd_shoot.play()
        self.last_bullet_cnt = len(snap["bullets"])

        for bx, by, kind in snap["bullets"]:
            sx, sy = int(bx - cam_x), int(by - cam_y)
            if kind == "rocket":
                pygame.draw.circle(self.screen, (110, 255, 175), (sx, sy), 8)
            elif kind == "pbullet":
                pygame.draw.circle(self.screen, (255, 165, 60), (sx, sy), 5)
            elif kind == "bubble":
                pygame.draw.circle(self.screen, (215, 130, 255), (sx, sy), 6, 2)
            else:
                col = (190, 220, 255) if kind == "cuffs" else (255, 230, 70)
                pygame.draw.circle(self.screen, col, (sx, sy), 6 if kind == "cuffs" else 4)
        for px, py, r, col in snap["puffs"]:
            pygame.draw.circle(self.screen, col, (int(px - cam_x), int(py - cam_y)), int(r), 3)

        # Cached Night Overlay (zero per-frame Surface allocation!)
        if night:
            dark = self.get_night_surf(w, h)
            dark.fill((10, 14, 34, 92))
            for lx, ly in STREETLIGHTS:
                sx, sy = int(lx - cam_x), int(ly - cam_y)
                if -90 < sx < w + 90 and -90 < sy < h + 90:
                    pygame.draw.circle(dark, (255, 230, 130, 18), (sx, sy), 85)
            self.screen.blit(dark, (0, 0))

        if snap.get("ev") == "DONUT RAIN":
            t_ms = pygame.time.get_ticks()
            for i in range(10):
                pygame.draw.circle(self.screen, (255, 170, 210), ((i * 113 + t_ms // 7) % w, (i * 97 + t_ms // 4) % h), 8, 3)

        for tx, ty, txt, col in snap["popups"]:
            lbl = self.font.render(txt, True, col)
            self.screen.blit(lbl, (int(tx - cam_x - lbl.get_width() // 2), int(ty - cam_y)))

        # HUD
        pygame.draw.rect(self.screen, (18, 20, 28), (12, 12, 545, 140), border_radius=12)
        cig_name, cig_val, cig_col, h_cost, s_cost = CIG_TYPES[self.selected_cig]
        m_name = MIXERS[me.get("selected_mix", 0) % len(MIXERS)][0]
        hud1 = self.font.render(f"DIRTY: ${me['cash']} | BANK: ${me.get('bank',0)} | STASH: ${me.get('stash_cash',0)} | HP: {int(me['hp'])}%", True, (255, 255, 255))
        hud2 = self.font.render(f"[{self.selected_cig+1}] {cig_name}: {me['cigs'][self.selected_cig]} | MIXED:{len(me.get('mixed',[]))} | PACKS:{me.get('packs',0)} | H:{me['leaves']} S:{me['scrap']} D:{me['donuts']}", True, cig_col)
        tod = "NIGHT (1.35x)" if night else "DAY"
        ev_s = f" | {snap['ev']}" if snap.get("ev") else ""
        lp_s = " | 30FPS" if self.low_power else ""
        hud3 = self.small_font.render(f"{tod}{ev_s}{lp_s} | {me.get('cls_name','')} | MIXER [N]: {m_name} (Free:{me.get('mix_tokens',0)}) | TAB: Phone", True, (140, 245, 255))
        stars = "WANTED: " + ("*" * me["wanted"] if me["wanted"] else "CHILL")
        exposed = WorldSim.shows_contraband(me)
        hand_txt = "EXPOSED!" if exposed else "CLEAN"
        gun_name = GUN_TYPES[me.get("gun", 0)][0]
        hud4 = self.font.render(f"{stars} | GUN: {gun_name} | HANDS: {hand_txt}", True, (255, 90, 95) if exposed else (140, 245, 160))
        self.screen.blit(hud1, (22, 18))
        self.screen.blit(hud2, (22, 45))
        self.screen.blit(hud3, (22, 74))
        self.screen.blit(hud4, (22, 102))

        # Mini-map
        mw, mh = 176, 126
        mx0, my0 = w - mw - 14, 14
        pygame.draw.rect(self.screen, (20, 28, 34), (mx0, my0, mw, mh), border_radius=8)
        pygame.draw.rect(self.screen, (120, 140, 160), (mx0, my0, mw, mh), 2, border_radius=8)
        for fx, fy in FARMS:
            pygame.draw.circle(self.screen, (90, 230, 90), (mx0 + int(fx / WORLD_W * mw), my0 + int(fy / WORLD_H * mh)), 4)
        for gx, gy in GUN_VANS:
            pygame.draw.circle(self.screen, (255, 80, 80), (mx0 + int(gx / WORLD_W * mw), my0 + int(gy / WORLD_H * mh)), 3)
        for sx_p, sy_p in SAFEHOUSES:
            pygame.draw.circle(self.screen, (90, 240, 220), (mx0 + int(sx_p / WORLD_W * mw), my0 + int(sy_p / WORLD_H * mh)), 3)
        pygame.draw.circle(self.screen, (255, 215, 60), (mx0 + int(ddx / WORLD_W * mw), my0 + int(ddy / WORLD_H * mh)), 5)
        for c in snap["cops"]:
            pygame.draw.circle(self.screen, (80, 150, 255), (mx0 + int(c["x"] / WORLD_W * mw), my0 + int(c["y"] / WORLD_H * mh)), 2)
        for p in players.values():
            pygame.draw.circle(self.screen, p["color"], (mx0 + int(p["x"] / WORLD_W * mw), my0 + int(p["y"] / WORLD_H * mh)), 4)

        # In-Game Phone Overlay (TAB / PHONE)
        if self.phone_open:
            pw, ph = 330, 310
            px0, py0 = 16, 164
            pygame.draw.rect(self.screen, (24, 28, 42), (px0, py0, pw, ph), border_radius=14)
            pygame.draw.rect(self.screen, (110, 200, 255), (px0, py0, pw, ph), 2, border_radius=14)
            self.screen.blit(self.font.render("BURNER PHONE [TAB]", True, (130, 225, 255)), (px0 + 14, py0 + 12))
            self.screen.blit(self.small_font.render(f"DEAD DROP: {dname}", True, (255, 225, 110)), (px0 + 14, py0 + 42))
            self.screen.blit(self.small_font.render(f"Bring {drop['need']} Cigs -> +${drop['reward']} Bank", True, (220, 230, 240)), (px0 + 14, py0 + 60))
            self.screen.blit(self.small_font.render("MISCHIEF CHECKLIST (Goose Mode):", True, (255, 180, 240)), (px0 + 14, py0 + 92))
            my_y = py0 + 112
            done_list = me.get("mischief_done", [])
            m_prog = me.get("mischief", {})
            for mk, mtitle, goal, rew in MISCHIEF_TASKS:
                done = mk in done_list
                col = (120, 255, 160) if done else (230, 230, 235)
                cur = min(goal, m_prog.get(mk, 0))
                self.screen.blit(self.small_font.render(f"[{'X' if done else ' '}] {mtitle} ({cur}/{goal}) +${rew}", True, col), (px0 + 14, my_y))
                my_y += 22
            biz_cnt = sum(1 for o in snap.get("biz", []) if o == self.local_pid)
            self.screen.blit(self.small_font.render(f"OWNED BUSINESSES: {biz_cnt}/{len(BUSINESSES)} (Laundering every 15s)", True, (140, 255, 210)), (px0 + 14, py0 + 215))
            c_title, _, c_goal, c_rew = CONTRACTS[me["contract_idx"] % len(CONTRACTS)]
            self.screen.blit(self.small_font.render(f"CONTRACT: {c_title} ({me['contract_prog']}/{c_goal}) +${c_rew}", True, (255, 235, 160)), (px0 + 14, py0 + 242))
            self.screen.blit(self.small_font.render("[L] Toggle 30FPS Low-Power Mode", True, (180, 190, 210)), (px0 + 14, py0 + 272))

        if len(players) > 1:
            ry = my0 + mh + 8
            for p in players.values():
                rt = self.small_font.render(f"{p['name']}: ${p['cash']+p.get('bank',0)}", True, p["color"])
                self.screen.blit(rt, (mx0, ry))
                ry += 18

        hint = self.small_font.render("WASD | Click/J Shoot | E Craft | M Mix | R Pack | P Pigeon | F Sell/Biz/Drop | H Hide | G Honk | Q Box | V Ride | TAB Phone | L 30FPS", True, (235, 235, 240))
        self.screen.blit(hint, (12, h - 22))

        if self.touch_mode:
            for name, (bx, by, br, col, _) in self.touch_buttons(w, h).items():
                pygame.draw.circle(self.screen, col, (bx, by), br)
                pygame.draw.circle(self.screen, (20, 20, 25), (bx, by), br, 3)
                t = self.small_font.render(name, True, (15, 15, 20))
                self.screen.blit(t, (bx - t.get_width() // 2, by - t.get_height() // 2))
            if self.joy_pos:
                pygame.draw.circle(self.screen, (255, 255, 255), (int(self.joy_pos[0]), int(self.joy_pos[1])), 44, 2)

        if me["busted_t"] > 0:
            ov = pygame.Surface((w, h), pygame.SRCALPHA)
            ov.fill((140, 15, 25, 150))
            self.screen.blit(ov, (0, 0))
            b1 = self.big_font.render("ARRESTED FOR ILLEGAL COUGHING!", True, (255, 240, 120))
            b2 = self.font.render(me["busted_msg"], True, (255, 255, 255))
            self.screen.blit(b1, (w // 2 - b1.get_width() // 2, h // 2 - 40))
            self.screen.blit(b2, (w // 2 - b2.get_width() // 2, h // 2 + 12))

    def menu_buttons(self, w, h):
        cx = w // 2
        cls_rects = [pygame.Rect(cx - 350 + i * 178, 170, 168, 58) for i in range(4)]
        return {
            "cls": cls_rects,
            "solo": pygame.Rect(cx - 180, 250, 360, 50),
            "host": pygame.Rect(cx - 180, 312, 360, 50),
            "join": pygame.Rect(cx - 180, 374, 360, 50),
            "addr": pygame.Rect(cx - 180, 442, 360, 40),
            "name": pygame.Rect(cx - 180, 492, 360, 40),
        }

    def draw_menu(self):
        w, h = self.screen.get_size()
        self.screen.fill((34, 40, 54))
        t1 = self.big_font.render("SMOKE EMPIRE: STEAM EDITION", True, (255, 230, 110))
        t2 = self.font.render("Pick Class -> Mix Blends, Launder Cash, Dodge Cops & Vape Bros! (4GB RAM Friendly)", True, (200, 220, 240))
        self.screen.blit(t1, (w // 2 - t1.get_width() // 2, 70))
        self.screen.blit(t2, (w // 2 - t2.get_width() // 2, 118))

        btns = self.menu_buttons(w, h)
        for i, r in enumerate(btns["cls"]):
            _, cname, _, _, ccol, cperk = CLASSES[i]
            sel = i == self.selected_cls
            pygame.draw.rect(self.screen, ccol if sel else (52, 58, 74), r, border_radius=10)
            pygame.draw.rect(self.screen, (255, 255, 255) if sel else (25, 28, 36), r, 3 if sel else 2, border_radius=10)
            lbl1 = self.small_font.render(cname, True, (15, 18, 22) if sel else (235, 235, 245))
            lbl2 = self.small_font.render(cperk, True, (25, 28, 34) if sel else (180, 190, 210))
            self.screen.blit(lbl1, (r.centerx - lbl1.get_width() // 2, r.y + 9))
            self.screen.blit(lbl2, (r.centerx - lbl2.get_width() // 2, r.y + 30))

        labels = [
            ("solo", "1. PLAY SOLO (OFFLINE + SAVE)", (85, 195, 115)),
            ("host", "2. HOST 4-PLAYER SERVER + PLAY", (90, 155, 240)),
            ("join", "3. JOIN 4-PLAYER SERVER", (235, 155, 75)),
        ]
        for key, txt, col in labels:
            r = btns[key]
            pygame.draw.rect(self.screen, col, r, border_radius=12)
            pygame.draw.rect(self.screen, (20, 20, 25), r, 3, border_radius=12)
            lbl = self.font.render(txt, True, (18, 22, 28))
            self.screen.blit(lbl, (r.centerx - lbl.get_width() // 2, r.centery - lbl.get_height() // 2))

        for key, title, val in [("addr", "Server IP:Port", self.server_addr), ("name", "Player Name", self.player_name)]:
            r = btns[key]
            active = self.editing_field == key
            pygame.draw.rect(self.screen, (52, 60, 78) if active else (42, 48, 64), r, border_radius=8)
            pygame.draw.rect(self.screen, (255, 230, 110) if active else (110, 125, 150), r, 2, border_radius=8)
            lbl = self.font.render(f"{title}: {val}" + ("_" if active else ""), True, (255, 255, 255))
            self.screen.blit(lbl, (r.x + 12, r.centery - lbl.get_height() // 2))

        if self.menu_err:
            err = self.font.render(self.menu_err, True, (255, 100, 100))
            self.screen.blit(err, (w // 2 - err.get_width() // 2, 550))

    def run(self, max_frames=None, auto_solo=False):
        if auto_solo:
            self.start_solo()
        frames = 0
        running = True
        while running:
            dt = min(0.05, self.clock.tick(30 if self.low_power else 60) / 1000.0)
            w, h = self.screen.get_size()
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    running = False
                elif self.mode == "menu":
                    if ev.type == pygame.MOUSEBUTTONDOWN:
                        btns = self.menu_buttons(w, h)
                        self.editing_field = None
                        for i, r in enumerate(btns["cls"]):
                            if r.collidepoint(ev.pos):
                                self.selected_cls = i
                        if btns["solo"].collidepoint(ev.pos):
                            self.start_solo()
                        elif btns["host"].collidepoint(ev.pos):
                            self.start_host_and_join()
                        elif btns["join"].collidepoint(ev.pos):
                            self.start_join()
                        elif btns["addr"].collidepoint(ev.pos):
                            self.editing_field = "addr"
                        elif btns["name"].collidepoint(ev.pos):
                            self.editing_field = "name"
                    elif ev.type == pygame.KEYDOWN:
                        if self.editing_field:
                            if ev.key == pygame.K_RETURN:
                                self.editing_field = None
                            elif ev.key == pygame.K_BACKSPACE:
                                if self.editing_field == "addr":
                                    self.server_addr = self.server_addr[:-1]
                                else:
                                    self.player_name = self.player_name[:-1]
                            elif ev.unicode and len(ev.unicode) == 1 and ord(ev.unicode) >= 32:
                                if self.editing_field == "addr":
                                    self.server_addr += ev.unicode
                                else:
                                    self.player_name = (self.player_name + ev.unicode)[:14]
                        else:
                            if ev.key == pygame.K_1:
                                self.start_solo()
                            elif ev.key == pygame.K_2:
                                self.start_host_and_join()
                            elif ev.key == pygame.K_3:
                                self.start_join()
                            elif ev.key == pygame.K_ESCAPE:
                                running = False
                else:
                    if ev.type == pygame.KEYDOWN:
                        if ev.key == pygame.K_e:
                            self.trigger_act("craft")
                        elif ev.key == pygame.K_f:
                            self.trigger_act("sell")
                        elif ev.key == pygame.K_m:
                            self.trigger_act("mix")
                        elif ev.key == pygame.K_n:
                            self.trigger_act("cycle_mix")
                        elif ev.key == pygame.K_r:
                            self.trigger_act("pack")
                        elif ev.key == pygame.K_p:
                            self.trigger_act("pigeon")
                        elif ev.key == pygame.K_g:
                            self.trigger_act("taunt")
                        elif ev.key == pygame.K_SPACE:
                            self.trigger_act("puff")
                        elif ev.key == pygame.K_q:
                            self.trigger_act("box")
                        elif ev.key == pygame.K_h:
                            self.trigger_act("hide")
                        elif ev.key == pygame.K_j:
                            self.trigger_act("shoot")
                        elif ev.key == pygame.K_b:
                            self.trigger_act("bribe")
                        elif ev.key == pygame.K_v:
                            self.trigger_act("cart")
                        elif ev.key == pygame.K_TAB:
                            self.phone_open = not self.phone_open
                        elif ev.key == pygame.K_l:
                            self.low_power = not self.low_power
                        elif ev.key == pygame.K_t:
                            self.touch_mode = not self.touch_mode
                        elif ev.key in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4):
                            self.selected_cig = ev.key - pygame.K_1
                        elif ev.key == pygame.K_ESCAPE:
                            self.cleanup_net()
                            self.mode = "menu"
                    elif ev.type == pygame.MOUSEBUTTONDOWN:
                        mx, my = ev.pos
                        hit = False
                        if self.touch_mode:
                            for _, (bx, by, br, _, act) in self.touch_buttons(w, h).items():
                                if math.hypot(mx - bx, my - by) <= br + 8:
                                    self.trigger_act(act)
                                    hit = True
                                    break
                        if not hit and self.touch_mode and mx < w * 0.45 and my > h * 0.45:
                            self.joy_pos = (mx, my)
                        elif not hit and ev.button == 1:
                            ang = math.atan2(my - self.last_me_screen[1], mx - self.last_me_screen[0])
                            self.trigger_act("shoot", ang=ang)
                    elif ev.type == pygame.MOUSEBUTTONUP:
                        self.joy_pos = None
                        self.joy_vec = [0.0, 0.0]
                    elif ev.type == pygame.MOUSEMOTION and self.joy_pos:
                        dx = ev.pos[0] - self.joy_pos[0]
                        dy = ev.pos[1] - self.joy_pos[1]
                        self.joy_vec = [max(-1.0, min(1.0, dx / 45.0)), max(-1.0, min(1.0, dy / 45.0))]
                    elif ev.type == pygame.FINGERDOWN:
                        self.touch_mode = True
                        fx, fy = ev.x * w, ev.y * h
                        hit = False
                        for _, (bx, by, br, _, act) in self.touch_buttons(w, h).items():
                            if math.hypot(fx - bx, fy - by) <= br + 12:
                                self.trigger_act(act)
                                hit = True
                                break
                        if not hit and fx < w * 0.45 and fy > h * 0.45:
                            self.joy_pos = (fx, fy)
                    elif ev.type == pygame.FINGERMOTION and self.joy_pos:
                        dx = ev.x * w - self.joy_pos[0]
                        dy = ev.y * h - self.joy_pos[1]
                        self.joy_vec = [max(-1.0, min(1.0, dx / 45.0)), max(-1.0, min(1.0, dy / 45.0))]
                    elif ev.type == pygame.FINGERUP:
                        self.joy_pos = None
                        self.joy_vec = [0.0, 0.0]

            if self.mode == "menu":
                self.draw_menu()
            else:
                keys = pygame.key.get_pressed()
                mx = (keys[pygame.K_d] or keys[pygame.K_RIGHT]) - (keys[pygame.K_a] or keys[pygame.K_LEFT])
                my = (keys[pygame.K_s] or keys[pygame.K_DOWN]) - (keys[pygame.K_w] or keys[pygame.K_UP])
                if abs(self.joy_vec[0]) > 0.1 or abs(self.joy_vec[1]) > 0.1:
                    mx, my = self.joy_vec[0], self.joy_vec[1]
                sprint = bool(keys[pygame.K_LSHIFT] or keys[pygame.K_RSHIFT])

                if self.mode == "solo" and self.sim:
                    p = self.sim.players[self.local_pid]
                    p["dx"], p["dy"], p["sprint"], p["selected_cig"] = float(mx), float(my), sprint, self.selected_cig
                    self.sim.step(dt)
                    self.draw_world(self.sim.snapshot())
                elif self.mode == "net" and self.client:
                    self.client.send({"t": "input", "dx": float(mx), "dy": float(my), "sprint": sprint, "selected_cig": self.selected_cig})
                    self.local_pid = self.client.pid
                    if self.client.error:
                        self.menu_err = self.client.error
                        self.cleanup_net()
                        self.mode = "menu"
                    else:
                        with self.client.lock:
                            st = self.client.state
                        if st:
                            self.draw_world(st)
                        else:
                            self.screen.fill((25, 30, 40))
                            wt = self.font.render("Connecting to server...", True, (255, 255, 255))
                            self.screen.blit(wt, (w // 2 - wt.get_width() // 2, h // 2))

            pygame.display.flip()
            frames += 1
            if max_frames and frames >= max_frames:
                running = False
        self.cleanup_net()
        pygame.quit()


if __name__ == "__main__":
    max_f = int(os.environ.get("SMOKE_TEST_FRAMES", "0")) or None
    Game().run(max_frames=max_f, auto_solo=bool(max_f))
