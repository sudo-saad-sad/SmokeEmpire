import math
import random

WORLD_W, WORLD_H = 3600, 2600

CIG_TYPES = [
    ("Cardboard Slim", 18, (235, 215, 165), 1, 0),      # (name, price, color, herbs_cost, scrap_cost)
    ("Mega Cough 3000", 42, (175, 255, 135), 2, 0),
    ("Spicy Asphalt", 78, (255, 145, 105), 2, 1),
    ("Uranium Menthol", 145, (100, 255, 225), 3, 2),
]

# (name, cost, color, damage, cooldown, pellets, speed)
GUN_TYPES = [
    ("None", 0, (160, 160, 160), 0, 0.5, 0, 0),
    ("Rusty Pistol", 90, (255, 220, 110), 28, 0.28, 1, 640),
    ("Cough Shotgun", 220, (255, 150, 90), 22, 0.55, 4, 600),
    ("Menthol Bazooka", 420, (120, 255, 200), 75, 0.85, 1, 520),
]

PLAYER_COLORS = [
    (255, 110, 95),
    (95, 210, 255),
    (175, 255, 105),
    (255, 185, 90),
]

COP_SHOUTS = [
    "FREEZE! NO SMOKING!",
    "DROP THE MENTHOL!",
    "MY LUNGS ARE LEGAL!",
    "STOP RESISTING HEALTH!",
    "IS THAT A MOVING BOX?!",
    "PEW PEW! LAW TIME!",
    "HANDS OFF THE CARDBOARD!",
    "DONUT SECTOR SECURED!",
]

NPC_CRAVINGS = [
    "need stress stick",
    "got mint cough?",
    "monday ruined me",
    "sell me smoke pls",
    "i work in IT...",
    "my boss yelled",
    "need 100% tar",
    "legalize coughing",
]

BUY_REACTIONS = [
    "*COUGH* 10/10!",
    "TASTES LIKE TIRE!",
    "VERY LEGAL! THX!",
    "MY DOCTOR CRIES!",
    "SMOOVE...",
    "PURE CARDIO!",
    "I CAN SMELL COLORS!",
]

BILLBOARDS = [
    (780, 740, "COUGH CO: 99% ASBESTOS FREE*"),
    (1820, 620, "BUY MENTHOL, GET FREE ASTHMA"),
    (2640, 820, "DONUT STOP BELIEVING - PD"),
    (1120, 1780, "SMOKING IS CARDIO FOR LUNGS"),
    (2460, 1820, "GRANDMA'S TOTALLY LEGAL MINT"),
]

# City Buildings: (x, y, w, h, color, roof_color, label)
BUILDINGS = [
    # Downtown skyscrapers & shops
    (740, 220, 240, 170, (82, 92, 115), (62, 70, 90), "MEGA CORP HQ"),
    (1060, 220, 210, 170, (96, 86, 112), (76, 66, 92), "TAX EVASION LLC"),
    (1420, 220, 250, 180, (125, 85, 80), (95, 62, 58), "BURGER COUGH"),
    (1760, 220, 220, 180, (76, 108, 122), (56, 84, 96), "24/7 VAPOR MART"),
    (2160, 220, 250, 190, (108, 102, 82), (84, 78, 62), "SHADY PAWN"),
    # Mid-town blocks
    (760, 840, 220, 160, (130, 95, 72), (100, 72, 52), "RUSTY MOTEL"),
    (1060, 840, 210, 160, (85, 110, 95), (64, 86, 74), "FAKE PHARMACY"),
    (2160, 840, 230, 170, (112, 85, 125), (86, 62, 98), "ARCADE OF REGRET"),
    (2480, 840, 240, 170, (92, 98, 108), (70, 74, 82), "TIRE FACTORY"),
    # Police Precinct complex
    (1520, 1520, 260, 170, (48, 72, 138), (35, 52, 105), "NO-FUN POLICE HQ"),
    # Industrial Smog Zone (east)
    (2920, 420, 260, 210, (95, 88, 82), (70, 65, 60), "FILTER PLANT #9"),
    (2920, 1080, 280, 220, (105, 80, 70), (78, 58, 50), "ASPHALT REFINERY"),
    (2920, 1680, 260, 200, (82, 96, 88), (60, 72, 65), "GLOWING GOO LAB"),
    # South Alley & Docks
    (740, 1920, 240, 180, (105, 92, 74), (80, 68, 54), "PIER 420 SHACK"),
    (1120, 1940, 230, 160, (86, 102, 118), (64, 78, 92), "FISH & TAR"),
    (2160, 1920, 260, 175, (118, 82, 86), (92, 60, 64), "DISCO LAUNDROMAT"),
]

