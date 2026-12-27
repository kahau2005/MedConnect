const DEFAULT_PAGE_SIZE = 10;

const extractDoctorErrorMessage = (error) => {
  const errData = error?.response?.data?.err;
  if (Array.isArray(errData) && errData.length > 0) {
    return String(errData[0]);
  }
  if (typeof errData === "string" && errData.trim() !== "") {
    return errData.trim();
  }
  if (
    typeof error?.response?.data?.detail === "string" &&
    error.response.data.detail.trim() !== ""
  ) {
    return error.response.data.detail.trim();
  }
  if (!error?.response) {
    return "Không thể kết nối đến máy chủ. Vui lòng kiểm tra mạng và thử lại.";
  }
  return "Không thể tải danh sách bác sĩ. Vui lòng thử lại.";
};

const createAbort = () =>
  typeof AbortController !== "undefined" ? new AbortController() : null;

const computeNextOffset = (requestOffset, nextUrl, pageSize) => {
  const match =
    typeof nextUrl === "string" ? nextUrl.match(/[?&]offset=(\d+)/) : null;
  const parsed = match ? Number.parseInt(match[1], 10) : NaN;
  return Number.isFinite(parsed) && parsed > requestOffset
    ? parsed
    : requestOffset + pageSize;
};

const mergeUniqueDoctors = (existing = [], incoming = []) => {
  const seen = new Set();
  return [...existing, ...incoming].filter((item) => {
    const id = item?.user_id ?? item?.id;
    if (id == null) return true;
    const key = String(id);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
};

export const canSelectDoctorForSpecialty = (doctor, specialty) => {
  if (!doctor || !specialty || specialty.id == null) {
    return false;
  }
  if (doctor.specialty_id != null) {
    return String(doctor.specialty_id) === String(specialty.id);
  }
  return true;
};

export const filterDoctorsForSpecialty = (doctors, specialtyId) => {
  const safeList = Array.isArray(doctors) ? doctors : [];
  if (specialtyId == null) {
    return [];
  }
  return safeList.filter(
    (item) =>
      item?.specialty_id == null ||
      String(item.specialty_id) === String(specialtyId),
  );
};

export const createDoctorListRunner = ({
  api,
  doctorsEndpoint = "/doctors/",
  onStatePatch,
  onAlert,
  pageSize = DEFAULT_PAGE_SIZE,
}) => {
  let alive = true;
  let reqSeq = 0;
  let activeSpecialtyId = null;
  let nextOffset = 0;
  let inFlightAppend = false;
  let abortController = null;
  let doctors = [];

  const patch = (next) => {
    if (alive) {
      onStatePatch?.(next);
    }
  };

  const fetchPage = async ({ specialtyId, offset, isAppend }) => {
    const capturedSeq = ++reqSeq;
    const capturedSpecId = specialtyId;

    abortController?.abort();
    const ac = createAbort();
    abortController = ac;

    const url = `${doctorsEndpoint}?limit=${pageSize}&offset=${offset}&specialty_id=${encodeURIComponent(
      capturedSpecId,
    )}`;

    try {
      const res = ac
        ? await api.get(url, { signal: ac.signal })
        : await api.get(url);

      if (
        !alive ||
        capturedSeq !== reqSeq ||
        String(capturedSpecId) !== String(activeSpecialtyId)
      ) {
        return false;
      }

      const rawResults = Array.isArray(res?.data?.results)
        ? res.data.results
        : [];
      const filteredResults = filterDoctorsForSpecialty(
        rawResults,
        capturedSpecId,
      );

      doctors = isAppend
        ? mergeUniqueDoctors(doctors, filteredResults)
        : mergeUniqueDoctors([], filteredResults);
      nextOffset =
        res?.data?.next != null && rawResults.length > 0
          ? computeNextOffset(offset, res.data.next, pageSize)
          : 0;
      inFlightAppend = false;
      abortController = null;

      patch({
        doctors,
        loading: false,
        hasMore: nextOffset > 0,
        activeSpecialtyId,
      });
      return true;
    } catch (error) {
      if (
        !alive ||
        capturedSeq !== reqSeq ||
        String(capturedSpecId) !== String(activeSpecialtyId)
      ) {
        return false;
      }

      inFlightAppend = false;
      abortController = null;
      nextOffset = 0;
      if (!isAppend) {
        doctors = [];
      }

      patch({
        ...(isAppend ? null : { doctors: [] }),
        loading: false,
        hasMore: false,
        activeSpecialtyId,
      });
      onAlert?.("Lỗi", extractDoctorErrorMessage(error));
      return false;
    }
  };

  const selectSpecialty = (specialty) => {
    const nextSpecId = specialty?.id ?? null;

    abortController?.abort();
    abortController = null;
    inFlightAppend = false;
    nextOffset = 0;
    activeSpecialtyId = nextSpecId;
    doctors = [];

    if (nextSpecId == null) {
      reqSeq += 1;
      patch({
        doctors: [],
        loading: false,
        hasMore: false,
        activeSpecialtyId: null,
      });
      return Promise.resolve(false);
    }

    patch({
      doctors: [],
      loading: true,
      hasMore: false,
      activeSpecialtyId: nextSpecId,
    });

    return fetchPage({
      specialtyId: nextSpecId,
      offset: 0,
      isAppend: false,
    });
  };

  const loadMore = () => {
    if (
      !alive ||
      activeSpecialtyId == null ||
      inFlightAppend ||
      nextOffset <= 0
    ) {
      return Promise.resolve(false);
    }
    inFlightAppend = true;
    patch({ loading: true });

    return fetchPage({
      specialtyId: activeSpecialtyId,
      offset: nextOffset,
      isAppend: true,
    });
  };

  const isDoctorAllowed = (doctor, specialty) => {
    if (activeSpecialtyId == null || specialty?.id == null) {
      return false;
    }
    if (String(specialty.id) !== String(activeSpecialtyId)) {
      return false;
    }
    return canSelectDoctorForSpecialty(doctor, specialty);
  };

  const activate = () => {
    alive = true;
  };

  const dispose = () => {
    alive = false;
    reqSeq += 1;
    abortController?.abort();
    abortController = null;
  };

  return {
    activate,
    selectSpecialty,
    loadMore,
    isDoctorAllowed,
    getActiveSpecialtyId: () => activeSpecialtyId,
    dispose,
  };
};
