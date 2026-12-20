"use strict";

const CampusAccess = (() => {
  const source = {title:"장애학생지원센터 자연과학캠퍼스 편의시설",
    url:"https://support.skku.edu/support/convenience_suwon.do"};
  const restroom = new Set(["33","53","81","83","22","23","25","26","27","72","05","71","48","31","62","98","95"]);
  const elevator = new Set(["33","40","53","81","83","21","23","25","27","71","48","51","98","93","95"]);
  const handrail = new Set(["33","40","53","83","21","22","23","25","26","27","72","05","48","32","51","61","62"]);
  const ramp = new Set([...restroom, ...elevator, ...handrail, "04","03","91","92"]);

  // 건물 번호에 맞는 편의시설과 출처 설명
  function describe(number) {
    if (!ramp.has(number)) return "";
    return ["경사로", restroom.has(number) && "장애인 화장실",
      elevator.has(number) && "장애인 엘리베이터", handrail.has(number) && "핸드레일"].filter(Boolean).join(" · ");
  }

  return {source, describe};
})();
