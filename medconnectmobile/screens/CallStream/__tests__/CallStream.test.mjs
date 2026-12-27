import assert from "node:assert/strict";
import test from "node:test";

import { createCallStreamController } from "../callStreamLogic.js";

const STREAM_TOKEN_RESPONSE = {
  data: {
    stream_token: "stream-jwt-token",
    user_id: 42,
    full_name: "Dr. Nguyen",
  },
};

const flushMicrotasks = () => new Promise((resolve) => setImmediate(resolve));

const createCallHarness = ({ initialCameraOn = true } = {}) => {
  const tokenRequest = Promise.withResolvers();
  const joinRequest = Promise.withResolvers();
  const lifecycleOrder = [];
  const alerts = [];
  const counts = {
    clientCreated: 0,
    cameraDisable: 0,
    cameraEnable: 0,
    join: 0,
    leave: 0,
    disconnect: 0,
    ready: 0,
    goBack: 0,
  };
  let tokenAborted = false;

  const controller = createCallStreamController({
    token: "access-token",
    callId: "call_101",
    initialCameraOn,
    apiKey: "stream-api-key",
    fetchStreamToken: (_token, signal) => {
      signal?.addEventListener("abort", () => {
        tokenAborted = true;
      });
      return tokenRequest.promise;
    },
    createVideoClient: () => {
      counts.clientCreated += 1;
      return {
        call: (_type, id) => {
          assert.equal(id, "call_101");
          return {
            camera: {
              disable: async () => {
                counts.cameraDisable += 1;
                lifecycleOrder.push("camera.disable");
              },
              enable: async () => {
                counts.cameraEnable += 1;
                lifecycleOrder.push("camera.enable");
              },
            },
            join: (opts) => {
              assert.deepEqual(opts, { create: true });
              counts.join += 1;
              lifecycleOrder.push("call.join");
              return joinRequest.promise;
            },
            leave: async () => {
              counts.leave += 1;
              lifecycleOrder.push("call.leave");
            },
          };
        },
        disconnectUser: async () => {
          counts.disconnect += 1;
          lifecycleOrder.push("client.disconnectUser");
        },
      };
    },
    onReady: () => {
      counts.ready += 1;
    },
    onAlert: (title, message) => {
      alerts.push({ title, message });
    },
    onGoBack: () => {
      counts.goBack += 1;
    },
  });

  return {
    controller,
    tokenRequest,
    joinRequest,
    lifecycleOrder,
    alerts,
    counts,
    tokenAborted: () => tokenAborted,
  };
};

test("#5: Back while waiting for stream token aborts request and blocks client, join, camera, and late pop", async () => {
  const h = createCallHarness({ initialCameraOn: true });
  const run = h.controller.start();

  h.controller.dispose();
  assert.equal(h.tokenAborted(), true);

  h.tokenRequest.resolve(STREAM_TOKEN_RESPONSE);
  await run;

  assert.equal(h.counts.clientCreated, 0);
  assert.equal(h.counts.join, 0);
  assert.equal(h.counts.cameraEnable, 0);
  assert.equal(h.counts.cameraDisable, 0);
  assert.equal(h.counts.ready, 0);
  assert.equal(h.counts.goBack, 0);
  assert.equal(h.alerts.length, 0);
});

test("#5: Late token error after Back does not show alert or pop navigation stack", async () => {
  const h = createCallHarness();
  const run = h.controller.start();

  h.controller.dispose();
  h.tokenRequest.reject({ response: { data: { err: "Token expired" } } });
  await run;

  assert.equal(h.alerts.length, 0);
  assert.equal(h.counts.goBack, 0);
});

test("#5: Back during join skips camera enable and onReady, then leaves and disconnects once", async () => {
  const h = createCallHarness({ initialCameraOn: true });
  const run = h.controller.start();

  h.tokenRequest.resolve(STREAM_TOKEN_RESPONSE);
  await flushMicrotasks();
  assert.equal(h.counts.join, 1);

  h.controller.dispose();
  assert.equal(h.counts.leave, 0);
  assert.equal(h.counts.disconnect, 0);

  h.joinRequest.resolve();
  await run;
  await flushMicrotasks();

  assert.deepEqual(h.lifecycleOrder, [
    "camera.disable",
    "call.join",
    "call.leave",
    "client.disconnectUser",
  ]);
  assert.equal(h.counts.cameraEnable, 0);
  assert.equal(h.counts.ready, 0);
  assert.equal(h.counts.leave, 1);
  assert.equal(h.counts.disconnect, 1);
  assert.equal(h.counts.goBack, 0);
});

test("#5: Video call disables pristine camera before join and enables only after join when active", async () => {
  const h = createCallHarness({ initialCameraOn: true });
  const run = h.controller.start();

  h.tokenRequest.resolve(STREAM_TOKEN_RESPONSE);
  h.joinRequest.resolve();
  await run;

  assert.deepEqual(h.lifecycleOrder, [
    "camera.disable",
    "call.join",
    "camera.enable",
  ]);
  assert.equal(h.counts.ready, 1);
});

test("#5: SDK HangupCallButton success skips duplicate leave, disconnects once, and blocks double hangup", async () => {
  const h = createCallHarness({ initialCameraOn: false });
  const run = h.controller.start();

  h.tokenRequest.resolve(STREAM_TOKEN_RESPONSE);
  h.joinRequest.resolve();
  await run;

  assert.equal(h.controller.hangup(), true);
  assert.equal(h.controller.hangup(), false);
  h.controller.dispose();
  await flushMicrotasks();

  assert.equal(h.counts.leave, 0);
  assert.equal(h.counts.disconnect, 1);
  assert.equal(h.counts.goBack, 1);
});

test("#5: SDK HangupCallButton error falls back to full cleanup once and navigates back once", async () => {
  const h = createCallHarness({ initialCameraOn: false });
  const run = h.controller.start();

  h.tokenRequest.resolve(STREAM_TOKEN_RESPONSE);
  h.joinRequest.resolve();
  await run;

  assert.equal(h.controller.hangup(new Error("SDK leave failed")), true);
  h.controller.dispose();
  await flushMicrotasks();

  assert.equal(h.counts.leave, 1);
  assert.equal(h.counts.disconnect, 1);
  assert.equal(h.counts.goBack, 1);
});

test("#5: Join failure while mounted cleans up resources, alerts user, and navigates back once", async () => {
  const h = createCallHarness({ initialCameraOn: true });
  const run = h.controller.start();

  h.tokenRequest.resolve(STREAM_TOKEN_RESPONSE);
  h.joinRequest.reject({ response: { data: { err: "Room unavailable" } } });
  await run;
  h.controller.dispose();
  await flushMicrotasks();

  assert.deepEqual(h.alerts, [{ title: "Lỗi", message: "Room unavailable" }]);
  assert.equal(h.counts.leave, 1);
  assert.equal(h.counts.disconnect, 1);
  assert.equal(h.counts.goBack, 1);
});
