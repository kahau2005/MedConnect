export const DEFAULT_POLL_MAX_ATTEMPTS = 6;
export const DEFAULT_POLL_INTERVAL_MS = 2000;
export const DEFAULT_GET_TIMEOUT_MS = 10000;

export const INITIAL_PAYMENT_STATE = {
  phase: "loading",
  appointmentStatus: null,
  paymentData: null,
  loadingPay: false,
  errorMessage: null,
  pollAttempt: 0,
  maxPollAttempts: DEFAULT_POLL_MAX_ATTEMPTS,
};

const pendingConfirmations = new Set();

export const clearPendingConfirmation = (id) => {
  if (id == null) pendingConfirmations.clear();
  else pendingConfirmations.delete(String(id));
};

const errMsg = (error) => {
  const err = error?.response?.data?.err;
  return Array.isArray(err)
    ? err[0]
    : err || error?.message || "Không xác định!";
};

export const createPaymentController = ({
  token,
  appointmentId,
  endpoints,
  createAuthApi,
  payOrder,
  onStateChange,
  onAlert,
  maxPollAttempts = DEFAULT_POLL_MAX_ATTEMPTS,
  pollIntervalMs = DEFAULT_POLL_INTERVAL_MS,
  requestTimeoutMs = DEFAULT_GET_TIMEOUT_MS,
  scheduleTimer = setTimeout,
  clearTimer = clearTimeout,
}) => {
  const key = appointmentId != null ? String(appointmentId) : null;
  let alive = true;
  let seq = 0;
  let busy = false;
  let activeAbort = null;
  let cancelWait = null;
  let state = { ...INITIAL_PAYMENT_STATE, maxPollAttempts };

  const emit = (patch) => {
    state = { ...state, ...patch };
    onStateChange?.(state);
  };
  const setPhase = (phase, extra) =>
    emit({ phase, errorMessage: null, ...extra });
  const isCurrent = (s) => alive && s === seq;
  const isLatched = () => Boolean(key && pendingConfirmations.has(key));
  const release = (s) => {
    if (s !== seq) return;
    busy = false;
    activeAbort = null;
  };
  const waitPoll = () =>
    new Promise((resolve) => {
      if (!alive) return resolve();
      const id = scheduleTimer(() => {
        cancelWait = null;
        resolve();
      }, pollIntervalMs);
      cancelWait = () => {
        clearTimer(id);
        cancelWait = null;
        resolve();
      };
    });
  const makeCfg = (withTimeout = false) => {
    activeAbort =
      typeof AbortController !== "undefined" ? new AbortController() : null;
    return {
      ...(activeAbort ? { signal: activeAbort.signal } : null),
      ...(withTimeout ? { timeout: requestTimeoutMs } : null),
    };
  };

  const pollStatus = async () => {
    if (
      !alive ||
      busy ||
      !token ||
      !appointmentId ||
      state.phase === "completed"
    ) {
      return false;
    }
    cancelWait?.();
    const s = ++seq;
    busy = true;
    let lastErr = null;
    const api = createAuthApi(token);
    try {
      for (let i = 1; i <= maxPollAttempts; i += 1) {
        if (!isCurrent(s)) return false;
        setPhase("confirming", { pollAttempt: i });
        try {
          const res = await api.get(
            endpoints.appointmentDetails(appointmentId),
            makeCfg(true),
          );
          if (!isCurrent(s)) return false;
          const st = res?.data?.status ?? null;
          if (st === "COMPLETED" || st === "CANCELED") {
            if (key) pendingConfirmations.delete(key);
            setPhase(st === "COMPLETED" ? "completed" : "blocked", {
              appointmentStatus: st,
            });
            return st === "COMPLETED";
          }
          if (!isLatched() && st === "PENDING") {
            emit({
              phase: "error",
              paymentData: null,
              errorMessage: "Giao dịch đã bị hủy. Vui lòng thử lại.",
            });
            return false;
          }
          lastErr = null;
        } catch (err) {
          if (!isCurrent(s)) return false;
          lastErr = errMsg(err);
        }
        if (i < maxPollAttempts) await waitPoll();
      }
      if (!isCurrent(s)) return false;
      emit({
        phase: "confirm_timeout",
        errorMessage: lastErr || "Máy chủ chưa xác nhận giao dịch.",
      });
      return false;
    } finally {
      release(s);
    }
  };

  const loadInitial = async () => {
    if (!alive || busy || !token || !appointmentId) return false;
    if (isLatched()) {
      if (["confirming", "confirm_timeout"].includes(state.phase)) return false;
      setPhase("confirming", { pollAttempt: 0 });
      return pollStatus();
    }
    if (["confirming", "confirm_timeout", "completed"].includes(state.phase)) {
      return false;
    }

    const s = ++seq;
    busy = true;
    setPhase("loading");
    const api = createAuthApi(token);
    try {
      const appt = await api.get(
        endpoints.appointmentDetails(appointmentId),
        makeCfg(true),
      );
      if (!isCurrent(s)) return false;
      const st = appt?.data?.status ?? null;
      if (st !== "PENDING") {
        setPhase(st === "COMPLETED" ? "completed" : "blocked", {
          appointmentStatus: st,
          paymentData: null,
        });
        return true;
      }
      const res = await api.post(
        endpoints.checkout(appointmentId),
        undefined,
        makeCfg(),
      );
      if (!isCurrent(s)) return false;
      const data = res?.data ?? null;
      setPhase(data?.status === "PAID" ? "completed" : "ready", {
        appointmentStatus: "PENDING",
        paymentData: data,
      });
      return true;
    } catch (err) {
      if (!isCurrent(s)) return false;
      emit({ phase: "error", paymentData: null, errorMessage: errMsg(err) });
      return false;
    } finally {
      release(s);
    }
  };

  const pay = async () => {
    if (
      !alive ||
      busy ||
      isLatched() ||
      state.phase !== "ready" ||
      !state.paymentData?.id ||
      !token
    ) {
      return false;
    }
    const s = ++seq;
    busy = true;
    emit({ loadingPay: true, errorMessage: null });
    let startPoll = false;
    let sdkCalled = false;
    try {
      const res = await createAuthApi(token).post(
        endpoints.zalopay(state.paymentData.id),
        undefined,
        makeCfg(),
      );
      if (!isCurrent(s)) return false;
      if (
        res?.data?.requires_payment === false ||
        res?.data?.status === "PAID"
      ) {
        if (key) pendingConfirmations.delete(key);
        setPhase("completed", { loadingPay: false });
        onAlert?.("Thành công", "Lịch khám đã được xác nhận hoàn tất!");
        return true;
      }
      const zpToken = res?.data?.zp_trans_token;
      if (!zpToken) {
        emit({ loadingPay: false });
        onAlert?.("Lỗi", "Không lấy được token thanh toán từ máy chủ.");
        return false;
      }
      sdkCalled = true;
      if (key) pendingConfirmations.add(key);
      const sdkRes = await payOrder(zpToken);
      if (sdkRes !== "SUCCESS") {
        if (key) pendingConfirmations.delete(key);
        if (isCurrent(s)) emit({ loadingPay: false });
        return false;
      }
      if (!isCurrent(s)) return false;
      setPhase("confirming", { loadingPay: false, pollAttempt: 0 });
      startPoll = true;
    } catch (err) {
      if (sdkCalled && key) pendingConfirmations.delete(key);
      if (!isCurrent(s)) return false;
      const canceled = err?.code === "CANCELED";
      onAlert?.(
        canceled ? "Thông báo" : "Lỗi",
        canceled ? "Bạn đã huỷ quá trình thanh toán." : errMsg(err),
      );
      emit({ loadingPay: false });
      return false;
    } finally {
      release(s);
    }
    if (!startPoll) return false;
    await pollStatus();
    return true;
  };

  return {
    getState: () => state,
    loadInitial,
    pay,
    recheckStatus: () =>
      alive && !busy && state.phase === "confirm_timeout"
        ? pollStatus()
        : Promise.resolve(false),
    dispose: () => {
      alive = false;
      seq += 1;
      busy = false;
      cancelWait?.();
      activeAbort?.abort();
      activeAbort = null;
    },
  };
};
