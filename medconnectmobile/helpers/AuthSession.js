export const createUnauthorizedSessionHandler = ({
  getCurrentUser,
  clearStoredUser,
  onLogout,
  onNotifyExpired,
  onNavigateLogin,
} = {}) => {
  let handledToken = null;

  const handleUnauthorized = async ({ token } = {}) => {
    const currentUser = getCurrentUser?.();
    const activeToken = currentUser?.access_token;

    if (!activeToken) {
      return { handled: false, reason: "no_active_session" };
    }

    if (!token || token !== activeToken) {
      return { handled: false, reason: "stale_token" };
    }

    if (handledToken === activeToken) {
      return { handled: false, reason: "already_handled" };
    }

    handledToken = activeToken;

    try {
      await clearStoredUser?.();
    } catch {
      // Storage cleanup failure must not block clearing in-memory session.
    }

    if (getCurrentUser?.()?.access_token !== activeToken) {
      return { handled: false, reason: "session_changed" };
    }

    onLogout?.();
    onNotifyExpired?.(
      "Phiên đăng nhập đã hết hạn",
      "Vui lòng đăng nhập lại để tiếp tục.",
    );
    onNavigateLogin?.();

    return { handled: true, reason: "logged_out" };
  };

  handleUnauthorized.reset = () => {
    handledToken = null;
  };

  return handleUnauthorized;
};
