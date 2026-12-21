"use strict";

// ID로 HTML 요소 찾기
const $ = id => document.getElementById(id);
const campus = window.campusPlans;
const {center, neighborhood, labels, facilities, restaurants, aliases,
  building_categories: buildingCategories = {}, building_introductions: buildingIntroductions = {}} = window.campusDiscovery;
const buildings = new Map(campus.buildings.map(place => [place.id, place]));
// The photographed sign is catalogued under CNS, but also covers E.
for(const [level,source] of Object.entries(buildings.get(87)?.floors || {})) {
  const photos=source.plans.filter(photo=>window.visitorFloorPlans?.["87/"+level+"/"+photo]?.centres);
  if (!photos.length || !buildings.has(88)) continue;
  const rooms=facilities.filter(p=>p.building===88 && p.floor===level && p.room);
  buildings.get(88).floors[level]={label:source.label,plans:photos,
    rooms:[...new Map(rooms.map(r=>[r.room,{number:r.room,name:r.name}])).values()]};
}
// 검색 비교용 문자열 통일
const normalize = value => String(value || "").normalize("NFKC").toLowerCase().replace(/\s+/g, "");
// 이름 기준으로 장소 비교
const byName = (a, b) => a.name.localeCompare(b.name, "ko");
// 가격을 원 단위 문구로 변환
const formatPrice = value => value.toLocaleString("ko") + "원";
// 거리를 표시 단위로 변환
const formatDistance = meters => meters < 1000 ? Math.round(meters) + "m" : (meters / 1000).toFixed(1) + "km";
const pageSize = 45;
const state = {mode: "facility", origin: center, originLabel: "삼성학술정보관", area: null, selected: null, serviceResults: null,
  query: "", limit: pageSize, category: "", budget: null, includeUnknown: false, resultsOpen: false,
  mealEstimates: null};

// 텍스트와 CSS 클래스로 HTML 요소 생성
function html(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

// 시설이 속한 건물 이름 확인
function buildingName(building) {
  if (!building) return "";
  const suffix = building.number ? building.number + "동" : "";
  const name = suffix && building.name.endsWith(suffix) ? building.name.slice(0, -suffix.length) : building.name;
  return suffix ? name + " " + suffix : name;
}

// 장소의 검색 대상 문자열 구성
function searchable(value) { return normalize(value.join(" ")); }
// 시설 검색 색인 구성
function facilityIndex(building, fields) {
  return searchable([...fields, buildingName(building), ...(aliases[building?.id] || [])]);
}
// 프린트와 인쇄처럼 의미가 같은 검색 표현 통일
const lookupWord = value => normalize(value).replace(/프린트/g, "인쇄")
  .replace(/돈까스|돈카츠/g, "돈가스").replace(/자장면/g, "짜장면")
  .replace(/남자휴게실/g, "남학생휴게실");

const facilityRows = facilities.map(place => {
  const building = buildings.get(place.building);
  return {...place, kind: "facility", point: building?.point,
    index: lookupWord(facilityIndex(building, [place.name, place.category, place.room, ...(place.keywords || [])]))};
});
const facilityKeys = new Set(facilityRows.map(row => row.building + "/" + row.floor + "/" + (row.room || "")));
// 도면 호실을 검색 대상에 추가
function addDrawingRoom(building, floor, code) {
  const key = building + "/" + floor + "/" + code;
  if (facilityKeys.has(key)) return;
  const place = buildings.get(building);
  if (!place) return;
  facilityKeys.add(key);
  facilityRows.push({id: key, kind: "facility", building, floor, room: code, name: code + "호",
    category: "도면 표기 호실", point: place.point, index: facilityIndex(place, [code])});
}
for (const layout of campus.layouts) {
  for (const room of layout.features.filter(item => item.kind === "room")) addDrawingRoom(layout.building, layout.floor, room.id);
}
for (const [key, rooms] of Object.entries(window.roomEvidence || {})) {
  const [building, floor] = key.split("/");
  for (const room of rooms) addDrawingRoom(Number(building), floor, room.id);
}
for (const [key, plan] of Object.entries(window.visitorFloorPlans || {})) {
  const [building, floor] = key.split("/");
  if(plan.centres) {
    for(const id of [87,88]) for(const room of plan.centres[id===87?"37":"36"].features)
      addDrawingRoom(id,floor,room.id);
    continue;
  }
  for (const room of plan.features) {
    if (room.kind === "room") addDrawingRoom(Number(building), floor, room.id);
  }
}

const buildingRows = campus.buildings.filter(place => place.point).map(place => ({
  ...place, kind: "building", building: place.id, name: buildingName(place),
  introduction: buildingIntroductions[place.name],
  category: buildingCategories[place.id] || ((aliases[place.id] || []).includes("도서관") ? "도서관" : "교내 건물"),
  aliases: aliases[place.id] || [],
  index: searchable([buildingName(place), place.name, ...(aliases[place.id] || [])])
})).sort((a,b) => (a.number || "999").localeCompare(b.number || "999"));
const foodRows = restaurants.map(place => ({...place, kind: "restaurant",
  index: lookupWord(searchable([place.name, place.category, place.address, ...(place.partner ? [place.partner.label, "제휴", "스꾸패스"] : [])])),
  menuKeys: place.menu.map(item => ({key:lookupWord(item[0]),
    price:item[2] === "fixed" ? (item.length > 4 ? item[4] : item[1]) : null})),
  prices: place.menu.filter(item => item[2] === "fixed")
    .map(item => item.length > 4 ? item[4] : item[1]).filter(Number.isInteger)}));
const foodCategories = [...new Set(foodRows.map(place => place.category))].sort((a,b) => a.localeCompare(b, "ko"));
for (const category of foodCategories) $("food-category").add(new Option(category, category));
$("origin").replaceChildren(new Option("삼성학술정보관", "default"), new Option("현재 지도의 중심", "map"),
  new Option("현재 위치 사용", "gps"),
  ...buildingRows.filter(place => place.number && place.number !== "48").map(place => new Option(place.name, place.id)));

const map = L.map("discovery-map", {zoomControl: false, zoomSnap: .25, preferCanvas: false});
// 좁은 지도 화면 여부 확인
const narrowMap = () => map.getSize().x < 560;
const foodPane = map.createPane("food-pins");
map.createPane("campus-buildings").style.zIndex = "460";
map.attributionControl.setPrefix(false);
map.attributionControl.addAttribution('<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a>');
L.control.zoom({position: "topright", zoomInTitle: "확대", zoomOutTitle: "축소"}).addTo(map);
L.control.scale({imperial: false, maxWidth: 85, position: "bottomright"}).addTo(map);
const styles = {
  green: {stroke: false, fillOpacity: .72},
  water: {stroke: false, fillOpacity: 1},
  building: {stroke: false, fillOpacity: .63},
  walk: {opacity: .5, weight: .8},
  street: {opacity: .75, weight: 1.6},
  main: {opacity: .9, weight: 3.2},
  rail: {opacity: .58, weight: 1.5, dashArray: "6 5"},
};
const baseCanvas = L.canvas({padding: .25}).addTo(map);
const layerOrder = Object.keys(styles);
const baseLayer = L.geoJSON({
  ...neighborhood,
  features: [...neighborhood.features].sort((a,b) =>
    layerOrder.indexOf(a.properties.kind) - layerOrder.indexOf(b.properties.kind))
// 기본 지형에 적용할 스타일 선택
}, {renderer: baseCanvas, interactive: false, style: feature => styles[feature.properties.kind]}).addTo(map);
const campusRing = campus.boundary.map(([lon,lat]) => [lat,lon]);
const campusEdge = L.polyline(campusRing, {renderer:baseCanvas, interactive:false, color:"#97ac9b", weight:1.1, opacity:.55}).addTo(map);
const compactStyles = {
  building: {fillOpacity: 0},
  walk: {opacity: 0},
  street: {opacity: 0},
  main: {weight: 2.5},
  rail: {opacity: .42, weight: 1.15},
};
let mapDensity;
// 화면 크기에 따른 지도 정보량 조정
function updateMapDensity(force = false) {
  const narrow = narrowMap();
  const overview = narrow && map.getZoom() < 17.75;
  const density = overview ? "compact" : narrow ? "near" : "wide";
  if (density === mapDensity && force !== true) return;
  mapDensity = density;
  $("discovery-map").dataset.density = density;
  const css = getComputedStyle($("discovery-map"));
  // CSS에서 지도 레이어 색상 읽기
  const paint = name => css.getPropertyValue("--map-" + name).trim();
  const palette = Object.fromEntries(layerOrder.map(kind => [kind, paint(kind)]));
  campusEdge.setStyle({color:paint("boundary"), weight:narrow ? .8 : 1.1, opacity:narrow ? .55 : .7});
  baseLayer.setStyle(({properties:{kind}}) => ({
    ...styles[kind], ...(overview ? compactStyles[kind] : {}), color:palette[kind], fillColor:palette[kind]
  }));
}
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => updateMapDensity(true));
const relatedBuildings = {
  "제1공학관": ["21","22","23"], "제2공학관": ["25","26","27"], "생명공학관": ["61","62"],
  "E센터 및 CNS센터": ["36","37"], "산학협력관": ["85"], "공학실습동": ["24"],
  "기숙사 신관 A동": ["98"], "기숙사 신관 B동": ["98"]
};
const footprints = campus.footprints.map(shape => {
  const codes = relatedBuildings[shape.name];
  const places = buildingRows.filter(place => codes?.includes(place.number) ||
    (shape.name === "모듈러동" && place.name === "모듈러") ||
    (shape.name && normalize(place.name.replace(/\s*\d+동$/, "")) === normalize(shape.name)));
  return {shape, places, rings:shape.rings_lonlat.map(ring => ring.map(([lon,lat]) => [lat,lon]))};
});
for (const item of labels) {
  const label = html("span", item.name, item.kind === "station" ? "station-label" : "street-label");
  L.marker(item.point, {interactive: false, keyboard: false,
    icon: L.divIcon({className:"station-marker", html:label, iconSize:[0,0]})}).addTo(map);
}
const facilityLayer = L.layerGroup().addTo(map);
const foodLayer = L.layerGroup().addTo(map);
const selectedLayer = L.layerGroup().addTo(map);
const buildingLabels = L.layerGroup().addTo(map);
const majorBuildings = ["48", "03", "04", "05", "21", "26", "31", "32", "61", "37", "51", "85", "40", "98", "71"];
const labelMetric = document.createElement("canvas").getContext("2d");
labelMetric.font = "700 11px system-ui, sans-serif";

