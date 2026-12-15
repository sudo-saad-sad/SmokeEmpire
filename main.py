import math
import os
import random
import sys
from array import array

import pygame

# Ensure headless-safe audio fallback if no sound card is present
if "SDL_AUDIODRIVER" not in os.environ and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

WORLD_W, WORLD_H = 2600, 1800
WIN_W, WIN_H = 1100, 680
FPS = 60

# Absurd cigarette recipes
CIG_TYPES = [
    ("Cardboard Slim", 15, (230, 210, 160)),
    ("Mega Cough 3000", 35, (180, 255, 140)),
    ("Spicy Asphalt", 60, (255, 140, 110)),
    ("Uranium Menthol", 110, (100, 255, 220)),
]

COP_SHOUTS = [
    "FREEZE! NO SMOKING!",
    "DROP THE MENTHOL!",
    "MY LUNGS ARE LEGAL!",
    "STOP RESISTING!",
    "IS THAT CARDBOARD?!",
    "PEW PEW! LAW TIME!",
]

NPC_CRAVINGS = [
    "need stress stick",
    "got mint cough?",
    "monday ruined me",
    "sell me smoke pls",
    "i work in IT...",
]

BUY_REACTIONS = [
    "*COUGH* 10/10!",
    "TASTES LIKE TIRE!",
    "VERY LEGAL! THX!",
    "MY DOCTOR CRIES!",
    "SMOOVE...",
]


def make_beep(freq=440, dur=0.08, vol=0.2, slide=0.0):
    try:
        sr = 22050
        n = int(sr * dur)
        buf = array("h")
        for i in range(n):
            t = i / sr
            f = max(40, freq + slide * t)
            env = max(0.0, 1.0 - i / n)
            val = int(32767 * vol * env * (1 if math.sin(2 * math.pi * f * t) > 0 else -1))
            buf.append(val)
        return pygame.mixer.Sound(buffer=buf)
    except Exception:
        return None


class PopText:
    def __init__(self, x, y, text, color=(255, 255, 120), life=1.3):
        self.x, self.y = x, y
        self.text = text
        self.color = color
        self.life = life
        self.max_life = life

    def update(self, dt):
        self.y -= 34 * dt
        self.life -= dt
        return self.life > 0


class SmokePuff:
    def __init__(self, x, y, vx, vy, r, color, toxic=False):
        self.x, self.y = x, y
        self.vx, self.vy = vx, vy
        self.r = r
        self.color = color
        self.toxic = toxic
        self.life = 1.6 if toxic else 0.9
        self.max_life = self.life

    def update(self, dt):
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.vx *= 0.96
        self.vy *= 0.96
        self.r += (26 if self.toxic else 12) * dt
        self.life -= dt
        return self.life > 0


class Bullet:
    def __init__(self, x, y, dx, dy, speed=520, kind="bullet"):
        self.x, self.y = x, y
        self.vx = dx * speed
        self.vy = dy * speed
        self.kind = kind
        self.life = 2.0

    def update(self, dt):
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.life -= dt
        return 0 <= self.x <= WORLD_W and 0 <= self.y <= WORLD_H and self.life > 0


class BuyerNPC:
    def __init__(self, x, y):
        self.x, self.y = x, y
        self.vx = random.uniform(-45, 45)
        self.vy = random.uniform(-45, 45)
        self.timer = random.uniform(1.0, 3.5)
        self.wants = random.random() < 0.72
        self.craving = random.choice(NPC_CRAVINGS)
        self.color = random.choice([(255, 190, 110), (140, 210, 255), (230, 150, 255), (190, 245, 150)])
        self.wobble = random.uniform(0, 6.28)
        self.cooldown = 0.0

    def update(self, dt):
        self.timer -= dt
        self.cooldown = max(0.0, self.cooldown - dt)
        self.wobble += dt * 7
        if self.timer <= 0:
            self.timer = random.uniform(1.5, 4.0)
            ang = random.uniform(0, math.tau)
            spd = random.uniform(20, 65)
            self.vx, self.vy = math.cos(ang) * spd, math.sin(ang) * spd
            if self.cooldown <= 0 and random.random() < 0.45:
                self.wants = True
                self.craving = random.choice(NPC_CRAVINGS)
        self.x = max(60, min(WORLD_W - 60, self.x + self.vx * dt))
        self.y = max(60, min(WORLD_H - 60, self.y + self.vy * dt))


