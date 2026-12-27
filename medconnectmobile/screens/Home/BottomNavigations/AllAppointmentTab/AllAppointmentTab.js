import {
  useCallback,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import {
  View,
  Text,
  ScrollView,
  TouchableOpacity,
  TextInput,
  Modal,
  FlatList,
  ActivityIndicator,
  Alert,
} from "react-native";

import { Feather, MaterialCommunityIcons } from "@expo/vector-icons";
import { SafeAreaView } from "react-native-safe-area-context";
import { useFocusEffect, useNavigation } from "@react-navigation/native";
import DateTimePicker from "@react-native-community/datetimepicker";
import Style from "./Style";
import { authApis, endpoint } from "../../../../configs/Apis";
import { UserContext } from "../../../../contexts/UserContext";
import LoginPanel from "../../../../components/LoginPanel/LoginPanel";
import {
  formatClinicDisplay,
  formatDateOnly,
  parseDateOnly,
} from "../../../../helpers/DateTime";
import {
  createAppointmentTabRunner,
  INITIAL_DETAIL_STATE,
  INITIAL_LIST_STATE,
  resolveSession,
} from "./appointmentTabLogic";
import {
  formatServiceTestResult,
  getAppointmentCounterpartDisplay,
} from "./appointmentDisplay";

const fmt = (n) => Math.round(n).toLocaleString("vi-VN") + "đ";

const getInstructionLabel = (val) => {
  switch (val) {
    case "AFTER_MEAL":
      return "Sau ăn";
    case "BEFORE_MEAL":
      return "Trước ăn";
    default:
      return val || "";
  }
};

const AllAppointmentTabSession = ({ user }) => {
  const nav = useNavigation();
  const navRef = useRef(nav);
  navRef.current = nav;

  const [activeFilter, setActiveFilter] = useState("ALL");
  const [searchTxt, setSearchTxt] = useState("");
  const [selectedDate, setSelectedDate] = useState(null);
  const [showDatePicker, setShowDatePicker] = useState(false);

  const [listState, setListState] = useState(INITIAL_LIST_STATE);
  const [detailState, setDetailState] = useState(INITIAL_DETAIL_STATE);

  const { appointments, loading, refreshing } = listState;
  const { detailModalVisible, selectedAppointment, detailData, loadingDetail } =
    detailState;
  const isDoctorMode = user?.role === "DOCTOR" || false;

  const draftQueryRef = useRef({ kw: searchTxt, activeFilter, selectedDate });
  draftQueryRef.current = { kw: searchTxt, activeFilter, selectedDate };

  const runnerRef = useRef(null);
  if (!runnerRef.current) {
    runnerRef.current = createAppointmentTabRunner({
      getToken: () => user?.access_token,
      getQuery: () => draftQueryRef.current,
      endpoints: endpoint,
      createAuthApi: authApis,
      onAlert: (title, message) => Alert.alert(title, message),
      onNavigate: (screen, params) => navRef.current.navigate(screen, params),
      onListPatch: (patch) =>
        setListState((prev) => ({
          ...prev,
          ...patch,
          appointments:
            typeof patch.appointments === "function"
              ? patch.appointments(prev.appointments)
              : (patch.appointments ?? prev.appointments),
        })),
      onDetailPatch: (patch) =>
        setDetailState((prev) => ({ ...prev, ...patch })),
    });
  }
  const runner = runnerRef.current;

  useLayoutEffect(() => {
    runner.activate();
    return () => {
      runner.dispose();
    };
  }, [runner]);

  useFocusEffect(
    useCallback(() => {
      runner.onFocus();
    }, [runner]),
  );

  const getStatusConfig = (status) => {
    switch (status) {
      case "SCHEDULED":
        return { label: "Sắp tới", bg: "#EBF4FF", text: "#0066FF" };
      case "PENDING":
        return { label: "Đang khám", bg: "#FFF7E6", text: "#FF9800" };
      case "COMPLETED":
        return { label: "Hoàn thành", bg: "#E8FBF4", text: "#00D084" };
      case "CANCELLED":
      case "CANCELED":
        return { label: "Đã hủy", bg: "#FEF2F2", text: "#EF4444" };
      default:
        return { label: status, bg: "#F3F4F6", text: "#374151" };
    }
  };

  const formatDateTime = (isoString) => formatClinicDisplay(isoString);

  const displaySelectedDate = (dateStr) => {
    if (!dateStr) return "Chọn ngày";
    const [year, month, day] = dateStr.split("-");
    return `${day}/${month}/${year}`;
  };

  const handleSearchChange = (text) => {
    setSearchTxt(text);
    draftQueryRef.current = { ...draftQueryRef.current, kw: text };
    runner.scheduleSearch(text);
  };

  const applyQuery = (overrides) => {
    const nextQuery = { ...draftQueryRef.current, ...overrides };
    draftQueryRef.current = nextQuery;
    runner.loadAppointments({
      mode: "replace",
      query: nextQuery,
      resetList: true,
    });
  };

  const handleFilterChange = (nextStatus) => {
    if (nextStatus === activeFilter && !runner.hasPendingSearch()) return;
    setActiveFilter(nextStatus);
    applyQuery({ activeFilter: nextStatus });
  };

  const handleDateSelect = (nextDate) => {
    if (nextDate === selectedDate && !runner.hasPendingSearch()) return;
    setSelectedDate(nextDate);
    applyQuery({ selectedDate: nextDate });
  };

  const onDateChange = (event, selected) => {
    setShowDatePicker(false);

    if (event.type === "set" && selected) {
      handleDateSelect(formatDateOnly(selected));
    }
  };

  const handleCancelAppointment = (appointmentId) =>
    runner.cancelAppointment(appointmentId);

  const handleRefresh = () => runner.refresh();

  const handleGoToChat = (appointmentId, status) =>
    runner.goToChat(appointmentId, status);

  const openDetail = (item) => runner.openDetail(item);

  const closeDetail = () => runner.closeDetail();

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
                          SL: {svc.quantity} × {fmt(parseFloat(svc.unit_price))}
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
                    <Text style={Style.itemPrice}>{fmt(lineTotal)}</Text>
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
                    <Text style={Style.itemPrice}>{fmt(lineTotal)}</Text>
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
            <Text style={Style.receiptTotalAmount}>{fmt(totalAmount)}</Text>
          </View>
        </View>
      </ScrollView>
    );
  };

  return (
    <SafeAreaView style={Style.container}>
      <View style={Style.header}>
        <Text style={Style.headerTitle}>Lịch hẹn & Tư vấn</Text>
      </View>

      <View style={Style.filterSection}>
        <View style={Style.searchBar}>
          <Feather name="search" size={20} color="#9CA3AF" />
          <TextInput
            style={Style.searchInput}
            placeholder="Tên bác sĩ, triệu chứng, tên bệnh"
            placeholderTextColor="#9CA3AF"
            value={searchTxt}
            onChangeText={handleSearchChange}
          />
        </View>
        {!isDoctorMode && (
          <>
            <View style={Style.dateDoctorFilterRow}>
              <View
                style={[
                  Style.dropdownBtn,
                  selectedDate && {
                    backgroundColor: "#EBF4FF",
                    borderColor: "#0066FF",
                    paddingRight: 8,
                    paddingLeft: 8,
                  },
                ]}
              >
                <TouchableOpacity
                  style={{
                    flexDirection: "row",
                    alignItems: "center",
                    justifyContent: "center",
                    paddingHorizontal: 10,
                    flex: 1,
                  }}
                  onPress={() => setShowDatePicker(true)}
                >
                  <Feather
                    name="calendar"
                    size={16}
                    color={selectedDate ? "#0066FF" : "#4B5563"}
                  />
                  <Text
                    style={[
                      Style.dropdownText,
                      selectedDate && { color: "#0066FF", fontWeight: "600" },
                    ]}
                  >
                    {selectedDate
                      ? displaySelectedDate(selectedDate)
                      : "Chọn ngày"}
                  </Text>
                </TouchableOpacity>
                {selectedDate && (
                  <TouchableOpacity
                    onPress={() => handleDateSelect(null)}
                    style={{ padding: 4 }}
                  >
                    <Feather name="x-circle" size={16} color="#0066FF" />
                  </TouchableOpacity>
                )}
              </View>
            </View>
            <ScrollView
              horizontal
              showsHorizontalScrollIndicator={false}
              style={Style.statusScroll}
            >
              {["ALL", "PENDING", "SCHEDULED", "COMPLETED", "CANCELED"].map(
                (status) => (
                  <TouchableOpacity
                    key={status}
                    style={[
                      Style.statusChip,
                      activeFilter === status && Style.statusChipActive,
                    ]}
                    onPress={() => handleFilterChange(status)}
                  >
                    <Text
                      style={[
                        Style.statusChipText,
                        activeFilter === status && Style.statusChipTextActive,
                      ]}
                    >
                      {status === "ALL"
                        ? "Tất cả"
                        : getStatusConfig(status).label}
                    </Text>
                  </TouchableOpacity>
                ),
              )}
            </ScrollView>
          </>
        )}
      </View>

      <FlatList
        data={appointments}
        keyExtractor={(item, index) =>
          item.id != null ? item.id.toString() : index.toString()
        }
        contentContainerStyle={Style.scrollContent}
        showsVerticalScrollIndicator={false}
        refreshing={refreshing}
        onRefresh={handleRefresh}
        onEndReached={() => runner.loadAppointments({ mode: "append" })}
        onEndReachedThreshold={0.3}
        ListFooterComponent={
          loading && !refreshing ? (
            <View style={{ paddingVertical: 20 }}>
              <ActivityIndicator size="small" color="#0066FF" />
            </View>
          ) : (
            <View style={{ height: 40 }} />
          )
        }
        renderItem={({ item }) => {
          const statusConfig = getStatusConfig(item.status);
          const { date, time } = formatDateTime(item.start);
          const counterpart = getAppointmentCounterpartDisplay(
            item,
            isDoctorMode,
            user?.id,
          );

          return (
            <TouchableOpacity
              style={Style.appointmentCard}
              activeOpacity={item.status === "COMPLETED" ? 0.7 : 1}
              onPress={() => openDetail(item)}
            >
              <View style={Style.cardTop}>
                <View style={Style.doctorInfoRow}>
                  <View style={Style.avatarPlaceholder}>
                    <Feather name="user" size={20} color="#9CA3AF" />
                  </View>
                  <View style={Style.doctorInfo}>
                    <Text style={Style.doctorName}>{counterpart.title}</Text>
                    <Text style={Style.doctorSpec}>
                      {item.reason || "Không rõ lý do khám"}
                    </Text>
                  </View>
                </View>
                <View
                  style={[
                    Style.statusBadge,
                    { backgroundColor: statusConfig.bg },
                  ]}
                >
                  <Text
                    style={[Style.statusText, { color: statusConfig.text }]}
                  >
                    {statusConfig.label}
                  </Text>
                </View>
              </View>

              <View style={Style.cardMiddle}>
                <View style={Style.dateTimeBox}>
                  <Feather name="calendar" size={16} color="#6B7280" />
                  <Text style={Style.dateTimeText}>{date}</Text>
                </View>
                <View style={Style.dateTimeBox}>
                  <Feather name="clock" size={16} color="#6B7280" />
                  <Text style={Style.dateTimeText}>{time}</Text>
                </View>
              </View>

              <View style={[Style.cardBottom, { gap: 10 }]}>
                {(item.status === "SCHEDULED" || item.status === "PENDING") && (
                  <TouchableOpacity
                    onPress={() => handleGoToChat(item.id, item.status)}
                    style={[
                      Style.actionBtnPrimary,
                      item.status === "PENDING" && {
                        backgroundColor: "#FF9800",
                      },
                    ]}
                    activeOpacity={0.8}
                  >
                    <MaterialCommunityIcons
                      name={
                        item.status === "PENDING" ? "chat-processing" : "video"
                      }
                      size={20}
                      color="#FFFFFF"
                    />
                    <Text style={Style.actionBtnPrimaryText}>
                      {item.status === "PENDING"
                        ? "Vào phòng khám"
                        : "Bắt đầu khám"}
                    </Text>
                  </TouchableOpacity>
                )}
                {item.status === "COMPLETED" && (
                  <View style={Style.completedActions}>
                    <TouchableOpacity
                      style={Style.actionBtnOutline}
                      onPress={() => openDetail(item)}
                    >
                      <Text style={Style.actionBtnOutlineText}>
                        Xem chi tiết
                      </Text>
                    </TouchableOpacity>
                  </View>
                )}
                {item.status === "SCHEDULED" && !isDoctorMode && (
                  <View style={Style.completedActions}>
                    <TouchableOpacity
                      style={[
                        Style.actionBtnOutline,
                        { backgroundColor: "#e83232", borderColor: "#e83232" },
                      ]}
                      onPress={() => handleCancelAppointment(item.id)}
                    >
                      <Text
                        style={[Style.actionBtnOutlineText, { color: "white" }]}
                      >
                        Hủy lịch khám
                      </Text>
                    </TouchableOpacity>
                  </View>
                )}
              </View>
            </TouchableOpacity>
          );
        }}
      />

      {showDatePicker && (
        <DateTimePicker
          value={parseDateOnly(selectedDate) || new Date()}
          mode="date"
          display="default"
          onChange={onDateChange}
        />
      )}

      <Modal
        visible={detailModalVisible}
        animationType="slide"
        transparent={true}
        onRequestClose={closeDetail}
      >
        <View style={Style.modalOverlay}>
          <View style={Style.modalContent}>
            <View style={Style.modalHeader}>
              <View>
                <Text style={Style.modalTitle}>Chi tiết hồ sơ</Text>
                <Text style={Style.modalSubTitle}>
                  Mã lịch khám: #{selectedAppointment?.id}
                  {isDoctorMode && selectedAppointment
                    ? ` · ${getAppointmentCounterpartDisplay(selectedAppointment, true, user?.id).title}`
                    : ""}
                </Text>
              </View>
              <TouchableOpacity style={Style.closeBtn} onPress={closeDetail}>
                <Feather name="x" size={22} color="#6B7280" />
              </TouchableOpacity>
            </View>
            {renderDetailContent()}
          </View>
        </View>
      </Modal>
    </SafeAreaView>
  );
};

const AllAppointmentTab = () => {
  const [user] = useContext(UserContext);
  const sessionRef = useRef({ identity: null, token: null, seq: 0, key: null });
  sessionRef.current = resolveSession(sessionRef.current, user);

  if (!user) {
    return (
      <LoginPanel
        headerTitle="Tài khoản"
        title="Chào mừng bạn đến với MedConnect"
        subtitle="Vui lòng đăng nhập hoặc tạo tài khoản để quản lý hồ sơ y tế và đặt lịch khám cùng bác sĩ."
      />
    );
  }

  return <AllAppointmentTabSession key={sessionRef.current.key} user={user} />;
};

export default AllAppointmentTab;
