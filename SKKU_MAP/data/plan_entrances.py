"""Map matched photo exits. Approach lengths are estimates, not indoor links."""
from math import cos, radians
import json
import xml.etree.ElementTree as ET
if __package__:
    from .restaurant_distance import distance
else:
    from restaurant_distance import distance

# Each branch has exactly one door. Junctions split an existing footway.
DOORS = (
    (96127003, "27", 4655225089, "27동 북동쪽 출입구", None),
    (96185004, "85", 4650892249, "산학협력센터 남서쪽 출입구", None),
    (96104003, "04", 98104003, "복지회관 남쪽 출입구", 98104004),
    (96132003, "32", 98132003, "제2과학관 A 동쪽 출입구", (4650892232, 14002081062)),
    (96104001, "04", 98104001, "복지회관 서쪽 출입구", (4655224256, 4655224257)),
    (96104002, "04", 98104002, "복지회관 동쪽 출입구", (4655224260, 4655224258)),
    (96121001, "21", 98121001, "21동 남쪽 출입구", (4658244010, 4658244004)),
    (96121002, "21", 98121002, "21동 북쪽 출입구", 4658243481),
    (96121003, "21", 98121003, "21동 동쪽 출입구", (4658244002, 4658244003)),
    (96123001, "23", 14002081100, "23동 서쪽 출입구", None),
    (96123002, "23", 4658243998, "23동 남쪽 출입구", None),
    (96126001, "26", 4658244020, "26동 중정 서쪽 출입구", None),
    (96127001, "27", 4655224898, "27동 중정 남쪽 출입구", None),
    (96127002, "27", 4655224901, "27동 서쪽 출입구", None),
    (96131001, "31", 14002081063, "제1과학관 B 남쪽 출입구", (837163877, 98096048001)),
    (96132001, "32", 14002081072, "제2과학관 B 남쪽 출입구", (4655224176, 4650892225)),
    (96132002, "32", 14002081071, "제2과학관 A 서쪽 출입구", (4655224286, 1076972718)),
    (96151001, "51", 14002081069, "기초학문관 B 남쪽 출입구", (4650892239, 4650892213)),
    (96161001, "61", 14002081068, "61동 B 남쪽 출입구", (4661545535, 4630933561)),
    (96162001, "62", 14002081067, "62동 A 동쪽 출입구", (1076972704, 1076972730)),
    (96136001, "36", 14001993710, "E센터 서쪽 출입구", (837164029, 14001993708)),
    (96137001, "37", 14001993709, "CNS센터 서쪽 출입구", (837164029, 98096136001)),
    (96137002, "37", 14001993711, "CNS센터 남쪽 출입구", (4655224892, 837164200)),
    (96140001, "40", 14002033504, "반도체관 북쪽 출입구", None),
    (96185001, "85", 14002081078, "산학협력센터 중앙 출입구", None),
    (96185002, "85", 14002081077, "산학협력센터 남동쪽 출입구", None),
    (96185003, "85", 14008519096, "산학협력센터 서쪽 출입구", (1076972704, 98096162001)),
    (96003001, "03", 14002081098, "학생회관 남쪽 출입구", 4655224489),
    (96003002, "03", 14002081091, "학생회관 중앙 출입구", (4650882492, 4661545530)),
    (96003003, "03", 14002081097, "학생회관 북쪽 출입구", 4661545530),
    (96048001, "48", 14002081074, "삼성학술정보관 북쪽 출입구", (837163877, 837163914)),
    (96048002, "48", 14002081075, "삼성학술정보관 남쪽 출입구", (4650882493, 4650882494)),
    (96033001, "33", 14002033503, "화학관 서쪽 출입구", None),
    (96033002, "33", 4661892481, "화학관 동쪽 출입구", None),
    (96200002, "70", 14002081087, "대강당 북쪽 출입구", (707213481, 4655224757)),
    (96200003, "05", 14002081089, "수성관 동쪽 출입구", (4655224490, 837164092)),
    (96200004, "05", 14002081088, "수성관 남쪽 출입구", (98096200002, 4655224757)),
    (96200005, "53", 14002012493, "약학관 북쪽 출입구", None),
    (96200006, "71", 4655224756, "의학관 북쪽 출입구", None),
    (96200008, "82", 14006222056, "전자현미경동 서쪽 출입구", 5291367829),
    (96200009, "23", 14002090601, "23동 북쪽 출입구", None),
    (96200010, "83", 14006222058, "제2종합연구동 북서쪽 출입구", (837163864, 837164245)),
    (96200011, "83", 14006222059, "제2종합연구동 남서쪽 출입구", (837163864, 98096200010)),
    (96200015, "98", 14002090608, "기숙사 신관 A동 남동쪽 출입구", None),
    (96200020, "91", 14008519097, "기숙사 인관 남동쪽 출입구", None),
    (96200016, "98", 14002090609, "기숙사 신관 B동 남쪽 출입구", None),
    (96200018, "93", 4658244203, "기숙사 예관 남쪽 출입구", None),
    (96200021, "95", 14008519099, "기숙사 지관 전면 출입구", None),
    (96200022, "95", 14008519100, "기숙사 지관 북동쪽 출입구", (4658644930, 4658644938)),
)

