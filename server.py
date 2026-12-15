import argparse
import json
import math
import os
import random
import socket
import threading
import time

from world_data import (
    BENCHES,
    BUSINESSES,
    BUY_REACTIONS,
    CIG_TYPES,
    CLASSES,
    CONTRACTS,
    COP_SHOUTS,
    DEAD_DROPS,
    EMOTES,
    FARMS,
    GUN_TYPES,
    GUN_VANS,
    HYDRANTS,
    MISCHIEF_TASKS,
    MIX_BENCHES,
    MIXERS,
    NPC_CRAVINGS,
    PLAYER_COLORS,
    POLICE_HQ,
    SAFEHOUSES,
    UPGRADE_VANS,
    WORLD_EVENTS,
    WORLD_H,
    WORLD_W,
    collide_world,
    free_spawn,
    point_in_building,
)


class WorldSim:
    """Shared authoritative world simulation for Solo and 4-Player Server."""

    def __init__(self):
        self.players = {}
        self.world_time = 20.0  # 0..180s (>=105 is night)
        self.event_name = ""
        self.event_t = 0.0
        self.next_event_t = 65.0
        self.tax_guy = None
        self.biz_tick = 15.0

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

        # [x, y, rider_pid, kind ("cart"|"moped"|"copcar"), siren]
        self.vehicles = []
        for i in range(10):
            cx, cy = free_spawn()
            self.vehicles.append([cx, cy, None, "moped" if i % 3 == 0 else "cart", False])
        self.vehicles.append([float(POLICE_HQ[0] - 110), float(POLICE_HQ[1] + 95), None, "copcar", False])

        self.hydrants = [[float(hx), float(hy), 0.0] for hx, hy in HYDRANTS]
        self.pigeons = []

        # Front businesses: owner pid or None
        self.biz_owners = [None] * len(BUSINESSES)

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
                "call_t": 0.0, "call_pid": None,
                "craving": random.choice(NPC_CRAVINGS),
                "color": random.choice([(255, 195, 115), (140, 210, 255), (230, 150, 255), (190, 245, 150)]),
                "wobble": random.uniform(0, 6.28),
                "cd": 0.0, "glow": 0.0, "sales": 0, "vip": False,
                "effect": "", "eff_t": 0.0, "has_hat": True,
            })

        self.cops = []
        for i in range(4):
            cx, cy = POLICE_HQ[0] + random.randint(-90, 90), POLICE_HQ[1] + 95 + random.randint(-20, 40)
            self.cops.append(self._make_cop(cx, cy, tier=2 if i == 0 else 1))

        # Rival Vape Bros gang in docks & industrial areas
        self.rivals = []
        for i in range(6):
            rx, ry = free_spawn(1800, WORLD_W - 200, 1400, WORLD_H - 200)
            self.rivals.append({
                "x": rx, "y": ry, "ang": random.uniform(0, math.tau),
                "hp": 70, "shoot_cd": random.uniform(0.6, 1.5), "patrol_t": 2.0,
                "wobble": random.uniform(0, 6.28), "respawn": 0.0,
            })

        self.bullets = []
        self.puffs = []
        self.popups = []

    def is_night(self):
        return self.world_time >= 105.0

    def _make_cop(self, x, y, tier=1, target_x=None, target_y=None):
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
        has_goods = p["leaves"] > 0 or sum(p["cigs"]) > 0 or p.get("packs", 0) > 0 or len(p.get("mixed", [])) > 0 or p.get("gun", 0) > 0
        return bool(p.get("holding", True) and not p.get("disguised", False) and has_goods)

    @staticmethod
    def _total_money(p):
        return p["cash"] + p.get("bank", 0)

    @staticmethod
    def _spend(p, amount):
        if p["cash"] + p.get("bank", 0) < amount:
            return False
        use_bank = min(p.get("bank", 0), amount)
        p["bank"] = p.get("bank", 0) - use_bank
        p["cash"] -= (amount - use_bank)
        return True

    def add_player(self, pid, name, cls_idx=0):
        idx = len(self.players) % len(PLAYER_COLORS)
        cls_id, cls_name, max_hp, spd_mult, cls_col, _ = CLASSES[cls_idx % len(CLASSES)]
        sx, sy = 560.0 + idx * 45, 580.0 + idx * 30
        c = CONTRACTS[0]
        drop_idx = random.randrange(len(DEAD_DROPS))
        self.players[pid] = {
            "id": pid, "name": name[:14] or f"P{pid}",
            "cls": cls_id, "cls_name": cls_name, "max_hp": max_hp, "spd_mult": spd_mult,
            "x": sx, "y": sy, "facing": 0.0,
            "color": cls_col if len(self.players) == 0 else PLAYER_COLORS[idx],
            "hp": max_hp, "cash": 60, "bank": 100,
            "leaves": 6, "scrap": 1, "donuts": 1, "mix_tokens": 1, "selected_mix": 0,
            "cigs": [1, 0, 0, 0], "packs": 0, "mixed": [], "selected_cig": 0,
            "stash_cash": 0, "stash_cigs": 0,
            "pigeons": 0, "gun": 0, "shoot_cd": 0.0,
            "wanted": 0, "heat_t": 0.0, "disguised": False, "holding": False, "puff_cd": 0.0,
            "shoe_lvl": 1, "total_sold": 0, "busted_t": 0.0, "busted_msg": "",
            "walk_anim": 0.0, "cart_idx": None,
            "dx": 0.0, "dy": 0.0, "sprint": False,
            "contract_idx": 0, "contract_prog": 0, "contract_goal": c[2],
            "drop": {"idx": drop_idx, "need": 2, "reward": 240},
            "mischief": {"hat": 0, "honk": 0, "hydrant": 0, "launder": 0},
            "mischief_done": [],
            "shake": 0.0, "emote": "", "emote_t": 0.0,
        }
        self.pop(sx, sy - 48, f"{self.players[pid]['name']} ({cls_name}) JOINED!", self.players[pid]["color"], 2.2)
        return self.players[pid]

    def remove_player(self, pid):
        p = self.players.pop(pid, None)
        if p and p["cart_idx"] is not None:
            ci = p["cart_idx"]
            if 0 <= ci < len(self.vehicles) and self.vehicles[ci][2] == pid:
                self.vehicles[ci][2] = None

    def pop(self, x, y, text, color=(255, 255, 120), life=1.4):
        if len(self.popups) > 45:
            self.popups.pop(0)
        self.popups.append({"x": float(x), "y": float(y), "text": text, "color": list(color), "life": life})

    def save_to_file(self, path="save_state.json"):
        data = {
            "biz_owners": self.biz_owners,
            "players": {
                p["name"]: {
                    "cls": p["cls"], "cash": p["cash"], "bank": p["bank"],
                    "stash_cash": p["stash_cash"], "stash_cigs": p["stash_cigs"],
                    "leaves": p["leaves"], "scrap": p["scrap"], "donuts": p["donuts"],
                    "mix_tokens": p["mix_tokens"], "cigs": p["cigs"], "packs": p["packs"],
                    "mixed": p["mixed"], "gun": p["gun"], "shoe_lvl": p["shoe_lvl"],
                    "pigeons": p["pigeons"], "total_sold": p["total_sold"],
                    "mischief": p["mischief"], "mischief_done": p["mischief_done"],
                }
                for p in self.players.values()
            },
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return path

    def load_from_file(self, path="save_state.json"):
        if not os.path.exists(path):
            return False
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data.get("biz_owners"), list) and len(data["biz_owners"]) == len(self.biz_owners):
            self.biz_owners = data["biz_owners"]
        saved = data.get("players", {})
        for p in self.players.values():
            st = saved.get(p["name"])
            if st:
                for k in ("cash", "bank", "stash_cash", "stash_cigs", "leaves", "scrap", "donuts", "mix_tokens", "cigs", "packs", "mixed", "gun", "shoe_lvl", "pigeons", "total_sold", "mischief", "mischief_done"):
                    if k in st:
                        p[k] = st[k]
                for _ in range(p["pigeons"]):
                    self.pigeons.append({"owner": p["id"], "x": p["x"], "y": p["y"], "tx": p["x"], "ty": p["y"], "timer": 6.0})
        return True

    def _progress_mischief(self, p, kind, amt=1):
        m = p["mischief"]
        m[kind] = m.get(kind, 0) + amt
        for mk, mtitle, goal, rew in MISCHIEF_TASKS:
            if mk == kind and mk not in p["mischief_done"] and m[mk] >= goal:
                p["mischief_done"].append(mk)
                p["bank"] += rew
                self.pop(p["x"], p["y"] - 76, f"MISCHIEF DONE: {mtitle} (+${rew} BANK)!", (255, 225, 100), 2.2)

    def _progress_contract(self, p, kind, amt=1):
        ci = p["contract_idx"] % len(CONTRACTS)
        _, c_kind, goal, reward = CONTRACTS[ci]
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
        conf = sum(p["cigs"]) + p["packs"] * 5 + len(p["mixed"])
        p["cash"] -= fine
        p["cigs"] = [0, 0, 0, 0]
        p["packs"] = 0
        p["mixed"] = []
        p["wanted"] = 0
        p["disguised"] = False
        if p["cart_idx"] is not None:
            self.vehicles[p["cart_idx"]][2] = None
            p["cart_idx"] = None
        p["busted_msg"] = f"BUSTED! -${fine} DIRTY & {conf} CIGS (BANK/STASH SAFE!)"
        p["shake"] = 0.4
        self.pop(p["x"], p["y"] - 50, "HANDCUFFED! (TEAM CAN RESCUE!)", (255, 90, 90), 2.5)

    def handle_action(self, pid, act, ang=None):
        p = self.players.get(pid)
        if not p or p["busted_t"] > 0:
            return
        if act == "taunt":
            em = random.choice(EMOTES)
            p["emote"] = em
            p["emote_t"] = 2.4
            self.pop(p["x"], p["y"] - 58, em, (255, 240, 140), 1.4)
            is_goose = p["cls"] == "goose"
            if is_goose:
                for c in self.cops:
                    if math.hypot(c["x"] - p["x"], c["y"] - p["y"]) < 180:
                        c["cough_t"] = max(c["cough_t"], 1.5)
                        c["shout"], c["shout_t"] = "WHO HONKED?!", 1.5
            for n in self.npcs:
                if math.hypot(n["x"] - p["x"], n["y"] - p["y"]) < 145:
                    if n["has_hat"]:
                        n["has_hat"] = False
                        self._progress_mischief(p, "hat", 1)
                        self.pop(n["x"], n["y"] - 40, "STOLE HAT!", (255, 220, 110), 1.0)
                    if n["cd"] <= 0:
                        n["cd"] = 6.0
                        gain = 12 if is_goose else 5
                        p["cash"] += gain
                        self._progress_mischief(p, "honk", 1)
                        self.pop(n["x"], n["y"] - 28, f"+${gain} STARTLED!", (160, 255, 160), 0.9)
            return
        if act == "shoot":
            g = p.get("gun", 0)
            if g <= 0:
                self.pop(p["x"], p["y"] - 42, "BUY A GUN AT GUN VAN!", (255, 170, 100))
                return
            if p["shoot_cd"] > 0:
                return
            _, _, _, dmg, cd, pellets, spd = GUN_TYPES[g]
            p["shoot_cd"] = cd
            p["disguised"] = False
            p["holding"] = True
            aim = ang
            if aim is None:
                targets = self.cops + [r for r in self.rivals if r["respawn"] <= 0]
                near_t = min(targets, key=lambda c: math.hypot(c["x"] - p["x"], c["y"] - p["y"]), default=None)
                if near_t and math.hypot(near_t["x"] - p["x"], near_t["y"] - p["y"]) < 480:
                    aim = math.atan2(near_t["y"] - p["y"], near_t["x"] - p["x"])
                else:
                    aim = p["facing"]
            p["facing"] = aim
            gx, gy = p["x"] + math.cos(aim) * 24, p["y"] + math.sin(aim) * 24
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
            if p["cart_idx"] is not None and self.vehicles[p["cart_idx"]][3] == "copcar":
                self.vehicles[p["cart_idx"]][4] = not self.vehicles[p["cart_idx"]][4]
                s_on = self.vehicles[p["cart_idx"]][4]
                self.pop(p["x"], p["y"] - 46, "WEE-OO SIREN ON!" if s_on else "SIREN OFF", (120, 185, 255))
            else:
                p["disguised"] = not p["disguised"]
                self.pop(p["x"], p["y"] - 45, "STEALTH BOX ON!" if p["disguised"] else "BOX OFF!", (235, 200, 130))
        elif act == "hide":
            p["holding"] = not p["holding"]
            msg = "HANDS: SHOWING GOODS!" if p["holding"] else "HANDS: HIDDEN (INNOCENT)"
            self.pop(p["x"], p["y"] - 45, msg, (255, 200, 120) if p["holding"] else (140, 255, 190))
        elif act == "pack":
            idx = p["selected_cig"]
            if p["cigs"][idx] >= 5:
                p["cigs"][idx] -= 5
                p["packs"] += 1
                self.pop(p["x"], p["y"] - 48, "+1 MEGA 5-PACK (1.5x VAL)!", (255, 220, 110))
            else:
                self.pop(p["x"], p["y"] - 45, "NEED 5 CIGS TO PACK!", (255, 150, 110))
        elif act == "mix":
            if not any(math.hypot(mx - p["x"], my - p["y"]) < 105 for mx, my in MIX_BENCHES):
                self.pop(p["x"], p["y"] - 45, "FIND A MIX STATION!", (255, 165, 110))
                return
            idx = p["selected_cig"]
            if p["cigs"][idx] <= 0:
                avail = [i for i, c in enumerate(p["cigs"]) if c > 0]
                if not avail:
                    self.pop(p["x"], p["y"] - 45, "NEED A CIG TO MIX!", (255, 120, 120))
                    return
                idx = avail[-1]
            m_idx = p.get("selected_mix", 0) % len(MIXERS)
            m_name, m_cost, m_mult, m_eff, m_col = MIXERS[m_idx]
            if p["mix_tokens"] > 0:
                p["mix_tokens"] -= 1
            elif not self._spend(p, m_cost):
                self.pop(p["x"], p["y"] - 45, f"{m_name} COSTS ${m_cost}!", (255, 140, 120))
                return
            p["cigs"][idx] -= 1
            c_name, c_val, *_ = CIG_TYPES[idx]
            blend_name = f"{m_name.split()[0]} {c_name}"
            p["mixed"].append({"name": blend_name, "val": int(c_val * m_mult), "eff": m_eff, "col": list(m_col)})
            p["holding"] = True
            self.pop(p["x"], p["y"] - 50, f"MIXED: {blend_name}!", m_col, 1.8)
        elif act == "cycle_mix":
            p["selected_mix"] = (p.get("selected_mix", 0) + 1) % len(MIXERS)
            m_name, m_cost, *_ = MIXERS[p["selected_mix"]]
            self.pop(p["x"], p["y"] - 45, f"MIXER: {m_name} (${m_cost})", (235, 220, 255))
        elif act == "pigeon":
            if not any(math.hypot(bx - p["x"], by - p["y"]) < 110 for bx, by in BENCHES):
                self.pop(p["x"], p["y"] - 45, "HIRE PIGEON AT ROLL BENCH!", (255, 180, 110))
                return
            if p["pigeons"] >= 3:
                self.pop(p["x"], p["y"] - 45, "MAX 3 COURIER PIGEONS!", (255, 190, 120))
                return
            if self._spend(p, 250):
                p["pigeons"] += 1
                self.pigeons.append({"owner": pid, "x": p["x"], "y": p["y"], "tx": p["x"], "ty": p["y"], "timer": 4.0})
                self.pop(p["x"], p["y"] - 52, "HIRED PIGEON COURIER!", (175, 245, 255), 1.8)
            else:
                self.pop(p["x"], p["y"] - 45, "PIGEON COSTS $250!", (255, 140, 120))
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
            bonus = 2 if p["cls"] == "chef" else 1
            p["cigs"][idx] += bonus
            p["holding"] = True
            self.pop(p["x"], p["y"] - 45, f"+{bonus} {name}!", col)
            self._add_heat(p, 0.35, dispatch=False)
        elif act == "sell":
            # 1) Rescue cuffed teammate
            for oid, op in self.players.items():
                if oid != pid and op["busted_t"] > 0 and math.hypot(op["x"] - p["x"], op["y"] - p["y"]) < 85:
                    op["busted_t"] = 0.0
                    op["hp"] = op["max_hp"] * 0.75
                    self.pop(op["x"], op["y"] - 55, f"RESCUED BY {p['name']}!", (130, 255, 190), 2.0)
                    return
            # 2) Dead Drop Locker delivery
            drop = p["drop"]
            dx, dy, dname = DEAD_DROPS[drop["idx"]]
            if math.hypot(dx - p["x"], dy - p["y"]) < 95:
                avail_tot = sum(p["cigs"])
                if avail_tot >= drop["need"]:
                    rem = drop["need"]
                    for i in range(4):
                        take = min(p["cigs"][i], rem)
                        p["cigs"][i] -= take
                        rem -= take
                    p["bank"] += drop["reward"]
                    self.pop(p["x"], p["y"] - 54, f"DEAD DROP OK! +${drop['reward']} BANK!", (120, 255, 225), 2.2)
                    drop["idx"] = (drop["idx"] + random.randint(1, len(DEAD_DROPS) - 1)) % len(DEAD_DROPS)
                    drop["need"] = random.randint(2, 4)
                    drop["reward"] = drop["need"] * 115
                else:
                    self.pop(p["x"], p["y"] - 48, f"{dname}: NEED {drop['need']} CIGS!", (255, 190, 120))
                return
            # 3) Buy Front Business
            for bi, (bname, bx, by, bcost, pinc, lrate) in enumerate(BUSINESSES):
                if math.hypot(bx - p["x"], by - p["y"]) < 105:
                    if self.biz_owners[bi] is not None:
                        self.pop(p["x"], p["y"] - 48, f"{bname}: OWNED! (+${pinc}/15s)", (150, 255, 200))
                    elif self._spend(p, bcost):
                        self.biz_owners[bi] = pid
                        self.pop(p["x"], p["y"] - 54, f"BOUGHT {bname.upper()}! LAUNDERS ${lrate}/15s", (130, 255, 230), 2.3)
                    else:
                        self.pop(p["x"], p["y"] - 48, f"{bname} COSTS ${bcost}!", (255, 190, 110))
                    return
            # 4) Safehouse Stash / Heal
            for sx, sy in SAFEHOUSES:
                if math.hypot(sx - p["x"], sy - p["y"]) < 105:
                    p["hp"] = p["max_hp"]
                    p["wanted"] = 0
                    if p["cash"] > 50 or sum(p["cigs"]) > 0:
                        dep_cash = max(0, p["cash"] - 30)
                        dep_cigs = sum(p["cigs"])
                        p["cash"] -= dep_cash
                        p["stash_cash"] += dep_cash
                        p["stash_cigs"] += dep_cigs
                        p["cigs"] = [0, 0, 0, 0]
                        self.pop(p["x"], p["y"] - 52, f"STASHED ${dep_cash} & {dep_cigs} CIGS + HEALED!", (130, 255, 220), 2.0)
                    elif p["stash_cash"] > 0 or p["stash_cigs"] > 0:
                        p["cash"] += p["stash_cash"]
                        p["cigs"][0] += p["stash_cigs"]
                        self.pop(p["x"], p["y"] - 52, f"WITHDREW ${p['stash_cash']} & {p['stash_cigs']} CIGS!", (255, 235, 130), 2.0)
                        p["stash_cash"] = 0
                        p["stash_cigs"] = 0
                    else:
                        self.pop(p["x"], p["y"] - 48, "SAFEHOUSE: HEALED + HEAT CLEARED!", (150, 255, 180))
                    return
            # 5) Gun Van
            for gx, gy in GUN_VANS:
                if math.hypot(gx - p["x"], gy - p["y"]) < 105:
                    nxt = p["gun"] + 1
                    if nxt >= len(GUN_TYPES):
                        self.pop(p["x"], p["y"] - 50, "MAX WEAPON OWNED!", (140, 255, 220))
                        return
                    g_name, g_cost, g_col, *_ = GUN_TYPES[nxt]
                    disc = 20 if p["cls"] == "tank" else 0
                    if self._spend(p, max(10, g_cost - disc)):
                        p["gun"] = nxt
                        p["holding"] = True
                        self.pop(p["x"], p["y"] - 52, f"BOUGHT {g_name.upper()}! [CLICK/J]", g_col, 2.0)
                    else:
                        self.pop(p["x"], p["y"] - 50, f"{g_name.upper()} COSTS ${g_cost - disc}!", (255, 190, 110))
                    return
            # 6) Upgrade Van
            for vx, vy in UPGRADE_VANS:
                if math.hypot(vx - p["x"], vy - p["y"]) < 105:
                    price = 120 * p["shoe_lvl"]
                    if self._spend(p, price):
                        p["shoe_lvl"] += 1
                        p["hp"] = p["max_hp"]
                        self.pop(p["x"], p["y"] - 50, "TURBO ROLLERBLADES + HEAL!", (120, 255, 255))
                    else:
                        self.pop(p["x"], p["y"] - 50, f"UPGRADE COSTS ${price}!", (255, 200, 120))
                    return
            # 7) Sell to nearest buyer
            best, best_d = None, 105.0
            for n in self.npcs:
                d = math.hypot(n["x"] - p["x"], n["y"] - p["y"])
                if d < best_d and n["wants"] and n["cd"] <= 0:
                    best, best_d = n, d
            if not best:
                self.pop(p["x"], p["y"] - 42, "NO BUYER NEARBY!", (255, 170, 120))
                return

            mult = (1.35 if self.is_night() else 1.0) * (2.0 if self.event_name == "DOUBLE COUGH" else 1.0) * (1.8 if best["vip"] else 1.0)
            idx = p["selected_cig"]
            if p["mixed"]:
                m_item = p["mixed"].pop()
                earned = int(m_item["val"] * mult)
                label = m_item["name"]
                best["effect"] = m_item["eff"]
                best["eff_t"] = 7.0
                if m_item["eff"] == "sparkle":
                    best["sales"] += 1
            elif p["packs"] > 0:
                p["packs"] -= 1
                earned = int(CIG_TYPES[idx][1] * 5 * 1.5 * mult)
                label = "MEGA 5-PACK"
            else:
                if p["cigs"][idx] <= 0:
                    avail = [i for i, c in enumerate(p["cigs"]) if c > 0]
                    if not avail:
                        self.pop(p["x"], p["y"] - 42, "NO CIGARETTES! CRAFT SOME!", (255, 110, 110))
                        return
                    idx = avail[-1]
                p["cigs"][idx] -= 1
                name, val, *_ = CIG_TYPES[idx]
                earned = int((val + random.randint(0, val // 3)) * mult)
                label = name

            p["cash"] += earned
            p["total_sold"] += 1
            p["disguised"] = False
            p["holding"] = True
            best["wants"] = False
            best["cd"] = 7.0
            best["sales"] += 1
            if best["sales"] >= 2 and not best["vip"]:
                best["vip"] = True
                best["snitch"] = False
                self.pop(best["x"], best["y"] - 56, "NEW VIP BUYER! (1.8x)", (255, 215, 70), 1.8)
            if idx == 3:
                best["glow"] = 8.0
            self.pop(best["x"], best["y"] - 35, random.choice(BUY_REACTIONS), (160, 255, 180))
            self.pop(p["x"], p["y"] - 52, f"+${earned} DIRTY ({label})", (120, 255, 120))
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
            nx, ny = p["x"] + math.cos(p["facing"]) * 125, p["y"] + math.sin(p["facing"]) * 125
            p["x"], p["y"] = collide_world(nx, ny, 16)
            for _ in range(9):
                ang_p = random.uniform(0, math.tau)
                spd = random.uniform(25, 95)
                col = random.choice([(150, 255, 120), (210, 240, 180), (255, 190, 240)])
                self.puffs.append({
                    "x": p["x"], "y": p["y"], "vx": math.cos(ang_p) * spd, "vy": math.sin(ang_p) * spd,
                    "r": 22.0, "color": col, "toxic": True, "life": 1.8,
                })
            for oid, op in self.players.items():
                if oid != pid and math.hypot(op["x"] - p["x"], op["y"] - p["y"]) < 95:
                    op["x"], op["y"] = collide_world(op["x"] + math.cos(p["facing"]) * 95, op["y"] + math.sin(p["facing"]) * 95, 16)
                    self.pop(op["x"], op["y"] - 48, "COUGH LAUNCHED!", (180, 255, 150))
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
                near_cop["shout"], near_cop["shout_t"] = "OH BOY! FREE DONUT!", 2.5
                p["wanted"] = max(0, p["wanted"] - 1)
                self.pop(p["x"], p["y"] - 48, "COP DISTRACTED BY DONUT!", (255, 220, 130))
                self._progress_contract(p, "bribe", 1)
            elif self._spend(p, 60):
                near_cop["donut_t"] = 6.5
                near_cop["shout"], near_cop["shout_t"] = "I SAW NOTHING!", 2.5
                p["wanted"] = max(0, p["wanted"] - 1)
                self.pop(p["x"], p["y"] - 48, "BRIBED COP (-$60)!", (140, 255, 180))
                self._progress_contract(p, "bribe", 1)
            else:
                self.pop(p["x"], p["y"] - 42, "NEED DONUT OR $60!", (255, 120, 120))
        elif act == "cart":
            if p["cart_idx"] is not None:
                self.vehicles[p["cart_idx"]][2] = None
                self.vehicles[p["cart_idx"]][4] = False
                p["cart_idx"] = None
                self.pop(p["x"], p["y"] - 42, "PARKED VEHICLE", (200, 220, 255))
                return
            for i, v in enumerate(self.vehicles):
                if v[2] is None and math.hypot(v[0] - p["x"], v[1] - p["y"]) < 80:
                    v[2] = pid
                    p["cart_idx"] = i
                    lbl = {"cart": "TURBO SHOPPING CART!", "moped": "PIZZA MOPED!", "copcar": "HIJACKED COP CAR! [Q=SIREN]"}[v[3]]
                    self.pop(p["x"], p["y"] - 45, lbl, (140, 240, 255))
                    self._progress_contract(p, "cart", 1)
                    return
            self.pop(p["x"], p["y"] - 42, "NO VEHICLE NEARBY!", (255, 180, 120))

    def _trigger_world_event(self):
        ev = random.choice(WORLD_EVENTS)
        self.event_name = ev
        self.event_t = 18.0
        if ev == "DONUT RAIN":
            for c in self.cops:
                c["donut_t"] = 15.0
                c["shout"], c["shout_t"] = "IT'S RAINING DONUTS!!", 3.0
        elif ev == "TAX AUDIT":
            richest = max(self.players.values(), key=lambda p: self._total_money(p), default=None)
            if richest:
                self.tax_guy = {"x": float(POLICE_HQ[0]), "y": float(POLICE_HQ[1] + 95), "target": richest["id"]}
        if self.players:
            first_p = next(iter(self.players.values()))
            self.pop(first_p["x"], first_p["y"] - 85, f"CITY EVENT: {ev}!", (255, 225, 90), 3.0)

    def step(self, dt):
        self.world_time = (self.world_time + dt) % 180.0
        if self.event_t > 0:
            self.event_t -= dt
            if self.event_t <= 0:
                self.event_name = ""
                self.tax_guy = None
        else:
            self.next_event_t -= dt
            if self.next_event_t <= 0:
                self.next_event_t = 75.0
                if self.players:
                    self._trigger_world_event()

        # Front Business laundering & passive clean Bank income (every 15s)
        self.biz_tick -= dt
        if self.biz_tick <= 0:
            self.biz_tick = 15.0
            for bi, pid in enumerate(self.biz_owners):
                if pid and pid in self.players:
                    p = self.players[pid]
                    bname, bx, by, _, pinc, lrate = BUSINESSES[bi]
                    laundered = min(p["cash"], lrate)
                    p["cash"] -= laundered
                    p["bank"] += laundered + pinc
                    self._progress_mischief(p, "launder", laundered)
                    self.pop(p["x"], p["y"] - 64, f"{bname}: +${pinc} & LAUNDERED ${laundered}!", (120, 255, 220), 2.0)

        # Players
        for pid, p in list(self.players.items()):
            p["shake"] = max(0.0, p["shake"] - dt)
            p["emote_t"] = max(0.0, p["emote_t"] - dt)
            if p["busted_t"] > 0:
                p["busted_t"] -= dt
                if p["busted_t"] <= 0:
                    p["x"], p["y"] = float(POLICE_HQ[0]), float(POLICE_HQ[1] + 95)
                    p["hp"] = p["max_hp"]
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
                v_mult = 1.0
                if p["cart_idx"] is not None:
                    v_kind = self.vehicles[p["cart_idx"]][3]
                    v_mult = {"cart": 1.7, "moped": 2.1, "copcar": 2.4}[v_kind]
                box_slow = (0.95 if p["cls"] == "ninja" else 0.65) if p["disguised"] else 1.0
                spd = (215 + (p["shoe_lvl"] - 1) * 42) * p["spd_mult"] * sprint * v_mult * box_slow
                nx, ny = collide_world(p["x"] + mx * spd * dt, p["y"] + my * spd * dt, 16)
                p["x"], p["y"] = nx, ny
                p["facing"] = math.atan2(my, mx)
                p["walk_anim"] += dt * 14 * sprint
                if p["cart_idx"] is not None:
                    self.vehicles[p["cart_idx"]][0] = nx
                    self.vehicles[p["cart_idx"]][1] = ny
                    # Vehicle ram vs cops/rivals!
                    ram_dmg = 35 if p["cls"] == "tank" else 16
                    for c in self.cops:
                        if math.hypot(c["x"] - nx, c["y"] - ny) < 34:
                            c["hp"] -= ram_dmg * dt * 5
                            c["cough_t"] = 0.6

            for h in self.herbs:
                if h[2] and math.hypot(h[0] - p["x"], h[1] - p["y"]) < 42:
                    h[2] = False
                    h[3] = 8.5
                    amt = 2 if (p["cls"] == "chef" and random.random() < 0.5) else 1
                    p["leaves"] += amt
                    p["holding"] = True
                    self.pop(h[0], h[1] - 20, f"+{amt} HERB", (140, 255, 140), 0.9)

            for tr in self.trash:
                if tr[2] and math.hypot(tr[0] - p["x"], tr[1] - p["y"]) < 42:
                    tr[2] = False
                    tr[3] = 18.0
                    roll = random.random()
                    if roll < 0.45:
                        p["scrap"] += 1
                        self.pop(tr[0], tr[1] - 22, "+1 SCRAP", (215, 200, 160), 1.0)
                    elif roll < 0.7:
                        p["donuts"] += 1
                        self.pop(tr[0], tr[1] - 22, "+1 COP DONUT!", (255, 190, 220), 1.1)
                    elif roll < 0.86:
                        p["mix_tokens"] += 1
                        self.pop(tr[0], tr[1] - 22, "+1 FREE MIXER!", (240, 165, 255), 1.1)
                    else:
                        bonus = 40 if self.is_night() else 25
                        p["cash"] += bonus
                        self.pop(tr[0], tr[1] - 22, f"+${bonus} ALLEY CASH!", (130, 255, 130), 1.0)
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

        for hy in self.hydrants:
            if hy[2] > 0:
                hy[2] -= dt
                for c in self.cops:
                    d = math.hypot(c["x"] - hy[0], c["y"] - hy[1])
                    if d < 110 and d > 1:
                        c["x"], c["y"] = collide_world(c["x"] + (c["x"] - hy[0]) / d * 180 * dt, c["y"] + (c["y"] - hy[1]) / d * 180 * dt, 16)
                        c["cough_t"] = max(c["cough_t"], 0.6)

        for pg in self.pigeons:
            owner = self.players.get(pg["owner"])
            if not owner:
                continue
            pg["timer"] -= dt
            buyer = next((n for n in self.npcs if n["wants"] and n["cd"] <= 0), None)
            if pg["timer"] <= 0 and buyer and sum(owner["cigs"]) > 0:
                avail = [i for i, c in enumerate(owner["cigs"]) if c > 0]
                idx = avail[-1]
                owner["cigs"][idx] -= 1
                earned = CIG_TYPES[idx][1]
                owner["cash"] += earned
                owner["total_sold"] += 1
                buyer["wants"] = False
                buyer["cd"] = 6.0
                pg["tx"], pg["ty"] = buyer["x"], buyer["y"]
                pg["timer"] = 11.0
                self.pop(buyer["x"], buyer["y"] - 36, f"PIGEON DELIVERY +${earned}!", (170, 245, 255), 1.4)
            else:
                pg["tx"], pg["ty"] = owner["x"] + 25, owner["y"] - 25
            pg["x"] += (pg["tx"] - pg["x"]) * min(1.0, dt * 3.5)
            pg["y"] += (pg["ty"] - pg["y"]) * min(1.0, dt * 3.5)

        if self.tax_guy:
            tp = self.players.get(self.tax_guy["target"])
            if tp and tp["busted_t"] <= 0:
                dx, dy = tp["x"] - self.tax_guy["x"], tp["y"] - self.tax_guy["y"]
                d = max(1.0, math.hypot(dx, dy))
                self.tax_guy["x"], self.tax_guy["y"] = collide_world(self.tax_guy["x"] + dx / d * 165 * dt, self.tax_guy["y"] + dy / d * 165 * dt, 14)
                if d < 28:
                    tax = min(tp["cash"], 45)
                    tp["cash"] -= tax
                    self.pop(tp["x"], tp["y"] - 52, f"TAX INSPECTOR TOOK ${tax}!", (255, 130, 130), 2.0)
                    self.tax_guy = None

        active_players = [p for p in self.players.values() if p["busted_t"] <= 0]
        siren_cars = [(v[0], v[1]) for v in self.vehicles if v[3] == "copcar" and v[4]]
        for n in self.npcs:
            n["timer"] -= dt
            n["cd"] = max(0.0, n["cd"] - dt)
            n["glow"] = max(0.0, n["glow"] - dt)
            n["eff_t"] = max(0.0, n["eff_t"] - dt)
            if n["eff_t"] <= 0:
                n["effect"] = ""
            n["wobble"] += dt * 7

            if any(math.hypot(sx - n["x"], sy - n["y"]) < 240 for sx, sy in siren_cars):
                n["call_t"] = 0.0
                n["call_pid"] = None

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

            if n["snitch"] and not n["vip"] and n["cd"] <= 0:
                spotted = next(
                    (p for p in active_players if self.shows_contraband(p) and math.hypot(p["x"] - n["x"], p["y"] - n["y"]) < (170 if p["cls"] == "ninja" else 260)),
                    None,
                )
                if spotted:
                    n["call_t"] = 2.2
                    n["call_pid"] = spotted["id"]
                    self.pop(n["x"], n["y"] - 38, "CALLING 911!", (255, 130, 90), 1.1)
                    continue

            spd_boost = 2.4 if n["effect"] in ("spicy", "hyper") else 1.0
            if n["timer"] <= 0:
                n["timer"] = random.uniform(1.5, 4.0)
                ang = random.uniform(0, math.tau)
                spd = random.uniform(22, 65) * spd_boost
                n["vx"], n["vy"] = math.cos(ang) * spd, math.sin(ang) * spd
                if n["cd"] <= 0 and random.random() < 0.5:
                    n["wants"] = True
                    n["craving"] = random.choice(NPC_CRAVINGS)
            n["x"], n["y"] = collide_world(n["x"] + n["vx"] * dt * spd_boost, n["y"] + n["vy"] * dt * spd_boost, 14)

        # Rival Vape Bros gang
        for r in self.rivals:
            if r["respawn"] > 0:
                r["respawn"] -= dt
                continue
            r["wobble"] += dt * 9
            r["shoot_cd"] = max(0.0, r["shoot_cd"] - dt)
            near_p = min(active_players, key=lambda p: math.hypot(p["x"] - r["x"], p["y"] - r["y"]), default=None)
            if near_p and math.hypot(near_p["x"] - r["x"], near_p["y"] - r["y"]) < 360:
                dx, dy = near_p["x"] - r["x"], near_p["y"] - r["y"]
                d = max(1.0, math.hypot(dx, dy))
                r["ang"] = math.atan2(dy, dx)
                if d > 120:
                    r["x"], r["y"] = collide_world(r["x"] + (dx / d) * 125 * dt, r["y"] + (dy / d) * 125 * dt, 15)
                if r["shoot_cd"] <= 0:
                    r["shoot_cd"] = 1.4
                    self.bullets.append({"x": r["x"] + math.cos(r["ang"]) * 22, "y": r["y"] + math.sin(r["ang"]) * 22, "vx": math.cos(r["ang"]) * 400, "vy": math.sin(r["ang"]) * 400, "kind": "bubble", "life": 1.4})
            else:
                r["patrol_t"] -= dt
                if r["patrol_t"] <= 0:
                    r["patrol_t"] = random.uniform(1.5, 3.5)
                    r["ang"] = random.uniform(0, math.tau)
                r["x"], r["y"] = collide_world(r["x"] + math.cos(r["ang"]) * 70 * dt, r["y"] + math.sin(r["ang"]) * 70 * dt, 15)

        # Cops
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
                dx, dy = (target["x"] - c["x"]) / max(1.0, best_d), (target["y"] - c["y"]) / max(1.0, best_d)
                c["ang"] = math.atan2(dy, dx)
                spd = (225 if c["tier"] >= 2 else 150) + target["wanted"] * 11
                if best_d > 90:
                    c["x"], c["y"] = collide_world(c["x"] + dx * spd * dt, c["y"] + dy * spd * dt, 16)
                if c["shout_t"] <= 0 and random.random() < 0.03:
                    c["shout"] = random.choice(COP_SHOUTS)
                    c["shout_t"] = 1.8
                if c["shoot_cd"] <= 0 and best_d < 490:
                    c["shoot_cd"] = max(0.45, 1.35 - target["wanted"] * 0.14)
                    gx, gy = c["x"] + math.cos(c["ang"]) * 26, c["y"] + math.sin(c["ang"]) * 26
                    if c["tier"] >= 2:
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
                ddx, ddy = c["dispatch_x"] - c["x"], c["dispatch_y"] - c["y"]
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
                c["x"], c["y"] = collide_world(c["x"] + math.cos(c["ang"]) * spd * dt, c["y"] + math.sin(c["ang"]) * spd * dt, 16)

        # Bullets
        kept_b = []
        dead_cops = set()
        for b in self.bullets[:80]:
            b["x"] += b["vx"] * dt
            b["y"] += b["vy"] * dt
            b["life"] -= dt
            if b["life"] <= 0 or point_in_building(b["x"], b["y"]):
                continue
            hit = False
            for hy in self.hydrants:
                if math.hypot(b["x"] - hy[0], b["y"] - hy[1]) < 18:
                    hy[2] = 6.0
                    for p in self.players.values():
                        if b.get("owner") == p["id"]:
                            self._progress_mischief(p, "hydrant", 1)
                    self.pop(hy[0], hy[1] - 28, "HYDRANT BURST!", (120, 220, 255), 1.2)
                    hit = True
                    break
            if hit:
                continue
            if b.get("owner"):
                for ci, c in enumerate(self.cops):
                    if ci not in dead_cops and math.hypot(b["x"] - c["x"], b["y"] - c["y"]) < (28 if c["tier"] >= 2 else 22):
                        c["hp"] -= b.get("dmg", 25)
                        c["alert"] = True
                        if b["kind"] == "rocket":
                            for _ in range(6):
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
                            if c["tier"] >= 2 and len(self.vehicles) < 18:
                                self.vehicles.append([c["x"], c["y"], None, "copcar", False])
                                self.pop(c["x"], c["y"] - 54, "COP CAR DROPPED! [V]", (120, 190, 255), 1.8)
                            self.pop(c["x"], c["y"] - 36, f"COP KO! +${reward}", (150, 255, 160), 1.4)
                        else:
                            self.pop(c["x"], c["y"] - 32, f"-{b.get('dmg', 25)} HP", (255, 190, 90), 0.7)
                        hit = True
                        break
                if not hit:
                    for r in self.rivals:
                        if r["respawn"] <= 0 and math.hypot(b["x"] - r["x"], b["y"] - r["y"]) < 24:
                            r["hp"] -= b.get("dmg", 25)
                            if r["hp"] <= 0:
                                r["respawn"] = 20.0
                                r["hp"] = 70
                                shooter = self.players.get(b["owner"])
                                if shooter:
                                    shooter["cash"] += 45
                                    shooter["mix_tokens"] += 1
                                self.pop(r["x"], r["y"] - 36, "VAPE BRO KO! +$45 +1 MIX", (245, 165, 255), 1.5)
                            hit = True
                            break
            else:
                for p in active_players:
                    if math.hypot(b["x"] - p["x"], b["y"] - p["y"]) < 22:
                        dmg = 12 if b["kind"] == "bubble" else (30 if b["kind"] == "cuffs" else 20)
                        p["hp"] -= dmg
                        p["shake"] = 0.16
                        msg = "VAPE BUBBLE!" if b["kind"] == "bubble" else ("CUFFED!" if b["kind"] == "cuffs" else "BONK! -HP")
                        self.pop(p["x"], p["y"] - 42, msg, (255, 85, 85), 0.9)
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
        for pf in self.puffs[:60]:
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
            "wt": round(self.world_time, 1),
            "ev": self.event_name,
            "tax": [round(self.tax_guy["x"], 1), round(self.tax_guy["y"], 1)] if self.tax_guy else None,
            "biz": self.biz_owners,
            "players": {
                str(pid): {k: (round(v, 1) if isinstance(v, float) else v) for k, v in p.items()}
                for pid, p in self.players.items()
            },
            "herbs": [[int(h[0]), int(h[1]), h[2]] for h in self.herbs],
            "trash": [[int(tr[0]), int(tr[1]), tr[2]] for tr in self.trash],
            "vehicles": [[round(v[0], 1), round(v[1], 1), v[2], v[3], v[4]] for v in self.vehicles],
            "hydrants": [[int(h[0]), int(h[1]), round(h[2], 1)] for h in self.hydrants],
            "pigeons": [[round(pg["x"], 1), round(pg["y"], 1)] for pg in self.pigeons],
            "rivals": [[round(r["x"], 1), round(r["y"], 1), round(r["wobble"], 2), round(r["ang"], 2)] for r in self.rivals if r["respawn"] <= 0],
            "npcs": [
                {
                    "x": round(n["x"], 1), "y": round(n["y"], 1),
                    "wants": n["wants"], "craving": n["craving"],
                    "color": n["color"], "wobble": round(n["wobble"], 2),
                    "cd": round(n["cd"], 1), "glow": round(n["glow"], 1),
                    "call_t": round(n["call_t"], 1), "vip": n["vip"],
                    "effect": n["effect"], "has_hat": n["has_hat"],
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
        self.clients = {}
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
                            elif msg.get("t") == "join_info":
                                p["name"] = str(msg.get("name", p["name"]))[:14]
                                c_idx = int(msg.get("cls", 0)) % len(CLASSES)
                                cid, cname, mhp, smult, *_ = CLASSES[c_idx]
                                p["cls"], p["cls_name"], p["max_hp"], p["hp"], p["spd_mult"] = cid, cname, mhp, mhp, smult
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
