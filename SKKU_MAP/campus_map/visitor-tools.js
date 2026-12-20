"use strict";

window.VisitorTools = (() => {
  const served = location.protocol === "http:" || location.protocol === "https:";
  const byNumber = new Map(buildingRows.map(row => [row.number,row]));
  const routeBuildings = new Set(window.campusDiscovery.route_buildings ||
    buildingRows.filter(row => row.approachNode != null).map(row => row.id));
  const tourPlaces = [];
  const routeLayer = L.layerGroup().addTo(map);
  const stepLayer = L.layerGroup().addTo(map);
  const tourLayer = L.layerGroup().addTo(map);
  const answerPins = L.layerGroup().addTo(map);
  map.createPane("walking-route").style.zIndex = "480";
  let request, routeRequest, routeBounds, routeVersion = 0, tourIndex = 0;
  let routeDestination = {};
  let previousAIQuestion = "";
  let previousRecommendationIds = [];
  let mealRequest, mealFilterKey;

  // 방문자 API에 요청을 보내고 응답 처리
  async function api(path, data, signal) {
    const options = data === undefined ? {} : {
      method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)
    };
    const usesAI = data?.use_ai === true;
    const attempts = usesAI ? 1 : 2;
    for (let attempt = 0; attempt < attempts; attempt++) {
      signal?.throwIfAborted();
      const deadline = AbortSignal.timeout(usesAI ? 10000 : path.startsWith("cafeteria?") ? 6500 : 3500);
      const attemptSignal = signal ? AbortSignal.any([signal, deadline]) : deadline;
      try {
        const response = await fetch("/api/" + path, {...options, signal:attemptSignal});
        if (attempt + 1 < attempts && [502,503,504].includes(response.status)) {
          await response.body?.cancel();
          continue;
        }
        const result = await response.json();
        if (!response.ok) throw Error(result.error || "요청을 처리하지 못했습니다.");
        return result;
      } catch (error) {
        signal?.throwIfAborted();
        if (!(error instanceof TypeError || error instanceof SyntaxError || deadline.aborted)) throw error;
        if (attempt + 1 === attempts) throw Error("연결이 잠시 끊겼습니다. 같은 화면에서 다시 시도해 주세요.");
      }
    }
  }

  // 진행 중인 검색 요청 취소
  function cancelSearch() {
    request?.abort();
    request = null;
    $("service-search-status").textContent = "";
    $("ai-answer").hidden = true;
    answerPins.clearLayers();
  }

  // 선택한 식사 검색 조건 수집
  function mealOptions() {
    const options = {};
    for (const [key,id] of [["limit_minutes","meal-limit"],["dining_minutes","meal-dining"],["legs","meal-legs"]]) {
      const value = $(id).value.trim();
      if (value) options[key] = key === "legs" ? Number(value) : value;
    }
    if (state.budget !== null) options.max_price = state.budget;
    const mode = $("origin").value;
    if (mode === "map" || (mode === "gps" && state.originLabel === "현재 위치")) {
      const origin = L.latLng(state.origin);
      options.origin = {kind:"gps",latitude:origin.lat,longitude:origin.lng};
    } else {
      const selected = buildings.get(Number(mode)) || byNumber.get("48");
      if (selected?.approachNode) options.origin = {kind:"named",node_id:selected.approachNode};
    }
    return options;
  }

  // 답변 문구와 관련 동작 표시
  function showAnswer(text, buttons = [], sources = []) {
    $("ai-answer").hidden = false;
    const [summary, ...details] = text.trim().split(/(?<=[.!?])\s+|\n+/);
    $("answer-text").textContent = summary;
    $("answer-details").replaceChildren(...details.map(item => html("li", item)));
    $("answer-menu").replaceChildren();
    $("answer-places").replaceChildren(...buttons);
    $("answer-sources").replaceChildren(...sources.map(item => {
      const link = html("a", item.title);
      link.href = item.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      return link;
    }));
    state.resultsOpen = true;
  }

  // 표 형식 검색 결과 그리기
  function showAnswerTable({columns, rows}) {
    if (!rows.length) return;
    const table = html("table", "", "answer-table");
    table.setAttribute("aria-label", "답변 상세");
    const header = table.createTHead().insertRow();
    header.append(...columns.map(label => {
      const cell = html("th", label);
      cell.scope = "col";
      return cell;
    }));
    const body = table.createTBody();
    for (const row of rows) {
      body.insertRow().append(...row.map(value => html("td", String(value))));
    }
    const wrapper = html("div", "", "answer-table-scroll");
    wrapper.append(table);
    $("answer-menu").append(wrapper);
  }

  // 식사 출발지 선택 요소 생성
  function mealOriginControl(question) {
    const active = $("origin").value;
    const select = html("select");
    const label = html("label", "출발 건물 바꾸기", "answer-meal-origin");
    const choices = [...$("origin").options].filter(option =>
      option.value === "default" || buildings.get(Number(option.value))?.approachNode);
    if (!choices.some(option => option.value === active)) {
      const current = new Option(state.originLabel, active, true, true);
      current.disabled = true;
      select.add(current);
    }
    select.append(...choices.map(option => option.cloneNode(true)));
    select.value = active;
    // 새 출발지 선택을 식사 검색에 반영
    select.onchange = () => {
      setMealOrigin(select.value);
      return searchServer(true, question, true);
    };
    label.append(select);
    return label;
  }

  // 안내된 층의 도면으로 이동
  function focusAnswerFloor({building, floor, feature, place}) {
    choose(place || {...building, floor});
    const opener = $("detail-actions").querySelector(".floor-detail-link");
    if (opener && !opener.hidden && !$("floor-dialog").open) opener.click();
    if (place) return;
    const search = $("floor-room-query");
    search.value = feature === "restroom" ? "화장실" : "";
    search.dispatchEvent(new Event("input"));
    $("floor-room-results").querySelector("button")?.click();
  }

  // 이름 기반 길안내의 미리보기 사용 또는 경로 요청
  async function showNamedRoute(origin, destination, preference, preview, guideText, entrances = {}) {
    choose(destination, false);
    const version = routeVersion;
    const controller = new AbortController();
    routeRequest = controller;
    $("route-controls").hidden = false;
    $("route-status").textContent = origin.name + "에서 출발하는 경로를 계산하고 있습니다.";
    try {
      const result = preview || await api("route", {mode:"named", origin_building_id:origin.id,
        kind:"building", id:destination.id, preference, ...entrances}, controller.signal);
      if (version !== routeVersion) return;
      const options = entrances;
      if (options.destination_room || options.destination_floor && !options.destination_entrance_id) {
        routeDestination = {through_plan:true, destination_room:options.destination_room,
          destination_floor:options.destination_floor};
      }
      showRoute(result);
      const sections = [origin.name + " → " + destination.name, "약 " + result.minutes + "분"];
      if (result.through_plan) sections[1]="도면 기준 예상 동선";
      else if (result.map_estimated) sections[1]="도면 기준 예상 동선";
      else if (result.indoor_distance_m) sections.push("실내 " + formatDistance(result.indoor_distance_m));
      if (result.outdoor_distance_m) sections.push("실외 " + formatDistance(result.outdoor_distance_m));
      if (!result.through_plan && preference === "rain" && !result.indoor_distance_m && result.outdoor_distance_m) {
        sections.push("이 경로에 이용할 수 있는 등록 실내 구간이 없습니다");
      }
      $("answer-text").textContent = sections.join(" · ");
      const departure = result.origin?.access_point;
      const arrival = (["entrance", "indoor_segment"].includes(result.access_point?.kind) ||
        (destination.number === "48" && result.access_point?.kind === "outdoor_approach")) ? result.access_point?.name : "";
      $("answer-details").replaceChildren(...[
        departure && "출발 · " + departure, ...(!guideText ? result.transitions || [] : []), arrival && "도착 · " + arrival, guideText, !guideText?.includes(result.approach_note) && result.approach_note,
      ].filter(Boolean).map(text => html("li", text)));
    } catch (error) {
      if (version === routeVersion) $("route-status").textContent = error.message;
    } finally {
      if (routeRequest === controller) routeRequest = null;
    }
  }

  // 출발·도착 장소 변경 요소 생성
  function namedRouteControls({origins, destinations, preference, guideText, entrances}) {
    // 장소 후보 선택 상자 구성
    function select(places, label) {
      const field = document.createElement("select");
      field.setAttribute("aria-label", label);
      field.replaceChildren(...places.map(place => new Option(place.name, String(place.id))));
      return field;
    }
    const from = select(origins, "출발 건물");
    const to = select(destinations, "도착 건물");
    const trigger = action(entrances?.indoor_segment ? "실내 연결 구간 보기" : "교내 도보 경로 보기", () => showNamedRoute(
      origins[from.selectedIndex], destinations[to.selectedIndex], preference, undefined, guideText, entrances));
    return [...(origins.length > 1 ? [from] : []), ...(destinations.length > 1 ? [to] : []), trigger];
  }

  // 검색된 장소 마커 표시
  function showAnswerPins(places) {
    const points = places.filter(place => place.point);
    for (const place of points) pin(place, answerPins, false);
    if (points.length) map.fitBounds(L.latLngBounds(points.map(place => place.point)).pad(.2), {maxZoom:18});
  }

  // 교내 시설 답변과 위치 정보 표시
  function showCampusAnswer(result) {
    state.mode = result.query.kind;
    state.serviceResults = result.places;
    $("service-search-status").textContent = result.answer.sources.length ? "출처가 있는 교내 안내" : "지도 자료로 확인";
    const buttons = result.places.map(place => action(place.name, () => choose(place)));
    if (result.floorView) buttons.unshift(action(result.floorView.place ? "호실 도면 보기" : "화장실 도면 보기",
      () => focusAnswerFloor(result.floorView)));
    if (result.namedRoute) buttons.unshift(...namedRouteControls(result.namedRoute));
    showAnswer(result.answer.text, buttons, result.answer.sources);
    render();
    if (result.showPins) showAnswerPins(result.places);
    if (result.floorView) focusAnswerFloor(result.floorView);
    if (result.namedRoute?.origins.length === 1 && result.namedRoute.destinations.length === 1) {
      const {origins, destinations, preference} = result.namedRoute;
      showNamedRoute(origins[0], destinations[0], preference);
    }
  }

  // 식단 카드 생성
  function mealCard(day) {
    const card = html("section");
    card.className = "answer-meal";
    const [start, end] = day.hours;
    card.append(html("h3", day.meal + " · " + day.restaurant),
      html("p", [day.location, (day.hours_label || "평일") + " " + start + "–" + end, day.hours_note].filter(Boolean).join(" · ")));
    if (!day.menus.length) {
      card.append(html("p", day.verified ? "오늘 등록된 메뉴 없음" : "학교 식단을 불러오지 못했습니다."));
      return card;
    }
    const list = html("ul");
    for (const item of day.menus) {
      const row = html("li");
      const line = html("div");
      line.className = "answer-menu-item";
      line.append(html("span", item.name));
      if (Number.isInteger(item.price)) line.append(html("strong", formatPrice(item.price)));
      row.append(line);
      if (item.counter) row.append(html("small", item.counter));
      list.append(row);
    }
    if (day.menus.length > 6) {
      const more = html("details");
      more.append(html("summary", "메뉴 " + day.menus.length + "개 보기"), list);
      card.append(more);
    } else {
      card.append(list);
    }
    return card;
  }

  // 교내 식당의 메뉴 추천 구성
  function cafeteriaRecommendation(days, budget) {
    const menu = days.flatMap(day => day.menus.map(item => ({...item, day})));
    return menu.filter(item => Number.isInteger(item.price) && (budget === null || item.price <= budget) &&
      !/준비\s*중|품절|판매\s*종료|공깃밥|공기밥|음료|추가|만두|탕수육/.test(item.name))
      .sort((left, right) => left.price - right.price)[0];
  }

  // 조회한 식단으로 학식 답변 갱신
  async function updateCafeteriaAnswer(guide) {
    const controller = new AbortController();
    request = controller;
    try {
      const {requests, at, recommend, budget} = guide.cafeteria;
      const results = await Promise.allSettled(requests.map(params =>
        api("cafeteria?" + new URLSearchParams(params), undefined, controller.signal)));
      if (request !== controller) return;
      const days = results.filter(item => item.status === "fulfilled").map(item => item.value);
      const buttons = guide.places.map(place => action(place.name + " 위치", () => choose(place)));
      if (!days.some(day => day.verified)) {
        showAnswer("오늘 학교 식단을 불러오지 못했습니다. 학교 식단 페이지에서 확인해 주세요.",
          buttons, guide.answer.sources);
        return;
      }
      const mealOrder = {"조식":0, "중식":1, "석식":2};
      days.sort((left, right) => mealOrder[left.meal] - mealOrder[right.meal]);
      const clock = at === "now" ? days[0].now : at;
      const current = clock ? days.filter(day => (day.schedule_matches_day ?? day.weekday) &&
        clock >= day.hours[0] && clock < day.hours[1]) : days;
      const available = current.filter(day => day.verified && day.menus.length && (!clock || !day.venue_hours_only));
      const pick = recommend ? cafeteriaRecommendation(available, budget) : null;
      let message = days[0].date + " 학교 식단";
      if (pick) {
        message = "추천 · " + pick.name + " " + formatPrice(pick.price) + " (" + pick.day.restaurant + " " + pick.day.meal + ")";
      } else if (clock && !available.length) {
        message = clock + "에 제공이 확인된 메뉴가 없습니다.";
      } else if (budget !== null) {
        message = formatPrice(budget) + " 이하로 가격이 확인된 추천 메뉴가 없습니다.";
      }
      const visible = clock && current.length ? current : days;
      const links = visible.map(item => ({title: item.restaurant + " " + item.meal + " 원문", url:item.source}));
      showAnswer(message, buttons, [...links, ...guide.answer.sources]);
      if (message !== days[0].date + " 학교 식단") {
        $("answer-details").append(html("li", days[0].date + (clock ? " · " + clock + " 기준" : "")));
      }
      if (results.length !== days.length) $("answer-details").append(html("li", "일부 식단은 연결 문제로 확인하지 못했습니다."));
      $("answer-menu").replaceChildren(...visible.map(mealCard));
    } finally {
      if (request === controller) request = null;
    }
  }

  // 진행 중인 식단 요청과 필터 해제
  function clearMealFilters() {
    mealRequest?.abort();
    mealRequest = null;
    mealFilterKey = null;
    state.mealEstimates = null;
  }

  // 식사 조건을 검색에 반영
  async function applyMealFilters() {
    if (state.mode !== "restaurant" || $("ai-search").checked) return;
    const {max_price, ...meal} = mealOptions();
    const active = [meal.limit_minutes, meal.dining_minutes, meal.legs].some(Boolean);
    const status = $("service-search-status");
    if (!active) {
      if (mealFilterKey || state.mealEstimates) {
        clearMealFilters();
        status.textContent = "";
        render();
      }
      return;
    }
    if (!served) {
      status.textContent = "이동·식사 시간은 실행된 지도에서 계산할 수 있습니다.";
      return;
    }
    const key = JSON.stringify(meal);
    if (mealFilterKey === key) {
      if (mealRequest) status.textContent = "이동·식사 시간 계산 중";
      return;
    }
    clearMealFilters();
    mealFilterKey = key;
    const controller = new AbortController();
    mealRequest = controller;
    state.mealEstimates = new Map();
    status.textContent = "이동·식사 시간 계산 중";
    render();
    try {
      const result = await api("search", {q:"추천", kind:"restaurant", use_ai:false, meal}, controller.signal);
      if (mealRequest !== controller) return;
      state.mealEstimates = new Map(result.places.filter(place => place.meal_estimate)
        .map(place => [place.id, place.meal_estimate]));
      status.textContent = result.message || "";
    } catch (error) {
      if (mealRequest !== controller) return;
      mealFilterKey = null;
      status.textContent = error.message || "이동·식사 시간을 확인하지 못했습니다.";
    }
    mealRequest = null;
    render();
  }

  // 안내 정보 표시
  async function showGuide(guide) {
    showCampusAnswer(guide);
    if (guide.cafeteria?.requests.length) {
      if (served) await updateCafeteriaAnswer(guide);
      else showAnswer("당일 식단은 학교 식단 페이지에서 확인할 수 있습니다.", [], guide.answer.sources);
    }
  }

  // 교내 식단 조회와 표시
  function showSchoolMeals() {
    cancelSearch();
    const guide = StudentSearch.lookup("오늘 학식 메뉴", byNumber);
    if (guide) return showGuide(guide);
    showAnswer("학교 식단 페이지에서 오늘 메뉴를 확인하세요.", [], [
      {title:"학교 자과캠 식단", url:"https://www.skku.edu/skku/campus/support/welfare_11_1.do"},
    ]);
    render();
  }

  // 셔틀과 흡연구역 안내 요청 분기
  function searchCampusAdvisory() {
    const question = $("place-query").value.trim();
    if (state.mode !== "facility" || !question) return false;
    const action = /어디|위치|어떻게|빌리|빌릴|빌려|대여|반납|할\s*(?:수|곳)|쓸\s*(?:수|곳)|뽑을|가능|충전기|보조배터리|충전돼지|스터디룸|노트북존/.test(question);
    if (!served) {
      if (!action) return false;
      const guide = StudentSearch.lookup(question, byNumber);
      if (!guide || guide.namedRoute) return false;
      showGuide(guide);
      return true;
    }
    const advisory = /셔틀|스쿨버스|통학버스|(?:인자|자인)버스|흡연|담배.*피|구름다리|(?:23|25)\s*동.*(?:후문|뒷문|동측\s*통로)|(?:31|32|51|61|62)\s*동.*(?:실내|통로|연결)/.test(question);
    const libraryGuide = /컴넷|북\s*라운지|시네마\s*룸|솦\s*:?\s*공방|셀프\s*스튜디오|랩\s*스페이스|lab\s*space|(?:idea|아이디어)\s*(?:lab|랩)|멀티미디어|스터디\s*(?:룸|실)\s*\d+\s*[-–—−]\s*\d+|(?:디도|도서관|학술정보관|48\s*동).*(?:층별|뭐\s*(?:가\s*)?있|대출|반납|좌석|게이트|영화|상영|qr|컴퓨터|pc|피씨|피시)/i.test(question);
    const study = /팀플|조별|조모임|(?:같이|여럿이)\s*(?:과제|공부|회의)|그룹\s*(?:과제|스터디)|줌|zoom|webex|웨벡스|(?:화상|온라인|비대면)\s*(?:수업|강의|회의|면접)|인강/i.test(question)
      && /곳|자리|공간|장소|어디|스터디룸|노트북존|컴넷/.test(question);
    if (!advisory && !libraryGuide && !study && (!action || resultRows().length)) return false;
    searchServer(false, question);
    return true;
  }

  // 제휴 관련 질문을 일반 검색 API로 전달
  function searchPartners() {
    if (!served || state.mode === "tour" || !/제휴|스꾸패스|skkupass|할인|혜택|총학(?:생회)?(?:업체|식당|카페)|음료수?.{0,5}(무료|서비스|제공)/i.test(state.query.replace(/\s+/g, ""))) return false;
    searchServer(false, state.query);
    return true;
  }

  // 식당 추천 질문의 서버 처리 여부 결정
  function searchMealRecommendation() {
    if (!served || state.mode !== "restaurant") return false;
    const question = $("place-query").value.trim();
    const compact = question.toLowerCase().replace(/\s+/g, "");
    if (!/파는(?:곳|식당|가게)|먹을(?:수있는)?(?:곳|식당)|어디서.*(?:먹|팔)|맛집|(?:추천|골라)(?:해줘|해주세요|해줄래|줘|주세요|줄래)?[?!.]*$/.test(compact)) return false;
    searchServer(false, question);
    return true;
  }

  // 로컬 검색에 결과가 없으면 서버로 재조회
  function searchRegisteredFallback() {
    const question = $("place-query").value.trim();
    if (!served || state.mode === "tour" || !question || resultRows().length) return false;
    searchServer(false, question);
    return true;
  }

  // 검색 본문을 구성하고 응답 유형에 따라 화면 갱신
  async function searchServer(useAI, preset = "", confirmedMealOrigin = false) {
    cancelSearch();
    if (state.mode === "tour") return;
    if (!served) {
      const guide = useAI && StudentSearch.lookup(state.query, byNumber);
      if (guide) return showGuide(guide);
      if ($("meal-settings").open && state.mode === "restaurant") $("service-search-status").textContent = "시간 검색은 실행 서버에서 이용할 수 있습니다.";
      return;
    }
    const options = state.mode === "restaurant" ? {meal:mealOptions(), category:state.category} : {};
    const hasMeal = options.meal && ["limit_minutes","dining_minutes","legs"].some(key => key in options.meal);
    const q = preset || ($("place-query").value.trim() ? $("place-query").value : "");
    if (!q) {
      if (useAI) {
        showAnswer("찾는 시설이나 음식, 예산을 입력해 주세요.");
        renderListToggle();
        $("place-query").focus();
      }
      return;
    }
    const controller = new AbortController();
    request = controller;
    const followUp = useAI && /^\s*(?:그\s*중|그\s*가운데|아까|그\s*결과)/.test(q);
    const span = $("service-search-status");
    const mode = state.mode;
    if (useAI) {
      if (mode === "restaurant" && !state.area) {
        state.includeUnknown = true;
        $("include-address").checked = true;
      }
      showAnswer("등록된 장소에서 답변을 찾고 있습니다.");
      renderListToggle();
    }
    span.textContent = useAI ? "등록된 장소에서 추천을 찾는 중" : "검색 중";
    try {
      let result, networkFallback = false;
      const payload = {q,kind:mode,use_ai:useAI,previous_recommendation_ids:previousRecommendationIds,...options};
      if (followUp && previousAIQuestion) payload.previous_question = previousAIQuestion;
      try {
        result = await api("search",payload,controller.signal);
      } catch (error) {
        if (!useAI || controller.signal.aborted) throw error;
        networkFallback = true;
        result = await api("search",{...payload,use_ai:false},controller.signal);
      }
      if (request !== controller) return;
      const recommendation = result.answer?.recommendation;
      previousRecommendationIds = recommendation ? result.answer.references.map(ref => ref.id) : [];
      if (useAI && !["partner", "partner_detail"].includes(result.analysis.operation) && result.analysis.fallback_reason !== "private_input" &&
          !result.analysis.amenity &&
          !["campus-indoor-guide", "campus-route", "campus-advisory", "campus-room"].includes(result.analysis.source)) {
        const guide = StudentSearch.lookup(q, byNumber);
        if (guide && (!guide.namedRoute || result.match_type === "empty" || networkFallback)) {
          return await showGuide(guide);
        }
        const origins = confirmedMealOrigin ? [] : StudentSearch.mealOrigins(q, byNumber);
        if (origins.length) {
          state.mode = "restaurant";
          // 출발지를 추가한 뒤 재검색
          const retryWithOrigin = place => {
            setMealOrigin(String(place.id));
            return searchServer(useAI, q, true);
          };
          if (origins.length === 1) return await retryWithOrigin(origins[0]);
          state.serviceResults = [];
          span.textContent = "";
          const nearest = /제일\s*가까|가장\s*가까|최단/.test(q);
          const time = q.match(/(\d+)\s*분/)?.[1];
          const price = q.match(/([\d,]+)\s*(천\s*원|원)\s*(안|이하|미만)/);
          const budget = price ? formatPrice(Number(price[1].replaceAll(",", "")) * (price[2].startsWith("천") ? 1000 : 1)) +
            (price[3] === "미만" ? " 미만" : " 이하") : "";
          const conditions = [time && "왕복 이동과 식사 " + time + "분 이내", budget && "메뉴 " + budget].filter(Boolean).join(" · ");
          const rain = /비\s*(?:가?\s*오|를?\s*피)|우천/.test(q) ? " 비를 피할 수 있는 구간은 확인되지 않았습니다." : "";
          const choice = nearest
            ? "어느 동에서 출발할까요? 선택한 동에서 식당까지의 직선거리를 비교합니다." + rain
            : "어느 동에서 출발할까요? 선택한 동을 기준으로 왕복 시간과 식사 조건을 적용합니다.";
          showAnswer(choice, origins.map(place => action(place.name + "에서 출발", () => retryWithOrigin(place))));
          if (!nearest && conditions) $("answer-details").append(html("li", "적용 조건 · " + conditions));
          render();
          return;
        }
      }
      if (useAI && !followUp && !networkFallback && result.analysis.fallback_reason !== "private_input") {
        previousAIQuestion = q;
      }
      const partnerSearch = ["partner", "partner_detail"].includes(result.analysis.operation);
      const answerMode = (useAI || partnerSearch) && ["restaurant", "facility"].includes(result.query.kind) ? result.query.kind : mode;
      if (answerMode !== mode) {
        state.mode = answerMode;
        state.area = null;
        state.category = "";
        state.budget = null;
        $("food-category").value = "";
        $("food-budget").value = "";
      }
      const list = answerMode === "restaurant" ? foodRows : [...buildingRows,...facilityRows];
      const index = new Map(list.map(row => [row.kind + "/" + row.id,row]));
      const localExact = resultRows();
      state.serviceResults = result.places.map(item => {
        const card = index.get(item.kind + "/" + item.id);
        return card && {...card, meal_estimate:item.meal_estimate,
          recommendation_reason:item.recommendation_reason, matching_menu:item.matching_menu, list_price:item.list_price,
          catalog_distance_m:item.catalog_distance_m, catalog_distance_origin:item.catalog_distance_origin};
      }).filter(Boolean);
      if (!hasMeal && !useAI && localExact.some(place => place.room && normalize(place.room) === normalize(state.query))) {
        const present = new Set(state.serviceResults.map(place => place.kind + "/" + place.id));
        state.serviceResults.unshift(...localExact.filter(place => normalize(place.room) === normalize(state.query) &&
          !present.has(place.kind + "/" + place.id)));
      }
      const sources = result.answer?.sources || [];
      const source = result.analysis.fallback_reason === "private_input" ?
        "위치 좌표나 연락처가 포함되어 일반 검색으로 처리했습니다." :
        result.analysis.answer_review === "applied" ? "등록 검색 결과를 AI로 검토했습니다." :
        result.analysis.source === "campus-alias" ? "등록된 교내 별칭" :
        result.analysis.source === "catalog" ? "등록 자료로 확인한 답변" :
        result.analysis.source === "campus-route" ? "등록 보행로로 계산한 경로" :
        result.analysis.source === "campus-indoor-guide" ? "도면·출입 안내 자료" :
        result.analysis.search_expansion ? "등록 검색어 · " + result.analysis.search_expansion :
        sources.length ? "성균관대 공식 안내" : result.analysis.source === "openai" ? "등록 자료로 확인한 AI 추천" :
        networkFallback || result.analysis.fallback_reason ? "일반 검색 결과를 표시합니다." : "";
      const alternative = result.relaxed_conditions?.length ? "완화 조건 · " + result.relaxed_conditions.join(", ") : "";
      span.textContent = [source, useAI ? "" : result.message, alternative].filter(Boolean).join(" · ");
      if (result.answer && (partnerSearch || useAI || recommendation || result.analysis.search_expansion || result.analysis.food_profile ||
          sources.length || result.answer.show_pins || result.answer.named_route ||
          ["campus-access-guide", "campus-room"].includes(result.analysis.source))) {
        const visible = new Map(resultRows().map(place => [place.kind + "/" + place.id, place]));
        const buttons = result.answer.references.flatMap(ref => {
          const place = visible.get(ref.kind + "/" + ref.id);
          const building = place?.kind === "facility" ? buildings.get(place.building) : null;
          const label = building ? place.name + " · " + buildingName(building) : place?.name;
          return place ? [action(label, () => choose(place))] : [];
        });
        showAnswer(result.answer.text, buttons, sources);
        if (recommendation?.can_retry) {
          $("answer-places").append(action("다른 식당 추천", () => searchServer(useAI, q)));
        }
        if (useAI && result.analysis.meal?.limit_minutes) {
          $("answer-places").append(mealOriginControl(q));
        }
        const schoolButtons = (result.answer.secondary_school_meals || []).flatMap(item => {
          const place = index.get(item.kind + "/" + item.id);
          if (!place) return [];
          const price = item.menu.price_label || formatPrice(item.menu.price);
          const menu = item.menu.name + " · " + price;
          return [action(place.name + " · " + menu, () => choose({
            ...place, matching_menu:[item.menu], recommendation_reason:menu,
          }))];
        });
        if (schoolButtons.length) {
          const section = html("section", "", "answer-meal answer-school-meals");
          section.append(html("h3", "학교 식당 참고"), ...schoolButtons);
          $("answer-places").append(section);
        }
        if (result.answer.table) showAnswerTable(result.answer.table);
        if (result.answer.named_route) {
          const route = result.answer.named_route;
          const origins = route.origins.map(id=>buildingRows.find(place=>place.id === id)).filter(Boolean);
          const destinations = route.destinations.map(id=>buildingRows.find(place=>place.id === id)).filter(Boolean);
          if (origins.length && destinations.length) {
            const guideText = result.answer.route_note || (result.analysis.source === "campus-indoor-guide" ? result.answer.text : "");
            const entrances = {origin_entrance_id:route.origin_entrance_id, destination_entrance_id:route.destination_entrance_id,
              indoor_segment:route.indoor_segment, ...route.floor_options};
            $("answer-places").prepend(...namedRouteControls({origins, destinations, preference:route.preference, guideText, entrances}));
            if (route.preview && origins.length === 1 && destinations.length === 1) {
              showNamedRoute(origins[0], destinations[0], route.preference, route.preview, guideText, entrances);
            }
          }
        }
        if (result.answer.indoor_route) {
          const indoor = result.answer.indoor_route;
          const from = buildingRows.find(place => place.id === indoor.origins[0]);
          const to = buildingRows.find(place => place.id === indoor.destinations[0]);
          if (from && to) $("answer-places").prepend(action("구름다리 연결 구간 보기", () =>
            showNamedRoute(from, to, indoor.preference, indoor.preview, "각 건물의 표시된 층에서 출발하는 구름다리 구간입니다.")));
        }
        if (result.answer.show_pins) {
          const pins = result.answer.pin_point && state.serviceResults.length === 1
            ? [{...state.serviceResults[0], point:result.answer.pin_point}] : state.serviceResults;
          showAnswerPins(pins);
        }
      }
      if (hasMeal && matchMedia("(max-width: 760px)").matches) $("meal-settings").open = false;
      render();
    } catch (error) {
      if (request === controller) {
        const message = error.message || "답변을 불러오지 못했습니다. 다시 시도해 주세요.";
        if (useAI) showAnswer(message);
        else span.textContent = message;
      }
    } finally {
      if (request === controller) {
        request = null;
      }
    }
  }

  // 진행 중인 길안내 종료
  function stopRoute() {
    routeDestination = {};
    routeVersion++;
    routeRequest?.abort();
    routeRequest = null;
    clearRouteDrawing();
    $("place-detail").classList.remove("showing-route");
    $("route-status").textContent = "";
    $("gps-help").hidden = true;
    $("start-route").disabled = false;
    $("start-route").textContent = "도보 경로 보기";
    $("stop-route").hidden = true;
  }

  // 지도 경로선과 단계 표시 제거
  function clearRouteDrawing() {
    routeLayer.clearLayers();
    stepLayer.clearLayers();
    routeBounds = null;
    $("route-overview").hidden = true;
    $("open-route-floor").hidden = true;
    setFloorRoute([]);
    $("route-instructions").hidden = true;
    $("route-instructions").open = false;
    $("route-steps").replaceChildren();
  }

  // 경로와 투어 표시 초기화
  function clear() {
    stopRoute();
    tourLayer.clearLayers();
    $("route-controls").hidden = true;
    $("tour-controls").hidden = true;
    $("tour-stop-notes").hidden = true;
  }

  // 장소의 경로 지원 여부에 맞춰 길안내 버튼 설정
  function selected(place) {
    clear();
    if (place.kind === "restaurant") return;
    $("route-controls").hidden = !place.has_route_node && !routeBuildings.has(place.building);
    $("route-consent").checked = false;
    if (state.mode === "tour") {
      tourIndex = tourPlaces.findIndex(row => row.id === place.id);
      if (tourIndex < 0) return;
      const stop = tourPlaces[tourIndex];
      $("tour-start").hidden = true;
      $("tour-status").textContent = `${tourIndex + 1} / ${tourPlaces.length} · ${stop.name}`;
      $("detail-category").textContent = `캠퍼스 투어 · ${tourIndex + 1} / ${tourPlaces.length}`;
      $("tour-stop-notes").hidden = false;
      $("tour-stop-title").textContent = stop.tour_title;
      $("tour-stop-tip").textContent = stop.tour_tip;
      $("tour-stop-source").textContent = stop.tour_source.label;
      $("tour-stop-source").href = stop.tour_source.url;
      const highlights = stop.tour_highlights || [];
      $("tour-stop-highlights").hidden = !highlights.length;
      $("tour-stop-highlights").open = false;
      $("tour-library-booking").hidden = stop.number !== "48";
      $("tour-stop-highlights-list").replaceChildren(...highlights.flatMap(({title, text, source}) => {
        const detail = html("dd", text);
        if (source) {
          const link = html("a", source.label);
          link.href = source.url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          detail.append(" ", link);
        }
        return [html("dt", title), detail];
      }));
      $("tour-controls").hidden = false;
      $("tour-back").disabled = tourIndex === 0;
      $("tour-next").textContent = tourIndex === tourPlaces.length-1 ? "투어 마치기" : "다음 장소";
      $("tour-skip").disabled = tourIndex === tourPlaces.length-1;
      $("tour-end").hidden = tourIndex === tourPlaces.length-1;
      tourPlaces.forEach((stop,index) => {
        if (!stop.point) return;
        const icon = L.divIcon({className:"tour-stop" + (index === tourIndex ? " is-current" : ""),
          html:html("span",String(index+1)),iconSize:[26,26],iconAnchor:[13,13]});
        L.marker(stop.point,{icon,title:(index+1)+". "+stop.name,interactive:false,keyboard:false}).addTo(tourLayer);
      });
    }
  }

  // 지도 범위를 전체 경로에 맞추기
  function frameRoute(bounds) {
    if (!bounds?.isValid()) return;
    map.invalidateSize({pan:false});
    const size = map.getSize();
    if (mobileSheetQuery.matches) {
      const bottom = Math.min(sheetHeights()[mobileSheetLevel] + 18, size.y - 130);
      map.fitBounds(bounds, {maxZoom:18, paddingTopLeft:[26,54], paddingBottomRight:[35,bottom], animate:false});
      return;
    }
    const card = $("place-detail").getBoundingClientRect();
    const frame = map.getContainer().getBoundingClientRect();
    const below = card.width >= size.x * .62;
    const right = below ? 76 : Math.min(size.x * .72, frame.right - card.left + 20);
    const bottom = below ? Math.min(size.y - 110, frame.bottom - card.top + 16) : 44;
    map.fitBounds(bounds, {maxZoom:18, paddingTopLeft:[50,62], paddingBottomRight:[right,bottom], animate:false});
  }

  // 실내 점선과 실외 실선 및 층별 안내 표시
  function showRoute(result) {
    const pairs = {outdoor:[],indoor:[]};
    let previousKind;
    for (const edge of result.edges) {
      const kind = edge.kind === "outdoor" ? "outdoor" : "indoor";
      if (!edge.coordinates?.length) continue;
      // Preserve the dash phase through short adjoining corridor segments.
      if (kind===previousKind) pairs[kind].at(-1).push(...edge.coordinates.slice(1));
      else pairs[kind].push([...edge.coordinates]);
      previousKind=kind;
    }
    for (const [kind, lines] of Object.entries(pairs)) {
      if (!lines.length) continue;
      const options = {pane:"walking-route",interactive:false,dashArray:kind === "indoor" ? "7 6" : null};
      L.polyline(lines, {...options,className:"route-casing",weight:8}).addTo(routeLayer);
      L.polyline(lines, {...options,className:"route-" + kind,weight:5}).addTo(routeLayer);
    }
    const stairs = new Map();
    for (const edge of result.edges) {
      if (edge.kind !== "stairs" || !edge.coordinates?.length) continue;
      const point = edge.coordinates[0];
      const key = point.map(v=>v.toFixed(4)).join("/");
      if (!stairs.has(key)) stairs.set(key,{point,from:edge.start_floor});
      stairs.get(key).to = edge.end_floor;
    }
    for (const {point,from,to} of stairs.values()) {
      L.circleMarker(point,{pane:"walking-route",radius:5,fillOpacity:1,weight:2,
        color:"var(--route-casing)",fillColor:"var(--route-indoor)"})
        .bindTooltip("계단 "+from+" → "+to,{direction:"top",className:"route-pin"})
        .addTo(routeLayer);
    }
    const samePoint = L.latLng(result.start_point).equals(result.end_point);
    // 이동 구간의 층 정보 표시
    const floorText = level => level ? " " + (level.startsWith("B") ? "지하"+level.slice(1) : level.slice(0,-1)) + "층" : "";
    const startLabel = "출발" + floorText(result.edges[0]?.start_floor);
    const endLabel = "도착" + floorText(result.edges.at(-1)?.end_floor);
    const endpoints = samePoint ? [[result.end_point, result.indoor_steps?.length ? startLabel+" → "+endLabel : "현재 안내 지점", "top", "finish"]] :
      [[result.start_point, startLabel, result.start_point[1] <= result.end_point[1] ? "left" : "right", "start"],
       [result.end_point, endLabel, result.start_point[1] <= result.end_point[1] ? "right" : "left", "finish"]];
    routeBounds = L.latLngBounds([result.start_point, result.end_point, ...result.edges.flatMap(edge => edge.coordinates)]);
    $("place-detail").classList.add("showing-route");
    if (mobileSheetQuery.matches && mobileSheetLevel === 2) setMobileSheet(1);
    frameRoute(routeBounds);
    for (const [position, label, fallback, kind] of endpoints) {
      const point=map.latLngToContainerPoint(position);
      const lines=result.edges.flatMap(edge=>edge.coordinates);
      const near=(kind==="start" ? lines : lines.reverse()).map(p=>map.latLngToContainerPoint(p))
        .find(p=>p.distanceTo(point)>12);
      let direction=fallback;
      if (!samePoint && near && Math.abs(near.x-point.x)>7) direction=near.x>point.x?"left":"right";
      if (point.x<76) direction="right";
      if (point.x>map.getSize().x-76) direction="left";
      if (near && Math.abs(near.y-point.y)<18 && ((near.x>point.x)===(direction==="right")))
        direction=point.y>100?"top":"bottom";
      L.circleMarker(position,{pane:"walking-route",radius:6,fillOpacity:1,weight:2,interactive:false,
        className:"route-endpoint route-" + kind})
        .bindTooltip(label,{permanent:true,direction,offset:[direction==="left" ? -8 : direction==="right" ? 8 : 0,direction==="top" ? -7 : direction==="bottom" ? 7 : 0],className:"route-pin"})
        .addTo(routeLayer);
    }
    const routeLabel = result.route_scope === "indoor_segment" ? "실내 연결 구간" :
      result.preference === "rain" ? "우천 경로" : "최단 경로";
    $("route-status").textContent = result.edges.length
      ? "약 " + result.minutes + "분 · " + formatDistance(result.distance) + " · " + routeLabel
      : result.origin ? "출발지와 목적지가 같은 안내 지점입니다." : "현재 위치가 목적지의 안내 지점과 가깝습니다.";
    if (result.map_estimated) $("route-status").textContent = result.outdoor_distance_m
      ? "실내 점선 · 실외 실선" : "실내 예상 경로 · 점선";
    const breakdown = [];
    if (stairs.size) breakdown.push("계단 "+stairs.size+"곳");
    if (result.weather === "unavailable") breakdown.push("날씨 확인 불가");
    if (result.outdoor_distance_m) breakdown.push("실외 " + formatDistance(result.outdoor_distance_m));
    if (result.indoor_distance_m) breakdown.push("실내 " + formatDistance(result.indoor_distance_m));
    if (result.gps?.snap_distance_m >= 15) breakdown.push("보행 시작점까지 약 " + formatDistance(result.gps.snap_distance_m));
    $("route-breakdown").textContent = breakdown.join(" · ");
    $("route-overview").hidden = false;
    setFloorRoute(result.floor_geometry || []);
    const first = floorRoute.find(s=>s.through_plan && buildings.get(s.grid)?.floors[s.floor]);
    if (first) showFloor(buildings.get(first.grid),first.floor,"",document.createElement("div"));
    if (!first && !state.selected?.room && result.access_point?.floor) {
      const floor = [...$("detail-floor-levels").children].find(button => button.dataset.floor === result.access_point.floor);
      if (floor && (floor.getAttribute("aria-pressed") === "false" || floorRoute.some(leg=>leg.grid))) floor.click();
    }
    if (floorRoute.some(leg=>leg.grid)) {
      const buttons = [...$("detail-floor-options").querySelectorAll("button")];
      buttons.find(button=>button.textContent==="연결도")?.click();
    }
    $("open-route-floor").hidden = !floorRoute.length || $("detail-floor").hidden;
    const steps = (result.guidance || result.indoor_steps).map(step => {
      let description;
      if (step.kind === "outdoor") {
        const label = {left:"왼쪽으로 돌아",right:"오른쪽으로 돌아"}[step.direction] || "실외 도보";
        description = `${label} ${formatDistance(step.distance_m)} 이동`;
      } else {
        // 층별 경로의 위치 표현 구성
        const floorLocation = (building, floor) => [buildings.get(building)?.number, floor].filter(Boolean).join("동 ");
        const floors = [...new Set([floorLocation(step.start_building, step.start_floor),
          floorLocation(step.end_building, step.end_floor)].filter(Boolean))].join(" → ");
        const entry = step.enter_via && step.enter_via + " 진입";
        description = [entry,step.name || "실내 통로",floors,step.distance_m != null && formatDistance(step.distance_m)].filter(Boolean).join(" · ");
      }
      const item = html("li");
      if (!step.coordinates?.length) return html("li",description);
      const button = html("button",description,"route-step");
      button.type = "button";
      button.setAttribute("aria-pressed","false");
      // 선택한 경로 단계 강조
      button.onclick = () => {
        if (mobileSheetQuery.matches && mobileSheetLevel === 2) setMobileSheet(1);
        clearRouteStep();
        button.setAttribute("aria-pressed","true");
        const line = L.polyline(step.coordinates,{pane:"walking-route",interactive:false,className:"route-highlight",weight:8})
          .addTo(stepLayer);
        frameRoute(line.getBounds());
      };
      item.append(button);
      return item;
    });
    const end = result.access_point;
    const arrival = {outdoor_approach:"목적지 인근 보행로 도착",entrance:"출입구 도착",facility:"목적지 도착"}[end?.kind];
    if (result.through_plan && end?.kind==="indoor_segment") steps.push(html("li",end.name+" 도착"));
    if (result.approach_note) steps.push(html("li",result.approach_note));
    if (arrival) steps.push(html("li", [arrival,end.name].filter(Boolean).join(" · ")));
    if (state.selected?.room && end?.kind !== "facility") {
      const floor = state.selected.floor;
      steps.push(html("li",[floor, state.selected.room + "호"].filter(Boolean).join(" · ") + " · 층별 도면에서 위치 확인"));
    }
    $("route-steps").replaceChildren(...steps);
    $("route-instructions").hidden = !steps.length;
    $("route-instructions").querySelector("summary").textContent = `단계별 안내 (${steps.length})`;
    $("start-route").textContent = "현재 위치로 갱신";
    frameRoute(routeBounds);
  }

  // 이전 경로 단계 선택 해제
  function clearRouteStep() {
    stepLayer.clearLayers();
    $("route-steps").querySelector("[aria-pressed='true']")?.setAttribute("aria-pressed","false");
  }

  // 현재 위치를 식사 출발지로 설정
  async function useMealLocation() {
    const control=$("origin"), status=$("service-search-status");
    if (!navigator.geolocation) {
      control.value="default";
      control.dispatchEvent(new Event("change"));
      status.textContent="이 기기에서 현재 위치를 요청할 수 없습니다.";
      return;
    }
    status.textContent="현재 위치 사용 권한을 확인하는 중";
    try {
      const {coords}=await DeviceLocation.read();
      if (state.mode !== "restaurant" || control.value !== "gps") return;
      state.origin=[coords.latitude,coords.longitude];
      state.originLabel="현재 위치";
      state.area=null;
      status.textContent="";
      refreshRestaurantFilters();
    } catch {
      if (control.value === "gps") {
        control.value="default";
        control.dispatchEvent(new Event("change"));
        status.textContent="현재 위치를 확인하지 못했습니다. 기준 건물을 사용합니다.";
      }
    }
  }

  // 사용자 위치와 목적지로 길안내 시작
  async function startRoute() {
    const span = $("route-status"), place = state.selected;
    const help = $("gps-help");
    help.hidden = true;
    if (!$("route-consent").checked) {
      span.textContent = "현재 위치 사용에 동의해 주세요.";
      $("route-consent").focus();
      return;
    }
    if (!window.isSecureContext) {
      span.textContent = "현재 위치 길안내는 HTTPS 주소에서 사용할 수 있습니다.";
      help.hidden = false;
      return;
    }
    if (!served || !navigator.geolocation || !place) {
      span.textContent = "길안내는 위치 사용이 가능한 실행 페이지에서 시작할 수 있습니다.";
      help.hidden = false;
      return;
    }
    const version = ++routeVersion;
    const controller = new AbortController();
    const deadline = AbortSignal.timeout(10000);
    routeRequest = controller;
    clearRouteDrawing();
    $("start-route").disabled = true;
    $("stop-route").hidden = false;
    span.textContent = "현재 위치 확인 중";
    try {
      const {coords} = await DeviceLocation.read();
      if (version !== routeVersion || !$("route-consent").checked) return;
      const id = Number.isInteger(place.id) ? place.id : place.building;
      const kind = Number.isInteger(place.id) ? place.kind : "building";
      const result = await api("route",{kind,id,mode:"gps",consent:true,latitude:coords.latitude,longitude:coords.longitude,
        accuracy:coords.accuracy,preference:"auto",...routeDestination},AbortSignal.any([controller.signal, deadline]));
      if (version === routeVersion) showRoute(result);
    } catch (error) {
      if (version === routeVersion) {
        span.textContent = deadline.aborted ? "길안내 응답이 늦어지고 있습니다. 같은 화면에서 다시 시도해 주세요." :
          error instanceof Error ? error.message : "현재 위치를 확인하지 못했습니다. 위치 권한과 GPS 설정을 확인해 주세요.";
        $("start-route").textContent = "다시 길안내";
        help.hidden = false;
      }
    } finally {
      if (version === routeVersion) {
        routeRequest = null;
        $("start-route").disabled = false;
      }
    }
  }

  // 지정한 투어 장소 열기
  function openTourStop(index) {
    if (!tourPlaces[index]) return;
    const consent = state.selected && $("route-consent").checked;
    choose(tourPlaces[index]);
    if (consent && !$("route-controls").hidden) {
      $("route-consent").checked = true;
      startRoute();
    }
  }
  // 투어 종료 후 화면 정리
  function endTour(message) {
    setMode("facility");
    wholeMap();
    if (mobileSheetQuery.matches) setMobileSheet(1);
    $("tour-status").textContent = message;
  }
  // 투어 탭 열기
  $("tour-tab").onclick = () => {setMode("tour");wholeMap();};
  // 첫 방문지부터 투어 시작
  $("tour-start").onclick = () => openTourStop(0);
  // 이전 방문지로 이동
  $("tour-back").onclick = () => openTourStop(tourIndex-1);
  // 다음 방문지로 이동하거나 마무리
  $("tour-next").onclick = () => {
    if (tourPlaces[tourIndex+1]) openTourStop(tourIndex+1);
    else endTour("캠퍼스 투어를 마쳤습니다.");
  };
  $("tour-skip").onclick = $("tour-next").onclick;
  // 투어 종료 버튼 처리
  $("tour-end").onclick = () => endTour("캠퍼스 투어를 종료했습니다.");
  // 상세 패널 닫기
  $("close-detail").onclick = () => {
    if (state.mode === "tour") endTour("캠퍼스 투어를 종료했습니다.");
    else {
      if (mobileSheetQuery.matches) setMobileSheet(0);
      clearDetail();
    }
  };
  $("start-route").onclick = startRoute;
  // 전체 이동 경로 표시
  $("fit-route").onclick = () => {
    if (mobileSheetQuery.matches && mobileSheetLevel === 2) setMobileSheet(1);
    clearRouteStep();
    frameRoute(routeBounds);
  };
  // 경로 설명 펼침 상태 반영
  $("route-instructions").ontoggle = () => {
    if (!$("route-instructions").hidden) {
      frameRoute(stepLayer.getLayers()[0]?.getBounds() || routeBounds);
    }
  };
  new ResizeObserver(() => frameRoute(stepLayer.getLayers()[0]?.getBounds() || routeBounds)).observe(map.getContainer());
  // 길안내 중지 버튼 처리
  $("stop-route").onclick = () => {
    $("route-consent").checked = false;
    stopRoute();
    $("route-status").textContent = "길안내를 종료했습니다.";
  };
  // 현재 위치 사용 동의 상태 반영
  $("route-consent").onchange = () => {
    if (!$("route-consent").checked) stopRoute();
    else if (state.mode === "tour") startRoute();
  };

  // AI 사용 가능 여부와 대체 동작 표시
  function showAIAvailability(message, {link = false, retry = false} = {}) {
    $("ai-availability-text").textContent = message;
    $("ai-https-link").hidden = !link;
    $("ai-status-retry").hidden = !retry;
    $("ai-availability").hidden = !message;
    if (message) $("ai-search").setAttribute("aria-describedby", "ai-availability-text");
    else $("ai-search").removeAttribute("aria-describedby");
  }

  // 서버에서 AI 활성화 상태 확인
  async function checkAIAvailability() {
    $("ai-search").disabled = true;
    $("ai-status-retry").disabled = true;
    try {
      const info = await api("ai/status");
      if (info.available) {
        $("ai-search").disabled = false;
        showAIAvailability("");
      } else if (info.reason === "disabled" && location.origin !== $("ai-https-link").origin) {
        showAIAvailability("AI 검색은 내부 HTTPS에서 사용하세요.", {link:true});
      } else {
        showAIAvailability("이 주소에서 AI 검색을 사용할 수 없습니다.", {retry:true});
      }
    } catch {
      showAIAvailability("AI 검색 연결 상태를 확인하지 못했습니다.", {retry:true});
    } finally {
      $("ai-status-retry").disabled = false;
    }
  }

  $("ai-search").checked = false;
  $("ai-status-retry").onclick = checkAIAvailability;
  if (served) {
    $("place-suggestions").hidden = false;
    // 검색창을 비우고 추천 질문 표시
    $("place-suggestions").onclick = () => {
      $("place-query").value = "";
      state.query = "";
      state.serviceResults = null;
      state.resultsOpen = true;
      clearDetail();
      searchServer(false, "추천");
    };
    checkAIAvailability();
    // 투어 데이터를 서버에서 읽기
    const loadTour = async () => {
      $("tour-retry").hidden = true;
      $("tour-intro-text").textContent = "투어 장소를 불러오는 중입니다.";
      try {
        const result = await api("tour");
        for (const stop of result.places) {
          const building = byNumber.get(stop.building_no);
          if (building && stop.tour_source) tourPlaces.push({...building, description: stop.tour_description,
            tour_title: stop.tour_title, tour_tip: stop.tour_tip, tour_source: stop.tour_source,
            tour_highlights: stop.tour_highlights});
        }
        if (!tourPlaces.length) throw new Error("Empty tour");
        $("tour-intro-text").textContent = `학생회관에서 시작해 학생증, 학식, 도서관, 강의실을 ${tourPlaces.length}곳에서 익혀 보세요.`;
        $("tour-start").disabled = false;
        if (state.mode === "tour") render();
      } catch {
        $("tour-intro-text").textContent = "투어를 불러오지 못했습니다.";
        $("tour-retry").hidden = false;
      }
    };
    $("tour-retry").onclick = loadTour;
    loadTour();
  } else {
    showAIAvailability("AI 검색은 실행된 서비스에서 사용할 수 있습니다.", {link:true});
    $("tour-intro-text").textContent = "신입생 투어는 실행된 서비스에서 이용할 수 있습니다.";
  }
  // AI 검색 실행
  return {searchPartners, tourPlaces, clear, selected, cancelSearch, searchAI:() => searchServer(true), searchCampusAdvisory,
    searchMealRecommendation, searchRegisteredFallback, useMealLocation,
    applyMealFilters, clearMealFilters, showSchoolMeals,
    // 이전 질문 문맥 초기화
    resetConversation: () => { previousAIQuestion = ""; previousRecommendationIds = []; }};
})();
