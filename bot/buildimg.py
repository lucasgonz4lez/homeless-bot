"""Imagen de una build para Discord: la rejilla de equipo como en el juego y las habilidades elegidas con su icono.

Los iconos se bajan de render.albiononline.com y se guardan en data/icons para no pedirlos cada vez.
"""
import asyncio
import hashlib
import io
import json
import logging
import textwrap
from pathlib import Path

import aiohttp
from PIL import Image, ImageDraw, ImageFont

from bot import config

log = logging.getLogger("bot.buildimg")
ICONS = Path(config.DB_PATH).parent / "icons"
FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
GEAR = (("bag", "Bolsa"), ("head", "Casco"), ("cape", "Capa"),
        ("mainhand", "Arma"), ("armor", "Pecho"), ("offhand", "Secund."),
        ("potion", "Poción"), ("shoes", "Botas"), ("food", "Comida"))
SLOT_ORDER = ("mainhand", "offhand", "head", "armor", "shoes", "cape", "bag", "potion", "food", "mount")
SLOT_TITLE = {"mainhand": "Arma", "offhand": "Secundaria", "head": "Casco", "armor": "Pecho", "shoes": "Botas",
              "cape": "Capa", "bag": "Bolsa", "potion": "Poción", "food": "Comida", "mount": "Montura"}
SPELL_ORDER = ("q", "w", "e", "a", "p", "p2")

BG, PANEL, SLOT_BG, LINE = (30, 31, 34), (43, 45, 49), (24, 25, 28), (63, 65, 71)
TEXT, MUTED, GOLD = (219, 222, 225), (148, 155, 164), (240, 178, 50)
TILE, GAP, PAD = 92, 8, 24
SP_ICON = 44
RIGHT_W = 520


def spell_key(slot: str, k: str) -> str:
    if k == "a":
        return {"head": "D", "armor": "R", "shoes": "F"}.get(slot, "Activa")
    return {"q": "Q", "w": "W", "e": "E", "p": "Pasiva", "p2": "Pasiva 2"}[k]


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    path = FONT_DIR / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        return ImageFont.load_default(size)


async def _icon(session: aiohttp.ClientSession, kind: str, name: str) -> Image.Image | None:
    """kind = item | spell. Devuelve la imagen (desde la caché si ya la tenemos)."""
    path = ICONS / f"{kind}_{name}.png"
    if not path.exists():
        url = f"https://render.albiononline.com/v1/{kind}/{name}.png" + ("?size=128" if kind == "item" else "")
        try:
            async with session.get(url) as r:
                if r.status != 200:
                    return None
                data = await r.read()
            ICONS.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            log.warning("No pude bajar el icono %s/%s: %s", kind, name, e)
            return None
    try:
        return Image.open(path).convert("RGBA")
    except OSError:
        path.unlink(missing_ok=True)
        return None


def _item_code(item: dict) -> str:
    return f"T{item['t']}_{item['id']}" if item.get("t") else item["id"]


async def render(build: dict, items: dict, spells: dict, subtitle: str = "") -> bytes:
    """PNG de la build. items = {id: {"n", "t", ...}} y spells = {id: nombre} (de albion.json)."""
    chosen_items = {slot: items[i] for slot, i in (build.get("items") or {}).items() if i in items}
    picked = build.get("spells") or {}
    icons: dict[tuple[str, str], Image.Image | None] = {}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15),
                                     headers={"User-Agent": "los-vagabundos-discord-bot"}) as s:
        wanted = [("item", _item_code(it)) for it in chosen_items.values()]
        wanted += [("spell", sid) for slot in picked for sid in (picked[slot] or {}).values()]
        results = await asyncio.gather(*(_icon(s, k, n) for k, n in wanted))
        icons = dict(zip(wanted, results))
    return await asyncio.to_thread(_draw, build, chosen_items, picked, spells, icons, subtitle)


