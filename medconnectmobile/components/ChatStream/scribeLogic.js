const POLL_INTERVAL_MS = 2000;
const MAX_POLL_ATTEMPTS = 30;
const REQUEST_TIMEOUT_MS = 15000;

export const SCRIBE_GROUPS = [
  { key: "conflicts", label: "Cần xác minh", defaultSelected: false, selectable: true, badge: "Mặc định bỏ chọn", tone: "warning" },
  { key: "unconfirmed_booking_details", label: "Thông tin khi đặt lịch", defaultSelected: false, selectable: true, badge: "Chưa xác nhận · Mặc định bỏ chọn", tone: "neutral" },
  { key: "findings", label: "Triệu chứng", defaultSelected: true, selectable: true },
  { key: "medication_history", label: "Thuốc đã dùng & đáp ứng", defaultSelected: true, selectable: true },
  { key: "relevant_history", label: "Tiền sử liên quan", defaultSelected: true, selectable: true },
  { key: "allergies", label: "Dị ứng", defaultSelected: true, selectable: true },
  { key: "reported_vitals", label: "Chỉ số bệnh nhân cung cấp", defaultSelected: true, selectable: true },
  { key: "unanswered_questions", label: "Câu hỏi chưa được trả lời", defaultSelected: false, selectable: false, badge: "Chỉ nhắc lại · Không chọn", tone: "muted" },
];

const CATEGORY_LABELS = {
  findings: "Triệu chứng",
  medication_history: "Thuốc đã dùng",
  relevant_history: "Tiền sử",
  allergies: "Dị ứng",
  reported_vitals: "Chỉ số tự đo",
};

// Exact enums from medical_scribe/ai/schema.py (FindingStatus & MedicationStatus).
const STATUS_LABELS = {
  reported: "Ghi nhận",
  denied: "Phủ nhận",
  uncertain: "Chưa chắc chắn",
  used: "Đã dùng",
  current: "Đang dùng",
  stopped: "Đã ngừng",
};

const GROUP_DETAIL_FIELDS = {
  findings: [
    ["location", "Vị trí"],
    ["duration", "Thời gian"],
    ["frequency", "Tần suất"],
    ["severity", "Mức độ"],
    ["progression", "Diễn biến"],
    ["aggravating_factors", "Yếu tố tăng"],
    ["relieving_factors", "Yếu tố giảm"],
  ],
  medication_history: [
    ["dose", "Liều dùng"],
    ["duration", "Thời gian"],
    ["response", "Đáp ứng"],
  ],
  relevant_history: [
    ["relationship", "Đối tượng"],
    ["timeframe", "Thời điểm"],
  ],
  allergies: [["reaction", "Phản ứng"]],
  reported_vitals: [["measured_at", "Thời điểm"]],
};

const ROLE_LABELS = { PATIENT: "Bệnh nhân", DOCTOR: "Bác sĩ" };
const SOURCE_STATUS_LABELS = { CURRENT: "Nguồn gốc", EDITED: "Đã sửa", DELETED: "Đã xóa" };

