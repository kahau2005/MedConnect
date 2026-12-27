import { afterEach, describe, expect, test } from "bun:test";
import axios from "axios";
import { createUnauthorizedSessionHandler } from "../AuthSession.js";
import {
  classifyPatientProfileError,
  createPatientProfileRunner,
  INITIAL_PROFILE_FORM,
  isPatientProfileEndpointUrl,
  PROFILE_STATUS,
  resolveProfileSaveMethod,
} from "../PatientProfileState.js";
import { authApis, setUnauthorizedHandler } from "../../configs/Apis.js";

const PROFILE_ENDPOINT = "/users/current-user/patient-profile/";

const createProfileHarness = (initialToken = "tok-1") => {
  let token = initialToken;
  const calls = [];
  const alerts = [];
  const responses = [];
  let state = {
    status: PROFILE_STATUS.IDLE,
    formData: INITIAL_PROFILE_FORM,
    loading: false,
    errorMessage: null,
    errorKind: null,
  };

  const nextResponse = (method, url, payload) => {
    calls.push({ method, url, payload, token });
    const item = responses.shift();
    if (!item) {
      return Promise.reject(new Error(`Unexpected call: ${method} ${url}`));
    }
    return item.ok ? Promise.resolve(item.value) : Promise.reject(item.error);
  };

  const runner = createPatientProfileRunner({
    getToken: () => token,
    endpoint: PROFILE_ENDPOINT,
    createAuthApi: () => ({
      get: (url) => nextResponse("GET", url),
      post: (url, payload) => nextResponse("POST", url, payload),
      patch: (url, payload) => nextResponse("PATCH", url, payload),
    }),
    onAlert: (title, message) => alerts.push({ title, message }),
    onStatePatch: (patch) => {
      state = { ...state, ...patch };
    },
  });

  return {
    runner,
    calls,
    alerts,
    state: () => state,
    setToken: (next) => {
      token = next;
    },
    queueResolve: (value) => responses.push({ ok: true, value }),
    queueReject: (error) => responses.push({ ok: false, error }),
  };
};

afterEach(() => {
  setUnauthorizedHandler(null);
});