// 건물 이름표 배치
function renderBuildingLabels() {
  buildingLabels.clearLayers();
  if ($("map-building-labels").getAttribute("aria-pressed") !== "true") return;
  const zoom = map.getZoom(), narrow = narrowMap(), detailed = zoom >= (narrow ? 17.75 : 17), extent = map.getSize();
  if (zoom < 14.5) return;
  const selected = state.selected?.building;
  const prioritized = new Set(majorBuildings);
  const focused = narrow && (state.selected || state.mode === "restaurant");
  const limit = focused ? 1 : narrow ? (detailed ? 9 : 5) : Infinity;
  const candidates = buildingRows.filter(place => place.id === selected ||
    (!focused && (detailed ? place.number : prioritized.has(place.number))));
  // 선택된 건물과 우선 표시 건물의 순서 결정
  const order = place => place.id === selected ? -1 : prioritized.has(place.number) ? majorBuildings.indexOf(place.number) : majorBuildings.length;
  candidates.sort((a, b) => order(a) - order(b));
  const placed = [];
  const gap = narrow ? 5 : 0;
  // 다른 이름표와의 겹침 검사
  const collides = (box, other) => box[0]-gap < other[2] && other[0]-gap < box[2] && box[1]-gap < other[3] && other[1]-gap < box[3];
  for (const place of candidates) {
    if (placed.length >= limit) break;
    const point = map.latLngToContainerPoint(place.point);
    if (point.x < 0 || point.x > extent.x || point.y < 0 || point.y > extent.y) continue;
    const title = detailed && !narrow ? place.name : place.name.replace(/\s*\d+동$/, "");
    const width = Math.ceil(labelMetric.measureText(title).width) + 6, height = 18;
    const offsets = [[8,-9], [-width-8,-9], [-width/2,-25], [-width/2,8]];
    for (const [x,y] of offsets) {
      const box = [point.x+x, point.y+y, point.x+x+width, point.y+y+height];
      if (box[0] < 6 || box[1] < 58 || box[2] > extent.x-7 || box[3] > extent.y-28 ||
          placed.some(other => collides(box, other))) continue;
      placed.push(box);
      const icon = L.divIcon({className:"building-name-label", html:html("span", title),
        iconSize:[width,height], iconAnchor:[-x,-y]});
      L.marker(place.point, {icon, interactive:false, keyboard:false}).addTo(buildingLabels);
      break;
    }
  }
}

const campusBounds = L.latLngBounds(campusRing);
const campusView = campusBounds.pad(.18);
const compactCampusView = campusBounds.pad(.08);
const restaurantView = campusBounds.pad(.22);
for (const place of foodRows) {
  if (place.point) restaurantView.extend(place.point);
}
// 캠퍼스 전체 범위로 지도 이동
function wholeMap() {
  const food = state.mode === "restaurant";
  const view = food ? restaurantView : narrowMap() ? compactCampusView : campusView;
  map.fitBounds(view, {animate:false, paddingTopLeft:[28,60], paddingBottomRight:[28,43],maxZoom:food ? 16.5 : 17.25});
}
wholeMap();
updateMapDensity();
map.on("zoomend resize", updateMapDensity);
map.on("moveend resize", renderBuildingLabels);

// 장소와 검색어 일치 검사
function matchesQuery(index, tokens) { return tokens.every(term => index.includes(term)); }
// 식당과 메뉴 조건 일치 검사
function matchesFood(place, tokens) {
  const remaining = tokens.filter(token => !place.index.includes(token));
  if (!remaining.length && state.budget === null) return true;
  const required = remaining.length || !tokens.length || !place.menuKeys.some(({key}) => matchesQuery(key, tokens))
    ? remaining : tokens;
  return place.menuKeys.some(({key, price}) => matchesQuery(key, required) &&
    (state.budget === null || Number.isInteger(price) && price <= state.budget));
}
// 필터를 통과한 결과 행 구성
function resultRows() {
  if (state.mode === "tour") return window.VisitorTools?.tourPlaces || [];
  if (state.serviceResults) {
    return state.serviceResults.filter(place => state.mode !== "restaurant" ||
      ((!state.category || state.category === place.category) && (!state.area || (place.point && state.area.contains(place.point))) &&
      (state.budget === null || place.prices.some(price => price <= state.budget))));
  }
  const tokens = state.query.trim().split(/\s+/).map(lookupWord).filter(Boolean);
  if (state.mode === "facility") {
    if (!tokens.length) return buildingRows;
    const code = lookupWord(state.query).replace(/^((?:\d{2}b\d{2,4}|\d{5,})[a-z]?)호$/, "$1");
    const namedBuildings = buildingRows.filter(place =>
      [place.name, place.number && place.number + "동", ...place.aliases].some(name => normalize(name) === code));
    if (namedBuildings.length) return namedBuildings;
    const rows = [...buildingRows, ...facilityRows].filter(place =>
      normalize(place.room) === code || matchesQuery(place.index, tokens));
    return rows.sort((a,b) => Number(normalize(b.room) === code) - Number(normalize(a.room) === code) ||
      Number(normalize(b.name) === code) - Number(normalize(a.name) === code) || byName(a,b));
  }

  const rows = [];
  for (const place of foodRows) {
    if (state.category && place.category !== state.category || !matchesFood(place, tokens)) continue;
    if (!place.point) {
      if (!state.area && state.includeUnknown) rows.push({...place, meters: null});
      continue;
    }
    const meters = map.distance(state.origin, place.point);
    if (state.area ? state.area.contains(place.point) : tokens.length || state.mealEstimates || meters <= 1000) {
      rows.push({...place, meters});
    }
  }
  const visible = state.mealEstimates ? rows.flatMap(place => {
    const estimate = state.mealEstimates.get(place.id);
    return estimate ? [{...place, meal_estimate:estimate,
      recommendation_reason:"이동·식사 총 " + estimate.total_minutes + "분 예상"}] : [];
  }) : rows;
  return visible.sort((a,b) => (a.meters ?? Infinity) - (b.meters ?? Infinity) || byName(a,b));
}

