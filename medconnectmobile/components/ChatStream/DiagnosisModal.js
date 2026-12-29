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
  StyleSheet,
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
import {
  applyDraftToSymptoms,
  buildDiagnosisPatchPayload,
  getAppliedDraftBlockCode,
  parseSaveConflict,
} from "./diagnosisLogic";

const INITIAL_FORM = {
  symptoms: "",
  diseaseId: null,
  diseaseName: "",
  dirtySymptoms: false,
  dirtyDisease: false,
  originalUpdatedAt: null,
  appliedDraft: null,
  undoSnapshot: null,
};

const BLOCK_MESSAGES = {
  source_unverified:
    "Chưa xác minh được nguồn đối chiếu nên chưa thể duyệt bản nháp. Bạn có thể kiểm tra lại hoặc lưu thủ công.",
  source_changed:
    "Nguồn trích dẫn đã thay đổi nên không thể duyệt bản nháp này. Bạn có thể tạo lại bản nháp hoặc lưu thủ công.",
  draft_unavailable:
    "Bản nháp này không còn sẵn sàng để duyệt khi lưu. Bạn có thể tạo lại bản nháp hoặc lưu thủ công.",
};

const SAVE_TIMEOUT_MS = 15000;

const hasUnsaved = (f) => Boolean(f.dirtySymptoms || f.dirtyDisease || f.appliedDraft);

