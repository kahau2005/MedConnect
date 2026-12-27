import React, {
  useEffect,
  useState,
  useRef,
  useContext,
  useCallback,
} from "react";
import {
  View,
  Text,
  StyleSheet,
  TextInput,
  TouchableOpacity,
  Platform,
  Alert,
  Modal,
} from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-aware-scroll-view";
import { SafeAreaView } from "react-native-safe-area-context";
import { Feather, Ionicons, MaterialCommunityIcons } from "@expo/vector-icons";
import { DatePickerInput, TimePickerModal } from "react-native-paper-dates";
import { useFocusEffect, useNavigation } from "@react-navigation/native";

import SelectorModal from "../../components/SelectorModel/SelectorModal";
import Apis, { authApis, endpoint } from "../../configs/Apis";
import { UserContext } from "../../contexts/UserContext";
import LoadingModal from "../../components/LoadingModel/LoadingModel";
import { formatClinicDateTime } from "../../helpers/DateTime";
import {
  createPatientProfileRunner,
  PROFILE_STATUS,
} from "../../helpers/PatientProfileState";
import { createDoctorListRunner } from "./appointmentBookingLogic";
import Style from "./Style";

const Appointment = () => {
  const [inputDate, setInputDate] = useState(undefined);
  const [showTime, setShowTime] = useState(false);
  const [inputTime, setInputTime] = useState(undefined);
  const [symptoms, setSymptoms] = useState("");
  const navigation = useNavigation();

  const [selectedSpecialty, setSelectedSpecialty] = useState(null);
  const [selectedDoctor, setSelectedDoctor] = useState(null);

  const [specialtyModalVisible, setSpecialtyModalVisible] = useState(false);
  const [doctorModalVisible, setDoctorModalVisible] = useState(false);

  const [specialties, setSpecialties] = useState([]);
  const [specLoading, setSpecLoading] = useState(false);
  const [specOffset, setSpecOffset] = useState(0);
  const [specHasMore, setSpecHasMore] = useState(true);
  const isSpecLoadingRef = useRef(false);

  const [doctors, setDoctors] = useState([]);
  const [docLoading, setDocLoading] = useState(false);
  const [docHasMore, setDocHasMore] = useState(false);

  const [loading, setLoading] = useState(false);

  const [user] = useContext(UserContext);
  const userRef = useRef(user);
  userRef.current = user;

  const [profileStatus, setProfileStatus] = useState(PROFILE_STATUS.IDLE);
  const [profileErrorMessage, setProfileErrorMessage] = useState(null);
  const [showProfileModal, setShowProfileModal] = useState(false);
  const [showProfileErrorModal, setShowProfileErrorModal] = useState(false);

  const doctorRunnerRef = useRef(null);
  const profileRunnerRef = useRef(null);

  if (!doctorRunnerRef.current) {
    doctorRunnerRef.current = createDoctorListRunner({
      api: Apis,
      doctorsEndpoint: endpoint.doctors,
      onAlert: (title, message) => Alert.alert(title, message),
      onStatePatch: (patch) => {
        if ("doctors" in patch) setDoctors(patch.doctors);
        if ("loading" in patch) setDocLoading(patch.loading);
        if ("hasMore" in patch) setDocHasMore(patch.hasMore);
      },
    });
  }

  if (!profileRunnerRef.current) {
    profileRunnerRef.current = createPatientProfileRunner({
      getToken: () => userRef.current?.access_token,
      createAuthApi: authApis,
      endpoint: endpoint.patient_profile,
      onAlert: (title, message) => Alert.alert(title, message),
      onStatePatch: (patch) => {
        if ("status" in patch) {
          setProfileStatus(patch.status);
          if (patch.status === PROFILE_STATUS.READY) {
            setShowProfileModal(false);
            setShowProfileErrorModal(false);
          } else if (patch.status === PROFILE_STATUS.MISSING) {
            setShowProfileErrorModal(false);
            setShowProfileModal(true);
          } else if (patch.status === PROFILE_STATUS.ERROR) {
            setShowProfileModal(false);
            setShowProfileErrorModal(true);
          } else if (patch.status === PROFILE_STATUS.UNAUTHORIZED) {
            setShowProfileModal(false);
            setShowProfileErrorModal(false);
          }
        }
        if ("errorMessage" in patch) {
          setProfileErrorMessage(patch.errorMessage);
        }
      },
    });
  }

  const loadSpecialty = async (isLoadMore = false) => {
    if (isSpecLoadingRef.current || (!specHasMore && isLoadMore)) return;

    isSpecLoadingRef.current = true;
    setSpecLoading(true);

    try {
      const currentOffset = isLoadMore ? specOffset + 10 : 0;
      const res = await Apis.get(
        `${endpoint.specialties}?limit=10&offset=${currentOffset}`,
      );

      const newData = res.data.results || res.data;
      if (isLoadMore) {
        setSpecialties((prev) => [...prev, ...newData]);
        setSpecOffset(currentOffset);
      } else {
        setSpecialties(newData);
        setSpecOffset(0);
      }

      setSpecHasMore(!!res.data.next);
    } catch (error) {
      const errData = error?.response?.data?.err;
      const errorMessage = Array.isArray(errData)
        ? errData[0]
        : errData || "Không xác định!";
      Alert.alert("Lỗi", errorMessage);
    } finally {
      isSpecLoadingRef.current = false;
      setSpecLoading(false);
    }
  };

  const getProfile = () => {
    profileRunnerRef.current?.loadProfile();
  };

  const handleCreateAppointment = async () => {
    if (!user || !user.access_token) {
      Alert.alert("Lỗi", "Vui lòng đăng nhập lại!");
      return;
    }

    if (profileStatus === PROFILE_STATUS.MISSING) {
      setShowProfileModal(true);
      return;
    }
    if (profileStatus === PROFILE_STATUS.ERROR) {
      setShowProfileErrorModal(true);
      return;
    }
    if (profileStatus === PROFILE_STATUS.UNAUTHORIZED) {
      Alert.alert(
        "Phiên đăng nhập đã hết hạn",
        "Vui lòng đăng nhập lại để tiếp tục.",
      );
      return;
    }
    if (
      profileStatus === PROFILE_STATUS.IDLE ||
      profileStatus === PROFILE_STATUS.LOADING
    ) {
      Alert.alert(
        "Đang kiểm tra hồ sơ",
        "Vui lòng đợi kiểm tra hồ sơ y tế hoàn tất rồi thử lại.",
      );
      if (profileStatus === PROFILE_STATUS.IDLE) {
        getProfile();
      }
      return;
    }

    if (!selectedDoctor || !inputDate || !inputTime) {
      Alert.alert(
        "Thiếu thông tin",
        "Vui lòng chọn đầy đủ Bác sĩ, Ngày và Giờ khám.",
      );
      return;
    }

    if (
      !doctorRunnerRef.current?.isDoctorAllowed(
        selectedDoctor,
        selectedSpecialty,
      )
    ) {
      Alert.alert(
        "Thông tin không hợp lệ",
        "Bác sĩ đã chọn không thuộc chuyên khoa hiện tại. Vui lòng chọn lại bác sĩ.",
      );
      setSelectedDoctor(null);
      return;
    }

    try {
      setLoading(true);

      const startDateTime = formatClinicDateTime(inputDate, inputTime);

      const payload = {
        doctor: selectedDoctor.user_id || selectedDoctor.id,
        start: startDateTime,
        reason: symptoms,
        diagnosis: 2,
      };
      const res = await authApis(user.access_token).post(
        endpoint.appointment,
        payload,
      );

      Alert.alert("Thành công", "Đặt lịch khám thành công!");
    } catch (error) {
      if (error?.response?.status === 401) {
        return;
      }
      const errData = error?.response?.data?.err;
      const errorMessage = Array.isArray(errData)
        ? errData[0]
        : errData || "Không xác định!";
      Alert.alert("Lỗi", errorMessage);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    doctorRunnerRef.current?.activate();
    profileRunnerRef.current?.activate();
    loadSpecialty(false);
    return () => {
      doctorRunnerRef.current?.dispose();
      profileRunnerRef.current?.dispose();
    };
  }, []);

  useFocusEffect(
    useCallback(() => {
      if (user?.access_token) {
        getProfile();
      } else {
        setProfileStatus(PROFILE_STATUS.IDLE);
        setShowProfileModal(false);
        setShowProfileErrorModal(false);
      }
    }, [user?.access_token]),
  );

  return (
    <SafeAreaView style={styles.container} edges={["bottom", "left", "right"]}>
      <KeyboardAwareScrollView
        style={styles.scrollView}
        contentContainerStyle={styles.scrollContent}
        keyboardShouldPersistTaps="handled"
        enableOnAndroid={true}
        extraScrollHeight={20}
        showsVerticalScrollIndicator={false}
      >
        <View style={styles.card}>
          <View style={styles.cardHeader}>
            <Ionicons name="medical" size={20} color="#0066FF" />
            <Text style={styles.cardTitle}>Thông tin bác sĩ</Text>
          </View>

          <View style={styles.inputGroup}>
            <Text style={styles.label}>Chuyên khoa</Text>
            <TouchableOpacity
              style={styles.dropdownSelector}
              onPress={() => setSpecialtyModalVisible(true)}
            >
              <Text
                style={
                  selectedSpecialty ? styles.valueText : styles.placeholderText
                }
              >
                {selectedSpecialty
                  ? selectedSpecialty.name
                  : "Chọn chuyên khoa"}
              </Text>
              <Feather name="chevron-down" size={20} color="#666" />
            </TouchableOpacity>
          </View>

          <View style={styles.inputGroup}>
            <Text style={styles.label}>Bác sĩ điều trị</Text>
            <TouchableOpacity
              style={styles.dropdownSelector}
              onPress={() => setDoctorModalVisible(true)}
              disabled={!selectedSpecialty}
            >
              <Text
                style={
                  selectedDoctor ? styles.valueText : styles.placeholderText
                }
              >
                {selectedDoctor
                  ? `${selectedDoctor.first_name} ${selectedDoctor.last_name}`
                  : "Chọn bác sĩ"}
              </Text>
              <Feather name="chevron-down" size={20} color="#666" />
            </TouchableOpacity>
          </View>
        </View>

        <View style={styles.card}>
          <View style={styles.cardHeader}>
            <Feather name="calendar" size={20} color="#0066FF" />
            <Text style={styles.cardTitle}>Thời gian hẹn</Text>
          </View>

          <View style={styles.row}>
            <View style={[styles.inputGroup, { flex: 1, marginRight: 10 }]}>
              <Text style={styles.label}>Ngày khám</Text>
              <View style={styles.datePickerContainer}>
                <DatePickerInput
                  locale="vi"
                  value={inputDate}
                  onChange={(d) => setInputDate(d)}
                  withDateFormatInLabel={false}
                  style={styles.paperInput}
                  underlineColor="transparent"
                  activeUnderlineColor="transparent"
                  cursorColor="#0066FF"
                />
              </View>
            </View>

            <View style={[styles.inputGroup, { flex: 1, marginLeft: 10 }]}>
              <Text style={styles.label}>Giờ khám</Text>
              <TouchableOpacity
                style={styles.timeSelector}
                onPress={() => setShowTime(true)}
              >
                <Text
                  style={inputTime ? styles.valueText : styles.placeholderText}
                >
                  {inputTime
                    ? `${inputTime.hours}:${inputTime.minutes < 10 ? "0" + inputTime.minutes : inputTime.minutes}`
                    : "Chọn giờ"}
                </Text>
                <Feather name="clock" size={20} color="#666" />
              </TouchableOpacity>
            </View>
          </View>

          <TimePickerModal
            visible={showTime}
            onDismiss={() => setShowTime(false)}
            onConfirm={({ hours, minutes }) => {
              setShowTime(false);
              setInputTime({ hours, minutes });
            }}
            hours={12}
            minutes={0}
          />
        </View>

        <View style={styles.card}>
          <View style={styles.cardHeader}>
            <Feather name="file-text" size={20} color="#0066FF" />
            <Text style={styles.cardTitle}>Tình trạng sức khỏe</Text>
          </View>

          <View style={styles.inputGroup}>
            <Text style={styles.label}>Mô tả triệu chứng (Tùy chọn)</Text>
            <TextInput
              style={styles.textArea}
              placeholder="Mô tả chi tiết các triệu chứng bạn đang gặp phải..."
              placeholderTextColor="#9CA3AF"
              multiline
              numberOfLines={4}
              textAlignVertical="top"
              value={symptoms}
              onChangeText={setSymptoms}
            />
          </View>
        </View>
      </KeyboardAwareScrollView>

      <View style={styles.footer}>
        <TouchableOpacity
          style={styles.submitButton}
          onPress={handleCreateAppointment}
        >
          <Text style={styles.submitButtonText}>Xác nhận đặt hẹn</Text>
        </TouchableOpacity>
      </View>

      <SelectorModal
        visible={specialtyModalVisible}
        onClose={() => setSpecialtyModalVisible(false)}
        title="Chọn Chuyên Khoa"
        placeholder="Tìm chuyên khoa..."
        data={specialties}
        isLoading={specLoading}
        hasMore={specHasMore}
        onLoadMore={() => loadSpecialty(true)}
        displayFieldRow="name"
        onSelect={(item) => {
          setSelectedSpecialty(item);
          setSelectedDoctor(null);
          setDoctorModalVisible(false);
          doctorRunnerRef.current?.selectSpecialty(item);
        }}
      />

      <SelectorModal
        visible={doctorModalVisible}
        onClose={() => setDoctorModalVisible(false)}
        title="Chọn Bác Sĩ Điều Trị"
        placeholder="Tìm tên bác sĩ"
        placeholderTextColor="#9CA3AF"
        data={doctors}
        isLoading={docLoading}
        hasMore={docHasMore}
        onLoadMore={() => doctorRunnerRef.current?.loadMore()}
        displayFieldRow={(item) => `${item.first_name} ${item.last_name}`}
        onSelect={(item) => {
          if (
            doctorRunnerRef.current?.isDoctorAllowed(item, selectedSpecialty)
          ) {
            setSelectedDoctor(item);
          }
        }}
      />
      {loading && <LoadingModal />}
      <Modal
        visible={showProfileModal}
        animationType="fade"
        transparent={true}
        onRequestClose={() => {}}
      >
        <View style={Style.modalOverlay}>
          <View
            style={[Style.modalContent, { padding: 24, alignItems: "center" }]}
          >
            <View
              style={{
                width: 64,
                height: 64,
                borderRadius: 32,
                backgroundColor: "#EBF4FF",
                justifyContent: "center",
                alignItems: "center",
                marginBottom: 16,
              }}
            >
              <MaterialCommunityIcons
                name="clipboard-account-outline"
                size={32}
                color="#0066FF"
              />
            </View>
            <Text
              style={{
                fontSize: 18,
                fontWeight: "bold",
                color: "#111827",
                marginBottom: 8,
                textAlign: "center",
              }}
            >
              Chưa có hồ sơ y tế
            </Text>
            <Text
              style={{
                fontSize: 14,
                color: "#6B7280",
                textAlign: "center",
                marginBottom: 24,
                lineHeight: 20,
              }}
            >
              Bạn cần cập nhật hồ sơ y tế đầy đủ để có thể sử dụng các dịch vụ
              đặt lịch và khám bệnh.
            </Text>
            <TouchableOpacity
              style={[
                Style.actionBtnPrimary,
                {
                  width: "100%",
                  paddingVertical: 12,
                  justifyContent: "center",
                  alignItems: "center",
                },
              ]}
              onPress={() => {
                setShowProfileModal(false);
                navigation.navigate("HomeScreen", { screen: "Profile" });
              }}
            >
              <Text style={Style.actionBtnPrimaryText}>Cập nhật ngay</Text>
            </TouchableOpacity>
            <TouchableOpacity
              style={{ marginTop: 20 }}
              onPress={() => {
                setShowProfileModal(false);
                navigation.navigate("HomeScreen");
              }}
            >
              <Text>Thoát</Text>
            </TouchableOpacity>
          </View>
        </View>
      </Modal>
      <Modal
        visible={showProfileErrorModal}
        animationType="fade"
        transparent={true}
        onRequestClose={() => {}}
      >
        <View style={Style.modalOverlay}>
          <View
            style={[Style.modalContent, { padding: 24, alignItems: "center" }]}
          >
            <View
              style={{
                width: 64,
                height: 64,
                borderRadius: 32,
                backgroundColor: "#FEF2F2",
                justifyContent: "center",
                alignItems: "center",
                marginBottom: 16,
              }}
            >
              <Feather name="wifi-off" size={30} color="#EF4444" />
            </View>
            <Text
              style={{
                fontSize: 18,
                fontWeight: "bold",
                color: "#111827",
                marginBottom: 8,
                textAlign: "center",
              }}
            >
              Không thể kiểm tra hồ sơ
            </Text>
            <Text
              style={{
                fontSize: 14,
                color: "#6B7280",
                textAlign: "center",
                marginBottom: 24,
                lineHeight: 20,
              }}
            >
              {profileErrorMessage ||
                "Đã xảy ra lỗi khi tải hồ sơ y tế. Vui lòng thử lại."}
            </Text>
            <TouchableOpacity
              style={[
                Style.actionBtnPrimary,
                {
                  width: "100%",
                  paddingVertical: 12,
                  justifyContent: "center",
                  alignItems: "center",
                },
              ]}
              onPress={() => {
                setShowProfileErrorModal(false);
                getProfile();
              }}
            >
              <Text style={Style.actionBtnPrimaryText}>Thử lại</Text>
            </TouchableOpacity>
            <TouchableOpacity
              style={{ marginTop: 20 }}
              onPress={() => {
                setShowProfileErrorModal(false);
                navigation.navigate("HomeScreen");
              }}
            >
              <Text>Thoát</Text>
            </TouchableOpacity>
          </View>
        </View>
      </Modal>
    </SafeAreaView>
  );
};

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: "#F8F9FA" },
  scrollView: { flex: 1 },
  scrollContent: { padding: 16, paddingTop: 24, paddingBottom: 40 },
  card: {
    backgroundColor: "#FFFFFF",
    borderRadius: 16,
    padding: 16,
    marginBottom: 16,
    shadowColor: "#000",
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.05,
    shadowRadius: 8,
    elevation: 2,
  },
  cardHeader: { flexDirection: "row", alignItems: "center", marginBottom: 16 },
  cardTitle: {
    fontSize: 16,
    fontWeight: "600",
    color: "#333333",
    marginLeft: 8,
  },
  inputGroup: { marginBottom: 16 },
  row: { flexDirection: "row", justifyContent: "space-between" },
  label: { fontSize: 13, fontWeight: "500", color: "#666666", marginBottom: 8 },
  dropdownSelector: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    backgroundColor: "#F8F9FA",
    borderWidth: 1,
    borderColor: "#E5E7EB",
    borderRadius: 12,
    paddingHorizontal: 16,
    height: 50,
  },
  timeSelector: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    backgroundColor: "#F8F9FA",
    borderWidth: 1,
    borderColor: "#E5E7EB",
    borderRadius: 12,
    paddingHorizontal: 16,
    height: 52,
  },
  datePickerContainer: {
    backgroundColor: "#F8F9FA",
    borderWidth: 1,
    borderColor: "#E5E7EB",
    borderRadius: 12,
    overflow: "hidden",
    height: 52,
    justifycontent: "center",
  },
  paperInput: { backgroundColor: "transparent", height: 52, fontSize: 14 },
  placeholderText: { color: "#999999", fontSize: 14 },
  valueText: { color: "#333333", fontSize: 14, fontWeight: "500" },
  textArea: {
    backgroundColor: "#F8F9FA",
    borderWidth: 1,
    borderColor: "#E5E7EB",
    borderRadius: 12,
    paddingHorizontal: 16,
    paddingTop: 12,
    paddingBottom: 12,
    fontSize: 14,
    color: "#333333",
    minHeight: 100,
  },
  footer: {
    backgroundColor: "#FFFFFF",
    paddingHorizontal: 20,
    paddingVertical: Platform.OS === "ios" ? 20 : 16,
    borderTopWidth: 1,
    borderTopColor: "#F0F0F0",
  },
  submitButton: {
    backgroundColor: "#0066FF",
    borderRadius: 12,
    height: 54,
    justifyContent: "center",
    alignItems: "center",
    shadowColor: "#0066FF",
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.2,
    shadowRadius: 8,
    elevation: 4,
  },
  submitButtonText: { color: "#FFFFFF", fontSize: 16, fontWeight: "600" },
});

export default Appointment;