// Actual backend error codes from medical_scribe/{views,tasks,services,ai/*}.py.
const ERROR_CODE_MESSAGES = {
  EMPTY_SOURCES: "Chưa có tin nhắn hoặc lý do đặt lịch đủ để tạo bản nháp.",
  INVALID_INPUT: "Dữ liệu hội thoại chưa hợp lệ để tạo bản nháp.",
  INPUT_TOO_LARGE: "Hội thoại quá dài, vượt giới hạn xử lý.",
  STREAM_ERROR: "Không thể đọc tin nhắn hội thoại lúc này. Vui lòng thử lại.",
  PERMISSION_DENIED: "Bạn không có quyền thực hiện thao tác này cho lần khám hiện tại.",
  GENERATION_IN_PROGRESS: "Đang có yêu cầu tạo bản nháp khác cho lần khám này. Vui lòng chờ.",
  TIMEOUT: "Yêu cầu tạo bản nháp quá thời gian chờ. Vui lòng thử lại.",
  NETWORK_ERROR: "Lỗi kết nối tới dịch vụ AI. Vui lòng thử lại.",
  RATE_LIMITED: "Hệ thống AI đang bận. Vui lòng thử lại sau ít phút.",
  PROVIDER_UNAVAILABLE: "Dịch vụ AI tạm thời gián đoạn. Bạn vẫn có thể nhập tay.",
  AUTH_ERROR: "Dịch vụ AI đang gặp lỗi cấu hình. Bạn vẫn có thể nhập tay.",
  PROVIDER_REQUEST_ERROR: "Dịch vụ AI từ chối yêu cầu. Bạn vẫn có thể nhập tay.",
  PROVIDER_ERROR: "Dịch vụ AI gặp sự cố. Bạn vẫn có thể nhập tay.",
  CONFIG_ERROR: "Tính năng AI chưa được cấu hình. Bạn vẫn có thể nhập tay.",
  ENQUEUE_FAILED: "Chưa thể xếp hàng xử lý bản nháp. Vui lòng thử lại.",
  INTERNAL_ERROR: "Hệ thống gặp sự cố khi tạo bản nháp. Bạn vẫn có thể nhập tay.",
  AI_ERROR: "Dịch vụ AI gặp sự cố. Bạn vẫn có thể nhập tay.",
  TRUNCATED_OUTPUT: "Kết quả AI bị cắt ngắn. Vui lòng thử lại.",
  EMPTY_OUTPUT: "AI không trả về nội dung. Vui lòng thử lại.",
  INVALID_OUTPUT: "Kết quả AI không hợp lệ. Vui lòng thử lại.",
  INVALID_SCHEMA: "Kết quả AI không đúng định dạng. Vui lòng thử lại.",
  INVALID_SOURCE_REF: "Kết quả AI dẫn nguồn không hợp lệ. Vui lòng thử lại.",
  UNRELIABLE_OUTPUT: "Không thể tạo bản nháp đáng tin cậy từ hội thoại hiện tại.",
};

export const DEFAULT_SCRIBE_ERROR_MESSAGE =
  "Không thể tạo bản nháp lúc này. Bạn vẫn có thể tiếp tục nhập tay.";

export const getScribeErrorMessage = (errorCode) =>
  typeof errorCode === "string" && errorCode.trim()
    ? ERROR_CODE_MESSAGES[errorCode.trim().toUpperCase()] || DEFAULT_SCRIBE_ERROR_MESSAGE
    : DEFAULT_SCRIBE_ERROR_MESSAGE;

// Never surface raw server bodies for Scribe endpoints; map error_code or HTTP status only.
function getSafeScribeHttpError(error, fallback = DEFAULT_SCRIBE_ERROR_MESSAGE) {
  const code = error?.response?.data?.error_code;
  if (typeof code === "string" && code.trim()) {
    const mapped = ERROR_CODE_MESSAGES[code.trim().toUpperCase()];
    if (mapped) return mapped;
  }
  const status = error?.response?.status;
  if (!error?.response) {
    if (error?.code === "ECONNABORTED" || error?.code === "ETIMEDOUT" || /timeout/i.test(String(error?.message || ""))) {
      return ERROR_CODE_MESSAGES.TIMEOUT;
    }
    return "Không thể kết nối đến máy chủ. Vui lòng kiểm tra mạng và thử lại.";
  }
  if (status === 401 || status === 403) return ERROR_CODE_MESSAGES.PERMISSION_DENIED;
  if (status === 404) return "Không tìm thấy bản nháp hoặc lần khám.";
  if (status === 409) return ERROR_CODE_MESSAGES.GENERATION_IN_PROGRESS;
  if (status === 429) return ERROR_CODE_MESSAGES.RATE_LIMITED;
  if (typeof status === "number" && status >= 500) return "Máy chủ đang gặp sự cố. Vui lòng thử lại sau.";
  return fallback;
}

