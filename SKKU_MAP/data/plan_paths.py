"""Plan-space graph. Coordinates refer to the published schematic before display rotation.

Only join stair landings with the same key on consecutive surveyed storeys.
The diagrams have different scales. Weights are for ranking, never GPS or
measured walking distances. Only join it to street routing at checked doors.
"""
from collections import defaultdict
import json
import math
from pathlib import Path

if __package__:
    from .science_paths import SOURCE, project
else:
    from science_paths import SOURCE, project

KEY = "indoor_plan_graph"
# Each line is a continuous corridor. Disconnected halls are intentional.
# Stair indices refer to the vertices of the primary line unless specified.
AXES = {
    "03": {
        1: [[(166,254),(166,183),(227,183),(227,148),(315,148),(370,148),(370,123)],
            [(315,148),(315,265),(353,265)],[(587,128),(587,169),(608,169)],
            [(787,133),(807,133),(807,173),(905,173)]],
        2: [[(176,175),(352,175),(352,145),(381,145),(581,145)],
            [(818,143),(941,143),(941,191),(998,191)],[(972,347),(972,373),(947,388)]],
        3: [[(327,172),(361,172),(602,172),(1024,172),(1037,172),(1037,192),(1056,192)],
            [(1024,172),(1024,443),(1013,443)]]},
    "04": {
        -1:[[(279,326),(502,326),(585,326),(585,447)],[(502,238),(502,326),(502,445)]],
        1:[[(268,296),(488,296),(538,296),(583,296),(1188,296)],
           [(583,296),(583,166)],[(538,296),(538,471)]],
        2:[[(258,282),(478,282),(1185,282)],[(478,282),(478,220)]]},
    "48": {
        -1:[[(117,390),(493,390),(493,206),(601,206),(601,163)],
            [(777,221),(776,386),(768,461)],[(776,386),(1011,388),(1155,388)],
            [(1011,388),(1011,419),(943,510),(911,510)]],
        1:[[(493,287),(621,287),(746,287)],[(621,287),(621,73)],
           [(504,492),(612,492),(752,492)]],
        2:[[(279,375),(384,375),(384,246),(467,246),(562,246),(562,222)],
           [(374,198),(374,246),(384,246)],[(384,375),(384,440)],
           [(1165,399),(828,399),(771,296),(771,277),(771,247),(842,247),(894,203),(894,181)],
           [(710,288),(710,277),(771,277),(771,234)]],
        3:[[(378,102),(378,237),(378,504)],[(378,237),(475,237),(543,237),(553,250),(734,250),(784,250),(869,250)],
           [(869,118),(869,250),(869,501)],[(784,250),(784,216)]],
        4:[[(390,139),(390,276),(390,494)],[(390,276),(494,276),(584,276),(584,234)],
           [(885,145),(885,286),(885,500)],[(885,286),(790,286),(790,255)]],
        5:[[(424,527),(416,472),(420,417),(429,379),(471,316),(552,316),(552,236)],
           [(816,534),(823,479),(822,427),(795,357),(797,283)]]},
    "31": {-1:[[(277,527),(277,601),(430,601)],[(1156,229),(1156,325)]]},
    "32": {-1:[[(155,460),(405,460)]]},
    "51": {-1:[[(173,542),(245,542)]]},
}
# Stair frontages on signs. Each tuple is (line, vertex), in core order.
CORES = {
    "03":{1:[(0,-1),(2,0),(3,-1)],2:[(0,3),(0,-1),(1,1),(2,-1)],
          3:[(0,1),(0,2),(0,-1),(1,-1)]},
    "04":{-1:[(1,0)],1:[(0,1)],2:[(1,-1)]},
    "48":{-1:[(0,2),(1,0),(1,-1)],1:[(0,0),(0,-1),(2,-1)],
          2:[(0,3),(3,4),(4,0)],3:[(1,1),(1,4)],4:[(1,1),(3,-1)],5:[(0,4),(1,-1)]},

}
# Engineering 2 evacuation signs, by floor: west, east, top, bottom, west return.
# 22's north end transformed onto 23's grid using the joint sign projection.
NORTH_JOIN = {2:1061,3:1048,4:1054,5:1077}
COURT = [(169,1103,170,965,423),(129,1133,236,1107,508),(155,1136,175,1013,449),
         (211,1190,212,1047,468),(139,1114,158,985,424)]
