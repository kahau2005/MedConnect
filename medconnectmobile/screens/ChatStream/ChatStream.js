import React, { useContext, useState, useEffect, useRef } from "react";
import {
  View,
  Text,
  ActivityIndicator,
  Platform,
  KeyboardAvoidingView,
} from "react-native";
import { Button } from "react-native-paper";
import { SafeAreaView } from "react-native-safe-area-context";
import { useNavigation, useRoute } from "@react-navigation/native";

import { StreamChat } from "stream-chat";
import { Chat, Channel, MessageList, MessageComposer } from "stream-chat-expo";

import { UserContext } from "../../contexts/UserContext";
import { authApis, endpoint, STREAM_API } from "../../configs/Apis";

import Header from "../../components/ChatStream/Header";
import DoctorActionSheet from "../../components/ChatStream/DoctorActionSheet";
import PrescriptionListModal from "../../components/ChatStream/PrescriptionListModal";
import MedicineSearchModal from "../../components/ChatStream/MedicineSearchModal";
import MedicineInputModal from "../../components/ChatStream/MedicineInputModal";
import ServiceModal from "../../components/ChatStream/ServiceModal";
import ResultModal from "../../components/ChatStream/ResultModal";
import DiagnosisModal from "../../components/ChatStream/DiagnosisModal";
import {
  createChatStreamController,
  INITIAL_CHAT_STATE,
} from "./chatStreamLogic";

