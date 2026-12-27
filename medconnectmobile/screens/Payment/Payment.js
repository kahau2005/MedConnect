import { useContext, useEffect, useRef, useState } from "react";
import {
  View,
  Text,
  TouchableOpacity,
  SafeAreaView,
  ScrollView,
  ActivityIndicator,
  Alert,
  NativeModules,
} from "react-native";
import { Button } from "react-native-paper";
import { Feather, MaterialCommunityIcons } from "@expo/vector-icons";
import Style from "./Style";
import { authApis, endpoint } from "../../configs/Apis";
import { UserContext } from "../../contexts/UserContext";
import { useNavigation, useRoute } from "@react-navigation/native";
import { createPaymentController, INITIAL_PAYMENT_STATE } from "./paymentLogic";

const { ZaloPayModule } = NativeModules;

const fmt = (n) => Math.round(n).toLocaleString("vi-VN") + "đ";

const formatDate = (isoString) => {
  const d = new Date(isoString);
  return `${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")}/${d.getFullYear()}`;
};

const ItemRow = ({ item, isService }) => {
  const lineTotal = isService
    ? item.unit_price * item.quantity
    : (item.total ?? item.unit_price * item.quantity);

  return (
    <View style={Style.itemRow}>
      <View
        style={[Style.itemIcon, isService ? Style.iconBlue : Style.iconGreen]}
      >
        {isService ? (
          <MaterialCommunityIcons
            name="stethoscope"
            size={16}
            color="#1D4ED8"
          />
        ) : (
          <MaterialCommunityIcons name="pill" size={16} color="#15803D" />
        )}
      </View>
      <View style={Style.itemInfo}>
        <Text style={Style.itemName} numberOfLines={1}>
          {item.name}
        </Text>
        <Text style={Style.itemQty}>
          SL: {item.quantity} × {fmt(item.unit_price)}
        </Text>
      </View>
      <Text style={Style.itemPrice}>{fmt(lineTotal)}</Text>
    </View>
  );
};

const SectionCard = ({ title, icon, badge, badgeStyle, items, isService }) => (
  <View style={Style.section}>
    <View style={Style.sectionHead}>
      <View style={Style.sectionTitleRow}>
        {icon}
        <Text style={Style.sectionTitle}>{title}</Text>
      </View>
      <View style={[Style.badge, badgeStyle]}>
        <Text
          style={[
            Style.badgeText,
            isService ? Style.badgeTextBlue : Style.badgeTextGreen,
          ]}
        >
          {badge}
        </Text>
      </View>
    </View>
    {items.map((item, idx) => (
      <ItemRow key={idx} item={item} isService={isService} />
    ))}
  </View>
);

const StatusView = ({
  icon,
  bg,
  color,
  loading,
  title,
  sub,
  retryLabel = "Thử lại",
  onRetry,
  onBack,
}) => (
  <SafeAreaView
    style={[
      Style.container,
      { justifyContent: "center", alignItems: "center", paddingHorizontal: 24 },
    ]}
  >
    <View style={[Style.statusCircle, { backgroundColor: bg }]}>
      {loading ? (
        <ActivityIndicator size="small" color={color} />
      ) : (
        <Feather name={icon} size={28} color={color} />
      )}
    </View>
    <Text style={[Style.headerTitle, { textAlign: "center", marginBottom: 8 }]}>
      {title}
    </Text>
    <Text style={[Style.heroLabel, { textAlign: "center", marginBottom: 20 }]}>
      {sub}
    </Text>
    <View style={{ flexDirection: "row", gap: 12 }}>
      {onRetry ? (
        <Button mode="contained" buttonColor="#0068FF" onPress={onRetry}>
          {retryLabel}
        </Button>
      ) : null}
      <Button mode="outlined" onPress={onBack}>
        Quay lại
      </Button>
    </View>
  </SafeAreaView>
);

