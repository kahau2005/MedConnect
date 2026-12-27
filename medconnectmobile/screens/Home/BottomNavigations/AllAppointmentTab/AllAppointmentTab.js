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
  FlatList,
  ActivityIndicator,
  Alert,
} from "react-native";

import { Feather } from "@expo/vector-icons";
import { SafeAreaView } from "react-native-safe-area-context";
import { useFocusEffect, useNavigation } from "@react-navigation/native";
import DateTimePicker from "@react-native-community/datetimepicker";
import Style from "./Style";
import { authApis, endpoint } from "../../../../configs/Apis";
import { UserContext } from "../../../../contexts/UserContext";
import LoginPanel from "../../../../components/LoginPanel/LoginPanel";
import { formatDateOnly, parseDateOnly } from "../../../../helpers/DateTime";
import {
  createAppointmentTabRunner,
  INITIAL_DETAIL_STATE,
  INITIAL_LIST_STATE,
  resolveSession,
} from "./appointmentTabLogic";
import { getStatusConfig } from "./appointmentDisplay";
import AppointmentCard from "./AppointmentCard";
import AppointmentDetailModal from "./AppointmentDetailModal";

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
        renderItem={({ item }) => (
          <AppointmentCard
            item={item}
            isDoctorMode={isDoctorMode}
            currentUserId={user?.id}
            onOpenDetail={openDetail}
            onGoToChat={handleGoToChat}
            onCancel={handleCancelAppointment}
          />
        )}
      />

      {showDatePicker && (
        <DateTimePicker
          value={parseDateOnly(selectedDate) || new Date()}
          mode="date"
          display="default"
          onChange={onDateChange}
        />
      )}

      <AppointmentDetailModal
        visible={detailModalVisible}
        selectedAppointment={selectedAppointment}
        detailData={detailData}
        loadingDetail={loadingDetail}
        isDoctorMode={isDoctorMode}
        currentUserId={user?.id}
        onClose={closeDetail}
      />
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
