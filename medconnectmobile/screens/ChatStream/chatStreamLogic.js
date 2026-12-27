const abortCtrl = () =>
  typeof AbortController !== "undefined" ? new AbortController() : null;

export const INITIAL_CHAT_STATE = {
  phase: "connecting",
  client: null,
  channel: null,
  errorMessage: null,
  errorSource: null,
};

const errMsg = (error) => {
  const err = error?.response?.data?.err;
  return Array.isArray(err)
    ? err[0]
    : err || error?.message || "Không xác định!";
};

export const createChatStreamController = ({
  user,
  appointmentId,
  initialStatus = "SCHEDULED",
  initialChannelId = null,
  endpoints,
  createAuthApi,
  createChatClient,
  onStateChange,
}) => {
  let active = true;
  let seq = 0;
  let inFlight = false;
  let channelId = initialChannelId || null;
  let connectedClient = null;
  let connectedChannel = null;
  let httpAbort = null;
  let statusPatched = initialStatus === "PENDING";
  const disconnected = new WeakSet();

  const isCurrent = (s) => active && s === seq;

  const disconnectOnce = (client, force = false) => {
    if (!client || disconnected.has(client)) return;
    disconnected.add(client);
    if (connectedClient === client) {
      connectedClient = null;
      connectedChannel = null;
    }
    if (force || client.userID) {
      Promise.resolve()
        .then(() => client.disconnectUser())
        .catch(() => {});
    }
  };

  const finish = (s, patch) => {
    if (s === seq) {
      inFlight = false;
      httpAbort = null;
    }
    if (!isCurrent(s)) return false;
    onStateChange({ ...INITIAL_CHAT_STATE, ...patch });
    return patch.phase === "ready";
  };

  const connect = async () => {
    if (!active || inFlight || !user?.access_token || !appointmentId) {
      return false;
    }
    const s = ++seq;
    inFlight = true;
    httpAbort = abortCtrl();
    const cfg = httpAbort ? { signal: httpAbort.signal } : undefined;
    const api = createAuthApi(user.access_token);
    onStateChange({ ...INITIAL_CHAT_STATE });

    let client = null;
    let connected = false;
    try {
      if (!connectedChannel || !connectedClient) {
        if (!channelId) {
          const r = await api.post(
            endpoints.chat_room(appointmentId),
            undefined,
            cfg,
          );
          if (!isCurrent(s)) return false;
          channelId = r?.data?.stream_channel_id ?? null;
          if (!channelId) throw new Error("Không lấy được mã phòng khám.");
        }
        const tok = await api.get(endpoints.streamToken, cfg);
        if (!isCurrent(s)) return false;
        const { stream_token, user_id, full_name } = tok?.data || {};
        if (!stream_token || user_id == null) {
          throw new Error("Không lấy được mã kết nối phòng khám.");
        }
        client = createChatClient();
        await client.connectUser(
          { id: String(user_id), name: full_name || `User ${user_id}` },
          stream_token,
        );
        connected = true;
        if (!isCurrent(s)) return (disconnectOnce(client, true), false);
        const ch = client.channel("messaging", channelId);
        await ch.watch();
        if (!isCurrent(s)) return (disconnectOnce(client, true), false);
        connectedClient = client;
        connectedChannel = ch;
      }
    } catch (error) {
      disconnectOnce(client || connectedClient, connected);
      return finish(s, {
        phase: "error",
        errorMessage: errMsg(error),
        errorSource: "stream",
      });
    }

    if (user.role === "DOCTOR" && !statusPatched) {
      try {
        await api.patch(
          endpoints.update_appointment(appointmentId),
          { status: "PENDING" },
          cfg,
        );
        if (!isCurrent(s)) return false;
        statusPatched = true;
      } catch (error) {
        return finish(s, {
          phase: "error",
          errorMessage: errMsg(error),
          errorSource: "patch",
        });
      }
    }
    return finish(s, {
      phase: "ready",
      client: connectedClient,
      channel: connectedChannel,
    });
  };

  return {
    connect,
    retry: connect,
    dispose: () => {
      active = false;
      seq += 1;
      inFlight = false;
      httpAbort?.abort();
      httpAbort = null;
      disconnectOnce(connectedClient, true);
    },
  };
};
