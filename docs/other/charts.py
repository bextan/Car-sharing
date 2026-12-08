"""The diagrams and charts of this project. Charts read bench.json, nothing is typed in."""
import json
from pathlib import Path

from figures import Svg, hbars

ROOT = Path(__file__).resolve().parents[2]
BENCH = json.loads((ROOT / "bench.json").read_text())
K, M, L, FOG, B, BL, Y, R, RL, G = ("#16202b", "#5b6875", "#d5dbe2", "#f2f4f6", "#1b4d8f", "#dfe8f3", "#f2c230", "#b23a24",
                                    "#f7e1db", "#dcebdc")


def topology():
    s = Svg(1000, 560, "Topology")
    s.box(190, 0, 150, 38, "Customers", "#fff", M, 16, r=19).box(660, 0, 150, 38, "Staff", "#fff", M, 16, r=19)
    s.box(40, 78, 920, 42, "Gateway: verifies identity itself, knows only public addresses", K, K, 16, "#fff", 600)
    s.line(265, 38, 265, 78, K).line(735, 38, 735, 78, K)
    xs = {"Accounts": 40, "Payments": 178, "Pricing": 316, "Trips": 454, "Fleet": 592, "Damage": 730, "Map": 868}
    for n, x in xs.items():
        top = n == "Trips"
        s.box(x, 200 if top else 300, 112, 56, n, B, B, 17, "#fff", 600)
        s.line(x + 56, 120, x + 56, 200 if top else 300, L, 2, False)
        if n != "Map":
            s.db(x + 11, 440, 90, 66, "", "#fff")
            s.line(x + 56, 256 if top else 356, x + 56, 440, K, 1.7, False)
    s.rect(874, 306, 112, 56, "none", B, 3, sw=1.5).text(924, 473, "memory only,\ntwo instances", 14, M)
    for n, t in (("Accounts", 96), ("Payments", 234), ("Pricing", 372)):
        s.path(f"M454 228 H{t} V298", B, 3.2)
    s.path("M566 228 H648 V298", B, 3.2)
    s.path("M704 318 H728", B, 0.1, arrow=False)
    s.line(728, 345, 706, 345, R, 2, dash="6 5")                                   # Damage -> Fleet
    s.path("M648 358 V400 H924 V364", R, 2, dash="6 5")                            # Fleet -> Map
    s.path("M510 258 V418 H786 V358", R, 2, dash="6 5")                            # Trips -> Damage
    s.path("M234 358 V400 H96 V358", R, 2, dash="6 5")                             # Payments -> Accounts
    s.line(60, 540, 120, 540, B, 3.2).text(130, 540, "call that waits for its answer", 14.5, K, "start")
    s.line(400, 540, 460, 540, R, 2, dash="6 5").text(470, 540, "event, pulled every 0.2 s", 14.5, K, "start")
    s.line(690, 540, 750, 540, K, 1.7, False).text(760, 540, "private database", 14.5, K, "start")
    return s.out()


