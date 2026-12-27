import assert from "node:assert/strict";
import test from "node:test";

import { createAppointmentTabRunner } from "../../Home/BottomNavigations/AllAppointmentTab/appointmentTabLogic.js";
import {
  createChatStreamController,
  INITIAL_CHAT_STATE,
} from "../chatStreamLogic.js";

const ENDPOINTS = {
  appointment: "/appointments/",
  update_appointment: (id) => `/appointments/${id}/`,
  chat_room: (id) => `/appointments/${id}/chat-rooms/`,
  appointmentDetails: (id) => `/appointments/${id}/`,
  streamToken: "/stream/token/",
};

const STREAM_TOKEN = {
  data: { stream_token: "chat-jwt", user_id: 9, full_name: "Dr. Tran" },
};

const flushMicrotasks = () => new Promise((resolve) => setImmediate(resolve));

const createMockChatClient = ({ connectPromise, watchPromise } = {}) => ({
  userID: null,
  connectCalls: 0,
  watchCalls: 0,
  disconnectCalls: 0,
  async connectUser(user, token) {
    assert.ok(user?.id);
    assert.ok(token);
    this.connectCalls += 1;
    if (connectPromise) await connectPromise;
    this.userID = user.id;
  },
  channel(type, id) {
    assert.equal(type, "messaging");
    return {
      id,
      watch: async () => {
        this.watchCalls += 1;
        if (watchPromise) await watchPromise;
      },
    };
  },
  async disconnectUser() {
    this.disconnectCalls += 1;
    this.userID = null;
  },
});

const createChatHarness = ({
  role = "DOCTOR",
  appointmentId = 55,
  initialStatus = "SCHEDULED",
  initialChannelId = "appt-55",
  createAuthApi,
  client,
}) => {
  let state = INITIAL_CHAT_STATE;
  const mockClient = client || createMockChatClient();

  const controller = createChatStreamController({
    user: { access_token: "access-tok", role },
    appointmentId,
    initialStatus,
    initialChannelId,
    endpoints: ENDPOINTS,
    createAuthApi,
    createChatClient: () => mockClient,
    onStateChange: (next) => {
      state = next;
    },
  });

  return { controller, client: mockClient, state: () => state };
};

test("#12: Double-tap goToChat sends only one POST chat-rooms and navigates once with stream_channel_id", async () => {
  const postGate = Promise.withResolvers();
  const requests = [];
  const navigations = [];

  const tabRunner = createAppointmentTabRunner({
    getToken: () => "tok-doc",
    getQuery: () => ({ kw: "", activeFilter: "ALL", selectedDate: null }),
    endpoints: ENDPOINTS,
    createAuthApi: () => ({
      post: (url) => {
        requests.push({ method: "POST", url });
        return postGate.promise;
      },
    }),
    onAlert: () => {},
    onNavigate: (screen, params) => navigations.push({ screen, params }),
    onListPatch: () => {},
    onDetailPatch: () => {},
  });

  const firstTap = tabRunner.goToChat(55, "SCHEDULED");
  const secondTap = tabRunner.goToChat(55, "SCHEDULED");
  assert.equal(requests.length, 1);

  postGate.resolve({ status: 201, data: { stream_channel_id: "appt-55" } });
  const [firstResult, secondResult] = await Promise.all([firstTap, secondTap]);
  assert.equal(firstResult, true);
  assert.equal(secondResult, false);

  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, "/appointments/55/chat-rooms/");
  assert.deepEqual(navigations, [
    {
      screen: "ChatStream",
      params: {
        appointmentId: 55,
        status: "SCHEDULED",
        stream_channel_id: "appt-55",
      },
    },
  ]);
});

test("#12: ChatStream reuses stream_channel_id from params without duplicate POST and PATCHes doctor only after watch", async () => {
  const events = [];
  const client = createMockChatClient();
  const origWatch = client.channel.bind(client);
  client.channel = (type, id) => {
    const ch = origWatch(type, id);
    return {
      ...ch,
      watch: async () => {
        events.push("stream.watch");
        await ch.watch();
      },
    };
  };

  const h = createChatHarness({
    role: "DOCTOR",
    appointmentId: 55,
    initialStatus: "SCHEDULED",
    initialChannelId: "appt-55",
    client,
    createAuthApi: () => ({
      post: async () => {
        throw new Error(
          "ChatStream must not POST chat-rooms when channel id is provided",
        );
      },
      get: async (url) => {
        events.push(`GET:${url}`);
        return STREAM_TOKEN;
      },
      patch: async (url, body) => {
        events.push(`PATCH:${url}:${body.status}`);
        return { data: { status: "PENDING" } };
      },
    }),
  });

  await h.controller.connect();

  assert.equal(h.state().phase, "ready");
  assert.equal(h.state().channel.id, "appt-55");
  assert.deepEqual(events, [
    "GET:/stream/token/",
    "stream.watch",
    "PATCH:/appointments/55/:PENDING",
  ]);
});

