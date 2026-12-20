"""Build approximate display coordinates. Requires Shapely only when recalibrating.
Run after rebuilding the plan graph. Never use these pixels for distances or GPS.
"""
import json
import math
from pathlib import Path
import sqlite3

from shapely.geometry import Point, Polygon
from shapely.ops import nearest_points, unary_union

ROOT = Path(__file__).resolve().parent
# Local axes follow the campus blocks (8 degrees clockwise from east).
# For each wing: footprint, sign bounds after stacking, local metre bounds.
# Engineering wings share outlines but occupy different arms of the U.
FRAMES = {
    15: (70081309,(130,-1199,461,-96),(247,-555,287,-422)),
    16: (70081317,(-544,102,-112,1229),(159,-498,176,-446)),
    48: (70081312,(91,123,1219,480),(475,-486,547,-463)),
    18: (70081312,(108,127,468,1294),(550,-538,575,-462)),
    19: (70081312,(123,167,1269,389),(461,-559,565,-542)),
    20: (70081313,(115,145,1240,1179),(460,-701,582,-592)),
    21: (70081313,(115,146,1244,1180),(460,-701,582,-592)),
    22: (70081313,(115,151,1245,1185),(460,-701,582,-592)),
    23: (3571071,(50,80,1235,765),(310,-588,406,-530)),
    24: (70081318,(70,75,1225,575),(266,-651,427,-579)),
    25: (472015773,(157,29,1371,848),(573,-278,642,-238)),
    26: (6946333,(108,139,1324,836),(634,-306,702,-267)),
    27: (3571072,(110,212,1254,805),(311,-519,419,-450)),
    28: (70081293,(140,145,1233,720),(224,-675,327,-626)),
    32: (264873838,(87,114,1071,1289),(356,-738,428,-645)),
    87: (1537109902,(-592,107,-169,1205),(605,-672,651,-546)),
    88: (1537109902,(-592,107,-169,1205),(605,-672,651,-546)),
}


# 기준점에 따라 도면 좌표 회전
def rotate(x,y,angle):
    a = math.radians(angle)
    return x*math.cos(a)-y*math.sin(a), x*math.sin(a)+y*math.cos(a)


# 도면 점을 지도 좌표로 변환
def project(owner,plan,x,y):
    frame = plan.get("frame",{})
    w,h = plan.get("size",(0,0))
    u,v = rotate(x-w/2,y-h/2,frame.get("level",0))
    x = (u+w/2)*frame.get("scale",1)+frame.get("dx",0)
    y = (v+h/2)*frame.get("scale",1)+frame.get("dy",0)
    x,y = rotate(x,y,90 if owner in (87,88) else frame.get("turn",0))
    _, (x0,y0,x1,y1), (west,north,east,south) = FRAMES[owner]
    u = west+(east-west)*(x-x0)/(x1-x0)
    v = north+(south-north)*(y-y0)/(y1-y0)
    x,y = rotate(u,v,8)
    return Point(x,-y)


# 실내 경로 표시용 좌표 데이터 생성
def generate(db):
    data = dict(db.execute("SELECT key,value FROM dataset"))
    graph = json.loads(data["indoor_plan_graph"])
    shapes = {}
    for feature in json.loads(data["footprints"]):
        key = int(feature["osm_way_id"] or 0)
        if key in {row[0] for row in FRAMES.values()}:
            shapes[key] = unary_union([Polygon([((lon-126.97)*88480,(lat-37.29)*111195)
                                      for lon,lat in ring]).buffer(0) for ring in feature["rings_lonlat"]]).buffer(-1)
    src = (ROOT.parent/"campus_map/visitor-floor-plans.js").read_text("utf8")
    plans = {}
    for key,plan in json.loads(src.split("=",1)[1].strip().rstrip(";")).items():
        building,floor,_ = key.split("/")
        plans[int(building),floor] = plan
        for wing,panel in plan.get("centres",{}).items():
            plans[87 if wing=="37" else 88,floor] = panel
    result = {}
    for node,(owner,floor,x,y,_) in graph["points"].items():
        point = project(owner,plans[owner,floor],x,y)
        area = shapes[FRAMES[owner][0]]
        if not area.covers(point):
            point = nearest_points(area,point)[0]
        result[node] = [round(37.29+point.y/111195,8),round(126.97+point.x/88480,8)]
    # A shared stairwell has one map position even if the scanned plans drift.
    stacks = {}
    for a,b,_,kind,*_ in graph["edges"]:
        if kind != "stairs":
            continue
        group = stacks.get(str(a),{str(a)}) | stacks.get(str(b),{str(b)})
        for node in group:
            stacks[node] = group
    for group in {tuple(sorted(nodes)) for nodes in stacks.values()}:
        fixed = [int(n) for n in group if n not in result]
        if fixed:
            position = list(db.execute("SELECT latitude,longitude FROM nodes WHERE id=?", (fixed[0],)).fetchone())
        else:
            position = [round(sum(result[n][i] for n in group)/len(group),8) for i in (0,1)]
        for node in group:
            if node in result:
                result[node] = position
    return result


if __name__ == "__main__":
    with sqlite3.connect((ROOT/"skku_map.sqlite3").as_uri()+"?mode=ro",uri=True) as db:
        points = generate(db)
    (ROOT/"indoor_display.json").write_text("{\n"+",\n".join(
        f'  "{node}": {coords}' for node,coords in points.items())+"\n}\n","utf8")
    print(len(points))