# Industry cooperation center: bends, bottom stair and separated 1F south hall.
INDUSTRY = [
    [[(119,218),(637,218),(690,218),(690,312),(874,312),(874,405),(874,766)],
     [(1001,979),(874,979),(874,1028),(874,1118),(722,1118)]],
    [[(119,235),(642,235),(764,235),(764,318),(876,318),(876,402),(876,1032),(876,1126),(552,1126)]],
    [[(77,214),(622,210),(685,210),(685,278),(870,316),(870,408),(870,1035),(870,1127),(529,1127)]],
    [[(116,225),(650,225),(710,225),(710,293),(892,293),(892,400),(892,1024),(892,1118),(563,1118)]],
    [[(80,213),(582,213),(644,213),(644,282),(817,282),(817,393),(817,997),(817,1080),(503,1080)]],
    [[(126,222),(660,222),(731,222),(731,295),(920,295),(920,417),(920,1054),(920,1149),(579,1149)]],
    [[(53,196),(592,196),(665,196),(665,268),(855,268),(855,382),(855,1018),(855,1115),(515,1115)]]]


# 도면별 이동 기준축 결정
def axes(wing, level, plan):
    if wing in ("36","37"):
        return [[tuple(xy) for xy in path] for path in plan["centerlines"]], plan["stairs"]
    if wing in AXES:
        return AXES[wing][level], CORES.get(wing,{}).get(level,[])
    if wing=="85":
        return INDUSTRY[level-1], [(0,0),(0,5),(1,2) if level==1 else (0,6)]
    if wing in ("21","22","23"):
        lines = [[tuple(map(round,p)) for p in line] for line in plan["centerlines"]]
        if wing=="21" and level==1:
            lines[1].insert(1,lines[0][0])
        if wing=="23" and level>=2:
            lines[0].insert(-1,(NORTH_JOIN[level],lines[0][-1][1]))
        if wing=="23" and level==3:
            lines[0].insert(-2,(992,233))
        if wing=="23" and level==1:
            lines[0].insert(1,(249,178))
            lines[1][0]=(249,178)
        return lines, {"21":[(0,0)],"22":[(0,-2)],"23":[(0,0),(0,-1)]}[wing]
    if wing in ("25","26","27"):
        x,u,y,v,h=COURT[level-1]
        if wing=="25":
            return [[(round(min(a for a,b in plan["corridors"][0])),v),
                     ([530,490,522,575,515][level-1],v),(u-140,v),(u-100,v)]],[(0,1)]
        if wing=="26":
            return [[(u,y),(u,y+54),(u,v-54),(u,v)]],[(0,1),(0,2)]
        return [[(x,h),(x,y),(x+255,y),(u-100,y)]],[(0,0),(0,2)]
    if wing in ("33","40"):
        # Identical parameterisation to photo_floor_review/science_stack.py.
        x,y,a,d,r=(130,566,-.52,.026,2240) if wing=="33" else (86,660,-.07,-.0295,-2080)
        return [[(round(1400-x-r*(math.sin(a+d*i)-math.sin(a)),2),
                  round(910-y-r*(math.cos(a)-math.cos(a+d*i)),2))
                 for i in [0.5,*range(1,20),19.5]]],[(0,0),(0,-1)]
    raise ValueError(wing)

