const state = {
  layout: null,
  views: [],
  status: null,
  toastTimer: null,
  refreshTimer: null,
  sharedTimer: null,
  eventFilter: "all",
  eventSource: null,
  sharedRefreshPromise: null,
  reconnecting: false,
};

const $ = (selector) => document.querySelector(selector);

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), ...(options.headers || {}) },
  });
  const type = response.headers.get("content-type") || "";
  const body = type.includes("json") ? await response.json() : await response.text();
  if (!response.ok) {
    const message = body?.error?.message || "请求未完成";
    const error = new Error(message);
    error.body = body;
    error.status = response.status;
    throw error;
  }
  return body;
}

function requestId(prefix) {
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function showToast(message) {
  const node = $("#toast");
  node.textContent = message;
  node.classList.add("show");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => node.classList.remove("show"), 3200);
}

function setOperationNotice(title, detail, code = "", requestIdValue = "") {
  $("#operation-title").textContent = title;
  $("#operation-detail").textContent = detail;
  $("#operation-meta").textContent = [
    code ? `错误码 ${code}` : "",
    requestIdValue ? `请求 ${requestIdValue}` : "",
  ].filter(Boolean).join(" · ");
  $("#operation-notice").hidden = false;
}

function clearOperationNotice() {
  $("#operation-notice").hidden = true;
}

function connectionCopy(status) {
  const connection = status.connection || {};
  if (connection.state === "online" && connection.camera === "online") {
    return ["K230 已连接", "画面与识别状态正在更新"];
  }
  if (connection.state === "degraded") {
    return ["连接不稳定", `最近有效帧为 ${connection.frame_age_ms ?? "—"} ms 前，板端识别仍在运行`];
  }
  if (connection.state === "online") {
    return ["摄像头没有新画面", "连接正常，但 K230 暂未产生有效帧"];
  }
  return ["K230 已断开", "最后收到的画面已停止更新，请检查 ADB/SSH 隧道和板端服务"];
}

function renderStatus(status) {
  state.status = status;
  const connection = status.connection || {};
  const [title, detail] = connectionCopy(status);
  const summary = $("#connection");
  summary.className = `status-summary ${connection.state || "offline"}`;
  $("#connection-title").textContent = title;
  $("#connection-detail").textContent = detail;
  $("#header-connection").className = `status-pill ${connection.state || "offline"}`;
  $("#header-connection span:last-child").textContent = connection.state === "online" ? "已连接" : connection.state === "degraded" ? "不稳定" : "已断开";

  const detection = status.detection || {};
  $("#detect-state").textContent = detection.locked ? "目标已锁定" : detection.ok ? "已发现候选目标" : "当前未识别到目标";
  $("#detect-fps").textContent = `${status.performance?.detect_fps ?? 0} FPS`;
  $("#frame-age").textContent = connection.frame_age_ms == null ? "—" : `${connection.frame_age_ms} ms`;
  $("#target-error").textContent = detection.error ? `X=${detection.error.x ?? "—"}  Y=${detection.error.y ?? "—"}` : "—";

  const offline = connection.state === "offline";
  $("#reconnect").hidden = !offline && connection.state !== "degraded";
  $("#reconnect-inline").hidden = !offline && connection.state !== "degraded";
  $("#system-notice").hidden = !offline;
  if (offline) {
    $("#notice-title").textContent = "无法连接 K230";
    $("#notice-detail").textContent = "本地隧道或板端服务不可用。检查 ADB/SSH 隧道和板端服务状态。";
    $("#notice-meta").textContent = "错误码 K230_OFFLINE";
  } else if (status.error?.code) {
    $("#system-notice").hidden = false;
    $("#notice-title").textContent = status.error.code === "CAMERA_NO_FRAME" ? "摄像头没有新画面" : "连接异常";
    $("#notice-detail").textContent = status.error.message || "连接仍可用，但部分能力受限。";
    $("#notice-meta").textContent = `错误码 ${status.error.code}`;
  }
  $("#diagnostics-json").textContent = JSON.stringify(status, null, 2);
  renderDiagnostics();
  renderCardTelemetry();
}

