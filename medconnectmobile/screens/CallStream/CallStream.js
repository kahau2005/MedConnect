import React, { useEffect, useState, useContext, useRef } from "react";
import { View, ActivityIndicator, Text, Alert } from "react-native";
import { useNavigation, useRoute } from "@react-navigation/native";
import { SafeAreaView } from "react-native-safe-area-context";

import {
  StreamVideo,
  StreamVideoClient,
  StreamCall,
  CallContent,
} from "@stream-io/video-react-native-sdk";

import { UserContext } from "../../contexts/UserContext";
import { authApis, endpoint, STREAM_API } from "../../configs/Apis";
import Style from "./Style";
import { createCallStreamController } from "./callStreamLogic";

export default function CallStream() {
  const nav = useNavigation();
  const route = useRoute();

  const { callId, initialCameraOn = false } = route.params || {};

  const [user] = useContext(UserContext);
  const [videoClient, setVideoClient] = useState(null);
  const [call, setCall] = useState(null);
  const controllerRef = useRef(null);

  useEffect(() => {
    if (!user?.access_token || !callId) return undefined;

    const controller = createCallStreamController({
      token: user.access_token,
      callId,
      initialCameraOn,
      apiKey: STREAM_API,
      fetchStreamToken: (token, signal) =>
        authApis(token).get(
          endpoint.streamToken,
          signal ? { signal } : undefined,
        ),
      createVideoClient: (cfg) => new StreamVideoClient(cfg),
      onReady: (nextClient, nextCall) => {
        setVideoClient(nextClient);
        setCall(nextCall);
      },
      onAlert: (title, message) => Alert.alert(title, message),
      onGoBack: () => nav.goBack(),
    });

    controllerRef.current = controller;
    controller.start();

    return () => {
      controller.dispose();
      if (controllerRef.current === controller) {
        controllerRef.current = null;
      }
      setVideoClient(null);
      setCall(null);
    };
  }, [user?.access_token, callId, initialCameraOn, nav]);

  if (!videoClient || !call) {
    return (
      <View style={Style.loadingContainer}>
        <ActivityIndicator size="large" color="#0066FF" />
        <Text style={Style.loadingText}>Đang thiết lập kết nối...</Text>
      </View>
    );
  }

  return (
    <SafeAreaView style={Style.container}>
      <StreamVideo client={videoClient}>
        <StreamCall call={call}>
          <View style={Style.callWrapper}>
            <CallContent
              onHangupCallHandler={(error) => {
                controllerRef.current?.hangup(error);
              }}
            />
          </View>
        </StreamCall>
      </StreamVideo>
    </SafeAreaView>
  );
}
