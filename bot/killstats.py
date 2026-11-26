"""Estadísticas de kills y muertes del gremio a partir de la tabla kill_events (la llena el kill feed)."""
import json
from collections import Counter, defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from bot.cogs.killfeed import family

KILLBOARD = "https://albiononline.com/killboard/kill/{}"
RENDER = "https://render.albiononline.com/v1/item/{}.png?size=64"


def tier(item: str | None) -> str:
    """T5_..@2 → 5.2"""
    if not item or not item.startswith("T"):
        return ""
    t, _, ench = item.partition("@")
    return f"{t[1]}.{ench or 0}"


def compute(rows: list[dict], since: int, until: int, tz: str, first_kill: int | None) -> dict:
    zone = ZoneInfo(tz)
    kills = [r for r in rows if r["is_kill"]]
    deaths = [r for r in rows if not r["is_kill"]]
    players: dict[str, Counter] = defaultdict(Counter)
    for r in kills:
        players[r["killer"]]["kills"] += 1
        players[r["killer"]]["fame_won"] += r["fame"]
        for h in json.loads(r["helpers"] or "[]"):
            players[h]["assists"] += 1
    for r in deaths:
        players[r["victim"]]["deaths"] += 1
        players[r["victim"]]["fame_lost"] += r["fame"]

    weapons: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        if r["our_weapon"]:
            weapons[family(r["our_weapon"])]["kills" if r["is_kill"] else "deaths"] += 1
            weapons[family(r["our_weapon"])].setdefault("item", r["our_weapon"])  # type: ignore[arg-type]

    span_days = (until - since) / 86400
    by_month = span_days > 62
    buckets: dict[str, Counter] = {}
    if not by_month:  # todos los días del periodo, aunque estén vacíos
        d = datetime.fromtimestamp(since, zone).date()
        end = datetime.fromtimestamp(until, zone).date()
        while d <= end:
            buckets[d.isoformat()] = Counter()
            d = d.fromordinal(d.toordinal() + 1)
    hours = [Counter() for _ in range(24)]
    for r in rows:
        dt = datetime.fromtimestamp(r["ts"], zone)
        key = dt.strftime("%Y-%m") if by_month else dt.date().isoformat()
        kind = "kills" if r["is_kill"] else "deaths"
        buckets.setdefault(key, Counter())[kind] += 1
        hours[dt.hour][kind] += 1

    def top(rs, n=5):
        out = []
        for r in sorted(rs, key=lambda r: -r["fame"])[:n]:
            out.append({"id": r["event_id"], "url": KILLBOARD.format(r["event_id"]), "ts": r["ts"], "fame": r["fame"],
                        "killer": r["killer"], "killer_guild": r["killer_guild"],
                        "victim": r["victim"], "victim_guild": r["victim_guild"],
                        "icon": RENDER.format(r["our_weapon"]) if r["our_weapon"] else None})
        return out

    def guilds(rs, field):
        return [{"name": g or "Sin gremio", "count": c} for g, c in Counter(r[field] for r in rs).most_common(8)]

    fame_won, fame_lost = sum(r["fame"] for r in kills), sum(r["fame"] for r in deaths)
    return {
        "since": since, "until": until, "first_kill": first_kill, "by_month": by_month,
        "totals": {
            "kills": len(kills), "deaths": len(deaths), "fame_won": fame_won, "fame_lost": fame_lost,
            "kd": round(len(kills) / len(deaths), 2) if deaths else None,
            "ip_kill": round(sum(r["killer_ip"] for r in kills) / len(kills)) if kills else None,
            "ip_death": round(sum(r["victim_ip"] for r in deaths) / len(deaths)) if deaths else None,
            "solo": sum(1 for r in kills if not json.loads(r["helpers"] or "[]")),
        },
        "players": sorted(({"name": n, **{k: c[k] for k in ("kills", "deaths", "assists", "fame_won", "fame_lost")}}
                           for n, c in players.items()), key=lambda p: (-p["kills"], -p["assists"], p["deaths"])),
        "weapons": sorted(({"family": f, "item": c["item"], "icon": RENDER.format(c["item"]), "kills": c["kills"],
                            "deaths": c["deaths"]} for f, c in weapons.items()),
                          key=lambda w: (-w["kills"], -w["deaths"]))[:8],
        "series": [{"key": k, "kills": c["kills"], "deaths": c["deaths"]} for k, c in sorted(buckets.items())],
        "hours": [{"kills": h["kills"], "deaths": h["deaths"]} for h in hours],
        "attackers": sorted(Counter(min(r["attackers"] or 1, 5) for r in kills).items()),
        "guilds_killed": guilds(kills, "victim_guild"),
        "guilds_killers": guilds(deaths, "killer_guild"),
        "killers": [{"name": n, "count": c} for n, c in Counter(r["killer"] for r in deaths).most_common(5)],
        "top_kills": top(kills), "top_deaths": top(deaths),
    }
