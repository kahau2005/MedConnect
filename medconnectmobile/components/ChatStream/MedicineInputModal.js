import { useState, useEffect, useContext, useRef } from "react";
import {
  View,
  Text,
  TouchableOpacity,
  Modal,
  TextInput,
  ActivityIndicator,
  KeyboardAvoidingView,
  ScrollView,
  Alert,
} from "react-native";
import { Feather } from "@expo/vector-icons";
import { modalStyles as styles } from "./Style";
import { UserContext } from "../../contexts/UserContext";
import { authApis, endpoint } from "../../configs/Apis";
import {
  MEDICINE_REQUEST_TIMEOUT_MS,
  createInitialMedicineForm,
  validateMedicineForm,
  createMedicineSubmitController,
} from "../../helpers/MedicineForm";

const instructionOptions = [
  { label: "Sau ăn", value: "AFTER_MEAL" },
  { label: "Trước ăn", value: "BEFORE_MEAL" },
];

const BANNER_THEMES = {
  amber: { bg: "#FFFBEB", border: "#F59E0B", text: "#92400E" },
  red: { bg: "#FEF2F2", border: "#EF4444", text: "#991B1B" },
};

const StatusBanner = ({ tone, title, message }) => {
  const theme = BANNER_THEMES[tone] || BANNER_THEMES.red;
  return (
    <View
      style={{
        backgroundColor: theme.bg,
        borderWidth: 1,
        borderColor: theme.border,
        borderRadius: 10,
        padding: 12,
        marginBottom: 16,
      }}
    >
      <Text
        style={{
          color: theme.text,
          fontWeight: "700",
          fontSize: 14,
          marginBottom: 4,
        }}
      >
        {title}
      </Text>
      <Text style={{ color: theme.text, fontSize: 13 }}>{message}</Text>
    </View>
  );
};

