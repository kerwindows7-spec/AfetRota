"""How fast a road is driven: the assumptions behind the "fastest route" and travel times.

These are estimates, not measurements. No live traffic data is used: a general traffic
condition and the "slow" zones placed by the user stand in for it. Tune them here.
"""
import re

# Typical driving speed (km/h) per OSM road class when no speed limit is mapped
CLASS_SPEEDS = {
    "motorway": 100, "motorway_link": 50, "trunk": 75, "trunk_link": 40,
    "primary": 50, "primary_link": 35, "secondary": 45, "secondary_link": 30,
    "tertiary": 40, "tertiary_link": 30, "unclassified": 35, "residential": 25,
    "living_street": 12, "road": 20,
}
OTHER_SPEED = 20
LIMIT_SHARE = 0.85                      # average speed as a share of a mapped limit
MIN_SPEED, MAX_SPEED = 5.0, 130.0

# Travel time multiplier per traffic condition and road group
TRAFFIC = {
    "free": {"motorway": 1.0, "primary": 1.0, "secondary": 1.0, "local": 1.0, "other": 1.0},
    "busy": {"motorway": 1.3, "primary": 1.6, "secondary": 1.5, "local": 1.25, "other": 1.25},
    "jam": {"motorway": 2.0, "primary": 2.6, "secondary": 2.2, "local": 1.6, "other": 1.6},
}
TRAFFIC_NAMES = {"free": "Akıcı", "busy": "Yoğun", "jam": "Sıkışık"}

ROAD_GROUPS = (
    ("motorway", ("motorway", "motorway_link", "trunk", "trunk_link")),
    ("primary", ("primary", "primary_link")),
    ("secondary", ("secondary", "secondary_link", "tertiary", "tertiary_link")),
    ("local", ("residential", "living_street", "unclassified")),
)
_GROUP_OF = {highway: name for name, classes in ROAD_GROUPS for highway in classes}
_NUMBER = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kmh|kph)?\s*$")


def road_group(highway: str) -> str:
    return _GROUP_OF.get(highway.split("|")[0], "other")


def parse_maxspeed(text):
    """The lowest numeric limit in km/h in an OSM maxspeed value, or None."""
    limits = []
    for part in re.split(r"[;|,]", str(text or "").strip("[]").replace("'", "")):
        match = _NUMBER.match(part)
        if match:
            value = float(match.group(1)) * (1.609344 if match.group(2) == "mph" else 1.0)
            if value > 0:
                limits.append(value)
    return min(limits) if limits else None


def speed_kmh(highway: str, maxspeed=None) -> float:
    """Assumed driving speed of a road."""
    limit = parse_maxspeed(maxspeed)
    if limit is not None:
        speed = limit * LIMIT_SHARE
    else:       # several classes joined with "|" (old GraphML data): the slowest one
        speed = min(CLASS_SPEEDS.get(h, OTHER_SPEED) for h in highway.split("|"))
    return round(max(MIN_SPEED, min(MAX_SPEED, speed)), 1)


def seconds(length_m: float, speed: float, highway: str, traffic: str = "free") -> float:
    return length_m / (speed / 3.6) * TRAFFIC[traffic][road_group(highway)]
