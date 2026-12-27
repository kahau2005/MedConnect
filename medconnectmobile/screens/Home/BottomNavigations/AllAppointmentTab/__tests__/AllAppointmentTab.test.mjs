import assert from "node:assert/strict";
import test from "node:test";

import {
  createAppointmentTabRunner,
  INITIAL_DETAIL_STATE,
  INITIAL_LIST_STATE,
  resolveSession,
} from "../appointmentTabLogic.js";

const ENDPOINTS = {
  appointment: "/appointments/",
  update_appointment: (id) => `/appointments/${id}/`,
  chat_room: (id) => `/appointments/${id}/chat-rooms/`,
  appointmentDetails: (id) => `/appointments/${id}/`,
};
const USER_A = { id: 1, username: "a", role: "PATIENT", access_token: "tok-secret-a" };
const USER_B = { id: 2, username: "b", role: "PATIENT", access_token: "tok-secret-b" };
const q = (activeFilter = "ALL", kw = "", selectedDate = null) => ({ activeFilter, kw, selectedDate });
const apiErr = (msg) => ({ response: { data: { err: msg } } });

const createHarness = (user = USER_A, initialQuery = q()) => {
  let list = { ...INITIAL_LIST_STATE }, detail = { ...INITIAL_DETAIL_STATE }, draft = { ...initialQuery };
  let timerId = 1;
  const timers = new Map(), requests = [], alerts = [], navigations = [];

  const push = (method, token, url, extra = {}) =>
    new Promise((resolve, reject) => requests.push({ method, token, url, ...extra, resolve, reject }));

  const runner = createAppointmentTabRunner({
    getToken: () => user?.access_token,
    getQuery: () => draft,
    endpoints: ENDPOINTS,
    createAuthApi: (token) => ({
      get: (url, cfg) => push("GET", token, url, { signal: cfg?.signal }),
      patch: (url, body) => push("PATCH", token, url, { body }),
      post: (url) => push("POST", token, url),
    }),
    onAlert: (title, message) => alerts.push({ title, message }),
    onNavigate: (screen, params) => navigations.push({ screen, params }),
    onListPatch: (p) => {
      const appointments = typeof p.appointments === "function"
        ? p.appointments(list.appointments)
        : (p.appointments ?? list.appointments);
      list = { ...list, ...p, appointments };
    },
    onDetailPatch: (p) => { detail = { ...detail, ...p }; },
    scheduleTimer: (fn) => { const id = timerId++; timers.set(id, fn); return id; },
    clearTimer: (id) => timers.delete(id),
  });

  const resolvePage = (idx, ids, next = null, status = "SCHEDULED") =>
    requests[idx].resolve({ data: { results: ids.map((id) => ({ id, status })), next } });
  const queryOf = (idx) => Object.fromEntries(new URL(requests[idx].url, "http://t").searchParams);

  return {
    runner, requests, alerts, navigations, resolvePage, queryOf,
    list: () => list,
    detail: () => detail,
    ids: () => list.appointments.map((a) => a.id),
    timers: () => timers.size,
    flushTimers: () => { const fns = [...timers.values()]; timers.clear(); fns.forEach((fn) => fn()); },
    setQuery: (next) => { draft = { ...draft, ...next }; },
    typeSearch: (kw) => { draft = { ...draft, kw }; runner.scheduleSearch(kw); },
    open: (id, status = "COMPLETED") => runner.openDetail({ id, status }),
    append: (query) => runner.loadAppointments({ mode: "append", query }),
    replace: (query, resetList = true) => runner.loadAppointments({ mode: "replace", query, resetList }),
    seed: async (ids, next = "/appointments/?offset=8") => {
      const idx = requests.length;
      const p = runner.onFocus();
      resolvePage(idx, ids, next);
      await p;
    },
  };
};

test("#1: close or switch detail invalidates old request even out of order", async () => {
  const h = createHarness();
  const p1 = h.open(1);
  h.runner.closeDetail();
  assert.equal(h.requests[0].signal.aborted, true);
  assert.deepEqual(h.detail(), INITIAL_DETAIL_STATE);

  const p2 = h.open(2);
  h.requests[1].resolve({ data: { id: 2, diagnosis: { name: "Cúm" } } });
  await p2;
  h.requests[0].resolve({ data: { id: 1, diagnosis: { name: "Viêm phổi" } } });
  await p1;
  assert.deepEqual([h.detail().selectedAppointment.id, h.detail().detailData.id, h.detail().loadingDetail], [2, 2, false]);

  const [p3, p4] = [h.open(3), h.open(4)];
  h.requests[2].reject(apiErr("Old error"));
  await p3;
  assert.deepEqual([h.alerts.length, h.detail().loadingDetail, h.detail().selectedAppointment.id], [0, true, 4]);
  h.requests[3].resolve({ data: { id: 4 } });
  await p4;
  assert.deepEqual([h.detail().detailData.id, h.detail().loadingDetail], [4, false]);

  const p5 = h.open(5);
  h.runner.closeDetail();
  h.requests[4].reject(apiErr("Late error"));
  await p5;
  assert.equal(h.alerts.length, 0);
  assert.equal(await h.open(6, "SCHEDULED"), false);
  assert.equal(h.requests.length, 5);
});

