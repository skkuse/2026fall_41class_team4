"""Regenerate the science complex's routable centre lines from the sign grids.

Grid units are schematic. Campus positions interpolate between surveyed
entrances and corridor bends. Stair lengths are estimates, not measurements.
"""
import json
import math
from pathlib import Path

if __package__:
    from .restaurant_distance import distance
else:
    from restaurant_distance import distance

KEY = "science_floors"
SOURCE = Path(__file__).resolve().parents[1]/"campus_map/visitor-floor-plans.js"
WINGS = ("31","32","51","61","62")
# key, wing, x, y, latitude, longitude, description. Shared grid across storeys.
# A positive legacy key retains its identity on 3F. New points use a reserved range.
LANDINGS = [
    (93231004,31,280,155,37.294725,126.974533,"32동 연결부"),
    (93231005,31,280,260,37.294655,126.974523,"북쪽 복도"),
    (93231006,31,280,430,37.294560,126.974509,"북쪽 복도 중간"),
    (1,31,280,550,37.29449,126.97450,"서쪽 계단"),
    (2,31,280,612,37.29442804,126.97446522,"서쪽 모퉁이"),
    (3,31,680,612,37.29437619,126.97485401,"중앙 계단"),
    (4,31,738,612,37.29437614,126.97489223,"사선 복도 입구"),
    (5,31,1170,180,37.29469,126.97538,"동쪽 계단"),
    (6,31,1200,150,37.2947152,126.9754135,"동쪽 끝"),
    (93251002,32,155,446,37.294912,126.974105,"51동 연결부"),
    (93251001,32,155,460,37.294865,126.97408,"서쪽 계단"),
    (93231001,32,422,460,37.294818,126.974462,"중앙 복도"),
    (93231002,32,478,460,37.29481,126.974545,"중앙 계단"),
    (93231003,32,478,508,37.29478,126.974541,"31동 연결부"),
    (7,32,514,460,37.294805,126.974594,"사선 복도 입구"),
    (8,32,803,171,37.29514977,126.97514981,"사선 복도 끝"),
    (9,32,1032,170,37.295046,126.97565,"동쪽 계단"),
    (10,32,1180,170,37.2949876,126.975987,"동쪽 끝"),
    (95162004,51,271,520,37.2954347,126.9736031,"61동 연결부"),
    (95162003,51,272,565,37.29539236,126.97361502,"서쪽 계단"),
    (95162002,51,496,565,37.29536,126.97386,"서쪽 복도"),
    (95162001,51,695,565,37.29532701,126.97407486,"중앙 계단"),
    (17,51,755,565,37.295322,126.97413,"분기점"),
    (93251004,51,776,565,37.29532,126.97415,"남쪽 복도 입구"),
    (93251003,51,776,976,37.294944,126.97411,"32동 연결부"),
    (11,51,1150,170,37.29556,126.9746402,"동쪽 끝"),
    (95162005,61,408,1015,37.2957051,126.9737622,"51동 연결부"),
    (95162006,61,408,865,37.295755,126.973766,"남쪽 복도"),
    (95162007,61,408,660,37.295818,126.973759,"사선 복도 입구"),
    (95162008,61,510,545,37.295913,126.973955,"사선 복도"),
    (12,61,345,660,37.295831,126.97369,"중앙 계단"),
    (13,61,57,660,37.29587,126.97336,"서쪽 계단"),
    (14,61,650,405,37.2960016,126.97427139,"62동 연결부"),
    (15,62,805,250,37.29611239,126.97444776,"사선 복도 끝"),
    (95162009,62,820,250,37.296108,126.97447,"서쪽 계단"),
    (95162010,62,1100,250,37.29606,126.97483,"중앙 복도"),
    (16,62,1280,250,37.296035,126.975065,"동쪽 계단"),
]
# Topology is shared by 2F and 3F. The ground floor is not a through corridor.
CHAINS = [
    [93231004,93231005,93231006,1,2,3,4,5,6],
    [93251002,93251001,93231001,93231002,7,8,9,10],
    [93231002,93231003,93231004], [93251002,93251003,93251004,17],
    [95162004,95162003,95162002,95162001,17,11],
    [95162004,95162005,95162006,95162007,95162008,14,15,95162009,95162010,16],
    [13,12,95162007],
]
STAIRS = (1,3,5,93251001,93231002,9,95162003,95162001,12,13,95162009,16)
CENTERS = {31:3,32:93231002,51:95162001,61:12,62:95162010}
# Reuse existing 1F doors and access nodes. West stairs of 31 align at the
# inside corner, not on the outdoor approach itself.
GROUND = {2:92310001,3:92310002,4:92310003,6:14002081064,8:-32001,10:-32004,
          95162003:92510001,95162001:92510002,11:14002081066,
          14:-61001,15:-62001,95162010:-62002}
GROUND_PATHS = [
    [1,2], [5], [93251001,93231002,7,8], [9],
    [13,12,95162007,95162008], [15,95162009,95162010], [16],
]
GROUND_EXTRA = {
    14002081073:(31,280,515),92310004:(31,1090,260),
    14002081070:(51,272,465),92510003:(51,755,565),92510004:(51,1090,230),
    -32002:(32,862,170),-32003:(32,1125,170),
    -61002:(61,585,470),-62003:(62,1260,250),
}
STAIR_METRES = 10.0


# 좌표를 통로 선분에 투영
def project(xy, a, b):
    dx,dy=b[0]-a[0],b[1]-a[1]
    t=min(1,max(0,((xy[0]-a[0])*dx+(xy[1]-a[1])*dy)/(dx*dx+dy*dy)))
    point=[round(a[0]+t*dx,3),round(a[1]+t*dy,3)]
    return math.dist(xy,point),t,point


