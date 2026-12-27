const abortCtrl = () =>
  typeof AbortController !== "undefined" ? new AbortController() : null;

export const extractCallErrorMessage = (error) => {
  const err = error?.response?.data?.err;
  return Array.isArray(err) ? err[0] : err || "Không xác định!";
};

export const createCallStreamController = ({
  token,
  callId,
  initialCameraOn = false,
  apiKey,
  fetchStreamToken,
  createVideoClient,
  onReady,
  onAlert,
  onGoBack,
}) => {
  let cancelled = false;
  let unmounted = false;
  let joining = false;
  let joinAttempted = false;
  let cleanedUp = false;
  let wentBack = false;
  let hungUp = false;
  let client = null;
  let call = null;
  let tokenAbort = null;

  const goBackOnce = () => {
    if (unmounted || wentBack) return;
    wentBack = true;
    onGoBack?.();
  };

  const cleanupOnce = (skipLeave = false) => {
    if (cleanedUp || (!client && !call)) return;
    cleanedUp = true;
    if (!skipLeave && call && joinAttempted) {
      Promise.resolve()
        .then(() => call.leave())
        .catch(() => {});
    }
    if (client) {
      Promise.resolve()
        .then(() => client.disconnectUser())
        .catch(() => {});
    }
  };

  const start = async () => {
    if (!token || !callId || cancelled) return false;
    tokenAbort = abortCtrl();
    try {
      const res = await fetchStreamToken(token, tokenAbort?.signal);
      tokenAbort = null;
      if (cancelled) return false;

      const { stream_token, user_id, full_name } = res?.data || {};
      client = createVideoClient({
        apiKey,
        user: { id: String(user_id), name: full_name },
        token: stream_token,
      });
      if (cancelled) return (cleanupOnce(), false);

      call = client.call("default", callId);
      await call.camera.disable();
      if (cancelled) return (cleanupOnce(), false);

      joining = true;
      joinAttempted = true;
      try {
        await call.join({ create: true });
      } finally {
        joining = false;
      }
      if (cancelled) return (cleanupOnce(), false);

      if (initialCameraOn) {
        await call.camera.enable();
        if (cancelled) return (cleanupOnce(), false);
      }

      onReady?.(client, call);
      return true;
    } catch (error) {
      tokenAbort = null;
      cleanupOnce();
      if (cancelled || unmounted) return false;
      onAlert?.("Lỗi", extractCallErrorMessage(error));
      goBackOnce();
      return false;
    }
  };

  const stop = (skipLeave = false) => {
    cancelled = true;
    tokenAbort?.abort();
    tokenAbort = null;
    if (!joining) cleanupOnce(skipLeave);
  };

  return {
    start,
    hangup: (sdkError) => {
      if (hungUp) return false;
      hungUp = true;
      stop(!sdkError);
      goBackOnce();
      return true;
    },
    dispose: () => {
      unmounted = true;
      stop(false);
    },
  };
};