test("#12: Stream watch failure blocks doctor PATCH PENDING and recovers on retry", async () => {
  const firstWatch = Promise.withResolvers();
  let watchAttempt = 0;
  let patchCount = 0;
  const clients = [];

  let state = INITIAL_CHAT_STATE;
  const controller = createChatStreamController({
    user: { access_token: "tok-doc", role: "DOCTOR" },
    appointmentId: 77,
    initialStatus: "SCHEDULED",
    initialChannelId: "appt-77",
    endpoints: ENDPOINTS,
    createAuthApi: () => ({
      get: async () => STREAM_TOKEN,
      patch: async () => {
        patchCount += 1;
        return { data: { status: "PENDING" } };
      },
    }),
    createChatClient: () => {
      watchAttempt += 1;
      const c = createMockChatClient({
        watchPromise: watchAttempt === 1 ? firstWatch.promise : undefined,
      });
      clients.push(c);
      return c;
    },
    onStateChange: (next) => {
      state = next;
    },
  });

  const firstConnect = controller.connect();
  await flushMicrotasks();
  assert.equal(clients[0].watchCalls, 1);
  assert.equal(patchCount, 0);

  firstWatch.reject(new Error("Stream watch timeout"));
  await firstConnect;

  assert.equal(state.phase, "error");
  assert.equal(state.errorSource, "stream");
  assert.equal(state.errorMessage, "Stream watch timeout");
  assert.equal(patchCount, 0);
  assert.equal(clients[0].disconnectCalls, 1);

  await controller.retry();
  assert.equal(state.phase, "ready");
  assert.equal(patchCount, 1);
  assert.equal(clients.length, 2);
});

test("#12: Doctor PATCH failure after watch retries only PATCH without reconnecting Stream", async () => {
  let patchAttempt = 0;
  const h = createChatHarness({
    role: "DOCTOR",
    appointmentId: 88,
    initialStatus: "SCHEDULED",
    initialChannelId: "appt-88",
    createAuthApi: () => ({
      get: async () => STREAM_TOKEN,
      patch: async () => {
        patchAttempt += 1;
        if (patchAttempt === 1) {
          throw { response: { data: { err: "Không thể chuyển trạng thái" } } };
        }
        return { data: { status: "PENDING" } };
      },
    }),
  });

  await h.controller.connect();
  assert.equal(h.state().phase, "error");
  assert.equal(h.state().errorSource, "patch");
  assert.equal(h.state().errorMessage, "Không thể chuyển trạng thái");
  assert.equal(h.client.connectCalls, 1);
  assert.equal(h.client.watchCalls, 1);
  assert.equal(h.client.disconnectCalls, 0);

  await h.controller.retry();
  assert.equal(h.state().phase, "ready");
  assert.equal(patchAttempt, 2);
  assert.equal(h.client.connectCalls, 1);
  assert.equal(h.client.watchCalls, 1);
});

test("#12: Patient or already-PENDING doctor connects without calling PATCH", async () => {
  let patchCalls = 0;
  const api = () => ({
    get: async () => STREAM_TOKEN,
    patch: async () => {
      patchCalls += 1;
      return { data: { status: "PENDING" } };
    },
  });

  const patient = createChatHarness({
    role: "PATIENT",
    appointmentId: 90,
    initialStatus: "SCHEDULED",
    initialChannelId: "appt-90",
    createAuthApi: api,
  });
  await patient.controller.connect();
  assert.equal(patient.state().phase, "ready");

  const doctorPending = createChatHarness({
    role: "DOCTOR",
    appointmentId: 91,
    initialStatus: "PENDING",
    initialChannelId: "appt-91",
    createAuthApi: api,
  });
  await doctorPending.controller.connect();
  assert.equal(doctorPending.state().phase, "ready");
  assert.equal(patchCalls, 0);
});

test("#12: Late connectUser from unmounted room disconnects only its own client and leaves new room intact", async () => {
  const connectA = Promise.withResolvers();
  let patchA = 0;
  const roomA = createChatHarness({
    role: "DOCTOR",
    appointmentId: 101,
    initialStatus: "SCHEDULED",
    initialChannelId: "appt-101",
    client: createMockChatClient({ connectPromise: connectA.promise }),
    createAuthApi: () => ({
      get: async () => STREAM_TOKEN,
      patch: async () => {
        patchA += 1;
        return { data: { status: "PENDING" } };
      },
    }),
  });

  const runA = roomA.controller.connect();
  await flushMicrotasks();
  roomA.controller.dispose();

  const roomB = createChatHarness({
    role: "DOCTOR",
    appointmentId: 102,
    initialStatus: "PENDING",
    initialChannelId: "appt-102",
    createAuthApi: () => ({ get: async () => STREAM_TOKEN }),
  });
  await roomB.controller.connect();
  assert.equal(roomB.state().phase, "ready");

  connectA.resolve();
  await runA;
  await flushMicrotasks();

  assert.equal(roomA.client.watchCalls, 0);
  assert.equal(roomA.client.disconnectCalls, 1);
  assert.equal(patchA, 0);
  assert.equal(roomB.client.disconnectCalls, 0);
  assert.equal(roomB.client.userID, "9");
});