const createIdempotencyKey = () =>
  typeof globalThis?.crypto?.randomUUID === "function"
    ? globalThis.crypto.randomUUID()
    : `scribe-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;

export const getScribeScopeKey = (user, appointment) =>
  user?.id != null && appointment?.id != null ? `${user.id}:${appointment.id}` : null;

export const canUseScribe = ({ user, appointment }) =>
  Boolean(
    user?.role === "DOCTOR" &&
      user.id != null &&
      appointment?.id != null &&
      appointment.status === "PENDING" &&
      appointment.doctor != null &&
      String(appointment.doctor) === String(user.id),
  );

export const isAbortError = (error) =>
  error?.code === "ERR_CANCELED" || error?.name === "CanceledError" || error?.name === "AbortError";

const isDefinitiveClientRejection = (error) => {
  const s = error?.response?.status;
  return Number.isInteger(s) && s >= 400 && s < 500 && s !== 408 && s !== 429;
};

const isAccessDeniedOrMissing = (error) => {
  const s = error?.response?.status;
  return s === 401 || s === 403 || s === 404;
};

const makeAbort = () => (typeof AbortController !== "undefined" ? new AbortController() : null);

export function formatSourceTimestamp(value, { includeYear = false } = {}) {
  if (!value) return "";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "";
  const p = (n) => String(n).padStart(2, "0");
  const base = `${p(d.getHours())}:${p(d.getMinutes())} ${p(d.getDate())}/${p(d.getMonth() + 1)}`;
  return includeYear ? `${base}/${d.getFullYear()}` : base;
}

export const formatRoleLabel = (role) =>
  typeof role === "string" ? ROLE_LABELS[role.toUpperCase()] || "Không rõ" : "Không rõ";

export const hasChangedSources = (draft) =>
  Array.isArray(draft?.sources) &&
  draft.sources.some((s) => s?.status === "EDITED" || s?.status === "DELETED");

export const canUseDraft = (draft, { freshnessCheckFailed = false } = {}) =>
  Boolean(
    draft?.status === "READY" &&
      !freshnessCheckFailed &&
      !hasChangedSources(draft) &&
      (draft.freshness === "CURRENT" || draft.freshness === "NEW_MESSAGES"),
  );

export function getFreshnessNotice(draft, { freshnessCheckFailed = false } = {}) {
  if (!draft) return null;
  if (freshnessCheckFailed) {
    return {
      level: "UNVERIFIED",
      tone: "warning",
      blocked: true,
      title: "Chưa kiểm tra được độ mới của nguồn",
      message: "Không thể xác minh nguồn đối chiếu lúc này. Đã tạm khóa chọn mục; vui lòng kiểm tra lại hoặc nhập tay.",
    };
  }
  const level = hasChangedSources(draft) ? "CHANGED" : draft.freshness;
  if (level === "CURRENT") {
    return {
      level,
      tone: "success",
      blocked: false,
      title: "Nguồn đối chiếu đang mới nhất",
      message: "Tất cả nguồn trích dẫn đều khớp với thời điểm tạo bản nháp.",
    };
  }
  if (level === "NEW_MESSAGES") {
    return {
      level,
      tone: "warning",
      blocked: false,
      title: "Bản nháp đã cũ — có tin nhắn mới",
      message: "Có tin nhắn mới sau khi tạo bản nháp. Bạn có thể xem tin mới, tiếp tục duyệt hoặc tạo lại.",
    };
  }
  if (level === "CHANGED") {
    return {
      level,
      tone: "danger",
      blocked: true,
      title: "Nguồn trích dẫn đã thay đổi",
      message:
        draft.status === "APPROVED"
          ? "Một hoặc nhiều nguồn của bản nháp đã duyệt đã bị sửa hoặc xóa. Hồ sơ đã lưu vẫn được giữ nguyên."
          : "Một hoặc nhiều nguồn đã bị sửa hoặc xóa. Không thể chọn dùng bản nháp này; vui lòng tạo lại.",
    };
  }
  return {
    level: "UNVERIFIED",
    tone: "warning",
    blocked: true,
    title: "Chưa thể xác minh nguồn đối chiếu",
    message: "Hệ thống chưa xác minh được độ mới của nguồn. Đã tạm khóa chọn mục; vui lòng kiểm tra lại hoặc nhập tay.",
  };
}

export const getVisibleGroups = (payload) =>
  !payload || typeof payload !== "object"
    ? []
    : SCRIBE_GROUPS.filter((g) => Array.isArray(payload[g.key]) && payload[g.key].length > 0).map(
        (g) => ({ ...g, items: payload[g.key] }),
      );

export function getSelectableItemIds(payload) {
  const ids = new Set();
  for (const g of getVisibleGroups(payload)) {
    if (!g.selectable) continue;
    for (const item of g.items) {
      if (item?.id != null && String(item.id).trim() !== "") ids.add(String(item.id));
    }
  }
  return ids;
}

export function buildDefaultSelections(payload) {
  const selected = {};
  for (const g of getVisibleGroups(payload)) {
    if (!g.selectable || !g.defaultSelected) continue;
    for (const item of g.items) {
      if (item?.id != null && String(item.id).trim() !== "") selected[String(item.id)] = true;
    }
  }
  return selected;
}

export function getSelectionCounts(payload, selectedIds = {}) {
  const selectable = getSelectableItemIds(payload);
  let selected = 0;
  for (const id of selectable) if (selectedIds[id]) selected += 1;
  return { selected, total: selectable.size };
}

export const getSelectedApplicableItemIds = (payload, selectedIds = {}) =>
  [...getSelectableItemIds(payload)].filter((id) => Boolean(selectedIds[id]));

const APPLIED_SECTION_SPECS = [
  { key: "findings", heading: "Triệu chứng", filter: (item) => item?.status !== "denied" },
  { key: "findings", heading: "Triệu chứng phủ nhận", filter: (item) => item?.status === "denied" },
  { key: "medication_history", heading: "Thuốc đã sử dụng" },
  { key: "relevant_history", heading: "Tiền sử liên quan" },
  { key: "allergies", heading: "Dị ứng" },
  { key: "reported_vitals", heading: "Chỉ số bệnh nhân cung cấp" },
  { key: "unconfirmed_booking_details", heading: "Thông tin khi đặt lịch" },
  { key: "conflicts", heading: "Cần xác minh" },
];

function formatAppliedItemLine(item, groupKey) {
  const fmt = formatScribeItem(item, groupKey);
  const status = typeof item?.status === "string" ? item.status.trim() : "";
  const categoryLabel = item?.category && CATEGORY_LABELS[item.category];
  const prefix =
    (groupKey === "unconfirmed_booking_details" || groupKey === "conflicts") && categoryLabel
      ? `[${categoryLabel}] `
      : "";
  const meta = [];

  if (status && status !== "reported" && !(groupKey === "findings" && status === "denied")) {
    meta.push(STATUS_LABELS[status] || status);
  }
  for (const d of fmt.details) meta.push(`${d.label}: ${d.value}`);

  return meta.length > 0 ? `- ${prefix}${fmt.title} (${meta.join("; ")})` : `- ${prefix}${fmt.title}`;
}

export function buildAppliedSymptomsText(draft, selectedIds = {}, { appointmentCreatedAt = null } = {}) {
  const payload = draft?.structured_payload;
  if (!payload || typeof payload !== "object") return "";

  const bookingTime = formatSourceTimestamp(
    draft.sources?.find((s) => String(s?.ref) === "r1")?.created_at ?? appointmentCreatedAt,
    { includeYear: true },
  );

  const sections = [];
  for (const spec of APPLIED_SECTION_SPECS) {
    const rawItems = Array.isArray(payload[spec.key]) ? payload[spec.key] : [];
    const selectedItems = rawItems.filter((item) => {
      if (item?.id == null) return false;
      const id = String(item.id);
      if (id.trim() === "" || !selectedIds[id]) return false;
      return spec.filter ? spec.filter(item) : true;
    });
    if (selectedItems.length === 0) continue;

    const heading =
      spec.key === "unconfirmed_booking_details"
        ? bookingTime
          ? `${spec.heading} (lúc đặt lịch ${bookingTime}):`
          : `${spec.heading} (chỉ ghi nhận khi đặt lịch):`
        : `${spec.heading}:`;

    sections.push([heading, ...selectedItems.map((item) => formatAppliedItemLine(item, spec.key))].join("\n"));
  }

  return sections.join("\n\n");
}

export function formatScribeItem(item, groupKey) {
  if (!item || typeof item !== "object") {
    return { title: String(item ?? ""), isDenied: false, badges: [], details: [] };
  }

  let title = "";
  if (groupKey === "findings") title = item.symptom || "";
  else if (groupKey === "medication_history") title = item.medication || "";
  else if (groupKey === "relevant_history") title = item.condition || "";
  else if (groupKey === "allergies") title = item.substance || "";
  else if (groupKey === "reported_vitals") {
    const val = [item.value, item.unit].filter(Boolean).join(" ");
    title = [item.name, val].filter(Boolean).join(": ");
  } else {
    title = item.text || "";
  }

  const badges = [];
  const status = typeof item.status === "string" ? item.status.trim() : "";
  const isDenied = status === "denied";
  if (status) {
    badges.push({
      key: "status",
      label: STATUS_LABELS[status] || status,
      tone: isDenied ? "danger" : status === "uncertain" ? "warning" : "info",
    });
  }
  if (item.category && CATEGORY_LABELS[item.category]) {
    badges.push({ key: "category", label: CATEGORY_LABELS[item.category], tone: "neutral" });
  }

  const details = (GROUP_DETAIL_FIELDS[groupKey] || [])
    .filter(([k]) => item[k] != null && String(item[k]).trim() !== "")
    .map(([k, label]) => ({ key: k, label, value: String(item[k]).trim() }));

  return { title: title || "Mục ghi chú", isDenied, badges, details };
}

export function resolveItemSources(item, sources = []) {
  const byRef = new Map(
    (Array.isArray(sources) ? sources : []).filter((s) => s?.ref != null).map((s) => [String(s.ref), s]),
  );
  return (Array.isArray(item?.sources) ? item.sources : []).map((rawRef) => {
    const ref = String(rawRef);
    const src = byRef.get(ref);
    if (!src) {
      return {
        ref,
        text: "Không tìm thấy nội dung nguồn đối chiếu.",
        roleLabel: "Không rõ",
        timeLabel: "",
        status: "MISSING",
        statusLabel: "Thiếu nguồn",
        isChanged: true,
        isDeleted: false,
      };
    }
    const isDeleted = src.status === "DELETED";
    const isChanged = isDeleted || src.status === "EDITED";
    return {
      ref,
      text: isDeleted ? "Tin nhắn này đã bị xóa." : String(src.text ?? ""),
      roleLabel: formatRoleLabel(src.role),
      timeLabel: formatSourceTimestamp(src.created_at),
      status: src.status || "CURRENT",
      statusLabel: SOURCE_STATUS_LABELS[src.status] || src.status || "Không rõ",
      isChanged,
      isDeleted,
    };
  });
}

export const createInitialScribeState = () => ({
  scopeKey: null,
  allowed: false,
  phase: "idle", // idle | submitting | polling | ready | failed | timeout | error | dismissed
  requestId: null,
  requestStatus: null,
  errorCode: null,
  errorMessage: null,
  pollCount: 0,
  draft: null,
  selectedIds: {},
  dismissing: false,
  checkingFreshness: false,
  freshnessCheckFailed: false,
  lastForceRegenerate: false,
  pendingRetryForceRegenerate: null,
});

export function createScribeController({ createAuthApi, endpoints, onStateChange }) {
  let state = createInitialScribeState();
  let epoch = 0;
  let appointmentId = null;
  let accessToken = null;
  let modalOpen = false;
  let appActive = true;
  let pollTimer = null;
  let activeAbort = null;
  let inFlight = null; // null | "post" | "poll" | "dismiss"
  let pendingPost = null; // { key, forceRegenerate }

  const emit = (patch) => {
    state = { ...state, ...patch };
    onStateChange(state);
  };

  const stopTimer = () => {
    if (pollTimer !== null) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  };

  const cancelAll = () => {
    epoch += 1;
    stopTimer();
    activeAbort?.abort();
    activeAbort = null;
    inFlight = null;
  };

  const resetScope = (scopeKey, allowed) => {
    cancelAll();
    pendingPost = null;
    emit({ ...createInitialScribeState(), scopeKey, allowed });
  };

  const isLiveRequest = () =>
    state.requestId != null && (state.requestStatus === "QUEUED" || state.requestStatus === "PROCESSING");

  const valid = (captured) => captured === epoch && state.allowed && Boolean(accessToken);
  const canPollNow = () => state.allowed && accessToken && appointmentId != null && modalOpen && appActive;
  const requestConfig = (headers) => ({
    timeout: REQUEST_TIMEOUT_MS,
    ...(headers ? { headers } : {}),
    ...(activeAbort ? { signal: activeAbort.signal } : {}),
  });

  const discardSensitiveState = (errorMessage) => {
    stopTimer();
    pendingPost = null;
    emit({
      phase: "error",
      requestId: null,
      requestStatus: null,
      errorCode: null,
      errorMessage,
      pollCount: 0,
      draft: null,
      selectedIds: {},
      dismissing: false,
      checkingFreshness: false,
      freshnessCheckFailed: false,
      pendingRetryForceRegenerate: null,
    });
  };

  const schedulePoll = (captured) => {
    stopTimer();
    if (!canPollNow() || !valid(captured)) return;
    pollTimer = setTimeout(() => {
      pollTimer = null;
      if (canPollNow() && valid(captured)) pollOnce();
    }, POLL_INTERVAL_MS);
  };

  const applyDraft = (draft, captured) => {
    if (!valid(captured)) return;
    if (!draft || typeof draft !== "object") {
      emit({
        phase: state.draft ? "ready" : "error",
        requestStatus: "SUCCEEDED",
        checkingFreshness: false,
        freshnessCheckFailed: Boolean(state.draft),
        errorMessage: "Không đọc được nội dung bản nháp. Vui lòng thử lại.",
      });
      return;
    }
    if (draft.status === "DISMISSED") {
      emit({
        phase: "dismissed",
        requestStatus: "SUCCEEDED",
        draft,
        selectedIds: {},
        errorCode: null,
        errorMessage: null,
        checkingFreshness: false,
        freshnessCheckFailed: false,
        pendingRetryForceRegenerate: null,
      });
      return;
    }
    if (draft.status === "APPROVED") {
      emit({
        phase: "ready",
        requestStatus: "SUCCEEDED",
        draft,
        selectedIds: {},
        errorCode: null,
        errorMessage: null,
        checkingFreshness: false,
        freshnessCheckFailed: false,
        pendingRetryForceRegenerate: null,
      });
      return;
    }
    const sameDraft = state.draft?.id != null && String(state.draft.id) === String(draft.id);
    const selectable = getSelectableItemIds(draft.structured_payload);
    const nextSelectedIds = sameDraft
      ? Object.fromEntries([...selectable].filter((id) => state.selectedIds[id]).map((id) => [id, true]))
      : buildDefaultSelections(draft.structured_payload);

    emit({
      phase: "ready",
      requestStatus: "SUCCEEDED",
      draft,
      selectedIds: nextSelectedIds,
      errorCode: null,
      errorMessage: null,
      checkingFreshness: false,
      freshnessCheckFailed: false,
      pendingRetryForceRegenerate: null,
    });
  };

  const pollOnce = async ({ resetCount = false, backgroundRefresh = false } = {}) => {
    if (!canPollNow() || state.requestId == null || inFlight !== null) return false;

    stopTimer();
    const captured = epoch;
    const nextAttempt = resetCount ? 1 : state.pollCount + 1;
    inFlight = "poll";
    activeAbort = makeAbort();

    emit(
      backgroundRefresh
        ? { checkingFreshness: true, errorMessage: null }
        : {
            phase: state.draft && state.phase === "ready" ? "ready" : "polling",
            pollCount: nextAttempt - 1,
            checkingFreshness: Boolean(state.draft),
            errorMessage: null,
          },
    );

    try {
      const url = endpoints.scribe_note_draft_request(appointmentId, state.requestId);
      const res = await createAuthApi(accessToken).get(url, requestConfig());
      if (!valid(captured)) return false;
      inFlight = null;
      activeAbort = null;

      const data = res?.data || {};
      if (data.status === "SUCCEEDED") {
        applyDraft(data.draft, captured);
        return true;
      }
      if (data.status === "FAILED") {
        emit({
          phase: state.draft && backgroundRefresh ? "ready" : "failed",
          requestStatus: "FAILED",
          errorCode: data.error_code || null,
          errorMessage: getScribeErrorMessage(data.error_code),
          checkingFreshness: false,
          freshnessCheckFailed: false,
          pendingRetryForceRegenerate: null,
        });
        return false;
      }
      if (nextAttempt >= MAX_POLL_ATTEMPTS) {
        emit({
          phase: "timeout",
          requestStatus: data.status || state.requestStatus || "PROCESSING",
          pollCount: nextAttempt,
          checkingFreshness: false,
          errorMessage: "Yêu cầu đang xử lý lâu hơn dự kiến. Bạn có thể kiểm tra lại hoặc tiếp tục nhập tay.",
        });
        return false;
      }
      emit({
        phase: "polling",
        requestStatus: data.status || "PROCESSING",
        pollCount: nextAttempt,
        checkingFreshness: false,
        errorMessage: null,
      });
      schedulePoll(captured);
      return true;
    } catch (error) {
      if (isAbortError(error) || !valid(captured)) return false;
      inFlight = null;
      activeAbort = null;
      const safeMessage = getSafeScribeHttpError(error, "Không thể kiểm tra trạng thái bản nháp. Vui lòng thử lại.");
      if (isAccessDeniedOrMissing(error)) {
        discardSensitiveState(safeMessage);
        return false;
      }
      emit({
        phase: state.draft ? "ready" : "error",
        checkingFreshness: false,
        freshnessCheckFailed: Boolean(state.draft),
        errorMessage: safeMessage,
      });
      return false;
    }
  };

  const configure = ({ user, appointment, token }) => {
    const nextScope = getScribeScopeKey(user, appointment);
    const nextAllowed = canUseScribe({ user, appointment }) && Boolean(token);
    appointmentId = appointment?.id ?? null;
    accessToken = token || null;

    if (nextScope !== state.scopeKey) {
      resetScope(nextScope, nextAllowed);
      return;
    }
    if (!nextAllowed) {
      if (state.allowed || state.draft || state.requestId) resetScope(nextScope, false);
      return;
    }
    if (!state.allowed) {
      emit({ allowed: true });
      if (modalOpen && appActive && isLiveRequest()) pollOnce();
    }
  };

  const setVisibility = ({ modalOpen: nextOpen, appActive: nextActive }) => {
    const wasVisible = modalOpen && appActive;
    if (typeof nextOpen === "boolean") modalOpen = nextOpen;
    if (typeof nextActive === "boolean") appActive = nextActive;
    const nowVisible = modalOpen && appActive;

    if (!nowVisible) {
      stopTimer();
      if (inFlight === "poll" || inFlight === "post") {
        const wasPost = inFlight === "post";
        epoch += 1;
        activeAbort?.abort();
        activeAbort = null;
        inFlight = null;
        if (wasPost && state.phase === "submitting") {
          emit({
            phase: state.draft ? "ready" : "idle",
            pendingRetryForceRegenerate: pendingPost?.forceRegenerate ?? null,
          });
        }
      }
      return;
    }
    if (!wasVisible && state.allowed && state.requestId != null && inFlight === null) {
      if (isLiveRequest()) pollOnce();
      else if (state.phase === "ready" && state.draft?.status === "READY") {
        pollOnce({ resetCount: true, backgroundRefresh: true });
      }
    }
  };

  const generate = async ({ forceRegenerate = false } = {}) => {
    const force = Boolean(forceRegenerate);
    // Block only while actively submitting/polling; allow retry/regenerate after timeout, error, or failed.
    if (!canPollNow() || inFlight !== null || (state.phase === "polling" && isLiveRequest())) return false;

    const key = pendingPost?.forceRegenerate === force ? pendingPost.key : createIdempotencyKey();
    pendingPost = { key, forceRegenerate: force };
    stopTimer();
    const captured = epoch;
    inFlight = "post";
    activeAbort = makeAbort();

    // Preserve freshnessCheckFailed until a fresh poll succeeds so failed regenerate never unlocks selection.
    emit({
      phase: "submitting",
      errorCode: null,
      errorMessage: null,
      lastForceRegenerate: force,
      pendingRetryForceRegenerate: null,
    });

    try {
      const res = await createAuthApi(accessToken).post(
        endpoints.scribe_note_drafts(appointmentId),
        { force_regenerate: force },
        requestConfig({ "Idempotency-Key": key }),
      );
      if (!valid(captured)) return false;
      inFlight = null;
      activeAbort = null;
      pendingPost = null;

      const data = res?.data || {};
      if (data.request_id == null) {
        emit({ phase: state.draft ? "ready" : "error", errorMessage: "Phản hồi tạo bản nháp không hợp lệ." });
        return false;
      }
      if (data.status === "FAILED") {
        emit({
          phase: "failed",
          requestId: data.request_id,
          requestStatus: "FAILED",
          errorCode: data.error_code || null,
          errorMessage: getScribeErrorMessage(data.error_code),
          pollCount: 0,
        });
        return false;
      }
      emit({
        phase: "polling",
        requestId: data.request_id,
        requestStatus: data.status || "QUEUED",
        errorCode: null,
        errorMessage: null,
        pollCount: 0,
      });
      await pollOnce({ resetCount: true });
      return true;
    } catch (error) {
      if (isAbortError(error) || !valid(captured)) return false;
      inFlight = null;
      activeAbort = null;
      if (isDefinitiveClientRejection(error)) pendingPost = null;
      const safeMessage = getSafeScribeHttpError(error, DEFAULT_SCRIBE_ERROR_MESSAGE);
      if (isAccessDeniedOrMissing(error) && state.draft) {
        discardSensitiveState(safeMessage);
        return false;
      }
      emit({
        phase: state.draft ? "ready" : "error",
        errorMessage: safeMessage,
        pendingRetryForceRegenerate: pendingPost ? pendingPost.forceRegenerate : null,
      });
      return false;
    }
  };

  const refreshDraft = () =>
    state.requestId == null ? Promise.resolve(false) : pollOnce({ resetCount: true, backgroundRefresh: Boolean(state.draft) });

  const toggleItem = (itemId) => {
    if (!state.allowed || itemId == null) return false;
    if (!canUseDraft(state.draft, { freshnessCheckFailed: state.freshnessCheckFailed })) return false;
    const key = String(itemId);
    if (!getSelectableItemIds(state.draft.structured_payload).has(key)) return false;
    const next = { ...state.selectedIds };
    if (next[key]) delete next[key];
    else next[key] = true;
    emit({ selectedIds: next });
    return true;
  };

  const dismiss = async () => {
    if (
      !state.allowed ||
      !accessToken ||
      appointmentId == null ||
      state.draft?.id == null ||
      state.draft.status !== "READY" ||
      inFlight === "dismiss" ||
      inFlight === "post"
    ) {
      return false;
    }
    // Cancel any in-flight poll so a stale response can never resurrect the dismissed draft.
    if (inFlight === "poll") {
      epoch += 1;
      activeAbort?.abort();
      activeAbort = null;
      inFlight = null;
    }
    stopTimer();
    const captured = epoch;
    const targetDraft = state.draft;
    inFlight = "dismiss";
    activeAbort = makeAbort();
    emit({ dismissing: true, checkingFreshness: false, errorMessage: null });

    try {
      await createAuthApi(accessToken).post(
        endpoints.scribe_dismiss_draft(appointmentId, targetDraft.id),
        undefined,
        requestConfig(),
      );
      if (!valid(captured)) return false;
      inFlight = null;
      activeAbort = null;
      pendingPost = null;
      emit({
        phase: "dismissed",
        dismissing: false,
        draft: { ...targetDraft, status: "DISMISSED" },
        selectedIds: {},
        errorCode: null,
        errorMessage: null,
        freshnessCheckFailed: false,
        pendingRetryForceRegenerate: null,
      });
      return true;
    } catch (error) {
      if (isAbortError(error) || !valid(captured)) return false;
      inFlight = null;
      activeAbort = null;
      const safeMessage = getSafeScribeHttpError(error, "Không thể bỏ qua bản nháp. Vui lòng thử lại.");
      if (isAccessDeniedOrMissing(error)) {
        discardSensitiveState(safeMessage);
        return false;
      }
      emit({
        dismissing: false,
        errorMessage: safeMessage,
      });
      return false;
    }
  };

  const CONFLICT_FRESHNESS = {
    source_changed: "CHANGED",
    source_unverified: "UNVERIFIED",
    new_messages: "NEW_MESSAGES",
  };

  const isCurrentReadyDraft = (draftId) =>
    draftId != null &&
    state.draft?.id != null &&
    String(state.draft.id) === String(draftId) &&
    state.draft.status === "READY" &&
    state.phase === "ready" &&
    inFlight !== "post" &&
    !isLiveRequest();

  const markDraftApproved = (draftId) => {
    if (!isCurrentReadyDraft(draftId)) return false;
    cancelAll();
    emit({
      phase: "ready",
      draft: { ...state.draft, status: "APPROVED" },
      selectedIds: {},
      dismissing: false,
      checkingFreshness: false,
      errorCode: null,
      errorMessage: null,
    });
    return true;
  };

  const syncDraftConflict = (draftId, conflictCode) => {
    if (!isCurrentReadyDraft(draftId)) return false;
    if (conflictCode === "draft_unavailable") {
      cancelAll();
      discardSensitiveState(
        "Bản nháp này không còn khả dụng. Bạn có thể tạo bản nháp mới hoặc tiếp tục nhập tay.",
      );
      return true;
    }
    const freshness = CONFLICT_FRESHNESS[conflictCode];
    if (!freshness) return false;
    if (conflictCode === "new_messages" && state.draft.freshness !== "CURRENT") return false;
    cancelAll();
    emit({
      phase: "ready",
      draft: {
        ...state.draft,
        freshness,
        ...(conflictCode === "source_changed" ? { sources: [] } : {}),
      },
      checkingFreshness: false,
      ...(conflictCode === "source_changed" ? { freshnessCheckFailed: false } : {}),
    });
    return true;
  };

  return {
    configure,
    setVisibility,
    generate,
    resumePolling: refreshDraft,
    refreshDraft,
    toggleItem,
    dismiss,
    markDraftApproved,
    syncDraftConflict,
    dispose: () => {
      cancelAll();
      pendingPost = null;
    },
  };
}