// 장소 상세 화면 초기화
function clearDetail() {
  state.selected = null;
  $("place-detail").hidden = true;
  syncMobileSheet();
  selectedLayer.clearLayers();
  markResult(null);
  renderBuildingLabels();
  window.VisitorTools?.clear();
}

// 기준점과의 직선거리 및 식당 위치 안내 구성
function restaurantLocation(place) {
  const detail = [];
  if (place.point) {
    const hasCatalogDistance = Number.isFinite(place.catalog_distance_m);
    const meters = hasCatalogDistance ? place.catalog_distance_m : (place.meters ?? map.distance(state.origin, place.point));
    const origin = hasCatalogDistance && place.catalog_distance_origin || "기준점";
    detail.push(formatDistance(meters) + " · " + origin + "에서 직선");
  }
  else detail.push("지도 위치 미확인");
  if (["osm_road_address", "business_register_address", "corroborated_road_address"].includes(place.location)) {
    detail.push("도로명주소 기준 위치");
  } else if (place.location === "campus_building_address") {
    detail.push("교내 건물 기준 위치");
  }
  return detail.join(" · ");
}

// 건물의 도면 수 또는 시설의 층과 호실 표시
function facilityLocation(place) {
  if (place.kind === "building") return Object.keys(place.floors).length ?
    Object.keys(place.floors).length + "개 층 도면" : "건물 안내";
  const building = buildings.get(place.building);
  const level = building?.floors[place.floor]?.label || place.floor;
  return [buildingName(building), level, place.room ? place.room + "호" : ""].filter(Boolean).join(" · ");
}

// 지도에 마커 추가
function pin(place, layer, restaurant) {
  if (!place.point) return;
  const marker = L.circleMarker(place.point, {
    pane:"food-pins",
    radius: restaurant ? 5.5 : 5.7,
    color: "#fff", weight: 1.8, fillColor: restaurant ? "#ad5532" : "#14664f", fillOpacity: 1
  }).addTo(layer);
  marker.bindTooltip(html("span", place.name), {direction:"top"});
  marker.on("click", () => choose(place, false));
  const element = marker.getElement();
  element.setAttribute("tabindex", "0");
  element.setAttribute("role", "button");
  element.setAttribute("aria-label", place.name + " 상세");
  element.addEventListener("keydown", event => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      choose(place, false);
    }
  });
}

// 식당 위치별 마커 묶음 표시
function foodPins(places) {
  const groups = new Map();
  const zoom = map.getZoom();
  const narrow = narrowMap();
  const cell = zoom < 17.25 ? (narrow ? 66 : 46) : zoom < 18.5 ? (narrow ? 45 : 34) : 0;
  for (const place of places) {
    if (!place.point) continue;
    const position = map.project(place.point);
    const key = cell ? [Math.floor(position.x / cell), Math.floor(position.y / cell)].join(",") : place.point.join(",");
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(place);
  }
  for (const group of groups.values()) {
    if (group.length === 1) {
      pin(group[0], foodLayer, true);
      continue;
    }
    const bounds = L.latLngBounds(group.map(place => place.point));
    const location = bounds.getCenter();
    const coincides = bounds.getNorthEast().equals(bounds.getSouthWest());
    const caption = "식당 " + group.length + "곳";
    const size = narrow ? (group.length >= 10 ? 29 : 25) : group.length >= 10 ? 31 : 26;
    const marker = L.marker(location, {pane:"food-pins",icon:L.divIcon({className:"restaurant-cluster",
      html:html("span", String(group.length)), iconSize:[size,size], iconAnchor:[size/2,size/2]})}).addTo(foodLayer);
    const choices = html("div", "", "shared-food-location");
    choices.append(html("strong", coincides ? "같은 위치의 " + caption : caption));
    for (const place of [...group].sort((a,b) => map.distance(state.origin,a.point) - map.distance(state.origin,b.point))) {
      const option = action(place.name, () => { map.closePopup(); choose(place, false); });
      option.append(html("small", place.category + " · " + formatDistance(map.distance(state.origin,place.point))));
      choices.append(option);
    }
    marker.bindTooltip(html("span", caption), {direction: "top"});
    const element = marker.getElement();
    element.setAttribute("role", "button");
    element.setAttribute("aria-label", (coincides ? "같은 위치의 " : "") + caption);
    // 밀집한 식당을 확대하거나 선택 팝업 열기
    const open = () => {
      if (!coincides && cell) map.setView(location, Math.min(19, Math.max(zoom + 1.25, 17.5)));
      else L.popup().setLatLng(location).setContent(choices).openOn(map);
    };
    marker.on("click", open);
    element.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        event.stopPropagation();
        open();
      }
    });
  }
}

const buildingPaint = {weight:1.1};

// 검색 상태에 맞춰 지도 갱신
function renderMap(rows) {
  facilityLayer.clearLayers();
  foodLayer.clearLayers();
  foodPane.style.zIndex = "625";
  const matched = state.mode === "facility" && state.query ? new Set(rows.map(place => place.building)) : null;
  for (const {places,rings} of footprints) {
    const searchableShape = state.mode === "facility" && places.length > 0;
    const highlighted = !matched || places.some(place => matched.has(place.id));
    const shape = L.polygon(rings, {...buildingPaint, className:"campus-footprint", pane:"campus-buildings", interactive:searchableShape,
      fillOpacity: highlighted && searchableShape ? .94 : .32,
      opacity: searchableShape ? .85 : .35}).addTo(facilityLayer);
    if (!searchableShape) continue;
    const title = places.map(place => place.name).join(" · ");
    shape.bindTooltip(html("span", title));
    shape.on("click", event => {
      const chosen = [...places].sort((a,b) => map.distance(a.point,event.latlng) - map.distance(b.point,event.latlng))[0];
      choose(chosen, false);
    });
    const element = shape.getElement();
    element.setAttribute("tabindex", "0");
    element.setAttribute("role", "button");
    element.setAttribute("aria-label", title);
    element.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        choose(places[0], false);
      }
    });
  }
  if (state.mode === "restaurant") foodPins(rows);
  renderBuildingLabels();
}

// 장소 선택 버튼 생성
function resultButton(place) {
  const button = html("button", "", "place-result");
  button.type = "button";
  const title = html("strong", place.name);
  const tag = html("span", place.category, "result-type");
  const subtitle = html("span", place.kind === "restaurant" ? (place.address || restaurantLocation(place)) :
    facilityLocation(place), "result-context");
  const low = place.kind === "restaurant" && place.prices.length ? Math.min(...place.prices) : null;
  const priceLabel = place.list_price ?? (low !== null ? formatPrice(low) + "부터" : "");
  const info = place.kind === "restaurant" ? html("span", [restaurantLocation(place),
    priceLabel].filter(Boolean).join(" · "), "result-distance") : null;
  button.append(title, tag, subtitle);
  if (info) button.append(info);
  if (place.meal_estimate) button.append(html("span", "이동·식사 " + place.meal_estimate.total_minutes + "분 예상", "result-context"));
  if (place.recommendation_reason) button.append(html("span", place.recommendation_reason, "result-reason"));
  button.dataset.place = place.kind + "/" + place.id;
  // 결과 버튼의 장소 선택
  button.onclick = () => choose(place);
  return button;
}

// 결과 목록 토글 상태 갱신
function renderListToggle() {
  const button = $("toggle-results");
  button.setAttribute("aria-expanded", String(state.resultsOpen));
  button.textContent = state.resultsOpen ? "목록 접기" : "목록 보기";
  syncMobileSheet();
}

const mobileSheetQuery = matchMedia("(max-width: 760px), (max-width: 1024px) and (pointer: coarse) and (hover: none), (orientation: landscape) and (max-height: 500px) and (pointer: coarse)");
const workbench = document.querySelector(".workbench");
let mobileSheetLevel = 0;

// 모바일 하단 패널의 높이 단계 계산
function sheetHeights() {
  const style = getComputedStyle(workbench);
  const height = workbench.clientHeight;
  return [parseFloat(style.getPropertyValue("--sheet-peek")),
    height * parseFloat(style.getPropertyValue("--sheet-half")), height];
}

// 하단 패널 높이 변경
function setMobileSheet(level) {
  mobileSheetLevel = level;
  state.resultsOpen = level > 0;
  renderListToggle();
}

