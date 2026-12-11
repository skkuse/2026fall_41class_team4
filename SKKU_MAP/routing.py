"""Find a walking route through the current campus SQLite snapshot."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from heapq import heappop, heappush
import json


KST = timezone(timedelta(hours=9))


@dataclass(frozen=True)
class Step:
    start: int
    end: int
    distance: float
    kind: str
    name: str | None = None
    start_building: int | None = None
    start_floor: str | None = None
    end_building: int | None = None
    end_floor: str | None = None

    def reversed(self):
        return Step(self.end, self.start, self.distance, self.kind, self.name,
                    self.end_building, self.end_floor, self.start_building, self.start_floor)


def schedule_allows(rules, when):
    date = when.date().isoformat()
    return (rules["verified_on"] <= date <= rules["through"]
            and when.weekday() not in rules["closed_weekdays"]
            and date not in rules["closed_dates"]
            and rules["open_hour"] <= when.hour < rules["close_hour"])


def outdoor_edges(conn, indoor_pairs=None):
    if indoor_pairs is None:
        indoor_pairs = {frozenset(row) for row in conn.execute("SELECT start_node,end_node FROM indoor_passages")}
    for a, b, distance in conn.execute("SELECT start_node,end_node,distance FROM edges ORDER BY id"):
        if frozenset((a, b)) not in indoor_pairs:
            yield a, b, distance


def find_route(conn, start_node, *, building_id=None, facility_id=None, target_node=None,
               preference="shortest", when=None, indoor_only=False):
    """Choose a reachable entrance or indoor destination on a dated traversal."""
    if sum(value is not None for value in (building_id, facility_id, target_node)) != 1:
        raise ValueError("Specify one destination")
    if preference not in {"shortest", "rain"}:
        raise ValueError("Choose shortest or rain")
    when = when or datetime.now(KST)
    if when.utcoffset() is None:
        raise ValueError("Provide a timezone-aware time")
    when = when.astimezone(KST)
    if not conn.execute("SELECT 1 FROM nodes WHERE id=?", (start_node,)).fetchone():
        raise ValueError("Start node is missing")

    schedules = {key: json.loads(value) for key, value in conn.execute("""
        SELECT key,value FROM dataset WHERE key IN (
            SELECT schedule_key FROM building_entrances UNION SELECT schedule_key FROM indoor_passages
        )""")}

    def is_open(status, key):
        if status not in {"open", "public", "scheduled"}:
            return False
        return key is None or schedule_allows(schedules[key], when)

    doors = conn.execute("SELECT id,building_id,node_id,name,access_status,schedule_key,floor FROM building_entrances")
    usable_doors = defaultdict(dict)
    closed_nodes = set()
    for entrance, building, node, name, status, key, floor in doors:
        if is_open(status, key):
            usable_doors[building][node] = {"kind": "entrance", "id": entrance, "name": name, "floor": floor}
        else:
            closed_nodes.add((building, node))

    goals, fallback = {}, None
    if facility_id is not None:
        item = conn.execute("SELECT building_id,node_id,floor FROM facilities WHERE id=?", (facility_id,)).fetchone()
        if item is None:
            raise ValueError("Facility is missing")
        building_id, room_node, room_floor = item
        if room_node is not None and (building_id, room_node) not in closed_nodes:
            goals[room_node] = {"kind": "facility", "id": facility_id}
    if building_id is not None:
        item = conn.execute("SELECT name,node_id FROM buildings WHERE id=?", (building_id,)).fetchone()
        if item is None:
            raise ValueError("Building is missing")
        name, fallback = item
        # A facility's own reachable node takes priority over a building entrance.
        entrance_goals = usable_doors[building_id]
        if facility_id is not None and any(door["floor"] is None for door in entrance_goals.values()):
            same_floor = {node: door for node, door in entrance_goals.items() if door["floor"] == room_floor}
            entrance_goals = same_floor or {node: door for node, door in entrance_goals.items() if door["floor"] is None}
    else:
        if not conn.execute("SELECT 1 FROM nodes WHERE id=?", (target_node,)).fetchone():
            raise ValueError("Destination node is missing")
        goals[target_node] = {"kind": "node"}
        entrance_goals = {}

    passages = conn.execute("""
        SELECT start_node,end_node,distance,passage_type,name,building_id,start_floor,
               end_building_id,end_floor,access_status,schedule_key FROM indoor_passages
    """).fetchall()
    graph = defaultdict(list)

    def join(step):
        graph[step.start].append(step)
        graph[step.end].append(step.reversed())

    if not indoor_only:
        indoor_pairs = {frozenset(row[:2]) for row in passages}
        for a, b, distance in outdoor_edges(conn, indoor_pairs):
            join(Step(a, b, distance, "outdoor"))
    for row in passages:
        step = Step(*row[:9])
        if (is_open(*row[9:]) and (step.start_building, step.start) not in closed_nodes
                and (step.end_building, step.end) not in closed_nodes):
            join(step)

    costs = {start_node: (0.0, 0.0)}
    pending = [(0.0, 0.0, start_node)]
    previous = {}
    entrance_result = None
    reached = set()
    while pending:
        exposure, length, here = heappop(pending)
        if (exposure, length) != costs[here]:
            continue
        reached.add(here)
        if here in goals:
            return route_result(here, goals[here], previous)
        if here in entrance_goals and entrance_result is None:
            entrance_result = here
            if not goals:
                break
        for step in graph[here]:
            penalty = step.distance if preference == "rain" and step.kind == "outdoor" else 0
            next_cost = (exposure + penalty, length + step.distance)
            if next_cost < costs.get(step.end, (float("inf"), float("inf"))):
                costs[step.end] = next_cost
                previous[step.end] = step
                heappush(pending, (*next_cost, step.end))
    if entrance_result is not None:
        return route_result(entrance_result, entrance_goals[entrance_result], previous)
    if fallback in reached:
        return route_result(fallback, {"kind": "outdoor_approach", "name": name}, previous)
    raise ValueError("No connected destination")


def route_result(node, destination, previous):
    steps = []
    while node in previous:
        step = previous[node]
        steps.append(step)
        node = step.start
    steps.reverse()
    outdoor = sum(s.distance for s in steps if s.kind == "outdoor")
    indoor = sum(s.distance for s in steps if s.kind != "outdoor")
    return {"nodes": [node, *(s.end for s in steps)], "steps": steps,
            "destination": destination, "outdoor_m": outdoor, "indoor_m": indoor}
