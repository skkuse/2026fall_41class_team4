"use strict";

const readButton = document.getElementById("gps-read");
const routeButton = document.getElementById("gps-route");
const positionStatus = document.getElementById("gps-position");
const routeStatus = document.getElementById("gps-route-result");
const serviceAvailable = location.protocol === "https:" || location.protocol === "http:";
const locationAvailable = window.isSecureContext && Boolean(navigator.geolocation);
let sample;

document.getElementById("gps-environment").textContent = locationAvailable
  ? "현재 위치 확인을 누른 뒤 브라우저의 위치 권한을 허용해 주세요."
  : "위치 권한을 요청할 수 없는 환경입니다. 브라우저에서 인증서가 유효한 HTTPS 주소를 열어 주세요.";
readButton.disabled = !locationAvailable;

readButton.onclick = async () => {
  sample = null;
  readButton.disabled = routeButton.disabled = true;
  positionStatus.textContent = "현재 위치를 확인하는 중입니다.";
  routeStatus.textContent = "";
  try {
    const {coords} = await DeviceLocation.read();
    sample = coords;
    const validAccuracy = coords.accuracy > 0 && coords.accuracy <= 80;
    positionStatus.textContent = `위치 수신 성공 · 정확도 약 ${Math.ceil(coords.accuracy)}m` +
      (validAccuracy ? "" : " · 교내 경로는 80m 이내의 정확도가 필요합니다.");
    routeButton.disabled = !validAccuracy || !serviceAvailable;
  } catch (error) {
    positionStatus.textContent = error.message;
  } finally {
    readButton.disabled = false;
  }
};

async function request(path, options) {
  const response = await fetch("api/" + path, {...options, signal:AbortSignal.timeout(8000)});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "교내 경로를 확인하지 못했습니다.");
  return data;
}

routeButton.onclick = async () => {
  if (!sample) return;
  readButton.disabled = routeButton.disabled = true;
  routeStatus.textContent = "삼성학술정보관까지의 경로를 계산하는 중입니다.";
  try {
    const {places} = await request("tour");
    const library = places.find(place => place.building_no === "48");
    if (!library) throw new Error("현재 자료에서 삼성학술정보관을 찾을 수 없습니다.");
    const {latitude, longitude, accuracy} = sample;
    const result = await request("route", {
      method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({kind:"building",id:library.id,mode:"gps",consent:true,latitude,longitude,accuracy,preference:"auto"}),
    });
    routeStatus.textContent = `경로 확인 성공 · 삼성학술정보관까지 약 ${Math.round(result.distance)}m` +
      ` · 가까운 보행로까지 ${result.gps.snap_distance_m}m`;
  } catch (error) {
    routeStatus.textContent = error instanceof TypeError || error.name === "TimeoutError"
      ? "서버에 연결하지 못했습니다. 연결을 확인하고 다시 시도해 주세요."
      : error.message;
  } finally {
    readButton.disabled = routeButton.disabled = false;
  }
};