def saga():
    s = Svg(1000, 385, "The saga of a trip")
    steps = (("may drive?", "Accounts", 0), ("which tariff?", "Pricing", 0), ("hold 50 EUR", "Payments", 1), ("unlock", "Fleet", 1),
             ("lock, area?", "Fleet", 2), ("price", "Pricing", 0), ("charge", "Payments", 3))
    fill = {0: "#fff", 1: BL, 2: "#fff", 3: Y}
    for i, (a, b, k) in enumerate(steps):
        x = 4 + i * 122 + (136 if i >= 4 else 0)
        s.rect(x, 80, 108, 78, fill[k], K, 4, sw=2).text(x + 54, 108, a, 15, K, weight=600).text(x + 54, 137, b, 14, M)
        if i not in (3, 6):
            s.line(x + 108, 119, x + 122, 119, K)
    s.line(478, 119, 490, 119, K).box(490, 88, 116, 62, "driving", K, K, 17, "#fff", 600, 31).line(606, 119, 628, 119, K)
    s.text(238, 22, "START: a person waits", 16, B, weight=600).line(4, 46, 478, 46, B, 3, False)
    s.text(684, 22, "END: waits", 16, B, weight=600).line(628, 46, 738, 46, B, 3, False)
    s.text(872, 22, "nobody waits", 16, M, weight=600).line(750, 46, 992, 46, M, 3, False)
    s.path("M424 158 V214", R, 2).path("M302 158 V214", R, 2)
    s.box(370, 216, 108, 50, "lock again", RL, R, 15).box(248, 216, 108, 50, "release", RL, R, 15)
    s.line(370, 241, 358, 241, R, 2).line(248, 241, 160, 241, R, 2).box(40, 216, 118, 50, "CANCELLED", "#fff", R, 15, R, 600, 25)
    s.path("M684 158 V188 H548 V152", R, 2).text(606, 206, "outside the area: back to driving", 14, R)
    s.path("M928 158 V214", R, 2).box(862, 216, 132, 50, "declined: debt", RL, R, 15)
    s.line(0, 300, 1000, 300, L, 1.5, False)
    s.text(242, 336, "Before the door opens, the saga goes BACK:\neverything can be undone.", 16, R, weight=600)
    s.text(760, 336, "After the drive, the saga only goes ON:\nit repeats until it succeeds.", 16, K, weight=600)
    return s.out()


def late():
    s = Svg(1000, 300, "A message that arrives too late")
    for side, (x, mark) in enumerate(((0, False), (520, True))):
        s.text(x + 240, 16, ("Without", "With")[side] + " a mark", 18, R if side == 0 else B, weight=600)
        for y, n in ((70, "Trips"), (160, "Payments")):
            s.text(x + 66, y, n, 15.5, K, "end", 600).line(x + 78, y, x + 478, y, L, 3, False)
        s.path(f"M{x + 105} 70 C{x + 190} 90 {x + 300} 100 {x + 395} 158", R, 2, dash="6 5").text(x + 118, 44, "hold", 15, R)
        s.line(x + 225, 70, x + 250, 156, K).text(x + 225, 44, "release", 15)
        s.add(f'<circle cx="{x + 250}" cy="160" r="8" fill="{Y if mark else "#fff"}" stroke="{K}" stroke-width="1.5"/>')
        s.text(x + 250, 192, "leaves a mark" if mark else "nothing to do", 14.5, K, weight=600 if mark else 400)
        s.add(f'<circle cx="{x + 398}" cy="160" r="8" fill="{B if mark else R}"/>')
        s.text(x + 405, 192, "refused" if mark else "50 EUR blocked", 14.5, B if mark else R, weight=600)
        s.text(x + 400, 112, "delayed", 14.5, R, "start")
        s.box(x + 78, 228, 400, 54, "the late message finds the mark" if mark else "nobody will ever release this money",
              BL if mark else RL, B if mark else R, 16, K, 600)
    return s.out()


def outcomes():
    s = Svg(1000, 190, "Three outcomes of a call")
    for i, (n, t, d, f, c) in enumerate((("Answer", "it has happened", "go on", G, K), ("Refused", "it has certainly not happened", "undo what came before", RL, R),
                                         ("Unavailable", "it may have happened or not", "ask again, the step is repeatable", BL, B))):
        x = i * 340
        s.rect(x, 0, 320, 128, f, c, 4, sw=2).text(x + 160, 34, n, 22, c, weight=600).text(x + 160, 74, t, 16).text(x + 160, 106, "→ " + d, 16, K, weight=600)
    s.text(500, 164, "A local call knows only the first two. The third one is what makes a distributed system difficult.", 16.5, M)
    return s.out()


def chart_rules():
    e = BENCH["e1"]
    total = lambda n: sum(e[n][k]["inconsistent"] for k in ("single", "pairs"))     # noqa: E731
    return hbars("Inconsistent trips", [("All rules together", total("complete"), True), ("Without cancellation marks", total("no cancellation marks"), False),
                 ("Without repeatable steps", total("steps not repeatable"), False), ("Without stored state", total("state not stored"), False)], "of 1,870", 270)


