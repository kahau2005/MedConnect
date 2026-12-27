import {
  ActivityIndicator,
  Modal,
  ScrollView,
  Text,
  TouchableOpacity,
  View,
} from "react-native";
import { Feather, MaterialCommunityIcons } from "@expo/vector-icons";
import Style from "./Style";
import {
  formatCurrencyVnd,
  formatServiceTestResult,
  getAppointmentCounterpartDisplay,
  getInstructionLabel,
} from "./appointmentDisplay";

const AppointmentDetailModal = ({
  visible,
  selectedAppointment,
  detailData,
  loadingDetail,
  isDoctorMode,
  currentUserId,
  onClose,
}) => {
  const renderDetailContent = () => {
    if (loadingDetail) {
      return (
        <View
          style={{
            flex: 1,
            justifyContent: "center",
            alignItems: "center",
            paddingVertical: 60,
          }}
        >
          <ActivityIndicator size="large" color="#0066FF" />
          <Text style={{ marginTop: 12, color: "#6B7280", fontSize: 14 }}>
            Đang tải chi tiết...
          </Text>
        </View>
      );
    }

    if (!detailData) return null;
    const services = detailData.services || [];
    const medicines = (detailData.prescriptions || []).flatMap(
      (p) => p.details || [],
    );

    const totalService = services.reduce(
      (acc, curr) => acc + curr.quantity * parseFloat(curr.unit_price),
      0,
    );
    const totalMed = medicines.reduce(
      (acc, curr) => acc + curr.quantity * parseFloat(curr.unit_price),
      0,
    );
    const totalAmount = totalService + totalMed;

    return (
      <ScrollView
        showsVerticalScrollIndicator={false}
        contentContainerStyle={Style.modalScroll}
      >
        {(detailData.diagnosis || detailData.symptoms || detailData.reason) && (
          <View style={Style.sectionCard}>
            <View style={Style.sectionHeader}>
              <View style={[Style.iconBox, { backgroundColor: "#FCE7F3" }]}>
                <MaterialCommunityIcons
                  name="clipboard-pulse-outline"
                  size={20}
                  color="#DB2777"
                />
              </View>
              <Text style={Style.sectionTitle}>Thông tin khám</Text>
            </View>
            <View style={{ padding: 16 }}>
              {detailData.reason ? (
                <Text
                  style={{ fontSize: 14, color: "#374151", marginBottom: 6 }}
                >
                  <Text style={{ fontWeight: "700" }}>Lý do khám: </Text>
                  {detailData.reason}
                </Text>
              ) : null}
              {detailData.symptoms ? (
                <Text
                  style={{ fontSize: 14, color: "#374151", marginBottom: 6 }}
                >
                  <Text style={{ fontWeight: "700" }}>Triệu chứng: </Text>
                  {detailData.symptoms}
                </Text>
              ) : null}
              {detailData.diagnosis ? (
                <Text style={{ fontSize: 14, color: "#374151" }}>
                  <Text style={{ fontWeight: "700" }}>Chẩn đoán: </Text>
                  {detailData.diagnosis.name}
                </Text>
              ) : null}
            </View>
          </View>
        )}

        {services.length > 0 && (
          <View style={Style.sectionCard}>
            <View style={Style.sectionHeader}>
              <View style={[Style.iconBox, { backgroundColor: "#F3E8FF" }]}>
                <MaterialCommunityIcons
                  name="flask-outline"
                  size={20}
                  color="#9333EA"
                />
              </View>
              <Text style={Style.sectionTitle}>Dịch vụ y tế</Text>
            </View>
            <View style={Style.itemList}>
              {services.map((svc, idx) => {
                const lineTotal = svc.quantity * parseFloat(svc.unit_price);
                const resultView = formatServiceTestResult(svc);
                const itemKey = svc.id != null ? `svc-${svc.id}` : `svc-${idx}`;
                return (
                  <View key={itemKey} style={Style.itemRow}>
                    <View style={Style.itemLeft}>
                      <View style={Style.bulletPoint} />
                      <View style={{ flex: 1 }}>
                        <Text style={Style.itemName}>{svc.service?.name}</Text>
                        <Text
                          style={{
                            fontSize: 12,
                            color: "#9CA3AF",
                            marginTop: 2,
                          }}
                        >
                          SL: {svc.quantity} ×{" "}
                          {formatCurrencyVnd(parseFloat(svc.unit_price))}
                        </Text>
                        {resultView.hasResult ? (
                          <View style={Style.testResultBox}>
                            <Text style={Style.testResultType}>
                              Loại: {resultView.typeLabel}
                            </Text>
                            {resultView.indicators.map((ind, indIdx) => (
                              <Text
                                key={`${itemKey}-ind-${indIdx}`}
                                style={Style.testResultIndicator}
                              >
                                • {ind.key}: {ind.value}
                              </Text>
                            ))}
                            {resultView.conclusion ? (
                              <Text style={Style.testResultConclusion}>
                                Kết luận: {resultView.conclusion}
                              </Text>
                            ) : resultView.indicators.length === 0 ? (
                              <Text style={Style.testResultEmpty}>
                                Chưa có chỉ số hoặc kết luận.
                              </Text>
                            ) : null}
                          </View>
                        ) : (
                          <Text style={Style.testResultEmpty}>
                            {resultView.emptyLabel}
                          </Text>
                        )}
                      </View>
                    </View>
                    <Text style={Style.itemPrice}>
                      {formatCurrencyVnd(lineTotal)}
                    </Text>
                  </View>
                );
              })}
            </View>
          </View>
        )}

        {medicines.length > 0 && (
          <View style={Style.sectionCard}>
            <View style={Style.sectionHeader}>
              <View style={[Style.iconBox, { backgroundColor: "#E8FBF4" }]}>
                <MaterialCommunityIcons name="pill" size={20} color="#00D084" />
              </View>
              <Text style={Style.sectionTitle}>Đơn thuốc</Text>
            </View>
            <View style={Style.itemList}>
              {medicines.map((med, idx) => {
                const lineTotal = med.quantity * parseFloat(med.unit_price);
                return (
                  <View key={`med-${idx}`} style={Style.itemRow}>
                    <View style={Style.itemLeft}>
                      <View style={Style.bulletPoint} />
                      <View style={{ flex: 1 }}>
                        <Text style={Style.itemName}>
                          {med.medicine?.name}{" "}
                          <Text style={Style.itemQty}>×{med.quantity}</Text>
                        </Text>
                        <Text
                          style={{
                            fontSize: 12,
                            color: "#9CA3AF",
                            marginTop: 2,
                          }}
                        >
                          {med.dose} liều/lần, {med.frequency} lần/ngày (trong{" "}
                          {med.duration_day} ngày)
                        </Text>
                        {med.instruction && (
                          <View
                            style={[Style.instructionBadge, { marginTop: 6 }]}
                          >
                            <Text style={Style.instructionText}>
                              {getInstructionLabel(med.instruction)}
                            </Text>
                          </View>
                        )}
                      </View>
                    </View>
                    <Text style={Style.itemPrice}>
                      {formatCurrencyVnd(lineTotal)}
                    </Text>
                  </View>
                );
              })}
            </View>
          </View>
        )}

        <View style={Style.receiptCard}>
          <Text style={Style.receiptTitle}>Tổng quan thanh toán</Text>
          <View style={Style.receiptRowTotal}>
            <Text style={Style.receiptTotalLabel}>Tổng cộng</Text>
            <Text style={Style.receiptTotalAmount}>
              {formatCurrencyVnd(totalAmount)}
            </Text>
          </View>
        </View>
      </ScrollView>
    );
  };

  return (
    <Modal
      visible={visible}
      animationType="slide"
      transparent={true}
      onRequestClose={onClose}
    >
      <View style={Style.modalOverlay}>
        <View style={Style.modalContent}>
          <View style={Style.modalHeader}>
            <View>
              <Text style={Style.modalTitle}>Chi tiết hồ sơ</Text>
              <Text style={Style.modalSubTitle}>
                Mã lịch khám: #{selectedAppointment?.id}
                {isDoctorMode && selectedAppointment
                  ? ` · ${getAppointmentCounterpartDisplay(selectedAppointment, true, currentUserId).title}`
                  : ""}
              </Text>
            </View>
            <TouchableOpacity style={Style.closeBtn} onPress={onClose}>
              <Feather name="x" size={22} color="#6B7280" />
            </TouchableOpacity>
          </View>
          {renderDetailContent()}
        </View>
      </View>
    </Modal>
  );
};

export default AppointmentDetailModal;
