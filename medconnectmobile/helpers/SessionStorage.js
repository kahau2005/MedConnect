export const LEGACY_USER_KEY = "user";
export const USER_PROFILE_KEY = "user_profile";
export const AUTH_TOKEN_KEY = "auth_access_token";

const isPlainObject = (value) =>
  Boolean(value) && typeof value === "object" && !Array.isArray(value);

const normalizeToken = (value) =>
  typeof value === "string" && value.trim() !== "" ? value.trim() : null;

export const splitUserSession = (userData) => {
  if (!isPlainObject(userData)) {
    return { profile: null, accessToken: null };
  }

  const accessToken = normalizeToken(userData.access_token);
  const { access_token, refresh_token, ...profile } = userData;

  return { profile, accessToken };
};

const safeParseObject = (raw) => {
  if (typeof raw !== "string" || raw.trim() === "") return null;
  try {
    const parsed = JSON.parse(raw);
    return isPlainObject(parsed) ? parsed : null;
  } catch {
    return null;
  }
};

export const createSessionStorage = ({ profileStorage, tokenStorage }) => {
  const removeLegacyKeyBestEffort = async () => {
    try {
      await profileStorage.removeItem(LEGACY_USER_KEY);
    } catch {
      // Best-effort cleanup of legacy combined key.
    }
  };

  const saveSession = async (userData) => {
    const { profile, accessToken } = splitUserSession(userData);
    if (!profile || !accessToken) {
      return false;
    }

    try {
      await profileStorage.setItem(USER_PROFILE_KEY, JSON.stringify(profile));
      await tokenStorage.setItem(AUTH_TOKEN_KEY, accessToken);
    } catch (error) {
      await Promise.allSettled([
        profileStorage.removeItem(USER_PROFILE_KEY),
        tokenStorage.removeItem(AUTH_TOKEN_KEY),
      ]);
      throw error;
    }

    await removeLegacyKeyBestEffort();
    return true;
  };

  const loadSession = async () => {
    try {
      const [rawProfile, rawToken] = await Promise.all([
        profileStorage.getItem(USER_PROFILE_KEY),
        tokenStorage.getItem(AUTH_TOKEN_KEY),
      ]);

      const profile = safeParseObject(rawProfile);
      const accessToken = normalizeToken(rawToken);

      if (profile && accessToken) {
        await removeLegacyKeyBestEffort();
        return { ...profile, access_token: accessToken };
      }

      // Only migrate from legacy storage when split storage is completely absent
      // so a leftover legacy key cannot resurrect a stale session over partial/corrupted state.
      if (rawProfile != null || rawToken != null) {
        return null;
      }

      const rawLegacy = await profileStorage.getItem(LEGACY_USER_KEY);
      const legacy = safeParseObject(rawLegacy);
      const legacySplit = splitUserSession(legacy);

      if (legacySplit.profile && legacySplit.accessToken) {
        try {
          await saveSession(legacy);
        } catch {
          // Keep returning migrated in-memory session even if migration write fails.
        }
        return {
          ...legacySplit.profile,
          access_token: legacySplit.accessToken,
        };
      }

      return null;
    } catch {
      return null;
    }
  };

  const clearSession = async () => {
    await Promise.allSettled([
      profileStorage.removeItem(USER_PROFILE_KEY),
      profileStorage.removeItem(LEGACY_USER_KEY),
      tokenStorage.removeItem(AUTH_TOKEN_KEY),
    ]);
  };

  return {
    saveSession,
    loadSession,
    clearSession,
  };
};