const getStatusProps = (state, retryLoad, recheck) => {
  if (state.phase === "blocked") {
    const s = state.appointmentStatus === "SCHEDULED";
    const c = state.appointmentStatus === "CANCELED";
    return {
      icon: c ? "x-circle" : "clock",
      bg: c ? "#FEE2E2" : "#FEF3C7",
      color: c ? "#DC2626" : "#D97706",
      title: s
        ? "Buổi khám chưa bắt đầu"
        : c
          ? "Lịch khám đã bị hủy"
          : "Chưa thể thanh toán",
      sub: s
        ? "Bác sĩ cần bắt đầu buổi khám trước khi bạn thanh toán."
        : c
          ? "Lịch khám đã bị hủy nên không thể thanh toán."
          : "Lịch khám hiện không ở trạng thái đang khám.",
      onRetry: c ? null : retryLoad,
    };
  }
  if (state.paymentData) return null;
  const map = {
    confirming: {
      bg: "#DBEAFE",
      color: "#1D4ED8",
      loading: true,
      title: "Đang xác nhận thanh toán",
      sub: `Đang đối chiếu với máy chủ (${state.pollAttempt}/${state.maxPollAttempts})...`,
    },
    confirm_timeout: {
      icon: "alert-circle",
      bg: "#FEF3C7",
      color: "#D97706",
      title: "Chưa nhận được xác nhận",
      sub: state.errorMessage || "Máy chủ chưa xác nhận giao dịch.",
      retryLabel: "Kiểm tra lại",
      onRetry: recheck,
    },
    completed: {
      icon: "check-circle",
      bg: "#D1FAE5",
      color: "#059669",
      title: "Lịch khám đã hoàn tất",
      sub: "Giao dịch thanh toán đã được máy chủ xác nhận.",
    },
  };
  return (
    map[state.phase] || {
      icon: "alert-circle",
      bg: "#FEE2E2",
      color: "#DC2626",
      title: "Không thể tải thông tin thanh toán",
      sub: state.errorMessage || "Vui lòng thử tải lại thông tin thanh toán.",
      onRetry: retryLoad,
    }
  );
};