# Exterior endpoints only. Street imagery does not establish floor or opening hours.
ROADVIEWS = {
    14008519099: "https://map.naver.com/p?c=18.00,0,0,0,adh&p=n8ormCquvgagHr7bFp_7vg,24,10,80,Float",
    14002090608: "https://map.naver.com/p?c=18.00,0,0,0,adh&p=D-641VcziCgboenSnJ9Iag,19,5,53,Float",
    14008519097: "https://map.naver.com/p?c=18.00,0,0,0,adh&p=_ly7NdCyOQ4BheG88Ovf6A,-75,5,53,Float",
    14002081087: "https://map.kakao.com/?panoid=1213705917&pan=195&zoom=0&map_type=TYPE_MAP&map_attribute=ROADVIEW&urlX=493901.0&urlY=1053751.0",
    14002081089: "https://map.kakao.com/?panoid=1213706403&pan=276&zoom=0&map_type=TYPE_MAP&map_attribute=ROADVIEW&urlX=494046.0&urlY=1053919.0",
    14002081088: "https://map.kakao.com/?panoid=1213705908&pan=23&zoom=2&map_type=TYPE_MAP&map_attribute=ROADVIEW&urlX=493827.0&urlY=1053762.0",
    14002012493: "https://map.kakao.com/?panoid=1213706031&pan=171&zoom=0&map_type=TYPE_MAP&map_attribute=ROADVIEW&urlX=494818.0&urlY=1053621.0",
    4655224756: "https://map.kakao.com/?panoid=1213705941&pan=184&zoom=0&map_type=TYPE_MAP&map_attribute=ROADVIEW&urlX=494100.0&urlY=1053720.0",
    14006222056: "https://map.kakao.com/?panoid=1213706046&pan=117&zoom=3&map_type=TYPE_MAP&map_attribute=ROADVIEW&urlX=494925.0&urlY=1053681.0",
    14002090601: "https://map.naver.com/p?c=18.00,0,0,0,adh&p=VGMCuPx2go0YqNCG5GksQg,-170,10,80,Float",
    14006222058: "https://map.kakao.com/?panoid=1213706886&pan=140&zoom=0&map_type=TYPE_MAP&map_attribute=ROADVIEW&urlX=495188.0&urlY=1054039.0",
    14006222059: "https://map.kakao.com/?panoid=1213706856&pan=51&zoom=0&map_type=TYPE_MAP&map_attribute=ROADVIEW&urlX=495150.0&urlY=1053792.0",
    14002090609: "https://map.kakao.com/?panoid=1213706297&pan=357&zoom=0&map_type=TYPE_MAP&map_attribute=ROADVIEW&urlX=493993.0&urlY=1054690.0",
    4658244203: "https://map.kakao.com/?panoid=1213706224&pan=4&zoom=0&map_type=TYPE_MAP&map_attribute=ROADVIEW&urlX=494580.0&urlY=1054764.0",
    14008519100: "https://map.naver.com/p?c=18.00,0,0,0,adh&p=4IguzEPMzSUgfbtMFXQcLw,-133,10,80,Float",
}

# Fractions along footprint walls from the first-floor escape plans.
USER_CONFIRMED = frozenset({98104001,98104002,98121001,98121002,98121003,98104003,98132003})
WALLS = {
    98104003: (837164209,837164155,.50),
    98132003: (837163994,837164067,.50),
    98104001: (837164023, 837164209, .42),
    98104002: (837163909, 837164155, .46),
    98121001: (837164197, 837164271, .20),
    98121002: (837164153, 837164188, .20),
    98121003: (837164179, 837164233, .5),
}
ESTIMATED = WALLS.keys() - USER_CONFIRMED
SCHEDULES = {96132003:"A", 96131001:"B", 96132001:"B", 96132002:"A", 96151001:"B", 96161001:"B", 96162001:"A"}
APPROXIMATE_NODES = frozenset(node for _,_,node,_,link in DOORS if link)


