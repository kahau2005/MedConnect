export const PROFILE_STATUS = {
  IDLE: "idle",
  LOADING: "loading",
  READY: "ready",
  MISSING: "missing",
  UNAUTHORIZED: "unauthorized",
  ERROR: "error",
};

export const INITIAL_PROFILE_FORM = {
  dob: "",
  gender: "MALE",
  blood_type: "",
  height: "",
  weight: "",
  allergies: "",
  chronic_diseases: "",
  address: "",
};

export const DEFAULT_PATIENT_PROFILE_ENDPOINT =
  "/users/current-user/patient-profile/";

const extractHttpErrorMessage = (data, fallback) => {
  const errData = data?.err;
  if (Array.isArray(errData) && errData.length > 0) {
    return String(errData[0]);
  }
  if (typeof errData === "string" && errData.trim() !== "") {
    return errData.trim();
  }
  if (typeof data?.detail === "string" && data.detail.trim() !== "") {
    return data.detail.trim();
  }
  return fallback;
};

const normalizePath = (rawUrl) => {
  if (typeof rawUrl !== "string") return "";
  const withoutQuery = rawUrl.split(/[?#]/)[0] || "";
  const withoutOrigin = withoutQuery.replace(
    /^[a-zA-Z][a-zA-Z\d+\-.]*:\/\/[^/]+/,
    "",
  );
  const prefixed = withoutOrigin.startsWith("/")
    ? withoutOrigin
    : `/${withoutOrigin}`;
  return prefixed.replace(/\/+$/, "") || "/";
};

export const isPatientProfileEndpointUrl = (
  url,
  expectedEndpoint = DEFAULT_PATIENT_PROFILE_ENDPOINT,
) => {
  if (!url) return false;
  const normalizedUrl = normalizePath(url);
  const normalizedExpected = normalizePath(expectedEndpoint);
  return (
    normalizedUrl === normalizedExpected ||
    normalizedUrl.endsWith(normalizedExpected)
  );
};

export const mapProfileToFormData = (data) => ({
  dob: data?.dob || "",
  gender: data?.gender || "MALE",
  blood_type: data?.blood_type || "",
  height: data?.height != null ? String(data.height) : "",
  weight: data?.weight != null ? String(data.weight) : "",
  allergies: data?.allergies || "",
  chronic_diseases: data?.chronic_diseases || "",
  address: data?.address || "",
});

export const buildProfilePayload = (formData) => ({
  dob: (formData?.dob || "").trim() || null,
  gender: formData?.gender || "MALE",
  blood_type: (formData?.blood_type || "").trim() || null,
  height: formData?.height ? Number.parseInt(formData.height, 10) : null,
  weight: formData?.weight ? Number.parseFloat(formData.weight) : null,
  allergies: (formData?.allergies || "").trim() || null,
  chronic_diseases: (formData?.chronic_diseases || "").trim() || null,
  address: (formData?.address || "").trim() || null,
});

export const classifyPatientProfileError = (
  error,
  expectedEndpoint = DEFAULT_PATIENT_PROFILE_ENDPOINT,
) => {
  if (!error?.response) {
    return {
      status: PROFILE_STATUS.ERROR,
      errorKind: "network",
      message:
        "Không thể kết nối đến máy chủ. Vui lòng kiểm tra mạng và thử lại.",
    };
  }

  const { status, data } = error.response;

  if (status === 401) {
    return {
      status: PROFILE_STATUS.UNAUTHORIZED,
      errorKind: "unauthorized",
      message: "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.",
    };
  }

  if (status === 404) {
    if (isPatientProfileEndpointUrl(error?.config?.url, expectedEndpoint)) {
      return {
        status: PROFILE_STATUS.MISSING,
        errorKind: "not_found",
        message: null,
      };
    }
    return {
      status: PROFILE_STATUS.ERROR,
      errorKind: "wrong_endpoint_404",
      message: "Không thể tải hồ sơ y tế. Vui lòng thử lại.",
    };
  }

  if (status >= 500) {
    return {
      status: PROFILE_STATUS.ERROR,
      errorKind: "server",
      message: "Máy chủ đang gặp sự cố. Vui lòng thử lại sau.",
    };
  }

  return {
    status: PROFILE_STATUS.ERROR,
    errorKind: "http_error",
    message: extractHttpErrorMessage(
      data,
      "Không thể tải hồ sơ y tế. Vui lòng thử lại.",
    ),
  };
};

export const resolveProfileSaveMethod = (profileStatus) => {
  if (profileStatus === PROFILE_STATUS.READY) return "PATCH";
  if (profileStatus === PROFILE_STATUS.MISSING) return "POST";
  return null;
};

export const createPatientProfileRunner = ({
  getToken,
  createAuthApi,
  endpoint = DEFAULT_PATIENT_PROFILE_ENDPOINT,
  onStatePatch,
  onAlert,
}) => {
  let alive = true;
  let loadSeq = 0;
  let saving = false;
  let currentStatus = PROFILE_STATUS.IDLE;

  const patch = (next) => {
    if (alive) {
      onStatePatch?.(next);
    }
  };

  const loadProfile = async () => {
    if (!alive) return { ok: false, status: currentStatus };
    const seq = ++loadSeq;
    const token = getToken?.();

    if (!token) {
      currentStatus = PROFILE_STATUS.IDLE;
      patch({
        status: PROFILE_STATUS.IDLE,
        formData: INITIAL_PROFILE_FORM,
        loading: false,
        errorMessage: null,
        errorKind: null,
      });
      return { ok: false, status: PROFILE_STATUS.IDLE };
    }

    currentStatus = PROFILE_STATUS.LOADING;
    patch({
      status: PROFILE_STATUS.LOADING,
      loading: true,
      errorMessage: null,
      errorKind: null,
    });

    try {
      const res = await createAuthApi(token).get(endpoint);
      if (!alive || seq !== loadSeq) {
        return { ok: false, stale: true, status: currentStatus };
      }

      if (res?.data && typeof res.data === "object") {
        currentStatus = PROFILE_STATUS.READY;
        const formData = mapProfileToFormData(res.data);
        patch({
          status: PROFILE_STATUS.READY,
          formData,
          loading: false,
          errorMessage: null,
          errorKind: null,
        });
        return { ok: true, status: PROFILE_STATUS.READY, data: res.data };
      }

      currentStatus = PROFILE_STATUS.MISSING;
      patch({
        status: PROFILE_STATUS.MISSING,
        formData: INITIAL_PROFILE_FORM,
        loading: false,
        errorMessage: null,
        errorKind: null,
      });
      return { ok: false, status: PROFILE_STATUS.MISSING };
    } catch (error) {
      if (!alive || seq !== loadSeq) {
        return { ok: false, stale: true, status: currentStatus };
      }

      const classified = classifyPatientProfileError(error, endpoint);
      currentStatus = classified.status;
      patch({
        status: classified.status,
        loading: false,
        errorMessage: classified.message,
        errorKind: classified.errorKind,
        ...(classified.status === PROFILE_STATUS.MISSING
          ? { formData: INITIAL_PROFILE_FORM }
          : null),
      });
      return {
        ok: false,
        status: classified.status,
        errorKind: classified.errorKind,
        message: classified.message,
      };
    }
  };

  const saveProfile = async (formData) => {
    const method = resolveProfileSaveMethod(currentStatus);
    const token = getToken?.();

    if (!alive || saving || !method || !token) {
      return { ok: false, blocked: true, method: null };
    }

    saving = true;
    patch({ loading: true });

    try {
      const payload = buildProfilePayload(formData);
      const client = createAuthApi(token);
      if (method === "PATCH") {
        await client.patch(endpoint, payload);
      } else {
        await client.post(endpoint, payload);
      }

      if (!alive) {
        return { ok: false, stale: true, method };
      }

      currentStatus = PROFILE_STATUS.READY;
      patch({
        status: PROFILE_STATUS.READY,
        loading: false,
        errorMessage: null,
        errorKind: null,
      });
      return { ok: true, method };
    } catch (error) {
      if (!alive) {
        return { ok: false, stale: true, method };
      }

      const classified = classifyPatientProfileError(error, endpoint);
      if (classified.status === PROFILE_STATUS.UNAUTHORIZED) {
        currentStatus = PROFILE_STATUS.UNAUTHORIZED;
        patch({
          status: PROFILE_STATUS.UNAUTHORIZED,
          loading: false,
          errorMessage: classified.message,
          errorKind: classified.errorKind,
        });
      } else {
        patch({ loading: false });
        onAlert?.(
          "Lỗi",
          classified.message || "Không thể lưu hồ sơ y tế. Vui lòng thử lại.",
        );
      }

      return {
        ok: false,
        method,
        errorKind: classified.errorKind,
        message: classified.message,
      };
    } finally {
      saving = false;
    }
  };

  const activate = () => {
    alive = true;
  };

  const dispose = () => {
    alive = false;
    loadSeq += 1;
  };

  return {
    activate,
    loadProfile,
    saveProfile,
    getStatus: () => currentStatus,
    dispose,
  };
};
