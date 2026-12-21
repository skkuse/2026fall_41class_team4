"use strict";

// 지도 화면과 독립적으로 HTTP 요청, 시간 제한, 재시도를 관리한다.
window.VisitorAPI = (() => {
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

  async function search(payload, signal) {
    try {
      const result = await api("search", payload, signal);
      return {result, networkFallback: false};
    } catch (error) {
      if (!payload.use_ai || signal.aborted) throw error;
      const result = await api("search", {...payload, use_ai: false}, signal);
      return {result, networkFallback: true};
    }
  }

  return {api, search};
})();