const ChatStream = () => {
  const nav = useNavigation();
  const route = useRoute();
  const appointmentId = route.params?.appointmentId;
  const status = route.params?.status || "SCHEDULED";
  const streamChannelId =
    route.params?.stream_channel_id ?? route.params?.streamChannelId ?? null;
  const [user] = useContext(UserContext);

  const [actionMenuVisible, setActionMenuVisible] = useState(false);
  const [activeModal, setActiveModal] = useState(null);
  const [loadingAction, setLoadingAction] = useState(false);

  const [chatState, setChatState] = useState(INITIAL_CHAT_STATE);
  const controllerRef = useRef(null);

  const [selectedPrescription, setSelectedPrescription] = useState(null);
  const [selectedMedForInput, setSelectedMedForInput] = useState(null);

  const callRoomId = `call_${appointmentId}`;
  const handleAudioCall = () =>
    nav.navigate("CallStream", { callId: callRoomId, initialCameraOn: false });
  const handleVideoCall = () =>
    nav.navigate("CallStream", { callId: callRoomId, initialCameraOn: true });

  const handlePatientPayment = () => {
    nav.navigate("Payment", { appointmentId: appointmentId });
  };

  useEffect(() => {
    if (!user?.access_token || !appointmentId) return undefined;

    const controller = createChatStreamController({
      user,
      appointmentId,
      initialStatus: status,
      initialChannelId: streamChannelId,
      endpoints: endpoint,
      createAuthApi: authApis,
      createChatClient: () => new StreamChat(STREAM_API),
      onStateChange: (next) => setChatState(next),
    });

    controllerRef.current = controller;
    controller.connect();

    return () => {
      controller.dispose();
      if (controllerRef.current === controller) {
        controllerRef.current = null;
      }
      setChatState(INITIAL_CHAT_STATE);
    };
  }, [user?.access_token, user?.role, appointmentId, status, streamChannelId]);

  if (chatState.phase === "error") {
    return (
      <View
        style={{
          flex: 1,
          justifyContent: "center",
          alignItems: "center",
          backgroundColor: "#fff",
          paddingHorizontal: 24,
          gap: 10,
        }}
      >
        <Text style={{ fontSize: 16, fontWeight: "600", color: "#111827" }}>
          {chatState.errorSource === "patch"
            ? "Không thể bắt đầu buổi khám"
            : "Không thể kết nối phòng khám"}
        </Text>
        <Text style={{ color: "#6B7280", textAlign: "center" }}>
          {chatState.errorMessage || "Không xác định!"}
        </Text>
        <View style={{ flexDirection: "row", gap: 12, marginTop: 8 }}>
          <Button
            mode="contained"
            buttonColor="#0066FF"
            onPress={() => controllerRef.current?.retry()}
          >
            Thử lại
          </Button>
          <Button mode="outlined" onPress={() => nav.goBack()}>
            Thoát
          </Button>
        </View>
      </View>
    );
  }

  if (chatState.phase !== "ready" || !chatState.channel || !chatState.client) {
    return (
      <View
        style={{
          flex: 1,
          justifyContent: "center",
          alignItems: "center",
          backgroundColor: "#fff",
        }}
      >
        <ActivityIndicator size="large" color="#0066FF" />
        <Text style={{ marginTop: 10, color: "#6B7280" }}>
          Đang kết nối phòng khám...
        </Text>
      </View>
    );
  }

  const { channel, client: chatClient } = chatState;

  return (
    <SafeAreaView
      style={{ flex: 1, backgroundColor: "#F9FAFB" }}
      edges={["bottom", "left", "right"]}
    >
      <Header
        nav={nav}
        appointmentId={appointmentId}
        isDevDoctor={user?.role === "DOCTOR"}
        onOpenMenu={() => setActionMenuVisible(true)}
        onAudioCall={handleAudioCall}
        onVideoCall={handleVideoCall}
        onPayment={handlePatientPayment}
      />

      <KeyboardAvoidingView
        style={{ flex: 1 }}
        behavior={Platform.OS === "ios" ? "padding" : "height"}
        keyboardVerticalOffset={Platform.OS === "ios" ? 90 : 90}
      >
        <Chat client={chatClient}>
          <Channel channel={channel} keyboardBehavior={null}>
            <View style={{ flex: 1 }}>
              <MessageList />
              <MessageComposer />
            </View>
          </Channel>
        </Chat>
      </KeyboardAvoidingView>

      {user?.role === "DOCTOR" && (
        <>
          <DoctorActionSheet
            visible={actionMenuVisible}
            onClose={() => setActionMenuVisible(false)}
            onSelectModal={(modalId) => setActiveModal(modalId)}
          />

          <DiagnosisModal
            visible={activeModal === "DIAGNOSIS"}
            onClose={() => setActiveModal(null)}
            appointmentId={appointmentId}
          />

          <ResultModal
            visible={activeModal === "RESULT"}
            onClose={() => setActiveModal(null)}
            appointmentId={appointmentId}
          />

          <ServiceModal
            visible={activeModal === "SERVICE"}
            onClose={() => setActiveModal(null)}
            appointmentId={appointmentId}
          />

          <PrescriptionListModal
            visible={activeModal === "PRESCRIPTION_LIST"}
            appointmentId={appointmentId}
            onClose={() => setActiveModal(null)}
            onSelectPrescription={(prescription) => {
              setSelectedPrescription(prescription);
              setActiveModal("MEDICINE_SEARCH");
            }}
          />

          <MedicineSearchModal
            visible={activeModal === "MEDICINE_SEARCH"}
            selectedPrescription={selectedPrescription}
            setSelectedPrescription={setSelectedPrescription}
            onClose={() => setActiveModal(null)}
            onBack={() => setActiveModal("PRESCRIPTION_LIST")}
            onOpenInputForm={(medicineItem) => {
              setSelectedMedForInput(medicineItem);
              setActiveModal("MEDICINE_INPUT");
            }}
          />

          <MedicineInputModal
            visible={activeModal === "MEDICINE_INPUT"}
            selectedPrescription={selectedPrescription}
            setSelectedPrescription={setSelectedPrescription}
            selectedMed={selectedMedForInput}
            onClose={() => setActiveModal(null)}
            onBack={() => setActiveModal("MEDICINE_SEARCH")}
          />
        </>
      )}
    </SafeAreaView>
  );
};

export default ChatStream;