def _draw(build, chosen_items, picked, spell_names, icons, subtitle) -> bytes:
    f_title, f_sub, f_head = font(30, True), font(17), font(18, True)
    f_key, f_name, f_slot = font(13, True), font(16), font(12, True)

    # ---- columna derecha: un bloque por objeto con habilidades elegidas
    blocks = []
    for slot in SLOT_ORDER:
        it = chosen_items.get(slot)
        sp = picked.get(slot) or {}
        rows = [(spell_key(slot, k), sp[k]) for k in SPELL_ORDER if sp.get(k)]
        if it and rows:
            blocks.append((slot, it, rows))
    row_h = SP_ICON + 10
    right_h = sum(34 + len(rows) * row_h + 14 for _, _, rows in blocks)

    gear_w = 3 * TILE + 2 * GAP
    gear_h = 4 * TILE + 3 * GAP
    notes = build.get("notes") or ""
    note_lines = textwrap.wrap(notes, 60)[:4] if notes else []
    header_h = 92 if subtitle else 70
    body_h = max(gear_h, right_h) + (len(note_lines) * 22 + 16 if note_lines else 0)
    width = PAD * 3 + gear_w + (RIGHT_W if blocks else 0) + (0 if blocks else -PAD)
    height = header_h + body_h + PAD

    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 6, height), fill=GOLD)  # franja como la de los embeds
    d.text((PAD, 20), build.get("name") or "Build", font=f_title, fill=TEXT)
    if subtitle:
        d.text((PAD, 58), subtitle, font=f_sub, fill=MUTED)

    # ---- rejilla de equipo
    top = header_h
    main = chosen_items.get("mainhand")
    cells = [(slot, label, i % 3, i // 3) for i, (slot, label) in enumerate(GEAR)] + [("mount", "Montura", 1, 3)]
    for slot, label, cx, cy in cells:
        x, y = PAD + cx * (TILE + GAP), top + cy * (TILE + GAP)
        d.rounded_rectangle((x, y, x + TILE, y + TILE), radius=10, fill=SLOT_BG, outline=LINE, width=2)
        it = chosen_items.get(slot)
        ghost = False
        if slot == "offhand" and not it and main and main.get("2h"):
            it, ghost = main, True
        icon = icons.get(("item", _item_code(it))) if it else None
        if icon:
            icon = icon.resize((TILE - 4, TILE - 4), Image.LANCZOS)
            if ghost:
                icon.putalpha(icon.getchannel("A").point(lambda a: a * 0.35))
            img.paste(icon, (x + 2, y + 2), icon)
        else:
            tw = d.textlength(label.upper(), font=f_slot)
            d.text((x + (TILE - tw) / 2, y + TILE / 2 - 7), label.upper(), font=f_slot, fill=MUTED)

    # ---- habilidades
    if blocks:
        x0 = PAD * 2 + gear_w
        d.rounded_rectangle((x0, top, x0 + RIGHT_W, top + right_h), radius=12, fill=PANEL)
        y = top + 12
        for slot, it, rows in blocks:
            d.text((x0 + 16, y), f"{SLOT_TITLE[slot]}: {it['n']}", font=f_head, fill=TEXT)
            y += 34
            for key, sid in rows:
                kw = d.textlength(key, font=f_key)
                d.text((x0 + 16 + (64 - kw) / 2, y + SP_ICON / 2 - 8), key, font=f_key, fill=MUTED)
                icon = icons.get(("spell", sid))
                ix = x0 + 84
                d.rounded_rectangle((ix - 2, y - 2, ix + SP_ICON + 2, y + SP_ICON + 2), radius=8, outline=GOLD, width=2)
                if icon:
                    icon = icon.resize((SP_ICON, SP_ICON), Image.LANCZOS)
                    img.paste(icon, (ix, y), icon)
                d.text((ix + SP_ICON + 14, y + SP_ICON / 2 - 10), spell_names.get(sid, sid), font=f_name, fill=TEXT)
                y += row_h
            y += 14

    # ---- notas
    if note_lines:
        y = top + max(gear_h, right_h) + 16
        for line in note_lines:
            d.text((PAD, y), line, font=f_name, fill=MUTED)
            y += 22

    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


# ---------------------------------------------------------------- resumen de varias builds (para elegir)

ROW = ("mainhand", "offhand", "head", "armor", "shoes", "cape", "potion", "food")
MINI, MINI_GAP, SP_MINI = 64, 6, 26


async def render_many(builds: list[dict], items: dict, spells: dict, title: str = "") -> bytes:
    """Una tarjeta por build, numeradas como en el menú: equipo en fila y debajo las habilidades de cada pieza."""
    cards = []
    for b in builds:
        chosen = {slot: items[i] for slot, i in (b.get("items") or {}).items() if i in items}
        cards.append((b, chosen, b.get("spells") or {}))
    wanted = {("item", _item_code(it)) for _, ch, _ in cards for it in ch.values()}
    wanted |= {("spell", sid) for _, _, sp in cards for slot in sp for sid in (sp[slot] or {}).values() if sid}
    wanted = sorted(wanted)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15),
                                     headers={"User-Agent": "los-vagabundos-discord-bot"}) as s:
        results = await asyncio.gather(*(_icon(s, k, n) for k, n in wanted))
    icons = dict(zip(wanted, results))
    return await asyncio.to_thread(_draw_many, cards, icons, title)