def chart_distance():
    e = BENCH["e4"]
    return hbars("Time to start a trip", [("One database, one transaction", e["one database"]["start_ms"], False),
                 ("Seven modules in one process", e["one process"]["start_ms"], False), ("Nine processes, kept connections", e["nine processes"]["start_ms"], True),
                 ("Nine processes, new connections", e["nine processes, new connections"]["start_ms"], False)], "ms", 300)


def chart_map():
    e = BENCH["e5"]
    return hbars("Views of the map per second", [("Fleet answers itself", e["inside fleet"], False), ("Map, 1 instance", e["map 1"], True),
                 ("Map, 2 instances", e["map 2"], True), ("Map, 4 instances", e["map 4"], True)], "/s", 250)


def chart_reserve():
    e = BENCH["e5"]
    return hbars("Time to reserve a car", [("Nobody looks at the map", e["reserve_ms_quiet"], False), ("Full load on the service Map", e["reserve_ms_map_busy"], True),
                 ("Full load on Fleet itself", e["reserve_ms_inside_fleet"], False)], "ms", 280)


def chart_breaker():
    e = BENCH["e6"]
    return hbars("Waiting time of an uninvolved trip", [("Without circuit breaker", e["without breaker"]["other_trip_waited_s"], False),
                 ("With circuit breaker", e["with breaker"]["other_trip_waited_s"], True)], "s", 250)


def chart_queue():
    e = BENCH["e7"]
    return hbars("Slowest 5 percent of the starts", [("Writers sleep and try again", e["sleep"]["48 customers"]["start_p95_ms"], False),
                 ("Writers queue in order", e["queue"]["48 customers"]["start_p95_ms"], True)], "ms", 270)


def services():
    """Like topology, with the databases in one PostgreSQL server and the map and the events in Redis."""
    s = Svg(1000, 600, "Services, databases and events")
    s.box(190, 0, 150, 38, "Customers", "#fff", M, 16, r=19).box(660, 0, 150, 38, "Staff", "#fff", M, 16, r=19)
    s.box(40, 78, 920, 42, "Gateway: the only public door, verifies signed tokens", K, K, 16, "#fff", 600)
    s.line(265, 38, 265, 78, K).line(735, 38, 735, 78, K)
    xs = {"Accounts": 40, "Payments": 178, "Pricing": 316, "Trips": 454, "Fleet": 592, "Damage": 730, "Map": 868}
    s.rect(874, 306, 112, 56, "none", B, 3, sw=1.5)
    for n, x in xs.items():
        top = n == "Trips"
        s.box(x, 200 if top else 300, 112, 56, n, B, B, 17, "#fff", 600)
        s.line(x + 56, 120, x + 56, 200 if top else 300, L, 2, False)
        if n != "Map":
            s.db(x + 11, 440, 90, 66, "", "#fff")
            s.line(x + 56, 256 if top else 356, x + 56, 440, K, 1.7, False)
    s.rect(30, 428, 818, 92, "none", M, 8, dash="5 4", sw=1.2).text(439, 538, "PostgreSQL: one database and one role per service", 14.5, M)
    s.db(879, 440, 90, 66, "", RL).text(924, 538, "Redis: map", 14.5, M)
    s.line(944, 356, 944, 440, K, 1.7, False)
    for t in (96, 234, 372):
        s.path(f"M454 228 H{t} V298", B, 3.2)
    s.path("M566 228 H648 V298", B, 3.2)
    s.line(728, 345, 706, 345, R, 2, dash="6 5")                                   # Damage -> Fleet
    s.path("M648 358 V400 H908 V364", R, 2, dash="6 5")                            # Fleet -> Map
    s.path("M510 258 V418 H786 V358", R, 2, dash="6 5")                            # Trips -> Damage
    s.path("M234 358 V400 H96 V358", R, 2, dash="6 5")                             # Payments -> Accounts
    s.line(40, 580, 100, 580, B, 3.2).text(110, 580, "call that waits for its answer", 14.5, K, "start")
    s.line(380, 580, 440, 580, R, 2, dash="6 5").text(450, 580, "event, through Redis Streams", 14.5, K, "start")
    s.line(700, 580, 760, 580, K, 1.7, False).text(770, 580, "private database", 14.5, K, "start")
    return s.out()


