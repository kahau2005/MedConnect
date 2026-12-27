import { describe, expect, test } from "bun:test";
import {
  canSelectDoctorForSpecialty,
  createDoctorListRunner,
  filterDoctorsForSpecialty,
} from "../appointmentBookingLogic.js";

const SPECIALTY_A = { id: 1, name: "Tim mạch" };
const SPECIALTY_B = { id: 2, name: "Da liễu" };

const createDeferred = () => {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
};

const createHarness = () => {
  const requests = [];
  const alerts = [];
  let state = {
    doctors: [],
    loading: false,
    hasMore: false,
    activeSpecialtyId: null,
  };

  const api = {
    get: (url, config) => {
      const deferred = createDeferred();
      requests.push({
        url,
        signal: config?.signal ?? null,
        ...deferred,
      });
      return deferred.promise;
    },
  };

  const runner = createDoctorListRunner({
    api,
    doctorsEndpoint: "/doctors/",
    pageSize: 2,
    onAlert: (title, message) => alerts.push({ title, message }),
    onStatePatch: (patch) => {
      state = { ...state, ...patch };
    },
  });

  const queryOf = (idx) =>
    Object.fromEntries(new URL(requests[idx].url, "http://t").searchParams);

  const resolvePage = (idx, doctors, next = null) =>
    requests[idx].resolve({ data: { results: doctors, next } });

  return {
    runner,
    requests,
    alerts,
    state: () => state,
    doctorIds: () => state.doctors.map((d) => d.user_id ?? d.id),
    queryOf,
    resolvePage,
  };
};