def _draw_many(cards, icons, title) -> bytes:
    f_title, f_name, f_sub, f_slot = font(24, True), font(20, True), font(14), font(10, True)
    card_w = PAD * 2 + len(ROW) * MINI + (len(ROW) - 1) * MINI_GAP
    card_h = 44 + MINI + 8 + SP_MINI * 2 + 4 + 16
    cols = 1 if len(cards) == 1 else 2
    rows = (len(cards) + cols - 1) // cols
    head = 56 if title else 16
    width = PAD + cols * (card_w + PAD)
    height = head + rows * (card_h + PAD)
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 6, height), fill=GOLD)
    if title:
        d.text((PAD, 16), title, font=f_title, fill=TEXT)

    def paste(icon, x, y, size, fade=False):
        icon = icon.resize((size, size), Image.LANCZOS)
        if fade:
            icon.putalpha(icon.getchannel("A").point(lambda a: a * 0.35))
        img.paste(icon, (int(x), int(y)), icon)

    for n, (b, chosen, picked) in enumerate(cards):
        cx = PAD + (n % cols) * (card_w + PAD)
        cy = head + (n // cols) * (card_h + PAD)
        d.rounded_rectangle((cx, cy, cx + card_w, cy + card_h), radius=12, fill=PANEL)
        # número como en el menú + nombre + arma
        d.rounded_rectangle((cx + 14, cy + 12, cx + 42, cy + 40), radius=6, fill=GOLD)
        num = str(n + 1)
        d.text((cx + 28 - d.textlength(num, font=f_name) / 2, cy + 14), num, font=f_name, fill=BG)
        name = b.get("name") or "Build"
        d.text((cx + 52, cy + 14), name[:40], font=f_name, fill=TEXT)
        main = chosen.get("mainhand")
        if main:
            nx = cx + 52 + d.textlength(name[:40], font=f_name) + 10
            d.text((nx, cy + 19), main["n"][:36], font=f_sub, fill=MUTED)
        y = cy + 48
        for i, slot in enumerate(ROW):
            x = cx + PAD + i * (MINI + MINI_GAP)
            d.rounded_rectangle((x, y, x + MINI, y + MINI), radius=8, fill=SLOT_BG, outline=LINE, width=1)
            it, ghost = chosen.get(slot), False
            if slot == "offhand" and not it and main and main.get("2h"):
                it, ghost = main, True
            icon = icons.get(("item", _item_code(it))) if it else None
            if icon:
                paste(icon, x + 1, y + 1, MINI - 2, ghost)
            else:
                lab = SLOT_TITLE[slot][:6].upper()
                d.text((x + (MINI - d.textlength(lab, font=f_slot)) / 2, y + MINI / 2 - 6), lab, font=f_slot, fill=MUTED)
            # habilidades elegidas de esa pieza, en mini, debajo (2 filas de 2 como mucho)
            sp = picked.get(slot) or {}
            sids = [sp[k] for k in SPELL_ORDER if sp.get(k)][:4]
            for j, sid in enumerate(sids):
                ic = icons.get(("spell", sid))
                sx = x + (j % 2) * (SP_MINI + 4) + (MINI - 2 * SP_MINI - 4) / 2 if len(sids) > 1 else x + (MINI - SP_MINI) / 2
                sy = y + MINI + 8 + (j // 2) * (SP_MINI + 4)
                if ic:
                    paste(ic, sx, sy, SP_MINI)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def cache_key(build: dict, subtitle: str) -> str:
    return hashlib.sha256(json.dumps([build, subtitle], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
