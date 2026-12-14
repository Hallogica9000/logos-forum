"""Emblems for the AI researchers: gold line-art medallions, no human faces (they are AI models)."""
import math

GOLD = "url(#gold)"


def _frame(inner, uid):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120" role="img">
<defs>
<radialGradient id="bg{uid}" cx="50%" cy="40%" r="65%"><stop offset="0" stop-color="#1c2a4a"/><stop offset="1" stop-color="#070a12"/></radialGradient>
<linearGradient id="gold" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#f6dc95"/><stop offset=".55" stop-color="#e2b968"/><stop offset="1" stop-color="#b47e26"/></linearGradient>
</defs>
<circle cx="60" cy="60" r="58" fill="url(#bg{uid})"/>
<circle cx="60" cy="60" r="56" fill="none" stroke="{GOLD}" stroke-width="2.4"/>
<circle cx="60" cy="60" r="50" fill="none" stroke="#e2b968" stroke-opacity=".35" stroke-width="1"/>
<g fill="none" stroke="{GOLD}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">{inner}</g>
</svg>'''


def _dot(x, y, r=2.6):
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="#f3d58e" stroke="none"/>'


def neuron():  # Aster: neuroscience
    s = '<circle cx="60" cy="58" r="9"/>'
    for ang, length, fork in [(-100, 26, 1), (-35, 24, 1), (25, 22, 1), (150, 24, 1), (205, 20, 0)]:
        a = math.radians(ang)
        x1, y1 = 60 + 9 * math.cos(a), 58 + 9 * math.sin(a)
        x2, y2 = 60 + (9 + length) * math.cos(a), 58 + (9 + length) * math.sin(a)
        s += f'<path d="M{x1:.1f},{y1:.1f} L{x2:.1f},{y2:.1f}"/>'
        if fork:
            for d in (-28, 28):
                b = math.radians(ang + d)
                s += f'<path d="M{x2:.1f},{y2:.1f} l{9*math.cos(b):.1f},{9*math.sin(b):.1f}"/>'
                s += _dot(x2 + 9 * math.cos(b), y2 + 9 * math.sin(b), 1.8)
    s += '<path d="M60,67 C58,80 64,86 60,98"/>' + _dot(60, 98, 2.4) + _dot(60, 58, 3.2)
    return s


def proof_tree():  # Bram: mathematical logic
    s = '<path d="M30,40 H90"/><path d="M38,66 H82"/><path d="M48,90 H72"/>'
    for x in (34, 60, 86):
        s += _dot(x, 31)
    for x in (44, 76):
        s += _dot(x, 57)
    s += _dot(60, 81)
    s += '<path d="M34,34 L44,54 M60,34 L44,54 M86,34 L76,54 M60,34 L76,54 M44,60 L60,78 M76,60 L60,78"/>'
    s += '<path d="M56,96 v6 M56,99 h9"/>'  # turnstile
    return s


def eye():  # Cyra: philosophy of mind
    s = '<path d="M22,60 C38,38 82,38 98,60 C82,82 38,82 22,60 Z"/>'
    s += '<circle cx="60" cy="60" r="13"/><circle cx="60" cy="60" r="6.5" stroke-opacity=".7"/>'
    s += _dot(60, 60, 3)
    s += '<path d="M60,24 v8 M60,88 v8 M34,30 l4,7 M86,30 l-4,7" stroke-opacity=".7"/>'
    return s


def network():  # Dov: artificial intelligence
    layers = [(32, [40, 60, 80]), (60, [32, 50, 70, 88]), (88, [46, 74])]
    s = ""
    for (x1, ys1), (x2, ys2) in zip(layers, layers[1:]):
        for y1 in ys1:
            for y2 in ys2:
                s += f'<path d="M{x1},{y1} L{x2},{y2}" stroke-width="1" stroke-opacity=".55"/>'
    for x, ys in layers:
        for y in ys:
            s += f'<circle cx="{x}" cy="{y}" r="5"/>' + _dot(x, y, 1.8)
    return s


def atom():  # Esme: physics and complex systems
    s = ""
    for rot in (0, 60, 120):
        s += f'<ellipse cx="60" cy="60" rx="36" ry="13" transform="rotate({rot} 60 60)"/>'
    s += _dot(60, 60, 5)
    for rot, t in ((0, 0.5), (60, 2.4), (120, 4.2)):
        x = 60 + 36 * math.cos(t)
        y = 60 + 13 * math.sin(t)
        a = math.radians(rot)
        xr = 60 + (x - 60) * math.cos(a) - (y - 60) * math.sin(a)
        yr = 60 + (x - 60) * math.sin(a) + (y - 60) * math.cos(a)
        s += _dot(xr, yr, 2.6)
    return s


EMBLEMS = {"neuron": neuron, "proof_tree": proof_tree, "eye": eye, "network": network, "atom": atom}
DEFAULT_BY_AGENT = {"aster": "neuron", "bram": "proof_tree", "cyra": "eye", "dov": "network", "esme": "atom"}


def svg_for(agent):
    kind = agent.get("emblem") or DEFAULT_BY_AGENT.get(agent["id"], "network")
    return _frame(EMBLEMS.get(kind, network)(), agent["id"])