# Districts (x, y, w, h, color, name)
DISTRICTS = [
    (80, 120, 520, 520, (112, 84, 52), "GRANDMA'S LEGAL MINT FARM"),
    (120, 1500, 480, 520, (108, 82, 50), "SOUTH HERB PLOT"),
    (1420, 780, 580, 520, (78, 152, 86), "COUGH CENTRAL PARK"),
    (2760, 180, 740, 2180, (92, 92, 98), "INDUSTRIAL SMOG DISTRICT"),
    (660, 1840, 1900, 620, (84, 96, 108), "SHADY DOCKS & ALLEY"),
]

ROAD_XS = [640, 1340, 2060, 2740]
ROAD_YS = [480, 1180, 1800]

FARMS = [(320, 360), (340, 1740), (2420, 360)]
BENCHES = [(580, 560), (1380, 960), (2080, 1340), (980, 1980), (2820, 1460)]
UPGRADE_VANS = [(980, 540), (1940, 820), (2540, 1680)]
GUN_VANS = [(1180, 620), (2180, 520), (1380, 2120)]
SAFEHOUSES = [(460, 440), (1680, 1140), (2660, 2120)]
HYDRANTS = [(690, 520), (1390, 520), (2110, 1140), (1390, 1760), (2110, 1840), (2790, 1140)]
STREETLIGHTS = [(x + 56, y + 56) for x in ROAD_XS for y in ROAD_YS] + [(x - 56, y - 56) for x in ROAD_XS for y in ROAD_YS]
POLICE_HQ = (1650, 1720)

EMOTES = [
    "FREE SAMPLES!",
    "LOOK! A BOX!",
    "RUN! COPS!",
    "*COUGH CARDIO*",
    "TOTALLY LEGAL!",
    "HONK HONK!",
]

WORLD_EVENTS = ["DONUT RAIN", "TAX AUDIT", "DOUBLE COUGH"]

# (id, name, max_hp, speed_mult, color_tint, perk_desc)
CLASSES = [
    ("chef", "Alley Chef", 100.0, 1.0, (255, 130, 95), "Extra herbs + faster craft"),
    ("ninja", "Box Ninja", 95.0, 1.08, (120, 215, 255), "Fast in Box + stealth"),
    ("goose", "Goose Hustler", 100.0, 1.05, (235, 240, 140), "Super Honk stuns + $12"),
    ("tank", "Cart Tank", 140.0, 0.94, (255, 175, 100), "140 HP + 2x vehicle ram"),
]

# (name, cost, price_mult, effect, color)
MIXERS = [
    ("Chili Sauce", 30, 1.45, "spicy", (255, 95, 60)),
    ("Energy Fizz", 40, 1.55, "hyper", (95, 240, 255)),
    ("Glitter Dust", 55, 1.7, "sparkle", (255, 165, 255)),
    ("Sardine Oil", 35, 1.4, "stink", (165, 215, 120)),
    ("Double Espresso", 50, 1.65, "hyper", (195, 135, 85)),
]

MIX_BENCHES = [(680, 620), (1480, 980), (2180, 1380)]

