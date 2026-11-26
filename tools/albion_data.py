"""Genera bot/web_static/albion.json (objetos y habilidades para el editor de builds) desde los dumps del juego.

Uso: python3 tools/albion_data.py <carpeta con items.json, spells.json y localization.json de ao-data/ao-bin-dumps>
Volver a ejecutarlo tras un parche grande de Albion para tener armas y habilidades nuevas.
"""
import json
import re
import sys
from pathlib import Path

SRC = Path(sys.argv[1])
OUT = Path(__file__).resolve().parent.parent / "bot" / "web_static" / "albion.json"

WEAPON_CATS = {"arcanestaff", "axe", "bow", "crossbow", "cursestaff", "dagger", "firestaff", "froststaff", "hammer",
               "holystaff", "knuckles", "mace", "naturestaff", "quarterstaff", "spear", "sword", "shapeshifterstaff"}
SLOT_RULES = {  # slot → función que decide si el objeto vale para ese hueco
    "mainhand": lambda i: i.get("@shopsubcategory1") in WEAPON_CATS,
    "offhand": lambda i: i.get("@shopsubcategory1") in {"booktype", "shieldtype", "torchtype", "offhands"},
    "head": lambda i: re.match(r"(cloth|leather|plate)_helmet$", i.get("@shopsubcategory1") or ""),
    "armor": lambda i: re.match(r"(cloth|leather|plate)_armor$", i.get("@shopsubcategory1") or ""),
    "shoes": lambda i: re.match(r"(cloth|leather|plate)_shoes$", i.get("@shopsubcategory1") or ""),
    "cape": lambda i: (i.get("@shopsubcategory1") or "").startswith("accessoires_capes"),
    "bag": lambda i: i.get("@shopsubcategory1") in {"bags", "satchels"},
    "potion": lambda i: i.get("@shopsubcategory1") == "potions",
    "food": lambda i: i.get("@shopsubcategory1") == "food",
    "mount": lambda i: i.get("@shopsubcategory1") in {"basemounts", "battle_mount", "raremounts"},
}
CONSUMABLES = ("potion", "food")
TIER_WORDS = re.compile(r"\s+del?\s+(novato|aprendiz|iniciado|adepto|experto|maestro|gran maestro|anciano)\b", re.I)
TIER_PREFIX = re.compile(r"^(novato|aprendiz|iniciado|adepto|experto|maestro|gran maestro|anciano)\s*:?\s*", re.I)


def lst(x):
    return x if isinstance(x, list) else ([x] if x else [])


def main():
    items_raw = json.load(open(SRC / "items.json"))["items"]
    spells_raw = json.load(open(SRC / "spells.json"))["spells"]
    loc = {t["@tuid"]: next((v.get("seg") for v in lst(t.get("tuv")) if v.get("@xml:lang") == "ES-ES"), None)
           for t in json.load(open(SRC / "localization.json"))["tmx"]["body"]["tu"]}

    all_items = {}
    for v in items_raw.values():
        if isinstance(v, list):
            for i in v:
                all_items[i["@uniquename"]] = i
    passive_ids = {s["@uniquename"] for s in lst(spells_raw.get("passivespell"))}
    spell_info = {s["@uniquename"]: s for k in ("activespell", "passivespell", "togglespell")
                  for s in lst(spells_raw.get(k))}

    def spell_list(name, seen=()):
        i = all_items.get(name)
        if not i or name in seen:
            return []
        c = i.get("craftingspelllist") or {}
        base = spell_list(c["@reference"], (*seen, name)) if c.get("@reference") else []
        removed = {r["@uniquename"] for r in lst(c.get("removespell"))}
        return [b for b in base if b[0] not in removed] + \
            [(s["@uniquename"], s.get("@slots")) for s in lst(c.get("craftspell"))]

    # Una entrada por familia (sin tier): se usa la versión de tier más alto para nombre, icono y habilidades.
    families = {}
    for uid, i in all_items.items():
        if "@" in uid or "_TEST" in uid or "NONTRADABLE" in uid or uid.startswith("UNIQUE_"):
            continue
        slot = next((s for s, rule in SLOT_RULES.items()
                     if (i.get("@slottype") == s or (s in ("potion", "food") and i.get("@slottype") in ("potion", "food"))
                         or (s == "mount" and i.get("@slottype") == "mount")) and rule(i)), None)
        if not slot:
            continue
        m = re.match(r"^T(\d)_(.+)$", uid)
        tier, fam = (int(m[1]), m[2]) if m else (0, uid)
        name = loc.get(f"@ITEMS_{uid}")
        if not name:
            continue
        if slot in CONSUMABLES:  # pociones y comida: cada tier es una opción distinta (cambia el efecto)
            fam = uid
        f = families.setdefault(fam, {"tier": -1, "names": {}, "slot": slot})
        f["names"][tier] = name
        if tier > f["tier"]:
            f.update(tier=tier, uid=uid)

    used_spells = set()
    items = []
    for fam, f in families.items():
        # Nombre «normal»: el de T4 (en T8 algunas armas tienen nombre propio, p. ej. Gran hacha → La mano de Khor)
        base_tier = min((t for t in f["names"] if t >= 4), default=max(f["names"]))
        name = TIER_PREFIX.sub("", TIER_WORDS.sub("", f["names"][base_tier])).strip()
        groups = {}
        for sid, slots in spell_list(f["uid"]):
            if sid not in spell_info:
                continue
            if sid in passive_ids:
                key = "p2" if slots == "2" and f["slot"] in ("armor", "head", "shoes") else "p"
            elif f["slot"] == "mainhand":
                key = {"1": "q", "2": "w", "3": "e"}.get(slots, "q")
            else:
                key = "a"  # la activa de casco (D), pecho (R) o botas (F)
            groups.setdefault(key, [])
            if sid not in groups[key]:
                groups[key].append(sid)
                used_spells.add(sid)
        if f["slot"] in CONSUMABLES:
            entry = {"id": fam, "n": f"{name} (T{f['tier']})" if f["tier"] else name, "s": f["slot"], "t": 0, "tier": f["tier"],
                     "g": re.sub(r"^T\d_", "", fam)}  # g = misma poción/comida en otros tiers
        else:
            entry = {"id": fam, "n": name, "s": f["slot"], "t": f["tier"]}
        if groups:
            entry["sp"] = groups
        if all_items[f["uid"]].get("@twohanded") == "true":
            entry["2h"] = 1
        items.append(entry)
    # consumibles: juntos por tipo y de menor a mayor tier
    group_name = {}
    for x in sorted((x for x in items if "g" in x), key=lambda x: x["tier"]):
        group_name.setdefault(x["g"], x["n"])
    items.sort(key=lambda x: (x["s"], (group_name.get(x.get("g")) or x["n"]).lower(), x.get("tier", 0)))

    spells = {}
    for sid in sorted(used_spells):
        s = spell_info[sid]
        tag = s.get("@namelocatag") or f"@SPELLS_{sid}"
        name = loc.get(tag) or loc.get(f"@SPELLS_{sid}") or sid.replace("_", " ").title()
        spells[sid] = name
    OUT.write_text(json.dumps({"items": items, "spells": spells}, ensure_ascii=False, separators=(",", ":")))
    print(f"{len(items)} objetos, {len(spells)} habilidades → {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