describe("#11 Patient profile error classification and write guards", () => {
  test("404 on patient-profile endpoint transitions to MISSING and allows POST once to become READY", async () => {
    const h = createProfileHarness();
    h.queueReject({
      response: { status: 404, data: { detail: "Not found." } },
      config: { url: PROFILE_ENDPOINT },
    });

    const loadRes = await h.runner.loadProfile();
    expect(loadRes.status).toBe(PROFILE_STATUS.MISSING);
    expect(h.state().status).toBe(PROFILE_STATUS.MISSING);
    expect(resolveProfileSaveMethod(h.state().status)).toBe("POST");

    h.queueResolve({ status: 201, data: { active: true } });
    const saveRes = await h.runner.saveProfile({
      ...INITIAL_PROFILE_FORM,
      dob: "2000-01-15",
      gender: "FEMALE",
      height: "165",
      weight: "55.5",
    });

    expect(saveRes.ok).toBe(true);
    expect(saveRes.method).toBe("POST");
    expect(h.state().status).toBe(PROFILE_STATUS.READY);
    expect(h.calls.map((c) => c.method)).toEqual(["GET", "POST"]);
    expect(h.calls[1].payload.height).toBe(165);
    expect(h.calls[1].payload.weight).toBe(55.5);
  });

  test("404 on a different endpoint is treated as ERROR and blocks POST creation", async () => {
    const h = createProfileHarness();
    expect(
      isPatientProfileEndpointUrl("/other-endpoint/", PROFILE_ENDPOINT),
    ).toBe(false);
    expect(
      isPatientProfileEndpointUrl(
        "http://api.test/users/current-user/patient-profile/?foo=1",
        PROFILE_ENDPOINT,
      ),
    ).toBe(true);

    h.queueReject({
      response: { status: 404, data: {} },
      config: { url: "/users/wrong-endpoint/" },
    });

    const loadRes = await h.runner.loadProfile();
    expect(loadRes.status).toBe(PROFILE_STATUS.ERROR);
    expect(loadRes.errorKind).toBe("wrong_endpoint_404");

    const saveRes = await h.runner.saveProfile(INITIAL_PROFILE_FORM);
    expect(saveRes.blocked).toBe(true);
    expect(h.calls.map((c) => c.method)).toEqual(["GET"]);
  });

  test("500 server error blocks POST and recovers to PATCH after successful retry", async () => {
    const h = createProfileHarness();
    h.queueReject({
      response: { status: 500, data: { detail: "Server error" } },
      config: { url: PROFILE_ENDPOINT },
    });

    const failLoad = await h.runner.loadProfile();
    expect(failLoad.status).toBe(PROFILE_STATUS.ERROR);
    expect(failLoad.errorKind).toBe("server");
    expect(resolveProfileSaveMethod(h.state().status)).toBe(null);

    const blockedSave = await h.runner.saveProfile(INITIAL_PROFILE_FORM);
    expect(blockedSave.blocked).toBe(true);
    expect(h.calls.filter((c) => c.method === "POST")).toEqual([]);

    h.queueResolve({
      data: {
        active: true,
        dob: "1998-05-20",
        gender: "MALE",
        height: 175,
        weight: 70,
        address: "HCMC",
      },
    });
    const retryLoad = await h.runner.loadProfile();
    expect(retryLoad.ok).toBe(true);
    expect(h.state().status).toBe(PROFILE_STATUS.READY);

    h.queueResolve({ status: 200, data: { active: true } });
    const patchRes = await h.runner.saveProfile({
      ...h.state().formData,
      address: "Ha Noi",
    });
    expect(patchRes.ok).toBe(true);
    expect(patchRes.method).toBe("PATCH");
    expect(h.calls.map((c) => c.method)).toEqual(["GET", "GET", "PATCH"]);
  });

  test("offline/network failure never triggers POST and exposes retryable network error", async () => {
    const h = createProfileHarness();
    h.queueReject({ message: "Network Error" });

    const loadRes = await h.runner.loadProfile();
    expect(loadRes.status).toBe(PROFILE_STATUS.ERROR);
    expect(loadRes.errorKind).toBe("network");
    expect(h.state().errorMessage).toContain("mạng");

    const blockedSave = await h.runner.saveProfile(INITIAL_PROFILE_FORM);
    expect(blockedSave.blocked).toBe(true);
    expect(h.calls.filter((c) => c.method === "POST")).toEqual([]);
  });

  test("401 unauthorized sets UNAUTHORIZED status and blocks POST", async () => {
    const h = createProfileHarness();
    h.queueReject({
      response: { status: 401, data: { detail: "Token expired" } },
      config: { url: PROFILE_ENDPOINT },
    });

    const loadRes = await h.runner.loadProfile();
    expect(loadRes.status).toBe(PROFILE_STATUS.UNAUTHORIZED);
    expect(h.state().status).toBe(PROFILE_STATUS.UNAUTHORIZED);

    const blockedSave = await h.runner.saveProfile(INITIAL_PROFILE_FORM);
    expect(blockedSave.blocked).toBe(true);
    expect(h.calls.map((c) => c.method)).toEqual(["GET"]);
    expect(
      classifyPatientProfileError({ response: { status: 401 } }).errorKind,
    ).toBe("unauthorized");
  });

  test("save error while READY keeps READY status instead of downgrading to MISSING", async () => {
    const h = createProfileHarness();
    h.queueResolve({
      data: { active: true, dob: "1995-03-10", gender: "MALE" },
    });
    await h.runner.loadProfile();
    expect(h.state().status).toBe(PROFILE_STATUS.READY);

    h.queueReject({
      response: { status: 500, data: { err: "DB unavailable" } },
    });
    const saveRes = await h.runner.saveProfile(h.state().formData);
    expect(saveRes.ok).toBe(false);
    expect(saveRes.method).toBe("PATCH");
    expect(h.state().status).toBe(PROFILE_STATUS.READY);
    expect(h.alerts.length).toBe(1);
  });

  test("200 response with active=false is treated as READY and saves via PATCH instead of POST", async () => {
    const h = createProfileHarness();
    h.queueResolve({
      data: {
        active: false,
        dob: "1999-02-02",
        gender: "FEMALE",
        address: "Da Nang",
      },
    });

    const loadRes = await h.runner.loadProfile();
    expect(loadRes.status).toBe(PROFILE_STATUS.READY);
    expect(h.state().status).toBe(PROFILE_STATUS.READY);

    h.queueResolve({ status: 200, data: { active: true } });
    const saveRes = await h.runner.saveProfile(h.state().formData);
    expect(saveRes.ok).toBe(true);
    expect(saveRes.method).toBe("PATCH");
    expect(h.calls.map((c) => c.method)).toEqual(["GET", "PATCH"]);
  });

  test("404 with missing error.config.url is treated as ERROR and blocks POST", async () => {
    const h = createProfileHarness();
    expect(isPatientProfileEndpointUrl(undefined, PROFILE_ENDPOINT)).toBe(
      false,
    );
    expect(isPatientProfileEndpointUrl("", PROFILE_ENDPOINT)).toBe(false);

    h.queueReject({ response: { status: 404, data: {} } });
    const loadRes = await h.runner.loadProfile();
    expect(loadRes.status).toBe(PROFILE_STATUS.ERROR);
    expect(loadRes.errorKind).toBe("wrong_endpoint_404");

    const saveRes = await h.runner.saveProfile(INITIAL_PROFILE_FORM);
    expect(saveRes.blocked).toBe(true);
    expect(h.calls.map((c) => c.method)).toEqual(["GET"]);
  });

  test("saveProfile receiving 401 updates status to UNAUTHORIZED without emitting a duplicate alert", async () => {
    const h = createProfileHarness();
    h.queueResolve({
      data: { active: true, dob: "1995-03-10", gender: "MALE" },
    });
    await h.runner.loadProfile();

    h.queueReject({
      response: { status: 401, data: { detail: "Token expired" } },
      config: { url: PROFILE_ENDPOINT },
    });
    const saveRes = await h.runner.saveProfile(h.state().formData);
    expect(saveRes.ok).toBe(false);
    expect(saveRes.errorKind).toBe("unauthorized");
    expect(h.state().status).toBe(PROFILE_STATUS.UNAUTHORIZED);
    expect(h.alerts).toEqual([]);
  });

  test("saveProfile blocks concurrent double-submit so only one write request is sent", async () => {
    let resolvePatch;
    const calls = [];
    const runner = createPatientProfileRunner({
      getToken: () => "tok-1",
      endpoint: PROFILE_ENDPOINT,
      createAuthApi: () => ({
        get: () =>
          Promise.resolve({
            data: { active: true, dob: "1995-03-10", gender: "MALE" },
          }),
        patch: (url, payload) => {
          calls.push({ method: "PATCH", url, payload });
          return new Promise((res) => {
            resolvePatch = res;
          });
        },
        post: (url, payload) => {
          calls.push({ method: "POST", url, payload });
          return Promise.resolve({ data: {} });
        },
      }),
      onStatePatch: () => {},
    });

    await runner.loadProfile();
    const p1 = runner.saveProfile(INITIAL_PROFILE_FORM);
    const p2 = runner.saveProfile(INITIAL_PROFILE_FORM);

    expect(await p2).toEqual({ ok: false, blocked: true, method: null });
    expect(calls.length).toBe(1);

    resolvePatch({ status: 200, data: { active: true } });
    expect((await p1).ok).toBe(true);
  });

  test("loadProfile ignores stale response after dispose and works again after activate", async () => {
    let resolveFirst;
    let callCount = 0;
    let latestStatus = PROFILE_STATUS.IDLE;

    const runner = createPatientProfileRunner({
      getToken: () => "tok-1",
      endpoint: PROFILE_ENDPOINT,
      createAuthApi: () => ({
        get: () => {
          callCount += 1;
          if (callCount === 1) {
            return new Promise((res) => {
              resolveFirst = res;
            });
          }
          return Promise.resolve({
            data: { active: true, dob: "1990-01-01", gender: "MALE" },
          });
        },
      }),
      onStatePatch: (patch) => {
        if ("status" in patch) latestStatus = patch.status;
      },
    });

    const p1 = runner.loadProfile();
    runner.dispose();
    resolveFirst({ data: { active: true, dob: "2000-01-01" } });
    expect((await p1).stale).toBe(true);
    expect(latestStatus).toBe(PROFILE_STATUS.LOADING);

    runner.activate();
    const p2 = await runner.loadProfile();
    expect(p2.ok).toBe(true);
    expect(latestStatus).toBe(PROFILE_STATUS.READY);
  });
});