test("#2: resolveSession remounts on logout/login, user switch, token change without token in key", () => {
  let s = resolveSession(null, null);
  assert.equal(s.key, null);

  s = resolveSession(s, USER_A);
  const k1 = s.key;
  assert.ok(k1 && !k1.includes(USER_A.access_token));
  assert.equal(resolveSession(s, { ...USER_A }).key, k1);

  s = resolveSession(resolveSession(s, null), USER_A);
  assert.notEqual(s.key, k1);
  const k2 = s.key;
  s = resolveSession(s, USER_B);
  assert.ok(s.key !== k2 && !s.key.includes(USER_B.access_token));
  const k3 = s.key;
  s = resolveSession(s, { ...USER_B, access_token: "tok-rotated" });
  assert.ok(s.key !== k3 && !s.key.includes("tok-rotated"));
});

test("#2: disposed session blocks late side effects and fresh session stays empty while slow/failing", async () => {
  const a = createHarness(USER_A);
  const opsA = [a.runner.onFocus(), a.open(10), a.runner.cancelAppointment(11), a.runner.goToChat(12, "SCHEDULED")];
  a.typeSearch("secret");
  a.runner.dispose();
  assert.equal(a.timers(), 0);

  const b = createHarness(USER_B);
  assert.deepEqual([b.ids(), b.detail()], [[], INITIAL_DETAIL_STATE]);
  const bLoad = b.runner.onFocus();
  assert.equal(b.list().loading, true);

  a.resolvePage(0, [99]);
  a.requests[1].resolve({ data: { id: 10 } });
  a.requests[2].resolve({ status: 200 });
  a.requests[3].resolve({ status: 201 });
  await Promise.all(opsA);
  assert.deepEqual([a.ids(), a.detail().detailData, a.alerts.length, a.navigations.length, a.requests.length], [[], null, 0, 0, 4]);

  b.requests[0].reject(new Error("500"));
  await bLoad;
  assert.deepEqual([b.ids(), b.list().loading], [[], false]);
});

test("#7: filter/date/search change from page 2+ replaces from offset 0, never drops queries, clears on error", async () => {
  const h = createHarness();
  await h.seed([1, 2, 3, 4, 5, 6, 7, 8]);
  const p1 = h.append();
  h.resolvePage(1, [9, 10], "/appointments/?offset=16");
  await p1;

  const [r1, r2] = [h.replace(q("COMPLETED")), h.replace(q("COMPLETED", "đau đầu", "2026-12-27"))];
  assert.equal(h.requests[2].signal.aborted, true);
  assert.deepEqual(h.queryOf(2), { offset: "0", search: "", status: "COMPLETED" });
  assert.deepEqual(h.queryOf(3), { offset: "0", search: "đau đầu", status: "COMPLETED", start__date: "2026-12-27" });

  h.resolvePage(3, [500], null, "COMPLETED");
  await r2;
  h.resolvePage(2, [400], "/appointments/?offset=8", "COMPLETED");
  await r1;
  assert.deepEqual(h.ids(), [500]);

  const rFail = h.replace(q("CANCELED"));
  assert.deepEqual(h.ids(), []);
  h.requests[4].reject(new Error("Network"));
  await rFail;
  assert.deepEqual([h.ids(), h.list().loading], [[], false]);
});

