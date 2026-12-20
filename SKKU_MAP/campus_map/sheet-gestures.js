"use strict";

// 패널에 드래그 동작 등록
function bindSheetGestures(handle, header, content, {current, heights, preview, settle}) {
  let gesture = null;
  let suppressClick = false;

  // 시작 좌표와 패널 상태 저장
  function begin(event, source, id, level = current()) {
    if (level === null) return;
    gesture = {source, id, level, x: event.clientX, y: event.clientY, lastY: event.clientY,
      started: performance.now(), dragging: false};
    suppressClick = false;
  }

  // 이동량을 패널 위치에 반영
  function move(event, source, id, preventDefault) {
    if (gesture?.source !== source || gesture.id !== id) return;
    const distance = gesture.y - event.clientY;
    if (!gesture.dragging) {
      if (Math.abs(distance) < 8) return;
      if (Math.abs(event.clientX - gesture.x) > Math.abs(distance) ||
          (source === "content" && gesture.level === 2 && (distance > 0 || content.scrollTop > 0))) {
        gesture = null;
        return;
      }
      gesture.dragging = true;
    }
    preventDefault();
    gesture.lastY = event.clientY;
    const stops = heights();
    preview(Math.max(stops[0], Math.min(stops[2], stops[gesture.level] + distance)));
  }

  // 손을 뗀 위치에서 패널 단계 결정
  function end(source, id, cancelled = false) {
    if (gesture?.source !== source || gesture.id !== id) return;
    const {dragging, level, y, lastY, started} = gesture;
    gesture = null;
    if (!dragging) return;
    suppressClick = !cancelled;
    const distance = y - lastY;
    if (cancelled || Math.abs(distance) < 24) {
      settle(level);
      return;
    }
    const stops = heights();
    const momentumLimit = Math.min(85, (stops[1] - stops[0]) * .30);
    const momentum = Math.max(-momentumLimit, Math.min(momentumLimit,
      distance * 95 / Math.max(45, performance.now() - started)));
    const target = stops[level] + distance + momentum;
    const next = stops.reduce((nearest, stop, index) =>
      Math.abs(stop - target) < Math.abs(stops[nearest] - target) ? index : nearest, level);
    const adjacent = Math.max(0, Math.min(2, level + Math.sign(distance)));
    settle(next === level && Math.abs(distance) >= 52 && Math.abs(momentum) > 24 ? adjacent : next);
  }

  for (const surface of [handle, header]) {
    surface.addEventListener("pointerdown", event => {
      if (!event.isPrimary || event.button !== 0 || current() === null ||
          (surface === header && event.target.closest("button"))) return;
      begin(event, "handle", event.pointerId);
      surface.setPointerCapture(event.pointerId);
    });
    surface.addEventListener("pointermove", event =>
      move(event, "handle", event.pointerId, () => event.preventDefault()));
    surface.addEventListener("pointerup", event => end("handle", event.pointerId));
    surface.addEventListener("lostpointercapture", event => end("handle", event.pointerId, true));
  }

  handle.addEventListener("click", event => {
    if (suppressClick && event.detail) { suppressClick = false; return; }
    const level = current();
    if (level !== null) settle(level === 2 ? 1 : level + 1);
  });
  handle.addEventListener("keydown", event => {
    const level = current();
    if (level === null || !["ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const next = {ArrowUp: Math.min(level + 1, 2), ArrowDown: Math.max(level - 1, 0), Home: 2, End: 0};
    settle(next[event.key]);
  });

  content.addEventListener("touchstart", event => {
    if (event.touches.length !== 1 || event.target.closest("input,select,textarea")) return;
    const touch = event.touches[0];
    begin(touch, "content", touch.identifier);
  }, {passive:true});
  content.addEventListener("touchmove", event => {
    const touch = event.touches[0];
    if (event.touches.length !== 1 || !event.cancelable) {
      if (gesture?.source === "content") end("content", gesture.id, true);
      return;
    }
    move(touch, "content", touch.identifier, () => event.preventDefault());
  }, {passive:false});
  for (const type of ["touchend", "touchcancel"]) {
    content.addEventListener(type, event => {
      for (const touch of event.changedTouches) end("content", touch.identifier, type === "touchcancel");
    }, {passive:true});
  }
}