def events():
    s = Svg(1000, 330, "The path of an event")
    s.rect(0, 40, 330, 240, "none", M, 8, dash="5 4", sw=1.2).text(165, 20, "Payments", 17, B, weight=600)
    s.rect(650, 40, 350, 240, "none", M, 8, dash="5 4", sw=1.2).text(825, 20, "Accounts", 17, B, weight=600)
    s.box(20, 82, 140, 64, "change\n+ event row", BL, B, 15, K, 600)
    s.db(205, 72, 105, 84, "", "#fff").text(257, 116, "database\nwith outbox", 13.5)
    s.line(160, 114, 203, 114, K).text(182, 170, "one\ntransaction", 13, M)
    s.box(205, 210, 105, 48, "relay", "#fff", K, 15, K, 600)
    s.line(257, 156, 257, 208, K)
    s.box(390, 120, 200, 64, "Redis stream\npayments.events", RL, R, 15, K, 600)
    s.path("M310 234 H350 V152 H388", K)
    s.box(670, 120, 140, 64, "consumer group\naccounts", BL, B, 15, K, 600)
    s.line(590, 152, 668, 152, K).text(629, 136, "push", 13, M)
    s.db(860, 110, 110, 84, "", "#fff").text(915, 154, "effect\n+ position", 13.5)
    s.line(810, 152, 858, 152, K).text(915, 222, "one transaction", 13, M)
    s.path("M740 184 V246 H490 V186", K, 1.5, dash="5 4").text(615, 262, "acknowledged afterwards", 13.5, M)
    s.text(500, 312, "An event may arrive twice. The stored position makes it take effect once.", 16, K, weight=600)
    return s.out()


def deploy():
    s = Svg(1000, 430, "Deployment on one host")
    s.rect(0, 30, 1000, 395, "none", K, 8, dash="6 5", sw=1.2).text(14, 14, "One host, started with docker compose up", 15, K, "start", 600)
    s.box(14, 176, 112, 44, "Internet", "#fff", M, 15, r=22)
    s.rect(150, 56, 170, 350, BL, B, 6, sw=1).text(235, 78, "network edge", 14, B, weight=600)
    s.box(170, 170, 130, 56, "Gateway\nport 8080", K, K, 15, "#fff", 600)
    s.line(126, 198, 168, 198, K)
    s.rect(345, 56, 430, 350, FOG, M, 6, sw=1).text(560, 78, "network internal: no published ports", 14, M, weight=600)
    s.box(365, 96, 390, 60, "Accounts · Fleet · Pricing · Payments\nTrips · Damage · Map x2", B, B, 15, "#fff", 600)
    s.path("M300 198 H330 V126 H363", K)
    s.db(380, 210, 140, 80, "PostgreSQL", "#fff").db(600, 210, 140, 80, "Redis", RL)
    s.line(450, 156, 450, 208, K).line(670, 156, 670, 208, K).line(560, 156, 560, 318, K)
    s.box(450, 320, 220, 50, "OpenTelemetry Collector", "#fff", K, 15)
    s.rect(800, 56, 190, 350, "none", M, 6, dash="5 4", sw=1).text(895, 78, "monitoring", 14, M, weight=600)
    s.box(820, 110, 150, 46, "Jaeger: traces", "#fff", K, 15).box(820, 200, 150, 46, "Prometheus", "#fff", K, 15)
    s.box(820, 290, 150, 46, "Grafana: alerts", "#fff", K, 15)
    s.path("M670 345 H790 V133 H818", K).path("M790 223 H818", K).line(895, 246, 895, 288, K)
    return s.out()


ALL = {f.__name__: f for f in (topology, saga, late, outcomes, chart_rules, chart_distance, chart_map, chart_reserve, chart_breaker, chart_queue,
                               services, events, deploy)}