# 출입구 좌표를 선분에 투영
def projection(a, b, p):
    y, x = a
    dy, dx = b[0]-y, b[1]-x
    w = cos(radians(y))**2
    t = ((p[0]-y)*dy + w*(p[1]-x)*dx)/(dy*dy+w*dx*dx)
    if not 0 < t < 1:
        raise ValueError("Door projection outside reviewed segment")
    return y+t*dy, x+t*dx


# 출입구 노드와 인접 보행 연결 등록
def install(db, osm):
    expected = {r[2] for r in DOORS}
    wall_nodes = {n for a,b,_ in WALLS.values() for n in (a,b)}
    street_nodes = {4866127186,3954415735,4658644947}
    coords = {int(n.get("id")): (float(n.get("lat")),float(n.get("lon")))
              for n in ET.parse(osm).getroot().findall("node")
              if int(n.get("id")) in wall_nodes or int(n.get("id")) in street_nodes or
              (int(n.get("id")) in expected and n.find("tag[@k='entrance'][@v='yes']") is not None)}
    for n,(a,b,t) in WALLS.items():
        coords[n] = tuple(u+(v-u)*t for u,v in zip(coords[a],coords[b]))
    rules = json.loads(db.execute("SELECT value FROM dataset WHERE key='indoor_opening_hours'").fetchone()[0])
    daily = {k:rules[k] for k in ("verified_on","through")}
    daily.update(open_hour=6,close_hour=24,closed_weekdays=[],closed_dates=[])
    db.execute("INSERT INTO dataset VALUES ('indoor_b_hours',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (json.dumps(daily),))
    positions = {n:(y,x) for n,y,x in db.execute("SELECT id,latitude,longitude FROM nodes")}
    buildings = dict(db.execute("SELECT building_no,id FROM buildings"))
    # 이름과 좌표가 있는 지점 등록
    def point(n, xy, name):
        if n in positions and distance(xy, positions[n]) > .15:
            raise ValueError(f"Conflicting coordinates for {n}")
        if n not in positions:
            db.execute("INSERT INTO nodes VALUES (?,?, 'walk',?,?)",(n,name,*xy))
            positions[n] = xy

    # 두 노드를 지정한 유형으로 연결
    def connect(a,b,kind):
        if not db.execute("SELECT 1 FROM edges WHERE (start_node=? AND end_node=?) OR (start_node=? AND end_node=?)",
                          (a,b,b,a)).fetchone():
            db.execute("INSERT INTO edges(start_node,end_node,distance,route_type) VALUES (?,?,?,?)",
                       (a,b,round(distance(positions[a],positions[b]),3),kind))

    # The 85 building escape plan shows two doors and an interior lobby.
    # Keep both approaches but don't use a lobby as a public outdoor shortcut.
    db.execute("""DELETE FROM edges WHERE (start_node=? AND end_node=?)
                  OR (start_node=? AND end_node=?)""",
               (4650892249,14002081077,14002081077,4650892249))

    # Round the southwest corner outside the footprint instead of crossing it.
    lat,lon = coords[837164209]
    point(98104004,(lat-2/111195,lon-1.5/88480),"복지회관 남서쪽 보행 연결점")
    connect(4655224257,98104004,"일반길")

    # Restore the cut-off ends of OSM ways 70081327 and 1054157130 at the same junction.
    point(4866127186,coords[4866127186],"서부로2126번길 보행 연결점")
    connect(4866127187,4866127186,"일반길")

    # Hwasan-ro 163beon-gil. Follow the sidewalk southeast of the road
    # centreline to the driveway opening, not through the parking railings.
    # Kakao panoramas 1213470442, 1213702885, 1213702878, 1213702872, 1199673282.
    north = positions[4866127186]
    for node,east,northing,label in (
            (98295001,6.8,-4.6,"북문 앞 횡단보도"),
            (98295002,8.5,1.8,"화산로163번길 지관 방면 보도"),
            (98295003,73.6,56.9,"지관 진입로 보도 끝")):
        point(node,(north[0]+northing/111195,north[1]+east/88480),label)
    # Remove the old road-centre edge on upgrades.
    db.execute("DELETE FROM edges WHERE start_node=? AND end_node=?", (4866127186,4658644921))
    connect(4866127186,98295001,"일반길")
    # Seobu-ro 2126beon-gil: cross at the north gate, then stay on the
    # dormitory sidewalk to the paved entrance, not along the road centre.
    # Kakao 1213470442, 1213470449, 1213470461 and 1213470482.
    db.execute("DELETE FROM edges WHERE start_node=? AND end_node=?", (98295001,4658644921))
    connect(98295002,4658644920,"일반길")
    connect(98295001,98295002,"일반길")
    connect(98295002,98295003,"일반길")
    connect(98295003,4658644935,"일반길")

    # OSM 1054157130 and 471702070 meet outside the campus boundary.
    # The eastern lane is fenced off from the dorm drive (Kakao 1213707733).
    # Restore the actual street junction, not a shortcut across that fence.
    point(3954415735,coords[3954415735],"서부로2126번길 동쪽 교차로")
    point(4658644947,coords[4658644947],"지관 동쪽 외부 골목 굽이")
    connect(4712895286,3954415735,"일반길")
    connect(3954415735,4658644947,"일반길")
    connect(4658644947,4658644946,"일반길")

    # Split parent paths first. A child split may already exist on reinstallation.
    branches = {link:98000000000+pk for pk,_,_,_,link in DOORS if isinstance(link,tuple)}
    # 기존 연결 여부 확인
    def linked(a,b):
        if db.execute("SELECT 1 FROM edges WHERE start_node=? AND end_node=?", (a,b)).fetchone():
            return True
        if (a,b) in branches:
            mid = branches[a,b]
            return linked(a,mid) and linked(mid,b)
        return False

    for pk,no,node,name,link in sorted(DOORS):
        point(node, coords[node], name)
        if isinstance(link,tuple):
            a,b = link
            junction = 98000000000+pk
            point(junction,projection(positions[a],positions[b],positions[node]),"출입구 앞 보행로")
            original = db.execute("SELECT id,route_type FROM edges WHERE start_node=? AND end_node=?",link).fetchone()
            if original:
                db.execute("UPDATE edges SET end_node=?,distance=? WHERE id=?",
                           (junction,round(distance(positions[a],positions[junction]),3),original[0]))
                connect(junction,b,original[1])
            elif not linked(a,b):
                raise ValueError(f"Missing reviewed footway {a} {b}")
            link = junction
        if link:
            if distance(positions[node],positions[link])>38:
                raise ValueError("Approach outside reviewed area")
            connect(link,node,"일반길")
        if not db.execute("SELECT 1 FROM edges WHERE start_node=? OR end_node=?",(node,node)).fetchone():
            raise ValueError("Disconnected entrance")
        evidence = (f"{no}동 1층 안내도 및 https://www.openstreetmap.org/node/{node}"
                    if node not in WALLS else f"{no}동 1층 피난도상 문 위치를 OSM 외벽에 비례 투영한 추정점")
        if node in ROADVIEWS:
            evidence = f"외부 문 위치 확인 · 연결 층과 개방 여부 미확인 · https://www.openstreetmap.org/node/{node} · {ROADVIEWS[node]}"
        if node in {98104003,98132003}:
            evidence = f"{no}동 1층 사용자 요청으로 위치 채택 · 피난도와 OSM 외벽 비례 배치 · 현장 미측량"
        elif node in USER_CONFIRMED:
            evidence = f"{no}동 1층 출입구 사용자 확인 · 좌표는 피난도와 OSM 외벽 비례 투영"
        if node == 14008519099:
            evidence += " · 서부로2126번길 남서쪽 포장로 및 현관 · 카카오 로드뷰 1213470482"
        if node in {14002090608,14008519097}:
            evidence += " · 과거 거리뷰 기준(신관 A동 2010년, 인관 2021년) · 현장 재확인 필요"
        if link:
            evidence += " · 보행로에서 문까지 직선 근사"
        group = SCHEDULES.get(pk)
        if group:
            evidence += f" · 자연과학대학 출입문 이용 안내 {group}"
        key = {"A":"indoor_opening_hours","B":"indoor_b_hours"}.get(group)
        db.execute("""INSERT INTO building_entrances(id,building_id,node_id,floor,name,access_status,schedule_key,evidence)
            VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(building_id,node_id) DO UPDATE SET
            floor=excluded.floor, name=excluded.name, access_status=excluded.access_status,
            schedule_key=excluded.schedule_key, evidence=excluded.evidence
            WHERE building_entrances.access_status!='closed'""",
            (pk,buildings[no],node,None if node in ROADVIEWS else "1F",name,"scheduled" if key else "public",key,evidence))
