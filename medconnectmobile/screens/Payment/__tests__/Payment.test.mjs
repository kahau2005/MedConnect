import assert from "node:assert/strict";
import test, { beforeEach } from "node:test";

import {
  clearPendingConfirmation,
  createPaymentController,
  DEFAULT_GET_TIMEOUT_MS,
  INITIAL_PAYMENT_STATE,
} from "../paymentLogic.js";

const ENDPOINTS = {
  appointmentDetails: (id) => `/appointments/${id}/`,
  checkout: (id) => `/appointments/${id}/checkout/`,
  zalopay: (id) => `/payments/${id}/zalopay/`,
};

const SAMPLE_PAYMENT = {
  id: 301,
  status: "PENDING",
  total_amount: "150000",
  created_at: "2026-12-27T08:00:00Z",
  items: [],
};

const ZP_ORDER = {
  status: "PENDING",
  requires_payment: true,
  zp_trans_token: "zp-token-123",
};

const flushMicrotasks = () => new Promise((resolve) => setImmediate(resolve));

const createFakeTimers = () => {
  let nextId = 1;
  const scheduled = new Map();

  return {
    schedule: (fn, ms) => {
      const id = nextId++;
      scheduled.set(id, { fn, ms });
      return id;
    },
    clear: (id) => {
      scheduled.delete(id);
    },
    pendingCount: () => scheduled.size,
    flushNext: async () => {
      await flushMicrotasks();
      const first = scheduled.entries().next();
      assert.equal(first.done, false, "expected a scheduled poll timer");
      const [id, entry] = first.value;
      scheduled.delete(id);
      entry.fn();
      await flushMicrotasks();
    },
  };
};

const createPaymentHarness = ({
  appointmentId = 99,
  getHandler,
  checkoutHandler = async () => ({ data: SAMPLE_PAYMENT }),
  zalopayHandler = async () => ({ data: ZP_ORDER }),
  payOrder = async () => "SUCCESS",
  maxPollAttempts = 3,
} = {}) => {
  const calls = [];
  const alerts = [];
  const timers = createFakeTimers();
  let state = INITIAL_PAYMENT_STATE;

  const controller = createPaymentController({
    token: "patient-token",
    appointmentId,
    endpoints: ENDPOINTS,
    createAuthApi: () => ({
      get: async (url, cfg) => {
        calls.push({
          method: "GET",
          url,
          timeout: cfg?.timeout,
          hasSignal: Boolean(cfg?.signal),
        });
        return getHandler(url, cfg);
      },
      post: async (url, _body, cfg) => {
        calls.push({
          method: "POST",
          url,
          hasSignal: Boolean(cfg?.signal),
        });
        if (url.includes("/checkout/")) return checkoutHandler(url);
        if (url.includes("/zalopay/")) return zalopayHandler(url);
        throw new Error(`Unexpected POST ${url}`);
      },
    }),
    payOrder,
    onStateChange: (next) => {
      state = next;
    },
    onAlert: (title, message) => alerts.push({ title, message }),
    maxPollAttempts,
    pollIntervalMs: 2000,
    scheduleTimer: timers.schedule,
    clearTimer: timers.clear,
  });

  return { controller, calls, alerts, timers, state: () => state };
};

beforeEach(() => {
  clearPendingConfirmation();
});

test("#13: Server SCHEDULED blocks checkout without POST and retries cleanly once PENDING", async () => {
  let getAttempt = 0;
  const h = createPaymentHarness({
    appointmentId: 10,
    getHandler: async () => {
      getAttempt += 1;
      return { data: { status: getAttempt === 1 ? "SCHEDULED" : "PENDING" } };
    },
  });

  await h.controller.loadInitial();
  assert.equal(h.state().phase, "blocked");
  assert.equal(h.state().appointmentStatus, "SCHEDULED");
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].method, "GET");
  assert.equal(h.calls[0].timeout, DEFAULT_GET_TIMEOUT_MS);

  await h.controller.loadInitial();
  assert.equal(h.state().phase, "ready");
  assert.equal(h.state().paymentData.id, 301);
  assert.equal(
    h.calls.filter((c) => c.url === "/appointments/10/checkout/").length,
    1,
  );
});

