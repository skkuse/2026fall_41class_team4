"""Find a walking route through the current campus SQLite snapshot."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from heapq import heappop, heappush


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

    # 반대 방향으로 이동할 간선 생성
    def reversed(self):
        return Step(self.end, self.start, self.distance, self.kind, self.name,
                    self.end_building, self.end_floor, self.start_building, self.start_floor)


# 지정 시각의 일정 조건 확인
def schedule_allows(rules, when):
    date = when.date().isoformat()
    return (rules["verified_on"] <= date <= rules["through"]
            and when.weekday() not in rules["closed_weekdays"]
            and date not in rules["closed_dates"]
            and rules["open_hour"] <= when.hour < rules["close_hour"])


# 실내 연결과 중복되지 않는 실외 간선 추출
def outdoor_edges(conn, indoor_pairs=None):
    if indoor_pairs is None:
        indoor_pairs = {frozenset(row) for row in conn.execute("SELECT start_node,end_node FROM indoor_passages")}
    for a, b, distance in conn.execute("SELECT start_node,end_node,distance FROM edges ORDER BY id"):
        if frozenset((a, b)) not in indoor_pairs:
            yield a, b, distance


# 명시적으로 제외한 접근 지점을 걸러내기
def outdoor_approach(conn, building, node, closed):
    if (building, node) not in closed:
        return node
    # Do not end a fallback walk on the closed door itself.
    adjacent = [(d, b if a == node else a) for a,b,d in outdoor_edges(conn) if node in (a,b)]
    return next((n for _,n in sorted(adjacent) if (building,n) not in closed), None)


# 출입 상태로 사용 가능한 문과 제외할 노드 분리
def entrance_state(conn, when=None):
    # Routing ignores opening calendars. Explicit closures remain exclusions.
    # 개방시간표를 무시하고 허용된 상태인지 확인
    def is_open(status, key):
        return status in {"open", "public", "scheduled"}

    doors = conn.execute("SELECT id,building_id,node_id,name,access_status,schedule_key,floor FROM building_entrances")
    usable_doors = defaultdict(dict)
    closed_nodes = set()
    for entrance, building, node, name, status, key, floor in doors:
        if is_open(status, key):
            usable_doors[building][node] = {"kind": "entrance", "id": entrance, "name": name, "floor": floor}
        else:
            closed_nodes.add((building, node))

    return usable_doors, closed_nodes, is_open


# 우천 노출과 이동 비용을 비교해 다익스트라 탐색
def find_route(conn, start_node, *, building_id=None, facility_id=None, target_node=None,
               preference="shortest", when=None, indoor_only=False, splits=None, plan=None, entrance_floor=None):
    """목적지 후보 선택 → 보행 그래프 구성 → 최저 비용 경로 탐색."""
    if sum(value is not None for value in (building_id, facility_id, target_node)) != 1:
        raise ValueError("Specify one destination")
    if preference not in {"shortest", "rain"}:
        raise ValueError("Choose shortest or rain")
    splits = splits or {}
    if plan and not indoor_only and not plan.get("door_links"):
        raise ValueError("Plan nodes require checked doors")
    if not known_node(conn, start_node, splits, plan):
        raise ValueError("Start node is missing")
    if target_node is not None and not known_node(conn, target_node, splits, plan):
        raise ValueError("Destination node is missing")

    doors, closed, is_open = entrance_state(conn, when)
    goals, entrances, fallback = destination_nodes(
        conn, building_id, facility_id, target_node, entrance_floor, doors, closed
    )
    graph = walking_graph(conn, indoor_only, plan, splits, closed, is_open)
    if plan and plan.get("arrival_corridors"):
        entrances = {**entrances, **plan["arrival_corridors"]}
    return shortest_path(graph, start_node, preference, goals, entrances, fallback)


def known_node(conn, node, splits, plan):
    if node in splits or (plan and str(node) in plan["points"]):
        return True
    return conn.execute("SELECT 1 FROM nodes WHERE id=?", (node,)).fetchone() is not None


def destination_nodes(conn, building_id, facility_id, target_node, entrance_floor, usable_doors, closed_nodes):
    """시설 노드, 건물 출입구, 실외 접근점 순서로 목적지를 준비한다."""
    if target_node is not None:
        return {target_node: {"kind": "node"}}, {}, None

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
        fallback = outdoor_approach(conn, building_id, fallback, closed_nodes)
        # 시설의 연결점에 도달할 수 없을 때 사용할 출입구를 준비한다.
        entrance_goals = usable_doors[building_id]
        if entrance_floor:
            entrance_goals = {n:d for n,d in entrance_goals.items() if d["floor"] == entrance_floor}
            fallback = None
        if facility_id is not None:
            same_floor = {node: door for node, door in entrance_goals.items() if door["floor"] == room_floor}
            entrance_goals = same_floor or {node: door for node, door in entrance_goals.items() if door["floor"] is None} or entrance_goals
    return goals, entrance_goals, (fallback, name) if fallback is not None else None


def walking_graph(conn, indoor_only, plan, splits, closed_nodes, is_open):
    """실내 복도와 실외 보행로를 연결하고 요청에서 지정한 복도 지점을 추가한다."""
    passages = conn.execute("""
        SELECT start_node,end_node,distance,passage_type,name,building_id,start_floor,
               end_building_id,end_floor,access_status,schedule_key FROM indoor_passages
    """).fetchall()
    graph = defaultdict(list)

    # 정방향과 역방향 간선을 함께 등록
    def join(step):
        graph[step.start].append(step)
        graph[step.end].append(step.reversed())

    if not indoor_only:
        indoor_pairs = {frozenset(row[:2]) for row in passages}
        for a, b, distance in outdoor_edges(conn, indoor_pairs):
            join(Step(a, b, distance, "outdoor"))
    if plan and plan.get("door_links"):
        # At the requested buildings, do not bypass the floor plan via a
        # legacy path with no corresponding diagram coordinates.
        passages = [row for row in passages if
                    not plan["door_links"].intersection((row[5],row[7])) or
                    all(str(n) in plan["points"] for n in row[:2])]
    if plan:
        passages.extend(plan["edges"])
    for row in passages:
        step = Step(*row[:9])
        if (is_open(*row[9:]) and (step.start_building, step.start) not in closed_nodes
                and (step.end_building, step.end) not in closed_nodes):
            # Split only traversable corridors. Two rooms can share the same edge.
            cuts = sorted((t, n) for n, (a, b, t) in splits.items()
                          if (a, b) == (step.start, step.end))
            if not cuts:
                join(step)
                continue
            chain = [(0, step.start), *cuts, (1, step.end)]
            for (t, a), (u, b) in zip(chain, chain[1:]):
                join(replace(step, start=a, end=b, distance=(u-t)*step.distance))
    return graph


def shortest_path(graph, start_node, preference, goals, entrance_goals, fallback):
    """다익스트라 탐색. 우천 시 실외 거리, 전체 거리 순서로 비용을 비교한다."""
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
    if fallback and fallback[0] in reached:
        node, name = fallback
        return route_result(node, {"kind": "outdoor_approach", "name": name}, previous)
    raise ValueError("No connected destination")


# 직전 간선을 역추적하고 이동 순서와 거리 복원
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
