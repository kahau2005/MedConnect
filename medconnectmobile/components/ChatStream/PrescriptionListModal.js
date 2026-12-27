import React, { useState, useEffect, useContext, useRef } from "react";
import {
  View,
  Text,
  TouchableOpacity,
  Modal,
  ScrollView,
  ActivityIndicator,
  Alert,
} from "react-native";
import { Feather, MaterialCommunityIcons } from "@expo/vector-icons";
import { modalStyles, medicineStyles } from "./Style";
import { UserContext } from "../../contexts/UserContext";
import { authApis, endpoint } from "../../configs/Apis";
import { extractApiErrorMessage } from "../../helpers/MedicineForm";

const PrescriptionListModal = ({
  visible,
  onClose,
  appointmentId,
  onSelectPrescription,
}) => {
  const [user] = useContext(UserContext);
  const [prescriptions, setPrescriptions] = useState([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const requestSeqRef = useRef(0);

  useEffect(() => {
    if (visible && user) {
      fetchPrescriptions();
    } else {
      requestSeqRef.current += 1;
      setPrescriptions([]);
      setLoadError(null);
      setLoading(false);
    }
    return () => {
      requestSeqRef.current += 1;
    };
  }, [visible, appointmentId]);

  const fetchPrescriptions = async () => {
    const reqId = ++requestSeqRef.current;
    setPrescriptions([]);
    setLoadError(null);
    setLoading(true);
    try {
      const res = await authApis(user.access_token).get(
        endpoint.prescription(appointmentId),
      );
      if (reqId !== requestSeqRef.current) return;
      setPrescriptions(Array.isArray(res.data) ? res.data : []);
    } catch (error) {
      if (reqId !== requestSeqRef.current) return;
      const errorMessage = extractApiErrorMessage(
        error,
        "Không thể tải danh sách đơn thuốc.",
      );
      setLoadError(errorMessage);
      Alert.alert("Lỗi", errorMessage);
    } finally {
      if (reqId === requestSeqRef.current) setLoading(false);
    }
  };

  const handleCreatePrescription = async () => {
    if (loading) return;
    const reqId = requestSeqRef.current;
    try {
      setLoading(true);
      const res = await authApis(user.access_token).post(
        endpoint.prescription(appointmentId),
      );
      if (reqId !== requestSeqRef.current) return;
      setPrescriptions((prev) => [res.data, ...prev]);
      onSelectPrescription(res.data);
    } catch (error) {
      if (reqId !== requestSeqRef.current) return;
      Alert.alert("Lỗi", extractApiErrorMessage(error));
    } finally {
      if (reqId === requestSeqRef.current) setLoading(false);
    }
  };

  const formatCreatedDate = (isoString) => {
    if (!isoString) return "Không rõ ngày tạo";
    const d = new Date(isoString);
    return `Ngày tạo: ${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")}/${d.getFullYear()}`;
  };

  return (
    <Modal
      visible={visible}
      transparent
      animationType="slide"
      onRequestClose={onClose}
    >
      <View style={modalStyles.modalOverlay}>
        <View
          style={[
            modalStyles.formModal,
            { flex: 0.85, paddingHorizontal: 0, paddingBottom: 0 },
          ]}
        >
          <View style={[modalStyles.formHeader, { paddingHorizontal: 20 }]}>
            <Text style={modalStyles.formTitle}>Danh sách đơn thuốc</Text>
            <TouchableOpacity onPress={onClose}>
              <Feather name="x" size={24} color="#6B7280" />
            </TouchableOpacity>
          </View>

          {loading ? (
            <ActivityIndicator
              size="large"
              color="#0066FF"
              style={{ marginTop: 50 }}
            />
          ) : loadError ? (
            <View
              style={{
                paddingHorizontal: 20,
                paddingTop: 24,
                alignItems: "center",
              }}
            >
              <Text
                style={{
                  color: "#991B1B",
                  textAlign: "center",
                  marginBottom: 14,
                }}
              >
                Không thể tải danh sách đơn thuốc: {loadError}
              </Text>
              <TouchableOpacity
                style={[
                  modalStyles.submitBtn,
                  { paddingHorizontal: 24, marginTop: 0 },
                ]}
                onPress={fetchPrescriptions}
              >
                <Text style={modalStyles.submitBtnText}>Thử lại</Text>
              </TouchableOpacity>
            </View>
          ) : (
            <ScrollView
              contentContainerStyle={{
                paddingHorizontal: 20,
                paddingBottom: 100,
              }}
            >
              {prescriptions.map((item) => (
                <TouchableOpacity
                  key={item.id}
                  style={medicineStyles.prescriptionCard}
                  disabled={loading || Boolean(loadError)}
                  onPress={() => onSelectPrescription(item)}
                >
                  <View style={{ flex: 1 }}>
                    <Text style={medicineStyles.preCardTitle} numberOfLines={1}>
                      {item.diagnosis
                        ? item.diagnosis
                        : `Đơn thuốc số #${item.id}`}
                    </Text>
                    <Text
                      style={medicineStyles.preCardSubText}
                      numberOfLines={2}
                    >
                      {item.note
                        ? item.note
                        : formatCreatedDate(item.created_at)}
                    </Text>
                    <View style={medicineStyles.preCardBadge}>
                      <MaterialCommunityIcons
                        name="pill"
                        size={12}
                        color="#059669"
                      />
                      <Text style={medicineStyles.preCardBadgeText}>
                        {item.details?.length || 0} loại thuốc
                      </Text>
                    </View>
                  </View>
                  <View style={medicineStyles.preCardBtn}>
                    <Feather name="plus" size={20} color="#0066FF" />
                    <Text style={medicineStyles.preCardBtnText}>
                      Thêm thuốc
                    </Text>
                  </View>
                </TouchableOpacity>
              ))}
            </ScrollView>
          )}

          <View style={modalStyles.bottomFixedArea}>
            <TouchableOpacity
              style={modalStyles.submitBtn}
              onPress={handleCreatePrescription}
              disabled={loading}
            >
              <Feather
                name="plus-circle"
                size={18}
                color="#FFFFFF"
                style={{ marginRight: 8 }}
              />
              <Text style={modalStyles.submitBtnText}>Tạo đơn thuốc mới</Text>
            </TouchableOpacity>
          </View>
        </View>
      </View>
    </Modal>
  );
};

export default PrescriptionListModal;