class Cop:
    def __init__(self, x, y, has_car=False):
        self.x, self.y = x, y
        self.has_car = has_car
        self.ang = random.uniform(0, math.tau)
        self.patrol_t = random.uniform(1.0, 3.0)
        self.shoot_cd = random.uniform(0.4, 1.1)
        self.cough_t = 0.0
        self.shout = ""
        self.shout_t = 0.0
        self.alert = False
        self.wobble = random.uniform(0, 6.28)

    def update(self, dt, px, py, wanted, disguised, puffs, bullets, popups, snd_shoot):
        self.wobble += dt * 10
        self.shoot_cd = max(0.0, self.shoot_cd - dt)
        self.shout_t = max(0.0, self.shout_t - dt)

        # Check toxic smoke cough stun!
        for p in puffs:
            if p.toxic and math.hypot(p.x - self.x, p.y - self.y) < p.r + 18:
                if self.cough_t <= 0:
                    popups.append(PopText(self.x, self.y - 36, "*COUGH COUGH!*", (160, 255, 130), 1.0))
                self.cough_t = 1.6
                break

        if self.cough_t > 0:
            self.cough_t -= dt
            self.x += random.uniform(-35, 35) * dt
            self.y += random.uniform(-35, 35) * dt
            return

        dist = math.hypot(px - self.x, py - self.y)
        detect_range = (240 if disguised else 520) + wanted * 55
        self.alert = wanted > 0 and dist < detect_range and not (disguised and dist > 115)

        if self.alert:
            dx = (px - self.x) / max(1.0, dist)
            dy = (py - self.y) / max(1.0, dist)
            self.ang = math.atan2(dy, dx)
            spd = (215 if self.has_car else 145) + wanted * 12
            if dist > 95:
                self.x += dx * spd * dt
                self.y += dy * spd * dt
            if self.shout_t <= 0 and random.random() < 0.03:
                self.shout = random.choice(COP_SHOUTS)
                self.shout_t = 1.8
            # Shoot gun!
            if self.shoot_cd <= 0 and dist < 440:
                self.shoot_cd = max(0.45, 1.35 - wanted * 0.14)
                spread = random.uniform(-0.14, 0.14)
                sa = self.ang + spread
                gun_x = self.x + math.cos(self.ang) * 26
                gun_y = self.y + math.sin(self.ang) * 26
                kind = "cuffs" if dist < 170 and random.random() < 0.3 else "bullet"
                bullets.append(Bullet(gun_x, gun_y, math.cos(sa), math.sin(sa), 470 + wanted * 35, kind))
                if snd_shoot:
                    snd_shoot.play()
        else:
            self.patrol_t -= dt
            if self.patrol_t <= 0:
                self.patrol_t = random.uniform(1.5, 3.5)
                self.ang = random.uniform(0, math.tau)
            spd = 110 if self.has_car else 65
            self.x += math.cos(self.ang) * spd * dt
            self.y += math.sin(self.ang) * spd * dt

        self.x = max(50, min(WORLD_W - 50, self.x))
        self.y = max(50, min(WORLD_H - 50, self.y))