const DiagnosisModal = ({ visible, onClose, appointmentId }) => {
  const [user] = useContext(UserContext);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [showPicker, setShowPicker] = useState(false);
  const [diseases, setDiseases] = useState([]);
  const [appointment, setAppointment] = useState(null);
  const [form, setForm] = useState(INITIAL_FORM);
  const [scribeState, setScribeState] = useState(createInitialScribeState);

  const token = user?.access_token || null;
  const scopeKey = getScribeScopeKey(user, { id: appointmentId });
  const scopedAppointment =
    appointment && appointmentId != null && String(appointment.id) === String(appointmentId)
      ? appointment
      : null;

  const prevScopeKeyRef = useRef(scopeKey);
  const loadSeqRef = useRef(0);
  const saveSeqRef = useRef(0);
  const savingRef = useRef(false);
  const mountedRef = useRef(true);
  const scopeRef = useRef({ scopeKey, token, visible: Boolean(visible) });
  scopeRef.current = { scopeKey, token, visible: Boolean(visible) };

  const scribeControllerRef = useRef(null);
  if (!scribeControllerRef.current) {
    scribeControllerRef.current = createScribeController({
      createAuthApi: authApis,
      endpoints: endpoint,
      onStateChange: (next) => {
        if (mountedRef.current) setScribeState(next);
      },
    });
  }

  const guard = (fn) => () => {
    if (
      !mountedRef.current ||
      !scopeRef.current.visible ||
      scopeRef.current.scopeKey !== scopeKey ||
      scopeRef.current.token !== token
    ) {
      return;
    }
    fn();
  };

  useEffect(() => {
    mountedRef.current = true;
    const isInitialActive =
      AppState.currentState !== "background" && AppState.currentState !== "inactive";
    scribeControllerRef.current.setVisibility({ appActive: isInitialActive });

    const sub = AppState.addEventListener("change", (nextState) => {
      scribeControllerRef.current?.setVisibility({ appActive: nextState === "active" });
    });

    return () => {
      mountedRef.current = false;
      sub.remove();
      scribeControllerRef.current?.dispose();
    };
  }, []);

  useEffect(() => {
    if (prevScopeKeyRef.current !== scopeKey) {
      loadSeqRef.current += 1;
      saveSeqRef.current += 1;
      savingRef.current = false;
      prevScopeKeyRef.current = scopeKey;
      setLoading(false);
      setSaving(false);
      setDiseases([]);
      setAppointment(null);
      setForm(INITIAL_FORM);
      setShowPicker(false);
    }
  }, [scopeKey]);

  useEffect(() => {
    const controller = scribeControllerRef.current;
    if (!controller) return;
    controller.configure({
      user,
      appointment: scopedAppointment,
      token,
    });
    controller.setVisibility({ modalOpen: Boolean(visible) });
  }, [visible, user, scopedAppointment, token]);

  useEffect(() => {
    loadSeqRef.current += 1;
    setLoading(false);
    if (visible && token && appointmentId != null) {
      if (!savingRef.current) loadDataDiagnosis();
    } else if (!visible) {
      setShowPicker(false);
    }
  }, [visible, scopeKey, token]);

  const applyServerAppointment = (apptData) => {
    setAppointment(apptData || null);
    setForm({
      ...INITIAL_FORM,
      symptoms: apptData?.symptoms || "",
      diseaseId: apptData?.diagnosis?.id ?? null,
      diseaseName: apptData?.diagnosis?.name || "",
      originalUpdatedAt: apptData?.updated_at || null,
    });
  };

  const loadDataDiagnosis = async ({ forceOverwrite = false } = {}) => {
    if (!token || appointmentId == null || savingRef.current) return;
    const seq = ++loadSeqRef.current;

    try {
      setLoading(true);
      const [resDisease, resAppt] = await Promise.all([
        authApis(token).get(endpoint.disease),
        authApis(token).get(endpoint.update_appointment(appointmentId)),
      ]);
      if (!mountedRef.current || seq !== loadSeqRef.current || savingRef.current) return;

      const apptData = resAppt?.data || null;
      setDiseases(Array.isArray(resDisease?.data) ? resDisease.data : []);
      if (forceOverwrite && apptData) {
        applyServerAppointment(apptData);
        return;
      }

      setAppointment(apptData);
      if (apptData) {
        setForm((prev) => {
          const keepVersion = hasUnsaved(prev) && prev.originalUpdatedAt != null;
          return {
            ...prev,
            originalUpdatedAt: keepVersion ? prev.originalUpdatedAt : apptData.updated_at || null,
            symptoms: prev.dirtySymptoms || prev.appliedDraft ? prev.symptoms : apptData.symptoms || "",
            diseaseId: prev.dirtyDisease ? prev.diseaseId : apptData.diagnosis?.id ?? null,
            diseaseName: prev.dirtyDisease ? prev.diseaseName : apptData.diagnosis?.name || "",
          };
        });
      }
    } catch (error) {
      if (!mountedRef.current || seq !== loadSeqRef.current || savingRef.current) return;
      if (scopeRef.current.visible) Alert.alert("Lỗi", extractApiErrorMessage(error));
    } finally {
      if (mountedRef.current && seq === loadSeqRef.current) setLoading(false);
    }
  };

  const previewLatestVersion = async () => {
    if (!token || appointmentId == null || savingRef.current) return;
    const seq = ++loadSeqRef.current;

    try {
      setLoading(true);
      const resAppt = await authApis(token).get(endpoint.update_appointment(appointmentId));
      if (!mountedRef.current || seq !== loadSeqRef.current || savingRef.current) return;
      if (scopeRef.current.visible && resAppt?.data) {
        showVersionComparison(resAppt.data);
      }
    } catch (error) {
      if (!mountedRef.current || seq !== loadSeqRef.current || savingRef.current) return;
      if (scopeRef.current.visible) Alert.alert("Lỗi", extractApiErrorMessage(error));
    } finally {
      if (mountedRef.current && seq === loadSeqRef.current) setLoading(false);
    }
  };

  const handleSymptomsChange = (text) => {
    if (saving) return;
    setForm((prev) => ({ ...prev, symptoms: text, dirtySymptoms: true }));
  };

  const handleSelectDisease = (item) => {
    if (saving) return;
    setForm((prev) => ({
      ...prev,
      diseaseId: item.id,
      diseaseName: item.name,
      dirtyDisease: true,
    }));
    setShowPicker(false);
  };

  const runApplyDraft = (mode) => {
    if (saving) return;
    setForm((prev) => {
      const res = applyDraftToSymptoms({
        symptoms: prev.symptoms,
        appliedDraft: prev.appliedDraft,
        draft: scribeState.draft,
        selectedIds: scribeState.selectedIds,
        mode,
        appointmentCreatedAt: appointment?.created_at ?? null,
        freshnessCheckFailed: scribeState.freshnessCheckFailed,
      });
      if (!res.ok) return prev;
      return {
        ...prev,
        symptoms: res.symptoms,
        dirtySymptoms: true,
        appliedDraft: res.appliedDraft,
        undoSnapshot: { ...res.undoSnapshot, previousDirtySymptoms: prev.dirtySymptoms },
      };
    });
  };

  const handleApplyDraft = () => {
    const draft = scribeState.draft;
    if (saving || !draft) return;

    if (form.appliedDraft && String(form.appliedDraft.draftId) !== String(draft.id)) {
      Alert.alert(
        "Thay thế bản nháp đã áp dụng?",
        `Ô triệu chứng đang gắn bản nháp v${form.appliedDraft.versionNumber ?? "?"}. Không thể nối thêm bản nháp v${draft.version_number ?? "?"} để tránh trộn lẫn nguồn.`,
        [
          { text: "Hủy", style: "cancel" },
          { text: "Thay thế", style: "destructive", onPress: guard(() => runApplyDraft("replace")) },
        ],
      );
      return;
    }

    if (form.symptoms.trim() !== "") {
      Alert.alert(
        "Ô triệu chứng đã có nội dung",
        "Chọn nối thêm, thay thế toàn bộ nội dung triệu chứng, hoặc hủy.",
        [
          { text: "Hủy", style: "cancel" },
          { text: "Nối thêm", onPress: guard(() => runApplyDraft("append")) },
          { text: "Thay thế", style: "destructive", onPress: guard(() => runApplyDraft("replace")) },
        ],
      );
      return;
    }

    runApplyDraft("replace");
  };

  const handleUndoApply = () => {
    if (saving) return;
    setForm((prev) =>
      prev.undoSnapshot
        ? {
            ...prev,
            symptoms: prev.undoSnapshot.previousSymptoms,
            dirtySymptoms: prev.undoSnapshot.previousDirtySymptoms,
            appliedDraft: prev.undoSnapshot.previousAppliedDraft,
            undoSnapshot: null,
          }
        : prev,
    );
  };

  const showVersionComparison = (latestAppt) => {
    const latestUpdatedAt = latestAppt?.updated_at || null;
    Alert.alert(
      "So sánh với bản mới nhất",
      `Triệu chứng máy chủ: ${latestAppt?.symptoms || "(trống)"}\nChẩn đoán máy chủ: ${latestAppt?.diagnosis?.name || "(chưa chọn)"}\n\nBạn muốn giữ nội dung đang sửa hay dùng bản máy chủ?`,
      [
        { text: "Đóng", style: "cancel" },
        {
          text: "Giữ sửa đổi & cập nhật phiên bản",
          onPress: guard(() => {
            setAppointment(latestAppt);
            if (latestUpdatedAt) setForm((prev) => ({ ...prev, originalUpdatedAt: latestUpdatedAt }));
          }),
        },
        {
          text: "Dùng bản máy chủ",
          style: "destructive",
          onPress: guard(() => applyServerAppointment(latestAppt)),
        },
      ],
    );
  };

  const showSaveConflictAlert = (code, detail, activeApplied) => {
    const isSameDraft = Boolean(
      activeApplied &&
        scribeState.phase === "ready" &&
        scribeState.draft?.id != null &&
        String(scribeState.draft.id) === String(activeApplied.draftId),
    );

    if (code === "version_conflict") {
      Alert.alert("Xung đột phiên bản", detail, [
        { text: "Giữ sửa đổi", style: "cancel" },
        { text: "Xem bản mới nhất", onPress: guard(previewLatestVersion) },
        {
          text: "Tải lại bản máy chủ",
          style: "destructive",
          onPress: guard(() => loadDataDiagnosis({ forceOverwrite: true })),
        },
      ]);
      return;
    }

    if (code === "new_messages") {
      Alert.alert("Có tin nhắn mới", detail, [
        { text: "Đóng", style: "cancel" },
        ...(isSameDraft
          ? [{ text: "Xem tin mới", onPress: guard(() => scribeControllerRef.current?.refreshDraft()) }]
          : []),
        { text: "Vẫn lưu", onPress: guard(() => handleSaveDiagnosis({ acceptNewMessages: true })) },
      ]);
      return;
    }

    if (code === "source_unverified") {
      Alert.alert("Chưa xác minh được nguồn", detail, [
        { text: "Đóng", style: "cancel" },
        ...(isSameDraft
          ? [{ text: "Kiểm tra lại", onPress: guard(() => scribeControllerRef.current?.refreshDraft()) }]
          : []),
        { text: "Lưu thủ công", onPress: guard(() => handleSaveDiagnosis({ asManual: true })) },
      ]);
      return;
    }

    const title =
      code === "source_changed" ? "Nguồn trích dẫn đã thay đổi" : "Bản nháp không còn khả dụng";
    Alert.alert(title, detail, [
      { text: "Đóng", style: "cancel" },
      ...(scribeState.allowed
        ? [
            {
              text: "Tạo lại bản nháp",
              onPress: guard(() => scribeControllerRef.current?.generate({ forceRegenerate: true })),
            },
          ]
        : []),
      { text: "Lưu thủ công", onPress: guard(() => handleSaveDiagnosis({ asManual: true })) },
    ]);
  };

  const handleSaveDiagnosis = async ({ acceptNewMessages = false, asManual = false } = {}) => {
    if (!token || appointmentId == null || loading || savingRef.current) return;

    if (!form.originalUpdatedAt) {
      Alert.alert("Lỗi", "Chưa tải được phiên bản hồ sơ gốc. Vui lòng tải lại.");
      return;
    }

    const activeApplied = asManual ? null : form.appliedDraft;
    const localBlock = getAppliedDraftBlockCode(activeApplied, scribeState);
    if (localBlock) {
      showSaveConflictAlert(localBlock, BLOCK_MESSAGES[localBlock], activeApplied);
      return;
    }

    loadSeqRef.current += 1;
    setLoading(false);
    const saveSeq = ++saveSeqRef.current;
    savingRef.current = true;
    setSaving(true);

    const payload = buildDiagnosisPatchPayload({
      symptoms: form.symptoms,
      diseaseId: form.diseaseId,
      updatedAt: form.originalUpdatedAt,
      appliedDraft: activeApplied,
      acceptNewMessages,
    });

    try {
      const res = await authApis(token).patch(
        endpoint.update_appointment(appointmentId),
        payload,
        { timeout: SAVE_TIMEOUT_MS },
      );
      if (!mountedRef.current || saveSeq !== saveSeqRef.current || scopeRef.current.scopeKey !== scopeKey) {
        return;
      }

      setForm({ ...INITIAL_FORM, originalUpdatedAt: res?.data?.updated_at || null });
      if (activeApplied) scribeControllerRef.current?.markDraftApproved(activeApplied.draftId);
      if (scopeRef.current.visible) {
        Alert.alert("Thành công", "Đã cập nhật chẩn đoán bệnh nhân.");
        onClose();
      }
    } catch (error) {
      if (!mountedRef.current || saveSeq !== saveSeqRef.current || scopeRef.current.scopeKey !== scopeKey) {
        return;
      }
      const conflict = parseSaveConflict(error);
      if (conflict) {
        if (activeApplied) scribeControllerRef.current?.syncDraftConflict(activeApplied.draftId, conflict.code);
        if (scopeRef.current.visible) showSaveConflictAlert(conflict.code, conflict.detail, activeApplied);
      } else if (scopeRef.current.visible) {
        Alert.alert("Lỗi", extractApiErrorMessage(error));
      }
    } finally {
      if (mountedRef.current && saveSeq === saveSeqRef.current && scopeRef.current.scopeKey === scopeKey) {
        savingRef.current = false;
        setSaving(false);
      }
    }
  };

  const busy = loading || saving;
  const blockCode = getAppliedDraftBlockCode(form.appliedDraft, scribeState);
  const saveDisabled = busy || !form.diseaseId || !form.symptoms.trim() || !form.originalUpdatedAt;
  const viewedOtherDraft =
    form.appliedDraft &&
    scribeState.draft?.id != null &&
    String(scribeState.draft.id) !== String(form.appliedDraft.draftId);

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <KeyboardAvoidingView
        style={styles.modalOverlay}
        behavior={Platform.OS === "ios" ? "padding" : undefined}
      >
        <View style={[styles.formModal, { flex: 0.92, paddingHorizontal: 16, paddingBottom: 24 }]}>
          {!showPicker ? (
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

              {busy && <ActivityIndicator size="small" color="#0066FF" style={{ marginBottom: 8 }} />}

              <ScrollView
                style={{ flex: 1 }}
                contentContainerStyle={{ paddingBottom: 16 }}
                keyboardShouldPersistTaps="handled"
                keyboardDismissMode="on-drag"
                showsVerticalScrollIndicator={false}
              >
                <ScribeDraftPanel
                  scribeState={scribeState}
                  appliedDraft={form.appliedDraft}
                  disabled={saving}
                  onGenerate={(forceRegenerate) => scribeControllerRef.current?.generate({ forceRegenerate })}
                  onResumePolling={() => scribeControllerRef.current?.resumePolling()}
                  onRefreshDraft={() => scribeControllerRef.current?.refreshDraft()}
                  onToggleItem={(itemId) => scribeControllerRef.current?.toggleItem(itemId)}
                  onApplyDraft={handleApplyDraft}
                  onDismiss={() => scribeControllerRef.current?.dismiss()}
                />

                {form.appliedDraft && (
                  <View style={[local.provenanceBox, blockCode && local.provenanceBlocked]}>
                    <Text style={[local.provenanceText, blockCode && { color: "#B91C1C" }]}>
                      Đang gắn bản nháp
                      {form.appliedDraft.versionNumber != null ? ` v${form.appliedDraft.versionNumber}` : ""} (
                      {form.appliedDraft.selectedItemIds.length} mục)
                      {viewedOtherDraft ? ` · Khác bản nháp v${scribeState.draft.version_number ?? ""} đang xem` : ""}
                    </Text>
                    <View style={local.btnRow}>
                      {form.undoSnapshot && (
                        <TouchableOpacity
                          onPress={handleUndoApply}
                          disabled={busy}
                          accessibilityRole="button"
                          accessibilityLabel="Hoàn tác áp dụng bản nháp"
                          style={local.chipBtn}
                        >
                          <Feather name="corner-up-left" size={13} color="#1F2937" />
                          <Text style={local.chipText}>Hoàn tác</Text>
                        </TouchableOpacity>
                      )}
                      <TouchableOpacity
                        onPress={() =>
                          Alert.alert(
                            "Lưu thủ công (không gắn bản nháp)?",
                            "Hồ sơ sẽ được lưu với nội dung hiện tại mà không duyệt bản nháp AI.",
                            [
                              { text: "Hủy", style: "cancel" },
                              {
                                text: "Lưu thủ công",
                                onPress: guard(() => handleSaveDiagnosis({ asManual: true })),
                              },
                            ],
                          )
                        }
                        disabled={saveDisabled}
                        accessibilityRole="button"
                        accessibilityLabel="Lưu thủ công không gắn bản nháp"
                        style={[local.chipBtn, { borderColor: "#FCA5A5" }, saveDisabled && { opacity: 0.5 }]}
                      >
                        <Text style={[local.chipText, { color: "#B91C1C" }]}>Lưu thủ công</Text>
                      </TouchableOpacity>
                    </View>
                  </View>
                )}

                <Text style={local.fieldLabel}>Triệu chứng lâm sàng</Text>
                <TextInput
                  style={[styles.inputField, { minHeight: 100, textAlignVertical: "top", marginBottom: 16 }]}
                  placeholder="Nhập triệu chứng"
                  placeholderTextColor="#9CA3AF"
                  multiline
                  editable={!saving}
                  value={form.symptoms}
                  onChangeText={handleSymptomsChange}
                  accessibilityLabel="Triệu chứng lâm sàng"
                />

                <Text style={local.fieldLabel}>Loại bệnh (Chẩn đoán)</Text>
                <TouchableOpacity
                  onPress={() => setShowPicker(true)}
                  disabled={saving}
                  accessibilityRole="button"
                  accessibilityLabel={form.diseaseName ? `Loại bệnh đã chọn: ${form.diseaseName}` : "Chọn loại bệnh"}
                  style={local.pickerBtn}
                >
                  <Text
                    style={{
                      flex: 1,
                      fontSize: 15,
                      color: form.diseaseId ? "#111827" : "#9CA3AF",
                      fontWeight: form.diseaseId ? "600" : "400",
                    }}
                  >
                    {form.diseaseName || "— Chọn loại bệnh —"}
                  </Text>
                  <Feather name="chevron-down" size={20} color="#6B7280" />
                </TouchableOpacity>
              </ScrollView>

              <View style={{ paddingTop: 12, borderTopWidth: 1, borderTopColor: "#E5E7EB" }}>
                <TouchableOpacity
                  style={[styles.submitBtn, { marginTop: 0 }, saveDisabled && { backgroundColor: "#9CA3AF" }]}
                  onPress={() => handleSaveDiagnosis()}
                  disabled={saveDisabled}
                  accessibilityRole="button"
                  accessibilityState={{ disabled: saveDisabled }}
                  accessibilityLabel="Lưu chẩn đoán"
                >
                  <Text style={styles.submitBtnText}>Lưu Chẩn Đoán</Text>
                </TouchableOpacity>
              </View>
            </View>
          ) : (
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
                  const isSelected = form.diseaseId === item.id;
                  return (
                    <TouchableOpacity
                      onPress={() => handleSelectDisease(item)}
                      accessibilityRole="button"
                      accessibilityState={{ selected: isSelected }}
                      style={[
                        local.diseaseRow,
                        isSelected && { backgroundColor: "#EBF4FF", borderColor: "#0066FF" },
                      ]}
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
                      {isSelected && <MaterialCommunityIcons name="check-circle" size={22} color="#0066FF" />}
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

const local = StyleSheet.create({
  fieldLabel: { fontSize: 14, fontWeight: "600", color: "#374151", marginBottom: 8 },
  pickerBtn: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    backgroundColor: "#F9FAFB",
    borderWidth: 1,
    borderColor: "#E5E7EB",
    borderRadius: 12,
    padding: 14,
    gap: 8,
  },
  diseaseRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    padding: 14,
    marginBottom: 8,
    borderRadius: 12,
    backgroundColor: "#F9FAFB",
    borderWidth: 1,
    borderColor: "#E5E7EB",
    gap: 8,
  },
  provenanceBox: {
    backgroundColor: "#EBF4FF",
    borderWidth: 1,
    borderColor: "#BFDBFE",
    borderRadius: 10,
    padding: 10,
    marginBottom: 12,
    gap: 8,
  },
  provenanceBlocked: { backgroundColor: "#FEF2F2", borderColor: "#FCA5A5" },
  provenanceText: { fontSize: 12, fontWeight: "600", color: "#1D4ED8" },
  btnRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  chipBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    backgroundColor: "#FFFFFF",
    borderWidth: 1,
    borderColor: "#CBD5E1",
    borderRadius: 8,
    paddingVertical: 6,
    paddingHorizontal: 10,
  },
  chipText: { fontSize: 12, fontWeight: "600", color: "#1F2937" },
});

export default DiagnosisModal;