test("#13: Server COMPLETED transitions directly to completed without POST checkout", async () => {
  const h = createPaymentHarness({
    appointmentId: 11,
    getHandler: async () => ({ data: { status: "COMPLETED" } }),
    checkoutHandler: async () => {
      throw new Error("Must not POST checkout for COMPLETED appointment");
    },
  });

  await h.controller.loadInitial();
  assert.equal(h.state().phase, "completed");
  assert.equal(h.calls.filter((c) => c.method === "POST").length, 0);
});

test("#13: GET timeout or network error enters error phase instead of blank and recovers on retry", async () => {
  let attempt = 0;
  const h = createPaymentHarness({
    appointmentId: 12,
    getHandler: async () => {
      attempt += 1;
      if (attempt === 1) throw new Error("timeout of 10000ms exceeded");
      return { data: { status: "PENDING" } };
    },
  });

  await h.controller.loadInitial();
  assert.equal(h.state().phase, "error");
  assert.equal(h.state().errorMessage, "timeout of 10000ms exceeded");
  assert.equal(h.calls.filter((c) => c.method === "POST").length, 0);

  await h.controller.loadInitial();
  assert.equal(h.state().phase, "ready");
});

test("#6: Zero-dong or server PAID response completes immediately without polling", async () => {
  const h = createPaymentHarness({
    appointmentId: 13,
    getHandler: async () => ({ data: { status: "PENDING" } }),
    checkoutHandler: async () => ({
      data: { ...SAMPLE_PAYMENT, total_amount: "0" },
    }),
    zalopayHandler: async () => ({
      data: { status: "PAID", requires_payment: false, amount: 0 },
    }),
  });

  await h.controller.loadInitial();
  await h.controller.pay();

  assert.equal(h.state().phase, "completed");
  assert.equal(h.timers.pendingCount(), 0);
  assert.equal(h.calls.filter((c) => c.method === "GET").length, 1);
});

test("#6: Double-tap pay is blocked; SDK SUCCESS enters confirming and polls GET-only until COMPLETED", async () => {
  const sdkGate = Promise.withResolvers();
  let getCount = 0;
  let sdkCalls = 0;

  const h = createPaymentHarness({
    appointmentId: 14,
    getHandler: async () => {
      getCount += 1;
      return { data: { status: getCount <= 2 ? "PENDING" : "COMPLETED" } };
    },
    payOrder: () => {
      sdkCalls += 1;
      return sdkGate.promise;
    },
    maxPollAttempts: 3,
  });

  await h.controller.loadInitial();
  const firstPay = h.controller.pay();
  assert.equal(await h.controller.pay(), false);

  sdkGate.resolve("SUCCESS");
  await flushMicrotasks();

  assert.equal(h.state().phase, "confirming");
  assert.equal(await h.controller.pay(), false);
  assert.equal(await h.controller.loadInitial(), false);

  await h.timers.flushNext();
  await firstPay;

  assert.equal(h.state().phase, "completed");
  assert.equal(sdkCalls, 1);
  assert.equal(h.calls.filter((c) => c.url.includes("/checkout/")).length, 1);
  assert.equal(h.calls.filter((c) => c.url.includes("/zalopay/")).length, 1);
  assert.equal(h.calls.filter((c) => c.method === "GET").length, 3);
});

test("#6: Bounded polling times out, manual recheck is GET-only, and dispose cancels poll timer", async () => {
  let serverStatus = "PENDING";
  const h = createPaymentHarness({
    appointmentId: 15,
    getHandler: async () => ({ data: { status: serverStatus } }),
    maxPollAttempts: 2,
  });

  await h.controller.loadInitial();
  const payRun = h.controller.pay();
  await h.timers.flushNext();
  await payRun;

  assert.equal(h.state().phase, "confirm_timeout");
  assert.equal(await h.controller.pay(), false);
  assert.equal(h.calls.filter((c) => c.method === "GET").length, 3);

  const recheckRun = h.controller.recheckStatus();
  await flushMicrotasks();
  assert.equal(h.state().phase, "confirming");
  assert.equal(h.timers.pendingCount(), 1);

  serverStatus = "COMPLETED";
  await h.timers.flushNext();
  await recheckRun;

  assert.equal(h.state().phase, "completed");
  assert.equal(h.calls.filter((c) => c.url.includes("/checkout/")).length, 1);
  assert.equal(h.calls.filter((c) => c.url.includes("/zalopay/")).length, 1);

  // Verify dispose stops an active poll timer cleanly on a separate appointment
  const hDispose = createPaymentHarness({
    appointmentId: 16,
    getHandler: async () => ({ data: { status: "PENDING" } }),
    maxPollAttempts: 3,
  });
  await hDispose.controller.loadInitial();
  const payDispose = hDispose.controller.pay();
  await flushMicrotasks();
  assert.equal(hDispose.timers.pendingCount(), 1);
  hDispose.controller.dispose();
  await payDispose;
  assert.equal(hDispose.timers.pendingCount(), 0);
});

