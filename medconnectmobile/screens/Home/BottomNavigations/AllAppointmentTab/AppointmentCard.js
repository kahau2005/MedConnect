import { Text, TouchableOpacity, View } from "react-native";
import { Feather, MaterialCommunityIcons } from "@expo/vector-icons";
import Style from "./Style";
import { formatClinicDisplay } from "../../../../helpers/DateTime";
import {
  getAppointmentCounterpartDisplay,
  getStatusConfig,
} from "./appointmentDisplay";

const AppointmentCard = ({
  item,
  isDoctorMode,
  currentUserId,
  onOpenDetail,
  onGoToChat,
  onCancel,
}) => {
  const statusConfig = getStatusConfig(item.status);
  const { date, time } = formatClinicDisplay(item.start);
  const counterpart = getAppointmentCounterpartDisplay(
    item,
    isDoctorMode,
    currentUserId,
  );

  return (
    <TouchableOpacity
      style={Style.appointmentCard}
      activeOpacity={item.status === "COMPLETED" ? 0.7 : 1}
      onPress={() => onOpenDetail(item)}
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
        <View style={[Style.statusBadge, { backgroundColor: statusConfig.bg }]}>
          <Text style={[Style.statusText, { color: statusConfig.text }]}>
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
            onPress={() => onGoToChat(item.id, item.status)}
            style={[
              Style.actionBtnPrimary,
              item.status === "PENDING" && {
                backgroundColor: "#FF9800",
              },
            ]}
            activeOpacity={0.8}
          >
            <MaterialCommunityIcons
              name={item.status === "PENDING" ? "chat-processing" : "video"}
              size={20}
              color="#FFFFFF"
            />
            <Text style={Style.actionBtnPrimaryText}>
              {item.status === "PENDING" ? "Vào phòng khám" : "Bắt đầu khám"}
            </Text>
          </TouchableOpacity>
        )}
        {item.status === "COMPLETED" && (
          <View style={Style.completedActions}>
            <TouchableOpacity
              style={Style.actionBtnOutline}
              onPress={() => onOpenDetail(item)}
            >
              <Text style={Style.actionBtnOutlineText}>Xem chi tiết</Text>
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
              onPress={() => onCancel(item.id)}
            >
              <Text style={[Style.actionBtnOutlineText, { color: "white" }]}>
                Hủy lịch khám
              </Text>
            </TouchableOpacity>
          </View>
        )}
      </View>
    </TouchableOpacity>
  );
};

export default AppointmentCard;
