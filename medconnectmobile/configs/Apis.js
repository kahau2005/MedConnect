import axios from "axios";

export const endpoint = {
  specialties: "/specialties/",
  doctors: "/doctors/",
  popular_dotor: "/doctors/popular/",
  services: "/services/",
  login: "/o/token/",
  register: "/users/",
  currentUser: "/users/current-user/",
  patient_profile: "/users/current-user/patient-profile/",
  appointment: "/appointments/",
  update_appointment: (appointmentId) => `/appointments/${appointmentId}/`,
  streamToken: "/stream/token/",
  chat_room: (appointmentId) => `/appointments/${appointmentId}/chat-rooms/`,
  medicines: "/medicines/",
  medicine_categories: "/medicine-categories/",
  add_medicine: (prescriptionId) => `/prescriptions/${prescriptionId}/details/`,
  delete_medicine: (prescriptionId) =>
    `/prescription-details/${prescriptionId}/`,
  prescription: (appointmentId) =>
    `/appointments/${appointmentId}/prescriptions/`,
  service: (appointmentId) => `/appointments/${appointmentId}/services/`,
  disease: "/diseases/",
  checkout: (appointmentId) => `/appointments/${appointmentId}/checkout/`,
  appointmentDetails: (appointmentId) => `/appointments/${appointmentId}/`,
  scribe_note_drafts: (appointmentId) =>
    `/appointments/${appointmentId}/note-drafts/`,
  scribe_note_draft_request: (appointmentId, requestId) =>
    `/appointments/${appointmentId}/note-draft-requests/${requestId}/`,
  scribe_dismiss_draft: (appointmentId, draftId) =>
    `/appointments/${appointmentId}/note-drafts/${draftId}/dismiss/`,
  zalopay: (paymentId) => `/payments/${paymentId}/zalopay/`,
  registerDevice: "/users/register-device/",
  medicines_in_prescription: (prescriptionId) =>
    `/prescriptions/${prescriptionId}/`,
};

export const STREAM_API = process.env.EXPO_PUBLIC_STREAM_API_KEY;
export const BASE_URL = process.env.EXPO_PUBLIC_API_URL;

let unauthorizedHandler = null;

export const setUnauthorizedHandler = (handler) => {
  unauthorizedHandler = typeof handler === "function" ? handler : null;
};

export const authApis = (token) => {
  const client = axios.create({
    baseURL: BASE_URL,
    headers: {
      Authorization: `Bearer ${token}`,
    },
  });

  client.interceptors.response.use(
    (response) => response,
    (error) => {
      if (error?.response?.status === 401 && unauthorizedHandler) {
        unauthorizedHandler({ token, error });
      }
      return Promise.reject(error);
    },
  );

  return client;
};

export default axios.create({
  baseURL: BASE_URL,
});