// 화면 상태와 모바일 패널 동기화
function syncMobileSheet() {
  const detail = $("place-detail"), mobile = mobileSheetQuery.matches;
  const detailOpen = mobile && !detail.hidden;
  const scale = state.resultsOpen ? Math.max(1,mobileSheetLevel) : 0;
  mobileSheetLevel = scale;
  const home = $(mobile ? "mobile-detail-home" : "desktop-detail-home");
  if (detail.parentElement !== home) home.append(detail);
  const shortcuts = $(mobile ? "mobile-search-shortcuts" : "search-tools");
  if ($("place-suggestions").parentElement !== shortcuts) shortcuts.append($("place-suggestions"), $("facility-quick"));
  $("mobile-search-shortcuts").hidden = !mobile || state.mode === "tour";
  const filter = $("toggle-restaurant-filters");
  const filterHome = $(mobile ? "search-entry" : "search-tools");
  if (filter.parentElement !== filterHome) filterHome.append(filter);
  $("mobile-detail-home").hidden = !detailOpen;
  workbench.classList.toggle("mobile-sheet", mobile);
  workbench.classList.toggle("mobile-detail-open", detailOpen);
  workbench.dataset.sheet = mobile ? String(scale) : "";
  $("result-panel").inert = mobile && scale === 0;
  $("detail-content").inert = detailOpen && scale === 0;
  $("detail-show-map").hidden = !detailOpen || scale !== 2;
  const full = mobile && scale === 2;
  document.querySelector(".map-panel").inert = full;
  document.querySelector(".search-header").inert = full;
  for (const handle of document.querySelectorAll(".sheet-handle")) {
    handle.setAttribute("aria-expanded", String(mobile && scale > 0));
    handle.setAttribute("aria-label", ["패널 열기", "패널 전체 화면", "패널 낮추기"][scale]);
  }
}

for (const [panel, content] of [[document.querySelector(".result-sheet"), $("result-panel")],
                                [$("place-detail"), $("detail-content")]]) {
  const handle = panel.querySelector(".sheet-handle");
  const header = panel.querySelector(".results-heading, .place-detail-heading");
  bindSheetGestures(handle, header, content, {
    // 드래그 시작 시 패널 상태 확인
    current: () => mobileSheetQuery.matches && panel.getClientRects().length ? mobileSheetLevel : null,
    heights: sheetHeights,
    // 드래그 중 높이 미리 표시
    preview: height => {
      workbench.classList.add("sheet-dragging");
      workbench.style.setProperty("--sheet-drag-height", height + "px");
    },
    // 드래그 종료 후 높이 확정
    settle: level => {
      const focused = panel.contains(document.activeElement);
      workbench.classList.remove("sheet-dragging");
      workbench.style.removeProperty("--sheet-drag-height");
      setMobileSheet(level);
      if (level === 0 && focused && document.activeElement.closest("[inert]")) handle.focus({preventScroll:true});
    }
  });
}
mobileSheetQuery.addEventListener("change", syncMobileSheet);
// 상세 화면에서 지도 보기
$("detail-show-map").onclick = () => {
  setMobileSheet(0);
  $("place-detail").querySelector(".sheet-handle").focus({preventScroll:true});
};

// 지도 조작을 위해 패널 축소
function collapseForMap() {
  if (mobileSheetQuery.matches && mobileSheetLevel > 0) setMobileSheet(0);
}

map.on("dragstart boxzoomstart", collapseForMap);
const mapElement = map.getContainer();
for (const event of ["wheel", "dblclick"]) mapElement.addEventListener(event, collapseForMap, {passive:true});
mapElement.addEventListener("touchmove", event => {
  if (event.touches.length > 1) collapseForMap();
}, {passive:true});
mapElement.addEventListener("click", event => {
  if (event.target === mapElement || event.target.closest(".leaflet-control-zoom")) collapseForMap();
}, {capture:true});
mapElement.addEventListener("keydown", event => {
  if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "+", "-"].includes(event.key)) collapseForMap();
});
workbench.addEventListener("keydown", event => {
  if (event.key === "Escape" && mobileSheetQuery.matches && mobileSheetLevel > 0) {
    setMobileSheet(0);
    workbench.querySelector(workbench.classList.contains("mobile-detail-open")
      ? "#place-detail .sheet-handle" : ".result-sheet .sheet-handle").focus({preventScroll:true});
  }
});
// 상세에서 결과 목록으로 복귀
$("detail-back-to-list").onclick = () => {
  state.resultsOpen = true;
  clearDetail();
  renderListToggle();
  $("toggle-results").focus({preventScroll:true});
};

let floorRoute = [];
// 도면이 열리기 전 경로 갱신 함수 초기화
let refreshFloorRoute = () => {};
// 표시할 층별 경로 설정
function setFloorRoute(segments) {
  floorRoute = segments;
  refreshFloorRoute();
}

// 결과 목록과 지도를 함께 갱신
function render() {
  const rows = resultRows();
  const foodMode = state.mode === "restaurant";
  const tourMode = state.mode === "tour";
  $("discovery-map").closest(".map-panel").dataset.mode = state.mode;
  renderListToggle();
  $("place-suggestions").textContent = foodMode ? "식당 추천" : "시설 추천";
  $("facility-tab").setAttribute("aria-pressed", String(state.mode === "facility"));
  $("restaurant-tab").setAttribute("aria-pressed", String(foodMode));
  $("tour-tab").setAttribute("aria-pressed", String(tourMode));
  $("search-entry").hidden = tourMode;
  $("tour-intro").hidden = !tourMode;
  $("search-tools").hidden = tourMode;
  $("facility-quick").hidden = state.mode !== "facility";
  $("restaurant-filters").hidden = !foodMode;
  $("toggle-restaurant-filters").hidden = !foodMode;
  $("place-query").placeholder = $("ai-search").checked ? "질문 입력" : foodMode ? "식당·메뉴 검색" : "시설·호실·셔틀 검색";
  $("place-query").setAttribute("aria-label", foodMode ? "식당 검색어" : "시설 검색어");
  $("results-title").textContent = tourMode ? "신입생 캠퍼스 첫걸음" : foodMode ? (state.area ? "현 지도 식당" : "주변 식당") :
    (state.query ? "시설 검색 결과" : "교내 건물");
  $("result-status").textContent = rows.length.toLocaleString("ko") + "곳";
  $("search-scope").hidden = !foodMode;
  $("map-food-key").hidden = !foodMode;
  const unmapped = rows.filter(place => !place.point).length;
  $("search-scope").textContent = (state.area ? "검색을 누른 시점의 지도 범위" : state.mealEstimates ?
    state.originLabel + " 기준 이동·식사 시간 조건" : state.query.trim() ?
    "전체 식당에서 검색 · 거리 기준 " + state.originLabel : state.originLabel + " 기준 직선 1km") +
    (unmapped ? " · 위치 미확인 " + unmapped + "곳 포함" : "");
  $("discovery-results").replaceChildren(...rows.slice(0,state.limit).map((place,index) => {
    const button = resultButton(place);
    if (tourMode) {
      button.querySelector("strong").prepend((index+1) + ". ");
    }
    return button;
  }));
  if (!rows.length && !tourMode) {
    const message = state.query && !$("ai-search").checked ?
      "장소·호실·메뉴 이름이나 필터를 바꿔 보세요." +
        ($("ai-search").disabled ? "" : " 문장으로 묻고 싶다면 AI 검색을 켜세요.") :
      foodMode && !state.includeUnknown && !state.area ?
      "조건에 맞는 위치 확인 식당이 없습니다. 검색 범위를 넓히거나 좌표 미확인 식당도 보기로 주소를 찾을 수 있습니다." :
      "조건에 맞는 결과가 없습니다. 검색어나 필터를 바꿔 보세요.";
    $("discovery-results").append(html("p", message, "empty-result"));
  }
  $("show-more").hidden = rows.length <= state.limit;
  renderMap(rows);
  markResult(state.selected);
}

