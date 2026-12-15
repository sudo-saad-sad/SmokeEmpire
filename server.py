import argparse
import json
import math
import random
import socket
import threading
import time

from world_data import (
    BENCHES,
    BUY_REACTIONS,
    CIG_TYPES,
    CONTRACTS,
    COP_SHOUTS,
    FARMS,
    GUN_TYPES,
    GUN_VANS,
    NPC_CRAVINGS,
    PLAYER_COLORS,
    POLICE_HQ,
    UPGRADE_VANS,
    WORLD_H,
    WORLD_W,
    collide_world,
    free_spawn,
    point_in_building,
)


class WorldSim:
    """Shared authoritative world simulation used by both Solo mode and 4-Player Server."""

    def __init__(self):
        self.players = {}  # pid -> dict
        self.herbs = []
        for fx, fy in FARMS:
            for _ in range(10):
                hx = max(70, min(WORLD_W - 70, fx + random.randint(-170, 170)))
                hy = max(70, min(WORLD_H - 70, fy + random.randint(-150, 150)))
                self.herbs.append([float(hx), float(hy), True, 0.0])

        self.trash = []
        for _ in range(22):
            tx, ty = free_spawn()
            self.trash.append([tx, ty, True, 0.0])

        self.carts = []
        for _ in range(8):
            cx, cy = free_spawn()
            self.carts.append([cx, cy, None])  # [x, y, rider_pid]

        self.npcs = []
        for _ in range(38):
            nx, ny = free_spawn()
            wants = random.random() < 0.65
            self.npcs.append({
                "x": nx, "y": ny,
                "vx": random.uniform(-45, 45), "vy": random.uniform(-45, 45),
                "timer": random.uniform(1.0, 3.5),
                "wants": wants,
                "snitch": (not wants) or (random.random() < 0.35),
                "call_t": 0.0,
                "call_pid": None,
                "craving": random.choice(NPC_CRAVINGS),
                "color": random.choice([(255, 195, 115), (140, 210, 255), (230, 150, 255), (190, 245, 150)]),
                "wobble": random.uniform(0, 6.28),
                "cd": 0.0,
                "glow": 0.0,
            })

        self.cops = []
        for i in range(4):
            cx, cy = POLICE_HQ[0] + random.randint(-90, 90), POLICE_HQ[1] + 95 + random.randint(-20, 40)
            self.cops.append(self._make_cop(cx, cy, tier=2 if i == 0 else 1))

        self.bullets = []
        self.puffs = []
        self.popups = []

    def _make_cop(self, x, y, tier=1, target_x=None, target_y=None):
        # tier 1: foot cop w/ pistol, tier 2: squad car w/ shotgun, tier 3: chief w/ donut-bazooka
        return {
            "x": float(x), "y": float(y), "ang": random.uniform(0, math.tau),
            "tier": tier, "hp": 60 if tier == 1 else (110 if tier == 2 else 200),
            "patrol_t": random.uniform(1.0, 3.0),
            "shoot_cd": random.uniform(0.5, 1.2), "cough_t": 0.0, "donut_t": 0.0,
            "shout": "", "shout_t": 0.0, "alert": False, "wobble": random.uniform(0, 6.28),
            "dispatch_x": target_x, "dispatch_y": target_y,
        }

    @staticmethod
    def shows_contraband(p):
        has_goods = p["leaves"] > 0 or sum(p["cigs"]) > 0 or p.get("gun", 0) > 0
        return bool(p.get("holding", True) and not p.get("disguised", False) and has_goods)

    def add_player(self, pid, name):
        idx = (len(self.players)) % len(PLAYER_COLORS)
        sx, sy = 560.0 + idx * 45, 580.0 + idx * 30
        c = CONTRACTS[0]
        self.players[pid] = {
            "id": pid, "name": name[:14] or f"P{pid}",
            "x": sx, "y": sy, "facing": 0.0,
            "color": PLAYER_COLORS[idx],
            "hp": 100.0, "cash": 60, "leaves": 6, "scrap": 1, "donuts": 1,
            "cigs": [1, 0, 0, 0], "selected_cig": 0,
            "gun": 0, "shoot_cd": 0.0,
            "wanted": 0, "heat_t": 0.0, "disguised": False, "holding": False, "puff_cd": 0.0,
            "shoe_lvl": 1, "total_sold": 0, "busted_t": 0.0, "busted_msg": "",
            "walk_anim": 0.0, "cart_idx": None,
            "dx": 0.0, "dy": 0.0, "sprint": False,
            "contract_idx": 0, "contract_prog": 0, "contract_goal": c[2],
            "shake": 0.0,
        }
        self.pop(sx, sy - 48, f"{self.players[pid]['name']} JOINED!", PLAYER_COLORS[idx], 2.2)
        return self.players[pid]

    def remove_player(self, pid):
        p = self.players.pop(pid, None)
        if p and p["cart_idx"] is not None:
            ci = p["cart_idx"]
            if 0 <= ci < len(self.carts) and self.carts[ci][2] == pid:
                self.carts[ci][2] = None

    def pop(self, x, y, text, color=(255, 255, 120), life=1.4):
        self.popups.append({"x": float(x), "y": float(y), "text": text, "color": list(color), "life": life})

    def _progress_contract(self, p, kind, amt=1):
        ci = p["contract_idx"] % len(CONTRACTS)
        title, c_kind, goal, reward = CONTRACTS[ci]
        if c_kind != kind:
            return
        p["contract_prog"] += amt
        if p["contract_prog"] >= goal:
            p["cash"] += reward
            p["contract_idx"] = (p["contract_idx"] + 1) % len(CONTRACTS)
            p["contract_prog"] = 0
            p["contract_goal"] = CONTRACTS[p["contract_idx"]][2]
            self.pop(p["x"], p["y"] - 68, f"CONTRACT DONE! +${reward}", (120, 255, 240), 2.2)

    def _dispatch_from_hq(self, tx, ty, wanted_lvl=1):
        if len(self.cops) >= 18:
            # Re-dispatch an idle cop from HQ/patrol if cap reached
            idle = next((c for c in self.cops if not c["alert"]), None)
            if idle:
                idle["x"], idle["y"] = float(POLICE_HQ[0]), float(POLICE_HQ[1] + 95)
                idle["dispatch_x"], idle["dispatch_y"] = float(tx), float(ty)
                idle["shout"], idle["shout_t"] = "DISPATCHED FROM HQ!", 2.0
                return
        tier = 3 if wanted_lvl >= 5 else (2 if wanted_lvl >= 2 else 1)
        hqx, hqy = float(POLICE_HQ[0] + random.randint(-30, 30)), float(POLICE_HQ[1] + 95)
        cop = self._make_cop(hqx, hqy, tier=tier, target_x=tx, target_y=ty)
        cop["shout"], cop["shout_t"] = "911 DISPATCH! MOVING OUT!", 2.2
        self.cops.append(cop)

    def _add_heat(self, p, amount, dispatch=True):
        p["heat_t"] = 16.0
        old = p["wanted"]
        if p["wanted"] == 0 and amount >= 0.8:
            p["wanted"] = 1
        elif random.random() < amount:
            p["wanted"] = min(5, p["wanted"] + 1)
        if p["wanted"] > old:
            self.pop(p["x"], p["y"] - 72, f"WANTED: {'*' * p['wanted']}!", (255, 85, 95), 1.9)
            if dispatch:
                self._dispatch_from_hq(p["x"], p["y"], p["wanted"])

    def _bust_player(self, p):
        p["busted_t"] = 4.0
        fine = min(p["cash"], 40 + p["wanted"] * 35)
        conf = sum(p["cigs"])
        p["cash"] -= fine
        p["cigs"] = [0, 0, 0, 0]
        p["wanted"] = 0
        p["disguised"] = False
        if p["cart_idx"] is not None:
            self.carts[p["cart_idx"]][2] = None
            p["cart_idx"] = None
        p["busted_msg"] = f"BUSTED! -${fine} & {conf} CIGS CONFISCATED!"
        p["shake"] = 0.4
        self.pop(p["x"], p["y"] - 50, "HANDCUFFED! (TEAM CAN RESCUE!)", (255, 90, 90), 2.5)

    def handle_action(self, pid, act, ang=None):
        p = self.players.get(pid)
        if not p or p["busted_t"] > 0:
            return
        if act == "shoot":
            g = p.get("gun", 0)
            if g <= 0:
                self.pop(p["x"], p["y"] - 42, "BUY A GUN AT GUN VAN!", (255, 170, 100))
                return
            if p["shoot_cd"] > 0:
                return
            g_name, _, _, dmg, cd, pellets, spd = GUN_TYPES[g]
            p["shoot_cd"] = cd
            p["disguised"] = False
            p["holding"] = True
            # Auto-aim nearest cop if no explicit angle passed (touch friendly!)
            aim = ang
            if aim is None:
                near_c = min(self.cops, key=lambda c: math.hypot(c["x"] - p["x"], c["y"] - p["y"]), default=None)
                if near_c and math.hypot(near_c["x"] - p["x"], near_c["y"] - p["y"]) < 480:
                    aim = math.atan2(near_c["y"] - p["y"], near_c["x"] - p["x"])
                else:
                    aim = p["facing"]
            p["facing"] = aim
            gx = p["x"] + math.cos(aim) * 24
            gy = p["y"] + math.sin(aim) * 24
            kind = "rocket" if g == 3 else "pbullet"
            for i in range(pellets):
                spread = 0.0 if pellets == 1 else (i - (pellets - 1) / 2.0) * 0.13
                sa = aim + spread + random.uniform(-0.04, 0.04)
                self.bullets.append({
                    "x": gx, "y": gy, "vx": math.cos(sa) * spd, "vy": math.sin(sa) * spd,
                    "kind": kind, "life": 1.4, "owner": pid, "dmg": dmg,
                })
            self._add_heat(p, 0.45, dispatch=True)
            return
        if act == "box":
            p["disguised"] = not p["disguised"]
            self.pop(p["x"], p["y"] - 45, "STEALTH BOX ON!" if p["disguised"] else "BOX OFF!", (235, 200, 130))
        elif act == "hide":
            p["holding"] = not p["holding"]
            msg = "HANDS: SHOWING GOODS!" if p["holding"] else "HANDS: HIDDEN (INNOCENT)"
            self.pop(p["x"], p["y"] - 45, msg, (255, 200, 120) if p["holding"] else (140, 255, 190))
        elif act == "craft":
            near_bench = any(math.hypot(bx - p["x"], by - p["y"]) < 105 for bx, by in BENCHES)
            if not near_bench:
                self.pop(p["x"], p["y"] - 42, "FIND A ROLL BENCH!", (255, 165, 100))
                return
            idx = p["selected_cig"]
            name, _, col, h_cost, s_cost = CIG_TYPES[idx]
            if p["leaves"] < h_cost or p["scrap"] < s_cost:
                self.pop(p["x"], p["y"] - 42, f"NEED {h_cost} HERB + {s_cost} SCRAP!", (255, 120, 120))
                return
            p["leaves"] -= h_cost
            p["scrap"] -= s_cost
            p["cigs"][idx] += 1
            p["holding"] = True
            self.pop(p["x"], p["y"] - 45, f"+1 {name}!", col)
            self._add_heat(p, 0.35, dispatch=False)
        elif act == "sell":
            # 1) Rescue cuffed teammate?
            for oid, op in self.players.items():
                if oid != pid and op["busted_t"] > 0 and math.hypot(op["x"] - p["x"], op["y"] - p["y"]) < 85:
                    op["busted_t"] = 0.0
                    op["hp"] = 75.0
                    self.pop(op["x"], op["y"] - 55, f"RESCUED BY {p['name']}!", (130, 255, 190), 2.0)
                    return
            # 2) Gun Van?
            for gx, gy in GUN_VANS:
                if math.hypot(gx - p["x"], gy - p["y"]) < 105:
                    nxt = p["gun"] + 1
                    if nxt >= len(GUN_TYPES):
                        self.pop(p["x"], p["y"] - 50, "MAX WEAPON OWNED!", (140, 255, 220))
                        return
                    g_name, g_cost, g_col, *_ = GUN_TYPES[nxt]
                    if p["cash"] >= g_cost:
                        p["cash"] -= g_cost
                        p["gun"] = nxt
                        p["holding"] = True
                        self.pop(p["x"], p["y"] - 52, f"BOUGHT {g_name.upper()}! [CLICK/J]", g_col, 2.0)
                    else:
                        self.pop(p["x"], p["y"] - 50, f"{g_name.upper()} COSTS ${g_cost}!", (255, 190, 110))
                    return
            # 3) Upgrade van?
            for vx, vy in UPGRADE_VANS:
                if math.hypot(vx - p["x"], vy - p["y"]) < 105:
                    price = 120 * p["shoe_lvl"]
                    if p["cash"] >= price:
                        p["cash"] -= price
                        p["shoe_lvl"] += 1
                        p["hp"] = 100.0
                        self.pop(p["x"], p["y"] - 50, "TURBO ROLLERBLADES + HEAL!", (120, 255, 255))
                    else:
                        self.pop(p["x"], p["y"] - 50, f"UPGRADE COSTS ${price}!", (255, 200, 120))
                    return
            # 3) Sell to nearest buyer
            best, best_d = None, 105.0
            for n in self.npcs:
                d = math.hypot(n["x"] - p["x"], n["y"] - p["y"])
                if d < best_d and n["wants"] and n["cd"] <= 0:
                    best, best_d = n, d
            if not best:
                self.pop(p["x"], p["y"] - 42, "NO BUYER NEARBY!", (255, 170, 120))
                return
            idx = p["selected_cig"]
            if p["cigs"][idx] <= 0:
                avail = [i for i, c in enumerate(p["cigs"]) if c > 0]
                if not avail:
                    self.pop(p["x"], p["y"] - 42, "NO CIGARETTES! CRAFT SOME!", (255, 110, 110))
                    return
                idx = avail[-1]
            p["cigs"][idx] -= 1
            name, val, _, _, _ = CIG_TYPES[idx]
            earned = val + random.randint(0, val // 3)
            p["cash"] += earned
            p["total_sold"] += 1
            p["disguised"] = False
            p["holding"] = True
            best["wants"] = False
            best["cd"] = 7.0
            if idx == 3:
                best["glow"] = 8.0
            self.pop(best["x"], best["y"] - 35, random.choice(BUY_REACTIONS), (160, 255, 180))
            self.pop(p["x"], p["y"] - 52, f"+${earned} ({name})", (120, 255, 120))
            self._progress_contract(p, "sell", 1)
            self._add_heat(p, 0.95 if idx >= 2 else 0.75, dispatch=False)
        elif act == "puff":
            if p["puff_cd"] > 0:
                return
            avail = [i for i, c in enumerate(p["cigs"]) if c > 0]
            if not avail:
                self.pop(p["x"], p["y"] - 42, "NEED A CIG TO SMOKE!", (255, 140, 140))
                return
            p["cigs"][avail[0]] -= 1
            p["holding"] = True
            p["puff_cd"] = 1.0
            nx = p["x"] + math.cos(p["facing"]) * 125
            ny = p["y"] + math.sin(p["facing"]) * 125
            p["x"], p["y"] = collide_world(nx, ny, 16)
            for _ in range(9):
                ang = random.uniform(0, math.tau)
                spd = random.uniform(25, 95)
                col = random.choice([(150, 255, 120), (210, 240, 180), (255, 190, 240)])
                self.puffs.append({
                    "x": p["x"], "y": p["y"], "vx": math.cos(ang) * spd, "vy": math.sin(ang) * spd,
                    "r": 22.0, "color": col, "toxic": True, "life": 1.8,
                })
            self.pop(p["x"], p["y"] - 46, "*MEGA COUGH BOOST!*", (170, 255, 130))
            self._progress_contract(p, "puff", 1)
            self._add_heat(p, 0.4)
        elif act == "bribe":
            near_cop = next((c for c in self.cops if math.hypot(c["x"] - p["x"], c["y"] - p["y"]) < 190 and c["donut_t"] <= 0), None)
            if not near_cop:
                self.pop(p["x"], p["y"] - 42, "NO COP CLOSE TO BRIBE!", (255, 180, 110))
                return
            if p["donuts"] > 0:
                p["donuts"] -= 1
                near_cop["donut_t"] = 6.5
                near_cop["shout"] = "OH BOY! FREE DONUT!"
                near_cop["shout_t"] = 2.5
                p["wanted"] = max(0, p["wanted"] - 1)
                self.pop(p["x"], p["y"] - 48, "COP DISTRACTED BY DONUT!", (255, 220, 130))
                self._progress_contract(p, "bribe", 1)
            elif p["cash"] >= 60:
                p["cash"] -= 60
                near_cop["donut_t"] = 6.5
                near_cop["shout"] = "I SAW NOTHING!"
                near_cop["shout_t"] = 2.5
                p["wanted"] = max(0, p["wanted"] - 1)
                self.pop(p["x"], p["y"] - 48, "BRIBED COP (-$60)!", (140, 255, 180))
                self._progress_contract(p, "bribe", 1)
            else:
                self.pop(p["x"], p["y"] - 42, "NEED DONUT OR $60!", (255, 120, 120))
        elif act == "cart":
            if p["cart_idx"] is not None:
                self.carts[p["cart_idx"]][2] = None
                p["cart_idx"] = None
                self.pop(p["x"], p["y"] - 42, "PARKED CART", (200, 220, 255))
                return
            for i, c in enumerate(self.carts):
                if c[2] is None and math.hypot(c[0] - p["x"], c[1] - p["y"]) < 75:
                    c[2] = pid
                    p["cart_idx"] = i
                    self.pop(p["x"], p["y"] - 45, "TURBO SHOPPING CART!", (140, 240, 255))
                    self._progress_contract(p, "cart", 1)
                    return
            self.pop(p["x"], p["y"] - 42, "NO CART NEARBY!", (255, 180, 120))

    def step(self, dt):
        # Players
        for pid, p in list(self.players.items()):
            p["shake"] = max(0.0, p["shake"] - dt)
            if p["busted_t"] > 0:
                p["busted_t"] -= dt
                if p["busted_t"] <= 0:
                    p["x"], p["y"] = float(POLICE_HQ[0]), float(POLICE_HQ[1] + 95)
                    p["hp"] = 100.0
                    self.pop(p["x"], p["y"] - 45, "OUT OF JAIL! BACK TO CRIME!", (255, 255, 120), 2.0)
                continue

            p["puff_cd"] = max(0.0, p["puff_cd"] - dt)
            p["shoot_cd"] = max(0.0, p["shoot_cd"] - dt)
            if p["wanted"] > 0:
                p["heat_t"] -= dt
                if p["heat_t"] <= 0:
                    p["wanted"] -= 1
                    p["heat_t"] = 14.0

            mx, my = p["dx"], p["dy"]
            mag = math.hypot(mx, my)
            if mag > 0.05:
                mx /= max(1.0, mag)
                my /= max(1.0, mag)
                sprint = 1.45 if p["sprint"] else 1.0
                cart_mult = 1.72 if p["cart_idx"] is not None else 1.0
                box_slow = 0.65 if p["disguised"] else 1.0
                spd = (215 + (p["shoe_lvl"] - 1) * 42) * sprint * cart_mult * box_slow
                nx, ny = collide_world(p["x"] + mx * spd * dt, p["y"] + my * spd * dt, 16)
                p["x"], p["y"] = nx, ny
                p["facing"] = math.atan2(my, mx)
                p["walk_anim"] += dt * 14 * sprint
                if p["cart_idx"] is not None:
                    self.carts[p["cart_idx"]][0] = nx
                    self.carts[p["cart_idx"]][1] = ny

            # Pick herbs
            for h in self.herbs:
                if h[2] and math.hypot(h[0] - p["x"], h[1] - p["y"]) < 42:
                    h[2] = False
                    h[3] = 8.5
                    p["leaves"] += 1
                    p["holding"] = True
                    self.pop(h[0], h[1] - 20, "+1 HERB", (140, 255, 140), 0.9)

            # Loot trash cans (scrap / donuts / cash)
            for tr in self.trash:
                if tr[2] and math.hypot(tr[0] - p["x"], tr[1] - p["y"]) < 42:
                    tr[2] = False
                    tr[3] = 18.0
                    roll = random.random()
                    if roll < 0.55:
                        p["scrap"] += 1
                        self.pop(tr[0], tr[1] - 22, "+1 SCRAP", (215, 200, 160), 1.0)
                    elif roll < 0.85:
                        p["donuts"] += 1
                        self.pop(tr[0], tr[1] - 22, "+1 COP DONUT!", (255, 190, 220), 1.1)
                    else:
                        p["cash"] += 25
                        self.pop(tr[0], tr[1] - 22, "+$25 ALLEY CASH!", (130, 255, 130), 1.0)
                    self._progress_contract(p, "loot", 1)

        for h in self.herbs:
            if not h[2]:
                h[3] -= dt
                if h[3] <= 0:
                    h[2] = True
        for tr in self.trash:
            if not tr[2]:
                tr[3] -= dt
                if tr[3] <= 0:
                    tr[2] = True

        # Buyers & Snitch Citizens (calling 911 if they see contraband in hand!)
        active_players = [p for p in self.players.values() if p["busted_t"] <= 0]
        for n in self.npcs:
            n["timer"] -= dt
            n["cd"] = max(0.0, n["cd"] - dt)
            n["glow"] = max(0.0, n["glow"] - dt)
            n["wobble"] += dt * 7

            if n["call_t"] > 0:
                tp = self.players.get(n["call_pid"])
                if not tp or tp["busted_t"] > 0 or not self.shows_contraband(tp) or math.hypot(tp["x"] - n["x"], tp["y"] - n["y"]) > 340:
                    n["call_t"] = 0.0
                    n["call_pid"] = None
                    self.pop(n["x"], n["y"] - 36, "WAIT... NO GOODS?", (220, 220, 180), 0.9)
                else:
                    n["call_t"] -= dt
                    if n["call_t"] <= 0:
                        n["call_pid"] = None
                        n["cd"] = 10.0
                        self.pop(n["x"], n["y"] - 42, "911 SENT! COPS ON THE WAY!", (255, 95, 95), 1.8)
                        tp["wanted"] = min(5, max(1, tp["wanted"] + 1))
                        tp["heat_t"] = 18.0
                        self._dispatch_from_hq(tp["x"], tp["y"], tp["wanted"])
                continue

            if n["snitch"] and n["cd"] <= 0:
                spotted = next(
                    (p for p in active_players if self.shows_contraband(p) and math.hypot(p["x"] - n["x"], p["y"] - n["y"]) < 260),
                    None,
                )
                if spotted:
                    n["call_t"] = 2.2
                    n["call_pid"] = spotted["id"]
                    self.pop(n["x"], n["y"] - 38, "CALLING 911!", (255, 130, 90), 1.1)
                    continue

            if n["timer"] <= 0:
                n["timer"] = random.uniform(1.5, 4.0)
                ang = random.uniform(0, math.tau)
                spd = random.uniform(22, 65)
                n["vx"], n["vy"] = math.cos(ang) * spd, math.sin(ang) * spd
                if n["cd"] <= 0 and random.random() < 0.5:
                    n["wants"] = True
                    n["craving"] = random.choice(NPC_CRAVINGS)
            n["x"], n["y"] = collide_world(n["x"] + n["vx"] * dt, n["y"] + n["vy"] * dt, 14)

        # Cops (ONLY attack if they actually SEE contraband in hand!)
        for c in self.cops:
            c["wobble"] += dt * 10
            c["shoot_cd"] = max(0.0, c["shoot_cd"] - dt)
            c["shout_t"] = max(0.0, c["shout_t"] - dt)
            if c["donut_t"] > 0:
                c["donut_t"] -= dt
                c["alert"] = False
                continue

            for pf in self.puffs:
                if pf["toxic"] and math.hypot(pf["x"] - c["x"], pf["y"] - c["y"]) < pf["r"] + 20:
                    if c["cough_t"] <= 0:
                        self.pop(c["x"], c["y"] - 36, "*COUGH COUGH!*", (160, 255, 130), 1.0)
                    c["cough_t"] = 1.8
                    break
            if c["cough_t"] > 0:
                c["cough_t"] -= dt
                c["x"], c["y"] = collide_world(c["x"] + random.uniform(-35, 35) * dt, c["y"] + random.uniform(-35, 35) * dt, 16)
                continue

            target, best_d = None, 99999.0
            for p in active_players:
                if not self.shows_contraband(p):
                    continue
                d = math.hypot(p["x"] - c["x"], p["y"] - c["y"])
                det = 520 + p["wanted"] * 50
                if d < det and d < best_d:
                    target, best_d = p, d

            c["alert"] = target is not None
            if target:
                c["dispatch_x"], c["dispatch_y"] = None, None
                if target["wanted"] == 0:
                    target["wanted"] = 1
                    target["heat_t"] = 16.0
                dx = (target["x"] - c["x"]) / max(1.0, best_d)
                dy = (target["y"] - c["y"]) / max(1.0, best_d)
                c["ang"] = math.atan2(dy, dx)
                spd = (225 if c["tier"] >= 2 else 150) + target["wanted"] * 11
                if best_d > 90:
                    c["x"], c["y"] = collide_world(c["x"] + dx * spd * dt, c["y"] + dy * spd * dt, 16)
                if c["shout_t"] <= 0 and random.random() < 0.03:
                    c["shout"] = random.choice(COP_SHOUTS)
                    c["shout_t"] = 1.8
                if c["shoot_cd"] <= 0 and best_d < 490:
                    c["shoot_cd"] = max(0.45, 1.35 - target["wanted"] * 0.14)
                    gx = c["x"] + math.cos(c["ang"]) * 26
                    gy = c["y"] + math.sin(c["ang"]) * 26
                    if c["tier"] >= 2:
                        # Shotgun 3-pellet spread!
                        for off in (-0.18, 0.0, 0.18):
                            sa = c["ang"] + off
                            self.bullets.append({"x": gx, "y": gy, "vx": math.cos(sa) * 510, "vy": math.sin(sa) * 510, "kind": "bullet", "life": 1.6})
                    else:
                        sa = c["ang"] + random.uniform(-0.12, 0.12)
                        kind = "cuffs" if best_d < 170 and random.random() < 0.35 else "bullet"
                        self.bullets.append({"x": gx, "y": gy, "vx": math.cos(sa) * 480, "vy": math.sin(sa) * 480, "kind": kind, "life": 1.8})
                if best_d < 34:
                    self._bust_player(target)
            elif c.get("dispatch_x") is not None:
                # Moving from Police HQ to 911 report location
                ddx = c["dispatch_x"] - c["x"]
                ddy = c["dispatch_y"] - c["y"]
                dd = math.hypot(ddx, ddy)
                if dd < 60:
                    c["dispatch_x"], c["dispatch_y"] = None, None
                    c["shout"], c["shout_t"] = "NO CONTRABAND IN SIGHT!", 1.8
                else:
                    c["ang"] = math.atan2(ddy, ddx)
                    spd = 235 if c["tier"] >= 2 else 165
                    c["x"], c["y"] = collide_world(c["x"] + (ddx / dd) * spd * dt, c["y"] + (ddy / dd) * spd * dt, 16)
            else:
                c["patrol_t"] -= dt
                if c["patrol_t"] <= 0:
                    c["patrol_t"] = random.uniform(1.5, 3.5)
                    c["ang"] = random.uniform(0, math.tau)
                spd = 110 if c["tier"] >= 2 else 65
                nx, ny = collide_world(c["x"] + math.cos(c["ang"]) * spd * dt, c["y"] + math.sin(c["ang"]) * spd * dt, 16)
                c["x"], c["y"] = nx, ny

        # Bullets (cop bullets hit players; player bullets hit cops!)
        kept_b = []
        dead_cops = set()
        for b in self.bullets:
            b["x"] += b["vx"] * dt
            b["y"] += b["vy"] * dt
            b["life"] -= dt
            if b["life"] <= 0 or point_in_building(b["x"], b["y"]):
                continue
            hit = False
            if b.get("owner"):
                for ci, c in enumerate(self.cops):
                    if ci in dead_cops:
                        continue
                    if math.hypot(b["x"] - c["x"], b["y"] - c["y"]) < (28 if c["tier"] >= 2 else 22):
                        c["hp"] -= b.get("dmg", 25)
                        c["alert"] = True
                        if b["kind"] == "rocket":
                            for _ in range(7):
                                a = random.uniform(0, math.tau)
                                s = random.uniform(20, 80)
                                self.puffs.append({"x": b["x"], "y": b["y"], "vx": math.cos(a) * s, "vy": math.sin(a) * s, "r": 26.0, "color": [130, 255, 160], "toxic": True, "life": 1.7})
                        if c["hp"] <= 0:
                            dead_cops.add(ci)
                            shooter = self.players.get(b["owner"])
                            reward = 35 * c["tier"]
                            if shooter:
                                shooter["cash"] += reward
                                if random.random() < 0.45:
                                    shooter["donuts"] += 1
                            self.pop(c["x"], c["y"] - 36, f"COP KO! +${reward}", (150, 255, 160), 1.4)
                        else:
                            self.pop(c["x"], c["y"] - 32, f"-{b.get('dmg', 25)} HP", (255, 190, 90), 0.7)
                        hit = True
                        break
            else:
                for p in active_players:
                    if math.hypot(b["x"] - p["x"], b["y"] - p["y"]) < 22:
                        dmg = 30 if b["kind"] == "cuffs" else 20
                        p["hp"] -= dmg
                        p["shake"] = 0.16
                        self.pop(p["x"], p["y"] - 42, "CUFFED!" if b["kind"] == "cuffs" else "BONK! -HP", (255, 85, 85), 0.9)
                        if p["hp"] <= 0:
                            self._bust_player(p)
                        hit = True
                        break
            if not hit:
                kept_b.append(b)
        if dead_cops:
            self.cops = [c for ci, c in enumerate(self.cops) if ci not in dead_cops]
        self.bullets = kept_b

        kept_p = []
        for pf in self.puffs:
            pf["x"] += pf["vx"] * dt
            pf["y"] += pf["vy"] * dt
            pf["vx"] *= 0.95
            pf["vy"] *= 0.95
            pf["r"] += 24 * dt
            pf["life"] -= dt
            if pf["life"] > 0:
                kept_p.append(pf)
        self.puffs = kept_p

        kept_t = []
        for t in self.popups:
            t["y"] -= 32 * dt
            t["life"] -= dt
            if t["life"] > 0:
                kept_t.append(t)
        self.popups = kept_t

    def snapshot(self):
        return {
            "t": "state",
            "players": {
                str(pid): {
                    k: (round(v, 1) if isinstance(v, float) else v)
                    for k, v in p.items()
                }
                for pid, p in self.players.items()
            },
            "herbs": [[int(h[0]), int(h[1]), h[2]] for h in self.herbs],
            "trash": [[int(tr[0]), int(tr[1]), tr[2]] for tr in self.trash],
            "carts": [[round(c[0], 1), round(c[1], 1), c[2]] for c in self.carts],
            "npcs": [
                {
                    "x": round(n["x"], 1), "y": round(n["y"], 1),
                    "wants": n["wants"], "craving": n["craving"],
                    "color": n["color"], "wobble": round(n["wobble"], 2),
                    "cd": round(n["cd"], 1), "glow": round(n["glow"], 1),
                    "call_t": round(n["call_t"], 1),
                }
                for n in self.npcs
            ],
            "cops": [
                {
                    "x": round(c["x"], 1), "y": round(c["y"], 1), "ang": round(c["ang"], 2),
                    "tier": c["tier"], "alert": c["alert"], "cough_t": round(c["cough_t"], 1),
                    "donut_t": round(c["donut_t"], 1), "shout": c["shout"], "shout_t": round(c["shout_t"], 1),
                    "wobble": round(c["wobble"], 2),
                }
                for c in self.cops
            ],
            "bullets": [[round(b["x"], 1), round(b["y"], 1), b["kind"]] for b in self.bullets],
            "puffs": [[round(pf["x"], 1), round(pf["y"], 1), round(pf["r"], 1), pf["color"]] for pf in self.puffs],
            "popups": [[round(t["x"], 1), round(t["y"], 1), t["text"], t["color"]] for t in self.popups[-25:]],
        }


class SmokeServer:
    def __init__(self, host="0.0.0.0", port=7777, max_players=4, quiet=False):
        self.host = host
        self.port = port
        self.max_players = max_players
        self.quiet = quiet
        self.sim = WorldSim()
        self.clients = {}  # pid -> socket
        self.lock = threading.Lock()
        self.next_pid = 1
        self.running = False
        self.sock = None

    def log(self, msg):
        if not self.quiet:
            print(f"[SmokeServer] {msg}", flush=True)

    def _handle_client(self, conn, pid):
        buf = b""
        try:
            conn.settimeout(0.2)
            while self.running:
                try:
                    data = conn.recv(4096)
                    if not data:
                        break
                    buf += data
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        if not line:
                            continue
                        msg = json.loads(line.decode("utf-8"))
                        with self.lock:
                            p = self.sim.players.get(pid)
                            if not p:
                                continue
                            if msg.get("t") == "input":
                                p["dx"] = float(msg.get("dx", 0.0))
                                p["dy"] = float(msg.get("dy", 0.0))
                                p["sprint"] = bool(msg.get("sprint", False))
                                p["selected_cig"] = int(msg.get("selected_cig", p["selected_cig"])) % 4
                            elif msg.get("t") == "act":
                                self.sim.handle_action(pid, msg.get("act"), msg.get("ang"))
                            elif msg.get("t") == "name":
                                p["name"] = str(msg.get("name", p["name"]))[:14]
                except socket.timeout:
                    continue
        except Exception:
            pass
        finally:
            with self.lock:
                self.clients.pop(pid, None)
                self.sim.remove_player(pid)
            self.log(f"Player {pid} disconnected ({len(self.clients)}/{self.max_players})")
            try:
                conn.close()
            except Exception:
                pass

    def _accept_loop(self):
        while self.running:
            try:
                conn, addr = self.sock.accept()
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                with self.lock:
                    if len(self.clients) >= self.max_players:
                        conn.sendall(b'{"t":"full"}\n')
                        conn.close()
                        continue
                    pid = self.next_pid
                    self.next_pid += 1
                    self.clients[pid] = conn
                    self.sim.add_player(pid, f"Player{pid}")
                conn.sendall((json.dumps({"t": "welcome", "pid": pid}) + "\n").encode("utf-8"))
                self.log(f"Player {pid} connected from {addr[0]}:{addr[1]} ({len(self.clients)}/{self.max_players})")
                threading.Thread(target=self._handle_client, args=(conn, pid), daemon=True).start()
            except socket.timeout:
                continue
            except Exception:
                break

    def start(self, blocking=True):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.settimeout(0.3)
        self.sock.bind((self.host, self.port))
        self.sock.listen(8)
        self.running = True
        self.log(f"Listening on {self.host}:{self.port} (max {self.max_players} players)")
        threading.Thread(target=self._accept_loop, daemon=True).start()

        def sim_loop():
            last = time.monotonic()
            while self.running:
                now = time.monotonic()
                dt = min(0.08, now - last)
                last = now
                with self.lock:
                    self.sim.step(dt)
                    payload = (json.dumps(self.sim.snapshot(), separators=(",", ":")) + "\n").encode("utf-8")
                    dead = []
                    for pid, c in self.clients.items():
                        try:
                            c.sendall(payload)
                        except Exception:
                            dead.append(pid)
                    for pid in dead:
                        self.clients.pop(pid, None)
                        self.sim.remove_player(pid)
                elapsed = time.monotonic() - now
                if elapsed < 0.05:
                    time.sleep(0.05 - elapsed)

        if blocking:
            try:
                sim_loop()
            except KeyboardInterrupt:
                self.stop()
        else:
            threading.Thread(target=sim_loop, daemon=True).start()

    def stop(self):
        self.running = False
        try:
            self.sock.close()
        except Exception:
            pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="SmokeEmpire 4-Player Dedicated Server")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=7777)
    ap.add_argument("--max-players", type=int, default=4)
    args = ap.parse_args()
    SmokeServer(args.host, args.port, args.max_players).start(blocking=True)