# (name, x, y, cost, passive_income_per_15s, launder_rate_per_15s)
BUSINESSES = [
    ("Disco Laundromat", 2290, 2000, 260, 35, 120),
    ("Burger Cough", 1545, 310, 380, 55, 180),
    ("Tax Evasion LLC", 1165, 305, 520, 80, 260),
    ("Fake Pharmacy", 1165, 920, 700, 110, 380),
]

DEAD_DROPS = [
    (860, 2010, "Pier 420 Locker"),
    (2890, 520, "Filter Plant Crate"),
    (1870, 310, "Vapor Mart Alley Box"),
    (1860, 1160, "Central Park Trash Bin"),
]

MISCHIEF_TASKS = [
    ("hat", "Steal 3 NPC Hats [G]", 3, 90),
    ("honk", "Startle 5 Citizens [G]", 5, 80),
    ("hydrant", "Burst a Water Hydrant", 1, 100),
    ("launder", "Launder Dirty Cash ($200)", 200, 140),
]

FOUNTAIN = (1710, 1040, 64)

TREES = [
    (1460, 820), (1950, 820), (1460, 1240), (1950, 1240),
    (1600, 860), (1820, 860), (1560, 1180), (1860, 1180),
    (240, 740), (460, 920), (280, 1240), (500, 2240),
    (2340, 560), (2580, 640), (1900, 2240), (1460, 2240),
]

CONTRACTS = [
    ("Alley Hustler: Sell 3 Cigs", "sell", 3, 120),
    ("Bribery 101: Bribe 1 Cop", "bribe", 1, 150),
    ("Trash Goblin: Loot 3 Trash Cans", "loot", 3, 130),
    ("Puff Escape: Cough-Dash 3 Times", "puff", 3, 140),
    ("Cart Bandit: Ride a Shopping Cart", "cart", 1, 110),
    ("Empire King: Sell 8 Cigs", "sell", 8, 300),
]


def resolve_circle_rect(cx, cy, r, rx, ry, rw, rh):
    nx = max(rx, min(cx, rx + rw))
    ny = max(ry, min(cy, ry + rh))
    dx = cx - nx
    dy = cy - ny
    d2 = dx * dx + dy * dy
    if d2 >= r * r:
        return cx, cy, False
    d = math.sqrt(d2)
    if d < 1e-4:
        # Push out along shortest axis
        left = cx - rx
        right = (rx + rw) - cx
        top = cy - ry
        bot = (ry + rh) - cy
        m = min(left, right, top, bot)
        if m == left:
            return rx - r, cy, True
        if m == right:
            return rx + rw + r, cy, True
        if m == top:
            return cx, ry - r, True
        return cx, ry + rh + r, True
    overlap = r - d
    return cx + (dx / d) * overlap, cy + (dy / d) * overlap, True


def collide_world(x, y, radius=16):
    x = max(radius + 20, min(WORLD_W - radius - 20, x))
    y = max(radius + 20, min(WORLD_H - radius - 20, y))
    for bx, by, bw, bh, *_ in BUILDINGS:
        x, y, _ = resolve_circle_rect(x, y, radius, bx, by, bw, bh)
    # Fountain collision
    fx, fy, fr = FOUNTAIN
    dx, dy = x - fx, y - fy
    d = math.hypot(dx, dy)
    if d < fr + radius and d > 1e-4:
        x = fx + (dx / d) * (fr + radius)
        y = fy + (dy / d) * (fr + radius)
    return x, y


def point_in_building(x, y):
    for bx, by, bw, bh, *_ in BUILDINGS:
        if bx <= x <= bx + bw and by <= y <= by + bh:
            return True
    return False


def free_spawn(x_min=140, x_max=WORLD_W - 140, y_min=140, y_max=WORLD_H - 140):
    for _ in range(40):
        x = random.randint(x_min, x_max)
        y = random.randint(y_min, y_max)
        if not point_in_building(x, y) and math.hypot(x - FOUNTAIN[0], y - FOUNTAIN[1]) > 100:
            return float(x), float(y)
    return 640.0, 640.0
