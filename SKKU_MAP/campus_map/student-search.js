"use strict";

const StudentSearch = (() => {
  const library = ["삼성학술정보관", "https://lib.skku.edu/suwon"];
  const libraryGuide = ["성균웹진 도서관 이용 안내", "https://www.skku.edu/skkuzine/section/coverStory.do?articleNo=117619&mode=list"];
  const hours = ["학교 편의시설 안내", "https://www.skku.edu/skku/campus/support/welfare_02.do"];
  const libraryHours = ["2026학년도 도서관 운영 안내", "https://oiss.skku.edu/oiss/admission_undergraduate.do?articleNo=227485&attachNo=204332&mode=download#page=14"];
  const shuttle = ["학교 셔틀버스 안내", "https://skku.kr/skku/campus/support/welfare_12.do?mode=hnView&srId=52"];
  const shuttleRoutes = ["2026학년도 2학기 자과캠 셔틀 노선", "https://www.skku.ac.kr/skku/campus/support/welfare_12.do?mode=nView&srId=52"];
  const dining = ["총학생회 교내 식당 지도", "https://student.skku.edu/student/ja_map_food.do"];
  const schoolMenus = ["학교 자과캠 식단", "https://www.skku.edu/skku/campus/support/welfare_11_1.do"];
  const dorm = ["봉룡학사 식당 이용 안내", "https://dorm.skku.edu/_custom/skku/_common/board/download.jsp?article_no=54987&attach_no=5006#page=5"];
  const rental = ["총학생회 물품 대여 현황", "https://student.skku.edu/student/rental2.do"];
  const councilHours = ["자과캠 2026년 2학기 오피스아워 공지", "https://student.skku.edu/student/notice3.do?articleNo=67578&mode=view"];
  const councilFAQ = ["총학생회 FAQ", "https://student.skku.edu/student/FAQ.do"];
  const accessibility = ["장애학생지원센터 자연과학캠퍼스 안내", "https://support.skku.edu/support/convenience_suwon.do"];
  const campusTravel = ["공과대학 자과캠 오시는 길", "https://ics.skku.edu/enc/location.do"];
  const cafeterias = (window.campusDiscovery.cafeterias || []).map(place => ({
    ...place, alias: new RegExp(place.pattern),
  }));
  const isLibrary = /디도|삼성(?:학술)?정보관|도서관/;
  const readingHours = ["학교 열람실 운영 안내", "https://ssghakbu.skku.edu/m/menupage.do?menuId=26"];
  const scholarships = ["학교 장학제도", "https://sku.kr/skku/campus/support/scholarship.do"];
  const smoking = ["총학생회 지정 흡연구역 안내", "https://student.skku.edu/student/notice3.do?articleNo=52473&mode=view"];

  const guides = [
    [/장학.*(?:문의|어디|사무실|연락|상담)/,
      "자연과학캠퍼스 학생회관 1층 통합행정실의 학생지원팀에 장학 업무를 문의할 수 있습니다. 장학 유형별 연락처와 신청 방법은 학교 장학제도에서 확인하세요.",
      ["03"], [scholarships]],
    [/(?:지금|현재).*(?:열람실)|열람실.*(?:지금|현재)/,
      "삼성학술정보관 지하 1층에 일반열람실이 있습니다. 학교에 게시된 운영시간과 최신 휴실 공지를 확인하세요. 지금 출입할 수 있는지와 좌석 여유는 확인되지 않습니다.",
      ["48"], [readingHours, library]],
    [/(?:콘센트.*(?:공부|열람|좌석)|(?:공부|열람|좌석).*콘센트)/,
      "삼성학술정보관 2층 노트북존을 확인할 수 있습니다. 좌석별 콘센트 배치와 빈자리는 등록 자료에서 확인되지 않습니다.",
      ["48"], [libraryGuide, library]],
    [/(?:산학협력센터|85동).*(?:엘리베이터|승강기)/,
      "산학협력센터는 85동입니다. 엘리베이터의 위치나 연결 층은 확인된 도면과 시설 목록에 등록되어 있지 않습니다.",
      ["85"], [accessibility]],
    [/흡연구역|흡연장소/,
      "총학생회 지정 흡연구역 안내를 열 수 있습니다. 요청한 기준점과 가장 가까운 구역은 등록 지도에서 확인되지 않습니다.",
      [], [smoking]],
    [/(?:자과캠|자연과학캠퍼스).*수영장/,
      "자연과학캠퍼스의 등록 시설에서 수영장 위치를 확인하지 못했습니다. 교내 체육시설은 학교 편의시설 안내를 확인하세요.",
      [], [hours]],
    [/^(?!.*(?:휠체어|경사로|계단|엘리베이터))[^?]*26동.*(?:들어가|출입구|입구)/,
      "학교의 과거 건물 출입 공지에는 제2공학관 26동 1층 출입구가 나옵니다. 현재 개방 여부는 현장에서 확인하세요. 수업 호실 번호가 있으면 층별 도면에서 찾아볼 수 있습니다.",
      ["26"], [["학교 건물별 출입구 안내", "https://skb.skku.edu/haksaeng/haksa.do?articleNo=112218&mode=view"]]],
    [/사당.*셔틀|셔틀.*사당/,
      "학교의 2026년 2학기 자과캠 셔틀 노선표에는 사당역 승차장이 없습니다. 현재 노선은 학교 안내에서 확인하세요.",
      [], [shuttleRoutes]],
    [/(?:인사캠|명륜)(?:에서|출발).*셔틀|셔틀.*(?:인사캠|명륜)(?:에서|출발)/,
      "인사캠에서 자과캠으로 가는 셔틀은 600주년기념관 맞은편 학생회관 버스 주차장에서 탑승합니다. 출발 시각은 해당 학기 학교 시간표를 확인하세요.",
      [], [shuttle]],
    [/셔틀.*(?:인사캠|인자|자인|명륜)|(?:인사캠|인자|자인|명륜).*셔틀/,
      "자과캠에서 인사캠으로 가는 캠퍼스 간 셔틀은 N센터 맞은편에서 탑승합니다. 출발 시각은 해당 학기 학교 시간표를 확인하세요.",
      ["86"], [shuttle]],
    [/(?:디도|삼성학술정보관|도서관).*(?:모바일학생증|킹고m)|(?:모바일학생증|킹고m).*(?:디도|삼성학술정보관|도서관)/,
      "이용 자격이 활성화된 모바일 학생증의 QR을 삼성학술정보관 출입 게이트에 인식하면 들어갈 수 있습니다.",
      ["48"], [libraryGuide, library]],
    [/(?:노트북).*(?:공부|열람|몇층|어디)|(?:어디|몇층).*노트북존/,
      "삼성학술정보관 2층에 노트북존이 있습니다. 1층 컴넷의 노트북 열람석도 이용할 수 있습니다. 운영 변경은 학술정보관 공지를 확인하세요.",
      ["48"], [libraryHours, libraryGuide], isLibrary],
    [/(?:스터디룸|팀플|조별과제|조모임)/,
      "삼성학술정보관 2층 시네마룸 옆 솦:공방 의·예·지는 3~6명 그룹 스터디룸입니다. 학술정보관 홈페이지 시설안내 및 예약 또는 앱 공간예약에서 예약하고, 이용 시간에 2층 미디어자료실에서 출입카드를 받으세요. 빈방과 이용 조건은 예약 화면에서 확인할 수 있습니다.",
      ["48"], [libraryGuide, library], isLibrary],
    [/(?:일요일|주말|공휴일).*열람실|열람실.*(?:일요일|주말|공휴일)/,
      "삼성학술정보관 지하 1층 A·B 열람실은 일요일에도 운영하며 학교 안내상 밤 10시에도 이용할 수 있습니다. 학기별 운영시간과 임시 휴실은 학술정보관 공지를 확인하세요.",
      ["48"], [libraryHours, library]],
    [/천원(?:의)?아침밥|천원조식/,
      "자과캠 천원의 아침밥은 학생회관 1층 행단골에서 제공합니다. 학교 안내상 조식은 평일 오전 8~9시입니다. 수업 전에 이동 시간과 당일 배부 공지를 확인하세요.",
      ["03"], [["천원의 아침밥 안내", "https://fund.skku.edu/alumni-support"], hours]],
    [/(?:긱식|기숙사식당).*(?:비사생|외부인|안사|입사안|비기숙사)|(?:비사생|외부인|안사|입사안|비기숙사).*(?:긱식|기숙사식당)/,
      "봉룡학사 안내에 따르면 신관 식당은 기숙사에 살지 않는 학생도 이용할 수 있습니다. 신관 지하 1층에 있습니다. 지관 식당은 지관 사생 대상입니다.",
      ["98"], [dorm, hours]],
    [/^(?=.*학식)(?=.*공식)(?=.*긱식)/,
      "학식은 학생회관 1층 행단골, 공식은 제2공학관 26동 지하 1층 해오름, 긱식은 신관기숙사 지하 1층 식당을 가리킵니다.",
      ["03", "26", "98"], [dining, hours, ["자과캠 새내기 안내 글", "https://orbi.kr/00071430772"]]],
    [/(?:충전기|보조배터리).*(?:대여|빌리|빌릴|빌려)|(?:대여|빌리|빌릴|빌려).*(?:충전기|보조배터리)/,
      "총학생회 도입 공지에는 학생회관 입구에 충전돼지 보조배터리 대여기가 안내돼 있습니다. 현재 기기 설치 여부와 재고는 현장 또는 서비스 앱에서 확인하세요.",
      ["03"], [["자과캠 보조배터리 도입 공지", "https://student.skku.edu/student/notice3.do?articleNo=44797&mode=view"]], /학생회관/],
    [/(?:우산|물품).*(?:대여|빌리|빌릴|빌려|반납)|(?:대여|빌리|빌릴|빌려|반납).*(?:우산|물품)/,
      "물품 대여·반납은 학생회관 2층 총학생회실 03210호에서 합니다. 2026년 2학기 단축 공지 기준 평일 12~15시이며, 우산 재고와 당일 휴무는 총학생회 공지에서 확인하세요.",
      ["03210"], [rental, councilHours, councilFAQ]],
    [/화학관/, "학교 편의시설 안내에 화학관 장애인 화장실이 등록되어 있습니다. 안내에는 층과 호실이 적혀 있지 않아 건물 위치를 표시합니다.",
      ["33"], [accessibility], /장애인화장실|휠체어.*화장실/],
    [/22동/, "제1공학관 22동에는 학교 안내상 경사로가 있습니다. 어느 쪽 출입문에 연결되는지는 공식 목록에 적혀 있지 않습니다.",
      ["22"], [accessibility], /계단|경사로|휠체어/],
    [/26동/, "해오름은 제2공학관 26동 지하 1층입니다. 학교 편의시설 목록에는 26동 경사로와 장애인 화장실이 표시되어 있습니다. 지하 식당까지 이어지는 엘리베이터 경로는 학교 목록에서 확인하기 어렵습니다.",
      ["26"], [hours, accessibility], /엘리베이터|승강기/],
    [/(?:후문|서문).*(?:디도|삼성학술정보관|도서관)/,
      "삼성학술정보관에는 경사로와 장애인 엘리베이터가 있습니다. 후문에서 도서관까지 계단 없이 이어지는 보행 구간은 아직 검증되지 않았습니다. 현장 경로는 장애학생지원센터(031-299-4425)에 문의할 수 있습니다.",
      ["19", "48"], [accessibility], /휠체어|계단없이|계단없는/],
    [/(?:프린트|출력|인쇄).*(?:어디|가까|할곳|가능|해야)|(?:어디|가까).*(?:프린트|출력|인쇄)/,
      "학교 편의시설 안내에서 확인되는 복사실은 제2공학관 27동 1층과 삼성학술정보관 지하 1층입니다. 제1공학관 안의 공용 출력기 위치와 운영 여부는 추가 확인이 필요합니다.",
      ["27", "48"], [["학교 편의시설 복사실 안내", "https://www.skku.edu/skku_bak/campus/support/welfare_02.do"]], /1공|제1공학관/],
  ];

  function answer(text, places, sources = [], options = {}) {
    const cards = places.filter(Boolean);
    return {
      ...options, places: cards, query: {kind: "facility"}, analysis: {source: "campus-guide"},
      answer: {text, sources: sources.map(([title,url]) => ({title,url})),
        references: cards.map(({kind,id}) => ({kind,id}))},
    };
  }

  function findFloorRestrooms(question, byNumber) {
    if (!/화장실/.test(question) || !/도면|층별/.test(question) || /장애인|휠체어/.test(question)) return null;
    const building = byNumber.get(question.match(/(?:^|\D)(\d{2})동/)?.[1]);
    const level = question.match(/(지하|b)?(\d+)층/);
    const floor = level && (level[1] ? "B" + level[2] : level[2] + "F");
    const hasRestroom = building?.floors?.[floor]?.plans.some(photo =>
      window.visitorFloorPlans?.[[building.id, floor, photo].join("/")]?.features.some(item => item.kind === "restroom"));
    if (!hasRestroom) return null;
    const label = building.floors[floor].label;
    return answer(building.name + " " + label + " 도면에 확인된 화장실을 표시했습니다.", [building], [],
      {floorView: {building, floor, feature: "restroom"}});
  }

  function routePlaces(fragment, byNumber) {
    const number = fragment.match(/(?:^|\D)(\d{2})동/)?.[1];
    if (number) return [byNumber.get(number)].filter(Boolean);
    const matches = buildingRows.map(place => ({
      place, length: Math.max(0, ...[place.name, place.name.replace(/\s+\d{2}동$/, ""), ...place.aliases].map(normalize)
        .filter(name => name.length > 1 && fragment.startsWith(name)).map(name => name.length))
    }));
    const length = Math.max(...matches.map(match => match.length), 0);
    return matches.filter(match => length && match.length === length).map(match => match.place);
  }

  function walkingQuestion(question, byNumber) {
    if (/휠체어|계단|경사로|엘리베이터|승강기|셔틀|식당|먹고|점심/.test(question)) return null;
    const parts = question.replace(/^(?:지금|비오는데|비가오는데)+/, "").match(/^(.+?)(?:에서|인데)(.+)$/);
    if (!parts || !/걷|걸어서|도보|몇분|경로|빠른길|가는길|실내|건물안|수업까지|비(?:를|가)?안맞/.test(question)) return null;
    const destinations = routePlaces(parts[2], byNumber);
    if (parts[1] === "성균관대역" && destinations.length === 1) {
      const place = destinations[0];
      const params = new URLSearchParams({api: "1", origin: "성균관대역 2번 출구, 수원",
        destination: place.point.join(","), travelmode: "walking"});
      return answer("학교 안내에 따르면 성균관대역은 2번 출구를 이용하세요. " + place.name +
        "까지의 도보 경로와 시간은 외부 지도에서 확인할 수 있습니다.", destinations,
      [campusTravel, ["역에서 목적지까지 도보 길찾기", "https://www.google.com/maps/dir/?" + params]]);
    }
    const origins = routePlaces(parts[1], byNumber).filter(place => place.approachNode);
    if (!origins.length || !destinations.length) return null;
    const rain = /비오|비가오|비(?:를|가)?안맞|실내|건물안/.test(question);
    const multiple = origins.length > 1 || destinations.length > 1;
    const message = multiple
      ? "출발 동과 도착 동을 선택하면 등록 경로의 실내·실외 구간을 확인할 수 있습니다. 비를 전혀 맞지 않는 동선은 확인되지 않았습니다."
      : "등록된 교내 보행로와 이용 가능한 실내 통로로 경로를 확인합니다.";
    return answer(message, destinations, [], {namedRoute: {origins, destinations, preference: rain ? "rain" : "shortest"}});
  }

  function mealClock(text) {
    const match = text.match(/(?:^|[^\d])(?:(오전|오후|저녁|아침|밤)\s*)?(\d{1,2})(?:\s*시(?:\s*(\d{1,2})\s*분|\s*(반))?|:(\d{2}))/);
    if (!match) return /지금|현재/.test(text) ? "now" : null;
    let hour = Number(match[2]);
    const minute = match[4] ? 30 : Number(match[3] || match[5] || 0);
    if (hour > 23 || minute > 59 || (match[1] && (hour < 1 || hour > 12))) return null;
    if (match[1] || (hour >= 5 && hour <= 9 && /저녁|석식/.test(text))) {
      hour = hour % 12 + (/오전|아침/.test(match[1]) ? 0 : 12);
    }
    return [hour, minute].map(value => String(value).padStart(2, "0")).join(":");
  }

  function campusMeal(text, question, byNumber) {
    const named = cafeterias.filter(item => item.alias.test(question));
    const direct = /식단|메뉴|뭐나와|뭐먹|추천/.test(question);
    const at = mealClock(text);
    // A menu catalog, opening-hours request or price calculation has its own search.
    if (/몇개|개수|평균|최저가|가장저렴|낮은순|표로|가격|이름만|영업|운영|라스트오더|몇시까지/.test(question) &&
        !/오늘|당일|조식|중식|석식|점심|저녁/.test(question)) return null;
    const loungeMenu = named.some(place => place.venue_hours) && /메뉴/.test(question);
    if (named.length && !loungeMenu && !/오늘|당일|식단|조식|중식|석식|점심|저녁|뭐나와|추천/.test(question)) return null;
    if ((!named.length && !/학식|교내(?:식당|식단)|학교(?:식당|식단|메뉴|아침|점심|저녁)/.test(question)) ||
        (!direct && !/오늘|조식|중식|석식|점심|저녁/.test(question) && !at) ||
        /내일|어제|다음주|지난주|길찾기|어떻게가|까지몇분/.test(question) ||
        (/천원(?:의)?아침밥/.test(question) && !direct)) return null;
    const meals = [["breakfast", /조식|천원(?:의)?아침밥|아침(?:메뉴|식단|추천|밥)/], ["lunch", /중식|점심/],
      ["dinner", /석식|저녁/]].filter(([, pattern]) => pattern.test(question)).map(([meal]) => meal);
    const selected = named.length ? named : cafeterias;
    if (!selected.length) return null;
    const requests = selected.flatMap(({id, meals: available}) => available
      .filter(meal => !meals.length || meals.includes(meal)).map(meal => ({restaurant:id, meal})));
    const price = question.replace(/(?<=\d),(?=\d)/g, "").replace(/(?:일만원|만원)(?=이하|이내|미만|까지)/g,
      (amount, index, input) => /[\d.]/.test(input[index - 1] || "") ? amount : "1만원")
      .match(/([0-9]+(?:\.[0-9]+)?)(만|천)?원(?:이하|이내|미만|까지)?/);
    const budget = price ? Number(price[1]) * ({만:10000, 천:1000}[price[2]] || 1) -
      (price[0].endsWith("미만") ? 1 : 0) : null;
    const recommend = /추천|뭐먹|뭘먹|먹을만/.test(question) || budget !== null;
    return answer(requests.length ? "오늘 학교 식단을 확인합니다." : "이 식당은 요청한 시간대의 운영 시간을 학교에 게시하지 않았습니다.",
      selected.map(item => byNumber.get(item.building)), [schoolMenus, hours],
      {cafeteria:{requests, at, recommend, budget}});
  }

  function lookup(text, byNumber) {
    const question = normalize(text);
    const menu = campusMeal(text, question, byNumber);
    if (menu) return menu;
    const diningAlias = question.match(/^(학식|공식|긱식)(?:(?:은|는|이|가)?(?:뭐야|뭐예요|뭐임|뭔데|뜻(?:알려줘)?|어디(?:야|에있어)?|위치(?:알려줘)?|소개(?:해줘|해주세요)?))?[?!。.]?$/)?.[1];
    const schoolDiningIntro = diningAlias === "학식" || /^(?:학교|교내|자과캠)식당(?:을|들)?소개(?:해줘|해주세요)?[?!.]?$/.test(question);
    if (schoolDiningIntro && cafeterias.length) return answer("학식은 학생식당을 줄여 부르는 말입니다. " +
      cafeterias.map(place => place.name + "은 " + place.location).join(", ") + "에서 이용할 수 있습니다.",
      cafeterias.map(place => byNumber.get(place.building)), [dining, schoolMenus], {showPins:true});
    const lounge = cafeterias.find(place => place.id === "s_lounge");
    if (lounge?.alias.test(question) && /뭐|어디|위치|소개|몇시|운영|영업/.test(question)) {
      const {weekday, saturday} = lounge.venue_hours;
      return answer(lounge.name + "는 " + lounge.location + "에 있습니다. 학교 안내의 전체 운영시간은 평일 " +
        weekday.join("–") + ", 토요일 " + saturday.join("–") +
        "이며 일요일과 공휴일은 휴무입니다. 코너별 주문 시간은 학교 안내에서 확인하세요.",
        [byNumber.get(lounge.building)], [schoolMenus, hours], {showPins:true});
    }
    if (diningAlias === "공식") return answer("자과캠에서 ‘공식’은 공대 식당인 해오름을 뜻합니다. 제2공학관 26동 지하 1층에 있습니다.",
      [byNumber.get("26")], [dining, schoolMenus], {showPins:true});
    if (diningAlias === "긱식") return answer("긱식은 기숙사 식당을 줄여 부르는 말입니다. 봉룡학사에는 신관 식당과 지관 식당이 있습니다.",
      [byNumber.get("98"), byNumber.get("95")], [dorm, hours], {showPins:true});
    if (/(?:후문|서문)/.test(question) && /채식|비건|할랄/.test(question) && /식당|먹/.test(question)) {
      const place = foodRows.find(row => row.name === "벨라튀니지");
      if (place?.point) {
        const params = new URLSearchParams({api:"1", origin:byNumber.get("19")?.point?.join(",") || "성균관대 자연과학캠퍼스 후문",
          destination:place.point.join(","), travelmode:"walking"});
        return answer("후문 인근 후보로 벨라튀니지가 있습니다. 성균웹진에 식물성 메뉴 사례가 소개됐고 할랄 음식점 목록에도 등재되어 있습니다. 메뉴별 재료와 현재 할랄 인증 여부는 주문 전에 매장에 확인하세요.", [place], [
          ["벨라튀니지 소개", "https://gnews.gg.go.kr/news/news_detail.do?number=202606121126558852C049&s_code=C049"],
          ["율전 비건 메뉴 소개", "https://www.skku.edu/skkuzine/section/culture04.do?articleNo=96432"],
          ["할랄 음식점 목록", "https://halalmap.org/ko/places/halal-restaurants/south-korea/suwon/bella-tunisia"],
          ["후문에서 도보 길찾기", "https://www.google.com/maps/dir/?" + params]
        ], {query:{kind:"restaurant"}});
      }
    }
    if (/벤젠고리/.test(question) && /지도|찍어/.test(question) && ["51동","61동","62동"].every(number => question.includes(number)) &&
        !/에서.*(?:까지|걸리|가는길)|엘리베이터|화장실/.test(question)) {
      const group = [...byNumber.values()].filter(place => place.aliases.includes("벤젠고리"));
      if (group.length) return answer("벤젠고리는 기초학문관 51동과 생명공학관 61동·62동을 가리키는 별칭입니다.",
        group, [], {showPins: true});
    }
    const floor = findFloorRestrooms(question, byNumber);
    if (floor) return floor;
    const walk = walkingQuestion(question, byNumber);
    if (walk) return walk;
    const entry = guides.find(([pattern, , , , context]) => pattern.test(question) && (!context || context.test(question)));
    if (!entry) return null;
    const [, message, ids, sources] = entry;
    return answer(message, ids.map(id => byNumber.get(id) || facilityRows.find(place => place.room === id)), sources);
  }

  function mealOrigins(text, byNumber) {
    const match = text.normalize("NFKC").match(/(?:(?:제\s*)?[12]\s*)?공학관(?:\s*\d{2}\s*동)?\s*에서|[12]\s*공\s*에서/);
    if (!match || !/먹고.*(?:돌아|갈|올)|먹을|식당|점심|저녁|한\s*끼|원\s*(?:안|이하|미만)/.test(text)
        || /분실|잃어|두고\s*왔/.test(text)) return [];
    const alias = normalize(match[0]).replace(/에서$/, "").replace(/^제/, "");
    if (alias === "공학관") return ["21", "22", "23", "25", "26", "27"].map(number => byNumber.get(number)).filter(Boolean);
    return [...byNumber.values()].filter(place => place.approachNode && place.aliases.some(name => normalize(name) === alias));
  }

  return {lookup, mealOrigins};
})();
