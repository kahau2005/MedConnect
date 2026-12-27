export const PAGE_SIZE = 8;
export const INITIAL_LIST_STATE = {
  appointments: [],
  loading: false,
  refreshing: false,
};
export const INITIAL_DETAIL_STATE = {
  detailModalVisible: false,
  selectedAppointment: null,
  detailData: null,
  loadingDetail: false,
};

export const resolveSession = (prev, user) => {
  const prevSeq = prev?.seq ?? 0;
  if (!user) return { identity: null, token: null, seq: prevSeq, key: null };
  const identity = `${user.id ?? user.username ?? ""}:${user.role ?? ""}`;
  const token = user.access_token ?? "";
  if (prev?.identity === identity && prev?.token === token) return prev;
  const seq = prevSeq + 1;
  return { identity, token, seq, key: `${identity}#${seq}` };
};

export const extractErrorMessage = (error) => {
  const err = error?.response?.data?.err;
  return Array.isArray(err) ? err[0] : err || "Không xác định!";
};

export const buildAppointmentsUrl = (
  base,
  { offset = 0, kw = "", activeFilter = "ALL", selectedDate = null } = {},
) => {
  const status = activeFilter === "ALL" ? "" : activeFilter;
  const date = selectedDate
    ? `&start__date=${encodeURIComponent(selectedDate)}`
    : "";
  return `${base}?offset=${offset}&search=${encodeURIComponent(kw)}&status=${encodeURIComponent(status)}${date}`;
};

export const computeNextOffset = (requestOffset, nextUrl) => {
  const match =
    typeof nextUrl === "string" ? nextUrl.match(/[?&]offset=(\d+)/) : null;
  const parsed = match ? Number.parseInt(match[1], 10) : NaN;
  return Number.isFinite(parsed) && parsed > requestOffset
    ? parsed
    : requestOffset + PAGE_SIZE;
};

