"use strict";

const FloorPlan = (() => {
  const ns = "http://www.w3.org/2000/svg";
  const verticalScale = 1013 / 1350;
  const colors = {entry: "#006765", stairs: "#45556f"};
  // 좌표열을 SVG 점 형식으로 변환
  const points = coordinates => coordinates.map(pair => pair.join(",")).join(" ");
  // SVG 요소와 속성 생성
  const svgElement = (name, attrs = {}, label) => {
    const node = document.createElementNS(ns, name);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (label) node.textContent = label;
    return node;
  };
  // 다각형 요소 생성
  const polygon = (coordinates, fill, stroke, width, extra = {}) => svgElement("polygon", {
    points: points(coordinates), fill, stroke, "stroke-width": width, "stroke-linejoin": "round", ...extra
  });

  // 점들을 감싸는 최소 영역 계산
  function bounds({crop, vector}) {
    const outlineX = vector.outline.map(([x]) => x);
    const outlineY = vector.outline.map(([, y]) => y);
    const left = Math.min(crop[0], ...outlineX) - 8;
    const top = Math.min(crop[1], ...outlineY) - 8;
    const right = Math.max(crop[2], ...outlineX) + 8;
    const bottom = Math.max(crop[3], ...outlineY) + 8;
    return [left, top * verticalScale, right - left, (bottom - top) * verticalScale];
  }

  // Both wings use the same sign coordinates, even when only one is visible.
  // E센터와 CNS센터의 개별·통합 도면 선택
  function centrePlan(building, floor, photo, both=false) {
    const pair=window.visitorFloorPlans?.[[87,floor,photo].join("/")]?.centres;
    if (!pair || ![87,88].includes(building)) return null;
    const ids=both ? [88,87] : [building];
    const lo=ids.includes(88)? 36 : 620, hi=ids.includes(87)? 1250 : 715;

    const frame={width:hi-lo,height:540,dx:-lo,dy:-100,turn:90,scale:1,links:[]};
    const plan={frame,size:[1280,640],outline:[],features:[],centerlines:[],corridors:[],
      wallLines:[],openings:[],cores:[],tags:[],partitions:[],exterior:[],centre:true,portals:[]};
    for(const owner of ids) {
      const wing=owner===88?"36":"37", panel=pair[wing];
      for(const field of ["outline","centerlines","cores","wallLines","openings"]) plan[field].push(...panel[field]);
      plan.features.push(...panel.features.map(item=>({...item,owner,wing,level:floor})));
      plan.tags.push([owner===88?255:952,139,owner===88?"E센터 36동":"CNS센터 37동"]);
    }
    if (!floor.startsWith("B")) {
      plan.portals=["1F","2F"].includes(floor)?[[650,255],[650,385]]:[[650,343]];
    }
    return {building,floor,photo,schematic:plan,features:plan.features,
      // 통합 도면의 경로 좌표 유지
      gridRoutes:ids.map(id=>({layout:{floor,building:id},move:xy=>xy}))};
  }

  // 건물과 층 및 사진에 맞는 도면 결정
  function resolve(building, floor, photo, visitor = false) {
    if (visitor && (building===87 || building===88)) {
      const plan=centrePlan(building,floor,photo);
      if (plan) return plan;
    }
    const key = [building, floor, photo].join("/");
    const authored = window.campusPlans.layouts.find(item =>
      item.building === building && item.floor === floor && item.photo === photo);
    const trace = window.vectorTraces?.[photo];
    const features = window.roomEvidence?.[key] || [];
    const layout = authored || (trace ? {building, floor, photo, trace, features} : null);
    if (!layout) return null;
    const reviewed = window.reviewedFloorGeometry?.[photo];
    const reviewedFeatures = reviewed?.features[building] || [];
    const withAreas = [
      ...layout.features.filter(item => !reviewedFeatures.some(feature => feature.id === item.id)),
      ...reviewedFeatures,
    ];
    const legacyProjection = window.planProjection?.[authored ? key : photo];
    const verified = window.entranceEvidence?.[photo]?.[building];
    const annotated = withAreas.map(item => verified?.[item.id]
      ? {...item, entranceEvidence: verified[item.id]} : item);
    let schematic = visitor && window.visitorFloorPlans?.[key];
    if (building===27 && schematic?.frame) {
      // Reverse the library sign's small camera roll, retaining its curved facade.
      const [a,b]=schematic.matrix;
      schematic={...schematic,frame:{...schematic.frame,level:-Math.atan2(b,a)*180/Math.PI}};
    }
    const projection = window.planProjection?.[key] || window.planProjection?.[photo];
    if (!schematic || !projection) return {...layout, features: annotated, projection: legacyProjection, reviewed};

    if (schematic.surveyed) {
      // 도면 경로에 사용할 점 선택
      const routePoint = schematic.routePoints && (xy => schematic.routePoints[xy.join(",")]);
      return {...layout, schematic, projection, routePoint,
        features: [...schematic.features, ...schematic.surveyed]};
    }
    if (schematic.stack) return {...layout,schematic,projection,features:schematic.features};
    const improvements = new Map(schematic.features.map(feature => [feature.id, feature]));
    const otherFeatures = annotated.filter(item => !improvements.has(item.id) && item.kind !== "corridor" &&
      !(item.id==="21314" && improvements.has("21314A") && improvements.has("21314B"))).map(item => ({
      ...item, point: schematicPoint(schematic, project(item.point, projection.matrix)),
      shape: item.kind === "room" ? null : schematic.service_shapes?.[item.id] ?? item.shape?.map(pair => schematicPoint(schematic, project(pair, projection.matrix)))
    }));
    if (floor==="1F" && schematic.interior && (building===15 || building===27)) {
      const entries = building===15
        ? [[1,"학생회관 남쪽 출입구"],[0,"학생회관 남측 안쪽 문"],[12,"학생회관 중앙 출입구"],[26,"학생회관 북쪽 출입구"]]
        : [[1,"삼성학술정보관 북쪽 출입구"],[4,"삼성학술정보관 남쪽 출입구"]];
      entries.forEach(([index,name],i)=>{
        const [a,b]=schematic.interior.doors[index];
        const id="entry-"+(i+1);
        const item=otherFeatures.find(f=>f.id===id) || {id,kind:"entry"};
        Object.assign(item,{name,point:[(a[0]+b[0])/2,(a[1]+b[1])/2],shape:null,entranceEvidence:"피난계획도"});
        if (!otherFeatures.includes(item)) otherFeatures.push(item);
      });
    }
    const full = {...layout, schematic, projection, features: [...schematic.features, ...otherFeatures]};
    if (!schematic.single) return full;
    const [left,top,right,bottom] = schematic.single.bounds;
    // 지정한 점의 내부 포함 여부 검사
    const inside = ({point:[x,y]}) => x>=left && x<=right && y>=top && y<=bottom;
    const wingFeatures = full.features.filter(inside);
    return {...full, full, features:wingFeatures, schematic:{...schematic, ...schematic.single,
      features:schematic.features.filter(inside), partitions:[]}};
  }

  // 도면 크기 확인
  function size(layout) {
    if (layout.schematic) return layout.schematic.size;
    if (layout.projection) return layout.projection.size;
    return layout.trace ? layout.trace.size : bounds(layout).slice(2);
  }

  // 변환 행렬로 좌표 투영
  function project([x, y], matrix) {
    const [a, b, c, d, e, f, g, h, i] = matrix;
    const w = g * x + h * y + i;
    return [(a * x + b * y + c) / w, (d * x + e * y + f) / w];
  }

  // 점 위치를 비율로 변환
  function toFraction(layout, point) {
    if (layout.projection) {
      const [x, y] = project(point, layout.projection.matrix), [width, height] = size(layout);
      return [x / width, y / height];
    }
    const [left, top, width, height] = photoRegion(layout);
    return [(point[0] - left) / width, (point[1] - top) / height];
  }

  // 비율에서 실제 도면 위치 복원
  function fromFraction(layout, [x, y]) {
    if (layout.projection) {
      const [width, height] = size(layout);
      return project([x * width, y * height], layout.projection.inverse);
    }
    const [left, top, width, height] = photoRegion(layout);
    return [left + x * width, top + y * height];
  }

  // 도면 좌표계와 표시 영역 구성
  function stage(layout, legacyView, legacyScale) {
    // 기존 도면의 좌표 유지
    if (!layout.projection) return {view: legacyView, yScale: legacyScale, unit: 1, point: pair => pair};
    return {view: [0, 0, ...size(layout)], yScale: 1, unit: 1.5,
      // 보정 행렬로 점 위치 변환
      point: pair => project(pair, layout.projection.matrix)};
  }

  // 사용할 도면의 우선순위 산정
  function preference(item) {
    if (item.schematic) {
      return (item.schematic.outline.length ? -3 : -1) - Math.min(.95, item.schematic.features.length / 120);
    }
    if (item.vector) return 0;
    if (item.reviewed?.outline.length) return .25;
    return 1 + Number(item.trace.style === "directory") + Number(item.trace.limited) * 2 -
      Math.min(.9, item.features.length / 60);
  }

  // 호실 명칭과 글자 위치 구성
  function label(item, compact, yScale = verticalScale, unit = 1, fitWidth = Infinity) {
    const [x, y] = item.point;
    const fontSize = item.label ? Math.min(item.directory ? 25 : 18, item.label[2] / 1.32) : (compact ? 8.5 : 12) * unit;
    const fit = fitWidth < item.name.length * fontSize * .59
      ? {textLength: fitWidth, lengthAdjust: "spacingAndGlyphs"} : {};
    return svgElement("text", {x, y, fill: "#172c25",
      transform: item.angle || item.vertical ? `rotate(${item.angle || -90} ${x} ${y})` : `translate(0 ${y}) scale(1 ${1 / yScale}) translate(0 ${-y})`,
      "font-family": "system-ui, sans-serif", "font-size": fontSize, "font-weight": 700, ...fit,
      "data-font-size": fontSize, ...(item.label ? {"data-fitted": "true"} : {}), ...(Number.isFinite(fitWidth) ? {"data-label-width": fitWidth} : {}),
      stroke: "#fbfcfc", "stroke-width": item.label ? fontSize * .09 : 1.5 * unit, "stroke-linejoin": "round", "paint-order": "stroke",
      class: compact ? "room-number compact-number" : "room-number",
      "dominant-baseline": "central", "text-anchor": "middle", "pointer-events": "none"},
    item.name);
  }

  // 호실 표시용 좌표계 결정
  function roomStage(layout) {
    // 잘라낸 도면의 좌표 유지
    if (layout.schematic?.crop) return {view:layout.schematic.crop, yScale:1, unit:1.5, point:pair=>pair};
    // 전체 도식의 좌표 유지
    if (layout.schematic) return {view: [0, 0, ...(layout.schematic.view_size || size(layout))], yScale: 1, unit: 1.5, point: pair => pair};
    const [left, top, width, height] = photoRegion(layout);
    const [svgWidth, svgHeight] = size(layout);
    const legacyScale = svgHeight * width / (svgWidth * height);
    return stage(layout, [left, top * legacyScale, width, height * legacyScale], legacyScale);
  }

  // Use the middle wing's calibrated coordinates for all three crops of the same photograph.
  // 연결되는 여러 동의 도면을 공통 좌표에 배치
  function linked(wings) {
    // Joint plans need the original shared perimeter and corridor geometry.
    wings = wings.map(w => w?.full || w);
    if (wings.length !== 3 || !wings[1] || wings.some(w => !w?.schematic || w.photo !== wings[1].photo ||
        w.floor !== wings[1].floor || w.schematic.bend)) return null;
    const base = wings[1], first = base.building === 18;
    const outline = [], corridors = [], centerlines = [], exterior = [], features = [];
    const tags = [], rests = [], openings = [], wallLines = [];
    // 기준 도면에 점 투영
    const projectBase = xy => schematicPoint(base.schematic, project(xy, base.projection.matrix));
    const transforms = wings.map(w => {
      const [a,b,c,d,e,f] = w.schematic.matrix;
      return ([x,y]) => {
        const u=x-e, v=y-f, det=a*d-b*c;
        return projectBase(project([(d*u-c*v)/det,(a*v-b*u)/det], w.projection.inverse));
      };
    });
    if (first) {
      // Inverse photo projection reintroduces camera skew. Use only its scale
      // and anchor, with axes parallel to the already rectified 22 wing.
      const middle = base.schematic.centerlines[0];
      const separate = base.floor === "1F";
      for (const i of [0,2]) {
        const wing=wings[i].schematic, projectWing=transforms[i];
        const [w,h]=wing.size, mid=[w/2,h/2];
        const sx=(projectWing([w,h/2])[0]-projectWing([0,h/2])[0])/w;
        const sy=(projectWing([w/2,h])[1]-projectWing([w/2,0])[1])/h;
        const outline=wing.outline.flat();
        const anchor=separate ? mid : i===0 ?
          [Math.max(...outline.map(p=>p[0])),wing.centerlines[0].at(-1)[1]] :
          [wing.centerlines[0].at(-1)[0],Math.max(...outline.map(p=>p[1]))];
        const target=separate ? projectWing(mid) : i===0 ?
          [Math.min(...base.schematic.outline.flat().map(p=>p[0])),middle[1][1]] :
          [middle[0][0],Math.min(...base.schematic.outline.flat().map(p=>p[1]))];
        // 기준점과 축척으로 동별 위치 보정
        transforms[i]=([x,y])=>[target[0]+sx*(x-anchor[0]),target[1]+sy*(y-anchor[1])];
      }
      transforms[1]=p=>p;
    } else {
      // The three Second Engineering panels already share the same full photo.
      // Match each wing at its own centre, without reintroducing relative roll.
      for (const i of [0,2]) {
        const original=transforms[i], [w,h]=wings[i].schematic.size;
        const x=w*.5, y=h*(i===0 ? .84 : .16), [u,v]=original([x,y]);
        const sx=(original([w,y])[0]-original([0,y])[0])/w;
        const sy=(original([x,h])[1]-original([x,0])[1])/h;
        // 다른 동의 기준 위치와 축척 적용
        transforms[i]=([a,b])=>[u+(a-x)*sx,v+(b-y)*sy];
      }
      transforms[1]=p=>p;
    }
    const boundaries = wings.map((w,i) => w.schematic.outline.map(line => line.map(transforms[i])));
    const coords = boundaries.flat(2);
    const xs = coords.map(p=>p[0]), ys = coords.map(p=>p[1]);
    const left = Math.min(...xs)-42, top = Math.min(...ys)-64;
    const width = Math.max(...xs)-left+44, bottom = Math.max(...ys)-top;
    // 통합 도면의 원점 이동
    const shift = ([x,y]) => [x-left,y-top];
    let height = bottom+62;
    for (const [i,w] of wings.entries()) {
      const wing = (first ? 21 : 25)+i;
      // 동별 변환을 통합 좌표에 적용
      const map = xy => shift(transforms[i](xy));
      for (const [a,b,k] of w.schematic.openings || []) openings.push([map(a),map(b),k]);
      for (const line of w.schematic.wallLines || []) wallLines.push(line.map(map));
      if (first || i === 1) outline.push(...boundaries[i].map(poly=>poly.map(shift)));
      for (const [key,target] of Object.entries({corridors,centerlines,exterior})) {
        for (const line of w.schematic[key]) target.push(line.map(map));
      }
      for (const f of w.features) {
        const move = map;
        const point = move(f.point);
        if (f.kind !== "room") {
          if (rests.some(t=>t.kind===f.kind && Math.hypot(t.x-point[0],t.y-point[1])<12)) continue;
          rests.push({kind:f.kind,x:point[0],y:point[1]});
        }
        const m={...f, owner:w.building, level:w.floor, wing, point, shape:f.shape?.map(move)};
        if (f.kind !== "room") {
          m.id=wing+"-"+f.id;
          m.name=wing+"동 "+f.name;
        }
        if (f.label) m.label=[...move(f.label),f.label[2]];
        features.push(m);
      }
      tags.push([i===1 ? width*.64 : width*.33, i===2 ? 38 : i===1 ? bottom*.55 : bottom+40, wing+"동"+(i===1?" →":"")]);
    }
    if (base.floor === (first ? "3F" : "2F")) {
      tags.push([width*.35,bottom*.53,first?"21동 ↔ 22동 ↔ 23동":"25동 ↔ 26동 ↔ 27동"],
        [width*.35,bottom*.53+64,first?"3층 연결 복도":"2층 연결 복도"],
        [width*.35,bottom*.53+128,"구름다리   23동 3층 ↔ 25동 2층"]);
    }
    // Normalize the shared courtyard, retaining the full width and height of the first floor.
    const fw=first?1910:1216, fh=first?1743:1160;
    const scale=Math.min(fw/width,fh/height);
    const frame={width:fw+48,height:fh+116,dx:24+(fw-width*scale)/2,dy:58+(fh-height*scale)/2,
      scale,turn:0,links:[]};
    const end = first ? 2 : 0;
    const bridgeSign = wings[end].schematic.frame?.links.find(link=>link[3].includes("구름다리"));
    if (bridgeSign) frame.links.push([...shift(transforms[end](bridgeSign)), ...bridgeSign.slice(2)]);
    const schematic={size:[width,height], frame, outline, corridors, centerlines, exterior, features,
      tags, openings, wallLines, matrix:base.schematic.matrix, bend:null};
    // Legacy routes use raw photo pixels. Project each vertex into the nearest
    // rectified wing before applying exactly the same placement as its rooms.
    // 경로점을 통합 도면에 맞춰 변환
    const routePoint = xy => {
      if (!first) return shift(projectBase(xy));
      let best=Infinity, result;
      wings.forEach((w,i)=>{
        const pt=schematicPoint(w.schematic, project(xy,w.projection.matrix));
        const line=w.schematic.centerlines[0];
        for (let j=1;j<line.length;j++) {
          const [x,y]=line[j-1], dx=line[j][0]-x, dy=line[j][1]-y;
          const t=Math.max(0,Math.min(1,((pt[0]-x)*dx+(pt[1]-y)*dy)/(dx*dx+dy*dy || 1)));
          const distance=Math.hypot(pt[0]-x-t*dx,pt[1]-y-t*dy);
          if(distance<best){best=distance;result=shift(transforms[i](pt));}
        }
      });
      return result;
    };
    return {...base, schematic, features, wings, routePoint,
      // 동별 격자 경로를 통합 좌표로 이동
      gridRoutes:wings.map((layout,i)=>({layout,move:xy=>shift(transforms[i](xy))}))};
  }


  // Keep the published layout immutable when switching to the signs inside.
  // Place the stair landings on one axis. The two biotech wings already
  // share the same grid, including their diagonal corridor.
  // 과학관과 연결 건물들의 도면 결합
  function scienceNetwork(wings) {
    if (wings.some(w=>!w?.schematic?.surveyed)) return null;
    const offsets={23:[956,1540,31],24:[758,1130,32],28:[137,545,51],49:[0,0,61],30:[0,0,62]};
    const wide=wings.length===5;
    const size=wide?[2230,2280]:[1330,770];
    const [width,height]=size, features=[], routes=[];
    const frame={width:width+48,height:height+70,dx:24,dy:wide?35:-60,scale:1,turn:0,links:[]};
    const plan={size,frame,features,outline:[],corridors:[],centerlines:[],exterior:[],
      wallLines:[],openings:[],partitions:[],unlocated:{},joins:[],
      tags:[[228,540,"61동"],[1050,119,"62동"]]};
    for(const w of wings){
      // 건물별 오프셋 적용
      const [dx,dy,wing]=offsets[w.building], move=([x,y])=>[x+dx,y+dy];
      const s=w.schematic;
      routes.push({layout:w,move});
      Object.assign(plan.unlocated,s.unlocated);
      for(const key of ["outline","corridors","wallLines","partitions"]){
        for(const line of s[key]||[]) plan[key].push(line.map(move));
      }
      for(const [a,b,k] of s.openings) plan.openings.push([move(a),move(b),k]);
      for(const item of w.features){
        const f={...item,owner:w.building,wing,level:w.floor,
          point:move(item.point),shape:item.shape?.map(move)};
        if(item.label) f.label=[...move(item.label),item.label[2]];
        if(item.kind!=="room"){
          f.id=wing+"-"+item.id;
          if(item.kind!=="restroom") f.name=wing+"동 "+item.name;
        }
        features.push(f);
      }
    }
    if(wide){
      plan.tags.push([600,948,"51동"],[1140,1450,"32동"],[1440,1990,"31동"]);
      plan.joins.push([408,1015,1065],[913,1521,1576],[1236,1638,1695]);
    }
    return {schematic:plan, features, wings, routes, floor:wings[0].floor};
  }

  // 실내 보기용 180도 회전 도면 생성
  function indoorView(layout) {
    const plan = layout?.schematic;
    if (plan?.frame) return {...layout,indoor:true};
    if (!plan?.stack) return layout;
    const [width,height] = plan.size;
    // 한 점을 중심 대칭으로 변환
    const turn = ([x,y,...rest]) => [width-x,height-y,...rest];
    // 선의 모든 점 회전
    const line = points => points.map(turn);
    // 호실 도형과 표시점 함께 회전
    const feature = item => ({...item,point:turn(item.point),shape:line(item.shape),
      ...(item.label ? {label:turn(item.label)} : {})});
    const features = plan.features.map(feature);
    const link = plan.stack.link;
    const stack = {...plan.stack,core:plan.stack.core.map(feature),
      link:{...link,point:turn(link.point),left:!link.left}};
    return {...layout,features,gridTurn:turn,schematic:{...plan,stack,features,
      openings:(plan.openings || []).map(([a,b,k])=>[turn(a),turn(b),k]),
      wallLines:(plan.wallLines || []).map(line),outline:plan.outline.map(line),corridors:plan.corridors.map(line)}};
  }

  // The photo, hit targets, registered paths and interior details share this transform.
  // 표시 영역의 좌표 변환 계산
  function frameTransform(layout) {
    const f=layout?.schematic?.frame;
    if (!f) return "";
    const angle=layout.indoor ? (f.turn ? 0 : 180) : f.turn;
    const rotation=angle===90 ? `translate(${f.height} 0) rotate(90)` :
      angle===-90 ? `translate(0 ${f.width}) rotate(-90)` :
      angle===180 ? `translate(${f.width} ${f.height}) rotate(180)` : "";
    const [w,h]=layout.schematic.size;
    const level=f.level ? ` rotate(${f.level} ${w/2} ${h/2})` : "";
    return `${rotation} translate(${f.dx} ${f.dy}) scale(${f.scale})${level}`.trim();
  }

  // SVG에서 층별 도면 위치 보정
  function positionFloor(svg,layer,layout) {
    const frame=layout.schematic.frame;
    const angle=layout.indoor ? (frame.turn ? 0 : 180) : frame.turn;
    const {width,height,scale,dx,dy}=frame;
    svg.setAttribute("viewBox",Math.abs(angle)===90 ? `0 0 ${height} ${width}` : `0 0 ${width} ${height}`);
    layer.setAttribute("transform",frameTransform(layout));
    layer.setAttribute("data-frame",layout.indoor?"indoor":"map");
    // Flip upside-down baselines in place, including diagonal and narrow labels.
    for (const text of layer.querySelectorAll("text")) {
      const attr=text.getAttribute("transform")||"";
      const local=Number(attr.match(/rotate\(([-.\d]+)/)?.[1]||0);
      const a=((angle+local+540)%360)-180;
      if (a>89 || a< -90) {
        text.setAttribute("transform",attr+` rotate(180 ${text.getAttribute("x")} ${text.getAttribute("y")})`);
      }
    }
    for (const [x,y,side,name] of frame.links) {
      const flip=angle===180;
      const atTop=(side==="top")!==flip;
      const px=flip?width-dx-x*scale:dx+x*scale;
      const py=flip?height-dy-y*scale:dy+y*scale;
      const pair=frame.links.filter(l=>l[2]===side);
      const position=pair.length>1 ? (name===pair[0][3] ? width-450 : width-150) : px;
      const cx=Math.max(147,Math.min(width-147,flip && pair.length>1 ? width-position : position)),cy=atTop?28:height-28;
      const sign=svgElement("g",{"data-layer":"hall-link","aria-label":name+" 양방향 통로","pointer-events":"none"});
      // Keep the leader outside the numbered rooms on a horizontal wing.
      const elbow = atTop ? 52 : height-52;
      const leader = layout.full && width>height
        ? [[cx,cy],[cx,elbow],[px,elbow],[px,py]] : [[cx,cy],[px,py]];
      sign.append(svgElement("polyline",{points:points(leader),fill:"none",stroke:"#0a6971","stroke-dasharray":"5 5","stroke-width":2}));
      sign.append(svgElement("circle",{cx:px,cy:py,r:6,fill:"#0a6971",stroke:"white","stroke-width":2}));
      sign.append(svgElement("rect",{x:cx-140,y:cy-21,width:280,height:42,rx:10,fill:"#085664"}));
      sign.append(svgElement("text",{x:cx,y:cy,"font-size":23,"font-weight":700,"text-anchor":"middle",
        "dominant-baseline":"central",fill:"white"},"↔ "+name));
      svg.append(sign);
    }
  }


  // 실내 벽과 내부 구조 그리기
  function drawInterior(layer, detail) {
    const walls=svgElement("g", {"data-layer":"indoor-walls", "pointer-events":"none",
      fill:"none", stroke:"#344d56", "stroke-width":2.2, "stroke-linejoin":"round", "stroke-linecap":"round"});
    for (const line of detail.walls) walls.append(svgElement("polyline",{points:points(line)}));
    const doors=svgElement("g", {"data-layer":"doors", "pointer-events":"none", stroke:"#006765","stroke-linecap":"round"});
    for (const [[x,y],[u,v],kind] of detail.doors) {
      const half=Math.max(5,Math.hypot(u-x,v-y)/2);
      const angle=Math.atan2(v-y,u-x)*180/Math.PI;
      const mark=svgElement("g", {"data-door":kind,
        transform:`translate(${(x+u)/2} ${(y+v)/2}) rotate(${angle})`});
      mark.append(svgElement("title",{},kind==="revolving"?"회전문":kind==="pair"?"양문":"문 위치"));
      if (kind==="revolving") {
        mark.append(svgElement("circle",{r:half,fill:"#f5fffe","stroke-width":2.5}));
        mark.append(svgElement("path",{d:`M0 0V${-half}M0 0L${half*.866} ${half/2}M0 0L${-half*.866} ${half/2}`,
          "stroke-width":3,fill:"none"}));
      } else {
        // The arc is a plan symbol. Do not infer a walkable edge or a hinge side.
        const pair=kind==="pair";
        const span=pair ? half : 2*half;
        const depth=Math.min(15,span*.87);
        mark.append(svgElement("path",{d:`M${-half} 0H${half}`,stroke:"#f9fdfc","stroke-width":5}));
        for (const side of pair?[1,-1]:[1]) {
          const leaf=svgElement("g",{transform:`scale(${side} 1)`,fill:"none"});
          leaf.append(svgElement("path",{d:`M${-half} 0v${-depth}`, "stroke-width":2.45}));
          leaf.append(svgElement("path",{d:`M${-half} ${-depth}a${span} ${depth} 0 0 1 ${span} ${depth}`,
            "stroke-width":1.7,stroke:"#157c7a"}));
          mark.append(leaf);
        }
      }
      doors.append(mark);
    }
    layer.append(walls,doors);
  }

  // First-floor sign coordinates, keyed by building and outdoor routing node.
  // Keep original sign-space positions so all views share the route transform.
  const accessNodes = [
    [22, 4655225089, 984, 111, "27동 북동쪽 출입구", "개방 여부 현장 확인", false],
    [32, 4650892249, 806, 974, "산학협력센터 남서쪽 출입구", "개방 여부 현장 확인", false],
    [16, 98104003, 1194, 298, "복지회관 남쪽 출입구", "피난도 기준 · 현장 미측량", false],
    [24, 98132003, 1210, 170, "제2과학관 A 동쪽 출입구", "피난도 기준 · 현장 미측량 · 월~토 06~21시, 공휴일 제외", false],
    [15, 14002081091, 613, 167, "학생회관 중앙 출입구", "개방 여부 현장 확인", false],
    [15, 14002081097, 929, 318, "학생회관 북쪽 출입구", "개방 여부 현장 확인", false],
    [15, 14002081098, 164, 256, "학생회관 남쪽 출입구", "개방 여부 현장 확인", false],
    [16, 98104001, 538, 473, "복지회관 서쪽 출입구", "사용자 확인 · 개방 여부 현장 확인", false],
    [16, 98104002, 582, 156, "복지회관 동쪽 출입구", "사용자 확인 · 개방 여부 현장 확인", false],
    [18, 4658243999, 276, 71, "22동 1층 북쪽 출입구", "개방 여부 현장 확인", false],
    [18, 4658244003, 107, 1048, "22동 1층 남쪽 출입구", "개방 여부 현장 확인", false],
    [19, 4658243998, 251, 234, "23동 남쪽 출입구", "개방 여부 현장 확인", false],
    [19, 14002081100, 58, 177, "23동 서쪽 출입구", "개방 여부 현장 확인", false],
    [20, 4655224900, 401, 918, "25동 중정 쪽 출입구", "개방 여부 현장 확인", false],
    [21, 4658244020, 1023, 770, "26동 중정 서쪽 출입구", "개방 여부 현장 확인", false],
    [22, 4655224898, 411, 234, "27동 중정 남쪽 출입구", "개방 여부 현장 확인", false],
    [22, 4655224901, 147, 396, "27동 서쪽 출입구", "개방 여부 현장 확인", false],
    [23, 14002081063, 680, 705, "제1과학관 B 남쪽 출입구", "매일 06~24시", false],
    [23, 14002081064, 1210, 25, "제1과학관 동쪽 A 출입문", "월~토 06~21시, 공휴일 제외", false],
    [23, 14002081073, 280, 515, "제1과학관 서쪽 A 출입문", "월~토 06~21시, 공휴일 제외", false],
    [24, 837164120, 750, 120, "북서쪽 A 출입문", "월~토 06~21시, 공휴일 제외", false],
    [24, 14002081065, 850, 200, "남동쪽 A 출입문", "월~토 06~21시, 공휴일 제외", false],
    [24, 14002081071, 195, 405, "제2과학관 A 서쪽 출입구", "월~토 06~21시, 공휴일 제외", false],
    [24, 14002081072, 478, 515, "제2과학관 B 남쪽 출입구", "매일 06~24시", false],
    [25, 4661892481, 1122, 192, "화학관 동쪽 출입구", "개방 여부 현장 확인", false],
    [25, 14002033503, 211, 613, "화학관 서쪽 출입구", "개방 여부 현장 확인", false],
    [26, 14002033504, 1274, 169, "반도체관 북쪽 출입구", "개방 여부 현장 확인", false],
    [27, 14002081074, 623, 69, "삼성학술정보관 북쪽 출입구", "개방 여부 현장 확인", false],
    [27, 14002081075, 614, 660, "삼성학술정보관 남쪽 출입구", "개방 여부 현장 확인", false],
    [28, 14002081066, 1150, 170, "기초학문관 동쪽 A 출입문", "월~토 06~21시, 공휴일 제외", false],
    [28, 14002081069, 695, 660, "기초학문관 B 남쪽 출입구", "매일 06~24시", false],
    [28, 14002081070, 272, 465, "기초학문관 서쪽 A 출입문", "월~토 06~21시, 공휴일 제외", false],
    [30, 1076972648, 698, 452, "남동쪽 A 출입문", "월~토 06~21시, 공휴일 제외", false],
    [30, 14002081067, 1300, 250, "62동 A 동쪽 출입구", "월~토 06~21시, 공휴일 제외", false],
    [32, 14002081077, 1008, 973, "산학협력센터 남동쪽 출입구", "개방 여부 현장 확인", false],
    [32, 14002081078, 632, 508, "산학협력센터 중앙 출입구", "개방 여부 현장 확인", false],
    [32, 14008519096, 94, 128, "산학협력센터 서쪽 출입구", "개방 여부 현장 확인", false],
    [48, 98121001, 300, 411, "21동 남쪽 출입구", "사용자 확인 · 개방 여부 현장 확인", false],
    [48, 98121002, 302, 73, "21동 북쪽 출입구", "사용자 확인 · 개방 여부 현장 확인", false],
    [48, 98121003, 1180, 305, "21동 동쪽 출입구", "사용자 확인 · 개방 여부 현장 확인", false],
    [49, 1076972670, 588, 342, "북서쪽 A 출입문", "월~토 06~21시, 공휴일 제외", false],
    [49, 14002081068, 355, 730, "61동 B 남쪽 출입구", "매일 06~24시", false],
    [87, 14001993709, 918, 402, "CNS센터 서쪽 출입구", "개방 여부 현장 확인", false],
    [87, 14001993711, 1205, 341, "CNS센터 남쪽 출입구", "개방 여부 현장 확인", false],
    [88, 14001993710, 343, 468, "E센터 서쪽 출입구", "개방 여부 현장 확인", false]
  ];

  // 출입구와 통로 표시
  function drawAccess(layer, layout, select) {
    if (layout.floor !== "1F" || !layout.schematic || layout.schematic.directoryOnly) return;
    // 별도 회전 없는 경로의 좌표 유지
    const parts = layout.routes || layout.gridRoutes || [{layout,move:layout.gridTurn || (p=>p)}];
    for (const {layout:part,move} of parts) {
      for (const [owner,node,x,y,name,detail,estimated] of accessNodes) {
        if (owner !== part.building) continue;
        const [cx,cy] = move([x,y]);
        const item={id:"access-"+node,kind:"access",owner,name,note:detail+" · 노드 "+node,point:[cx,cy]};
        const mark=selectable(item,select);
        mark.setAttribute("data-node",node);
        mark.setAttribute("data-estimated",String(estimated));
        mark.setAttribute("aria-label",name+" · "+detail);
        mark.querySelector("title").textContent=name+" · "+item.note;
        const frame=layout.schematic.frame;
        const angle=frame ? (layout.indoor ? (frame.turn ? 0 : 180) : frame.turn) : 0;
        const r=layout.wings ? 1.45 : 1;
        mark.setAttribute("transform",`translate(${cx} ${cy}) rotate(${-angle}) scale(${r})`);
        mark.append(svgElement("circle",{r:25,fill:"transparent"}));
        const style={fill:estimated?"#aa4505":"#006455",stroke:"white","stroke-width":3};
        mark.append(estimated ? svgElement("path",{d:"M0 -23 L23 0 0 23 -23 0 Z",...style}) :
          svgElement("circle",{r:18,...style}));
        mark.append(svgElement("path",{d:"M-6 9V-9H6V9M-9 9H9M1 0H3",stroke:"white",fill:"none",
          "stroke-width":2.5,"stroke-linecap":"round","pointer-events":"none"}));
        layer.append(mark);
      }
    }
  }

  // Straighten only near-orthogonal wall runs. Retain intentional chamfers.
  // 해당 층의 벽 선분 구성
  function levelWalls(line, level=0) {
    if (level) {
      const angle=level*Math.PI/180, c=Math.cos(angle), s=Math.sin(angle);
      // 벽 선분 회전 함수 생성
      const turn=k=>([x,y])=>[x*c-k*y*s,k*x*s+y*c];
      return levelWalls(line.map(turn(1))).map(turn(-1));
    }
    const points=line.map(p=>p.slice());
    for(const axis of [0,1]){
      const edges=line.map(([x,y],i)=>{
        const [u,v]=line[(i+1)%line.length];
        return Math.abs(axis ? y-v : x-u) <= .10*Math.hypot(x-u,y-v);
      });
      const start=edges.indexOf(false);
      if(start<0) continue;
      let run=[];
      for(let j=1;j<=line.length;j++){
        const i=(start+j)%line.length;
        run.push(i);
        if(edges[i]) continue;
        const mean=run.reduce((sum,k)=>sum+line[k][axis],0)/run.length;
        for(const k of run) points[k][axis]=mean;
        run=[];
      }
    }
    // Several traced corners contain sub-pixel segments. After straightening
    // they can fold back along the same edge, producing invalid room polygons.
    for (let i=points.length-1; i>=0 && points.length>3; i--) {
      const [x,y]=points[i], [u,v]=points[(i+1)%points.length];
      const [a,b]=points[(i+points.length-1)%points.length];
      if ((x===u && y===v) || (a===x && x===u) || (b===y && y===v)) points.splice(i,1);
    }
    return points;
  }

  // 호실 표시 레이어 구성
  function roomLayer(layout, title, select) {
    const {view, yScale, unit, point} = roomStage(layout);
    const svg = svgElement("svg", {class: "floor-drawing", viewBox: view.join(" "),
      "aria-label": title});
    const layer = svgElement("g", {transform: `scale(1 ${yScale})`});
    svg.append(layer);
    let clean = layout.schematic;
    if (clean && layout.building===32) {
      // Industry Hall has a deliberately diagonal lobby and straight outer walls.
      clean={...clean,outline:clean.outline.map(line=>levelWalls(line))};
    }
    if (layout.full) svg.setAttribute("data-wing",layout.schematic.single.number);
    if (clean) {
      for (const shape of clean.outline) layer.append(polygon(shape, "#f6f8f7", "none", 0));
      for (const shape of clean.corridors) layer.append(polygon(shape, "#c6e7ed", "none", 0));
      for (const core of clean.stack?.core || []) {
        const [x,y] = core.point;
        layer.append(polygon(core.shape, core.kind==="stairs" ? "#bed6ef" : "#eef1f3", "#63829b", 1.5));
        layer.append(svgElement("text",{x,y,"font-size":19,"font-weight":700,"text-anchor":"middle",
          "dominant-baseline":"central",fill:"#234861"},core.name));
      }
      if (clean.stack && clean.features.some(f=>f.uncertain)) {
        layer.append(svgElement("text",{x:60,y:65,"font-size":21,fill:"#844409"},
          "황색 점선 · "+clean.features.find(f=>f.uncertain).note));
      }
      for (const line of clean.partitions || []) layer.append(svgElement("polyline", {
        points: points(line), "data-layer": "partitions", fill: "none", stroke: clean.features.length ? "#708984" : "#415d61",
        "stroke-width": 1.1, "stroke-linejoin": "round", "pointer-events": "none"}));
      if(clean.centre) {
        for(const line of clean.centerlines) layer.append(svgElement("polyline",{
          points:points(line),fill:"none",stroke:"#c5e9eb","stroke-width":14,"stroke-linejoin":"round"}));
        for(const core of clean.cores) {
          const [x,y]=core.point;
          layer.append(polygon(core.shape,core.name==="계단"?"#c9dff4":"#e3e9f3","#627f99",1));
          layer.append(svgElement("text",{x,y,"font-size":core.name==="화장실"?10:9,"text-anchor":"middle",
            "dominant-baseline":"central","font-weight":700,fill:"#284863",transform:"rotate("+core.angle+" "+x+" "+y+")"},core.name));
        }
      } else for (const line of clean.centerlines) layer.append(svgElement("polyline", {points: points(line), fill: "none",
        stroke: "#428496", "stroke-width": clean.features.length ? 2 : 4, "stroke-dasharray": "6 4"}));
    } else if (layout.reviewed?.outline.length) {
      const drawing = layout.reviewed;
      // 선분 목록을 SVG 경로로 변환
      const path = (lines, close) => lines.map(line => "M" + line.map(point).map(pair => pair.join(" ")).join("L") + close).join("");
      layer.append(
        svgElement("path", {"data-layer": "spaces", d: path(drawing.outline, "Z"),
          fill: "#f8faf9", stroke: "#66756f", "stroke-width": 1.05 * unit}),
        svgElement("path", {"data-layer": "circulation", d: path(drawing.circulation, "Z"), fill: "#e5eee9"}),
        svgElement("path", {"data-layer": "walls", d: path(drawing.walls, ""),
          fill: "none", stroke: "#89978e", "stroke-width": .72 * unit})
      );
    }
    const occupied = [];
    // 글자 영역과 배경 구성
    const textBox = (x, y, halfWidth, height) =>
      [x - halfWidth, y * yScale - height, x + halfWidth, y * yScale + height];
    const features = [...layout.features].sort((a,b) => Number(a.kind !== "room") - Number(b.kind !== "room") ||
      Number(Boolean(b.shape)) - Number(Boolean(a.shape)));
    for (const item of features) {
      const group = selectable(item, select);
      const [x, y] = point(item.label || item.point);
      if (item.kind === "restroom") {
        drawRestroom(group, item, [x, y], unit);
      } else if (item.kind !== "room") {
        drawServiceArea(group, item, point, unit, yScale);
        if (item.kind==="entry" && (clean?.interior?.doors || clean?.openings || []).some(([a,b])=>Math.hypot(x-(a[0]+b[0])/2,y-(a[1]+b[1])/2)<23)) {
          // Keep the existing accessible hit area but avoid superimposing the legacy brown icon.
          group.querySelector("g")?.setAttribute("visibility","hidden");
        }
      } else if (item.shape) {
        const rawShape=item.shape.map(point);
        const shape=[15,16,48,18,19,20,21,22,27,32].includes(item.owner ?? layout.building) && item.kind==="room" ?
          levelWalls(rawShape,clean?.frame?.level) : rawShape;
        const xs = shape.map(pair => pair[0]);
        const wall = item.directory ? "#335f55" : clean?.interior ? "none" : clean ? "#38585a" : item.boundary_source === "reviewed_plan" ? "#89978e" : "none";
        group.append(polygon(shape, item.directory ? "#eaf7ed" : clean ? "#e3f2e9" : "#dbece2", wall, (item.directory ? 1.15 : clean ? 1.18 : .72) * unit, {class: "room-area", "pointer-events": "fill", "fill-opacity": clean ? 1 : .48}));
        if (item.uncertain) {
          const area = group.lastElementChild;
          area.setAttribute("fill","#ffedd0");
          area.setAttribute("stroke","#9b5613");
          area.setAttribute("stroke-width","2");
          area.setAttribute("stroke-dasharray","6 4");
        }
        const width = item.label ? item.label[2] * item.name.length * .52 / .91 : Math.max(...xs) - Math.min(...xs);
        group.append(label({...item, point: [x, y]}, width < item.id.length * 6.2 * unit, yScale, unit, width * .91));
        occupied.push(textBox(x, y, Math.min(width * .47, item.name.length * 3.3 * unit), 6 * unit));
      } else {
        const half = item.name.length * 2.6 * unit + 1;
        const upper = [x, y - 9 * unit / yScale];
        const alternatives = [[x, y], upper, [x, y + 9 * unit / yScale],
          [x + half + 6 * unit, y], [x - half - 6 * unit, y]];
        const position = alternatives.find(([lx, ly]) => {
          const [left, top, right, bottom] = textBox(lx, ly, half, 5 * unit);
          return left >= view[0] && right <= view[0] + view[2] && top >= view[1] && bottom <= view[1] + view[3]
            && !occupied.some(([a,b,c,d]) => left < c && right > a && top < d && bottom > b);
        }) || upper;
        occupied.push(textBox(...position, half, 5 * unit));
        group.append(svgElement("rect", {x: position[0] - half, y: position[1] - 5 * unit / yScale,
          width: half * 2, height: 10 * unit / yScale, fill: "transparent"}));
        group.classList.add("room-label-only");
        group.append(label({...item, point: position}, false, yScale, .78 * unit));
      }
      layer.append(group);
    }
    if (clean) {
      const link = clean.stack?.link;
      if (link) {
        const [x,y] = link.point;
        const sign = svgElement("g", {"data-layer":"hall-link", transform:`translate(${x} ${y}) rotate(${link.angle})`,
          "pointer-events":"none", "aria-label":link.target+" 양방향 통로"});
        sign.append(svgElement("rect",{x:-102,y:-19,width:204,height:38,rx:10,fill:"#085664"}));
        const arrow = link.left ? -67 : 67;
        sign.append(svgElement("path",{transform:`translate(${arrow} 0)`,d:"M-24 0H24 M-14 -10L-24 0L-14 10 M14 -10L24 0L14 10",
          fill:"none",stroke:"white","stroke-width":4,"stroke-linejoin":"round","stroke-linecap":"round"}));
        sign.append(svgElement("text",{x:link.left?30:-30,y:1,"text-anchor":"middle","dominant-baseline":"central",
          "font-size":25,"font-weight":700,fill:"white"},link.target));
        layer.append(sign);
      }
      for (const [x,y,name] of clean.tags || []) {
        layer.append(svgElement("text", {x,y,"font-size":clean.centre?26:clean.crop?22:name.length>8?29:40,"font-weight":800,fill:name.startsWith("구름다리")?"#255e81":"#135743",
          "text-anchor":"middle","pointer-events":"none"}, name));
      }
      const wall = {"data-layer": "exterior", fill: "none", stroke: "#27463e",
        "stroke-width": 2.2, "stroke-linejoin": "round", "pointer-events": "none"};
      for (const shape of clean.outline) layer.append(svgElement("polygon", {points: points(shape), ...wall}));
      for (const line of clean.exterior) layer.append(svgElement("polyline", {points: points(line), ...wall}));
    }
    if (clean?.interior) drawInterior(layer,clean.interior);
    else if (clean?.openings?.length || clean?.wallLines?.length)
      drawInterior(layer,{walls:clean.wallLines,doors:clean.openings});
    for(const [x,y] of clean?.portals || []) {
      const mark=svgElement("g",{"data-layer":"hall-link","aria-label":"36동과 37동 연결부",
        transform:"translate("+x+" "+y+")","pointer-events":"none"});
      mark.append(svgElement("rect",{x:-18,y:-8,width:36,height:16,rx:7,fill:"#095e65"}));
      mark.append(svgElement("path",{d:"M-12 0H12 M-7 -4L-12 0L-7 4 M7 -4L12 0L7 4",
        stroke:"white","stroke-width":1.9,fill:"none"}));
      layer.append(mark);
    }
    if (clean?.joins) {
      // Hide the artificial boundary where the two cropped signs touch.
      layer.append(svgElement("path",{d:"M648 407 L667 388",stroke:"#c6e7ed","stroke-width":19,"pointer-events":"none"}));
      for (const [x,a,b] of clean.joins) {
        const g=svgElement("g",{"data-layer":"landing","pointer-events":"none"});
        g.append(svgElement("rect",{x:x-12,y:a,width:24,height:b-a,fill:"#c6e7ed",stroke:"#235955","stroke-width":2}));
        for(let y=a+5;y<b;y+=6) g.append(svgElement("path",{d:"M"+(x-12)+" "+y+"h24",stroke:"#598281","stroke-width":1.6}));
        layer.append(g);
      }
    }
    drawAccess(layer,layout,select);
    if (clean?.frame) positionFloor(svg,layer,layout);
    return svg;
  }

  // 클릭과 키보드로 선택 가능한 호실 구성
  function selectable(item, select) {
    const group = svgElement("g", {"data-feature": item.id, "data-kind": item.kind, tabindex: 0,
      role: "button", "aria-pressed": "false", "aria-label": item.name + (item.kind === "room" ? " 호실" : "")});
    group.append(svgElement("title", {}, item.entranceEvidence ? `${item.name} · ${item.entranceEvidence} 확인` : item.name));
    // 클릭한 호실 선택
    group.onclick = () => select(item);
    // 키보드로 호실 선택
    group.onkeydown = event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        select(item);
      }
    };
    return group;
  }

  // 서비스 구역 표시
  function drawServiceArea(group, item, point, unit, yScale) {
    const [x, y] = point(item.point);
    const style = {class: "room-area", "pointer-events": "fill"};
    const shape = item.shape?.map(point);
    if (shape) group.append(polygon(shape, "#e4ebe7", "#84958d", .72 * unit, style));
    else group.append(svgElement("ellipse", {cx: x, cy: y, rx: 9 * unit, ry: 9 * unit / yScale,
      fill: "transparent", ...style}));
    const xs = shape?.map(([sx]) => sx);
    const scale = xs ? Math.min(unit, (Math.max(...xs) - Math.min(...xs)) / 14) : unit;
    const icon = svgElement("g", {
      transform: `translate(${x},${y}) scale(${scale} ${scale / yScale})`, "pointer-events": "none"
    });
    icon.append(svgElement("path", {
      d: item.kind === "stairs" ? "M-5 4h3V1h3v-3h4" : "M0-5h5V5H0M-5 0h7M0-2l2 2-2 2",
      fill: "none", stroke: colors[item.kind], "stroke-width": 1.3, "stroke-linecap": "round", "stroke-linejoin": "round"
    }));
    group.append(icon);
  }

  // 화장실 기호 표시
  function drawRestroom(group, item, [x, y], unit) {
    const style = {class: "room-area", "pointer-events": "fill"};
    if (item.shape) group.append(polygon(item.shape, "#c7dff0", "#6388a2", unit, style));
    else group.append(svgElement("circle", {cx: x, cy: y, r: 6 * unit, fill: "#c7dff0",
      stroke: "#38698b", "stroke-width": unit, ...style}));
    const xs = item.shape?.map(([sx]) => sx);
    const width = xs ? Math.max(...xs) - Math.min(...xs) : 28 * unit;
    group.append(svgElement("text", {x, y: item.shape ? y : y - 11 * unit, fill: "#214b69",
      transform: item.vertical ? `rotate(-90 ${x} ${y})` : "",
      "font-size": item.label ? Math.min(15, item.label[2] / 1.45) : Math.min(10 * unit, width / 3.5), "font-weight": 700,
      "dominant-baseline": "central", "text-anchor": "middle", "pointer-events": "none"}, /^[남여]자/.test(item.name) ? item.name[0]+" WC" : "화장실"));
  }

  // 도면과 선택 요소를 SVG로 그리기
  function draw(layout, title, select) {
    const {view, yScale, unit, point} = stage(layout, bounds(layout), verticalScale);
    const svg = svgElement("svg", {class: "floor-drawing", viewBox: view.join(" "), "aria-label": title});
    svg.append(svgElement("title", {}, title), svgElement("rect", {
      x: view[0], y: view[1], width: view[2], height: view[3], fill: "#fbfcfc"
    }));
    const layer = svgElement("g", {transform: `scale(1 ${yScale})`});
    svg.append(layer);
    const {outline, rooms, voids, details} = layout.vector;
    layer.append(polygon(outline.map(point), "#e9efeb", "#66756f", 1.05 * unit));
    for (const shape of details) layer.append(polygon(shape.map(point), "#e0e7e2", "none", 0));
    for (const shape of voids) layer.append(polygon(shape.map(point), "#fbfcfc", "#b5c0b9", .6 * unit));

    for (const item of layout.features) {
      const {id, kind, name} = item;
      if (kind === "corridor") continue;
      const group = selectable(item, select);
      if (kind === "room") {
        const shape = rooms[id].map(point);
        group.append(polygon(shape, "#fafbf9", "#89978e", .65 * unit, {class: "room-area", "pointer-events": "fill"}));
        const xs = shape.map(([x]) => x);
        const width = Math.max(...xs) - Math.min(...xs);
        group.append(label({...item, point: point(item.point)}, width < name.length * 6.2 * unit, yScale, unit, width * .91));
      } else {
        drawServiceArea(group, item, point, unit, yScale);
        if (item.kind==="entry" && (layout.schematic?.interior || layout.schematic?.openings?.length)) {
          // Keep the existing accessible hit area but avoid superimposing the legacy brown icon.
          group.querySelector("g")?.setAttribute("visibility","hidden");
        }
      }
      layer.append(group);
    }
    return svg;
  }

  // 원본 사진에서 대응 영역 계산
  function photoRegion(layout) {
    if (layout.trace) return layout.trace.region;
    const [x, y, width, height] = bounds(layout);
    return [x, y / verticalScale, width, height / verticalScale];
  }

  // 표시 도면을 SVG로 직렬화
  function exportSvg(layout, title) {
    const svg = drawVector(layout, title, () => {});
    const [,,width,height] = svg.getAttribute("viewBox").split(" ").map(Number);
    svg.setAttribute("width", Math.round(width * 1.6));
    svg.setAttribute("height", Math.round(height * 1.6));
    for (const item of svg.querySelectorAll("[tabindex]")) {
      for (const attribute of ["tabindex", "role", "aria-pressed"]) item.removeAttribute(attribute);
    }
    return new XMLSerializer().serializeToString(svg);
  }

  // 구름다리 표시용 도면 요소 결합
  function bridge(parts) {
    if (parts.some(part=>!part)) return null;
    const features=parts.flatMap(part=>part.features);
    return {parts, features, schematic:{size:[1500,3100],features}};
  }

  // 구름다리 도식 그리기
  function drawBridge(layout,title,select) {
    const svg=svgElement("svg",{class:"floor-drawing",viewBox:"0 0 1500 3100","aria-label":title});
    // 통로 안내 글자 삽입
    const label=(x,y,text,n=48)=>svg.append(svgElement("text",{x,y,"font-size":n,
      "font-weight":750,fill:"#164f43","text-anchor":"middle"},text));
    for (const [i,part] of layout.parts.entries()) {
      const panel=roomLayer(part,title,select);
      const y=i?1660:80;
      panel.setAttribute("x",0);
      panel.setAttribute("y",y);
      panel.setAttribute("width",1500);
      panel.setAttribute("height",i?1430:1320);
      panel.setAttribute("data-panel",i);
      svg.append(panel);
    }
    label(750,58,"제2공학관  2층");
    label(750,1625,"제1공학관  3층");
    svg.append(svgElement("rect",{x:124,y:1418,width:1252,height:130,rx:28,fill:"#e3f2f8"}));
    label(750,1475,"25동 2층   ↕   구름다리   ↕   23동 3층",50);
    label(750,1522,"연결 관계를 표시한 개념도 · 출입 위치는 현장 표지 확인",31);
    return svg;
  }

  // 벡터 도면 그리기
  function drawVector(layout, title, select) {
    if (layout.parts) return drawBridge(layout,title,select);
    if (layout.schematic) return roomLayer(layout, title, select);
    if (layout.vector) return draw(layout, title, select);
    const structure = window.vectorFloorStructures?.[layout.photo];
    if (!structure) return null;
    const [width, height] = size(layout);
    const base = svgElement("svg", {class: "floor-drawing", viewBox: `0 0 ${width} ${height}`, "aria-label": title});
    base.append(svgElement("title", {}, title), svgElement("rect", {width, height, fill: "#fbfcfc"}));
    const spaces = svgElement("g", {"data-layer": "spaces", fill: "#edf2f0", "aria-hidden": "true"});
    for (const shape of structure.spaces) spaces.append(svgElement("polygon", {points: points(shape)}));
    if (!layout.reviewed?.outline.length) base.append(spaces, svgElement("path", {"data-layer": "circulation", d: structure.circulation, fill: "#e3ede7",
      "fill-rule": "evenodd"}), svgElement("path", {"data-layer": "walls", d: structure.walls, fill: "none",
      stroke: "#66756f", "stroke-width": 1.25, "stroke-linecap": "round", "stroke-linejoin": "round"}));
    const labels = roomLayer(layout, title, select);
    labels.setAttribute("width", width);
    labels.setAttribute("height", height);
    labels.setAttribute("data-layer", "rooms");
    base.append(labels);
    return base;
  }

  // 도면 파일 내려받기
  function download(layout, name, title) {
    const source = exportSvg(layout, title);
    const link = document.createElement("a");
    link.download = name + ".svg";
    const url = URL.createObjectURL(new Blob([source], {type: "image/svg+xml;charset=utf-8"}));
    link.href = url;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // 호실 크기에 맞춰 이름표 조정
  function fitRoomLabels(drawing) {
    for (const text of drawing.querySelectorAll("[data-label-width]")) {
      const matrix = text.getScreenCTM();
      if (!matrix) continue;
      const scale = Math.hypot(matrix.c, matrix.d);
      if (!scale) continue;
      const width = Number(text.dataset.labelWidth);
      text.toggleAttribute("data-label-too-small", width * Math.hypot(matrix.a, matrix.b) < text.textContent.length * 4);
      if (text.dataset.fitted) continue;
      const size = Math.max(Number(text.dataset.fontSize),
        Math.min(11 / scale, width / (text.textContent.length * .50)));
      text.setAttribute("font-size", size);
      if (size * text.textContent.length * .59 > width) {
        text.setAttribute("textLength", width);
        text.setAttribute("lengthAdjust", "spacingAndGlyphs");
      } else {
        text.removeAttribute("textLength");
        text.removeAttribute("lengthAdjust");
      }
    }
  }

  // 층별 이동 경로를 도면에 표시
  function showRoute(drawing, layout, segments) {

    if (layout.parts) {
      layout.parts.forEach((part,i)=>showRoute(drawing.querySelector(`[data-panel="${i}"]`),part,segments));
      return;
    }
    drawing.querySelector(".floor-route")?.remove();
    const sources = layout.routes || (segments.some(s=>s.grid) && layout.gridRoutes) ||
      // 좌표 변환이 필요 없는 경로의 원래 위치 유지
      [{layout,move:layout.gridTurn || (xy=>xy)}];
    const matching = sources.flatMap(({layout:part,move}) =>
      segments.filter(s=>s.floor===part.floor && (s.grid ? s.grid===part.building : s.photo===part.photo || s.photo===part.schematic?.routePhoto))
        .map(segment=>({segment,part,move})));
    if (!matching.length) return;
    const [width,height] = size(layout);
    const layer = svgElement("g", {class:"floor-route", "pointer-events":"none", "aria-label":"실내 안내 구간"});
    if (layout.schematic?.frame) layer.setAttribute("transform",frameTransform(layout));
    const ends=new Set(), transfers=new Map(), markers=svgElement("g",{});
    const joins = new Map();
    for (const {segment,part,move} of matching) {
      const coordinates = segment.points.map(value => {
        if (segment.grid) return move(value);
        if (part.routePoint) {
          const xy=part.routePoint(value);
          return xy && move(xy);
        }
        if (layout.schematic) return schematicPoint(layout.schematic, project(value, layout.projection.matrix));
        const [x,y] = toFraction(layout, value);
        return [x * width,y * height];
      });
      if(segment.junction) {
        const from=joins.get(segment.junction);
        if(from) layer.append(svgElement("polyline",{points:points([from,coordinates[0]]),fill:"none",
          stroke:"#075dad","stroke-width":4,"vector-effect":"non-scaling-stroke"}));
        else joins.set(segment.junction,coordinates[0]);
        const [cx,cy]=coordinates[0];
        markers.append(svgElement("circle",{cx,cy,r:8,fill:"#075dad",stroke:"white","stroke-width":2}));
      }
      if (!segment.transfer && (segment.departure || segment.arrival)) {
        for(const [flag,p,color] of [[segment.departure,coordinates[0],"#075dad"],
                                     [segment.arrival,coordinates.at(-1),"#00835b"]]) {
          if(flag) markers.append(svgElement("circle",{cx:p[0],cy:p[1],r:12,fill:color,stroke:"white","stroke-width":3}));
        }
      }
      if (segment.transfer) {
        const [cx,cy]=coordinates[0];
        const key=cx+","+cy;
        if(transfers.has(key)) {
          transfers.get(key).textContent="↕";
          continue;
        }
        markers.append(svgElement("circle",{cx,cy,r:15,fill:"#ad4607",stroke:"white","stroke-width":3}));
        const label=svgElement("text",{x:cx,y:cy+5,fill:"white","text-anchor":"middle","font-size":14});
        transfers.set(key,label);
        label.textContent=segment.transfer;
        markers.append(label);
      }
      if(segment.grid && layout.routes) for(const xy of coordinates) ends.add(xy.join(","));
      if (coordinates.some(point=>!point) || coordinates.every(p=>p[0]===coordinates[0][0] && p[1]===coordinates[0][1])) continue;
      if(layout.routes) for(const xy of coordinates) ends.add(xy.join(","));
      layer.append(svgElement("polyline", {points:points(coordinates), fill:"none", stroke:"#075dad",
        "stroke-width":4, "stroke-linecap":"round", "vector-effect":"non-scaling-stroke"}));
    }
    for (const [x,a,b] of layout.schematic?.joins || []) {
      if (ends.has([x,a].join(",")) && ends.has([x,b].join(","))) {
        layer.append(svgElement("polyline",{points:points([[x,a],[x,b]]),fill:"none",
          stroke:"#075dad","stroke-width":4,"vector-effect":"non-scaling-stroke"}));
      }
    }
    layer.append(markers);
    drawing.append(layer);
  }

  return {bridge, centrePlan, scienceNetwork, frameTransform, indoorView, linked, download, draw, drawVector, fitRoomLabels, fromFraction, photoRegion, preference, resolve, roomLayer, showRoute, size, toFraction};
})();
