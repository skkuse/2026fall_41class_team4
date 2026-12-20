"use strict";

window.DeviceLocation = {
  // 기기의 현재 좌표와 위치 정확도 읽기
  read() {
    if (!window.isSecureContext) {
      return Promise.reject(new Error("현재 위치는 HTTPS 주소에서 확인할 수 있습니다."));
    }
    if (!navigator.geolocation) {
      return Promise.reject(new Error("이 브라우저에서 현재 위치를 요청할 수 없습니다."));
    }
    return new Promise((resolve, reject) => {
      navigator.geolocation.getCurrentPosition(resolve, error => {
        const messages = {
          1: "위치 권한이 차단되었습니다. 브라우저의 사이트 설정에서 위치를 허용해 주세요.",
          2: "현재 위치를 받지 못했습니다. 기기의 위치 서비스를 켜고 다시 시도해 주세요.",
          3: "위치를 기다리는 시간이 초과되었습니다. 실외에서 다시 시도해 주세요.",
        };
        reject(new Error(messages[error.code] || "현재 위치를 확인하지 못했습니다."));
      }, {enableHighAccuracy:true, timeout:8000, maximumAge:0});
    });
  },
};