const MedicineInputModal = ({
  visible,
  selectedPrescription,
  setSelectedPrescription,
  selectedMed,
  onBack,
  onClose,
}) => {
  const [user] = useContext(UserContext);
  const [form, setForm] = useState(() =>
    createInitialMedicineForm(selectedMed),
  );
  const [showValidation, setShowValidation] = useState(false);
  const [submitState, setSubmitState] = useState({
    phase: "idle",
    busy: false,
    saved: false,
    errorType: null,
    errorMessage: null,
    createdDetail: null,
  });

  const latestDepsRef = useRef({ user, setSelectedPrescription, onBack });
  latestDepsRef.current = { user, setSelectedPrescription, onBack };

  const controllerRef = useRef(null);
  if (!controllerRef.current) {
    controllerRef.current = createMedicineSubmitController({
      postMedicine: (prescriptionId, payload) =>
        authApis(latestDepsRef.current.user.access_token).post(
          endpoint.add_medicine(prescriptionId),
          payload,
          { timeout: MEDICINE_REQUEST_TIMEOUT_MS },
        ),
      fetchPrescription: (prescriptionId) =>
        authApis(latestDepsRef.current.user.access_token).get(
          endpoint.medicines_in_prescription(prescriptionId),
          { timeout: MEDICINE_REQUEST_TIMEOUT_MS },
        ),
      onPrescriptionUpdated: (nextPrescription) => {
        latestDepsRef.current.setSelectedPrescription(nextPrescription);
      },
      onSuccess: () => {
        latestDepsRef.current.onBack();
      },
      onStateChange: (nextState) => {
        setSubmitState(nextState);
      },
    });
  }

  useEffect(() => {
    if (visible) {
      setForm(createInitialMedicineForm(selectedMed));
      setShowValidation(false);
      controllerRef.current.open({
        prescriptionId: selectedPrescription?.id,
        medicineId: selectedMed?.id,
      });
    } else {
      controllerRef.current.invalidate();
    }
  }, [visible, selectedMed?.id, selectedPrescription?.id]);

  useEffect(() => {
    return () => {
      controllerRef.current?.invalidate();
    };
  }, []);

  const validation = validateMedicineForm(form);
  const isSubmitting = submitState.phase === "submitting";
  const isLocked =
    submitState.busy ||
    submitState.saved ||
    submitState.phase === "saved_reload_failed" ||
    submitState.phase === "write_uncertain";

  const guardLeave = (leaveAction) => {
    if (!controllerRef.current.canLeave()) {
      Alert.alert(
        "Đang lưu thuốc",
        "Vui lòng chờ hệ thống phản hồi trước khi rời màn hình.",
      );
      return;
    }
    controllerRef.current.invalidate();
    leaveAction();
  };

  const handleBack = () => guardLeave(onBack);
  const handleClose = () => guardLeave(onClose);

  const handleFieldChange = (field, value) => {
    if (isLocked) return;
    setForm((prev) => ({ ...prev, [field]: value }));
  };

  const handleSubmit = async () => {
    setShowValidation(true);
    const result = await controllerRef.current.submit({
      prescriptionId: selectedPrescription?.id,
      form,
      currentPrescription: selectedPrescription,
      selectedMedicine: selectedMed,
    });
    if (result.ignored || result.stale || result.ok) return;

    if (result.errorType === "validation") {
      Alert.alert("Dữ liệu không hợp lệ", result.error);
    } else if (result.errorType === "reload") {
      Alert.alert(
        "Đã lưu thuốc, lỗi tải lại",
        `Thuốc đã được lưu vào đơn, nhưng chưa tải lại được danh sách (${result.error}). Vui lòng bấm "Tải lại đơn thuốc".`,
      );
    } else if (result.errorType === "write_uncertain") {
      Alert.alert("Chưa rõ kết quả lưu", result.error);
    } else {
      Alert.alert("Lỗi lưu thuốc", result.error);
    }
  };

  const handleRetryReload = async () => {
    const result = await controllerRef.current.retryReload({
      prescriptionId: selectedPrescription?.id,
      medicineId: selectedMed?.id,
    });
    if (result.ignored || result.stale || result.ok) return;

    if (result.errorType === "write_uncertain") {
      Alert.alert("Chưa xác nhận được kết quả lưu", result.error);
    } else {
      Alert.alert(
        "Lỗi tải lại đơn thuốc",
        result.error || "Không thể tải lại danh sách đơn thuốc.",
      );
    }
  };

  const showReloadAction =
    submitState.phase === "saved_reload_failed" ||
    submitState.phase === "write_uncertain" ||
    submitState.phase === "reloading";

  const inputStyleFor = (hasError) => [
    styles.inputField,
    {
      marginTop: 8,
      borderColor: hasError ? "#EF4444" : "#E5E7EB",
      backgroundColor: isLocked ? "#F3F4F6" : "#F9FAFB",
    },
  ];

  return (
    <Modal
      visible={visible}
      transparent
      animationType="slide"
      onRequestClose={handleClose}
    >
      <KeyboardAvoidingView
        style={styles.modalOverlay}
        behavior="padding"
        keyboardVerticalOffset={0}
      >
        <View style={[styles.formModal, { maxHeight: "85%" }]}>
          <View style={styles.formHeader}>
            <View
              style={{ flexDirection: "row", alignItems: "center", flex: 1 }}
            >
              <TouchableOpacity
                onPress={handleBack}
                disabled={isSubmitting}
                style={{ paddingRight: 12, opacity: isSubmitting ? 0.4 : 1 }}
              >
                <Feather name="arrow-left" size={24} color="#111827" />
              </TouchableOpacity>
              <View style={{ flex: 1 }}>
                <Text style={styles.formTitle}>Chi tiết sử dụng</Text>
                <Text style={styles.headerSubtitle} numberOfLines={1}>
                  {selectedMed?.name}
                </Text>
              </View>
            </View>
          </View>

          <ScrollView
            showsVerticalScrollIndicator={false}
            contentContainerStyle={{ paddingBottom: 20 }}
          >
            {submitState.phase === "saved_reload_failed" && (
              <StatusBanner
                tone="amber"
                title="Đã lưu thuốc vào đơn, nhưng tải lại thất bại"
                message={`Thuốc đã được ghi nhận trên hệ thống. Vui lòng bấm tải lại để cập nhật danh sách (không gửi lại yêu cầu thêm thuốc). Chi tiết: ${submitState.errorMessage}`}
              />
            )}
            {submitState.phase === "write_uncertain" && (
              <StatusBanner
                tone="red"
                title="Chưa xác nhận được kết quả lưu"
                message={submitState.errorMessage}
              />
            )}
            {submitState.errorType === "write" && submitState.errorMessage && (
              <StatusBanner
                tone="red"
                title="Lỗi lưu thuốc"
                message={submitState.errorMessage}
              />
            )}

            <View style={styles.inputGroup}>
              <Text style={styles.inputLabel}>Thời điểm uống thuốc</Text>
              <View style={{ flexDirection: "row", gap: 8, marginTop: 4 }}>
                {instructionOptions.map((opt) => {
                  const isSelected = form.instruction === opt.value;
                  return (
                    <TouchableOpacity
                      key={opt.value}
                      activeOpacity={0.8}
                      disabled={isLocked}
                      style={{
                        flex: 1,
                        backgroundColor: isSelected ? "#0066FF" : "#F3F4F6",
                        paddingVertical: 12,
                        borderRadius: 10,
                        alignItems: "center",
                        borderWidth: 1,
                        borderColor: isSelected ? "#0066FF" : "#E5E7EB",
                        opacity: isLocked ? 0.6 : 1,
                      }}
                      onPress={() =>
                        handleFieldChange("instruction", opt.value)
                      }
                    >
                      <Text
                        style={{
                          color: isSelected ? "#FFFFFF" : "#4B5563",
                          fontWeight: isSelected ? "700" : "500",
                          fontSize: 14,
                        }}
                      >
                        {opt.label}
                      </Text>
                    </TouchableOpacity>
                  );
                })}
              </View>
            </View>

            <View style={{ flexDirection: "row", gap: 12, marginBottom: 16 }}>
              <View style={{ flex: 1 }}>
                <Text style={styles.inputLabel}>Mỗi lần uống (dose)</Text>
                <TextInput
                  style={inputStyleFor(
                    showValidation && validation.errors.dose,
                  )}
                  keyboardType="number-pad"
                  editable={!isLocked}
                  value={form.dose}
                  onChangeText={(t) => handleFieldChange("dose", t)}
                />
                {showValidation && validation.errors.dose && (
                  <Text
                    style={{ color: "#DC2626", fontSize: 12, marginTop: 4 }}
                  >
                    {validation.errors.dose}
                  </Text>
                )}
              </View>
              <View style={{ flex: 1 }}>
                <Text style={styles.inputLabel}>Số lần/ngày</Text>
                <TextInput
                  style={inputStyleFor(
                    showValidation && validation.errors.frequency,
                  )}
                  keyboardType="number-pad"
                  editable={!isLocked}
                  value={form.frequency}
                  onChangeText={(t) => handleFieldChange("frequency", t)}
                />
                {showValidation && validation.errors.frequency && (
                  <Text
                    style={{ color: "#DC2626", fontSize: 12, marginTop: 4 }}
                  >
                    {validation.errors.frequency}
                  </Text>
                )}
              </View>
            </View>

            <View style={{ flexDirection: "row", gap: 12, marginBottom: 16 }}>
              <View style={{ flex: 1 }}>
                <Text style={styles.inputLabel}>Số ngày uống</Text>
                <TextInput
                  style={inputStyleFor(
                    showValidation && validation.errors.duration_day,
                  )}
                  keyboardType="number-pad"
                  editable={!isLocked}
                  value={form.duration_day}
                  onChangeText={(t) => handleFieldChange("duration_day", t)}
                />
                {showValidation && validation.errors.duration_day && (
                  <Text
                    style={{ color: "#DC2626", fontSize: 12, marginTop: 4 }}
                  >
                    {validation.errors.duration_day}
                  </Text>
                )}
              </View>
              <View style={{ flex: 1 }}>
                <Text style={styles.inputLabel}>Tổng số lượng</Text>
                <View
                  style={[
                    styles.inputField,
                    {
                      marginTop: 8,
                      backgroundColor: "#E5E7EB",
                      borderColor: validation.errors.quantity
                        ? "#EF4444"
                        : "#E5E7EB",
                      justifyContent: "center",
                    },
                  ]}
                >
                  <Text
                    style={{
                      fontSize: 15,
                      color: validation.valid ? "#111827" : "#6B7280",
                      fontWeight: "bold",
                    }}
                  >
                    {validation.displayQuantity}
                  </Text>
                </View>
                {validation.errors.quantity && (
                  <Text
                    style={{ color: "#DC2626", fontSize: 12, marginTop: 4 }}
                  >
                    {validation.errors.quantity}
                  </Text>
                )}
              </View>
            </View>
          </ScrollView>

          {showReloadAction ? (
            <View style={{ gap: 8 }}>
              <TouchableOpacity
                style={[styles.submitBtn, { backgroundColor: "#D97706" }]}
                onPress={handleRetryReload}
                disabled={submitState.busy}
              >
                {submitState.busy ? (
                  <ActivityIndicator color="#FFF" />
                ) : (
                  <Text style={styles.submitBtnText}>
                    {submitState.saved
                      ? "Tải lại đơn thuốc"
                      : "Tải lại đơn thuốc để kiểm tra"}
                  </Text>
                )}
              </TouchableOpacity>
              <TouchableOpacity
                style={[
                  styles.submitBtn,
                  { backgroundColor: "#F3F4F6", marginTop: 0 },
                ]}
                onPress={handleClose}
                disabled={submitState.busy}
              >
                <Text style={[styles.submitBtnText, { color: "#374151" }]}>
                  Đóng để tải lại từ danh sách đơn
                </Text>
              </TouchableOpacity>
            </View>
          ) : (
            <TouchableOpacity
              style={[
                styles.submitBtn,
                (!validation.valid || submitState.busy) && { opacity: 0.6 },
              ]}
              onPress={handleSubmit}
              disabled={submitState.busy}
            >
              {submitState.busy ? (
                <ActivityIndicator color="#FFF" />
              ) : (
                <Text style={styles.submitBtnText}>Xác nhận lưu thuốc</Text>
              )}
            </TouchableOpacity>
          )}
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
};

export default MedicineInputModal;
