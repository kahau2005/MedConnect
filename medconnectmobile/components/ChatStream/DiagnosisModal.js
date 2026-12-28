import React, { useState, useEffect, useContext, useRef } from "react";
import {
  View,
  Text,
  TouchableOpacity,
  Modal,
  TextInput,
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  FlatList,
  ScrollView,
  AppState,
  Alert,
} from "react-native";
import { Feather, MaterialCommunityIcons } from "@expo/vector-icons";
import { modalStyles as styles } from "./Style";
import { UserContext } from "../../contexts/UserContext";
import { authApis, endpoint } from "../../configs/Apis";
import { extractApiErrorMessage } from "../../helpers/ApiError";
import ScribeDraftPanel from "./ScribeDraftPanel";
import {
  createInitialScribeState,
  createScribeController,
  getScribeScopeKey,
} from "./scribeLogic";

const DiagnosisModal = ({ visible, onClose, appointmentId }) => {
  const [user] = useContext(UserContext);
  const [loading, setLoading] = useState(false);
  const [showPicker, setShowPicker] = useState(false);

  const [diseases, setDiseases] = useState([]);
  const [appointment, setAppointment] = useState(null);
  const [symptoms, setSymptoms] = useState("");
  const [diseaseId, setDiseaseId] = useState(null);
  const [diseaseName, setDiseaseName] = useState("");
  const [scribeState, setScribeState] = useState(createInitialScribeState);

  const scopeKey = getScribeScopeKey(user, { id: appointmentId });
  const scopedAppointment =
    appointment && appointmentId != null && String(appointment.id) === String(appointmentId)
      ? appointment
      : null;
  const prevScopeKeyRef = useRef(scopeKey);
  const loadSeqRef = useRef(0);
  const manualDraftsRef = useRef(new Map());
  const currentFormRef = useRef({
    symptoms: "",
    diseaseId: null,
    diseaseName: "",
    dirtySymptoms: false,
    dirtyDisease: false,
  });
  const scribeControllerRef = useRef(null);
  const mountedRef = useRef(true);

  if (!scribeControllerRef.current) {
    scribeControllerRef.current = createScribeController({
      createAuthApi: authApis,
      endpoints: endpoint,
      onStateChange: (next) => {
        if (mountedRef.current) setScribeState(next);
      },
    });
  }

  useEffect(() => {
    mountedRef.current = true;
    const isInitialActive =
      AppState.currentState !== "background" &&
      AppState.currentState !== "inactive";
    scribeControllerRef.current.setVisibility({ appActive: isInitialActive });

    const sub = AppState.addEventListener("change", (nextState) => {
      scribeControllerRef.current?.setVisibility({
        appActive: nextState === "active",
      });
    });

    return () => {
      mountedRef.current = false;
      sub.remove();
      scribeControllerRef.current?.dispose();
    };
  }, []);

  useEffect(() => {
    currentFormRef.current = {
      ...currentFormRef.current,
      symptoms,
      diseaseId,
      diseaseName,
    };
  }, [symptoms, diseaseId, diseaseName]);

  useEffect(() => {
    if (prevScopeKeyRef.current !== scopeKey) {
      loadSeqRef.current += 1;
      manualDraftsRef.current.clear();
      prevScopeKeyRef.current = scopeKey;
      setDiseases([]);
      setAppointment(null);
      setSymptoms("");
      setDiseaseId(null);
      setDiseaseName("");
      setShowPicker(false);
      currentFormRef.current = {
        symptoms: "",
        diseaseId: null,
        diseaseName: "",
        dirtySymptoms: false,
        dirtyDisease: false,
      };
    }
  }, [scopeKey]);

  useEffect(() => {
    const controller = scribeControllerRef.current;
    if (!controller) return;
    controller.configure({
      user,
      appointment: scopedAppointment,
      token: user?.access_token || null,
    });
    controller.setVisibility({ modalOpen: Boolean(visible) });
  }, [visible, user, scopedAppointment]);

  useEffect(() => {
    if (visible && user?.access_token && appointmentId != null) {
      const savedManual = scopeKey ? manualDraftsRef.current.get(scopeKey) : null;
      if (savedManual?.dirtySymptoms) setSymptoms(savedManual.symptoms);
      if (savedManual?.dirtyDisease) {
        setDiseaseId(savedManual.diseaseId);
        setDiseaseName(savedManual.diseaseName);
      }
      loadDataDiagnosis();
    } else if (!visible) {
      setShowPicker(false);
    }
  }, [visible, scopeKey, user?.access_token]);

  const recordManualEdit = (patch) => {
    const next = { ...currentFormRef.current, ...patch };
    currentFormRef.current = next;
    if (scopeKey) {
      manualDraftsRef.current.set(scopeKey, next);
    }
  };

  const handleSymptomsChange = (text) => {
    setSymptoms(text);
    recordManualEdit({ symptoms: text, dirtySymptoms: true });
  };

  const handleSelectDisease = (item) => {
    setDiseaseId(item.id);
    setDiseaseName(item.name);
    recordManualEdit({ diseaseId: item.id, diseaseName: item.name, dirtyDisease: true });
    setShowPicker(false);
  };

  const loadDataDiagnosis = async () => {
    const seq = ++loadSeqRef.current;
    const capturedScope = scopeKey;
    const capturedToken = user?.access_token;
    const capturedAppointmentId = appointmentId;
    if (!capturedToken || capturedAppointmentId == null) return;

    try {
      setLoading(true);
      const [resDisease, resAppt] = await Promise.all([
        authApis(capturedToken).get(endpoint.disease),
        authApis(capturedToken).get(
          endpoint.update_appointment(capturedAppointmentId),
        ),
      ]);

      if (!mountedRef.current || seq !== loadSeqRef.current) return;

      const apptData = resAppt?.data || null;
      setDiseases(Array.isArray(resDisease?.data) ? resDisease.data : []);
      setAppointment(apptData);

      const savedManual = capturedScope
        ? manualDraftsRef.current.get(capturedScope)
        : null;
      if (apptData) {
        if (!savedManual?.dirtySymptoms) {
          setSymptoms(apptData.symptoms || "");
        }
        if (!savedManual?.dirtyDisease) {
          const diseaseObj = apptData.diagnosis;
          setDiseaseId(diseaseObj ? diseaseObj.id : null);
          setDiseaseName(diseaseObj ? diseaseObj.name : "");
        }
      }
    } catch (error) {
      if (!mountedRef.current || seq !== loadSeqRef.current) return;
      Alert.alert("Lỗi", extractApiErrorMessage(error));
    } finally {
      if (mountedRef.current && seq === loadSeqRef.current) {
        setLoading(false);
      }
    }
  };

  const handleSaveDiagnosis = async () => {
    const seq = ++loadSeqRef.current;
    const capturedScope = scopeKey;
    const capturedToken = user?.access_token;
    const capturedAppointmentId = appointmentId;
    if (!capturedToken || capturedAppointmentId == null) return;

    try {
      setLoading(true);
      await authApis(capturedToken).patch(
        endpoint.update_appointment(capturedAppointmentId),
        { symptoms: symptoms, diagnosis: diseaseId },
      );
      if (!mountedRef.current || seq !== loadSeqRef.current) return;
      if (capturedScope) {
        manualDraftsRef.current.delete(capturedScope);
      }
      currentFormRef.current = {
        ...currentFormRef.current,
        dirtySymptoms: false,
        dirtyDisease: false,
      };
      Alert.alert("Thành công", "Đã cập nhật chẩn đoán bệnh nhân.");
      onClose();
    } catch (error) {
      if (!mountedRef.current || seq !== loadSeqRef.current) return;
      Alert.alert("Lỗi", extractApiErrorMessage(error));
    } finally {
      if (mountedRef.current && seq === loadSeqRef.current) {
        setLoading(false);
      }
    }
  };

  return (
    <Modal
      visible={visible}
      transparent
      animationType="slide"
      onRequestClose={onClose}
    >
      <KeyboardAvoidingView
        style={styles.modalOverlay}
        behavior={Platform.OS === "ios" ? "padding" : undefined}
      >
        <View
          style={[
            styles.formModal,
            { flex: 0.92, paddingHorizontal: 16, paddingBottom: 24 },
          ]}
        >
          {!showPicker && (
            <View style={{ flex: 1 }}>
              <View style={[styles.formHeader, { marginBottom: 12 }]}>
                <Text style={styles.formTitle}>Cập nhật chẩn đoán</Text>
                <TouchableOpacity
                  onPress={onClose}
                  hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
                  accessibilityRole="button"
                  accessibilityLabel="Đóng biểu mẫu chẩn đoán"
                >
                  <Feather name="x" size={24} color="#6B7280" />
                </TouchableOpacity>
              </View>

              {loading && (
                <ActivityIndicator
                  size="small"
                  color="#0066FF"
                  style={{ marginBottom: 8 }}
                />
              )}

              <ScrollView
                style={{ flex: 1 }}
                contentContainerStyle={{ paddingBottom: 16 }}
                keyboardShouldPersistTaps="handled"
                keyboardDismissMode="on-drag"
                showsVerticalScrollIndicator={false}
              >
                <ScribeDraftPanel
                  scribeState={scribeState}
                  onGenerate={(forceRegenerate) =>
                    scribeControllerRef.current?.generate({ forceRegenerate })
                  }
                  onResumePolling={() =>
                    scribeControllerRef.current?.resumePolling()
                  }
                  onRefreshDraft={() =>
                    scribeControllerRef.current?.refreshDraft()
                  }
                  onToggleItem={(itemId) =>
                    scribeControllerRef.current?.toggleItem(itemId)
                  }
                  onDismiss={() => scribeControllerRef.current?.dismiss()}
                />

                <Text
                  style={{
                    fontSize: 14,
                    fontWeight: "600",
                    color: "#374151",
                    marginBottom: 8,
                  }}
                >
                  Triệu chứng lâm sàng
                </Text>
                <TextInput
                  style={[
                    styles.inputField,
                    {
                      minHeight: 100,
                      textAlignVertical: "top",
                      marginBottom: 16,
                    },
                  ]}
                  placeholder="Nhập triệu chứng"
                  placeholderTextColor="#9CA3AF"
                  multiline
                  value={symptoms}
                  onChangeText={handleSymptomsChange}
                  accessibilityLabel="Triệu chứng lâm sàng"
                />

                <Text
                  style={{
                    fontSize: 14,
                    fontWeight: "600",
                    color: "#374151",
                    marginBottom: 8,
                  }}
                >
                  Loại bệnh (Chẩn đoán)
                </Text>
                <TouchableOpacity
                  onPress={() => setShowPicker(true)}
                  accessibilityRole="button"
                  accessibilityLabel={
                    diseaseName
                      ? `Loại bệnh đã chọn: ${diseaseName}`
                      : "Chọn loại bệnh"
                  }
                  style={{
                    flexDirection: "row",
                    alignItems: "center",
                    justifyContent: "space-between",
                    backgroundColor: "#F9FAFB",
                    borderWidth: 1,
                    borderColor: "#E5E7EB",
                    borderRadius: 12,
                    padding: 14,
                    gap: 8,
                  }}
                >
                  <Text
                    style={{
                      flex: 1,
                      fontSize: 15,
                      color: diseaseId ? "#111827" : "#9CA3AF",
                      fontWeight: diseaseId ? "600" : "400",
                    }}
                  >
                    {diseaseName || "— Chọn loại bệnh —"}
                  </Text>
                  <Feather name="chevron-down" size={20} color="#6B7280" />
                </TouchableOpacity>
              </ScrollView>

              <View
                style={{
                  paddingTop: 12,
                  borderTopWidth: 1,
                  borderTopColor: "#E5E7EB",
                }}
              >
                <TouchableOpacity
                  style={[
                    styles.submitBtn,
                    { marginTop: 0 },
                    (!diseaseId || !symptoms) && {
                      backgroundColor: "#9CA3AF",
                    },
                  ]}
                  onPress={handleSaveDiagnosis}
                  disabled={loading || !diseaseId || !symptoms}
                  accessibilityRole="button"
                  accessibilityState={{
                    disabled: loading || !diseaseId || !symptoms,
                  }}
                  accessibilityLabel="Lưu chẩn đoán"
                >
                  <Text style={styles.submitBtnText}>Lưu Chẩn Đoán</Text>
                </TouchableOpacity>
              </View>
            </View>
          )}

          {showPicker && (
            <View style={{ flex: 1 }}>
              <View style={styles.formHeader}>
                <View style={{ flexDirection: "row", alignItems: "center" }}>
                  <TouchableOpacity
                    onPress={() => setShowPicker(false)}
                    style={{ marginRight: 12 }}
                    hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
                    accessibilityRole="button"
                    accessibilityLabel="Quay lại biểu mẫu chẩn đoán"
                  >
                    <Feather name="arrow-left" size={24} color="#111827" />
                  </TouchableOpacity>
                  <Text style={styles.formTitle}>Chọn loại bệnh</Text>
                </View>
              </View>

              <FlatList
                data={diseases}
                keyExtractor={(item) => item.id.toString()}
                renderItem={({ item }) => {
                  const isSelected = diseaseId === item.id;
                  return (
                    <TouchableOpacity
                      onPress={() => handleSelectDisease(item)}
                      accessibilityRole="button"
                      accessibilityState={{ selected: isSelected }}
                      style={{
                        flexDirection: "row",
                        alignItems: "center",
                        justifyContent: "space-between",
                        padding: 14,
                        marginBottom: 8,
                        borderRadius: 12,
                        backgroundColor: isSelected ? "#EBF4FF" : "#F9FAFB",
                        borderWidth: 1,
                        borderColor: isSelected ? "#0066FF" : "#E5E7EB",
                        gap: 8,
                      }}
                    >
                      <Text
                        style={{
                          flex: 1,
                          fontSize: 15,
                          fontWeight: isSelected ? "700" : "500",
                          color: isSelected ? "#0066FF" : "#111827",
                        }}
                      >
                        {item.name}
                      </Text>
                      {isSelected && (
                        <MaterialCommunityIcons
                          name="check-circle"
                          size={22}
                          color="#0066FF"
                        />
                      )}
                    </TouchableOpacity>
                  );
                }}
              />
            </View>
          )}
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
};

export default DiagnosisModal;