# 층별 복도·계단과 건물 간 연결 등록
def install(db, ids):
    plans=json.loads(SOURCE.read_text("utf8").split("=",1)[1].strip().rstrip(";"))
    science=json.loads(db.execute("SELECT value FROM dataset WHERE key='science_floors'").fetchone()[0])
    by_id={value:key for key,value in ids.items()}
    points,rooms,centers,edges={},{},{},[]
    levels={}
    cores=defaultdict(dict)

    # 비용과 종류를 포함한 실내 간선 추가
    def add(a,b,cost,kind,title):
        # 간선 끝점의 도면 위치 확인
        def location(n):
            return (points.get(n) or science["points"][str(n)])[:2]
        u,f=location(a)
        v,g=location(b)
        assert a!=b and cost>0
        edges.append([a,b,round(cost,4),kind,title,u,f,v,g,"open","indoor_opening_hours"])

    for key,original in list(plans.items()):
        if "centres" in original:
            for number,panel in original["centres"].items():
                plans[str(ids[number])+"/"+key.split("/",1)[1]]=panel
    for key,plan in plans.items():
        owner,floor,_=key.split("/")
        owner=int(owner)
        wing=by_id[owner]
        if f"{owner}/{floor}" in science["centers"]:
            continue
        level=-int(floor[1:]) if floor.startswith("B") else int(floor[:-1])
        label=f"{wing}동 "+(f"지하 {-level}층" if level<0 else f"{level}층")
        lines,stairs=axes(wing,level,plan)
        landings=[lines[i][j] for i,j in stairs]
        # A floor-only request starts halfway along its primary corridor.
        line=list(lines[0])
        remaining=sum(math.dist(a,b) for a,b in zip(line,line[1:]))/2
        for index,(a,b) in enumerate(zip(line,line[1:])):
            length=math.dist(a,b)
            if remaining<=length:
                middle=tuple(round(x+(y-x)*remaining/length,3) for x,y in zip(a,b))
                if middle not in (a,b):
                    line.insert(index+1,middle)
                break
            remaining-=length
        lines=[line,*lines[1:]]
        vertices={}
        pairs=[]
        for line in lines:
            for xy in line:
                if xy not in vertices:
                    n=-98000000-len(points)
                    points[n]=[owner,floor,*xy,label+" 복도"]
                    vertices[xy]=n
            for x,y in zip(line,line[1:]):
                a,b=vertices[x],vertices[y]
                add(a,b,math.dist(x,y)*.08,"corridor",label+" 복도")
                pairs.append((a,b))
        for index,xy in enumerate(landings):
            n=vertices[xy]
            cores[wing,index][level]=n
            nearby=[r for r in plan["features"] if r["kind"]=="room" and not r.get("uncertain")]
            landmark=min(nearby,key=lambda r:math.dist(r["point"],xy),default=None)
            sign = landmark["id"]+"호 인근 " if landmark and math.dist(landmark["point"],xy)<150 else ""
            points[n][4]=label+" "+sign+"계단 앞"
        levels[wing,level]=vertices
        centers[f"{owner}/{floor}"]=vertices[middle]
        for item in plan["features"]:
            if item["kind"]!="room" or item.get("uncertain"):
                continue
            (gap,t,xy),a,b=min((project(item["point"],points[a][2:4],points[b][2:4]),a,b) for a,b in pairs)
            if gap>215 and item["id"] not in {"480102","480104"}:
                continue
            for number in [item["id"],*item.get("aliases",[])]:
                rooms[number.upper()]=[a,b,t,xy,item["id"]]

    for (wing,index),landings in cores.items():
        for f,a in landings.items():
            g=1 if f==-1 else f+1
            if g in landings:
                add(a,landings[g],10,"stairs",f"{wing}동 층간 계단")
    for wing,xy,target in [("31",(277,527),(280,550)),("31",(1156,229),(1170,180)),
                           ("32",(155,460),(155,460)),("51",(173,542),(272,565))]:
        landing=next(int(n) for n,p in science["points"].items()
                     if p[:4]==[ids[wing],"1F",*target])
        add(levels[wing,-1][xy],landing,10,"stairs",wing+"동 지하 연결 계단")

    # 동과 층 사이에 통로 간선 추가
    def link(w,f,x,v,g,y,cost=4,bridge=False):
        a,b=(min(levels[wing,k].items(),key=lambda z:math.dist(z[0],p))[1]
             for wing,k,p in [(w,f,x),(v,g,y)])
        add(a,b,cost,"bridge" if bridge else "corridor",
            "제1·2공학관 구름다리" if bridge else f"{w}·{v}동 연결 통로")

    for level in range(1,6):
        _,u,y,v,_=COURT[level-1]
        link("25",level,(u-100,v),"26",level,(u,v),8)
        link("26",level,(u,y),"27",level,(u-100,y),8)
        if level>=2:
            link("21",level,(1200,180),"22",level,(150,1080))
            link("22",level,(268,60),"23",level,(NORTH_JOIN[level],210))
    link("23",3,(992,233),"25",2,(991,1107),35,True)
    # The lower two signs show two passages. The upper floors share one.
    # Basement vehicle lanes are not a pedestrian connection.
    for level in (1,2,7,8):
        y=255 if level<=2 else 343
        link("36",level,(650,y),"37",level,(650,y),1)
        if level<=2:
            link("36",level,(638,380),"37",level,(670,387),3)
    for level in range(1,7):
        link("33",level,(1257,351) if level==1 else (1167,399),"40",level,(283,609))
    db.execute("INSERT OR REPLACE INTO dataset VALUES (?,?)",
               (KEY,json.dumps(dict(points=points,rooms=rooms,centers=centers,edges=edges),ensure_ascii=False)))