describe("#8 Appointment doctor list specialty isolation", () => {
  test("switching specialty A to B while A page 0 is in flight clears A immediately and ignores late A response", async () => {
    const h = createHarness();

    const pA = h.runner.selectSpecialty(SPECIALTY_A);
    expect(h.requests.length).toBe(1);
    expect(h.queryOf(0).specialty_id).toBe("1");
    expect(h.state().loading).toBe(true);

    const pB = h.runner.selectSpecialty(SPECIALTY_B);
    expect(h.requests.length).toBe(2);
    expect(h.requests[0].signal?.aborted).toBe(true);
    expect(h.queryOf(1).specialty_id).toBe("2");
    expect(h.queryOf(1).offset).toBe("0");
    expect(h.doctorIds()).toEqual([]);
    expect(h.state().activeSpecialtyId).toBe(2);

    h.resolvePage(1, [
      {
        id: 201,
        user_id: 201,
        specialty_id: 2,
        first_name: "B",
        last_name: "1",
      },
    ]);
    await pB;
    expect(h.doctorIds()).toEqual([201]);
    expect(h.state().loading).toBe(false);

    h.resolvePage(0, [
      {
        id: 101,
        user_id: 101,
        specialty_id: 1,
        first_name: "A",
        last_name: "1",
      },
    ]);
    const aApplied = await pA;
    expect(aApplied).toBe(false);
    expect(h.doctorIds()).toEqual([201]);
    expect(h.alerts).toEqual([]);
  });

  test("late page 2 response from specialty A never appends into specialty B list", async () => {
    const h = createHarness();

    const pA0 = h.runner.selectSpecialty(SPECIALTY_A);
    h.resolvePage(
      0,
      [
        { id: 101, user_id: 101, specialty_id: 1 },
        { id: 102, user_id: 102, specialty_id: 1 },
      ],
      "/doctors/?limit=2&offset=2&specialty_id=1",
    );
    await pA0;
    expect(h.doctorIds()).toEqual([101, 102]);
    expect(h.state().hasMore).toBe(true);

    const pA2 = h.runner.loadMore();
    expect(h.requests.length).toBe(2);
    expect(h.queryOf(1).specialty_id).toBe("1");
    expect(h.queryOf(1).offset).toBe("2");

    const pB0 = h.runner.selectSpecialty(SPECIALTY_B);
    expect(h.doctorIds()).toEqual([]);
    expect(h.requests[1].signal?.aborted).toBe(true);

    h.resolvePage(2, [{ id: 201, user_id: 201, specialty_id: 2 }]);
    await pB0;
    expect(h.doctorIds()).toEqual([201]);

    h.resolvePage(1, [{ id: 103, user_id: 103, specialty_id: 1 }]);
    const lateApplied = await pA2;
    expect(lateApplied).toBe(false);
    expect(h.doctorIds()).toEqual([201]);
  });

  test("late error from specialty A after switching to B does not alert or clear B loading state", async () => {
    const h = createHarness();

    const pA = h.runner.selectSpecialty(SPECIALTY_A);
    const pB = h.runner.selectSpecialty(SPECIALTY_B);

    h.requests[0].reject({
      response: { status: 500, data: { err: "Lỗi khoa A" } },
    });
    const aResult = await pA;

    expect(aResult).toBe(false);
    expect(h.alerts).toEqual([]);
    expect(h.state().loading).toBe(true);
    expect(h.state().activeSpecialtyId).toBe(2);

    h.resolvePage(1, [{ id: 202, user_id: 202, specialty_id: 2 }]);
    await pB;
    expect(h.doctorIds()).toEqual([202]);
    expect(h.state().loading).toBe(false);
  });

  test("defensively filters mismatched specialty_id items and blocks selecting doctor from wrong specialty", async () => {
    const h = createHarness();

    const pB = h.runner.selectSpecialty(SPECIALTY_B);
    h.resolvePage(0, [
      { id: 101, user_id: 101, specialty_id: 1 },
      { id: 201, user_id: 201, specialty_id: 2 },
    ]);
    await pB;

    expect(h.doctorIds()).toEqual([201]);
    expect(
      h.runner.isDoctorAllowed({ id: 101, specialty_id: 1 }, SPECIALTY_B),
    ).toBe(false);
    expect(
      h.runner.isDoctorAllowed({ id: 201, specialty_id: 2 }, SPECIALTY_A),
    ).toBe(false);
    expect(
      h.runner.isDoctorAllowed({ id: 201, specialty_id: 2 }, SPECIALTY_B),
    ).toBe(true);
    expect(
      canSelectDoctorForSpecialty({ id: 101, specialty_id: 1 }, SPECIALTY_B),
    ).toBe(false);
    expect(
      filterDoctorsForSpecialty(
        [
          { id: 101, specialty_id: 1 },
          { id: 201, specialty_id: 2 },
        ],
        2,
      ).map((d) => d.id),
    ).toEqual([201]);
  });

  test("loadMore deduplicates doctors and dispose suppresses late responses and errors", async () => {
    const h = createHarness();

    const p0 = h.runner.selectSpecialty(SPECIALTY_B);
    h.resolvePage(
      0,
      [
        { id: 201, user_id: 201, specialty_id: 2 },
        { id: 202, user_id: 202, specialty_id: 2 },
      ],
      "/doctors/?limit=2&offset=2&specialty_id=2",
    );
    await p0;

    const p1 = h.runner.loadMore();
    h.resolvePage(1, [
      { id: 202, user_id: 202, specialty_id: 2 },
      { id: 203, user_id: 203, specialty_id: 2 },
    ]);
    await p1;
    expect(h.doctorIds()).toEqual([201, 202, 203]);

    const pReset = h.runner.selectSpecialty(SPECIALTY_A);
    expect(h.doctorIds()).toEqual([]);
    const stateAtDispose = h.state();
    h.runner.dispose();
    expect(h.requests[2].signal?.aborted).toBe(true);

    h.requests[2].reject(new Error("Network aborted"));
    const afterDispose = await pReset;
    expect(afterDispose).toBe(false);
    expect(h.alerts).toEqual([]);
    expect(h.state()).toEqual(stateAtDispose);
  });

  test("A -> B -> A race ignores first A response arriving after second A request", async () => {
    const h = createHarness();

    const pA1 = h.runner.selectSpecialty(SPECIALTY_A);
    const pB = h.runner.selectSpecialty(SPECIALTY_B);
    const pA2 = h.runner.selectSpecialty(SPECIALTY_A);

    h.resolvePage(2, [{ id: 102, user_id: 102, specialty_id: 1 }]);
    await pA2;
    expect(h.doctorIds()).toEqual([102]);

    h.resolvePage(0, [{ id: 101, user_id: 101, specialty_id: 1 }]);
    const staleA1 = await pA1;
    expect(staleA1).toBe(false);
    expect(h.doctorIds()).toEqual([102]);

    h.resolvePage(1, [{ id: 201, user_id: 201, specialty_id: 2 }]);
    const staleB = await pB;
    expect(staleB).toBe(false);
    expect(h.doctorIds()).toEqual([102]);
  });

  test("late page 2 error from specialty A after switching to B does not alert or clear B", async () => {
    const h = createHarness();

    const pA0 = h.runner.selectSpecialty(SPECIALTY_A);
    h.resolvePage(
      0,
      [{ id: 101, user_id: 101, specialty_id: 1 }],
      "/doctors/?limit=2&offset=2&specialty_id=1",
    );
    await pA0;

    const pA2 = h.runner.loadMore();
    const pB0 = h.runner.selectSpecialty(SPECIALTY_B);
    h.resolvePage(2, [{ id: 201, user_id: 201, specialty_id: 2 }]);
    await pB0;
    expect(h.doctorIds()).toEqual([201]);

    h.requests[1].reject({
      response: { status: 500, data: { err: "Lỗi trang 2 khoa A" } },
    });
    const lateErrResult = await pA2;
    expect(lateErrResult).toBe(false);
    expect(h.alerts).toEqual([]);
    expect(h.doctorIds()).toEqual([201]);
  });

  test("selectSpecialty(null) clears doctors, loading, hasMore, and activeSpecialtyId", async () => {
    const h = createHarness();

    const pA = h.runner.selectSpecialty(SPECIALTY_A);
    h.resolvePage(
      0,
      [{ id: 101, user_id: 101, specialty_id: 1 }],
      "/doctors/?limit=2&offset=2&specialty_id=1",
    );
    await pA;
    expect(h.doctorIds()).toEqual([101]);

    const cleared = await h.runner.selectSpecialty(null);
    expect(cleared).toBe(false);
    expect(h.state()).toEqual({
      doctors: [],
      loading: false,
      hasMore: false,
      activeSpecialtyId: null,
    });
  });
});