const floorDialog = $("floor-dialog");
const floorVector = $("detail-floor-vector");
new ResizeObserver(() => {
  if (floorVector.firstElementChild) FloorPlan.fitRoomLabels(floorVector.firstElementChild);
}).observe(floorVector);
let floorZoom = 100;
let floorOpener;
// 도면 확대 배율 조정
function setFloorZoom(value) {
  floorZoom = Math.max(100, Math.min(600, value));
  const viewport = $("detail-floor-vector").parentElement;
  viewport.style.setProperty("--floor-zoom", floorZoom + "%");
  viewport.toggleAttribute("data-zoomed", floorZoom > 100);
  $("floor-zoom-out").disabled = floorZoom === 100;
  $("floor-zoom-in").disabled = floorZoom === 600;
  if (floorZoom === 100) viewport.scrollTo(0,0);
}
// 도면 축소
$("floor-zoom-out").onclick = () => setFloorZoom(floorZoom - 50);
// 도면을 기본 배율로 복원
$("floor-zoom-reset").onclick = () => setFloorZoom(100);
// 도면 확대
$("floor-zoom-in").onclick = () => setFloorZoom(floorZoom + 50);
floorDialog.addEventListener("close", () => {
  if (floorDialog.open) return;
  $("detail-floor-home").append($("detail-floor"));
  setFloorZoom(100);
  if (floorOpener?.isConnected) floorOpener.focus({preventScroll:true});
  floorOpener = null;
});