# 과학관 실내 경로 데이터 설치
def install(db, ids):
    specs={a[0]:a[1:] for a in LANDINGS}
    points, geo, grid, defaults = {}, {}, {}, {}
    evidence="31·32·51·61·62동 층별 피난도와 안내판의 계단·복도 축 및 기존 1층 좌표 대조. 거리 추정."
    # 층별 노드 식별자 결정
    def node(key,floor):
        if floor==1 and key in GROUND:
            return GROUND[key]
        if floor==3 and key>=90000000:
            return key
        return 96300000 + floor*1000 + list(specs).index(key)
    # 지점의 도면 좌표와 지도 좌표 등록
    def record(n,wing,floor,x,y,lat,lon,title):
        points[n]=[ids[str(wing)],f"{floor}F",x,y,title]
        geo[n]=(lat,lon)
        grid[n]=(x,y)
    for floor in (1,2,3):
        used=set(specs) if floor>1 else set(GROUND).union(*GROUND_PATHS)
        for key in used:
            wing,x,y,lat,lon,title=specs[key]
            n=node(key,floor)
            title=f"{wing}동 {floor}층 {title}"
            if floor==1 and key in GROUND:
                lat,lon=db.execute("SELECT latitude,longitude FROM nodes WHERE id=?",(n,)).fetchone()
            else:
                db.execute("""INSERT INTO nodes VALUES(?,?,'walk',?,?) ON CONFLICT(id) DO UPDATE
                    SET name=excluded.name,latitude=excluded.latitude,longitude=excluded.longitude""",(n,title,lat,lon))
                db.execute("INSERT OR IGNORE INTO indoor_points VALUES (?,?,?)",(n,ids[str(wing)],f"{floor}F"))
            record(n,wing,floor,x,y,lat,lon,title)
        for wing,key in CENTERS.items():
            defaults[f"{ids[str(wing)]}/{floor}F"]=node(key,floor)
    for n,(wing,x,y) in GROUND_EXTRA.items():
        lat,lon=db.execute("SELECT latitude,longitude FROM nodes WHERE id=?",(n,)).fetchone()
        record(n,wing,1,x,y,lat,lon,f"{wing}동 1층 복도")
    index=0
    # 과학관 이동 지점 사이 간선 추가
    def connect(a,b):
        nonlocal index
        index+=1
        u,fa,_,_,na=points[a]
        v,fb,_,_,nb=points[b]
        stair=fa!=fb
        length=STAIR_METRES if stair else round(distance(geo[a],geo[b]),3)
        title=na if stair else (na+" ↔ "+nb if u!=v else na.split("층")[0]+"층 복도")
        current=db.execute("""SELECT id FROM indoor_passages WHERE
            (start_node=? AND end_node=?) OR (start_node=? AND end_node=?)""",(a,b,b,a)).fetchone()
        if current:
            if current[0]>=96400000 or fa==fb=="3F":
                db.execute("UPDATE indoor_passages SET distance=?,name=? WHERE id=?",(length,title,current[0]))
            return
        db.execute("""INSERT INTO indoor_passages VALUES (?,?,?,?,?,?,?,?,?,?,'open',?,
                   '2026-12-20','indoor_opening_hours')""",
                   (96400000+index,title,a,b,u,v,fa,fb,"stairs" if stair else "corridor",length,evidence))
    # Retire the former long edges spanning the new intermediate landings.
    db.execute("DELETE FROM indoor_passages WHERE id=93251005 AND start_node IN (93251004,95162001)")
    for passage in (95162008,):
        db.execute("DELETE FROM indoor_passages WHERE id=? AND start_node=95162008 AND end_node=95162009",(passage,))
    for floor in (1,2,3):
        for path in (GROUND_PATHS if floor==1 else CHAINS):
            for a,b in zip(path,path[1:]):
                connect(node(a,floor),node(b,floor))
    # Replace the old long 1F segments with consecutive legs. Retain
    # the original room and entrance nodes as usable intermediate stops.
    for a,b,via in [(14002081073,92310001,node(1,1)), (92310004,14002081064,node(5,1)),
                    (-32002,-32003,node(9,1)),(-62001,-62002,node(95162009,1))]:
        db.execute("DELETE FROM indoor_passages WHERE (start_node=? AND end_node=?) OR (start_node=? AND end_node=?)",
                   (a,b,b,a))
        connect(a,via)
        connect(via,b)
    connect(node(95162008,1),-61002)
    connect(-62003,node(16,1))
    for key in STAIRS:
        for floor in (1,2):
            connect(node(key,floor),node(key,floor+1))
    rooms={}
    plans=json.loads(SOURCE.read_text("utf8").split("=",1)[1].strip().rstrip(";"))
    pairs=[(a,b) for a,b in db.execute("SELECT start_node,end_node FROM indoor_passages WHERE passage_type='corridor' ORDER BY id")
           if a in grid and b in grid and grid[a]!=grid[b]]
    for key,plan in plans.items():
        owner,floor,_=key.split("/")
        if f"{owner}/{floor}" not in defaults:
            continue
        candidates=[(a,b) for a,b in pairs if points[a][:2]==points[b][:2]==[int(owner),floor]]
        for item in plan["features"]:
            if item["kind"]!="room":
                continue
            (_,fraction,xy),a,b=min((project(item["point"],grid[a],grid[b]),a,b) for a,b in candidates)
            for number in [item["id"],*item.get("aliases",[])]:
                rooms[number]=[a,b,fraction,xy,item["id"]]
    db.execute("INSERT OR REPLACE INTO dataset VALUES (?,?)",
               (KEY,json.dumps(dict(points=points,rooms=rooms,centers=defaults),ensure_ascii=False)))