test("#7: refresh supersedes loadMore from offset 0 and cancel uses latest filter after await", async () => {
  const h = createHarness(USER_A, q("SCHEDULED", "ho", "2026-12-27"));
  await h.seed([1, 2]);

  const [pMore, pRef] = [h.append(), h.runner.refresh()];
  assert.equal(h.requests[1].signal.aborted, true);
  assert.deepEqual(h.queryOf(2), { offset: "0", search: "ho", status: "SCHEDULED", start__date: "2026-12-27" });
  h.resolvePage(1, [99]);
  await pMore;
  h.resolvePage(2, [10, 11], "/appointments/?offset=8");
  await pRef;
  assert.deepEqual(h.ids(), [10, 11]);

  h.setQuery(q("ALL"));
  const pCancel = h.runner.cancelAppointment(10);
  assert.equal(h.requests[3].method, "PATCH");
  h.setQuery(q("COMPLETED"));
  const pComp = h.replace();
  h.resolvePage(4, [20], null, "COMPLETED");
  await pComp;

  h.requests[3].resolve({ status: 200 });
  await Promise.resolve();
  assert.equal(h.alerts[0].title, "Thành công!");
  assert.deepEqual(h.queryOf(5), { offset: "0", search: "", status: "COMPLETED" });
  h.resolvePage(5, [20, 21], null, "COMPLETED");
  await pCancel;
  assert.deepEqual([h.ids(), h.list().refreshing], [[20, 21], false]);
});

test("#7: repeated onEndReached avoids skipping/duplicates and focus reloads fresh statuses", async () => {
  const h = createHarness();
  assert.equal(await h.append(), false);
  await h.seed([5, 4, 3], "/appointments/?limit=8&offset=8");

  const [m1, m2, m3] = [h.append(), h.append(), h.append()];
  assert.deepEqual([h.requests.length, h.queryOf(1).offset, await m2, await m3], [2, "8", false, false]);
  h.resolvePage(1, [3, 2, 1], "/appointments/?limit=8&offset=16");
  assert.equal(await m1, true);
  assert.deepEqual(h.ids(), [5, 4, 3, 2, 1]);

  const [staleMore, focusExam, focusPay] = [h.append(), h.runner.onFocus(), h.runner.onFocus()];
  assert.deepEqual([h.queryOf(2).offset, h.queryOf(3).offset, h.queryOf(4).offset], ["16", "0", "0"]);
  h.requests[4].resolve({ data: { results: [{ id: 6, status: "SCHEDULED" }, { id: 5, status: "COMPLETED" }], next: null } });
  await focusPay;
  h.resolvePage(2, [999]);
  h.requests[3].resolve({ data: { results: [{ id: 5, status: "PENDING" }], next: null } });
  await Promise.all([staleMore, focusExam]);

  assert.deepEqual(h.list().appointments.map((a) => [a.id, a.status]), [[6, "SCHEDULED"], [5, "COMPLETED"]]);
  assert.equal(await h.append(), false);
});

test("#7: debounce sync across cancel fail/success, focus, refresh error, and append safety", async () => {
  const h = createHarness();
  await h.seed([1, 2]);

  // Cancel fails during debounce -> timer stays alive and replaces from offset 0
  h.typeSearch("needle");
  const pFail = h.runner.cancelAppointment(1);
  h.requests[1].reject(apiErr("Cancel failed"));
  await pFail;
  assert.equal(h.timers(), 1);
  h.flushTimers();
  assert.deepEqual([h.queryOf(2), h.ids()], [{ offset: "0", search: "needle", status: "" }, []]);
  h.resolvePage(2, [77], "/appointments/?offset=8");
  await Promise.resolve();
  assert.deepEqual(h.ids(), [77]);

  // Cancel succeeds or focus during debounce -> loads latest draft and clears timer (no duplicate)
  h.typeSearch("fresh");
  const pOk = h.runner.cancelAppointment(77);
  h.requests[3].resolve({ status: 200 });
  await Promise.resolve();
  assert.deepEqual([h.timers(), h.queryOf(4)], [0, { offset: "0", search: "fresh", status: "" }]);
  h.resolvePage(4, [88]);
  await pOk;
  h.flushTimers();
  assert.equal(h.requests.length, 5);

  h.typeSearch("focuskw");
  const pFocus = h.runner.onFocus();
  assert.deepEqual([h.timers(), h.queryOf(5)], [0, { offset: "0", search: "focuskw", status: "" }]);
  h.resolvePage(5, [99]);
  await pFocus;
  h.flushTimers();
  assert.equal(h.requests.length, 6);

  // Refresh during debounce fails -> clears previous list; mismatched append blocked
  h.typeSearch("other");
  const pRefFail = h.runner.refresh();
  assert.deepEqual([h.timers(), h.queryOf(6), h.ids()], [0, { offset: "0", search: "other", status: "" }, []]);
  h.requests[6].reject(new Error("Network"));
  await pRefFail;
  assert.deepEqual([h.ids(), h.list().refreshing], [[], false]);
  assert.equal(await h.append(q("ALL", "mismatch")), false);
});