export const mergeUniqueAppointments = (existing = [], incoming = []) => {
  const seen = new Set();
  return [...existing, ...incoming].filter((item) => {
    if (item?.id == null) return true;
    const key = String(item.id);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
};

const createAbort = () =>
  typeof AbortController !== "undefined" ? new AbortController() : null;

export const createAppointmentTabRunner = ({
  getToken,
  getQuery,
  endpoints,
  createAuthApi,
  onAlert,
  onNavigate,
  onListPatch,
  onDetailPatch,
  debounceMs = 500,
  scheduleTimer = setTimeout,
  clearTimer = clearTimeout,
}) => {
  let alive = true;
  let inFlightList = false;
  let inFlightChat = false;
  let listSeq = 0,
    detailSeq = 0,
    nextOffset = 0;
  let loadedQueryKey = null;
  let committedQuery = { kw: "", activeFilter: "ALL", selectedDate: null };
  let searchTimer = null,
    listAbort = null,
    detailAbort = null;

  const clearSearchTimer = () => {
    if (searchTimer !== null) {
      clearTimer(searchTimer);
      searchTimer = null;
    }
  };

  const getWithAbort = (token, url, ac) => {
    const api = createAuthApi(token);
    return ac ? api.get(url, { signal: ac.signal }) : api.get(url);
  };

  const runSessionAction = async (fn) => {
    const token = getToken?.();
    if (!alive || !token) return false;
    try {
      return await fn(token);
    } catch (error) {
      if (alive) onAlert?.("Lỗi", extractErrorMessage(error));
      return false;
    }
  };

  const loadAppointments = async ({
    mode = "replace",
    query,
    resetList = false,
  } = {}) => {
    const token = getToken?.();
    if (!alive || !token) return false;

    const isAppend = mode === "append";
    const isRefresh = mode === "refresh";
    if (!isAppend) {
      clearSearchTimer();
      committedQuery = query ?? getQuery?.() ?? committedQuery;
    }

    const effectiveQuery = isAppend
      ? (query ?? committedQuery)
      : committedQuery;
    const queryKey = buildAppointmentsUrl("", { ...effectiveQuery, offset: 0 });
    const shouldReset =
      resetList ||
      (!isAppend && loadedQueryKey !== null && queryKey !== loadedQueryKey);

    if (
      isAppend &&
      (inFlightList || nextOffset <= 0 || queryKey !== loadedQueryKey)
    ) {
      return false;
    }

    if (!isAppend) listAbort?.abort();
    const requestOffset = isAppend ? nextOffset : 0;
    const reqSeq = ++listSeq;
    inFlightList = true;
    if (shouldReset || (!isAppend && !isRefresh)) nextOffset = 0;
    if (shouldReset) loadedQueryKey = null;

    const ac = createAbort();
    listAbort = ac;
    onListPatch({
      loading: !isRefresh,
      ...(isRefresh
        ? { refreshing: true }
        : !isAppend
          ? { refreshing: false }
          : null),
      ...(shouldReset ? { appointments: [] } : null),
    });

    const url = buildAppointmentsUrl(endpoints.appointment, {
      ...effectiveQuery,
      offset: requestOffset,
    });
    try {
      const res = await getWithAbort(token, url, ac);
      if (!alive || reqSeq !== listSeq) return false;

      const results = Array.isArray(res?.data?.results) ? res.data.results : [];
      nextOffset =
        res?.data?.next != null && results.length > 0
          ? computeNextOffset(requestOffset, res.data.next)
          : 0;
      if (!isAppend) loadedQueryKey = queryKey;
      inFlightList = false;
      listAbort = null;
      onListPatch({
        appointments: isAppend
          ? (prev) => mergeUniqueAppointments(prev, results)
          : mergeUniqueAppointments([], results),
        loading: false,
        refreshing: false,
      });
      return true;
    } catch {
      if (!alive || reqSeq !== listSeq) return false;
      inFlightList = false;
      nextOffset = 0;
      listAbort = null;
      onListPatch({ loading: false, refreshing: false });
      return false;
    }
  };

  const closeDetail = () => {
    detailSeq += 1;
    detailAbort?.abort();
    detailAbort = null;
    onDetailPatch(INITIAL_DETAIL_STATE);
  };

  const openDetail = async (item) => {
    const token = getToken?.();
    if (!alive || !token || item?.status !== "COMPLETED") return false;

    detailAbort?.abort();
    const reqSeq = ++detailSeq;
    const ac = createAbort();
    detailAbort = ac;
    onDetailPatch({
      selectedAppointment: item,
      detailData: null,
      detailModalVisible: true,
      loadingDetail: true,
    });

    try {
      const res = await getWithAbort(
        token,
        endpoints.appointmentDetails(item.id),
        ac,
      );
      if (!alive || reqSeq !== detailSeq) return false;
      detailAbort = null;
      onDetailPatch({ detailData: res?.data ?? null, loadingDetail: false });
      return true;
    } catch (error) {
      if (!alive || reqSeq !== detailSeq) return false;
      detailAbort = null;
      onDetailPatch({ loadingDetail: false });
      onAlert?.("Lỗi", extractErrorMessage(error));
      return false;
    }
  };

  const cancelAppointment = (id) =>
    runSessionAction(async (token) => {
      await createAuthApi(token).patch(endpoints.update_appointment(id), {
        status: "CANCELED",
      });
      if (!alive) return false;
      onAlert?.("Thành công!", "Hủy lịch khám thành công!");
      await loadAppointments({ mode: "refresh" });
      return true;
    });

  const goToChat = (id, status) => {
    if (inFlightChat) return Promise.resolve(false);
    inFlightChat = true;
    return runSessionAction(async (token) => {
      const res = await createAuthApi(token).post(endpoints.chat_room(id));
      if (!alive || (res?.status !== 201 && res?.status !== 200)) return false;
      const streamChannelId = res?.data?.stream_channel_id ?? null;
      onNavigate?.("ChatStream", {
        appointmentId: id,
        status,
        ...(streamChannelId ? { stream_channel_id: streamChannelId } : null),
      });
      return true;
    }).finally(() => {
      inFlightChat = false;
    });
  };

  const scheduleSearch = (draftKw) => {
    if (!alive) return;
    clearSearchTimer();
    if ((draftKw ?? "") === (committedQuery.kw ?? "")) return;
    searchTimer = scheduleTimer(() => {
      searchTimer = null;
      if (alive) loadAppointments({ mode: "replace", resetList: true });
    }, debounceMs);
  };

  return {
    activate: () => {
      alive = true;
    },
    dispose: () => {
      alive = false;
      clearSearchTimer();
      listSeq += 1;
      detailSeq += 1;
      inFlightList = false;
      inFlightChat = false;
      nextOffset = 0;
      loadedQueryKey = null;
      listAbort?.abort();
      detailAbort?.abort();
      listAbort = detailAbort = null;
    },
    hasPendingSearch: () => searchTimer !== null,
    scheduleSearch,
    onFocus: () => loadAppointments({ mode: "replace" }),
    refresh: () => loadAppointments({ mode: "refresh" }),
    loadAppointments,
    openDetail,
    closeDetail,
    cancelAppointment,
    goToChat,
  };
};