// 선택한 건물의 층과 도면 표시
function showFloor(building, initial, room, actions) {
  const floorSection = $("detail-floor"), levels = $("detail-floor-levels");
  const vector = $("detail-floor-vector"), status = $("detail-floor-status");
  const input = $("floor-room-query"), results = $("floor-room-results");
  const roomRoute = $("route-to-floor-room");
  roomRoute.hidden = true;
  // 이전 도면의 갱신 동작 해제
  refreshFloorRoute = () => {};
  const floors = building?.name === "수성관" ? {} : building?.floors;
  const codes = Object.keys(floors || {}).sort((a,b) => levelNumber(b) - levelNumber(a));
  floorSection.hidden = !codes.length;
  $("place-detail").classList.toggle("with-floor", Boolean(codes.length));
  levels.replaceChildren();
  vector.replaceChildren();
  if (!codes.length) return;
  const enlarge = action("도면 크게 보기", () => {});
  enlarge.className = "primary-action floor-detail-link";
  enlarge.setAttribute("aria-haspopup", "dialog");
  // 경로 도면 확대 화면 열기
  $("open-route-floor").onclick = () => enlarge.click();
  actions.append(enlarge);
  const groups = [[48,18,19],[20,21,22]];
  // 함께 보여줄 건물 그룹 찾기
  const groupFor = id => groups.find(ids=>ids.includes(id));
  // 건물과 층에 해당하는 배치도 선택
  const layoutAt = (id,code) => buildings.get(id)?.floors[code]?.plans
    .map(photo=>FloorPlan.resolve(id,code,photo,true)).find(layout=>layout?.schematic);
  const controls = $("detail-floor-options") || html("div","","detail-floor-controls");
  controls.id = "detail-floor-options";
  levels.after(controls);
  const orientations = new Map();
  let lastStack;

  // 선택한 층과 동의 도면 열기
  const open = (code, owner=building.id, mode="all", target="") => {
    const current = buildings.get(owner), floor = current.floors[code];
    const indoor = orientations.get(owner) ?? ["03","36","37"].includes(current.number);
    // 실내 방향 설정에 맞춰 도면 회전
    const oriented = layout => indoor ? FloorPlan.indoorView(layout) : layout;
    const group = groupFor(owner);
    const scienceIds = code==="1F" ? [49,30] : ["2F","3F"].includes(code) ? [23,24,28,49,30] : [];
    const science = scienceIds.includes(owner);
    const centres = [87,88].includes(owner) && layoutAt(owner,code)?.schematic.centre;
    const network = centres && mode==="network" ?
      oriented(FloorPlan.centrePlan(owner,code,layoutAt(owner,code).photo,true)) : science && mode==="network" && oriented(FloorPlan.scienceNetwork(scienceIds.map(id=>layoutAt(id,code))));
    const primary = oriented(layoutAt(owner,code));
    const combined = group && oriented(FloorPlan.linked(group.map(id=>layoutAt(id,code))));
    const directory = primary?.schematic.directory;
    const reference = mode==="directory" && directory;
    const active = reference ? {...primary,schematic:{...directory,directoryOnly:true},features:directory.features} :
      network || mode==="all" && combined || primary;
    const scope = network ? (centres?[88,87]:scienceIds) : active?.wings ? group : [owner];
    const floorRooms = scope.flatMap(id=>buildings.get(id).floors[code].rooms);
    const family = group===groups[0] ? "제1공학관" : "제2공학관";
    const caption = centres && network ? "E센터 · CNS센터 연결도" : network ? (code==="1F"?"생명공학관 연결도":"과학관·기초학문관·생명공학관 연결도") : active?.wings ? family + " " + group.map(id=>buildings.get(id).number).join("·")+"동" : buildingName(current);
    const linkedRooms = group || centres ? (centres?[88,87]:groups.flat()).flatMap(id => {
      const wing = buildings.get(id);
      return Object.keys(wing.floors).flatMap(level => {
        if (scope.includes(id) && level===code) return [];
        return (layoutAt(id,level)?.features || []).filter(f=>f.kind==="room")
          .map(f=>({id,level,number:wing.number,label:wing.floors[level].label,room:f.id}));
      });
    }) : [];
    const heading = caption+" "+floor.label+(reference?" · 안내판":"");
    $("floor-dialog-title").textContent=heading;
    // 도면 확대 보기 실행
    enlarge.onclick = () => {
      floorOpener=enlarge;
      $("floor-dialog-title").textContent=heading;
      $("floor-dialog-content").append(floorSection);
      floorDialog.showModal();
    };
    controls.replaceChildren();
    // 도면 보기 선택 버튼 생성
    function option(label,handler,pressed) {
      const button=action(label,handler);
      if (pressed!==undefined) button.setAttribute("aria-pressed",String(pressed));
      controls.append(button);
    }
    const stacked = active?.schematic?.stack || active?.schematic?.frame;
    if (stacked) {
      const degrees=Math.abs(stacked.turn)||180;
      option(degrees+"° "+(indoor ? "지도 방향으로 보기" : "실내 방향으로 보기"),()=>{
        const query=input.value;
        orientations.set(owner,!indoor);
        open(code,owner,mode,selected?.id);
        input.value=query;
        input.oninput();
        controls.querySelector("button").focus({preventScroll:true});
      });
      const hint=active.schematic.interior || active.schematic.openings?.length ? "청록색 호는 문, 원은 회전문입니다. 열리는 방향은 현장에서 확인하세요." :
        stacked.approximate ? "1층 기준 근사 배치 · 층별 외곽이 다를 수 있습니다." :
        active.schematic.frame ? "1층 기준 배치 · 방향과 구획은 안내용입니다." : "1층 기준 배치 · 파랑은 계단, 하늘색은 복도입니다.";
      controls.append(html("small",(indoor?"실내 방향":"지도 방향")+" · "+hint));
    }
    if (centres) {
      // 표시 대상과 보기 방식 변경
      const change=(next,view)=>{
        const chosen=selected?.owner===next || view==="network" ? selected?.id : "";
        open(code,next,view,chosen);
      };
      option("연결도",()=>change(owner,"network"),!!network);
      option("E센터 36동",()=>change(88,"single"),!network && owner===88);
      option("CNS센터 37동",()=>change(87,"single"),!network && owner===87);
      const note=code==="B2"?"피난도에 호실 번호가 없어 복도와 계단만 표시합니다.":
        code==="B1"?"주차 구역이 포함된 배치도입니다. 보행 연결은 현장 표지를 확인하세요.":
        "↔ 건물 연결부 · EV 승강기 · 하늘색 복도 · 3~6층 자료 미확인";
      controls.append(html("small",note));
    }
    if (science) {
      option("연결도",()=>open(code,owner,"network",selected?.id),!!network);
      for(const id of scienceIds) {
        option(buildings.get(id).number+"동",()=>open(code,id,"single",
          (selected?.owner??owner)===id?selected?.id:""),!network && owner===id);
      }
      controls.append(html("small",code==="1F"?"61동 ↔ 62동 · 사선 복도":
        "31동 ↔ 32동 ↔ 51동 ↔ 61동 ↔ 62동 · 연결부에 계단이 있습니다."));
    }
    if (combined) {
      option("연결도",()=>open(code,owner,"all",selected?.level===code?selected.id:""),!!active.wings);
      for (const id of group) option(buildings.get(id).number+"동",()=>open(code,id,"single",
        selected?.owner===id ? selected.id : ""),!active.wings && id===owner);
    }
    if (group) {
      const first = group===groups[0];
      controls.append(html("small", (first?"21동 ↔ 22동 ↔ 23동 · 2~5층":"25동 ↔ 26동 ↔ 27동 · 1~5층")+
        " 연결 복도　|　구름다리 23동 3층 ↔ 25동 2층"));
    }
    if (directory) {
      option("기본 도면",()=>open(code,owner,"single",selected?.id),!reference);
      option("안내판 판독도",()=>open(code,owner,"directory",selected?.id),!!reference);
      if (reference) controls.append(html("small","안내판에서 확인한 구획입니다. 실제 축척과 다르며 길안내는 기본 도면을 사용합니다."));
    }
    const levelsOnRoute = new Map();
    for (const leg of floorRoute) {
      if (leg.grid && !levelsOnRoute.has(leg.floor)) levelsOnRoute.set(leg.floor,leg.grid);
    }
    const planStops=new Map();
    for (const leg of floorRoute) {
      if (!leg.diagram || !buildings.get(leg.grid)?.floors[leg.floor]) continue;
      const family = groupFor(leg.grid);
      const shared = family && family.every(id=>layoutAt(id,leg.floor));
      const centreLeg = [87,88].includes(leg.grid);
      const key=(centreLeg ? "centres" : shared ? family.join("-") : leg.grid)+"/"+leg.floor;
      if (!planStops.has(key)) planStops.set(key,{id:leg.grid,level:leg.floor,shared,meters:0});
      planStops.get(key).meters += leg.walking_m || 0;
    }
    if (planStops.size && floorRoute.some(s=>s.grid===owner)) {
      for (const {id,level,shared,meters} of planStops.values()) {
        const prefix=[87,88].includes(id) ? "E·CNS" : shared ? (id>=20 && id<=22 ? "2공" : "1공") : buildings.get(id).number+"동";
        option(prefix+" "+buildings.get(id).floors[level].label+" 경로"+(meters >= 0.5 ? " · 약 "+formatDistance(meters) : ""),
          ()=>open(level,id,shared?"all":"network"),level===code && ([87,88].includes(id) ? centres && !!network : id===owner || shared && groupFor(id)===group));
      }
    } else if ([23,24,28,49,30].includes(owner) && levelsOnRoute.size>1) {
      for (const [level,id] of levelsOnRoute) {
        const meters = floorRoute.filter(s=>s.floor===level).reduce((sum,s)=>sum+(s.walking_m || 0),0);
        option(level[0]+"층 경로"+(meters >= 0.5 ? " · 약 "+formatDistance(meters) : ""),()=>open(level,id,"network"),level===code);
      }
    }
    const here = floorRoute.filter(leg=>leg.through_plan && leg.grid===owner && leg.floor===code);
    if (here.length && !reference) {
      const labels = [...new Set(here.flatMap(leg=>[leg.start_label,leg.door_label,
        leg.transfer && "계단 연결 "+(leg.transfer.startsWith("B")?"지하 "+leg.transfer.slice(1):leg.transfer.slice(0,-1))+"층",leg.end_label]).filter(Boolean))];
      if (labels.length) controls.append(html("small",labels.join(" · ")));
    }
    controls.hidden=!controls.childElementCount;
    levels.replaceChildren();
    for (const level of Object.keys(current.floors).sort((a,b)=>levelNumber(b)-levelNumber(a))) {
      const button=action(current.floors[level].label,()=>open(level,owner,network?"network":mode==="single"?"single":"all"));
      button.dataset.floor=level;
      levels.append(button);
    }
    input.placeholder=centres?"두 센터의 호실 번호 또는 시설명":group?"두 공학관 호실 번호 또는 이 층 시설명":"호실 번호 또는 시설명";
    let selected;
    input.value = "";
    enlarge.hidden = !active;
    for (const button of levels.children) button.setAttribute("aria-pressed", String(button.dataset.floor === code));
    // 도면에서 지정한 호실 선택
    const select = item => {
      selected = item;
      const destination = item?.kind === "room" && facilityRows.find(place => place.building === (item.owner ?? owner) &&
        place.floor === (item.level ?? code) && place.room === item.id &&
        (place.has_route_node || window.campusDiscovery.route_buildings?.includes(place.building)));
      roomRoute.textContent = destination?.has_route_node ? "이 호실까지 길안내" :
        Number.isInteger(destination?.id) ? "이 호실을 목적지로 선택" : "이 건물로 길안내";
      roomRoute.hidden = !destination || state.selected?.id === destination.id;
      // 선택한 호실의 길안내 요청
      roomRoute.onclick = () => {
        if (floorDialog.open) floorDialog.close();
        choose(destination);
        $("route-consent").focus({preventScroll:true});
      };
      status.textContent = [item?.wing && item.kind==="room" ? item.wing+"동 "+(buildings.get(item.owner)?.floors[item.level]?.label || item.level) : "", item?.id && item.kind === "room" ? item.id : "", item?.kind === "room"
        ? floorRooms.find(space => space.number === item.id)?.name : item?.name,
        item?.kind === "room" && (active?.trace || active?.schematic) && !item.shape ? "방 경계 확인 필요" : "",
        item?.wing && destination && !destination.has_route_node ?
          (Number.isInteger(destination.id) ? "건물 출입구 기준 안내" : "도면 표기 호실 · 소속 건물까지만 안내") : "",
        item?.note,
        item?.kind === "restroom" && !item.shape ? "위치 확인 · 경계 미확인" : "",
        item && item.kind !== "access" && item.kind !== "room" && item.kind !== "restroom" && !item.shape ? "공간 경계 확인 필요" : "",
        item?.entranceEvidence ? item.entranceEvidence + "에서 문 위치 확인" : ""].filter(Boolean).join(" · ");
      for (const feature of floorSection.querySelectorAll("[data-feature]")) {
        feature.setAttribute("aria-pressed", String(feature.dataset.feature === (vector.contains(feature) ? item?.zoneId || item?.id : item?.id)));
        if (feature.dataset.feature === (vector.contains(feature) ? item?.zoneId || item?.id : item?.id) && vector.contains(feature) && floorZoom>100) {
          const rect=feature.getBoundingClientRect(), view=vector.parentElement, frame=view.getBoundingClientRect();
          view.scrollBy(rect.left+rect.width/2-frame.left-frame.width/2,rect.top+rect.height/2-frame.top-frame.height/2);
        }
      }
    };
    const unlocated = active?.schematic?.unlocated || {};
    // 호실 위치 표시용 마커 생성
    const markerFor = id => {
      const f=active?.features.find(f=>f.id===id || f.aliases?.includes(id));
      return !f || f.id===id ? f : {...f,id,zoneId:f.id};
    };
    // 도면에 표시할 호실 목록 구성
    const listRooms = () => {
      const term = normalize(input.value.trim()).replace(/(\d[a-z]?)호(?:실)?$/, "$1");
      const spaces = new Map(floorRooms.filter(space=>!reference || active.features.some(f=>f.id===space.number)).map(space => [space.number, space]));
      for (const marker of active?.schematic?.features || []) {
        if (marker.kind === "room" && !spaces.has(marker.id)) spaces.set(marker.id, {number: marker.id, name: ""});
      }
      const options = [...spaces.values()].filter(space => normalize(space.number + " " + space.name).includes(term));
      const rows = options.map(space => {
        const marker = markerFor(space.number);
        const label = [marker?.wing ? marker.wing+"동" : "", space.number, space.name].filter(Boolean).join(" · ");
        const row = html("li");
        if (marker) {
          const suffix = marker.zoneId && marker.note ? " · "+marker.zoneId+" 구역만 확인" : "";
          const button = action(label+suffix, () => select(marker));
          button.dataset.feature = marker.id;
          button.setAttribute("aria-pressed", String(selected?.id === marker.id));
          row.append(button);
        } else row.textContent = label + " · " + (unlocated[space.number] || "위치 미등록");
        return row;
      });
      for (const marker of active?.features || []) {
        if (marker.kind === "room" || marker.kind === "corridor" || !normalize(marker.name).includes(term)) continue;
        const row = html("li");
        const button = action(marker.name, () => select(marker));
        button.dataset.feature = marker.id;
        button.setAttribute("aria-pressed", String(selected?.id === marker.id));
        row.append(button);
        rows.push(row);
      }
      if (term.length >= 3) {
        for (const link of linkedRooms) {
          const facility=centres && facilityRows.find(p=>p.building===link.id && p.floor===link.level && p.room===link.room);
          if (!normalize(link.room+" "+(facility?.name || "")).includes(term)) continue;
          const row=html("li");
          row.append(action(link.number+"동 "+link.label+" · "+link.room+(facility?.name ? " · "+facility.name : ""),
            ()=>open(link.level,link.id,"all",link.room)));
          rows.push(row);
        }
      }
      if (!rows.length) rows.push(html("li", "이 층에서 일치하는 공간을 찾지 못했습니다."));
      results.replaceChildren(...rows);
    };
    // 선택한 도면 요소 그리기
    const draw = id => {
      const stackKey = centres && network ? "ec" : network ? "network-"+scienceIds.length : owner;
      const keepView = stacked && lastStack === stackKey;
      const viewport = vector.parentElement;
      const scroll = [viewport.scrollLeft, viewport.scrollTop];
      lastStack = stacked ? stackKey : undefined;
      vector.replaceChildren();
      if (!keepView) setFloorZoom(100);
      const drawing = active && FloorPlan.drawVector(active, heading, select);
      vector.hidden = !drawing;
      if (drawing) {
        vector.append(drawing);
        FloorPlan.fitRoomLabels(drawing);
        if (!reference) FloorPlan.showRoute(drawing, active, floorRoute);
      }
      if (keepView) viewport.scrollTo(...scroll);
      select(markerFor(id));
      if (!drawing) status.textContent = "등록된 도면이 없습니다.";
      else if (id && !selected) status.textContent = id + " · " + (unlocated[id] || "도면 위치 미등록");
      else if (!selected && active.features.some(item => item.kind === "room")) {
        status.textContent = drawing?.querySelector("[data-node]") ?
          (drawing.querySelector('[data-estimated="true"]') ? "주황 마름모는 추정 위치입니다. " : "") +
          "문 아이콘을 누르면 출입구 이름과 노드 번호가 표시됩니다." :
          "작은 호실 번호는 확대하거나 아래에서 검색하세요.";
      }
      listRooms();
    };
    input.oninput = listRooms;
    // 호실 입력란 키보드 선택 처리
    input.onkeydown = event => {
      if (event.key === "Enter") results.querySelector("button")?.click();
    };
    // 현재 도면 위 경로선 다시 그리기
    refreshFloorRoute = () => {
      if (!reference && active && vector.firstElementChild) FloorPlan.showRoute(vector.firstElementChild, active, floorRoute);
    };
    draw(target);
  };
  open(codes.includes(initial) ? initial : codes.includes("1F") ? "1F" : codes[0],building.id,"all",room);
}