test("#6: Reopen while payOrder is pending latches GET-only and completes after late SDK SUCCESS", async () => {
  const sdkGate = Promise.withResolvers();
  const first = createPaymentHarness({
    appointmentId: 17,
    getHandler: async () => ({ data: { status: "PENDING" } }),
    payOrder: () => sdkGate.promise,
    maxPollAttempts: 2,
  });

  await first.controller.loadInitial();
  const payRun = first.controller.pay();
  await flushMicrotasks();
  first.controller.dispose();

  const pollGate = Promise.withResolvers();
  const reopened = createPaymentHarness({
    appointmentId: 17,
    getHandler: () => pollGate.promise,
    checkoutHandler: async () => {
      throw new Error("Must not POST checkout on reopen");
    },
    zalopayHandler: async () => {
      throw new Error("Must not POST zalopay on reopen");
    },
    maxPollAttempts: 2,
  });

  const reopenLoad = reopened.controller.loadInitial();
  await flushMicrotasks();
  assert.equal(reopened.state().phase, "confirming");
  assert.equal(reopened.state().paymentData, null);
  assert.equal(await reopened.controller.pay(), false);

  sdkGate.resolve("SUCCESS");
  await payRun;

  pollGate.resolve({ data: { status: "COMPLETED" } });
  await reopenLoad;

  assert.equal(reopened.state().phase, "completed");
  assert.equal(reopened.calls.filter((c) => c.method === "POST").length, 0);
});

test("#6: Reopen while payOrder is pending stops polling on late SDK CANCELED and allows retry via loadInitial", async () => {
  const sdkGate = Promise.withResolvers();
  const first = createPaymentHarness({
    appointmentId: 18,
    getHandler: async () => ({ data: { status: "PENDING" } }),
    payOrder: () => sdkGate.promise,
  });

  await first.controller.loadInitial();
  const payRun = first.controller.pay();
  await flushMicrotasks();
  first.controller.dispose();

  const pollGate = Promise.withResolvers();
  let allowRetry = false;
  const reopened = createPaymentHarness({
    appointmentId: 18,
    getHandler: () =>
      allowRetry
        ? Promise.resolve({ data: { status: "PENDING" } })
        : pollGate.promise,
    checkoutHandler: async () => {
      if (!allowRetry)
        throw new Error("Must not auto-POST checkout after cancel");
      return { data: SAMPLE_PAYMENT };
    },
    zalopayHandler: async () => {
      if (!allowRetry)
        throw new Error("Must not auto-POST zalopay after cancel");
      return { data: ZP_ORDER };
    },
    maxPollAttempts: 3,
  });

  const reopenLoad = reopened.controller.loadInitial();
  await flushMicrotasks();
  assert.equal(reopened.state().phase, "confirming");

  sdkGate.reject({ code: "CANCELED" });
  await payRun;

  pollGate.resolve({ data: { status: "PENDING" } });
  await reopenLoad;

  assert.equal(reopened.state().phase, "error");
  assert.equal(reopened.timers.pendingCount(), 0);
  assert.equal(reopened.calls.length, 1);
  assert.equal(reopened.calls[0].method, "GET");

  allowRetry = true;
  await reopened.controller.loadInitial();
  assert.equal(reopened.state().phase, "ready");
  assert.equal(reopened.state().paymentData.id, 301);
  assert.equal(
    reopened.calls.filter((c) => c.url === "/appointments/18/checkout/").length,
    1,
  );
});