class Game:
    def __init__(self):
        pygame.init()
        try:
            pygame.mixer.init(22050, -16, 1, 512)
        except Exception:
            pass
        self.screen = pygame.display.set_mode((WIN_W, WIN_H), pygame.RESIZABLE)
        pygame.display.set_caption("SMOKE EMPIRE: Totally Legal Edition")
        self.clock = pygame.time.Clock()
        self.font = pygame.font.SysFont("arial", 18, bold=True)
        self.big_font = pygame.font.SysFont("arial", 34, bold=True)
        self.small_font = pygame.font.SysFont("arial", 13, bold=True)

        self.snd_craft = make_beep(520, 0.08, 0.18, 300)
        self.snd_sell = make_beep(660, 0.11, 0.22, 420)
        self.snd_shoot = make_beep(220, 0.07, 0.2, -900)
        self.snd_puff = make_beep(150, 0.16, 0.2, -120)
        self.snd_bust = make_beep(180, 0.35, 0.25, -240)

        self.touch_mode = hasattr(sys, "getandroidapilevel")
        self.joy_pos = None
        self.joy_vec = [0.0, 0.0]

        self.reset_world()

    def reset_world(self):
        self.px, self.py = 520.0, 520.0
        self.facing = 0.0
        self.hp = 100.0
        self.cash = 50
        self.leaves = 6
        self.cigs = [1, 0, 0, 0]
        self.selected_cig = 0
        self.wanted = 0
        self.heat_timer = 0.0
        self.disguised = False
        self.puff_cd = 0.0
        self.roll_speed_lvl = 1
        self.shoe_lvl = 1
        self.total_sold = 0
        self.busted_t = 0.0
        self.busted_msg = ""
        self.walk_anim = 0.0
        self.craft_prog = 0.0
        self.screen_shake = 0.0

        # Open world landmarks
        self.farms = [(280, 320), (340, 1380), (2220, 380)]
        self.benches = [(580, 540), (1320, 880), (2060, 1320)]
        self.upgrade_vans = [(960, 420), (1780, 920)]
        self.police_hq = (1300, 1460)

        self.herbs = []
        for fx, fy in self.farms:
            for _ in range(9):
                self.herbs.append([fx + random.randint(-150, 150), fy + random.randint(-130, 130), True, 0.0])

        self.npcs = [
            BuyerNPC(random.randint(150, WORLD_W - 150), random.randint(150, WORLD_H - 150))
            for _ in range(28)
        ]
        self.cops = [
            Cop(random.randint(300, WORLD_W - 300), random.randint(300, WORLD_H - 300), has_car=(i % 3 == 0))
            for i in range(9)
        ]
        self.bullets = []
        self.puffs = []
        self.popups = [
            PopText(self.px, self.py - 50, "GRAB HERBS -> ROLL -> SELL!", (255, 255, 130), 4.0)
        ]

    def try_craft(self):
        if self.busted_t > 0:
            return
        near_bench = any(math.hypot(bx - self.px, by - self.py) < 95 for bx, by in self.benches)
        cost = self.selected_cig + 1
        if not near_bench:
            self.popups.append(PopText(self.px, self.py - 40, "FIND A ROLL BENCH!", (255, 160, 100)))
            return
        if self.leaves < cost:
            self.popups.append(PopText(self.px, self.py - 40, f"NEED {cost} HERBS!", (255, 120, 120)))
            return
        self.leaves -= cost
        self.cigs[self.selected_cig] += 1
        name, _, col = CIG_TYPES[self.selected_cig]
        self.popups.append(PopText(self.px, self.py - 45, f"+1 {name}!", col))
        self.add_heat(0.4)
        if self.snd_craft:
            self.snd_craft.play()

    def try_sell_or_buy(self):
        if self.busted_t > 0:
            return
        # Check upgrade van first
        for vx, vy in self.upgrade_vans:
            if math.hypot(vx - self.px, vy - self.py) < 95:
                price = 120 * self.shoe_lvl
                if self.cash >= price:
                    self.cash -= price
                    self.shoe_lvl += 1
                    self.hp = 100.0
                    self.popups.append(PopText(self.px, self.py - 50, "TURBO ROLLERBLADES!", (120, 255, 255)))
                    if self.snd_sell:
                        self.snd_sell.play()
                else:
                    self.popups.append(PopText(self.px, self.py - 50, f"UPGRADE COSTS ${price}!", (255, 200, 120)))
                return

        # Try selling to nearest buyer NPC
        best = None
        best_d = 95
        for n in self.npcs:
            d = math.hypot(n.x - self.px, n.y - self.py)
            if d < best_d and n.wants and n.cooldown <= 0:
                best = n
                best_d = d
        if not best:
            self.popups.append(PopText(self.px, self.py - 40, "NO BUYER NEARBY!", (255, 170, 120)))
            return

        # Pick best available cigarette
        idx = self.selected_cig
        if self.cigs[idx] <= 0:
            avail = [i for i, c in enumerate(self.cigs) if c > 0]
            if not avail:
                self.popups.append(PopText(self.px, self.py - 40, "NO CIGARETTES! CRAFT SOME!", (255, 110, 110)))
                return
            idx = avail[-1]
        self.cigs[idx] -= 1
        name, val, _ = CIG_TYPES[idx]
        bonus = random.randint(0, val // 3)
        earned = val + bonus
        self.cash += earned
        self.total_sold += 1
        self.disguised = False  # Selling blows box cover!
        best.wants = False
        best.cooldown = 7.0
        self.popups.append(PopText(best.x, best.y - 35, random.choice(BUY_REACTIONS), (160, 255, 180)))
        self.popups.append(PopText(self.px, self.py - 50, f"+${earned} ({name})", (120, 255, 120)))
        self.add_heat(1.1)
        if self.snd_sell:
            self.snd_sell.play()

    def try_puff(self):
        if self.busted_t > 0 or self.puff_cd > 0:
            return
        avail = [i for i, c in enumerate(self.cigs) if c > 0]
        if not avail:
            self.popups.append(PopText(self.px, self.py - 40, "NEED A CIG TO SMOKE!", (255, 140, 140)))
            return
        self.cigs[avail[0]] -= 1
        self.puff_cd = 1.1
        # Rocket cough dash!
        self.px = max(40, min(WORLD_W - 40, self.px + math.cos(self.facing) * 115))
        self.py = max(40, min(WORLD_H - 40, self.py + math.sin(self.facing) * 115))
        for _ in range(10):
            ang = random.uniform(0, math.tau)
            spd = random.uniform(20, 95)
            col = random.choice([(150, 255, 120), (210, 240, 180), (255, 190, 240)])
            self.puffs.append(SmokePuff(self.px, self.py, math.cos(ang) * spd, math.sin(ang) * spd, 22, col, toxic=True))
        self.popups.append(PopText(self.px, self.py - 45, "*MEGA COUGH BOOST!*", (170, 255, 130)))
        self.add_heat(0.5)
        if self.snd_puff:
            self.snd_puff.play()

    def toggle_box(self):
        if self.busted_t > 0:
            return
        self.disguised = not self.disguised
        msg = "STEALTH BOX ON!" if self.disguised else "BOX OFF!"
        self.popups.append(PopText(self.px, self.py - 45, msg, (235, 200, 130)))

    def add_heat(self, amount):
        self.heat_timer = 14.0
        old = self.wanted
        self.wanted = min(5, max(self.wanted, int(self.wanted + amount) if random.random() < amount else self.wanted))
        if self.wanted == 0 and amount >= 0.9:
            self.wanted = 1
        if self.wanted > old:
            self.popups.append(PopText(self.px, self.py - 70, f"WANTED: {'*' * self.wanted}!", (255, 80, 90), 1.8))
            # Spawn extra armed cop nearby!
            ang = random.uniform(0, math.tau)
            cx = max(60, min(WORLD_W - 60, self.px + math.cos(ang) * 520))
            cy = max(60, min(WORLD_H - 60, self.py + math.sin(ang) * 520))
            self.cops.append(Cop(cx, cy, has_car=(self.wanted >= 3)))

    def get_busted(self):
        self.busted_t = 2.8
        fine = min(self.cash, 40 + self.wanted * 35)
        confiscated = sum(self.cigs)
        self.cash -= fine
        self.cigs = [0, 0, 0, 0]
        self.wanted = 0
        self.disguised = False
        self.busted_msg = f"BUSTED! -{fine}$ FINE & {confiscated} CIGS CONFISCATED!"
        self.screen_shake = 0.4
        if self.snd_bust:
            self.snd_bust.play()

    def touch_buttons(self, w, h):
        r = 36
        return {
            "CRAFT": (w - 165, h - 135, r, (90, 190, 255)),
            "SELL": (w - 75, h - 160, r, (100, 230, 120)),
            "PUFF": (w - 165, h - 55, r, (190, 240, 100)),
            "BOX": (w - 75, h - 75, r, (220, 175, 110)),
        }

    def handle_action_pos(self, mx, my):
        w, h = self.screen.get_size()
        for name, (bx, by, br, _) in self.touch_buttons(w, h).items():
            if math.hypot(mx - bx, my - by) <= br + 8:
                if name == "CRAFT":
                    self.try_craft()
                elif name == "SELL":
                    self.try_sell_or_buy()
                elif name == "PUFF":
                    self.try_puff()
                elif name == "BOX":
                    self.toggle_box()
                return True
        if mx < w * 0.45 and my > h * 0.45:
            self.joy_pos = (mx, my)
            return True
        return False

    def update(self, dt):
        if self.screen_shake > 0:
            self.screen_shake = max(0.0, self.screen_shake - dt)
        if self.busted_t > 0:
            self.busted_t -= dt
            if self.busted_t <= 0:
                self.px, self.py = self.police_hq[0], self.police_hq[1] + 95
                self.hp = 100.0
                self.popups.append(PopText(self.px, self.py - 45, "FREE! BACK TO CRIME!", (255, 255, 120), 2.0))
            return

        self.puff_cd = max(0.0, self.puff_cd - dt)
        if self.wanted > 0:
            self.heat_timer -= dt
            if self.heat_timer <= 0:
                self.wanted -= 1
                self.heat_timer = 12.0

        keys = pygame.key.get_pressed()
        mx = (keys[pygame.K_d] or keys[pygame.K_RIGHT]) - (keys[pygame.K_a] or keys[pygame.K_LEFT])
        my = (keys[pygame.K_s] or keys[pygame.K_DOWN]) - (keys[pygame.K_w] or keys[pygame.K_UP])
        if abs(self.joy_vec[0]) > 0.1 or abs(self.joy_vec[1]) > 0.1:
            mx, my = self.joy_vec[0], self.joy_vec[1]

        mag = math.hypot(mx, my)
        if mag > 0.05:
            mx /= max(1.0, mag)
            my /= max(1.0, mag)
            sprint = 1.45 if (keys[pygame.K_LSHIFT] or keys[pygame.K_RSHIFT]) else 1.0
            box_slow = 0.65 if self.disguised else 1.0
            spd = (210 + (self.shoe_lvl - 1) * 45) * sprint * box_slow
            self.px = max(35, min(WORLD_W - 35, self.px + mx * spd * dt))
            self.py = max(35, min(WORLD_H - 35, self.py + my * spd * dt))
            self.facing = math.atan2(my, mx)
            self.walk_anim += dt * 14 * sprint

        # Auto-pick tobacco herbs
        for h in self.herbs:
            if h[2]:
                if math.hypot(h[0] - self.px, h[1] - self.py) < 42:
                    h[2] = False
                    h[3] = 9.0
                    self.leaves += 1
                    self.popups.append(PopText(h[0], h[1] - 20, "+1 HERB", (140, 255, 140), 0.9))
            else:
                h[3] -= dt
                if h[3] <= 0:
                    h[2] = True

        for n in self.npcs:
            n.update(dt)

        for c in self.cops:
            c.update(dt, self.px, self.py, self.wanted, self.disguised, self.puffs, self.bullets, self.popups, self.snd_shoot)
            if self.wanted > 0 and c.cough_t <= 0 and math.hypot(c.x - self.px, c.y - self.py) < 34:
                self.get_busted()
                return

        # Bullets
        kept_b = []
        for b in self.bullets:
            if not b.update(dt):
                continue
            if math.hypot(b.x - self.px, b.y - self.py) < 22:
                dmg = 34 if b.kind == "cuffs" else 22
                self.hp -= dmg
                self.screen_shake = 0.15
                self.popups.append(PopText(self.px, self.py - 40, "BONK! -HP" if b.kind == "bullet" else "CUFFED!", (255, 80, 80), 0.9))
                if self.hp <= 0:
                    self.get_busted()
                    return
                continue
            kept_b.append(b)
        self.bullets = kept_b

        self.puffs = [p for p in self.puffs if p.update(dt)]
        self.popups = [t for t in self.popups if t.update(dt)]

    def draw_googly_dude(self, surf, x, y, body_col, hat=None, wobble=0.0, scale=1.0, gun_ang=None):
        ix, iy = int(x), int(y)
        # Flailing noodle legs
        leg_off = math.sin(wobble) * 9 * scale
        pygame.draw.line(surf, (30, 30, 35), (ix - 6, iy + 10), (ix - 9 - leg_off, iy + 24 * scale), 4)
        pygame.draw.line(surf, (30, 30, 35), (ix + 6, iy + 10), (ix + 9 + leg_off, iy + 24 * scale), 4)
        # Wobbly bean body
        pygame.draw.ellipse(surf, body_col, (ix - 14 * scale, iy - 16 * scale, 28 * scale, 32 * scale))
        pygame.draw.ellipse(surf, (25, 25, 30), (ix - 14 * scale, iy - 16 * scale, 28 * scale, 32 * scale), 2)
        # Googly eyes!
        for ex in (-5, 5):
            pygame.draw.circle(surf, (255, 255, 255), (int(ix + ex * scale), int(iy - 5 * scale)), int(5 * scale))
            px_off = math.cos(wobble * 0.7 + ex) * 2
            py_off = math.sin(wobble * 0.7) * 2
            pygame.draw.circle(surf, (10, 10, 15), (int(ix + ex * scale + px_off), int(iy - 5 * scale + py_off)), int(2.5 * scale))
        if hat == "cop":
            pygame.draw.rect(surf, (25, 45, 120), (ix - 15, iy - 25, 30, 10))
            pygame.draw.rect(surf, (255, 215, 60), (ix - 4, iy - 22, 8, 5))
        if gun_ang is not None:
            gx = ix + math.cos(gun_ang) * 24
            gy = iy + math.sin(gun_ang) * 24
            pygame.draw.line(surf, (40, 40, 45), (ix + 6, iy), (gx, gy), 6)
            pygame.draw.circle(surf, (255, 190, 50), (int(gx), int(gy)), 4)

    def draw(self):
        w, h = self.screen.get_size()
        sx = random.randint(-7, 7) if self.screen_shake > 0 else 0
        sy = random.randint(-7, 7) if self.screen_shake > 0 else 0
        cam_x = max(0, min(WORLD_W - w, self.px - w / 2)) + sx
        cam_y = max(0, min(WORLD_H - h, self.py - h / 2)) + sy

        # Grass + absurd checkerboard road grid
        self.screen.fill((95, 165, 92))
        for gx in range(0, WORLD_W, 450):
            rx = int(gx - cam_x)
            pygame.draw.rect(self.screen, (72, 75, 84), (rx - 45, -cam_y, 90, WORLD_H))
            for dy in range(0, WORLD_H, 60):
                pygame.draw.rect(self.screen, (240, 210, 70), (rx - 4, int(dy - cam_y), 8, 30))
        for gy in range(0, WORLD_H, 450):
            ry = int(gy - cam_y)
            pygame.draw.rect(self.screen, (72, 75, 84), (-cam_x, ry - 45, WORLD_W, 90))
            for dx in range(0, WORLD_W, 60):
                pygame.draw.rect(self.screen, (240, 210, 70), (int(dx - cam_x), ry - 4, 30, 8))

        # Landmarks: Farms
        for fx, fy in self.farms:
            x, y = int(fx - cam_x), int(fy - cam_y)
            pygame.draw.rect(self.screen, (115, 82, 48), (x - 165, y - 140, 330, 280), border_radius=18)
            lbl = self.small_font.render("GRANDMA'S LEGAL MINT FARM", True, (240, 255, 180))
            self.screen.blit(lbl, (x - lbl.get_width() // 2, y - 132))

        # Herbs
        for hx, hy, ready, _ in self.herbs:
            if ready:
                x, y = int(hx - cam_x), int(hy - cam_y)
                pygame.draw.circle(self.screen, (50, 235, 90), (x, y), 12)
                pygame.draw.circle(self.screen, (190, 255, 130), (x - 4, y - 4), 5)

        # Roll Benches
        for bx, by in self.benches:
            x, y = int(bx - cam_x), int(by - cam_y)
            pygame.draw.rect(self.screen, (165, 105, 55), (x - 46, y - 24, 92, 48), border_radius=8)
            pygame.draw.rect(self.screen, (245, 245, 230), (x - 18, y - 7, 36, 14))
            pygame.draw.rect(self.screen, (235, 155, 65), (x - 18, y - 7, 10, 14))
            lbl = self.small_font.render("ROLL BENCH [E]", True, (255, 255, 255))
            self.screen.blit(lbl, (x - lbl.get_width() // 2, y - 44))

        # Upgrade Vans
        for vx, vy in self.upgrade_vans:
            x, y = int(vx - cam_x), int(vy - cam_y)
            pygame.draw.rect(self.screen, (185, 95, 225), (x - 52, y - 28, 104, 56), border_radius=12)
            lbl = self.small_font.render(f"SUS VAN: SPEED ${120 * self.shoe_lvl} [F]", True, (255, 255, 160))
            self.screen.blit(lbl, (x - lbl.get_width() // 2, y - 48))

        # Police HQ
        hqx, hqy = int(self.police_hq[0] - cam_x), int(self.police_hq[1] - cam_y)
        pygame.draw.rect(self.screen, (55, 80, 145), (hqx - 85, hqy - 55, 170, 110), border_radius=10)
        lbl = self.font.render("NO-FUN POLICE HQ", True, (255, 230, 120))
        self.screen.blit(lbl, (hqx - lbl.get_width() // 2, hqy - 12))

        # Buyers
        for n in self.npcs:
            nx, ny = n.x - cam_x, n.y - cam_y
            self.draw_googly_dude(self.screen, nx, ny, n.color, wobble=n.wobble)
            if n.wants and n.cooldown <= 0:
                t = self.small_font.render(f"\"{n.craving}\"", True, (255, 255, 255))
                pygame.draw.rect(self.screen, (30, 30, 40), (nx - t.get_width() // 2 - 5, ny - 46, t.get_width() + 10, 19), border_radius=6)
                self.screen.blit(t, (nx - t.get_width() // 2, ny - 44))

        # Cops (with cars + guns!)
        for c in self.cops:
            cx, cy = c.x - cam_x, c.y - cam_y
            if c.has_car:
                pygame.draw.rect(self.screen, (30, 40, 95), (cx - 28, cy - 18, 56, 36), border_radius=8)
                siren = (255, 50, 60) if int(pygame.time.get_ticks() / 140) % 2 == 0 else (60, 140, 255)
                pygame.draw.circle(self.screen, siren if c.alert else (120, 120, 150), (int(cx), int(cy - 14)), 6)
            self.draw_googly_dude(self.screen, cx, cy, (75, 120, 235), hat="cop", wobble=c.wobble, gun_ang=c.ang)
            if c.shout_t > 0:
                t = self.small_font.render(c.shout, True, (255, 240, 110))
                self.screen.blit(t, (cx - t.get_width() // 2, cy - 48))

        # Player
        px, py = self.px - cam_x, self.py - cam_y
        if self.disguised:
            pygame.draw.rect(self.screen, (195, 150, 90), (px - 22, py - 24, 44, 44), border_radius=4)
            pygame.draw.rect(self.screen, (70, 45, 20), (px - 22, py - 24, 44, 44), 3)
            t = self.small_font.render("NOT CIGS", True, (60, 35, 15))
            self.screen.blit(t, (px - t.get_width() // 2, py - 8))
        else:
            self.draw_googly_dude(self.screen, px, py, (255, 115, 95), wobble=self.walk_anim, scale=1.1)
            # Giant comedy cigarette in hand
            cx2 = px + math.cos(self.facing) * 26
            cy2 = py + math.sin(self.facing) * 26
            pygame.draw.line(self.screen, (250, 250, 240), (px + 4, py), (cx2, cy2), 7)
            pygame.draw.circle(self.screen, (255, 90, 20), (int(cx2), int(cy2)), 4)

        # Bullets & Smoke Puffs
        for b in self.bullets:
            bx, by = int(b.x - cam_x), int(b.y - cam_y)
            col = (190, 220, 255) if b.kind == "cuffs" else (255, 230, 70)
            pygame.draw.circle(self.screen, col, (bx, by), 6 if b.kind == "cuffs" else 4)
        for p in self.puffs:
            pygame.draw.circle(self.screen, p.color, (int(p.x - cam_x), int(p.y - cam_y)), int(p.r), 3)

        # Floating Popups
        for t in self.popups:
            lbl = self.font.render(t.text, True, t.color)
            self.screen.blit(lbl, (int(t.x - cam_x - lbl.get_width() // 2), int(t.y - cam_y)))

        # HUD
        pygame.draw.rect(self.screen, (18, 20, 28), (12, 12, 430, 108), border_radius=12)
        stars = "WANTED: " + ("*" * self.wanted if self.wanted else "CHILL")
        cig_name, cig_val, cig_col = CIG_TYPES[self.selected_cig]
        hud1 = self.font.render(f"CASH: ${self.cash}   HERBS: {self.leaves}   HP: {int(self.hp)}%", True, (255, 255, 255))
        hud2 = self.font.render(f"[{self.selected_cig + 1}] {cig_name} (${cig_val}): {self.cigs[self.selected_cig]}   TOTAL SOLD: {self.total_sold}", True, cig_col)
        hud3 = self.font.render(stars, True, (255, 90, 95) if self.wanted else (140, 245, 160))
        self.screen.blit(hud1, (24, 20))
        self.screen.blit(hud2, (24, 48))
        self.screen.blit(hud3, (24, 76))

        # Mini-map (Open World)
        mw, mh = 156, 108
        mx0, my0 = w - mw - 14, 14
        pygame.draw.rect(self.screen, (20, 28, 34), (mx0, my0, mw, mh), border_radius=8)
        pygame.draw.rect(self.screen, (120, 140, 160), (mx0, my0, mw, mh), 2, border_radius=8)
        for fx, fy in self.farms:
            pygame.draw.circle(self.screen, (90, 230, 90), (mx0 + int(fx / WORLD_W * mw), my0 + int(fy / WORLD_H * mh)), 4)
        for bx, by in self.benches:
            pygame.draw.circle(self.screen, (240, 170, 70), (mx0 + int(bx / WORLD_W * mw), my0 + int(by / WORLD_H * mh)), 4)
        for c in self.cops:
            pygame.draw.circle(self.screen, (80, 150, 255), (mx0 + int(c.x / WORLD_W * mw), my0 + int(c.y / WORLD_H * mh)), 2)
        pygame.draw.circle(self.screen, (255, 90, 90), (mx0 + int(self.px / WORLD_W * mw), my0 + int(self.py / WORLD_H * mh)), 4)

        # Controls hint & Touch HUD
        hint = self.small_font.render("WASD Move | E Craft | F Sell/Van | SPACE Cough-Dash | Q Box | 1-4 Cig Type | T Touch HUD", True, (230, 230, 235))
        self.screen.blit(hint, (16, h - 24))
        if self.touch_mode:
            for name, (bx, by, br, col) in self.touch_buttons(w, h).items():
                pygame.draw.circle(self.screen, col, (bx, by), br)
                pygame.draw.circle(self.screen, (20, 20, 25), (bx, by), br, 3)
                t = self.small_font.render(name, True, (15, 15, 20))
                self.screen.blit(t, (bx - t.get_width() // 2, by - t.get_height() // 2))
            if self.joy_pos:
                pygame.draw.circle(self.screen, (255, 255, 255), (int(self.joy_pos[0]), int(self.joy_pos[1])), 44, 2)

        # Busted screen
        if self.busted_t > 0:
            ov = pygame.Surface((w, h), pygame.SRCALPHA)
            ov.fill((140, 15, 25, 150))
            self.screen.blit(ov, (0, 0))
            b1 = self.big_font.render("ARRESTED FOR ILLEGAL COUGHING!", True, (255, 240, 120))
            b2 = self.font.render(self.busted_msg, True, (255, 255, 255))
            self.screen.blit(b1, (w // 2 - b1.get_width() // 2, h // 2 - 40))
            self.screen.blit(b2, (w // 2 - b2.get_width() // 2, h // 2 + 12))

        pygame.display.flip()

    def run(self, max_frames=None):
        frames = 0
        running = True
        while running:
            dt = min(0.05, self.clock.tick(FPS) / 1000.0)
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    running = False
                elif ev.type == pygame.KEYDOWN:
                    if ev.key == pygame.K_e:
                        self.try_craft()
                    elif ev.key == pygame.K_f:
                        self.try_sell_or_buy()
                    elif ev.key == pygame.K_SPACE:
                        self.try_puff()
                    elif ev.key == pygame.K_q:
                        self.toggle_box()
                    elif ev.key == pygame.K_t:
                        self.touch_mode = not self.touch_mode
                    elif ev.key in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4):
                        self.selected_cig = ev.key - pygame.K_1
                    elif ev.key == pygame.K_ESCAPE:
                        running = False
                elif ev.type == pygame.MOUSEBUTTONDOWN:
                    self.touch_mode = True
                    self.handle_action_pos(*ev.pos)
                elif ev.type == pygame.MOUSEBUTTONUP:
                    self.joy_pos = None
                    self.joy_vec = [0.0, 0.0]
                elif ev.type == pygame.MOUSEMOTION and self.joy_pos:
                    dx = ev.pos[0] - self.joy_pos[0]
                    dy = ev.pos[1] - self.joy_pos[1]
                    self.joy_vec = [max(-1.0, min(1.0, dx / 45.0)), max(-1.0, min(1.0, dy / 45.0))]
                elif ev.type == pygame.FINGERDOWN:
                    self.touch_mode = True
                    w, h = self.screen.get_size()
                    self.handle_action_pos(ev.x * w, ev.y * h)
                elif ev.type == pygame.FINGERMOTION and self.joy_pos:
                    w, h = self.screen.get_size()
                    dx = ev.x * w - self.joy_pos[0]
                    dy = ev.y * h - self.joy_pos[1]
                    self.joy_vec = [max(-1.0, min(1.0, dx / 45.0)), max(-1.0, min(1.0, dy / 45.0))]
                elif ev.type == pygame.FINGERUP:
                    self.joy_pos = None
                    self.joy_vec = [0.0, 0.0]

            self.update(dt)
            self.draw()
            frames += 1
            if max_frames and frames >= max_frames:
                running = False
        pygame.quit()


if __name__ == "__main__":
    max_f = int(os.environ.get("SMOKE_TEST_FRAMES", "0")) or None
    Game().run(max_frames=max_f)