// 정렬용 층 번호 계산
function levelNumber(label) {
  return label.startsWith("B") ? -parseInt(label.slice(1),10) : parseInt(label,10);
}

// 동작 버튼과 콜백 연결
function action(text, callback) {
  const element = html("button", text);
  element.type = "button";
  element.onclick = callback;
  return element;
}

// 장소의 메뉴 항목 표시
function showMenu(place) {
  const panel = $("detail-menu");
  panel.hidden = place.kind !== "restaurant" || !place.menu.length;
  panel.replaceChildren();
  if (panel.hidden) return;
  const list = html("ul");
  const money = {market: "시가", unlisted: "가격 미기재", unverified: "가격 재확인 중"};
  const term = normalize(state.query);
  const matches = new Set((place.matching_menu || []).map(item => item.name));
  // 검색과 일치하는 메뉴를 우선 배치
  const priority = item => matches.has(item[0]) || (term && normalize(item[0]).includes(term)) ? 1 : 0;
  const eligible = [...place.menu].sort((a,b) => priority(b) - priority(a));
  const items = eligible.slice(0,8);
  for (const [item, price, status, label] of items) {
    const row = html("li");
    row.append(html("span", item), html("span", label || (status === "fixed" ? formatPrice(price) : money[status])));
    list.append(row);
  }
  panel.append(html("h3", "메뉴"), list);
  if (eligible.length > items.length) {
    const rest = html("details");
    rest.append(html("summary", "메뉴 " + (eligible.length - items.length) + "개 더 보기"));
    const remaining = html("ul");
    for (const [item, price, status, label] of eligible.slice(items.length)) {
      const row = html("li");
      row.append(html("span", item), html("span", label || (status === "fixed" ? formatPrice(price) : money[status])));
      remaining.append(row);
    }
    rest.append(remaining);
    panel.append(rest);
  }
}

// 장소 선택 후 상세와 지도 갱신
function choose(place, pan = true) {
  state.selected = place;
  markResult(place);
  $("place-detail").hidden = false;
  if (mobileSheetQuery.matches) state.resultsOpen = true;
  syncMobileSheet();
  $(mobileSheetQuery.matches ? "detail-content" : "place-detail").scrollTop = 0;
  $("detail-category").textContent = place.category;
  window.VisitorTools?.selected(place);
  $("detail-name").textContent = place.name;
  $("detail-location").textContent = place.kind === "restaurant" ?
    [restaurantLocation(place), place.address].filter(Boolean).join(" / ") : facilityLocation(place);
  const description = place.introduction?.text || place.description;
  $("detail-description").textContent = description || "";
  $("detail-description").hidden = !description;
  $("detail-introduction-sources").replaceChildren(...(place.introduction?.sources || []).map(source => {
    const link = html("a", source.title);
    link.href = source.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  }));
  $("detail-match").textContent = place.recommendation_reason || "";
  $("detail-match").hidden = !place.recommendation_reason;
  const access = $("detail-access");
  const features = CampusAccess.describe(buildings.get(place.building)?.number);
  access.hidden = !features;
  access.replaceChildren();
  if (features) {
    const link = html("a", CampusAccess.source.title);
    link.href = CampusAccess.source.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    access.append("학교 안내 · " + features + " ", link);
  }
  const hours = $("detail-hours");
  hours.hidden = place.kind !== "restaurant";
  hours.replaceChildren();
  if (!hours.hidden) {
    if (place.partner) {
      const p = place.partner;
      hours.append(html("p", "총학생회 제휴 혜택 · " + p.benefit));
      if (p.conditions) hours.append(html("p", "유의사항 · " + p.conditions));
      if (p.warning) hours.append(html("p", p.warning));
      hours.append(html("p", p.source + " · 유효기간 미기재, 방문 전 확인해 주세요."));
    }
    hours.append(html("p", "운영시간 · " + (place.operating_hours || "정보 미등록")));
    if (place.phone) hours.append(html("p", "전화 · " + place.phone));
  }
  showMenu(place);
  const buttons = $("detail-actions");
  buttons.replaceChildren();
  $("external-map-status").textContent = "";
  if (place.kind === "restaurant") {
    showFloor(null, "", "", buttons);
    const link = html("a", "네이버 지도에서 보기", "primary-action");
    link.href = /^https:\/\/(?:naver\.me|(?:map|m\.map|place)\.naver\.com)\//i.test(place.link || "") ?
      place.link : "https://map.naver.com/p/search/" + encodeURIComponent([place.name, place.address].filter(Boolean).join(" "));
    link.target = "_blank";
    link.rel = "noopener";
    link.addEventListener("click", checkExternalMap);
    buttons.append(link);
    if (place.point && ["business_register_store", "name_and_road_address"].includes(place.location)) {
      const walk = html("a", "네이버 지도 앱 도보 길찾기", "primary-action native-directions");
      const [dlat, dlng] = place.point;
      const params = new URLSearchParams({dlat, dlng, dname:place.name,
        appname:location.protocol === "file:" ? "https://skkumap.isefour.duckdns.org/" : location.origin});
      walk.href = "nmap://route/walk?" + params;
      walk.addEventListener("click", event => {
        if (checkExternalMap(event)) {
          $("external-map-status").textContent = "앱이 열리지 않으면 네이버 지도에서 보기를 이용해 주세요.";
        }
      });
      buttons.append(walk);
    }
  } else {
    const building = buildings.get(place.building);
    const wings = footprints.find(entry => entry.places.length > 1 && entry.places.some(value => value.id === building?.id));
    if (wings) {
      const select = html("select", "", "detail-building-wing");
      select.setAttribute("aria-label", "연결된 건물 선택");
      select.replaceChildren(...wings.places.map(value => new Option(value.name, value.id)));
      select.value = building.id;
      // 선택한 동으로 상세 정보 변경
      select.onchange = () => choose(wings.places.find(value => value.id === Number(select.value)), false);
      buttons.append(select);
    }
    showFloor(building, place.floor, place.room, buttons);
    if (!Object.keys(building?.floors || {}).length) buttons.append(html("span", "등록된 층별 도면 없음"));
  }
  selectedLayer.clearLayers();
  if (place.point) {
    if (place.kind === "restaurant") {
      L.circleMarker(place.point, {radius: 11, fill: true, fillColor:"#a6502e", fillOpacity:.94, color:"#fff",
        weight:2.5, interactive:false}).addTo(selectedLayer);
    } else {
      for (const entry of footprints.filter(entry => entry.places.some(value => value.id === place.building))) {
      L.polygon(entry.rings, {pane:"campus-buildings", className:"selected-footprint", fillOpacity:.32,
          weight:2.1, interactive:false}).addTo(selectedLayer);
      }
    }
    if (pan && mobileSheetQuery.matches) {
      const offset = sheetHeights()[1] / 2;
      map.panTo(map.unproject(map.project(place.point).add([0,offset])), {animate:false});
    } else if (pan) map.panTo(place.point, {animate:false});
  }
  renderBuildingLabels();
}

