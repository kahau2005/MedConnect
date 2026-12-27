import { describe, expect, test } from "bun:test";
import {
  AUTH_TOKEN_KEY,
  createSessionStorage,
  LEGACY_USER_KEY,
  splitUserSession,
  USER_PROFILE_KEY,
} from "../SessionStorage.js";

const createMemoryStorage = (initial = {}, { failKeys = {} } = {}) => {
  const data = new Map(Object.entries(initial));
  return {
    data,
    getItem: async (key) => {
      if (failKeys.get === key) throw new Error(`getItem failed: ${key}`);
      return data.has(key) ? data.get(key) : null;
    },
    setItem: async (key, value) => {
      if (failKeys.set === key) throw new Error(`setItem failed: ${key}`);
      data.set(key, String(value));
    },
    removeItem: async (key) => {
      if (failKeys.remove === key) {
        throw new Error(`removeItem failed: ${key}`);
      }
      data.delete(key);
    },
  };
};

describe("SessionStorage token/profile separation", () => {
  test("splitUserSession strips access_token and refresh_token from display profile", () => {
    const result = splitUserSession({
      id: 7,
      username: "patient1",
      role: "PATIENT",
      first_name: "An",
      access_token: "secret-access",
      refresh_token: "secret-refresh",
    });

    expect(result.accessToken).toBe("secret-access");
    expect(result.profile).toEqual({
      id: 7,
      username: "patient1",
      role: "PATIENT",
      first_name: "An",
    });
    expect("access_token" in result.profile).toBe(false);
    expect("refresh_token" in result.profile).toBe(false);
  });

  test("saveSession and loadSession store profile and token separately and remove legacy key", async () => {
    const profileStorage = createMemoryStorage({
      [LEGACY_USER_KEY]: JSON.stringify({ id: 1, access_token: "old" }),
    });
    const tokenStorage = createMemoryStorage();
    const store = createSessionStorage({ profileStorage, tokenStorage });

    const saved = await store.saveSession({
      id: 1,
      username: "doctor1",
      role: "DOCTOR",
      access_token: "tok-123",
    });

    expect(saved).toBe(true);
    expect(profileStorage.data.has(LEGACY_USER_KEY)).toBe(false);
    expect(JSON.parse(profileStorage.data.get(USER_PROFILE_KEY))).toEqual({
      id: 1,
      username: "doctor1",
      role: "DOCTOR",
    });
    expect(tokenStorage.data.get(AUTH_TOKEN_KEY)).toBe("tok-123");
    expect(profileStorage.data.has(AUTH_TOKEN_KEY)).toBe(false);

    const loaded = await store.loadSession();
    expect(loaded).toEqual({
      id: 1,
      username: "doctor1",
      role: "DOCTOR",
      access_token: "tok-123",
    });
  });

  test("saveSession refuses to write when access_token is missing or empty", async () => {
    const profileStorage = createMemoryStorage();
    const tokenStorage = createMemoryStorage();
    const store = createSessionStorage({ profileStorage, tokenStorage });

    expect(await store.saveSession({ id: 1, access_token: "   " })).toBe(false);
    expect(await store.saveSession({ id: 1 })).toBe(false);
    expect(profileStorage.data.size).toBe(0);
    expect(tokenStorage.data.size).toBe(0);
  });

  test("loadSession migrates legacy user key into split storage", async () => {
    const profileStorage = createMemoryStorage({
      [LEGACY_USER_KEY]: JSON.stringify({
        id: 2,
        username: "legacy",
        access_token: "legacy-tok",
      }),
    });
    const tokenStorage = createMemoryStorage();
    const store = createSessionStorage({ profileStorage, tokenStorage });

    const loaded = await store.loadSession();
    expect(loaded).toEqual({
      id: 2,
      username: "legacy",
      access_token: "legacy-tok",
    });
    expect(profileStorage.data.has(LEGACY_USER_KEY)).toBe(false);
    expect(tokenStorage.data.get(AUTH_TOKEN_KEY)).toBe("legacy-tok");
    expect(
      "access_token" in JSON.parse(profileStorage.data.get(USER_PROFILE_KEY)),
    ).toBe(false);
  });

  test("loadSession returns null when token is missing, profile is missing, or JSON is corrupted", async () => {
    const onlyProfile = createSessionStorage({
      profileStorage: createMemoryStorage({
        [USER_PROFILE_KEY]: JSON.stringify({ id: 1 }),
      }),
      tokenStorage: createMemoryStorage(),
    });
    expect(await onlyProfile.loadSession()).toBe(null);

    const onlyToken = createSessionStorage({
      profileStorage: createMemoryStorage(),
      tokenStorage: createMemoryStorage({ [AUTH_TOKEN_KEY]: "tok" }),
    });
    expect(await onlyToken.loadSession()).toBe(null);

    const corrupted = createSessionStorage({
      profileStorage: createMemoryStorage({ [USER_PROFILE_KEY]: "{bad-json" }),
      tokenStorage: createMemoryStorage({ [AUTH_TOKEN_KEY]: "tok" }),
    });
    expect(await corrupted.loadSession()).toBe(null);
  });

  test("clearSession removes profile, legacy key, and token even when one storage fails", async () => {
    const profileStorage = createMemoryStorage(
      {
        [USER_PROFILE_KEY]: JSON.stringify({ id: 1 }),
        [LEGACY_USER_KEY]: JSON.stringify({ id: 1 }),
      },
      { failKeys: { remove: USER_PROFILE_KEY } },
    );
    const tokenStorage = createMemoryStorage({ [AUTH_TOKEN_KEY]: "tok" });
    const store = createSessionStorage({ profileStorage, tokenStorage });

    await store.clearSession();
    expect(profileStorage.data.has(LEGACY_USER_KEY)).toBe(false);
    expect(tokenStorage.data.has(AUTH_TOKEN_KEY)).toBe(false);
  });

  test("saveSession rolls back both keys when token write fails during user switch", async () => {
    const profileStorage = createMemoryStorage({
      [USER_PROFILE_KEY]: JSON.stringify({ id: 1, username: "userA" }),
    });
    const tokenStorage = createMemoryStorage(
      { [AUTH_TOKEN_KEY]: "tokenA" },
      { failKeys: { set: AUTH_TOKEN_KEY } },
    );
    const store = createSessionStorage({ profileStorage, tokenStorage });

    await expect(
      store.saveSession({ id: 2, username: "userB", access_token: "tokenB" }),
    ).rejects.toThrow("setItem failed");

    expect(profileStorage.data.has(USER_PROFILE_KEY)).toBe(false);
    expect(tokenStorage.data.has(AUTH_TOKEN_KEY)).toBe(false);
  });

  test("loadSession returns null when storage getItem throws", async () => {
    const store = createSessionStorage({
      profileStorage: createMemoryStorage(
        {},
        { failKeys: { get: USER_PROFILE_KEY } },
      ),
      tokenStorage: createMemoryStorage(),
    });

    expect(await store.loadSession()).toBe(null);
  });

  test("loadSession does not resurrect legacy key when split storage is partial", async () => {
    const profileStorage = createMemoryStorage({
      [USER_PROFILE_KEY]: JSON.stringify({ id: 2, username: "userB" }),
      [LEGACY_USER_KEY]: JSON.stringify({
        id: 1,
        username: "staleUserA",
        access_token: "stale-tok",
      }),
    });
    const tokenStorage = createMemoryStorage();
    const store = createSessionStorage({ profileStorage, tokenStorage });

    expect(await store.loadSession()).toBe(null);
  });

  test("loadSession returns migrated legacy session even when migration write fails", async () => {
    const profileStorage = createMemoryStorage({
      [LEGACY_USER_KEY]: JSON.stringify({
        id: 3,
        username: "legacyUser",
        access_token: "legacy-tok",
      }),
    });
    const tokenStorage = createMemoryStorage(
      {},
      { failKeys: { set: AUTH_TOKEN_KEY } },
    );
    const store = createSessionStorage({ profileStorage, tokenStorage });

    expect(await store.loadSession()).toEqual({
      id: 3,
      username: "legacyUser",
      access_token: "legacy-tok",
    });
  });

  test("loadSession retries deleting leftover legacy key when valid split session loads", async () => {
    const profileStorage = createMemoryStorage({
      [USER_PROFILE_KEY]: JSON.stringify({ id: 2, username: "userB" }),
      [LEGACY_USER_KEY]: JSON.stringify({ id: 1, access_token: "old-tok" }),
    });
    const tokenStorage = createMemoryStorage({ [AUTH_TOKEN_KEY]: "new-tok" });
    const store = createSessionStorage({ profileStorage, tokenStorage });

    expect(await store.loadSession()).toEqual({
      id: 2,
      username: "userB",
      access_token: "new-tok",
    });
    expect(profileStorage.data.has(LEGACY_USER_KEY)).toBe(false);
  });
});