function viewInfo(key) { return state.views.find((view) => view.key === key); }

function viewUnavailableReason(reason) {
  const reasons = {
    legacy_k230_supports_annotated_only: "当前板端旧接口仅提供识别画面",
    k230_offline: "K230 已断开，画面暂不可用",
    target_quad_missing: "尚未识别到可透视校正的有效靶框",
  };
  return reasons[reason] || reason || "当前画面暂不可用";
}

function applyLayoutResult(result) {
  const existing = new Map((state.layout?.cards || []).map((card) => [card.id, card]));
  state.layout = {
    ...result,
    cards: result.cards.map((incoming) => Object.assign(existing.get(incoming.id) || {}, incoming)),
  };
}

function textNode(tag, text, className = "") {
  const node = document.createElement(tag);
  node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function optionList(selected) {
  return state.views.map((view) => {
    const option = document.createElement("option");
    option.value = view.key;
    option.textContent = `${view.name}${view.available ? "" : "（不可用）"}`;
    option.title = view.available ? view.description : viewUnavailableReason(view.reason);
    option.disabled = !view.available && view.key !== selected;
    option.selected = view.key === selected;
    return option;
  });
}

function streamUrl(view) { return `/api/v1/streams/${encodeURIComponent(view)}.mjpg?t=${Date.now()}`; }

function showFrameState(node, title, detail, retry = false) {
  const frameState = node.querySelector(".frame-state");
  frameState.querySelector("strong").textContent = title;
  frameState.querySelector("span").textContent = detail;
  frameState.querySelector(".frame-retry").hidden = !retry;
  node.classList.remove("streaming");
}

function startStream(node, card) {
  const img = node.querySelector(".stream");
  const info = viewInfo(card.view);
  node.classList.toggle("is-paused", Boolean(card.paused));
  if (card.paused) {
    img.removeAttribute("src");
    showFrameState(node, "显示已暂停", "K230 仍在持续识别，点击“继续显示”恢复画面");
    return;
  }
  if (!info?.available) {
    img.removeAttribute("src");
    showFrameState(node, "当前画面暂不可用", viewUnavailableReason(info?.reason));
    return;
  }
  showFrameState(node, "等待第一帧", "板端服务已连接，正在等待摄像头输出");
  img.onload = () => node.classList.add("streaming");
  img.onerror = () => showFrameState(node, "画面已中断", "最后有效帧已保留，正在等待连接恢复", true);
  img.src = streamUrl(card.view);
}

async function switchView(node, card, nextView, select) {
  const oldView = card.view;
  const info = viewInfo(nextView);
  if (!info?.available) {
    select.value = oldView;
    setOperationNotice("当前画面暂不可用", viewUnavailableReason(info?.reason), "VIEW_UNAVAILABLE");
    return;
  }
  node.querySelector(".switching-indicator").hidden = false;
  const candidate = new Image();
  const candidateUrl = streamUrl(nextView);
  const timeout = setTimeout(() => candidate.onerror?.(), 2500);
  candidate.onload = async () => {
    clearTimeout(timeout);
    card.view = nextView;
    try {
      await saveLayout();
      const img = node.querySelector(".stream");
      img.src = candidateUrl;
      node.querySelector(".view-description").textContent = info.description;
      node.querySelector(".frame-meta").textContent = `${info.name} · 等待状态`;
      showToast(`已显示“${info.name}”`);
    } catch (error) {
      card.view = oldView;
      select.value = oldView;
      setOperationNotice("无法切换画面", error.message, error.body?.error?.code || "LAYOUT_UPDATE_FAILED", error.body?.metadata?.request_id);
    } finally {
      node.querySelector(".switching-indicator").hidden = true;
    }
  };
  candidate.onerror = () => {
    clearTimeout(timeout);
    select.value = oldView;
    node.querySelector(".switching-indicator").hidden = true;
    setOperationNotice("无法显示这个画面", "新画面没有在规定时间内产生第一帧，已保留上一画面。", "K230_STREAM_UNAVAILABLE");
  };
  candidate.src = candidateUrl;
}

function updateCardViewText(node, card) {
  const info = viewInfo(card.view);
  const previewFps = info?.stream_fps ?? state.status?.performance?.preview_fps;
  node.querySelector(".view-description").textContent = info?.description || "当前画面暂不可用";
  node.querySelector(".frame-meta").textContent = `${info?.name || card.view} · ${previewFps ?? "—"} FPS · ${state.status?.connection?.frame_age_ms ?? "—"} ms`;
  const badge = node.querySelector(".availability-badge");
  badge.textContent = info?.available ? "可用" : "不可用";
  badge.className = `availability-badge ${info?.available ? "available" : "unavailable"}`;
}

function syncCardControls(node, card) {
  node.classList.toggle("span-2", card.span === 2);
  node.classList.toggle("is-paused", Boolean(card.paused));
  const pause = node.querySelector(".pause");
  const pauseLabel = card.paused ? "继续显示" : "暂停显示";
  pause.setAttribute("aria-label", pauseLabel);
  pause.setAttribute("title", pauseLabel);
  const expand = node.querySelector(".expand");
  const expandLabel = card.span === 2 ? "恢复双列" : "占满整行";
  expand.setAttribute("aria-label", expandLabel);
  expand.setAttribute("title", expandLabel);
}

function buildCard(card) {
  const node = $("#card-template").content.firstElementChild.cloneNode(true);
  node._visionCard = card;
  node.dataset.id = card.id;
  syncCardControls(node, card);
  const select = node.querySelector(".view-select");
  optionList(card.view).forEach((option) => select.append(option));
  updateCardViewText(node, card);
  startStream(node, card);
  node.dataset.view = card.view;
  node.dataset.paused = String(card.paused);

  select.addEventListener("change", () => switchView(node, card, select.value, select));
  node.querySelector(".pause").addEventListener("click", async () => {
    card.paused = !card.paused;
    await saveLayout();
    syncCardControls(node, card);
    startStream(node, card);
  });
  node.querySelector(".expand").addEventListener("click", async () => {
    card.span = card.span === 2 ? 1 : 2;
    await saveLayout();
    renderLayout();
  });
  const remove = async () => {
    if (state.layout.cards.length === 1) return showToast("至少保留一个画面");
    card.paused = true;
    node.querySelector(".stream").removeAttribute("src");
    state.layout.cards = state.layout.cards.filter((item) => item.id !== card.id);
    await saveLayout();
    renderLayout();
  };
  node.querySelector(".close").addEventListener("click", remove);
  node.querySelector(".save-frame").addEventListener("click", () => capture([card.view]));
  node.querySelector(".save-frame-menu").addEventListener("click", () => capture([card.view]));
  node.querySelector(".move-earlier").addEventListener("click", async () => moveCard(card.id, -1));
  node.querySelector(".move-later").addEventListener("click", async () => moveCard(card.id, 1));
  node.querySelector(".frame-retry").addEventListener("click", () => startStream(node, card));
  return node;
}

function renderCardTelemetry() {
  document.querySelectorAll(".video-card").forEach((node) => {
    const card = state.layout?.cards.find((item) => item.id === node.dataset.id);
    if (!card) return;
    const detection = state.status?.detection || {};
    const connection = state.status?.connection || {};
    const stale = connection.state !== "online" || (connection.frame_age_ms ?? 0) > 1000;
    node.classList.toggle("is-stale", stale);
    node.classList.toggle("is-offline", connection.state === "offline");
    const staleIndicator = node.querySelector(".stale-indicator");
    staleIndicator.hidden = !stale;
    staleIndicator.textContent = connection.state === "offline"
      ? "画面已中断"
      : `这不是最新画面 · ${connection.frame_age_ms ?? "—"} ms 前`;
    if (connection.state === "offline") {
      node.querySelector(".stream").removeAttribute("src");
      showFrameState(node, "画面已中断", "K230 已断开，旧帧不再作为实时画面显示", true);
    }
    updateCardViewText(node, card);
    node.querySelector(".detection-meta").textContent = card.view === "annotated"
      ? (detection.locked ? `目标已锁定 · X=${detection.error?.x ?? "—"} · Y=${detection.error?.y ?? "—"}` : detection.ok ? "已发现候选目标" : "当前未识别到目标")
      : `${viewInfo(card.view)?.name || card.view} · 处理诊断画面`;
  });
}

function renderDiagnostics() {
  const root = $("#diagnostics-metrics");
  const performance = state.status?.performance || {};
  const rows = [
    ["卡片数", state.layout?.cards?.length ?? 0],
    ["布局版本", state.layout?.version ?? "—"],
    ["采集 FPS", performance.capture_fps ?? "旧版未提供"],
    ["检测 FPS", performance.detect_fps ?? "—"],
    ["画面 FPS", performance.preview_fps ?? "旧版未提供"],
  ];
  root.replaceChildren(...rows.map(([label, value]) => {
    const row = document.createElement("div");
    row.replaceChildren(textNode("dt", label), textNode("dd", value, "mono"));
    return row;
  }));
}

function renderLayout() {
  if (!state.layout) return;
  const grid = $("#video-grid");
  const desired = new Set(state.layout.cards.map((card) => card.id));
  [...grid.children].forEach((node) => {
    if (!desired.has(node.dataset.id)) node.remove();
  });
  state.layout.cards.forEach((card, index) => {
    let node = [...grid.children].find((item) => item.dataset.id === card.id);
    if (!node || node._visionCard !== card || node.dataset.view !== card.view) {
      const replacement = buildCard(card);
      if (node) node.replaceWith(replacement);
      node = replacement;
    }
    syncCardControls(node, card);
    if (node.dataset.paused !== String(card.paused)) {
      startStream(node, card);
      node.dataset.paused = String(card.paused);
    }
    const current = grid.children[index];
    if (current !== node) grid.insertBefore(node, current || null);
  });
  $("#layout-version").textContent = `布局版本 ${state.layout.version}`;
  renderDiagnostics();
  $("#view-capability-text").textContent = state.views.filter((view) => !view.available).map((view) => `${view.name}：${viewUnavailableReason(view.reason)}`).join("；");
  $("#view-capability").hidden = !state.views.some((view) => !view.available);
}

async function saveLayout() {
  const payload = {
    request_id: requestId("layout"),
    actor: { type: "human", id: "local-ui" },
    expected_layout_version: state.layout.version,
    columns: 2,
    cards: state.layout.cards,
  };
  try {
    const result = await api("/api/v1/layout", { method: "PUT", body: JSON.stringify(payload) });
    applyLayoutResult(result);
    clearOperationNotice();
  } catch (error) {
    if (error.body?.error?.code === "LAYOUT_VERSION_CONFLICT") {
      const result = await api("/api/v1/layout");
      applyLayoutResult(result);
      renderLayout();
      setOperationNotice("布局已被其他操作更新", "已读取最新版本，请重新确认本次调整。", "LAYOUT_VERSION_CONFLICT", error.body?.metadata?.request_id);
    }
    throw error;
  }
}

async function moveCard(id, offset) {
  const index = state.layout.cards.findIndex((card) => card.id === id);
  const target = index + offset;
  if (index < 0 || target < 0 || target >= state.layout.cards.length) return;
  [state.layout.cards[index], state.layout.cards[target]] = [state.layout.cards[target], state.layout.cards[index]];
  await saveLayout();
  renderLayout();
}

async function capture(views = null) {
  const button = $("#capture");
  button.disabled = true;
  button.textContent = "正在保存…";
  const selected = views || [...new Set(state.layout.cards.filter((card) => !card.paused && viewInfo(card.view)?.available).map((card) => card.view))];
  try {
    const data = await api("/api/v1/keyframes", { method: "POST", body: JSON.stringify({ request_id: requestId("keyframe"), actor: { type: "human", id: "local-ui" }, reason: "human_capture", views: selected.length ? selected : ["annotated"] }) });
    button.textContent = "正在验证…";
    await api(`/api/v1/keyframes/${data.id}`);
    showToast("关键帧已保存");
    await Promise.all([loadKeyframes(), loadEvents()]);
  } catch (error) {
    setOperationNotice("未能保存关键帧", error.message, error.body?.error?.code || "KEYFRAME_CAPTURE_FAILED", error.body?.metadata?.request_id);
  } finally {
    button.disabled = false;
    button.textContent = "保存关键帧";
  }
}

async function loadKeyframes() {
  const data = await api("/api/v1/keyframes?limit=20");
  const root = $("#keyframes");
  if (!data.keyframes.length) return;
  root.className = "timeline";
  root.replaceChildren(...data.keyframes.map((item) => {
    const node = document.createElement("button");
    node.type = "button";
    node.className = "timeline-item";
    node.replaceChildren(
      textNode("strong", item.reason),
      textNode("small", `${new Date(item.captured_at).toLocaleString()} · ${item.synchronized ? "各画面来自同一帧" : "各画面不是完全同一帧"}`),
    );
    node.addEventListener("click", () => openKeyframe(item));
    return node;
  }));
}

function openKeyframe(item) {
  $("#keyframe-title").textContent = "关键帧详情";
  $("#keyframe-subtitle").textContent = `${item.reason} · ${new Date(item.captured_at).toLocaleString()}`;
  const gallery = document.createElement("div");
  gallery.className = "keyframe-gallery";
  for (const view of item.views || []) {
    const figure = document.createElement("figure");
    const image = document.createElement("img");
    image.src = view.url;
    image.alt = `${view.view} 关键帧`;
    image.loading = "lazy";
    figure.replaceChildren(image, textNode("figcaption", `${view.view} · frame ${view.frame_id ?? "—"}`));
    gallery.append(figure);
  }
  $("#keyframe-detail").replaceChildren(
    textNode("p", item.synchronized ? "各画面来自同一帧" : "各画面不是完全同一帧，请查看各自 frame_id"),
    gallery,
    textNode("pre", JSON.stringify(item, null, 2)),
  );
  $("#keyframe-dialog").showModal();
}

async function loadEvents() {
  const data = await api("/api/v1/events?limit=100");
  const events = state.eventFilter === "all" ? data.events : data.events.filter((event) => event.actor_type === state.eventFilter || (state.eventFilter === "error" && event.severity === "error"));
  const root = $("#events");
  if (!events.length) return;
  root.className = "timeline";
  root.replaceChildren(...events.slice(0, 200).map((event) => {
    const node = document.createElement("div");
    node.className = "timeline-item";
    node.replaceChildren(
      textNode("strong", event.type),
      textNode("small", `${new Date(event.occurred_at).toLocaleString()} · ${event.actor_type || event.source}`),
    );
    return node;
  }));
}

async function refreshStatus() {
  try {
    renderStatus(await api("/api/v1/status"));
  } catch (error) {
    renderStatus({ connection: { state: "offline", camera: "unknown" }, detection: {}, performance: {}, error: { code: "K230_OFFLINE", message: "无法连接 K230" } });
  }
}

async function refreshSharedState() {
  if (!state.layout) return;
  if (state.sharedRefreshPromise) return state.sharedRefreshPromise;
  state.sharedRefreshPromise = (async () => {
    try {
      const layout = await api("/api/v1/layout");
      if (layout.version !== state.layout.version) {
        applyLayoutResult(layout);
        renderLayout();
        showToast("Agent 或另一个页面已更新布局");
      }
      await loadEvents();
    } catch (error) {
      console.warn("shared state refresh failed", error);
    } finally {
      state.sharedRefreshPromise = null;
    }
  })();
  return state.sharedRefreshPromise;
}

async function initialize() {
  try {
    const [views, layout] = await Promise.all([api("/api/v1/views"), api("/api/v1/layout")]);
    state.views = views.views;
    state.layout = layout;
    renderLayout();
    await Promise.all([refreshStatus(), loadKeyframes(), loadEvents()]);
  } catch (error) {
    setOperationNotice("控制台暂时无法启动", error.message, "GATEWAY_STARTUP_FAILED");
  }
  state.eventSource = new EventSource("/api/v1/events/stream");
  state.eventSource.onmessage = async () => {
    await refreshSharedState();
  };
  state.eventSource.addEventListener("dashboard.layout.updated", refreshSharedState);
  state.eventSource.addEventListener("keyframe.captured", async () => {
    await Promise.all([loadKeyframes(), loadEvents()]);
  });
  state.eventSource.onerror = () => {
    // EventSource reconnects itself; the slower poll below remains the fallback.
  };
  state.refreshTimer = setInterval(refreshStatus, 1000);
  state.sharedTimer = setInterval(refreshSharedState, 5000);
}

async function reconnect() {
  if (state.reconnecting) return;
  state.reconnecting = true;
  const buttons = [$("#reconnect"), $("#reconnect-inline"), $("#notice-retry")];
  buttons.forEach((button) => {
    button.disabled = true;
    button.dataset.originalText ||= button.textContent;
    button.textContent = "正在重连…";
  });
  showToast("正在重新连接 K230…");

  try {
    for (let attempt = 1; attempt <= 5; attempt += 1) {
      setOperationNotice(
        "正在重新连接 K230",
        `正在进行第 ${attempt}/5 次连接检查，并等待摄像头产生新画面。`,
        "RECONNECTING",
      );
      await refreshStatus();
      const connection = state.status?.connection || {};
      if (connection.state === "online" && connection.camera === "online") {
        const views = await api("/api/v1/views");
        state.views = views.views;
        document.querySelectorAll(".video-card").forEach((node) => {
          const card = state.layout?.cards.find((item) => item.id === node.dataset.id);
          if (!card) return;
          const select = node.querySelector(".view-select");
          select.replaceChildren(...optionList(card.view));
          updateCardViewText(node, card);
          startStream(node, card);
        });
        clearOperationNotice();
        showToast("连接已恢复，画面正在重新加载");
        return;
      }
      if (attempt < 5) await new Promise((resolve) => setTimeout(resolve, 150));
    }
    setOperationNotice(
      "仍无法连接 K230",
      "已连续检查 5 次，但板端服务或摄像头仍未恢复。请查看连接与性能诊断。",
      "K230_OFFLINE",
    );
    showToast("重连未成功，已保留诊断信息");
  } finally {
    state.reconnecting = false;
    buttons.forEach((button) => {
      button.disabled = false;
      button.textContent = button.dataset.originalText;
    });
  }
}

function openDiagnostics() {
  $("#diagnostics-dialog").showModal();
  $("#diagnostics-json").focus();
}

$("#capture").addEventListener("click", () => capture());
$("#add-card-secondary").addEventListener("click", async () => {
  if (state.layout.cards.length >= 2) return setOperationNotice("无法添加更多画面", "同时最多显示两个画面。", "LAYOUT_LIMIT_EXCEEDED");
  const available = state.views.find((view) => view.available)?.key || "annotated";
  state.layout.cards.push({ id: `card-${Date.now()}`, view: available, span: 1, paused: false });
  await saveLayout();
  renderLayout();
  showToast("画面已添加");
});
$("#reconnect").addEventListener("click", reconnect);
$("#reconnect-inline").addEventListener("click", reconnect);
$("#notice-retry").addEventListener("click", reconnect);
$("#notice-diagnostics").addEventListener("click", openDiagnostics);
$("#footer-diagnostics").addEventListener("click", openDiagnostics);
$("#open-diagnostics").addEventListener("click", openDiagnostics);
$("#dismiss-operation-notice").addEventListener("click", clearOperationNotice);
$("#reset-layout").addEventListener("click", async () => {
  state.layout.cards = [
    { id: "card-a", view: "raw", span: 1, paused: false },
    { id: "card-b", view: "annotated", span: 1, paused: false },
  ];
  await saveLayout();
  renderLayout();
  showToast("已恢复默认布局");
});
$("#event-filter").addEventListener("change", async (event) => { state.eventFilter = event.target.value; await loadEvents(); });
$("#refresh-keyframes").addEventListener("click", loadKeyframes);
$("#refresh-events").addEventListener("click", loadEvents);
$("#copy-diagnostics").addEventListener("click", async () => { await navigator.clipboard.writeText($("#diagnostics-json").textContent); showToast("诊断 JSON 已复制"); });

initialize();