// 외부 지도 연결 상태 확인
function checkExternalMap(event) {
  if (navigator.onLine) {
    $("external-map-status").textContent = "";
    return true;
  }
  event.preventDefault();
  $("external-map-status").textContent = "지도 서비스를 불러올 수 없습니다. 네트워크 연결을 확인해 주세요.";
  return false;
}

// 선택한 결과 표시
function markResult(place) {
  const key = place && place.kind + "/" + place.id;
  const list = $("discovery-results");
  for (const item of list.querySelectorAll("[data-map-selection]")) {
    if (item.dataset.place !== key) item.remove();
  }
  const items = [...list.querySelectorAll("[data-place]")];
  if (place?.kind === "restaurant" && state.mode === "restaurant" &&
      !items.some(item => item.dataset.place === key) && resultRows().some(row => row.id === place.id)) {
    const selected = resultButton(place);
    selected.dataset.mapSelection = "true";
    list.prepend(selected);
    items.unshift(selected);
  }
  for (const item of items) item.setAttribute("aria-current", String(item.dataset.place === key));
}

// 시설·식당·투어 탭 전환
function setMode(mode) {
  window.VisitorTools?.cancelSearch();
  window.VisitorTools?.clearMealFilters();
  window.VisitorTools?.resetConversation();
  state.mode = mode;
  $("tour-start").hidden = false;
  $("tour-status").textContent = "";
  state.resultsOpen = mode === "tour";
  mobileSheetLevel = 0;
  $("toggle-restaurant-filters").setAttribute("aria-expanded", "false");
  state.serviceResults = null;
  state.query = "";
  state.limit = pageSize;
  $("result-panel").scrollTop = 0;
  if (mode === "facility") state.area = null;
  $("place-query").value = "";
  clearDetail();
  render();
  if (mode === "restaurant" && !$("ai-search").checked) window.VisitorTools?.applyMealFilters();
}

// 시설 탭으로 전환 후 전체 지도 표시
$("facility-tab").onclick = () => {setMode("facility"); wholeMap();};
// 식당 범위를 초기화하고 식당 탭 열기
$("restaurant-tab").onclick = () => {state.area = null; setMode("restaurant"); wholeMap();};
$("close-detail").onclick = clearDetail;
// 패널을 접고 캠퍼스 전체 표시
$("map-home").onclick = () => {collapseForMap(); wholeMap();};
// 목록 표시 상태 전환
$("toggle-results").onclick = () => {state.resultsOpen = !state.resultsOpen; renderListToggle();};
// 식당 상세 필터 표시 전환
$("toggle-restaurant-filters").onclick = event => {
  const button = event.currentTarget;
  button.setAttribute("aria-expanded", String(button.getAttribute("aria-expanded") !== "true"));
};
// 건물 이름표 표시 전환
$("map-building-labels").onclick = event => {
  const button = event.currentTarget;
  button.setAttribute("aria-pressed", String(button.getAttribute("aria-pressed") !== "true"));
  renderBuildingLabels();
};
// 현재 검색창의 질문 제출
$("place-search").onsubmit = event => {
  event.preventDefault();
  if (mobileSheetQuery.matches) $("place-query").blur();
  state.resultsOpen = true;
  state.serviceResults = null;
  state.query = $("place-query").value.trim();
  window.VisitorTools?.cancelSearch();
  state.limit = pageSize;
  $("result-panel").scrollTop = 0;
  clearDetail();
  render();
  const ai = $("ai-search");
  window.VisitorTools?.submitSearch(ai.checked && !ai.disabled);
};
// AI 검색 선택 변경 처리
$("ai-search").onchange = () => {
  window.VisitorTools?.cancelSearch();
  window.VisitorTools?.clearMealFilters();
  window.VisitorTools?.resetConversation();
  state.serviceResults = null;
  render();
  if (!$("ai-search").checked) window.VisitorTools?.applyMealFilters();
};
// 입력에 맞춰 검색 상태 갱신
$("place-query").oninput = () => {
  state.serviceResults = null;
  window.VisitorTools?.cancelSearch();
  state.query = $("place-query").value.trim();
  state.resultsOpen = Boolean(state.query);
  state.limit = pageSize;
  $("result-panel").scrollTop = 0;
  clearDetail();
  render();
};
for (const button of $("facility-quick").querySelectorAll("[data-query]")) {
  // 예시 질문을 입력하고 검색 실행
  button.onclick = () => {
    $("place-query").value = button.dataset.query;
    $("place-search").requestSubmit();
  };
}
// 오늘의 학식 요청
$("today-cafeteria").onclick = () => {
  $("place-query").value = "";
  state.query = "";
  clearDetail();
  window.VisitorTools?.showSchoolMeals();
};
// 식사 출발지 설정
function setMealOrigin(value) {
  $("origin").value = value;
  state.serviceResults = null;
  const building = buildings.get(Number(value));
  state.origin = value === "map" ? map.getCenter() : building?.point || center;
  state.originLabel = value === "map" ? "현재 지도의 중심" : buildingName(building) || "삼성학술정보관";
  state.area = null;
  state.limit = pageSize;
  clearDetail();
  render();
}

// 출발지 선택 변경 반영
$("origin").onchange = event => {
  const value = event.target.value;
  if (value === "gps") {
    window.VisitorTools?.useMealLocation();
    return;
  }
  setMealOrigin(value);
  refreshRestaurantFilters();
};

// 식당 필터와 결과 갱신
function refreshRestaurantFilters() {
  if (!$("ai-search").checked) state.serviceResults = null;
  clearDetail();
  render();
  if (!$("ai-search").checked) window.VisitorTools?.applyMealFilters();
}

// 음식 분류 변경 반영
$("food-category").onchange = event => {
  state.category = event.target.value;
  refreshRestaurantFilters();
};
// 예산 변경 반영
$("food-budget").onchange = event => {
  state.budget = event.target.value ? Number(event.target.value) : null;
  refreshRestaurantFilters();
};
for (const id of ["meal-limit", "meal-dining", "meal-legs"]) {
  $(id).onchange = refreshRestaurantFilters;
}
// 미확정 위치 포함 여부 반영
$("include-address").onchange = event => {state.includeUnknown = event.target.checked; clearDetail(); render();};
// 주변 식당 검색 시작
$("near-here").onclick = () => {
  const mapCenter = map.getCenter();
  state.area = map.getBounds();
  state.origin = mapCenter;
  state.originLabel = "현재 지도의 중심";
  $("origin").value = "map";
  setMode("restaurant");
  refreshRestaurantFilters();
};
// 다음 페이지 결과 추가
$("show-more").onclick = () => {state.limit += pageSize; render();};
map.on("zoomend resize", () => {
  foodLayer.clearLayers();
  if (state.mode === "restaurant") foodPins(resultRows());
});
new ResizeObserver(() => map.invalidateSize({animate:false})).observe(map.getContainer());
render();