const Payment = () => {
  const nav = useNavigation();
  const route = useRoute();
  const appointmentId = route.params?.appointmentId;
  const [user] = useContext(UserContext);

  const [state, setState] = useState(INITIAL_PAYMENT_STATE);
  const controllerRef = useRef(null);

  useEffect(() => {
    if (!user?.access_token || !appointmentId) return undefined;

    const controller = createPaymentController({
      token: user.access_token,
      appointmentId,
      endpoints: endpoint,
      createAuthApi: authApis,
      payOrder: (zpToken) => ZaloPayModule.payOrder(zpToken),
      onStateChange: (next) => setState(next),
      onAlert: (title, message) => Alert.alert(title, message),
    });

    controllerRef.current = controller;
    controller.loadInitial();

    return () => {
      controller.dispose();
      if (controllerRef.current === controller) {
        controllerRef.current = null;
      }
      setState(INITIAL_PAYMENT_STATE);
    };
  }, [user?.access_token, appointmentId]);

  if (state.phase === "loading") {
    return (
      <SafeAreaView
        style={[
          Style.container,
          { justifyContent: "center", alignItems: "center" },
        ]}
      >
        <ActivityIndicator size="large" color="#0068FF" />
        <Text style={{ marginTop: 12, color: "#6B7280", fontSize: 14 }}>
          Đang tải thông tin thanh toán...
        </Text>
      </SafeAreaView>
    );
  }

  const retryLoad = () => controllerRef.current?.loadInitial();
  const recheck = () => controllerRef.current?.recheckStatus();
  const goBack = () => nav.goBack();

  const statusProps = getStatusProps(state, retryLoad, recheck);
  if (statusProps) return <StatusView {...statusProps} onBack={goBack} />;

  const paymentData = state.paymentData;

  const isCompleted = state.phase === "completed";
  const isConfirming = state.phase === "confirming";
  const isConfirmTimeout = state.phase === "confirm_timeout";

  const items = Array.isArray(paymentData.items) ? paymentData.items : [];
  const services = items.filter((i) => i.type === "SERVICE");
  const medicines = items.filter((i) => i.type === "MEDICINE");
  const sumService = services.reduce(
    (a, i) => a + i.unit_price * i.quantity,
    0,
  );
  const sumMedicine = medicines.reduce(
    (a, i) => a + (i.total ?? i.unit_price * i.quantity),
    0,
  );
  const total = parseFloat(paymentData.total_amount);

  const [circleBg, iconColor, pillTextColor, heroIcon, pillIcon, statusLabel] =
    isCompleted
      ? [
          "#D1FAE5",
          "#059669",
          "#065F46",
          "check-circle",
          "check",
          "Thanh toán thành công",
        ]
      : isConfirming
        ? [
            "#DBEAFE",
            "#1D4ED8",
            "#1E40AF",
            "clock",
            "clock",
            `Đang xác nhận với máy chủ (${state.pollAttempt}/${state.maxPollAttempts})...`,
          ]
        : isConfirmTimeout
          ? [
              "#FEF3C7",
              "#D97706",
              "#92400E",
              "alert-circle",
              "alert-circle",
              "Chưa nhận được xác nhận từ máy chủ",
            ]
          : [
              "#FEF3C7",
              "#D97706",
              "#92400E",
              "clock",
              "clock",
              "Chờ thanh toán",
            ];

  return (
    <SafeAreaView style={Style.container}>
      <ScrollView showsVerticalScrollIndicator={false}>
        <View style={Style.hero}>
          <View style={[Style.statusCircle, { backgroundColor: circleBg }]}>
            {isConfirming ? (
              <ActivityIndicator size="small" color="#1D4ED8" />
            ) : (
              <Feather name={heroIcon} size={28} color={iconColor} />
            )}
          </View>

          <Text style={Style.heroLabel}>Tổng thanh toán</Text>
          <Text style={Style.heroAmount}>{fmt(total)}</Text>

          <View style={[Style.statusPill, { backgroundColor: circleBg }]}>
            <Feather
              name={pillIcon}
              size={12}
              color={pillTextColor}
              style={{ marginRight: 4 }}
            />
            <Text style={[Style.statusText, { color: pillTextColor }]}>
              {statusLabel}
            </Text>
          </View>

          {isConfirmTimeout && state.errorMessage ? (
            <Text
              style={[Style.heroLabel, { marginTop: 10, color: "#92400E" }]}
            >
              {state.errorMessage}
            </Text>
          ) : null}

          <View style={Style.metaRow}>
            <View style={Style.metaCard}>
              <Text style={Style.metaLabel}>Mã giao dịch</Text>
              <Text style={Style.metaValue}>#{paymentData.id}</Text>
            </View>
            <View style={Style.metaCard}>
              <Text style={Style.metaLabel}>Ngày tạo</Text>
              <Text style={Style.metaValue}>
                {formatDate(paymentData.created_at)}
              </Text>
            </View>
          </View>
        </View>

        <SectionCard
          title="Dịch vụ y tế"
          icon={
            <MaterialCommunityIcons
              name="stethoscope"
              size={16}
              color="#1D4ED8"
              style={{ marginRight: 6 }}
            />
          }
          badge={`${services.length} dịch vụ`}
          badgeStyle={Style.badgeBlue}
          items={services}
          isService={true}
        />
        <SectionCard
          title="Đơn thuốc"
          icon={
            <MaterialCommunityIcons
              name="pill"
              size={16}
              color="#15803D"
              style={{ marginRight: 6 }}
            />
          }
          badge={`${medicines.length} mục`}
          badgeStyle={Style.badgeGreen}
          items={medicines}
          isService={false}
        />

        <View style={Style.summarySection}>
          <View style={Style.sumRow}>
            <Text style={Style.sumLabel}>Dịch vụ y tế</Text>
            <Text style={Style.sumVal}>{fmt(sumService)}</Text>
          </View>
          <View style={Style.sumRow}>
            <Text style={Style.sumLabel}>Thuốc</Text>
            <Text style={Style.sumVal}>{fmt(sumMedicine)}</Text>
          </View>
          <View style={Style.divider} />
          <View style={Style.sumRow}>
            <Text style={Style.sumTotalLabel}>Tổng cộng</Text>
            <Text style={Style.sumTotalVal}>{fmt(total)}</Text>
          </View>
        </View>

        <View style={{ height: 100 }} />
      </ScrollView>

      {state.phase === "ready" ? (
        <View style={Style.bottomContainer}>
          <TouchableOpacity
            style={[Style.zaloPayButton, state.loadingPay && { opacity: 0.7 }]}
            onPress={() => controllerRef.current?.pay()}
            disabled={state.loadingPay}
            activeOpacity={0.85}
          >
            <View style={Style.zaloLeft}>
              <View style={Style.zaloLogo}>
                {state.loadingPay ? (
                  <ActivityIndicator size="small" color="#0068FF" />
                ) : (
                  <Text style={Style.zaloLogoText}>Z</Text>
                )}
              </View>
              <Text style={Style.zaloText}>
                {state.loadingPay
                  ? "Đang xử lý..."
                  : total === 0
                    ? "Xác nhận hoàn tất"
                    : "Thanh toán với ZaloPay"}
              </Text>
            </View>
            <Text style={Style.zaloAmount}>{fmt(total)}</Text>
          </TouchableOpacity>
        </View>
      ) : null}

      {isConfirming ? (
        <View style={Style.bottomContainer}>
          <Button mode="contained-tonal" loading disabled>
            Đang xác nhận thanh toán...
          </Button>
        </View>
      ) : null}

      {isConfirmTimeout ? (
        <View
          style={[Style.bottomContainer, { flexDirection: "row", gap: 10 }]}
        >
          <Button
            mode="contained"
            buttonColor="#0068FF"
            style={{ flex: 1 }}
            onPress={recheck}
          >
            Kiểm tra lại
          </Button>
          <Button mode="outlined" onPress={goBack}>
            Quay lại
          </Button>
        </View>
      ) : null}
    </SafeAreaView>
  );
};

export default Payment;