describe("#11 Centralized 401 session handler and authApis interceptor", () => {
  test("logs out, clears storage, notifies, and navigates to Login once for concurrent 401s", async () => {
    let currentUser = { id: 1, access_token: "expired-token" };
    const events = [];

    const handleUnauthorized = createUnauthorizedSessionHandler({
      getCurrentUser: () => currentUser,
      clearStoredUser: async () => {
        events.push("clearStoredUser");
      },
      onLogout: () => {
        events.push("logout");
        currentUser = null;
      },
      onNotifyExpired: () => events.push("notify"),
      onNavigateLogin: () => events.push("navigateLogin"),
    });

    const [r1, r2] = await Promise.all([
      handleUnauthorized({ token: "expired-token" }),
      handleUnauthorized({ token: "expired-token" }),
    ]);

    expect(r1.handled).toBe(true);
    expect(r2.handled).toBe(false);
    expect(events).toEqual([
      "clearStoredUser",
      "logout",
      "notify",
      "navigateLogin",
    ]);
  });

  test("ignores stale 401 from an old token after re-login and handles 401 on the new token", async () => {
    let currentUser = { id: 1, access_token: "new-token" };
    const logouts = [];

    const handleUnauthorized = createUnauthorizedSessionHandler({
      getCurrentUser: () => currentUser,
      clearStoredUser: async () => {},
      onLogout: () => {
        logouts.push(currentUser?.access_token);
        currentUser = null;
      },
      onNotifyExpired: () => {},
      onNavigateLogin: () => {},
    });

    const stale = await handleUnauthorized({ token: "old-token" });
    expect(stale).toEqual({ handled: false, reason: "stale_token" });
    expect(currentUser?.access_token).toBe("new-token");
    expect(logouts).toEqual([]);

    const fresh = await handleUnauthorized({ token: "new-token" });
    expect(fresh).toEqual({ handled: true, reason: "logged_out" });
    expect(logouts).toEqual(["new-token"]);
  });

  test("authApis response interceptor invokes registered unauthorized handler with request token on 401", async () => {
    const received = [];
    setUnauthorizedHandler((payload) => received.push(payload));

    const client = authApis("tok-intercept-1");
    client.defaults.adapter = async (config) => {
      throw new axios.AxiosError(
        "Unauthorized",
        "ERR_BAD_REQUEST",
        config,
        null,
        {
          status: 401,
          statusText: "Unauthorized",
          headers: {},
          config,
          data: { detail: "Invalid token." },
        },
      );
    };

    await expect(client.get(PROFILE_ENDPOINT)).rejects.toMatchObject({
      response: { status: 401 },
    });
    expect(received.length).toBe(1);
    expect(received[0].token).toBe("tok-intercept-1");
    expect(received[0].error.response.status).toBe(401);
  });

  test("rejects missing token and does not log out new session if clearStoredUser resolves after re-login", async () => {
    let currentUser = { id: 1, access_token: "old-token" };
    let resolveClear;
    const logouts = [];

    const handleUnauthorized = createUnauthorizedSessionHandler({
      getCurrentUser: () => currentUser,
      clearStoredUser: () =>
        new Promise((res) => {
          resolveClear = res;
        }),
      onLogout: () => logouts.push("logout"),
      onNotifyExpired: () => logouts.push("notify"),
      onNavigateLogin: () => logouts.push("navigate"),
    });

    expect(await handleUnauthorized({ token: "" })).toEqual({
      handled: false,
      reason: "stale_token",
    });

    const pending = handleUnauthorized({ token: "old-token" });
    currentUser = { id: 1, access_token: "brand-new-token" };
    resolveClear();

    expect(await pending).toEqual({
      handled: false,
      reason: "session_changed",
    });
    expect(logouts).toEqual([]);
  });
});
